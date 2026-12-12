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

Ctrl+C 停止。启动时先读 `triage.config.json`，默认在当前用户桌面发现发行包。可用 `ARKDPS_TRIAGE_CONFIG` 指向本机 JSON 配置，以 `captures` 指定目录、以 `database` 指定已有数据库。Windows 未指定数据库时使用 `%LOCALAPPDATA%\ArkDPS-Triage\triage.db`。

首次想导入已有分片（不启动常驻）：

```
python tools\log_triage\cli.py import --discover
```

## 实机低帧率

选中一个包的 `collector/runtime/captures` 后，工具同时读取同包的 `collector/runtime/performance/fps`。Windows 自动发现使用系统当前桌面位置，支持重定向到其他盘。已存在的日志可以用 `import` 导入。实机复测期间让 `watch` 或本地控制台保持运行，分片被轮转后，已经命中的证据仍可在留存区查询。

默认规则 `low-fps` 在一个有效秒窗低于 30 FPS，或连续三个有效秒窗低于 45 FPS 时留证。真实的 0 FPS 会触发，等待进程、预热、无效计数和重复投递不会凑够三个窗口。不同进程、缺失样本和时钟断点会打断连续判定。

每次留存命中行和同一帧率日志前后各 15 行。首次降至 30 以下会追加信号。持续低帧期间，超出上次命中后 15 秒或 15 行时，遇到下一个符合条件的窗口再补留。连续三个窗口恢复到 45 FPS 及以上后重新判定。加载、暂停和退场都可能产生低帧信号，需核对战局阶段。

网页「规则」选 `low-fps`，或搜「卡顿」。PC 使用实际呈现窗口结束时间。工具检查同包、同一桌面运行标识、秒窗前后各 15 秒的采集记录，跳过明确属于其他游戏进程的记录。采集压力和战局样本每类每秒最多保留一条，耗时统计每类每五秒最多一条。采集健康按过期、持续过期、恢复分别每秒留一条，同秒出现的过期与恢复都能查到。抽样可能遗漏峰值，也可能跨回合。没有进程标识的记录仅用于对时。Android 仅保留 FPS 序列，设备时钟不与 PC 呈现时钟混用。

关联记录超过 128 KiB 时仅保留分片、行号、SHA-256 和可用的回合、阶段、游戏帧等定位字段。临时区过期后另留最近 256 个采集位置供迟到的 FPS 对时。原文缺席时无法再次验算其摘要。已经轮转且从未读到的内容无法补回。

```
python tools/log_triage/cli.py search 卡顿
python tools/log_triage/cli.py context <事件ID> --before 15 --after 15
```

CLI 与 MCP 的 `search`、`episode` 默认都使用 `kept`。若要查临时记录，两次都需指定 `raw`。两个表的编号独立。MCP 的 `line_no` 从 0 起算，网页和 CLI 的原文行号从 1 起算。分片名的 `fps-` 前缀由分诊工具添加，实际文件在 `performance/fps` 下，不含该前缀。`timeline` 的范围仍按入库或留存时间筛选，实机对时请看 `window_start_utc` 和 `window_end_utc`。

## 网页控制台（一键启动）

双击仓库根目录的 `start-triage-gui.cmd`，或在根目录执行：

```
python tools\log_triage\gui.py --open
```

同一个进程里运行采集监视；启用摘要标注后也会启动分析器，并在 `http://127.0.0.1:8765/` 提供本地控制台。它只是
开发诊断界面，不是 `AGENTS.md` 里的 WPF 产品 UI；除 Python 标准库外没有依赖，前端是
`static/` 下的原生 HTML/CSS/JS，不引 CDN 或外部字体，离线可用。Ctrl+C 同时停止监视、
分析器和 HTTP 服务。

- **运行状态**：扫描/入库/命中/留存计数，永久存储预算（报警线、上限、百分比），Agent
  状态（空闲、正在分析的事件组与已用时间、本次判定/失败/跳过），每个采集目录的分片数、
  大小、最近写入与活跃状态，以及最近的事件组。
- **事件组**：左侧按标签（全部/待分析/根因/信号/噪音/未知）、规则和全文搜索筛选，
  `↑` `↓` 在列表中移动；右侧是单个 seed 的页面：元数据、Agent 判定（标签、置信度、
  cause/reason、前后窗口、耗时）、证据来源列表、关联事件组，以及「上下文窗口」「原始
  记录」两个页签。上下文页签可以改前后条数和单条上限（「全文」不截断）后重新加载。
- **标记已解决**写 `kept.resolved`，与 `cli.py mark` 相同；控制台没有其它写操作。

端口被占用时自动顺延到下一个（`--port` 指定起点，默认 8765）。默认只监听
`127.0.0.1`；控制台没有登录校验，不要改到对外地址。只看已有数据库、不启动监视：

```
python tools\log_triage\gui.py --no-watch --open
```

页面每 2.5–6 秒轮询一次；事件组详情在未判定时 4 秒刷新、已判定后 12 秒刷新，浏览器
标签页隐藏时暂停。新事件组的判定仍由后台分析器补上，控制台不阻塞读取。

## 两个区域

| 表 | 内容 | 上限 |
| --- | --- | --- |
| `raw` | 最近 30 分钟的全部记录，zlib 压缩，带原始 SHA-256 | 按时间逐行过期，约 137–480 MB |
| `kept` | 规则命中的记录 + 前后文，同样压缩与校验 | 6 GB 报警，10 GB 自动清理 |

规则命中时立即复制进 `kept`，不等 Agent 上线——30 分钟后 `raw` 里那行就没了。

`kept` 超 10 GB 时按「先删已解决、同组最旧优先」清理；未解决的证据最后才动。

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
  规则命中                7 组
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
- **规则命中**统计值得留存的事件组数，包括有待核实的低帧信号。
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

默认扫描当前用户的桌面。用本机 `discover_roots` 指定其他构建目录。

发现分两级：先在**浅层**（3 层）找出像 ArkDPS 构建的目录——名字里带 arkdps，或直接
含有 `collector/`；然后只在候选目录**内部**做 8 层深搜，找 `collector/runtime/captures`。
浅层很便宜，因为它在构建处就停下，不会为了找一个日志把整个包翻一遍；深搜只在已经确认
的构建里进行，所以给得宽。扫到构建根后整棵子树直接剪掉——下面全是嵌入式 Python 和桌面
程序，日志已经在手上了。

每个起点有独立的时间预算（默认 8 秒，`discover_seconds` 可调）。多个起点并行扫描；超时会列出未扫完的起点。

用 `discover --roots <目录>...` 可以另指定起点，但别直接指向整个盘：扫一个大盘要几分钟，
菜单等于没用。

### 多个目录同时监视

工具按已登记采集目录和分片文件名生成 `part`，同名构建和同名分片也能分别检索。每条记录在分片内以行号定位，SHA-256 用于校验原文。把分片移到新目录或改名，会形成新的来源位置。

## 已有日志与重复扫描

首次导入从已有分片的开头扫描，之后从已保存的偏移继续。`import --rescan` 会重读现存文件。普通规则重算时复用已有命中，帧率检测按持久化位置继续，重复投递不会再次触发。要按不同阈值回放原始 FPS 序列，可指定新的测试库。

记录还带 `log_time`（来自日志自身的 `utc`）。实测只有少数记录带时间戳（一次 8,055 条里
238 条），所以它用于排序与排查，不作为去重的唯一依据。

## 数据库在哪

Windows 默认使用当前账户的 `%LOCALAPPDATA%\ArkDPS-Triage\triage.db`。已有数据库可在本机配置的 `database` 字段填入原路径，通过 `ARKDPS_TRIAGE_CONFIG` 指定该配置；需要重扫的历史目录列入 `captures`。`triage.db` 与 `ALERT.json` 都保存在数据目录中。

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

在 `~/.claude.json` 的顶层 `mcpServers` 加：

```json
"arkdps-log-triage": {
  "type": "stdio",
  "command": "<Python 解释器绝对路径>",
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

工具：`search` / `episode` / `timeline` / `stats` / `promote` / `mark` / `alerts`。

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
python tools\log_triage\cli.py promote 1085     # 手动把 raw 记录提升进留存
python tools\log_triage\cli.py mark 12 13 --resolved
python tools\log_triage\cli.py analyse          # 立即让 Agent 判定未标注的事件组
python tools\log_triage\cli.py annotations      # 标注统计
python tools\log_triage\cli.py rules            # 列出当前规则
python tools\log_triage\cli.py budget           # 立即执行一次清理
```

## 可选的模型摘要标注

默认在本机执行离线留存和查询。需要向模型服务发送数据时，在本机配置中显式设置：

```json
{"analysis":{"enabled":true,"mode":"summary_only","arm":"claude","model":"opus"}}
```

启用后，每个被选中事件的编号、运行、分片、行号、规则、信号、时间和上下文摘要会交给 Claude CLI 及其配置的模型服务。上述命中元数据每项最多 200 个字符，默认上下文摘要最多 2,400 个字符；可能包含错误描述或标识符。原始数据库留在本机。旧版启用配置需要补上新模式才会恢复调用。

程序自行读取留存库生成摘要。模型子进程在空临时目录运行，关闭工具、自定义命令和 MCP。它只能根据提供的摘要返回标签、置信度与依据。主程序校验结果后写入标签列，用户仍可在本地 CLI、MCP 或 Web 查看原始上下文。需要允许外部模型服务接收这些字段才启用。旧版可执行通用 shell 的调查方式和 Codex 模型适配留在实验分支。

## 规则

`rules.json` 是普通 JSON，改完重启服务即可生效，不需要改代码。一条规则：

```json
{"id": "gap", "note": "为什么留这条",
 "kind": "lifecycle_observation",
 "where": [{"path": "data.kind", "cmp": "eq", "value": "gap"}]}
```

`cmp` 支持 `eq` / `in` / `contains` / `re` / `exists` / `absent`。路径用点分隔，数字段索引列表。

出厂规则来自断连调查中确认为真实信号的那些（`battle_object_class_mismatch`、
`retained partial prefix`、`observer_error`、`native_hook_request_failed` 等）。
已知设计内重试（`native_clock_busy` / `observer_retry` / `event_barrier_busy`）本身不触发留存，但可能作为上下文保留。

**规则命中只表示「值得保留」，不表示「这一定是 BUG」。**

`promote` 与 `mark` 是仅有的两个写操作；预算清理不暴露给 Agent，由服务自己跑。

## 边界

- 对 `captures/` 和 `performance/fps/` 只读，采集端行为不变。
- 不放进 `collector/`，不随发行包分发（`collector/**/*.py` 会被打包清单校验）。
