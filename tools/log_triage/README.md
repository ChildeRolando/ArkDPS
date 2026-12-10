# 日志筛选与留存（开发工具）

调试模式下采集日志会以 61 MB/分钟（爆发段 215 MB/分钟）的速度填满 512 MiB 目录，然后
**整文件删除**最旧的分片。2026-12-08 的实测抓包里，8.5 分钟就把盘填满，已经删掉了约
2 小时 45 分的记录。

占用 84% 的是 `desktop_enemy_state_delta_v1`，15% 是 `lifecycle_observation`；真正与故障
相关的记录加起来不到 10 KiB。所以本工具**不负责省盘**，它负责在证据被删掉之前把它抄走。

背景与取舍见 [ADR 0007](../../docs/adr/0007-log-triage-store.md)。日志里每种记录是什么
意思、字段怎么读，见[采集日志事件语义表](../../docs/log-event-semantics.md)。

## 启动

```
start-triage.cmd
```

或在仓库根目录：

```
python tools\log_triage\cli.py watch
```

Ctrl+C 停止。启动时先读 `triage.config.json`，默认盯当前安装包的
`collector\runtime\captures`。换发行包后要改这个文件里的 `captures`。

首次想导入已有分片（不启动常驻）：

```
python tools\log_triage\cli.py import
```

## 网页控制台（一键启动）

双击仓库根目录的 `start-triage-gui.cmd`，或在根目录执行：

```
python tools\log_triage\gui.py --open
```

同一个进程里跑采集监视和分析器，并在 `http://127.0.0.1:8765/` 提供本地控制台。它只是
开发诊断界面，不是 `AGENTS.md` 里的 WPF 产品 UI；除 Python 标准库外没有依赖，前端是
`static/` 下的原生 HTML/CSS/JS，不引 CDN 或外部字体，离线可用。Ctrl+C 同时停止监视、
分析器和 HTTP 服务。

启动时先在终端显示与 `cli.py watch` 相同的采集目录菜单（默认保留上次选择，回车沿用）；
`--no-prompt` 可跳过。进入网页后，**运行状态 → 监视目录 → 选择目录** 还能重新扫描本机
构建、勾选目录或手动填路径；保存会写入 `triage.config.json` 并**立即切换监视**，不需要
重启控制台。`--no-watch` 只读模式下不显示这个入口。

- **运行状态**：最上方是「当前会话」：包版本与 commit（来自 `log_header`）、运行 ID、
  游戏进程 PID、最近事件时间、最新 FPS / 采集年龄 / 积压，以及 Windows 重定向后的
  真实桌面路径。只读模式、库为空或超过 120 秒没有新事件时会明确警告，不让旧归档冒充
  当前运行。其下是扫描/入库/命中/留存计数，永久存储预算（报警线、上限、百分比），
  Agent 状态（空闲、正在分析的事件组与已用时间、本次判定/失败/跳过），每个采集目录的
  分片数、大小、最近写入与活跃状态，以及最近的事件组。
- **事件组**：左侧按标签（全部/待分析/根因/信号/噪音/未知）、规则和全文搜索筛选，
  `↑` `↓` 在列表中移动；右侧是单个 seed 的页面：元数据、Agent 判定（标签、置信度、
  cause/reason、前后窗口、耗时）、证据来源列表、关联事件组，以及「上下文窗口」「原始
  记录」两个页签。上下文页签可以改前后条数和单条上限（「全文」不截断）后重新加载。
- **事件集合**：Episode 详情按 Game（小局）折叠，默认全部收起；点局号展开该局的 seed。
  点击任意 seed 条目会在原地展开详情卡片（Agent 判定、证据、所属 Episode/Game/Issue、
  完整上下文入口），再点一次收起。Issue 详情里的成员 seed 同样支持原地展开。
- **事件排查**：输入玩家原话（如「第 10 回合卡顿、数据已过期」）或回合号，按**事件时间**
  给出 FPS、采样帧、采集年龄与积压的一条时间线；每条窗口都带分片行号，点开即可看原始
  JSON。支持 `#/incident?q=…` 深链，方便把一次排查结果原样发给别人。见下文
  [性能排查](#性能排查incident)。
- **标记已解决**写 `kept.resolved`，与 `cli.py mark` 相同；控制台没有其它写操作。

端口被占用时自动顺延到下一个（`--port` 指定起点，默认 8765）。默认只监听
`127.0.0.1`；控制台没有登录校验，不要改到对外地址。只看已有数据库、不启动监视：

```
python tools\log_triage\gui.py --no-watch --open
```

只读模式不启动 tailer，也不提供网页里的目录切换；目录健康仍按配置或自动发现展示。

页面每 2.5–6 秒轮询一次；事件组详情在未判定时 4 秒刷新、已判定后 12 秒刷新，浏览器
标签页隐藏时暂停。新事件组的判定仍由后台分析器补上，控制台不阻塞读取。

## 性能排查（incident）

一线报障通常只有一句「第 10 回合卡顿，数据已过期」。`incident` 把这句话变成一次查询：

```
python tools\log_triage\cli.py incident 第10回合 卡顿 数据已过期
python tools\log_triage\cli.py incident 第13回合 --json
python tools\log_triage\cli.py incident --since 2026-12-10T12:04:00+00:00 --until 2026-12-10T12:09:00+00:00
```

- **按事件时间**：窗口优先用 `autochess_context.round`；没有回合号时用最近的 FPS/采集
  异常窗口；`--since` / `--until` 可显式指定。时间线按记录自己的时间
  （`utc` / `observed_at_utc` / `window_end_utc` / `sample.observed_at`）排序，不用入库
  时间；导入旧归档也不会把时间线压成一团。
- **持续 vs 单次**：低于阈值的连续秒窗中，≥3 秒且最低 ≤40 FPS 才算「持续低帧窗口」；
  单秒或 41–44 FPS 的小幅回落仍显示在时间线里，但只作普通记录，不升级为异常窗口。
- **结论分级**：帧号停住且与低帧同窗 → `freeze`（游戏停帧已证实）；有持续低帧 →
  `low-fps`；只有过期/恢复对 → `capture-stale`；证据不足 → `insufficient`。
- **证据缺口**：每次都写明日志能证明什么、不能证明什么。采集/桥接层和游戏帧计数能证明
  「停帧已发生」，但**不能**定位具体阻塞在哪个游戏函数；积压与低帧同窗只说明相关，不说明
  因果。归档后的低帧还会对照同秒的预留/处理/发布水位。
- 回合窗口在回合结束后保留 30 秒尾部（不跨入下一回合），覆盖归档后、退场前的低帧与
  积压；回合不存在时直接报「没有该回合」并列出可用回合，不会悄悄拿别的时段回答。
- 每条异常引用 `part` 与 **1-based** 行号；原始记录同时给出 SHA-256 校验结果，可在
  控制台点开或由 `context` 命令读取全文。`--fps-threshold`（默认 45）和 `--backlog`
  （默认 10000）只影响本次查询。

`raw` 过期后同一查询会自动改用 `kept` 副本，并在结果中标注「时间线可能不完整」。

## 两个区域

| 表 | 内容 | 上限 |
| --- | --- | --- |
| `raw` | 最近 30 分钟的全部记录，zlib 压缩，带原始 SHA-256 | 按时间逐行过期，约 137–480 MB |
| `kept` | 规则命中的记录 + 前后文，同样压缩与校验 | 6 GB 报警，10 GB 自动清理 |

规则命中时立即复制进 `kept`，不等 Agent 上线——30 分钟后 `raw` 里那行就没了。

`kept` 超 10 GB 时按「先删已解决、同组最旧优先」清理；未解决的证据最后才动。

## Episode、Game 与 Issue：独立集合

`seed` 仍是证据原子，不是可被替换的粒度。同一个 seed 同时挂在互不替代的派生集合上：

| 集合 | 划分依据 | 回答的问题 |
| --- | --- | --- |
| `episode` | 卫戍大局：`feed` + 启动会话 + 大局边界（原生 stage 变化或局号重置） | 这一大局里发生过什么？ |
| `game` | episode 内的小局：模式 + 原生局号（协防 `A1`–`A14`，防御 `D1`–`D15`） | 这一小局里发生了什么？ |
| `issue` | Agent 判定出的机理：结构化签名 + `related_ids` | 这些跨局事件是不是同一个问题？ |

`game` 是 `episode` 下的子层级，不是新的 seed 粒度。生命周期样本的
`autochess_context.phase_name` 决定模式：`HELP_BATTLE` 是协防（`A`），`BATTLE` 与
`BOSS_BATTLE` 是防御（`D`）；`round` 是该模式的局号。标签直接用局号，例如 `A5`、`D14`。
game 一定有父 episode，所以局号不要求全局唯一：同一个 capture feed 可能跨越大局边界，
此时会派生两个 episode，局号在各自 episode 内保持唯一。feed 内的边界由原生 `stage_id`
变化或局号回退（例如 `D15` 之后重新出现 `D1`）确定；没有生命周期覆盖的 feed 仍只有一个
episode。

带局号的 seed 直接归入对应小局；FPS、健康、积压等不带局号的记录按事件时间落入窗口，
没有事件时间的 gap 记录按同一分片内相邻生命周期记录的行号定位。没有生命周期覆盖的
FPS-only episode 仍会得到一个明确的「game 未定位」子层级，不会丢 seed。

episode、game 与 issue 是多对多关系：一个 episode 可以包含多个 game 和多个 issue，一个
issue 也可以跨多个 episode。例如 `battle_object_class_mismatch` 的 `actual = expected + 1`
在所有卫戍大局里是**同一个 issue**，但它可以在多个 episode、多个 game 里各出现一次；反过来
同一小局里也可能同时有换局类字误拒、采集积压和低帧窗口三个 issue。

- `episode` 优先用 `data.feed`；同一 feed 内再按生命周期样本的 `stage_id` 和
  `autochess_context.round` 切分大局：stage 变化或 round 回退即新 episode。带 stage/round
  的 seed 直接归入对应 run；无事件时间的 gap 记录按同分片相邻生命周期样本的行号定位。
  没有 feed 的健康/FPS/积压记录按 generation，其次按事件时间或分片行号落到最近的 feed
  窗口。找不到就归到该启动会话的「未定位 feed」episode。
- `issue` 的键来自结构化字段，不来自 Agent 的自由文本：类不匹配用 `delta / expected_align /
  state`，积压用 `failure_code / phase`，`capture-health-stale` 与 `-recovered` 合并为一个
  `capture-health` issue。Agent 在 `related_ids` 里显式关联的 seed 再合并。
- 未判定的 seed 也进入 episode 和 issue，issue 上分别显示 `judged_count` / `pending_count`；
  Agent 判完后重建，不会丢弃任何成员。
- 新增 seed 或 Agent verdict 只把 `groups_dirty` 置 1；网页读状态或集合时重建一次。
  手工重建：`python tools\\log_triage\\cli.py group`；列表：`episodes` / `issues`，
  episode 详情里的 `games` 给出小局层。
- `game-fps-critical` 的秒级命中在留存时按「连续 ≥3 秒、相邻样本不超过 2.5 秒」合并成一个
  窗口 seed；1–2 秒的单次回落降为普通上下文，不再单独成 seed。窗口 seed 的 note 记录时长、
  最低 FPS、低于 30 的秒数和是否含零帧。
- FPS 规则目前在 `analysis.only_rules` 白名单之外：它们的证据会留存并进入 issue，但不逐秒
  送模型。需要模型判断时先看 issue、episode 或 game，而不是几十个窗口 seed。

FPS 日志也属于采集源：`tools/log_triage/triage.config.json` 现在同时监视
`collector/runtime/performance/fps`，这样玩家报告的卡顿才能和同一局的事件时间线对上。
没有 FPS 目录时，性能规则和 incident 时间线都看不到帧率。

## 实时状态面板

在终端里直接跑 `watch` 时，面板**原地重绘**：光标移回面板顶部逐行覆盖，不追加新的帧，
也不清整屏（`--status-seconds` 调刷新间隔，默认 5 秒）。这跟 agent CLI 的做法一样——
滚动历史里只留一块，不会堆满重复的面板。内容没变的那一拍不写任何字节。重绘有两个容易
出错的地方，现在都处理了：每行先按终端宽度截断（中文按两列算），保证一行只占一行；光标
停在末行，回到首行要上移「行数 − 1」而不是「行数」。任何一处算错，旧帧的末行就会一行行
残留在屏幕上（长路径和窄终端最容易触发）。

```
ArkDPS 日志分诊
────────────────────────────────────────────────────────────────────────
  已扫描日志         120430 行
  已入库              98450 条
  发现错误                7 组
  永久留存             1850 条
────────────────────────────────────────────────────────────────────────
  已分析                  5 组   失败 0
  待分析                  2 组
  Agent                 正在分析事件组 1851（3 秒）
────────────────────────────────────────────────────────────────────────
  临时存储           118.3 MB / 30 分钟窗口
  永久存储           412.6 MB  [█████████░░░░░░░░░░░░░░░░░░] 4.0% of 10 GB
────────────────────────────────────────────────────────────────────────
  标签         root-cause 3  signal 4  noise 1  unjudged 2
  运行时长     12 分 34 秒
```

- **已扫描日志**：读过的原始行数
- **已入库**：去重后真正写进 `raw` 的记录数（同一行重读不重复计）
- **发现错误**：被规则判为值得留存的事件组数
- **永久留存**：`kept` 里累计写入的行数（含上下文行）
- **已分析 / 失败 / 待分析**：模型判定的成功、失败、排队数。被 `only_rules` 过滤掉的
  事件组不会排队，面板会以「另有 N 组规则未启用」跟在后面——所以「待分析 0 + Agent
  空闲」是正常的，不等于漏判
- **Agent**：`空闲` / `正在分析事件组 N（已用秒数）` / `未启用`
- **临时存储**：`raw` 当前占盘与过期窗口
- **永久存储**：`kept` 当前占盘与相对 10 GB 预算的比例

输出被重定向到文件或管道时（`isatty()` 为假），自动退回**逐行**模式，不会往文件里
灌转义字符。计数存在数据库里，`watch` 重启后接着累加，不会归零。随时另开窗口
`cli.py status` 看完整 JSON。

## 采集目录从哪来

每个 ArkDPS 便携包是自包含的：日志目录由**正在运行的那个包**推出
（`collector/runtime/captures`），所以装了几个版本就有几份互不相干的日志。只盯一个写死的
路径，等于放弃其它构建的全部证据——而那些正是整文件轮转最先删掉的。

所以启动时是「发现 + 勾选」：

- `watch` 启动会先自动发现，然后列出候选目录让你选：

```
发现的采集目录（按最近写入排序）：
   [1] …rkDPS-rc60-diag-build\ArkDPS-win-x64-stwa7zzq  457.3 MB  0 秒前   8 分片  1 个 run
*  [2] …ers\Roland\Desktop\ArkDPS-1.0.0-rc.60-win-x64    498.5 MB  1 天前   8 分片  1 个 run
   [3] …1.0.0-rc.60\ArkDPS-1.0.0-rc.60-win-x64\ArkDPS     85.5 MB  1 天前   2 分片  1 个 run
   [4] …1.0.0-rc.59\ArkDPS-1.0.0-rc.59-win-x64\ArkDPS       7.0 MB  2 天前   1 分片  1 个 run

默认保留上次的选择（2）
输入编号选择：1,3 / 1-2 / all / none；回车沿用默认。
```

- `*` 是配置里已选的目录；回车沿用它们，输入编号可改选。选择只对本次运行生效。
- 不带终端（作为服务、或输出被重定向）时不弹菜单，直接用配置里的目录——服务不能卡在提示上。
- `cli.py discover` 只列不选，方便先看一眼。
- `--no-prompt` 跳过菜单。

### 发现的范围与代价

默认搜索实际桌面加几个常见工作目录，其它位置不扫：

- Windows Shell 的桌面（注册表 `User Shell Folders\Desktop`）。它可能是 `E:\Desktop`，
  也可能重定向到别处；一线试用就是因为假设 `%USERPROFILE%\Desktop` 而漏掉了当前构建。
- `~/Desktop`（兼容没有重定向的环境；与上面重复时自动去重）
- `D:\AgentWorkspaces\Multica\desktop-api.multica.ai`（multica 工作目录）
- `E:\文档\ChatGPT\ArkDPS`（claude / codex 工作目录）

发现分两级：先在**浅层**（3 层）找出像 ArkDPS 构建的目录——名字里带 arkdps，或直接
含有 `collector/`；然后只在候选目录**内部**做 8 层深搜，找 `collector/runtime/captures`。
浅层很便宜，因为它在构建处就停下，不会为了找一个日志把整个包翻一遍；深搜只在已经确认
的构建里进行，所以给得宽。扫到构建根后整棵子树直接剪掉——下面全是嵌入式 Python 和桌面
程序，日志已经在手上了。

每个起点有独立的**时间预算**（默认 8 秒，`discover_seconds` 可调），并且并行扫描，
整个发现固定控制在 **10 秒以内**：两个桌面起点各几百毫秒，ChatGPT 工作目录约 6.5 秒，
multica 工作目录下几百个任务 checkout 扫不完，但不会拖住其它起点。前 3 层按修改时间从新
到旧遍历，所以万一真的超时，先扫到的是最近的构建，被截掉的是最旧的那批。超时会列出
**是哪个起点没扫完**——静默漏掉一个旧构建和它不存在看起来是一样的，那不行。确实需要
完整扫 multica 就把 `discover_seconds` 调大（整棵树约 18 秒，会突破 10 秒上限）。

用 `discover --roots <目录>...` 可以另指定起点，但别直接指向整个盘：扫一个大盘要几分钟，
菜单等于没用。

### 多个目录同时监视

目录之间完全独立：偏移按「构建名 + 文件名」分别记录，数据库里的 `part` 标识也带构建名。
两个构建产出同名分片（同名 run、同 part 号）是常态，若只按文件名去重，后一个会被当成
"已读过"而整份丢弃——实测用两个假构建验证过这一点。

## 已有日志与重复扫描

采集目录里已存在的文件**会被扫描**：一个全新数据库指向真实 `captures/` 目录，一次
跑完能读到全部 8,055 条。第二次运行不会再读，因为偏移已经存了。

去重有两层：偏移记录「读到哪」，`raw` 表对 `(part, line_no)` 唯一约束兜底。所以文件
被改名、数据库被重建、目录被搬走之后，用 `import --rescan` 从头重读是安全的——已入库
的记录会被唯一约束挡掉，不会重复。

记录还带 `log_time`（**事件时间**，不是入库时间）：优先取 `utc`，其次
`observed_at_utc` / `window_end_utc`，生命周期样本再取 `sample.observed_at`。FPS 和
生命周期记录大多没有顶层 `utc`，只按 `utc` 排序会把它们全部落到时间线末尾。实测一次
8,055 条里只有 238 条带顶层 `utc`，所以 `log_time` 用于排序与排查，不作为去重的唯一
依据。`line_no` 是**分片内 1-based 行号**，与编辑器和验收回执一致。

## 数据库在哪

**不在仓库里。** 采集日志每分钟 61 MB、`kept` 预算到 10 GB，放在工作树里会让 git、
备份和磁盘清理都很难受。`triage.config.json` 的 `database` 是绝对路径，指向仓库之外的
独立目录；换机器只改这一行。`triage.db` 与 `ALERT.json` 不进版本库。

## 拿筛选结果做进一步分析

直接读 SQLite 就行，**不需要 MCP**：

```python
import sqlite3, zlib
db = sqlite3.connect(r"<triage.config.json 里的 database>")
for row in db.execute("SELECT id, kind, rule, agent_tag, agent_reason FROM kept "
                      "WHERE seed = 1 AND agent_tag = 'root-cause'"):
    print(row)

body, sha = db.execute("SELECT body, sha FROM kept WHERE id = ?", (201,)).fetchone()
raw = zlib.decompress(body)          # 原始行，可校验 sha256(raw) == sha
```

`kept` 的关键列：

| 列 | 含义 |
| --- | --- |
| `seed` | 1 = 规则真正命中的记录，0 = 它的上下文行 |
| `rule` | 命中的规则 id（只有 seed 有） |
| `agent_tag` / `agent_keep` | 模型判定的标签与留存建议 |
| `agent_before` / `agent_after` | 模型建议的留存范围 |
| `agent_reason` | 模型给的一句话理由 |
| `resolved` | 已解决状态，预算清理时优先删 |
| `body` | zlib 压缩的原始行 |
| `sha` | 原始行 SHA-256，用于验证未被改写 |

## MCP 什么时候才需要

只有一种情况：让**另一个 Agent 会话**自主检索，而不是你自己写脚本。MCP 是模型客户端
连上来的协议；自己的分析脚本读 SQLite 更直接。

### Claude Code

在 `C:\Users\Roland\.claude.json` 的顶层 `mcpServers` 加：

```json
"arkdps-log-triage": {
  "type": "stdio",
  "command": "F:/Code/python/python.exe",
  "args": ["<仓库>/tools/log_triage/mcp_server.py"],
  "env": {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
}
```

改完要重启 Claude Code 才会加载。

### Codex

```bash
codex mcp add arkdps-log-triage \
  --env PYTHONIOENCODING=utf-8 --env PYTHONUTF8=1 \
  -- "<python.exe>" "<仓库>/tools/log_triage/mcp_server.py"
codex mcp list          # 确认
```

它写进 `~/.codex/config.toml` 的 `[mcp_servers.arkdps-log-triage]`。

### 解释器

服务只用标准库（`sqlite3` 含 FTS5），任何 3.10+ 的 CPython 都能跑。选一个不随发行包
更新而消失的解释器，不要用便携包内的 `python\python.exe`。

工具：`search` / `episode` / `timeline` / `incident` / `stats` / `promote` / `mark` / `alerts`。

## 命令

```
python tools\log_triage\cli.py discover         # 列出自动发现的采集目录
python tools\log_triage\cli.py watch            # 常驻（启动时勾选目录；--no-prompt 跳过）
python tools\log_triage\cli.py status           # 打印一次当前状态（JSON）
python tools\log_triage\cli.py import           # 一次性导入（--rescan 从头重读，--discover 含全部发现）
python tools\log_triage\cli.py stats            # 体积与预算
python tools\log_triage\cli.py search "关键词"   # 检索留存（默认）；--table raw 检索最近窗口
python tools\log_triage\cli.py episode 1085     # 某条留存记录的前后文，逐行显示 SHA 是否一致
python tools\log_triage\cli.py context 1085 --before 60 --after 60   # 按 seed 行号取原始 JSON 全文
python tools\log_triage\cli.py incident 第10回合 卡顿 数据已过期     # 按玩家症状与事件时间还原窗口
python tools\log_triage\cli.py incident 第15回合 --json             # 完整结果（窗口、时间线、缺口）
python tools\log_triage\cli.py promote 1085     # 手动把 raw 记录提升进留存
python tools\log_triage\cli.py mark 12 13 --resolved
python tools\log_triage\cli.py analyse          # 立即让 Agent 判定未标注的事件组
python tools\log_triage\cli.py annotations      # 标注统计
python tools\log_triage\cli.py rules            # 列出当前规则
python tools\log_triage\cli.py budget           # 立即执行一次清理
```

## 模型作为流水线一环

无人值守时，`watch` 会在后台线程里把「规则命中但还没被判定」的事件组交给一个**调查型
Agent**：它跑在仓库里，允许读文件、Grep 代码、查分诊数据库，先读
[事件语义表](../../docs/log-event-semantics.md) 和运行时文档，再看 seed 前后的原始 JSON，
最后给出标签（`root-cause` / `signal` / `noise` / `unknown`）、置信度和证据。
一次可能要几分钟。这不是 5 秒级的摘要分类：只给模型一段压缩摘要，它连项目在做什么、
每条事件意味着什么都不清楚，标签没有意义。

**模型仍然不在采集的写入路径上。** 这是实测逼出来的：

- 一次调查是分钟级，而爆发期采集 215 MB/分钟。同步调用会拖垮采集。
- 手臂会因额度耗尽、超时、鉴权失败而不可用。如果它在写盘路径上，一次额度错误
  就变成一次数据丢失。

所以规则命中**先同步抄走**（证据永不丢），模型**事后异步**调查。模型挂了只丢标签，
不丢记录：采集继续，记录仍按规则留存，只是标成「未经判定」。

配置在 `triage.config.json` 的 `analysis` 段：

```json
"analysis": {
  "enabled": true,
  "arm": "claude",          // claude | codex | off
  "model": "opus",
  "timeout_seconds": 600,
  "interval_seconds": 5,
  "batch": 2,
  "only_rules": []
}
```

顶层的 `workspace` 是 Agent 的工作目录；留空时按 `tools/log_triage` 反推仓库根。
Agent 只允许 `Read` / `Grep` / `Glob` / `Bash`，明确禁用写文件、编辑和联网，工具调用
次数在提示词里约束（30 次以内）。`timeout_seconds` 是硬超时，超时会终止子进程并记为未判定。
真实调查常见 4–5 分钟：2026-12-10 用 300 秒跑完 18 组时有 3 组因为刚好卡在 5 分钟被
记为「未判定」，调到 600 秒后这 3 组全部正常给出结论。别把它当分类器的 5 秒预算用。

分工是：`rules.json` 负责**尽量不漏**地捞候选（命中只表示值得留存，不表示确定是 bug），
Agent 负责**调查**，给每个候选打标签并附上证据。所以 `only_rules` 默认是空列表——
**空 = 每个留存事件组都送给 Agent**。填列表只是一个节流阀，在调用成本顶不住时才用；
注意它会让名单外的规则静默地拿不到标签，新增规则也不会自动进入名单。分工如果反过来，
只把已知根因的规则送模型，就等于在模型之前先按答案筛一遍，捞不到任何新故障。

判定写回 `kept` 的 `agent_*` 列（标签、范围、理由、手臂、置信度、证据 JSON），
**不删除任何记录**：判定成 `noise` 也只是标记，删除仍由 10 GB 预算按
「已解决优先、最旧优先」决定。

### 两个实测坑

- **prompt 必须走 stdin，不能作为命令行参数。** 含中文的多行 prompt 经过
  Windows 的 `.cmd` 包装会被截断，模型会回答「你只发了指令、没有日志」。
- **工作目录和工具必须显式限定。** 早期版本用空目录加禁用工具，是为了让模型别去
  翻当前目录；现在反过来，必须让它读项目，但要固定 `cwd` 为仓库根，只开只读工具，
  并在 prompt 里给足语义表和查询命令，否则它会自己乱找，把一次调查拖成十分钟。


## 规则

`rules.json` 是普通 JSON，改完重启服务即可生效，不需要改代码。一条规则：

```json
{"id": "gap", "note": "为什么留这条",
 "kind": "lifecycle_observation",
 "where": [{"path": "data.kind", "cmp": "eq", "value": "gap"}]}
```

`cmp` 支持 `eq` / `in` / `contains` / `re` / `exists` / `absent`，以及数值比较
`gte` / `lte` / `gt` / `lt`。路径用点分隔，数字段索引列表。`kind` 可以是字符串，也可以
是字符串数组——积压同时出现在 `native_capture_pressure` 和 `native_performance_timing`
两种记录里，验收看到的 66,604 最大积压就在后者。可选字段：

- `before` / `after`：这条规则命中时保留多少条前后文。FPS 单秒记录不需要 gap 那样的
  200 行窗口，否则每个低帧秒都会拖进大量生命周期 JSON。
- `cluster_seconds`：同一规则在此秒数内的连续命中只生成一个 seed，其余仍作为上下文
  保留。15 秒低帧是一个事件组，不是 15 个。

出厂的性能留存规则：`capture-health-stale`（age ≥1500 ms）、
`capture-health-recovered`（gap ≥2000 ms）、`capture-pressure-high`（积压 ≥10000）、
`capture-pressure-failed`（`failure_code` > 0）、`game-fps-critical`（`game_fps` 中
fps ≤30）、`game-fps-low-episode`（新采集端的 `game_fps_low_episode` open/ongoing/end）。
旧采集端只写 FPS 秒样本，`incident` 会从秒样本重建窗口；新采集端自带低帧区间时优先使用
采集端记录。

出厂规则来自断连调查中确认为真实信号的那些（`battle_object_class_mismatch`、
`retained partial prefix`、`observer_error`、`native_hook_request_failed` 等）。
已知设计内重试（`native_clock_busy` / `observer_retry` / `event_barrier_busy`）不保留。

**规则命中只表示「值得保留」，不表示「这一定是 BUG」。**

`promote` 与 `mark` 是仅有的两个写操作；预算清理不暴露给 Agent，由服务自己跑。

## 边界

- 只读 `captures/`，不改采集端行为。
- 不放进 `collector/`，不随发行包分发（`collector/**/*.py` 会被打包清单校验）。
