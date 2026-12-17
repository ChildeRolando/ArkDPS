# ArkDPS 官服 PC 实机验收手册

**先开记录，再按卡片打。** 把采样想成每隔一小会儿抄一次游戏里的记分牌。它能记住当时的累计分，也能看出后来多了多少。两次抄表之间发生了几次命中、哪一次打破了盾，需要游戏另留一条逐次记录。下面把现在能采到的项目和需要额外数据的项目写清楚。

## ARK-43 本地客户端与服务端联跑

2026-12-17 用 12 月 15 日的原件复核。CN PC 2.8.01、LocalArknights `7bb8769`、候选 `17594ba`、SK-5。三次独立启动都完成本地登录、数据同步和大厅确认，六次离场都有新的本地同步响应。本次复核启动客户端 0 次。

| 运行号前缀 | 客户端 PID | 大厅就绪（秒） | 两局离场确认帧 |
|---|---:|---:|---|
| b25769c1 | 31012 | 32.246 | 781、798 |
| 48f80def | 32516 | 31.129 | 784、784 |
| de3ab1de | 29408 | 30.858 | 785、800 |

[脱敏回执](../acceptance/local_runtime/evidence/ark43-local-20261217.json)按运行号、进程出生和计划摘要关联独立服务与客户端。服务自身的登录测试早于客户端出生。只取出生后按序成功的登录、数据同步、状态同步和签到，与客户端业务就绪、同轮控制器时钟相互核对。两次离场各自要求后续状态同步，不能借用前局响应。构建、服务和文件摘要随回执留存。

三次主进程均正常退出 0，SDK 子进程随后异常退出 `0xC0000005`，原始 `runtime_ready=false` 保留。数据库退出 0，服务收到停止请求后退出 1，自有进程和监听已回收。该结论仅覆盖本地业务与场景运行。六局都由插件离场，无损退出、完全断网和未改写的服务端战斗结算均未证实。产品数据另行验收。

在保有专用原件的 Windows 主机，从仓库根目录执行。两个参数分别指向原客户端运行目录和原服务会话目录的上一级。返回 0 表示与这批留存证据一致。缺件或不一致返回非零。无需启动游戏，也不读取数据库内容。

```powershell
python -B -m acceptance.local_runtime.ark43_evidence --runs $runs --services $services
```

## 12 月 15 日补充 · 一次命令连续三次启动的留存验收

监督方在一次明确授权内，通过一条前台命令完成 `168dc1c0-fcd4-4389-be8e-16ecad63b68d`：固定 CN PC 2.8.01、候选 `17594ba`、SK-5、BetterBattle 与 web_bridge，三次独立启动、六局沙箱战斗、1,244 次发布。逐局零帧覆盖、第 488 帧部署、第 769 帧命中 153、尾部确认和六份归档回读均有原件。主进程自然退出 0，同树 SDK 分别晚退 273.0206、257.2707、254.5315 ms，保留三条限定告警。授权窗口、请求顺序、执行器停止和进程/服务回收由现场回执及串行记录共同证明。脱敏索引、摘要、复核命令和此前失败引用由现有[离线证据 owner](../acceptance/local_runtime/evidence/ark41-offline-coordination-20261213.json) 的 `live_series_168dc1c0` 持有，整票仍交原 Review Loop 独立复审。

审计只额外识别该冻结配置的 `after-arkpie` / `native-first` 顺序，禁止混用旧控制器或停留配置。六文件清单绑定宿主、控制器、SDK 协调器、观察器、UTC 启动时钟和观察脚本；本地组件就绪回执还须绑定本轮 PID/出生、预加载及框架加载摘要与先后。预加载及框架回执落盘时间须不晚于组件 `ready_ns`，组件就绪须不晚于已核验的大厅 UTC 确认；大厅时间直接从 JSON 数字保留十进制原值并校验为有限正数，再与整数纳秒比较，保留 100 ns 边界。后续大厅顺序校验沿用同一个精确时间，不能先转浮点再恢复。大厅确认须先于采集启动，首局时间线须与本局身份、摘要、逻辑帧及命中一致并先于离场命令保存。回归由 `tests/test_sk5_native_first_audit.py` 持有。

两个验收入口共用原始 JSON 时间提取逻辑。控制器副本、`READY.json`、生产 `summary.json` 及日志首条元数据的采集 `started_at` 均须精确相等；大厅确认不得晚于采集启动，元数据启动时间不得晚于该日志行的 `wall`。只保留这些时钟字段的十进制原值，其他数字维持原类型。即使两个数字转成同一浮点数，100 ns 冲突仍须拒绝且不发布 SDK 告警；等时大厅边界和数值相等的整数、十进制秒继续兼容。

本次仓库集成只读复核现场原件，没有再次启动客户端。离线 `result.json` 仍为 `actual_client_executions=0`、`consecutive_three_runs_verified=false`；`retained_order.verified=true` 仅证明留存预约相邻及配置一致，无人执行须引用现场串行证据。沙箱离场不授予 `normal_terminal_pass`，无损退出、完全离线冷启动和开屏卡死根因仍未验证。复核与未来实机授权分别管理，不能复用已关闭窗口。

## 12 月 15 日补充 · 本机测试台的 SDK 退出告警

ARK-41 的当前离线入口独立核验每轮完整 SK-5 实录，不再要求封存前轮或紧邻重启。适用于已冻结的 CN PC 2.8.01、rc.58 或 `ark41-next-battle`、BetterBattle 和 web_bridge。仅在主进程自然退出 0、每局来源起点、逐击统计、终局 ACK 和归档均完整、同一进程树中的 `PlatformProcess.exe` 明确晚于游戏以 `0xC0000005` 退出、全部自有进程和服务监听已回收且无其他异常时，返回 `sdk_shutdown_warning` 并以警告通过。未知、强停、提前异常、身份或先后不明、残留及其他失败继续拒绝；这项例外不解释启动卡住。

`result.json` 的 `warnings` 保存原生 PID、出生和退出 FILETIME、SDK 父 PID、原始退出码、100 ns 单位的退出间隔及证据指纹。`lossless_exit_verified`、`restart_verified` 和 `normal_terminal_pass` 仍为 false。原始宿主失败回执不改写。若主动提供旧封存文件，仍须核验其一致性。`tests/test_ark41_offline.py` 与 `tests/test_sdk_exit_policy.py` 固化告警条件和拒绝边界；实际离线复算由现有[离线协调验收记录](../acceptance/local_runtime/evidence/ark41-offline-coordination-20261213.json)持有。

进程窗口中的 PID 必须为正整数且不超过 DWORD 上界 `0xFFFFFFFF`；出生和退出 FILETIME 必须为正整数且不超过 `0xFFFFFFFFFFFFFFFF`，退出严格晚于出生。主进程、SDK 和其余已登记子进程均须满足此条件。越界值返回 `unverified_process`，不能据此授予 SDK 收尾告警。

判定进程退出分类前，主进程、SDK 和其余已登记子进程的出生及退出 UTC 均须与对应 FILETIME 精确到 100 ns 一致。UTC 缺失、格式无效或任一 tick 冲突均返回 `inconsistent_process_utc`，不发布 SDK 收尾告警；两种表示均相符时，SDK 仍须严格晚于主进程退出。

`43cbdc46`、`ee99e718` 的完整双局实录分别在 SDK 晚退 285.4073、283.4901 ms 后带警告通过；`0a9dc7e3`、`6ed3d5c4`、`5553502f`、`ae3123c0` 继续拒绝。它们是留存记录的离线复核，不是新执行，也不构成连续三次无人验收。单进程三局靶场结果独立保留，不能计入双局或三次启动。

### 12 月 13 日历史封存与重启审计

以下工具和原结论保留用于历史追溯，不再作为当前 ARK-41 告警的前置条件。

12 月 12 日的原始验收和无损退出结论保留。下面的独立检查只供本地测试台处理一个已知的关窗异常。它不改宿主回执，不放宽生产端采集、零起点、终局或账号登录检查。

适用范围为已冻结的 CN PC 2.8.01、rc.58、普通 SK-5、BetterBattle 和 web_bridge。要求游戏通过正常关窗返回 0，只有同一进程树中的 PlatformProcess.exe 在这之后返回 0xC0000005。核对进程身份、退出时刻、完整回收、服务监听、两次部署与命中、事件和统计、尾部确认与两份历史落盘。任意强停、过早异常、其他错误或证据不全都维持失败。

在独立测试机上使用现有测试脚本产生的原始运行目录。完成前一轮且服务回收后，先执行第一条命令。第二条命令只在下一次启动并结束后执行。传入同一个前轮 ID 和同一封存文件，服务目录指向各轮 session 所在的父目录。命令本身不启动游戏。

~~~powershell
python -B -m acceptance.local_runtime.sdk_exit_policy seal --runs $runs --services $services --run-id $first --record $seal
python -B -m acceptance.local_runtime.sdk_exit_policy adjudicate --runs $runs --services $services --run-id $first --record $seal
~~~

- 封存成功返回 2，表示尚待验证。已有后继预约时禁止倒补。封存文件独占创建，须与实验记录一起保管。
- 复核只认紧邻的下一次预约，包括没有完成的失败启动。新进程须匹配客户端、测试配置和账号，完成本地登录、就绪和两次不同的回放。复读前轮证据和摘要一致才返回 0。失败返回 1。启动器本身在预约前失败也应保留，不得自动跳过再试。
- 当结果为 **sdk_shutdown_warning**，只能将前轮的 SDK 关窗故障记为告警。无损退出和正式终局仍未通过。后轮可证明下一次启动成功，自己的数据须独立验收。原始失败、超时和开场覆盖缺口均保留。

## ARK-41 留存记录的离线协调入口

`acceptance.local_runtime.coexistence` 的 `--offline-ark41` 分支串联 rc.58 文件准备、固定 SK-5 数据审计、生产事件日志校验和限定的 SDK 退出告警检查。该分支读取已保存的运行与服务目录，每次在新目录写出 `result.json`。本地账号、备份和原始日志继续留在私有目录。

产品日志与快照日志中的 `archive_ready` 可能在下一局首个采样之后交付上一局的终局归档。`capture_battles.py` 按待交付归档自身的战局、代次与已归约终点，复用生产 `terminal_acknowledged` 转换还原记录的 ACK，再严格核对归档其余字段。只有身份与终点仍匹配当前局时才同步活动状态；旧局的确认成功或待重试均不能改写新局汇总。`recorded_terminal_acks` 固定注明 `source=archive_ready`、`transport_verified_by_replay=false`，仍属于离线记录复核。跨局生产轮询与归档交付顺序由 `tests/test_replay_terminal_outcome.py` 固化，实际结果由本节既有离线协调验收记录持有；它不授予现场或连续三轮通过。

单文件回放入口 `replay_journal` 按输入流识别产品或快照格式。快照每行至多包含一个主记录字段：`header`、`observation`、`event_capture_segment`、`archive_ready`、`summary`；字段值为空也计入互斥检查，同一行的额外汇总不能被先匹配的记录吞掉。`connection`、`retry` 等辅助字段和独立诊断行继续接受。包内回放命令复用该校验；冲突行非零退出并保留失败回执。回归由 `tests/test_replay_single_journal.py` 持有，这项离线校验不补齐实机开场或连续三轮证据。

两种日志在 JSON 解码时拒绝任意层级的重复键，包括同一行重复的 `summary`、产品汇总的 `data`、嵌套汇总字段及诊断/收尾记录。即使重复值相同，或键用 Unicode 转义书写，也不能覆盖前值后继续验收。该检查复用 `event_probe.unique_message_fields`；原始 JSON 文本负例和合法日志对照由上述回归文件持有。

```powershell
python -B -X utf8 -m acceptance.local_runtime.coexistence `
  --offline-ark41 <复核请求.json> --inputs <rc58原件目录> --output-dir <新结果目录>
```

已有 rc.58 准备目录可用 `--prepared <准备目录>` 复用。入口会重读逐文件清单、生产载荷身份、客户端三文件、精确插件集合和空采集目录。请求格式如下，路径指向本机留存材料。`record` 可选，仅用于附加核验旧封存文件；省略它不影响完整实录的独立判定。来源覆盖未获证则整轮失败。

```json
{
  "schema": 1,
  "runs": "D:/ArkDPS-ARK40/CN-2.8.01/runs",
  "services": "D:/ArkDPS-ARK40/controls/direct-20261212/service-probes",
  "attempts": [
    {"run_id": "<原运行UUID>"}
  ]
}
```

退出码0表示所选留存记录全部通过离线检查（可以包含 SDK 收尾告警），1表示存在失败。每轮分别保留原始进程退出码、输入摘要和拒绝原因，后来的通过不会覆盖前面的失败。SDK 告警只授予本轮完整且已回收的实录；不推断重启成功。根进程强停、错误身份、启动超时、缺就绪、断号、缺对象根、截断日志、缺战绩或缺尾部 ACK 均会失败。

逐局 `source_start_verified` 同时检查已审计的来源前缀和 rc.58 留存的生产端开场证明。后者由现有 `verified_native_battle_start` 核验，必须来自同一日志摘要、原生会话、场景世代及首个受守卫 mark；`producer_start_evidence` 保存零起点、前缀事件数与日志摘要。原来的 `source_initial_prefix_verified`、`initial_prefix_evidence` 和物理 `first_mark` 保持原审计含义。`6ed3d5c4` 首局帧4／序号0有生产端零起点及完整空前缀，第二局帧0／序号5仍无来源起点，整轮返回1并保留两局各153；当前入口不给缺证实录发布 SDK 告警。

逐击审计用现有 `baseline_barrier` 核对每次物理采样、前后 mark 和原生对象绑定，并核对 drain 的来源、帧、时间及序号；存在生产端开场前缀时继续交由 `verified_native_battle_start` 校验首读。每局从首读建立时钟下界，先以**上一已确认采样水位**约束新增事件，消费完事件后再推进到当前采样水位，空批次也推进。帧须为非负整数，时间须为有限非负数；帧和时间均不可倒退，同帧时间必须相等。新局重建下界，允许时间归零且事件序号继续累计；无新样本的 end drain 必须绑定该局最后一次物理采样。采样或绑定无效返回 `invalid_first_read`／`invalid_sample_read`；无效事件时钟、帧倒退、时间倒退或同帧冲突分别以 `invalid_event_clock`、`event_order`、`event_clock_order` 拒绝，不能授予 `data_audit_intact=true`。这项离线校验不补写缺失的来源起点。

跨局 v2 起点还要求前局销毁边界与该局最后受守卫的采样、末端 mark 完全一致，包括逻辑时钟、固定时间和五个对象根；沿用生产绑定校验及 `baseline_barrier`，缺时钟、错时钟或错根以 `invalid_terminal_boundary` 拒绝。前局已确认的来源和累计水位也须携带相同的时钟与对象根，否则以 `wrong_previous_terminal` 拒绝，不能仅凭序号和 ACK 授予次局开场前缀。

销毁校验还持有上一条受守卫的 mark。`terminal_tail_version=1` 复用既有 `_verify_terminal_tail`，要求已发布的终态采样、原始销毁响应、诊断锚点与精确读取范围一致，epoch 不回退、结算范围和对象根不变，drain 明示 `active=0` 且 hook 列表为空。历史格式复用终局边界及原始响应校验，缺省原始响应只兼容已有旧格式；声明新版尾段却缺少原始响应仍拒绝。终点自洽但与前一采样或原始响应矛盾时，返回 `invalid_terminal_boundary`，不能授予尾部 ACK 或下一局 v2 前缀。

新版终态发布的帧、时间和序号必须匹配末次独立受守卫 mark。审计保留尾段校验结果及独立累计、来源水位，归档时复用 `_verify_terminal_archive` 精确核对两份完整水位；即使历史读回与错误归档一致，epoch、时钟、固定时间或对象根矛盾仍以 `invalid_terminal_archive` 拒绝，不能确认 ACK 或最终累计。新版终局原始响应、专用 drain 或诊断字段存在时，必须提供有效的外层 v1 声明，缺声明以 `invalid_terminal_boundary` 拒绝。普通采样仅声明 `terminal_read_version` 能力不视为终局尾段；确实符合旧格式的销毁证据继续兼容。

新版归档的 `last_sample` 也必须逐项匹配末次独立物理采样的帧、逻辑时间、原生会话和原生累计行。归档与历史读回即使同时缺字段或写入相同的错误值，也以 `invalid_terminal_archive` 拒绝。物理 `terminal` 读取的 `before`、`after`、`drain` 任一出现 `terminal_read_version` 字段时，三者都须显式为整数1；缺项、布尔值、错误类型或不支持的版本以 `invalid_terminal_version` 拒绝，随后仍须取得有效的尾段及归档。`tests/test_bound_battle_audit.py` 固化这两类回归，并保留完整新版、历史销毁格式和普通采样能力声明的正例。这些检查只复核离线证据，不授予现场成功或连续三轮通过。

磁盘历史读回须用现有 `_same` 对归档的每个字段作严格 JSON 比较，包括 `last_sample` 的帧、逻辑时间、原生会话与累计行；`false` 不能替代数值0，浮点帧也不能替代整数帧。历史与已核验归档的值或类型不一致时返回 `archive_readback_mismatch`，不能确认归档、尾部 ACK 或最终累计；未改动的新版及历史格式继续兼容。回归见 `tests/test_bound_battle_audit.py`。

共享逐击审计还须核对 `capture.jsonl` 唯一 `metadata` 与同轮 `summary.json` 的 `started_at`：两者必须分别为有限数值且精确相等，数值相等的整数与浮点数兼容，缺失、布尔、字符串及非有限值均拒绝。它们继承同一生产元数据，不适用半毫秒容差。即使 READY、控制器副本及汇总一致，原始日志与汇总矛盾仍以 `capture_start_mismatch` 拒绝，不发布数据完整、来源开场完整或逐局 ACK 标记。该规则适用于所有受支持的 SK-5 配置，回归由 `tests/test_sk5_data_audit.py` 和 `tests/test_ark41_offline.py` 持有，留存正对照与原实录继续独立核验。

采集先记启动时间，再把 `metadata` 写成日志首条记录。启动时间可以等于该行的 `wall`，晚于该行则返回 `capture_start_mismatch`。元数据行位置错误返回 `journal_metadata_order`。控制器等到采集就绪后才冻结首局日志并发出回放命令。首局冻结部分必须包含完整的 `connected` 行。

`connected.data.diagnostics` 必须明确记录唯一连接就绪、版本兼容且没有错误。PID 和创建时间须为整数，并与宿主、连接外层和 READY 的进程身份一致。游戏目录按 Windows 路径比较，须与宿主映像所在目录一致。核对 CN PC 2.8.01 三个文件、实际和预期构建，以及连接后写入 READY 和汇总的环境。诊断冲突返回 `invalid_connection_diagnostics`。

两个候选包的版本标签相同，脚本身份不同。复核按候选提交固定 `metadata/release.json` 摘要，从本轮留存包读取并核对四份脚本的原始字节。用 `assemble_probe_source` 重算文件、换行归一化后的源码与组装摘要，再按同一客户端构建重算 `submitted_sha256`。首次回放前的 `observer_ready.data.probe_source` 和逐局来源清单都须匹配，缺证或冲突返回 `wrong_production_payload`。两类拒绝都不发布逐局结果或 SDK 告警。复核只读文件，不能独立证明当时实际执行了这些字节。

每局发令前，控制器都记录日志字节位置和此前已发布的会话、战斗 ID。审计按完整行核对两处 `boundary.offset`。首局之前不得有发布，第二局的冻结范围须包含首局命中发布，`sessions` 和 `battles` 必须与该位置前的实际发布一致。审计按 JSON 原始十进制秒检查日志的 `wall` 非递减，并与各局的整数纳秒 `started_ns` 精确比较。冻结末行等时可通过，晚 100 ns 也会返回 `capture_after_command`。

两局共用一个 `lifecycle_header.feed`。审计在采用任何观察的序号、代次或事件之前核对 `data.feed`，等待和无事件记录也须匹配。缺失或重复的日志头、其他来源的观察及当前固定配置未验证的分段交接均以 `observation_feed` 拒绝。物理采样的 `session` 必须同时等于 `<feed>:<generation>` 和本局 `battle_id`，其 `native_session` 必须匹配本局原生会话。

每局首读必须落在冻结范围外。即使日志写入时间 `wall` 晚于发令，物理采样的 `sample.observed_at` 早于发令仍返回 `stale_first_read`。采样时间不得倒退或晚于写入时间。每次物理采样都须与一次发布的帧和 `observed_at` 对应，包括没有新事件的终态采样。时间按原始十进制秒核对，采样与发布副本不一致返回 `sample_publication_mismatch`。发布的采样时间和写入时间都必须严格晚于发令，等时返回 `stale_publication`。任一局失证都不输出逐局结果或 SDK 收尾告警。

每次 `sample` 和 `terminal` 都必须包含同一次读取的 `lifecycle` 和 `roster`，包括没有新事件的终态刷新。审计按 JSON 类型逐项核对生命周期中的战局、状态和元数据与采样的 `battle_identity`、`state` 和 `battle_metadata`。编队和采样的 `frame` 必须是相同的整数。普通采样还要求 `ready=true` 且 `transiting=false`。

这份冻结的 SK-5 编队只有干员 `char_1045_svash2`。每次读取的 `roster.entries` 还包含其附属的鹰 `token_10057_svash2_eagle3`。两者的 UID 必须在本局内各自稳定且互异，鹰的 `host_key` 和 `host_uid` 必须指向干员。出生前在场列表为空，出生后只包含该干员。每局单独核对出生证明 `actor_lifecycle.data_uid`、干员编队 UID 和每次命中的 `source_character_uid`。上场实例另由出生证明的 `instance_uid` 绑定各事件的 `source_instance_uid` 和首局时间线中的 `actor_uid`。编队或在场证据矛盾按读取失败处理，出生或命中来源冲突分别返回 `deployment_identity` 或 `damage_identity`。

带事件水位的 `sample` 和 `terminal` 每次都要核对本次物理读取的 `native_window_guard`。采样的进程与出生时间、战局对象、关卡、构建和时钟须与读取前后的 mark 及本次 `drain` 一致，三者的原生代次均须匹配本局。即使采样和发布同时写入同一个错误 PID，也会在首读时返回 `invalid_first_read`，在后续读取时返回 `invalid_sample_read`。

审计用生产端的 `NativeHookEventProbe._validated_publication_token` 分别校验 `before`、`after` 和 `drain` 的 `native_publication`，核对各自的整数序号和 `epoch`。读取前后的发布凭证可以不同，生产端认可的非 `sampling_checkpoint` 凭证也有效。`drain` 必须完整引用 `after` 选定的发布，即使序号相同也不能换用旧凭证。独立的 `end` 和尾段继续按各自的确认规则核验。两局反例和原件复核见离线证据的 `review_sk5_physical_pair`。

前后 mark 都须成功，要求重试的 mark 不能证明本次读取。两者的 `native_sample_request` 必须是无前导零的正 64 位无符号十进制字符串，沿同一采集流严格递增，允许跳号。每个 `sampling_checkpoint` 的 `sample_request` 还必须等于所属 mark 的请求号。无事件终态刷新和独立 `end` 不消费新请求号。编队和采样请求的对照结果见 `review_sk5_roster_and_requests`。

同一采集流按 `before`、`after` 顺序核对两局的发布。每个采样检查点的 `sampling_serial` 必须严格递增，中间经过非采样发布也要保留上个检查点的序号。令牌冒号后的数字是独立的发布序号，每份新发布都要递增。两种序号均允许跳号。采样检查点可以沿用已闭合票号，新的非采样发布必须推进票号。活动区间、事件序号和 `epoch` 不能倒退。再次选中同一个非采样令牌时，完整凭证必须相同。`drain` 只核对 `after`，不再推进序号。

每次发布必须保留同次物理采样的 `battle_identity`、`native_window_guard` 和 `battle_metadata`，包括关卡、平台和构建。审计还逐项核对所有原样复制的字段及类型，包括本次读取才有的可选字段。发布缺失身份或复制内容冲突返回 `publication_identity`。采样时间仍按原始十进制值单独核对，显示状态、行和合计按下文的转换规则核对。两局的身份反例及原件对照见离线证据的 `review_sk5_read_identity`。

当 `terminal` 采样的 `events` 为 `null` 时，审计复用本局最后一个已验证的 mark，核对进程及出生、战局对象、帧和逻辑时间。缺少守卫或绑定冲突返回 `invalid_sample_read`。刷新不推进事件序号。该次采样的 `game_time`、`rows` 和累计值须分别匹配发布水位、`native_rows` 和发布的累计值，否则返回 `sample_publication_mismatch`。尾部检查和归档均使用最新物理采样。即使两次读取同帧同值，归档 `last_sample` 沿用上次的 `observed_at` 也会返回 `invalid_terminal_archive`。

每局控制器的首击回执来自首次出现已观测伤害的发布。审计按记录的字节范围核对该次发布，要求回执的帧、`event_status` 和完整 `event_watermark` 与发布一致，回执、发布和水位的 `game_time` 均匹配已验证的 mark。缺失或冲突返回 `first_hit_proof`。两类回归见 `tests/test_sk5_data_audit.py` 和 `tests/test_ark41_offline.py`，实录对照见离线证据的 `review_terminal_refresh_and_first_hit`。

若返回大厅时 BetterBattle 仍保留战斗快照（`battle=1`），离场的 `stage` 必须与本局首击一致。`state` 为 `3`，`playing` 和 `paused` 均为 `0`，`stage_cleared` 为真，`stage_input` 和 `replay.file` 均为空。矛盾返回 `exit_snapshot`。主战局标志与伤害记录的战局编号分开核对，原有帧序、伤害计数和回家同步检查仍然适用。

每次发布的显示状态取决于 `statistics.ended`。普通采样的原生状态为 2，发布必须为 `playing`、未结束、显示 2、`recording`。终态采样的原生状态为 3，进入 `finalizing`。等待尾部确认时，包括没有新事件的刷新，仍须发布未结束、显示 2、`recording`。已结束的统计对应显示 3 和 `finished`。同一局进入收尾后不能恢复活动，刷新不能改变结束标志。冲突返回 `publication_lifecycle`。两类冲突均不签发逐局结果和 SDK 告警，实录对照见 `review_sk5_leave_and_lifecycle`。

固定 SK-5 的每次发布都要从零覆盖。仅在首击前且原生行为空时，采样中显式为 `null` 的 `global_total` 可在发布中保留为 `null`，此时显示合计 `sum_damage` 为零。缺少原生总量字段、把未知值改写为零或提前出现伤害均返回 `premature_damage`。窗口的 `rows` 由 `BattleRuntime.display_damage_rows` 从同次统计生成。离线审计复用此方法核对完整行、合计与完整性标志，包含干员、伤害、秒伤、近期秒伤、占比和分类型伤害。统计行的伤害未知时不显示该行，实测为零时保留零值行。

命中后按当前已收到的结算事件数核对物理采样、发布累计、干员伤害与 `settled_damage` 的实际扣血、有效伤害、命中数和完整性。每击扣血 153，第二击到达后为 306。无新事件的终态刷新也要核对。开场覆盖缺失仍返回 `archive_coverage`，命中后金额或完整性冲突返回 `published_damage`。每次发布都须核对物理采样、发布、水位及已验证 mark 的逻辑时间。`statistics.game_time` 缺失、非数值或与该时刻冲突返回 `publication_clock`，归档统计时钟偏离末次发布返回 `archive_clock`。

这份固定场景的每一击均为未取消、非致死的物理伤害。名义值、实际值、减伤后值和 HP 差均为 153，吸盾为零。v2 凭证中的 `Entity.ApplyModifier` 金额须与本击名义值一致，`Unit.OnTakeDamage` 回调须已返回，来源、编队 UID、目标 UID、帧、逻辑时间和受击前 HP 均须匹配本击。凭证或扣血矛盾返回 `damage_not_reconciled`。发布和归档还要核对伤害类型、减伤累计、零过量及 `partial_damage` 复制的全部结算字段。排队离场时的第二击单独核对。反例与原件对照见 `review_sk5_settlement_and_publication_order`。

每次发布和归档按当时已收到的命中与逻辑时钟，用生产 `DamageSettlement` 重算第七版结算。逐项核对 `settled_damage`、`partial_damage`、干员行的减伤前后值、减伤率、命中数、接敌与技能分项，以及干员和全队过量伤害与覆盖区间。首击前减伤值和减伤率均为未知。场景没有独立施盾事件，干员贡献 `shield_absorbed` 为零，部分统计中的施盾观察值和窗口均为未知。受击目标的吸收量由命中凭证单独核对。首击前、命中后、归档中的冲突分别返回 `premature_damage`、`published_damage`、`archive_damage`。

日志首条 `metadata`、控制器留存的 `READY.json` 和 `summary.json` 须使用同一候选提交、关卡、平台、采集后端、事件开关、路径和采样配置。事件开关只接受布尔值。连接后才补写的进程、版本和 `log_header.environment` 不参与日志头比对，启动秒沿用十进制精确比较。日志头配置冲突返回 `capture_boundary`。两个入口都核对就绪文件与控制器副本，冲突返回 `ready_mismatch`。

两种启动顺序的 `observer_ready` 都须确认伤害来源、敌人状态、减伤和技能相关能力已就绪，且没有报告错误，否则返回 `invalid_observer_ready`。普通采样和带事件批次的终态采样逐一按 `NATIVE_PC_CONTRACT.normalize_quality` 核对 `before`、`after` 和 `drain`。三处均须确认减伤和技能已就绪，伤害、吸盾、接敌、减伤和技能质量均无未知。任一处缺证或矛盾返回 `event_diagnostic`，后续统计不能补证。

空批次和独立收尾批次也要核对质量。独立 `end` 的精简边界沿用终局校验，没有新批次的终态刷新继续使用已核实的水位。上述冲突均拒绝整轮，不发出逐局通过结果或 SDK 告警。复核命令和对照见 `review_sk5_damage_projection_and_quality` 和 `review_sk5_readiness_and_capture_configuration`。

专项检查通过后，文件审计将同一份已读的 `capture.jsonl` 字节交给仓库的 `capture_battles.replay_journal`。生产归约器从原始观察重算发布统计、归档和最终摘要。回放失败返回 `journal_replay_mismatch`，不签发逐局结果或退出告警。回放消费日志中记录的 ACK 决定，不能独立证明传输成功。

最后一条生命周期观察和两份战绩写入之后，`coverage_closed` 和 `stopped` 之前，必须有且仅有一条 `lifecycle_summary`。停采状态应为 `ended`、`disconnected`、`capture_stopped`。战斗 ID、事件状态与错误、全部元数据和统计须与末局已回读的归档一致，包括尾部 ACK 和两端水位。缺失或冲突返回 `lifecycle_summary`，重复返回 `duplicate_journal_marker`。

按冻结摘要读取 `scenario.json` 的 `meta.seed`。每局开始和首击的装载回执必须同时匹配场景名、操作数和种子。同 PID 的 `coexistence/framework/logs/ArkFramework.log` 每次装载到离场之间须恰有一次 `locked=0` 且 `requested`、`applied` 均为冻结种子。离场后的 `locked=1` 不计入下一局。冲突返回 `replay_seed`。回执保存日志摘要，当前候选还将其计入证据指纹。rc.58 继续使用原封存字段集比对旧指纹，复核时仍检查日志内容和摘要。实录与反例见离线证据的 `review_publications_summary_and_seed`。

首局的 `first-operations.json` 和 `first-timeline.json` 分别与冻结场景核对 `meta.start.squad`，包括干员、等级、精英化、潜能、信赖、技能和模组。即使两份记录一致，偏离场景仍返回 `replay_squad`。关卡或操作表不符返回 `deployment_plan`。每局开始和首击的 `replay.total` 均为 2。开始时状态帧和回放帧均须早于 487，`operations` 和 `next` 均为 0。首击时两帧均须在第 487 帧部署至第 2243 帧撤退前，两项进度均为 1。回放帧不得领先状态帧。进度矛盾返回 `replay_progress`。沙箱在撤退前离场，撤退只核对计划。实录与派生反例见离线证据的 `review_sk5_publications_and_replay`。

固定的 `with-client` / `concurrent` 和 `after-arkpie` / `native-first` 配置均要求首局冻结范围内依次出现唯一的 `connected`、`observer_ready` 和 `native_pc_bootstrap`。若日志含 `observer_game_init_ready`，其 `data.pid` 必须是与本轮目标进程一致的整数。仅 `native-first` 另查 `READY.json` 写入时间是否在采集启动至首条命令之间，含两端。

启动记录须就绪、有活动观察器且无错误。启动监视须早于目标进程出生，`lease.pid` 和 `lease.created` 须与连接、`READY.json` 和本轮进程一致，`source_build` 须与客户端构建及各次事件读取一致。启动状态或进程身份冲突返回 `invalid_native_bootstrap`，构建不符返回 `wrong_source_build`。

同一记录的 `data.preparation` 须已准备、已移交、未关闭且无清理错误。`process_instance` 按整数 PID 和出生时间核对宿主，`source_build` 核对租约，`source_sha256` 核对候选脚本的 `submitted_sha256`，`dll_sha256` 核对候选 DLL 摘要。缺证或冲突返回 `invalid_native_preparation`。任一启动检查失败，均不发布逐局结果或 SDK 告警。回归见 `tests/test_sk5_data_audit.py` 和 `tests/test_ark41_offline.py`。

120 秒留存配置的大厅回执还须绑定已核验的进程出生、同轮采集 READY 的 `started_at` 与首条 `replay start scenario.json`：大厅确认后才能启动采集，采集启动后才能发出首条命令；命令时间须与首局起始时间一致，严格位于该进程出生和退出之间。冻结的 `GameStartup` 按最近毫秒取整，大厅与采集启动、首条命令比较时最多容纳半毫秒误差；READY 的十进制秒在转换为纳秒时保留精度，缺失、布尔或非有限时间均拒绝。 READY 与同轮生产 `summary.json` 的 `started_at` 必须分别为数值且精确相等：两者直接继承同一采集元数据，因此不适用半毫秒容差。核对后使用生产汇总时间判断就绪顺序；两个入口均将该汇总绑定到证据摘要并重读防变更。启动中断且尚未生成汇总时，先保留原启动失败分类。大厅位于采集启动和首条命令之间也以 `contradictory_startup_order` 拒绝。SDK 工具启动等待须为非负整数，且不长于从进程出生累计的大厅就绪用时，因此不能超出已绑定的启动和宿主预算。矛盾记录以 `contradictory_startup_order` 或 `unverified_timed_startup` 拒绝；`check_saved_run` 与退出检查 `inspect` 共用同一校验，回归见 `tests/test_sk5_controller_identity.py`。旧计时配置继续走原规则；离线派生对照不改变原实录或严格退出要求。

分类启动超时或强停之前，入口用 `birth_matches` 核对 SDK 与宿主的根进程出生，核对 SDK 声明的计划摘要及宿主声明的 SDK 摘要；可用采集回执也须匹配出生、计划和运行 ID。失配分别返回 `wrong_execution`、`evidence_binding` 或 `wrong_run_identity`。缺失、语法错误或所消费字段形态错误的可选采集回执单独记录 `missing_capture_receipt`／`invalid_capture_receipt`，不抹去已绑定的计划、宿主、SDK 摘要和原始启动失败。这些是离线复核规则，未执行新客户端，未完成真实连续三次、无损退出或正式终局验收。

两端进程身份均须包含正整数 PID（Windows DWORD，最大 `4294967295`）和正数 FILETIME（无符号64位，最大 `18446744073709551615`）；出生支持整数、十进制数字字符串及控制器的 `created` 字段，空值、缺字段、零、负数、布尔值、浮点数和超出范围的值均无效。即使宿主与 SDK 同时缺失、同为零或同样越界，也返回 `wrong_execution` 并保留原始退出结果与输入摘要。可选采集回执的 `root={}`、缺 PID／出生或无效出生记为 `invalid_capture_receipt`，已绑定的启动超时或强停分类继续保留；完整且有效、但身份不同的回执仍返回 `wrong_execution`。

同一进程同时提供 `birth_filetime` 和 `created` 时，每个已提供字段均须满足上述 FILETIME 校验，归一化后还须相等。任一字段无效或两值冲突都不能绑定身份；宿主或 SDK 返回 `wrong_execution`，可选采集回执记为 `invalid_capture_receipt` 并保留已核验的原始启动失败。单字段及双字段同值（包括整数与带前导零的十进制字符串）继续兼容。

可选采集回执的运行 ID 须为规范的小写、含连字符 UUID，计划摘要须为64个十六进制字符。空值、错误长度、非十六进制摘要及非规范 UUID 都记为 `invalid_capture_receipt`，按已绑定的三份原件继续分类，不改变累计结果的原始失败。形态合法但与原件不匹配的 UUID 或摘要继续返回 `wrong_run_identity`／`evidence_binding`。

负例可给单轮增加 `derived_directory`，指向该运行的私有文件副本。回执将其标为 `offline_derived_negative`，任何此类副本均不计作通过。本身满足完整数据门禁的对照副本返回 `negative_control_was_not_rejected`，便于识别无效的负例；未获证的来源起点仍返回相应覆盖失败。生产原件与历史失败回执只读。

结果固定标明 `actual_client_executions=0`、`consecutive_three_runs_verified=false`、`normal_terminal_pass=false`、`whole_ticket_acceptance=false`。SK-5 的逐击对账沿用 `sk5_data_audit`，成功时单列 `data_audit_intact=true`；对象根、世代、时钟、事件与尾部校验复用 `compare_pc_live_probes.read_capture`。**每局的 `source_start_verified=true` 是独立通过门禁**，要求上述两种来源证明至少一种成立；物理帧0和统计 `coverage_start=0` 均不能补足这项证明。未获证时返回1、`source_initial_prefix_unverified`、`accepted=false`、`data_intact=false`，保留逐击结果、首个 mark 和起点诊断，不生成退出告警。完整实录的 `exit_assessment` 保存本轮干净退出或已验证的 SDK 告警；限定告警仍保留 `lossless_exit_verified=false`。

缺失或无效的 `coexistence-result.json` 不会抹去已有启动失败。协调器先核对计划、宿主与 SDK 的运行 ID、出生及摘要绑定，保存三份文件摘要及原始退出结果，再分类启动超时或强停，同时用 `capture_receipt_error` 记录采集回执缺口。只有进入完整场景验收才强制要求该采集回执存在。

2026-12-13 的初版协调器 `82c99c4` 实际核对9,049个载荷文件并复核14项请求；专项307项通过、1项因符号链接权限跳过。初版曾将封存前轮 `6ed3d5c4` 计为通过、无封存时计为待定。独立评审确认其第二局虽有物理帧0，却无经审计的来源起点，故这两个完整验收结论均已被返修撤回；两局各153的对账和 SDK 告警资格继续独立保留。真实留存的 `044b2a55`、`070920b2` 也须保留启动超时、强停和根退出码 `0x00000001`，不能因没有采集回执降为笼统缺证。原初版数据与返修复核由同一[离线协调验收记录](../acceptance/local_runtime/evidence/ark41-offline-coordination-20261213.json)持有，原始服务与采集日志继续留在本机。

## ARK-39 当前 SK-5 共存配置（2026-12-12）

当前已证明两组的**生产采集与沙箱复位**：`BetterBattle.dll + web_bridge.dll`，以及再加 `damage_meter.dll`。两组均为独立新出生客户端，自动完成本地登录、部署、命中、退场、再开一局、两份独立归档和自有进程回收。但两组根进程均被强制结束，SDK 子进程均异常退出，无损退出验收未满足；整体共存结论为 **no-go**，`coexistence_go=false`、`go_configurations=[]`，暂不授予 ARK-41 执行能力。当前证据由 `acceptance/local_runtime/evidence/ark39-m1-coexistence-20261212.json` 持有；12 月 10 日的 no-go 和第 6 轮 BLOCKED 保留为历史。补齐无损退出证据后，仍须由原 Review Loop 独立验收，再由下游核对 Done 与适用配置。

| 自动组合 | 新根 PID / FILETIME 出生 | 两局首次伤害发布帧 | 各局最终 ArkPie / BetterBattle 伤害 |
| --- | --- | --- | --- |
| minimal，`42b409cd-ada6-40cc-bd7d-54bfd5796a7d` | 55412 / 134415623987078441 | 772、770 | 153 / 153；153 / 153 |
| statistics，`d4b04684-24c9-4e41-b715-f3ec8631928a` | 6164 / 134415622640007511 | 772、775 | 153 / 153；306 / 306 |

每局回放在第 487 逻辑帧部署 `char_1045_svash2` 到 `[2, 5]`；生产事件实际记录 `character_born` 于488帧、首个 `damage_settlement` 于769帧、金额153。表中的772等是首次统计发布帧，与原始事件帧分别保留。statistics 第二局还有804帧的第二个153事件；两组完整 drain 分别记录唯一序号1..10和1..11，历史写入各两次且无诊断错误。固定请求种子20261203，每组 Framework 日志均有两次同 PID 的 applied=20261203 确认，正常速度。`mode_type=0`，关卡 ID `wk_armor_5` 与资源路径 `Obt/Weekly/level_weekly_armor_5` 分别校验。旧的 `mode_type=1` 虽获插件受理，却在真实客户端加载普通关卡时失败。场景 canonical LF SHA-256 为 `785559d549fb0a8afc3fdff427fd0bbc47c8dd97ae4bd4b627095655ed7bf3e7`。当前三文件整套指纹继续命中 `native_pc/probe_native_pc.py` 的 `PC_2801_FILES`，没有更换旧客户端或修改构建准入。

固定生产采集为 rc.58，提交 `b0b2e7a4e6e31944a82a6e5226d8537334e03b84`，归档 SHA `8daa50b657ead1178dd76e693c505ba580f05e09b4d81928df76cf38499f8f42`；Framework 仍为 1.0.0、源 pin `a2ae65f37282c9ba2d64b759ce918ecaa82be87d`、归档 SHA `34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838`。确切插件、客户端、计划、采集日志、回执与归档摘要均在新证据索引；没有使用 Framework Collector 代替生产 ArkPie。

实测启动顺序为 `framework_phase=with-client`、`framework_method=remote-thread`、`preload_order=concurrent`，并要求 `require_checkin=true`。Framework 与 SDK 从本轮 owner 出生回执开始，Framework 必须给出同 PID/出生、非 watch 的 phase4 `framework_ready`；SDK 业务就绪仍须与 ArkPie 预加载回执匹配。真实服务必须在根出生以后依序完成 login、syncData、syncStatus、checkIn，且 BetterBattle 处于空闲，才允许启动回放。

这次交接的固定共存预算为观察145秒、owner155秒、生产采集110秒、SDK 并发脚本启动 RPC20秒。两个成功 RPC 实际用时171/172毫秒，均未触发计时器；加大预算本身不授予通过。普通 SDK 路径继续使用原25/35秒观察、45秒owner和默认RPC8秒，原85/95秒的历史诊断组合也保留。本轮接入已实测的固定配置，不重放旧失败、不继续扩大超时或恢复过期管理员会话。

rc.58 的 `native_session` 标识进程/出生，`session`、`battle_id` 和统计 adapter session 标识战局；不得把战局字符串当成进程键。每局继续冻结日志边界、核验命令新鲜度、独立范围和帧/事件水位。退场后插件可能保留 `battle=1` 的上一局快照：此时必须同时有本次 `返回 home` 回执、结束状态、停止播放、清空关卡输入/回放、匹配上一战局计数和新的本地 syncStatus；单独的 `ended` 或伤害计数均不放行。第二局必须具有新的 battle ID。

冷客户端若明确报告同出生的 ArkPie bootstrap ready 与 `field_table_missing`，协调器仅可在冻结的 SK-5 上进入一个无部署的空场景，等生产 READY 后退场。该预热不计入测量轮次；已有 READY 直接使用，错出生、繁忙场景、未知缺件、场景摘要变化或不完整回执都拒绝。`tests/test_cold_scene.py`、`test_client_session_contract.py`、`test_local_scene_sync.py` 和原共存/宿主测试固化这些条件。

最小重建沿用下方本地服务与 SDK 准备流程，但先用匹配的 manifest 和满配合成账号：

```powershell
# 在本机准备好已核验的 Java、MySQL/服务归档、manifest 与 dispatch 构建。
# $serviceRoot 为新轮目录；账号路径由本次服务输出，不写入公开材料。
python -B -m acceptance.local_runtime.serve --java $java --inputs $inputs `
  --resource-manifest $frozenWindowsManifest --run-root $serviceRoot `
  --protocol-fixture --test-account-profile --hold-seconds 600 --stop-file $stopFile
```

另一个终端在本次服务就绪后，先把场景写为本轮独立的 UTF-8/LF 副本，避免把 Windows 检出的 CRLF 字节当作固定 LF 摘要：

```powershell
$scenarioCopy = Join-Path $serviceRoot 'ark39-sk5.json'
$text = [IO.File]::ReadAllText('acceptance/local_runtime/scenarios/ark39-sk5.json').Replace("`r`n", "`n")
[IO.File]::WriteAllText($scenarioCopy, $text, [Text.UTF8Encoding]::new($false))
if ((Get-FileHash -LiteralPath $scenarioCopy).Hash -ine '785559d549fb0a8afc3fdff427fd0bbc47c8dd97ae4bd4b627095655ed7bf3e7') { throw 'Scenario changed' }
```

将以下对象写为 UTF-8 `$coexistenceSpec`，其中 scenario 填入 `$scenarioCopy` 的实际路径：

```json
{
  "variant": "minimal",
  "require_checkin": true,
  "preload_order": "concurrent",
  "framework_phase": "with-client",
  "framework_method": "remote-thread",
  "candidate_archive": "<ArkDPS-1.0.0-rc.58-win-x64.zip>",
  "framework_archive": "<ArkFramework.zip>",
  "scenario": "<本轮 canonical LF 的 ark39-sk5.json 路径>"
}
```

```powershell
python -B -m acceptance.local_runtime.prepare_sdk_route --local-service $localService `
  --synthetic-account $account --dispatch-build $dispatchBuild --ttl-seconds 900 `
  --observation-seconds 35 --coexistence $coexistenceSpec
# 依次执行新输出的 preflight_command 与 execute_command，后者使用正常 UAC。
# 完成后请求本次 stopFile，确认 service-receipt 的 cleanup_confirmed。
# statistics 组合只将 variant 改成 statistics，并重建服务、账号和计划。
```

manifest-only 路径接受当前客户端缓存清单 SHA `7a5a871211f06f0e5372b895d0a8780c383ff518f4b495676466c174a2a00a23`，公布资源版本 `26-12-04-09-50-50-85827892`；未知摘要或与 JSON versionId 不一致都拒绝。它不能与资源 overlay 参数混用，也没有放宽旧版 overlay 的独立校验。该配置依赖已有本机缓存，普通宿主网络存在，不能扩称完全离线。

实际本地服务目标由各轮服务回执、冻结路由及访问日志交叉核对：minimal 为 `http://127.0.0.1:29001`，statistics 为 `http://127.0.0.1:40228`。各自的 gs 为该 origin，u8 为 `/u8`，Windows 版本为 `/config/prod/official/Windows/version`，资源为 `/assetbundle/official`。两组各在根进程存活窗口内记录了 HTTP 200 的 POST `/account/login` ×2、`/account/syncData` ×2、`/account/syncStatus` ×3、`/user/checkIn` ×1；按本轮 SDK 消费证据关联到相应客户端。公布路由不证明每项资源都被请求。脱敏证据仅保存固定路径和计数，不导出查询参数、请求正文或账号。

两份原宿主回执的 `network.ipv4_reads=0`、`ipv6_reads=0`、`targets=[]`，因为 SDK 路径没有执行宿主 TCP 采样。原 `coverage` 文案描述采样方法，不能作为已采样的证明。**本轮宿主 TCP 对端未采样，其余外联目标未知**；UDP/DNS、共享服务与采样间流量也未覆盖。上述回环服务事实不能推出无其他外联或断网能力。新回执明确标记此观察范围，原始日志保持不变。

本轮交付只读已有实机记录，没有再启动游戏、申请 UAC 或操纵桌面。完整账号、私有服务日志、产品备份和原始抓包仍留本机，只提交脱敏事实和摘要。交接包的双击入口仅做过预检；通过证据来自已记录的批次执行器，不能伪称从整理后的入口重跑过实机。

边界与稳定性：只计 `assisted=false` 的上述两组；人工辅助的 `1ff7824c` 保留为诊断对照，不计自动采集与复位证明。最后四次尝试仍包含 SDK 启动取消/根退出和 Framework 就绪前早退，不能保证一次冷启动成功。早期 `d8f68b79` 遗留 SDK 子进程的失败回执不改写，独立清理记录确认 PID45352、子进程及对应监听已消失。两组的采集线程正常停止、两份历史齐备、控制器均退出0、Job 通知/累计/已确认数均为2、活跃数为0；这些分别证明数据保留、辅助进程完成与进程回收，不证明无损退出。

| 组合 | 根进程结束方式 / 退出码 | SDK 子进程 / 退出码 | 退出结论 |
| --- | --- | --- | --- |
| minimal | owner 保留启动句柄调用 StopRoot，`forced_root_termination=true` / `0x00000001` | PlatformProcess.exe，PID12484 / `0xC0000005` | 回收已确认，无损退出未验证 |
| statistics | owner 保留启动句柄调用 StopRoot，`forced_root_termination=true` / `0x00000001` | PlatformProcess.exe，PID20652 / `0xC0000005` | 回收已确认，无损退出未验证 |

owner 未向这两个 SDK 子进程请求终止；访问冲突发生在强制结束根进程之后，原因及插件归属尚不明确。原 `host-process-check.json` 的退出码0和原 `runtime_ready=true` 保留为历史值。修复后的 `Get-ObservationExitCode` 重放两份原记录均返回1：任何已知异常进程退出不能继承控制器的0；共存运行还必须有根和全部已观察子进程的完整零退出码、非强制结束及完整进程回收，才允许成功。新的 `process_shutdown` 同时报告 `status`、`reclamation_confirmed`、`lossless_exit_verified` 与异常 PID/退出码。普通 SDK 的有界强制收尾仍单独记录为 `forced_stop`，不授予无损退出；已知子进程崩溃同样失败。

当前首个未满足边界是无损退出。下一最小实验应先定位固定客户端支持的正常退出入口与时序，在自有非游戏 Host 核验退出观测，再为两个插件组合各安排一次有明确退出路径差异的新计划观察。保留本次失败，不重复相同强制终止组合或延长超时。本次返修只重放原记录，没有新增实机退出证明。

BetterBattle 的 FinishGame 改写仍然存在：两次沙箱离场/复位通过，`normal_terminal=unverified`，没有验证正式结算、完全断网、卫戍或 Frida 后端。两组第二局归档的 `initial_boundary` 均为空，`initial_boundary_diagnostics.last_rejection=events_precede_initial_boundary`；首采样可能在帧3/4，不能从当前伤害一致推定每局具备严格零帧前缀。证据保存了各局初始边界与最终计数/ACK状态，ARK-41 必须继续按原门禁核验，不能把本次采集与复位事实当成整体共存或完整场景覆盖通过。ArkPie 与 BetterBattle 数值相同只是本次可见采样的交叉核对，两者部分共享游戏伤害来源，不能充当独立金额正确性证明。第二局退场异步执行，statistics 的306是两次攻击的累计值，连续快照不能相加。严格完整闭环、更多轮次和冷启动可靠性继续由下游分别验证。

## ARK-39 历史本地账号与 no-go 记录（2026-12-10）

本节保留原调查语境，当前正向能力以同页上方2026-12-12节和新证据索引为准。

当前游戏能力结论为 **no-go**。同构建的本地 SDK 正向对照成立，生产 ArkPie、SDK 和 BetterBattle 的完整组合尚未取得真实部署/命中。证据索引为 `acceptance/local_runtime/evidence/ark39-m1-coexistence-20261210.json`。下列账号配置成功不授予战斗共存能力，附加 `damage_meter` 的对照仍以基础组合通过为前置。监督于16:12Z明确要求完成普通 fixture 控制后，将负面调查、账号配置和守卫一并交原 Review Loop 判断交付范围；该交审不把 no-go 改成正向能力，也不由作者手工 Done。

本轮新增的 `serve.py --test-account-profile` 必须与 `--protocol-fixture` 一起使用。它在真实首次 `/account/login` 把 `data/defaultSyncData.json` 写入账号后、服务释放给游戏前应用配置；每次重建新数据库和合成账号均执行相同过程。只接受本轮回环服务、唯一合成号码及匹配 UID/secret。先私有备份，再以旧文档 SHA 和 UID/号码为条件事务更新，通过 MySQL UTF-8 标准输入发送大 SQL，账号全文不进入进程参数。

固定表实际生成 438 个可获得非 TOKEN/TRAP 干员、904 个合法模组槽、228 个真实 guide 相关故事标记、3484 个解锁关卡与 346 类常用材料/经验物品。玩家等级 120，最大 AP135，信赖点 25570；精英/等级按各角色阶段上限分布为 0/30×17、1/55×17、2/70×62、2/80×201、2/90×141。技能、专精和模组取各自真实表上限，INITIAL 模组为 1；阿米娅异格从 `buildinPatchMap[base][template]` 取合法 #2 皮肤，并保留原 tmpl schema。已有 instId、编队引用和相关 building/charGroup/dexNav 结构保持一致。资源使用有限测试量，龙门币一千万、合成玉十万、常用材料/经验各9999。

主线进度按固定上游 Admin 的规则仅取 `main_` 前缀、排除 `#` 的已清关普通主线；实际为 `main_17-17`。`stageType=MAIN` 还包含 `tr_28`，不能据此选最大值。真实固定表验证了全角色生成、幂等及拒绝 `tr_28`；对应教程与变体负例、异格皮肤层级、缺失模组、非法数值和大 UTF-8 SQL 参数边界由 `tests/test_local_test_account_profile.py` 固化。

每轮 `private/` 保留 `profile-before.private.json`、生成目标 `profile-after.private.json`、实际数据库 `profile-db.private.json`、实际 HTTP `profile-sync.private.json`、同步后的数据库 `profile-db-after-sync.private.json` 及 `profile-restore.private.sql`。公开 `test-account-profile.json` 仅含计数、表摘要和校验结果。恢复时先安全停止自有客户端写入，核实同一 DB 实例和唯一 UID/号码，再通过该实例原有 mysql defaults-file 与标准输入执行私有 restore SQL。它不适用于其他账号或另一个新数据库；备份及恢复文件不上传。数据库和 HTTP 按真实表独立校验并比对配置投影，动态时间戳/协议昵称不参与幂等判定。

真实正向对照 `862ed33c-c435-414b-8bc8-80141dfdecf2` 的新根 PID2472（出生 UTC15:53:02.0921856）消费了已配置账号的 LoginResponse/SyncDataResponse，随后 PlayerReady → HomeRequested，最终 `runtime_ready=true`。宿主与 SDK 退出判定均为0，Job 通知/累计/已确认进程均为2，活跃数0；服务和数据库确认清理。根由有界 owner 正常权限强制收尾，随后 PlatformProcess 子进程 PID2568 以 `0xC0000005` 退出，未向该子进程请求终止。不能把这个结果叫作无损停止或正常终局。

固定当前候选为 rc.58（归档 SHA `8daa50b657ead1178dd76e693c505ba580f05e09b4d81928df76cf38499f8f42`），生产 ArkPie DLL SHA `404a2a6f3789929d3e230aa6fe8d9bc5a893048106853b2fa48c3fa558c01f10`；Framework 1.0.0 归档 SHA `34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838`。最小插件仅 `web_bridge.dll` + `BetterBattle.dll`；第二组再加 `damage_meter.dll`。候选、依赖、插件和场景全部复制到新轮目录并进入冻结计划摘要；生产采集使用该候选包的 Python/collector/ArkPie，保持原构建、覆盖及 ACK 守卫。

复现先按下一节重建固定本地服务，在 serve 命令追加 `--test-account-profile`。将以下 JSON 的归档路径替换为已核验的本地副本，写入自己的 `$coexistenceSpec`：

```json
{
  "variant": "minimal",
  "candidate_archive": "<ArkDPS-1.0.0-rc.58-win-x64.zip>",
  "framework_archive": "<ArkFramework.zip>",
  "scenario": "acceptance/local_runtime/scenarios/ark39-sk5.json",
  "preload_order": "native-first",
  "framework_phase": "after-business",
  "framework_method": "remote-thread"
}
```

```powershell
python acceptance/local_runtime/prepare_sdk_route.py --local-service $localService `
  --synthetic-account $account --dispatch-build $dispatchBuild --ttl-seconds 1800 `
  --observation-seconds 35 --coexistence $coexistenceSpec
# 使用新输出的 run_root / plan_sha256 做 PreflightOnly，再经仍有效的既有管理员桥提交。
# 不复用旧 TTL 或身份；执行入口发现任何既有游戏即拒绝，不附加或关闭它。
```

共存专用观察预算85秒、根 owner95秒；普通 SDK 路径仍为35/45秒。辅助控制器在出生前武装，只接收原 owner 的 PID/出生并重复核验。它早期预加载生产 DLL，等真实本地业务就绪再通过固定官方加载器启动 Framework，随后才初始化生产采集。实际部署/命中、离开/再开两局以及无重复事件必须另行核验原始事件、逻辑帧和战局范围；正伤害发布仅是控制器触发条件，不是最终 go。

PR #107 的每轮重放先冻结生产日志字节边界和所有已见 session/battle_id，再发出命令。请求消费后须取得新鲜稳定快照，同时满足 `ok=1`、`录像回放已装载：scenario.json，...`、主战局 `battle=1`、`phase=replay`、`replay active=1 file=scenario.json`，并分别校验两个关卡字段：独立行的 `stage_input` 等于场景 `meta.stage_id`，主战局行的 `stage` 等于场景 `meta.start.path`（上游 `StageData.levelId`）。固定 SK-5 分别为 `wk_armor_5` 和 `Obt/Weekly/level_weekly_armor_5`，不可混比；缺失或重复的 `stage_input` 行也不放行。`tests/test_local_coexistence.py` 从固定场景读取输入，以相同双字段格式覆盖两轮成功、错误关卡 ID、错误资源路径及缺失/重复行。保留该启动快照，仅消费字节边界后的完整生产发布；发布时间与原始 observed_at 均须晚于命令，session 必须属于当前 PID/原生出生，session 与 battle_id 都不能来自启动前或上一轮。样本帧及事件 watermark 帧须落在本轮启动与命中时的活跃回放快照帧之间，watermark 序号须为正。失败回放、另一关卡和第二轮启动前的其他战局命中均不能借作本轮证据。

两次 `leave` 均须等到本次请求消费、命令发出后新写入的 `ok=1` / `已离开本地战斗，返回 ...` 与主战局 `battle=0` 同一稳定快照。伤害行的 `battle` 是统计编号，不能作为离场依据；旧快照、失败结果、未消费请求及截断写入均不放行。`coexistence-result.json` 的 rounds 保存启动/命中快照、日志边界与发布位置；sandbox_leaves 绑定同轮 session、battle_id、命中帧及本次离场命令/快照，只有两次确认后才记 `sandbox_leave_observed=true`。这些关联仍是控制证据，不能替代原始部署/命中事件、覆盖和去重验收。

宿主收尾先发布含当前 run_id / plan_sha256 的私有 `coexistence-cancel.json`；即使还未写出 `root-created.json`，等待中的辅助控制器也会产出取消失败回执并关闭运行时。宿主等15秒后仍未退出时，仅用保留的本轮启动句柄终止该辅助进程，再等5秒确认；强制收尾仍记失败。取消发布失败也继续回收，未确认退出则不主动释放辅助进程句柄或启动锁。

Windows 会在宿主退出时释放文件锁，因此仅保留句柄不足以保护下一轮。现有启动锁 `runs/.m1-host-direct.lock` 现在同时持久保存 SDK/共存辅助进程登记：Start-Process 前 Flush(true) 写入 pending，取得原启动句柄后记录 PID/原生出生。下一轮在独占锁内逐个查询；同一出生仍活跃或无法查询时拒绝启动。已退出、PID 不存在或 PID 已复用且出生不同才可清空登记并继续。Dispose 和宿主退出均不主动抹除登记；pending、截断或不合法日志保持拒绝，不能以删除锁文件重试。此类不确定启动需先按原轮次私有回执和真实进程身份确认自有辅助进程退出，保留原日志，再在独占、已确认空闲的环境修复登记；不得按进程名杀进程或自动清除未知记录。后续运行须重新冻结更新后的 owner/native 文件。

`tests/test_local_coexistence.py` 和 `tests/test_sdk_host_verdict.py` 覆盖上述边界，含两轮真实日志读者的合成正负例、普通自有 Python 辅助进程无根取消，以及真实 Windows 锁/辅助进程在宿主实际退出后的拒绝与恢复。后者只注入终止未确认分支，不声称实机发生同样故障。离线/非游戏检查不改写既有实机 no-go，不授予部署、命中或真实沙箱复位能力。

真实失败分别保留：SDK 就绪后官方 window-hook 等待超时；remote-thread 返回 `entry_did_not_complete`、线程值 `0xDEADC0DE`、阶段0/模块0。较早顺序曾让 Framework 达到 `framework_ready`，日志确认基础插件启动，但随后 SDK DLL 加载失败。SDK-first 则未确认 ArkPie 映射；native-first 的后续轮次确认 Gadget 映射后仍在认证端点就绪处超时。延后生产采集初始化也未解除这一边界。结果不能归因为已证实的 ACE 拒绝，更不能通过改 ACE、手工映射或通用执行器规避。收尾改为一旦自有根退出便立即产出失败回执，宿主不能用 SDK 局部成功掩盖共存控制器失败。

后续 `852c5d29-cc07-4ecf-87bc-aeff83ad4fbc`（PID37064，出生 UTC15:57:04.1942277）已越过上述 SDK 端点，在生产 ArkPie 早期预加载后实际消费本地登录/同步并请求首页。此时尚未初始化生产采集，官方 remote-thread 仍返回阶段0/模块0及 `0xDEADC0DE`，故 Framework 启动是该轮首个确定失败点。宿主和 SDK 最终退出判定均为1；不能从业务阶段已就绪改写最终 `runtime_ready=false`。再试 window-hook 的 `c711eea5` 在 SDK 端点处先超时，未执行 Framework，不能算该顺序下新的 window-hook 结论。各轮原始失败与未执行项分别保留。

当前解除条件是固定构建下正常 SDK、生产 ArkPie 与框架启动的可支持组合；如必须更换固定框架材料，需要明确产品取舍。下一次实验只围绕首个启动边界，不能从更换游戏版本或改写成功回调取得 go。尚无部署/命中、统计插件对照或沙箱复位证据；BetterBattle 对 FinishGame 的改写明确保留，正常终局和 M2 全断网均为 unverified。

### 普通官方 Host 控制（16:24–16:25Z）

新下载的同 pin 官方源码 ZIP 通过 CRC 校验，并按固定 `.gitattributes` 规范化后与 Git tree `838f0fb3` 的4218个 blob 逐一相符；归档原字节 SHA 为 `2e51dbf8fefb32306a3e912fae78ed2812eb9b986dbe8dfc8a069866141e306b`。旧的无效源码 ZIP 未使用。工作区过长路径和 MSVC 936 代码页两个准备问题分别通过较短自有目录和私有构建参数 `/utf-8` 排除，没有改官方源码。使用 CMake3.29.5/MSVC19.41，Release/x64、并发2，仅构建 `ArkFrameworkHost` 及它声明的依赖。

两个新 control 目录各复制11个原发布 Loader、根 DLL 和插件 DLL，只额外加入同 pin 的 Host（SHA `030a50f53b1b419f4f038e1876aa527e23fa11ed4b8828980646e696708ed442`）；构建产生的 ArkImGui/damage_meter 未覆盖发布字节。普通权限的官方 `--self-test --timeout-seconds 25` 对 remote-thread、window-hook 各实际执行一次，均返回 `self_test_rendered_and_exited`。remote-thread 的 Host PID30624 出生16:24:42.6507115Z，phase4；window-hook 的 Host PID24748 出生16:25:18.9696412Z，phase2。两轮 Host 均约13秒自退、退出码0，Loader退出码0，无强制清理，所有固定文件摘要在执行后仍相符，最后无本轮进程残留。

完整官方回执、PID/出生/映像/退出和构建摘要在 `acceptance/local_runtime/evidence/ark39-loader-control-20261210.json`。这只证明该机器上固定加载器/依赖可作用于自有 D3D11 Host。日志中 BetterBattle 因 Host 没有 IL2CPP 而等待导出，是非游戏环境的正常限制；合成 Damage Meter 输出不能替代生产 ArkPie 或真实部署/命中。原852c5d29的 phase0/module0/0xDEADC0DE不改写，不据此确认 ACE 原因；本轮没有启动、附加或结束任何游戏，没有新UAC。

下一步选择为向上游索取当前构建支持的普通启动流程及有界阶段/错误诊断，而不是重复不变组合或假设存在新 release。[上游支持草稿](ark39-framework-support-draft.md)仅供审阅，未实际发消息或创建 Issue。普通 fixture PASS 和 no-go 报告被接受均不能授予 ARK-41 实际能力；下游仍须检查适用版本的真实正向 go。

## ARK-46 四人固定模板的实机读取结果（2026-12-17）

**本次四人逐条读取配置不可用，完整世界回放尚未验证。** 专用本地 CN PC 2.8.01，资源版本 `26-12-04-09-50-50-85827892`，服务版本 `7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62`。同一份四人录制和配套计时文件核对通过。[只读摘要](../acceptance/local_runtime/evidence/ark46-four-player-reader-20261217.json)列明录制、计时、初态及回执集合的 SHA-256。

| 检查项 | 观察结果 |
|---|---|
| 固定输入 | 3,541 条原始记录，只有一次初始化。四个席位各有 87、88、87、87 条棋子配置，合计 89 个不同干员 ID。条目数不能推断上场人数。末尾 1,139 字节初态按原样摘要保存，未解释棋盘含义 |
| 首次 STEP 之前 | 初始化在原件第 3 条，首次 STEP 在第 14 条。按本地服务保留的顺序，中间有 7 条棋盘状态。按录制首次收齐时间相隔 9.99208 秒，按每条 100 毫秒调度相隔 0.8 秒 |
| 实机输入 | 本配置只取初始化与 STEP 共 44 条，逐条核实操作码、次序和原载荷。客户端 29.538 秒进入大厅，初始化已完整读取。读取序列第 2 条即首次 STEP，报 `system error`，剩余 42 条未执行 |
| 首败与回收 | 同轮留有崩溃记录，原因未知。主进程被强制结束，有一项后代进程身份未能核实。服务与数据库监听已回收，整棵进程树的回收未获确认 |

本次实际读取没有发送完整的录制时序，也没有运行世界时钟。七条棋盘状态和时序差异是复测条件，现有材料无法确定它们与崩溃的因果关系。没有观察到准备、交战、再次准备或第二次交战，未核实玩家归属和回合切换。不得据此启动 ARK-47。下一步先用支持该四人格式的读取器单独复核首次 STEP，再用同一模板、完整消息顺序和原始时序验证世界回放。跨大局仍需同一份连续录制及配套计时文件。

### 复核原始材料

在仓库根目录用下列命令复核持有人本地保留的四人录制、计时文件、原始运行目录及同轮服务回执。命令不启动游戏、服务或采集器，不输出玩家资料。仅持有录制和计时文件时可以独立使用第一条命令核对模板。第二条命令还会核对原件与本次逐条读取的对应关系，以及同一进程、启动计划、服务与首败。回执集合摘要固定了本次检查的九份文件。不得用新采样覆盖旧记录。

```powershell
$RecordingHash = '06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd'
$ReceiptHash = '1213a959349e46a4cda149dc22382f00bbd23c66fb09fddd456fe526b9695fae'
python -B -m acceptance.local_runtime.siege_template --recording $Recording --timings $Timings --sha256 $RecordingHash
python -B -m acceptance.local_runtime.siege_read_receipt --recording $Recording --timings $Timings --sha256 $RecordingHash --run-root $RunRoot --service-receipt $ServiceReceipt --receipts-sha256 $ReceiptHash
```

复核命令成功只表示重现了这次失败记录。原始文件仅保存在测试机。摘要中的 `no_go_direct_reader` 仅适用本次逐条读取路径。普通关、官服采集和其他四人配置都单独判定。

## ARK-46 四人录制与发送格式核对（2026-12-14）

录制文件按「操作码、载荷长度、载荷」保存。服务端 `AutoChessBattleServer.Encoder` 发送「载荷长度、操作码、载荷」。前两个字段都是大端 32 位整数，长度只计载荷。此前按文件顺序计算的 `6d173001…` 仅能核对过滤后的录制内容。不要把它当作发送摘要。

按下方四人新录制的两条离线命令复核时，`probe_siege_loader.py` 会在 Netty 内存通道中运行固定版本 JAR 的调度器和编码器。在每个 100 毫秒时点前 1 纳秒检查无提前发送，到点核对一帧及完整载荷。脚本将 Java 结果与 Python 的固定时钟结果逐项对照，摘要不符则返回失败。采集完成时钟由 Python 单独复算。

已选定的四人录制含 3,541 帧。两种时钟各保留 2,390 帧、394,661 字节。未改写身份时，发送字节的 SHA-256 均为 `27fb2c7679e1812750f05f692a0b2fa1698c58aea9ef0bc237909fa5023b9a04`。未打开网络监听，未运行游戏。实际请求应答、身份替换、客户端消费、两次交战及生产回调仍须另验，ARK-47 不能据此放行。

## ARK-46 离线跨轮与回放时钟对照（2026-12-13）

本轮只读已有材料，没有启动游戏、弹 UAC、增加超时或修改系统配置。离线可完成项已完成；**4p 仍未验证，`go_configurations=[]`**。启动超时根因及真实回放仍受阻。证据见 `acceptance/local_runtime/evidence/ark46-offline-comparison-20261213.json`；下节四次实际失败与更早离线结果均保留。

`audit_startup_receipts.py` 逐轮验证计划摘要、PID/出生、宿主回执摘要、冻结代码/二进制、服务绑定和清理回执，输出字段白名单，不输出账号、路由凭据、本机绝对输入路径或原始日志。Windows 反斜杠路径先归一化，代码集合不能为空；否则空集合会掩盖不同代码。七位 .NET 时间戳在服务年龄比较中保留到微秒，进程及残留清理边界保留整数 FILETIME 的 100 ns 精度。

| 主线轮次 | 固定组合 | 脚本创建 | 本地就绪后的结果 |
| --- | --- | --- | --- |
| `16d2418e` | 最小两插件 | 20,000 ms 截止取消 | 未进入采集 |
| `e72cfbd2` | 最小两插件 | 20,000 ms 截止取消 | 未进入采集 |
| `42b409cd` | 最小两插件 | 171 ms，未触发截止 | 已有两局普通关采集 |
| `d4b04684` | 另加统计插件 | 172 ms，未触发截止 | 已有两局普通关采集 |

e72cfbd2 与 42b409cd 的冻结采集代码、宿主代码、17 项客户端、Python、Gadget、服务端、资源和路由路径形状相同；不能用插件组合、输入版本或更长时限解释一成一败。16d2418e 仅有后续战局归属及正样本校验函数的代码差异；创建脚本失败时尚未调用这些函数，不能把它认作启动恢复原因。附加统计插件是独立对照，也不能据两轮成功推定它修复启动。本票四次失败的私有包装器差异逐项保留，没有将它们冒称完全相同的执行代码。

八个给定轮次自身的根及已记录子进程区间没有互相重叠，**但不能据此推定机器空闲**：被排除的 d8f68b79 留有 PID45352，出生于 23:02:49.8433379；23:31 的清理核对了父 PID、映像与同一出生，并复核进程/子进程/51914 端口释放。该残留覆盖上述四个主线成功和失败轮次，本票四次失败均在清理之后。它不是现有证据中已证实的单一失败开关；其他未记录进程、CPU、加载器锁、原生栈和具体阻塞 IPC 仍未知。服务创建至根出生的间隔也不同（主线约 203–336 秒，本票约 24–41 秒），只是一项时间差异，不是增加等待或改动时限的依据。

归零与正常退出分开：八轮根均被强制收尾、退出 1；七个已记录 SDK 子进程随后约 277–350 ms 以 `0xC0000005` 退出，时间先后不证明因果。八套所选服务的 Java 退出 1、MySQL 退出 0，虽均记录监听清空。下节“退出 0”指 Python 服务协调器，不是底层 Java 的正常停机。异常退出判定由 [PR #107](https://github.com/ChildeRolando/ArkDPS/pull/107) 负责，本票不重复修改共享宿主或 SDK 启停流程。

原 4p 样本与时间侧录在两个无等待的虚拟时钟中，均按相同顺序交付 **2,390 条过滤后消息头**，顺序摘要相同；未向任何真实客户端交付。

| 对照点 | 原捕获完整帧可用时间 | 固定每条 100 ms |
| --- | --- | --- |
| 全部消息跨度 | 3,102.871137 秒 | 238.9 秒 |
| 首条 STEP（过滤后下标 8） | 9.99208 秒 | 0.8 秒 |
| 最大相邻间隔（下标 546→547） | 56.796608 秒 | 0.1 秒 |

固定调度有 2,386 条早于原时钟、3 条晚于原时钟；原时钟有 51 对相同截止时间，仍须保持消息顺序。实际样本的 13 项负例覆盖错误摘要、载荷截断、完整尾帧删除、时间帧缺失/换序、TCP 缺字节、侧录 JSON 截断，以及两种时钟的缺投递、换序和倒退，全部拒绝。允许原始 TCP 段捕获顺序变化与拒绝应用消息换序是两件事。虚拟时钟不解析 STEP 含义，不将它认成回合，不代替逻辑时钟、应答或生产回调。

复跑时只读本机私有清单及原样本，清单不要上传。每次运行 `audit_startup_receipts` 都要为 `--output`（`$startupSummary`）指定一个尚不存在的文件。若目标已存在，包括指向原始回执的硬链接，命令会报错退出并保留原文件。

```powershell
python -m acceptance.local_runtime.audit_startup_receipts --manifest $privateManifest --output $startupSummary
python acceptance/local_runtime/inspect_siege_replay.py --recording $recording --sha256 06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd --timings $timings --output $clockSummary
python -m pytest tests/test_siege_replay_inspection.py tests/test_startup_receipt_audit.py -q --assert=plain
```

下一次获准实机时，先在相同最小组合和原时限下，为 attach/create_script/load/RPC 增加被动操作时间与阻塞点证据，对照成功和失败会话，恢复最小脚本与 SDK 就绪；不以继续放大时限代替定位。随后固定同一 4p 字节、身份替换、过滤和实时应答，只切换调度时钟。最早有明显差异的对照点是首条 STEP 的 0.8 秒与 9.99208 秒，先核实解析、真实阶段和逻辑时钟，再延伸到两次真实交战。当前资料不支持将创建脚本超时与后续回放时序差异归为同一根因。ARK-47 继续同时要求 ARK-41 完成和确切配置真实 go。

## 历史：ARK-46 资源交接后的真实启动边界（2026-12-12 夜至 13 日）

主线资源交接已经满足，空闲、启动锁、17 项客户端输入均重新核实；新建正常 UAC 的一次性管理员探针也通过。**当前阻塞已不是缺少独立运行入口或管理员会话，而是真实新进程的 Frida `session.create_script` 超时。4p 未获得 go，客户端对录制的兼容性仍未知。** 公开摘要为 `acceptance/local_runtime/evidence/ark46-4p-handoff-20261212.json`，下节 b60384b 的离线结果及更早 PR #105 均保留为历史。

本轮使用交接材料 `ark39-direct-20261212` 的源码快照私有副本，以及各轮新服务、合成账号、冻结计划和输出。客户端三文件、17 项输入、准备好的 Python 文件及原 SDK 探针与此前成功轮 `42b409cd-ada6-40cc-bd7d-54bfd5796a7d` 一致；资源清单匹配 `26-12-04-09-50-50-85827892`（SHA-256 `7a5a871211f06f0e5372b895d0a8780c383ff518f4b495676466c174a2a00a23`）。没有改主线源码、客户端文件、全局路由或安全配置。

准备的卫戍解码探针仅计划在真实本地 HomeRequested 后调用原托管数据读取器，区分 JAR 加载与客户端解析；未触及 battle、伤害或就绪标志。四轮均在它执行之前失败。原始样本、账号、日志和未执行的实验脚本均留本机，公开摘要不包含其内容。

| 新客户端 PID | 轮次 run_id | 实际首个失败边界 |
| --- | --- | --- |
| 47176 | `706eca16-49d7-462d-a2ea-3ce206b2abeb` | SDK `session.create_script`，8 秒截止触发，8,016 ms，OperationCancelledError |
| 7648 | `070920b2-ec60-49dd-936d-acef67481f2b` | 改用既有 20 秒加载预算，仍在创建脚本时超时，20,016 ms |
| 46196 | `71b1b3bf-c0ff-4e0e-8c28-90b0a9240c64` | 加入已验证的最小 Framework＋ArkPie 启动组合；Framework 确实 phase 4，但 SDK 创建脚本仍在 20,000 ms 取消 |
| 53640 | `6a919055-1803-4545-99d8-8808216cec6c` | SDK 之前先创建只返回 PID 的最小脚本，该 `session.create_script_minimal` 也在 20,000 ms 取消 |

四轮 Gadget 加载与认证租约均达到 ready，但观察脚本尚未创建，`runtime_ready=false`。最小脚本不读取样本且也未创建成功，因此本轮没有执行卫戍解码或回放，不能把失败归因为 4p 协议。Framework/ArkPie 对照未发出任何普通关启动、预热或回放命令，也未启动生产采集线程；Framework phase 4 不等于真实生产回调已验证。底层脚本会话超时的根因尚未定位，不推定为安全组件或特定版本缺陷。

前两次预检另遇到继承环境中大小写重复的 PSModulePath，修正子进程环境后用 `Get-Command Get-FileHash` 及后续四轮预检确认恢复；这两次没有启动游戏。六套独立服务均完成认证、协议、资源及测试账号检查，并以退出码 0 清理，监听清空。四轮主进程按原句柄确认退出，Job 的累计数与通知数一致、活跃数为 0；清理错误为空。四轮根均由宿主强制收尾、退出码 1，后三轮 SDK 子进程随后以 `0xC0000005` 退出，原因未知；资源排空不等于正常 SDK 停机。收尾复查无游戏、框架或本地测试服务，启动锁可独占打开，17 项文件重算摘要不变。产品 HKCU/LocalLow 备份保留在各轮 `private/private-backup`，没有自动回滚共享状态。

验收状态：版本与输入固定、实际启动失败及替代路径可复核；**真实卫戍回放 0 次**，跨回合、连续两次交战、玩家归属、逻辑时钟及生产回调仍未验证。下节约 51 分 43 秒录制与约 3 分 59 秒固定调度的差异仍是离线事实，尚无实机消费结论。2p 仍缺样本；4p 为启动阻塞下的暂不授予 go，不是已证不兼容。

下一最小实验先恢复同一准入构建中新出生进程的最小 Frida 脚本创建、加载和 RPC，以此前成功运行时作对照；该门槛恢复后，再执行已准备的 4p 解码以及独立回环房间/战斗回放，核对准备→交战→下一准备→下一交战和生产链路。不能靠继续放大时限、跳过覆盖或假设普通关成功来授予 4p。`go_configurations=[]`，ARK-47 仍同时要求 ARK-41 完成与本配置真实 go。

## 历史：ARK-46 四人新录制离线复核（2026-12-12，b60384b）

本节取代下节历史报告对 **4p 缺少录制** 的当前判断；PR #105 的原始诊断保留。4p 已有真实格式候选，2p 仍缺录制。**4p 尚无实机 go，客户端兼容性未知**，`go_configurations=[]`。当前工作被隔离运行环境入口未确认阻断，不能把离线加载通过、空闲时预检通过或研究报告验收当成卫戍能力。

固定 LocalArknights `7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62` 与原始 JAR（摘要见下节），客户端保持 CN Windows 2.8.01。新录制由用户指定的本机 `report.json` stream 6 定位；435,318 字节，SHA-256 `06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd`。录制、时序侧录、原始整机流量和提取的模板均留在本机，不放进 Git、附件或 CI。公开证据仅含摘要、计数、状态和工具结果：`acceptance/local_runtime/evidence/ark46-4p-probe-20261212.json`。

实际完成的检查及其边界：

- 完整消费 3,541 条消息且无尾部残字节；43 条 op302/STEP 和 1 条 op379 仅是消息计数。固定客户端磁盘声明中的 `AutoChessBattleStepData` 有 seq/duration/actions，不提供从消息数量到回合数的证明。本轮未还原其动作解码与阶段迁移，**离线跨回合语义仍未核实**。
- 用核过原始 JAR 摘要的真实 `Replay.pick(4, syntheticUid)` 加载样本，确认四人、op300 自检及无替换的逐字节往返通过。没有启动 Spring、监听器或游戏。初始模板与不透明初始局面在本机冻结；棋子条目数为 87/88/87/87，不能把它当成已部署棋子数或真实 battle 对象。初态语义、合成身份替换及后续消息归属仍未验证。
- 时序侧录的帧边界、TCP 段字节范围和时间字段相互一致；按 TCP 字节前缀最大时间计算完整帧可用时间，避免把乱序包的末字节时间误当完整帧到达时间。未重新解析原始抓包，这不是抓包真实性的独立证明。过滤 op2/6/320/328 后剩 2,390 条，录制跨度为 **3,102,871.137 ms**；固定实现逐条 100 ms 的调度跨度仅 **238,900 ms**，最大偏差 **2,863,971.137 ms**。这说明调度未保留原始节奏，尚不能据此断言客户端一定失败或已经消费成功。
- 现有专用副本的 17 项冻结文件预检通过，无游戏启动。较早观察到主线游戏进程与启动锁占用，之后进程退出、锁释放且预检通过；**占用不是持续存在的当前阻塞**。本机只确认到当前 Roland console 会话与主线共用副本，没有取得与主线独立的卫戍运行配置/会话入口。用户要求不占用在用客户端、不变更主线程测试环境，因此没有把主线空隙作为运行授权，也没有修改其服务、配置、账号或启动方式。

可在本机复跑离线检查（变量指向用户指定的本机文件，不上传它们）：

```powershell
python acceptance/local_runtime/inspect_siege_replay.py --recording $recording --sha256 06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd --timings $timings --output $summary
python acceptance/local_runtime/probe_siege_loader.py --jar $originalJar --java $jdk17Java --recording $recording --sha256 06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd --output $newPrivateOutput
python -m pytest tests/test_siege_replay_inspection.py -q --assert=plain
```

loader 输出目录必须全新，包含私有样本副本和日志，禁止整个上传。首次临时 loader 缺少静态初始化所需的 `config.json`，Java 退出 1；保留失败日志后，用 `{"server":{"enableServer":false}}` 修复独立夹具，正式驱动的 javac/java 均退出 0。这是已修复的夹具错误，不是样本或客户端不兼容结论。

下一最小实验：先确认独立运行入口或由主线明确移交资源所有权；在该环境中，沿既有服务协调层配置自有回环房间/战斗监听，严格拒绝人数与 op300 自检/身份替换失败，再由新出生客户端实际走准备→交战→下一准备→下一交战，并采集同 PID/出生的 battle、玩家/角色归属、回合、逻辑时钟及生产回调证据。保留首次失败，不更改金额、覆盖或 ACK 门槛。ARK-47 继续同时要求 ARK-41 完成与本票对确切人数/模板的真实 go；当前两种配置都不获能力。

## 历史：ARK-46 卫戍固定协议输入边界（2026-12-10）

在下文列明的当前可获取输入和搜索范围内，**2p/4p 录制均缺失，所以当前 2p no-go / 4p no-go，客户端兼容性未知**。真实客户端执行次数为 0；交战/跨回合仍为 `not_executed`，玩家归属、逻辑时钟及生产回调仍为 `not_verified`，录制摘要/模板/初态保持缺失，`go_configurations=[]`。

本票以有界能力探测的负面研究报告交原 ReviewLoop 判断交付是否满足原票；正向录制不作为该报告送审的新增前置。原始诊断和未覆盖项保持不变，不预先宣告独立验收通过。ARK-50 的 M1 本地就绪不授予卫戍能力；即使研究报告后续验收 Done，ARK-47 仍须独立消费适用构建的真实正向 go。当前 go 配置空集阻止 2p/4p 执行，既有下游门槛和唤醒规则保持不变。

本次检出基线为 `cfaaf475538642d740b5a3443644c234486a8ae6`（ARK-50 PR #90 合并）。D 盘专用副本的 EXE、GameAssembly、元数据重新计算 SHA-256，全部匹配 `host_direct_inputs.json`。服务端继续固定 `7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62`；源码 ZIP SHA-256 为 `5873f7ec7d424bbc30026f435437217049d9ac190366b03b0d4c4438c343219c`，原始 JAR SHA-256 为 `8f0763ecf61af0b433520dc2f13491829caa9e0eca96adfa9e76ecc1ef75ea47`。

固定源码的 `AutoChessBattleServer.Replay.load` 从服务工作目录的 `replay/`、再从 `work/replay/` 读 `act3autochess_battle_replay_2p.bin` 或 `act3autochess_battle_replay_4p.bin`，缺件还会尝试 `act3autochess_battle_replay.bin`。这些文件在完整固定 Git 树、已核 SHA 的 ZIP、内嵌 JAR，以及已知 D 盘副本/项目任务工作区/监督 scratch 输入目录中均不存在。查找只证明这三个约定名称在上述范围内缺席，不证明其他位置或未知名称的录制不存在。上游的[固定版本说明](https://github.com/loongling/LocalArknights/blob/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62/Update.md)也将战斗服标为依赖回放，不提供自由编队能力。

另从上游 [v0.5.3.0-Beta Release](https://github.com/loongling/LocalArknights/releases/tag/v0.5.3.0-Beta) 下载公开 ZIP（49,797,323 字节），完成 CRC 与 SHA-256 检查，也未找到这三个约定录制文件。它仅用于查找替代输入，没有用旧 Release 替换固定运行配置；摘要保存在证据索引的 `alternate_source`。

最小复现直接使用原始 JAR 的类：在全新空工作目录调用 `Replay.pick(2, syntheticUid)` 和 `Replay.pick(4, syntheticUid)`，两次都返回 `null`；调用 `buildAllState` 后按其实际字段顺序读取，兜底为 **1 名玩家、0 枚棋子**。编译与执行均退出 0，仅证明缺件诊断成立。该离线诊断没有启动 Spring 服务、监听端口或游戏，没有加载 ArkDPS 生产采集。可复跑 Python 驱动、Java 源码、原始 stdout/stderr 和摘要通过 ARK-46 评论附件交付；索引见 `acceptance/local_runtime/evidence/ark46-fixed-replay-20261210.json`。

源码已明确的限制如下，均非本轮真实客户端验证结论：

- 录制是连续的 `[op:int32 BE][payload_len:int32 BE][payload]` 固定消息。回放把过滤后消息按 **每条 100 ms** 调度，没有复现原始网络间隔或证明客户端逻辑帧。
- 跳过 op 2、6、320、328；327→328 和 319→320 由当前请求应答；378 只记录请求，379 依赖录制。不能从结算消息反推真实交战或正常终局。
- op300 仅在语法自检通过且房间人数与模板一致时替换身份/名片。棋子、初始局面及模式/关卡/Boss 仍由模板冻结；其他消息不因此自动完成身份替换。
- 上游人数不匹配时只警告并继续用样本；语法自检或改写失败可回退原始 op300。这些回退不符合本票 go 门槛，后续测试协调层必须拒绝，不能把 4p 当 2p 或原身份当合成身份。
- ARK-50 的 `serve.loopback_jar` 明确停用两个卫戍监听器。本轮未改服务启动方式；取得录制后，须在现有协调层补自有回环端口及精确端点配置，再运行卫戍验证。

下一最小正向能力实验需要至少一份获准使用、与固定 CN PC 2.8.01 协议相符的真实 2p 或 4p 服务端录制，覆盖两个交战阶段及中间准备阶段，并附来源/摘要、人数、mode/stage/Boss、模板棋子和初始状态、消息顺序/时序及对应请求。这是后续正向 go 实验的输入条件，本次负面研究报告可先交独立评审。另一人数配置继续独立判定；不合成缺少的帧，也不静默改客户端版本。输入到位后先验证完整帧边界、op300 自检/人数/身份映射，再通过自有本地服务、新出生客户端与生产后端验证实际 battle、角色/玩家归属、回合、逻辑时钟和所需回调，沿用现有覆盖与 ACK 门槛。只有实际通过的确切模板能授予 ARK-47 执行能力。

## ARK-50 当前 M1 本地接入（2026-12-10）

同一固定 CN PC 2.8.01 构建已在自有新进程实际消费 LocalArknights 版本/Windows 引导、SDK 合成身份、U8 及游戏 LoginResponse/SyncDataResponse，并进入 PlayerReady → HomeRequested。当前证据为 acceptance/local_runtime/evidence/ark50-m1-local-ready-20261210.json；原始公开 SDK 回执及脱敏服务访问增量随 ARK-50 评论附件交付，完整配置/账号/SQL/产品备份保留各轮 private。下文旧的 runtime_ready=false 均保留为各次历史结果，不能覆盖本节当前结论。

新 Job 启动路径已在当前生产代码 bd5cf50 的新轮次 94f02d1b-cf53-4172-a481-845df9be0357 完成实测，待正式独立复评。自有根 PID26800 出生 2026-12-10T12:24:46.1438326Z，12:25:21.4105012Z 确认退出；同一轮的本地服务消费增量 20 条，SDK/U8、游戏登录/同步和 PlayerReady→HomeRequested 的严格顺序均成立，最终 SDK runtime_ready=true。物理 host-process-check 与 SDK 嵌入回执相同；Job 武装早于根出生，累计进程数=通知数=已确认根与子进程数=2，活跃数=0，complete=true，两类子进程拒绝表均为空。同 SID 管理员桥实际记录宿主退出码0，SDK控制器及冻结生产宿主判定也均为整数0。17项文件在收尾后重新计算仍等于原准入输入。新服务、身份、计划和 TTL 均独立创建，未复用 dacd9f9f；Java/MySQL 已退出且监听为空。原 round5 BLOCKED 与之前的预检失败保留，新证据索引为 job_start_m1_revalidation。

该轮根在35秒观察结束后按原句柄强制收尾，游戏退出码1；PlatformProcess 子进程 PID30576 随后在12:25:21.7282933Z以0xC0000005退出，未对其请求终止。该异常原因尚未确认，完整退出记录保留；不能把 Job 排空或 M1 就绪改称正常 SDK 停机或正常终局。宿主/服务回执的 runtime_ready=false 默认仍不拥有业务授予权，真实就绪由同轮 SDK 控制器结合完整宿主覆盖授予。新提交只补本轮证据和手册，不修改实测生产代码或放宽守卫。

最近经独立评审核实的业务消费轮次为 648cc1bb-46ea-4f85-a6dd-bc949a430b20：root30168 出生于 2026-12-10T09:39:04.8842735Z，09:39:40.274646Z 确认退出；同轮 24020 本地服务请求、SDK/U8、游戏登录与同步、PlayerReady/HomeRequested 均已核对。该轮 SDK 的 runtime_ready=true，宿主读回控制器整数退出码 0，当时的 Get-ObservationExitCode 对原始宿主回执得到 0，unresolved_descendants 为空。该计划 SHA 为 aa3c09ea050c2e25a837af73722f520f47e157bf089ffbc3a0c09673d2cc1b20；精确计划、脚本与两端回执 SHA 以仓库证据索引的 review_repair 为准。该历史回执没有后续新增的子进程事件覆盖字段，不能给新版控制器重新授予就绪。

历史 c1f89089 取得相同业务消费，但其 PowerShell 5.1 宿主曾丢失控制器退出码，读成 null；独立评审据此拒绝整票通过。原回执及其 runtime_ready=true 原值保留，不能作为已修复宿主的验收证据。本轮 9e81dbd5 在 create_script 阶段有界取消，也保留为失败：宿主控制器退出码和生产宿主判定均为 1，SDK 为 false。随后新冻结轮次 648cc1bb 才通过，未提高 RPC 或 owner 时限。

三项评审返修分别由测试固化：磁盘分析器现归 native_pc.inspect_*，原 tools/inspect_*.py 保留命令入口，避免占用 Android vendor 的 tools 包；控制器启动后立即保留进程句柄，读回整数退出码后才释放；最终无法确认身份的子进程使宿主与 SDK 同时失败，清理仍只针对原归属句柄。完整 Windows Python 回归为 8550 passed / 30 skipped，补充后的专项回归 83 passed，子进程守卫变异被业务负例捕获。当前检出使用 CRLF，实际共享脚本 SHA 为 0ca52fb184522e2e43875b15e8466a222d0bf88e9ec929e601090496aa7b1961，已配合同一新建助手复跑 8 项真实原生夹具；源码 LF 指纹另存索引，未把换行不同的字节直接宣称同哈希。17 项客户端输入读回不变，Java/MySQL 已退出且监听为空。

后续复评 R3 又发现：确认子进程的父链、出生和原生映像仍不等于已登记。准备器现将 PlatformProcess.exe、QtWebEngineProcess.exe、CefView/CefViewWing.exe 的副本相对路径和原冻结 SHA 写入 plan.allowed_child_images；宿主要求登记项属于同一份 files，并在取得子进程原生句柄后核对完整路径及文件 SHA。身份无法确认写入 unresolved_descendants，身份已确认但未登记、路径或摘要不匹配写入独立的 unregistered_descendants。该失败不随再次采样或退出消失，宿主和 SDK 均拒绝；子进程句柄仍只供观察与释放，不能调用 StopRoot。

本次 R3 修复在 Windows PowerShell 5.1 的真实自有父子进程上验证：未登记、错误摘要、同名不同路径三种负例返回 1，正确登记返回 0；判定时子进程仍活着，宿主拒绝终止子进程。相同负例在 96cb6c5 上实际失败（3 failed / 1 passed），宿主与 SDK 的拒绝守卫分别变异也被捕获；相关回归 167 passed。新冻结计划 dd8b0f45 已登记上述三项并绑定 17 项输入，但预检发现既有非本轮客户端 PID44108，按原单实例守卫在 attempt 之前拒绝。因此本次未启动、附加或停止游戏，未生成新的实机 runtime_ready；648cc1bb 的业务消费证据沿用独立评审的核实结论，原始回执保持不变。旧 host-process-check 缺少登记检查字段，不能直接交给新版控制器重授就绪。详见同一证据索引的 child_registration_repair。

复评 R4 的短生命周期负例已在 1b9cf85 上重新复现：自有子进程存活 12.8606 ms，开始和结束快照均无该子进程，旧宿主仍返回 0。修复由 host_direct_native.cs 的每轮 ProcessStarts 和宿主现有回执链负责：先创建匿名 Job 并关联 completion port，再以当前令牌创建挂起的精确根进程，绑定 Job 后才 ResumeThread。根进程执行前即具备通知与累计计数；未绑定成功的根不会继续执行。每条通知按同一原生句柄验证 Job 归属、父链、出生、映像及原冻结登记。已退出而不能恢复原生身份的短进程保留明确失败，不从空快照推断完整。

Windows 不保证 Job 通知送达，因此结束前还核对独立的累计 TotalProcesses、通知数与已确认进程数，并在有界 2 秒内要求 ActiveProcesses 为 0；通知丢失、PID 复用、无法归属、仍有子进程存活或计数读取失败都拒绝就绪。此 Job 不启用 kill-on-close、资源或 UI 限制，也不开放 breakaway；关闭观察句柄不终止子进程，清理权限仍限原启动根。正常 SDK 如留下活跃子进程，本轮将失败并保留证据，不通过扩大清理权限解决。[Job 通知及累计记账合同](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

R4 在 Windows PowerShell 5.1 的七项真实父子夹具覆盖短命未登记、短命已登记但身份已不可恢复、正确登记、未登记、丢弃真实通知、残留活跃子进程和孙进程；仅正确登记且全部退出的轮次通过。宿主累计计数守卫和 SDK 覆盖守卫的变异均被负例捕获。相关回归 184 passed，原 SelfTest 通过。物理文件及原生夹具回执摘要见同一证据索引 process_start_coverage_repair。该轮检测到非本轮客户端 PID44108，未启动、附加或停止游戏，没有新的实机 runtime_ready；新增启动方式的真实游戏兼容性由独立评审据此限制判断，旧业务消费原始证据不改写。

11:26Z 监督续作已重新核对当前 63dcac4、管理员 35420 与桥 29968 的出生和到期，使用既有 JDK17/javac、固定 MySQL/服务 ZIP 和资源 manifest 重建服务及合成身份。新冻结 dacd9f9f 的 17 项输入与当前宿主代码绑定，但预检时又出现非本轮游戏 PID30992，出生 11:30:23.3777685Z；Get-Process 与原生快照均确认它仍在。预检返回 1，attempt.json 和 SDK 实机回执均未创建，未附加或停止该游戏。新服务协议验证通过，随后 Java/MySQL 均退出，监听为空；service 退出码 1 来自既有正常收尾的 TerminateProcess，数据库退出码 0，cleanup_confirmed=true。此次没有新的 M1 就绪，原 round5 BLOCKED 保留。恢复条件是使用者正常退出该客户端，再重建新服务、身份及冻结包，不能复用已停止的服务或旧 TTL。具体摘要、哈希和错误证据登记于 job_start_revalidation_attempt。

R5 已增加独立的受控计数正反例：已核验进程数和 Job 累计数固定为 3，仅将通知数从 3 改为 2，生产 Complete-ProcessStarts 必须报告覆盖不完整、宿主返回 1。该受控测试不冒充原生进程或实机能力；既有七项真实原生夹具保留。删除通知数比较的变异在该新负例中实际产生误绿并被断言捕获。宿主专项 27 passed，生产代码没有为此变更。

范围是 M1 已有资源缓存上的本地玩家就绪与请求进入首页，未证明首页渲染稳定、战斗、BetterBattle/ArkPie 共存、正常终局或 M2 全断网。后者由相应下游验收。本轮没有下载缺失战斗资源；本地版本/资源配置已消费，固定清单 200+SHA 和缺资源 404 由服务协议检查保留。普通宿主网络、协议/客服/pkg.file_path 中仍存在的外部元数据不能扩称全链离线。SDK 请求/版本边界仍对未登记目标拒绝。

保留中间失败 fa75faa3：loader 成功，但未采得配置/登录消费；45 秒 owner 期限结束后 RPC 报 script has been destroyed，runtime_ready=false。该轮不能当游戏自然早退或 ACE 拒绝，也不提高时限掩盖。之后 c1f89089 通过同一脚本与同一新服务身份重新冻结成功。80bc310e 也取得 PlayerReady/HomeRequested，但旧控制器尚未实现能力投影，其原始 false 回执不重写。重建仍须逐轮检查真实结果，不能从历史成功推定新轮次成功。

### 重建与收尾

使用上文固定服务归档及原准入副本，不按目录名接纳新构建。先从仓库根目录在服务终端运行下面命令；等待输出 Local service and account verified。每次命令会创建全新数据库、000 前缀合成账号、私有基线 SQL、配置和派生 JAR，只监听回环。归档哈希固定在 serve.py；本次迁移后重新获取的两份原始归档逐一匹配，未沿用旧数据库或账号。

```powershell
python -B acceptance/local_runtime/serve.py --java $java --inputs $inputs --run-root $serviceRoot `
  --resource-manifest $frozenWindowsManifest --http-port 24019 --hold-seconds 600 `
  --stop-file (Join-Path $serviceRoot 'owned-stop.json') --protocol-fixture
```

在第二个终端把 $account 指向该次输出 run-*/private/test-account.private.json，然后执行：

```powershell
python acceptance/local_runtime/build_sdk_dispatch.py --msvc-env $vcvars64 --output $dispatchBuild
python acceptance/local_runtime/prepare_sdk_route.py --local-service http://127.0.0.1:24019 `
  --synthetic-account $account --dispatch-build $dispatchBuild --ttl-seconds 1800 --observation-seconds 35
```

--local-service 只接受显式回环 origin；先核实 Windows 版本/平铺引导及 gs/as/u8/hv/hu 的真实端口，再验证本轮合成密码和 OAuth code 关联，生成新的 private 策略。固定版本原始六项查询完整登记，本地仅适配 platform=Windows；app config 查询保留；basic/agreement 的 token 从当前合成身份重新取得并精确保留。没有通用转发、未知 URL 兜底或 TLS 忽略；ExtraConfig 只匹配已观察的完整摘要并替换 routerUrl。SDK 认证实际目标由 Qt 请求边界分别精确绑定，不能由 routerUrl 推定覆盖。

运行新包输出的 preflight_command，确认同 SID、17 项输入通过且无既有游戏。仅通过已授权的正常管理员通道执行新包；本次使用已验证出生/到期的临时宿主及工作区队列，未来必须重新验证会话，不能复用 PID、过期 TTL、attempt 或旧冻结包。正常 invoke_host_direct.ps1 路径与一次性门禁仍可重建，无需依赖某个暂存 PID。35 秒控制器观察窗、45 秒 owner 上限、普通 loader、PID/出生、模块/入口与过期守卫均未放宽。

文件/模块监听先武装；每个 SDK 入口在自身已核实的 hook 安装后首次调用，允许 InitLibrary 正常嵌套加载未来模块。完整目标就绪与各入口覆盖分别记账；不是要求未来依赖未加载前所有 SDK 均不得初始化。配置返回/URL 构造在实际返回和请求发生前适配，配置对象与正常登录工作流只通过已核实类型/签名的普通接口进入，不写成功标志或伪造回调。

最终 sdk-route-summary.json 的 local_ready 同时要求完整测量覆盖、本地网络真实消费、合成 SDK code、U8 完成、最新游戏登录/同步成功、PlayerReady/HomeRequested 严格顺序、根退出和无控制器清理错误。宿主在根退出后排空进程创建通知并核对累计计数，原子发布 private/host-process-check.json；SDK 只接受相同 run_id、计划 SHA、根 PID/出生、退出已确认、unresolved_descendants 与 unregistered_descendants 都明确为空及整数 exit_code=0 的记录。process_start_coverage 还须明确 complete=true、武装早于根出生、绑定同一根、累计进程数等于通知数且活跃数为 0，才授予 owned_process_tree_verified。缺失、超时、错身份或失败记录都保持未就绪。宿主随后等待控制器并核对其整数退出码；业务回执与宿主判定须同轮一致。普通准备/服务/host 回执不拥有业务能力，保留其 false 默认；观察覆盖完成也不等于业务就绪。夹具/replay 不授予真实运行能力。

等待该轮根按原始句柄确认退出，才允许下一轮。结束时在本轮 $serviceRoot 创建 owned-stop.json 并收集 service-receipt.json，必须确认 Java/MySQL 已退出且监听均为空。本次两组服务均已收尾；根停止不证明共享 SDK/机器状态全部回收，tree_and_machine_cleanup 仍为 unverified。进程退出即卸载适配，17 项文件读回不变；已知产品 HKCU/LocalLow 的原备份保留私有，禁止在用户进程运行时自动覆盖共享状态。

## ARK-40 本地服务与客户端启动预检

### M1 本机直启观察

M1 使用现有 `D:\ArkDPS-ARK40\CN-2.8.01\game` 副本、当前 Windows 用户与同 SID 的正常 UAC。每轮另建回执目录，核对固定签名构建与工作目录，先私有备份已知的产品 HKCU 和 LocalLow 状态，发现既有客户端即停止。保留独立 Unity 日志，按启动句柄记根进程，按同一原生句柄核对子进程出生、映像和父链。退出时只处理本轮的根句柄，已观察子进程和共享机器状态各自记账。

在 64 位 Windows PowerShell 中从仓库根目录执行。先确认专用副本已按下文冻结并核对，且上一轮已退出。准备命令在 `D:\ArkDPS-ARK40\CN-2.8.01\runs` 下创建新 GUID 目录，复制观察器并生成绑定当前 SID、代码和 17 项冻结文件的计划，其中五项为经完整性检验核实的发行配置。

```powershell
$round = & .\acceptance\local_runtime\prepare_host_direct.ps1 | ConvertFrom-Json
$entry = Join-Path $round.run_root 'invoke_host_direct.ps1'
& $entry -PlanSha256 $round.plan_sha256 -PreflightOnly
```

预检核对文件与进程状态，成功后可在同一 Windows 用户的交互会话执行 `$round.execute_command` 显示的完整命令。该命令经正常 UAC 运行观察器，使用专用副本为工作目录、正常窗口样式和本轮私有 `-logFile`。观察器在启动前导出已有产品注册表项、复制已有 LocalLow 产品文件，并将存在情况和备份结果写入本轮回执。备份与原始 Unity 日志保存在 `%USERPROFILE%\ArkDPS-M1-private-<GUID>`。早期 `host-direct-20261204-45f0b0b8\preflight.json` 及其备份属历史证据，新轮次以本轮 SID 和启动前新生成的私有备份为准。`attempt.json` 表示轮次已消费，复跑时重新生成轮次。只分享脱敏回执。

本机普通网络在 M1 允许。只记录已观察到的可归属目标；空轮询不能证明无请求，TCP 对端也不能单独证明配置读取、SDK 已就绪或本地首跳。2026-12-04 首次直启由原生句柄确认 PID 16028 自行以 `0xDEADC0DE` 退出，未产生该轮 Unity 日志。旧脚本把 CIM 微秒时间和根进程原生出生比较，2 tick 的差值足以漏记根进程。原回执保留。正常窗口复测中，同样的早退伴随错误 `(3,1021,17008)`，对话框明确指出专用副本缺少 `UnityPlayer.pdb`。监督者从同版原安装补齐该文件并核对 SHA-256，后续一次本机复测产生 Unity 日志，加载 Unity 和 SDK 模块并显示游戏窗口。SDK 实际请求目标与本地首跳由 ARK-50 另验。

M1 的本地连接与就绪须通过真实客户端与 LocalArknights 的可归属回执验证。下文隔离路线保留为历史试验记录；M2 的断网冷启动、完整隔离和正常终局证据仍按原门槛验收。 [CIM 时间格式](https://learn.microsoft.com/en-us/windows/win32/wmisdk/cim-datetime) · [Windows 进程时间](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes)

2026-12-03，以 ArkDPS `f1cbcf1af533bb34b37d753a7cb92efac02ddfba` 的准入检查核对国服 Windows x64 2.8.01。LocalArknights 固定 `7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62`，数据库使用便携 MySQL 8.0.46。本地派生 JAR 停用额外 HTTP 连接器和两个卫戍监听器，并对未预置的资源返回 404。派生差异和 SHA-256 由脚本为每轮生成。原包的两个 HTTP 连接器争用测试端口，启动日志还显示它尝试开启卫戍监听器。[LocalArknights 固定源码](https://github.com/loongling/LocalArknights/tree/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62) · [MySQL ZIP 安装方式](https://dev.mysql.com/doc/refman/8.0/en/windows-install-archive.html)

从仓库根目录执行。将固定上游源码 ZIP 保存为 `localarknights.zip`，与 `mysql-8.0.46-winx64.zip` 放到 `runtime/ark40-inputs`。启动脚本在解包前核对两份 SHA-256，且需要带 `javac.exe` 的 JDK 17 或更高版本。`$gameRoot` 指向获准读取的已安装客户端，`$java` 指向所选 JDK 的 `java.exe`。资源覆盖包需要约 3.55 GB 空间。[源码 ZIP](https://codeload.github.com/loongling/LocalArknights/zip/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62) · [MySQL ZIP](https://cdn.mysql.com/Downloads/MySQL-8.0/mysql-8.0.46-winx64.zip)

```powershell
python -B acceptance/local_runtime/probe_client.py --source $gameRoot --run-root runtime/ark40 --copy-overlay
$overlay = 'runtime/ark40/<已冻结的 client 目录>'
$resourceClient = Join-Path $overlay 'game'
$resourceIndex = Join-Path $overlay 'staged-overlay.sha256.json'
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs --run-root runtime/ark40 `
  --resource-client $resourceClient --resource-index $resourceIndex
```

- 客户端预检重新校验测试副本的三个文件，为预置覆盖资源建立 SHA-256 清单，再用隐藏窗口测试桌面和挂起的 `CreateProcessW` 测试客户端创建。游戏线程在创建成功时保持挂起至清理，预检回执始终保留 `runtime_ready=false`。
- ARK-40 附件 `ARK-40-runtime-evidence.zip` 内的 `staged-overlay.sha256.json` 冻结了 1,447 项，SHA-256 为 `c16aa186ce6a96e5e09c298d617fc569522044f0965b4de3981f1cc7585fdc24`。已有相同字节的专用副本时，可将 `$resourceClient` 指向该副本并直接使用附件中的 `$resourceIndex`。脚本把资源复制到本轮 `server/assets/<版本>/direct` 并逐个从目标读回 SHA-256。固定 Java 路由使用单段文件名，服务副本用 `_` 保留资源目录层次并拒绝重名。这批资源为安装后字节，本地服务回执证明其可取用。官方 CDN 下载包格式和客户端实际请求由后续接入验证。
- 服务脚本启动独立数据库和 Java 进程，按 PID 核对回环监听。它验证本地配置、账号注册、正确与错误密码登录、Windows 版本端点、清单字节、真实资源 HTTP 200 和 SHA-256、缺资源 404。每次生成新工作目录、数据库和合成账号，退出时只清理该轮自有服务。复位使用同一条命令重新初始化，保留上一次回执。`*.private.*`、连接配置和原始服务器日志含测试凭据，分享时使用脱敏的 `service-receipt.json`、`client-receipt.json` 与派生差异。
- 批准的 `D:\ArkDPS-ARK40\CN-2.8.01\game` 的旧冻结集合曾通过 16,011 文件、30,454,800,578 字节的 SHA-256 读回。该集合误排除了发行件 `UnityPlayer.pdb`。修正规则后，同版冻结集合应为 16,012 文件、30,478,381,250 字节，热更新为 `26-11-27-15-08-30-14016618`，内置资源为 `26-11-22-02-54-32-24526330`。旧裁剪清单、读回与实际缺件失败回执保留。
- 上一阶段在执行器桌面创建了自有隐藏窗口，前台输入桌面保持原状。独立客户端的清单声明 `requireAdministrator`，挂起创建返回 740。客户端连接、断网冷启动和正常 FinishGame 仍待验收。回执见 ARK-40 附件。

### 本地合成账号完整协议回归

`serve.py --protocol-fixture` 复用现有便携 MySQL/Java 生命周期，只连接本轮随机回环端口。每次新建数据库和随机合成账号，核对注册/密码登录/错密拒绝，再请求 OAuth grant → U8 getToken → account/login → 携 secret 头的 syncData。返回 token/code/secret 必须关联同一数据库 UID，登录内外层字段一致；注册的 uid=0 是占位值，不与后续真实 UID 混用。夹具仅在本轮合成用户的 status.nickName 放入唯一标记，通过 syncData 返回及数据库读回对账，拒绝用匿名默认 JSON 或 HTTP200 代替用户关联。

```powershell
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs `
  --run-root runtime/ark50-protocol --resource-manifest $frozenWindowsManifest --protocol-fixture
```

该模式将服务器配置、原始日志、数据库、凭据及完整请求/响应都保存在新 run 的 private/；只分享外层 service-receipt.json。退出后记录两个自有进程的退出码和剩余监听，并要求全部确认回收。此命令不读取或修改用户客户端、不执行游戏/SDK/UAC，也不跟随返回的外部 URL。重建只用同一固定源码 ZIP、MySQL ZIP、JDK17 和清单，不需复制客户端或重复下载资源。

2026-12-05 的真实 Java/MySQL 回归通过 23 项协议断言：完整合成认证和用户/delta 结构成功，既有清单 HTTP200 的 SHA-256 仍为 050137…62b8b0，缺资源 HTTP404、错密码 status=1 保留。MySQL/Java 本轮退出码为 0/1，保留句柄结束后监听均为空；Java 的终止退出码不冒充自然正常结束。专项 validator/资源回归 16 项通过；去掉 grant UID 关联条件会使对应负向回归失败，随后恢复。首轮 checker 错误假定 sign 为字符串的失败回执保留，修正依据为固定配置缺席该键及真实响应 sign:null，而非跳过检查。

| 实际接口 | 本轮核实的格式与限制 |
| --- | --- |
| GET /api/game/get_latest?platform=Windows | version/request_version=80.0.0，pkg.packs 为字符串 "[]"，patch=null；file_path 仍引用固定配置中的官方 CDN 77.0 路径，未请求。 |
| GET /api/game/get_latest_game_info?platform=Windows | version=80.0.0、client_version=2.8.01，update_info.package.packs 为数组 []，update_type=0；不能与前者互换。 |
| /api/remote_config/1/prod/default/Windows/network_config | 扁平 V080，与国服根包装中的五个网络地址一致。 |
| / | sign + content 字符串包装。固定 network 配置未定义 sign 时实测为 JSON null；这不是客户端接受空签名的证据。 |
| /config/prod/official/network_config | global_net（YoStar）包装，本轮 funcVer=V074；不能按 official 名称当成国服路由。 |

国服 gs/as 为本轮根路径，u8 为 /u8，hv 为 /config/prod/official/{0}/version，hu 为 /assetbundle/official。它们不证明 SDK 自己的认证根地址或实际分支。/app/v1/config 的协议/客服链接和 get_latest 的 file_path 仍有外部目标，本轮仅检查返回元数据并脱敏记录主机/路径，未触达；这不是完整离线、M2 断网或真实客户端消费通过。SDK 实际配置值和替换仍由原游戏观察/适配路线验证，runtime_ready=false。

### 启动前工作包

`acceptance/local_runtime/plan_client.py` 只读核对源客户端、已有测试副本和候选目标卷。`--include-files` 输出计划负载与副本缺件的逐文件清单。`stage_client.py freeze` 从同一负载生成 SHA-256 清单，`stage_client.py copy` 先重新核对清单的路径集合和固定指纹，再复制并读回 SHA-256。已有文件逐项核验，遇到额外文件、同名异内容或链接就停止，保留现场。容量在负载之外仍为运行和回滚保留 20 GiB。发行包随附文件（含 `UnityPlayer.pdb`）计入负载，持久账号状态、SDK 私有状态及下载缓存排除。

```powershell
python -B acceptance/local_runtime/plan_client.py --source $gameRoot --target $approvedRoot --include-files
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs --run-root runtime/ark40 `
  --resource-client $resourceClient --resource-index $resourceIndex --http-port 31040 --hold-seconds 300
```

固定服务端首跳为 `http://127.0.0.1:31040/api/remote_config/1/prod/default/Windows/network_config`。真实 HTTP 响应已核对 `V080` 及 `gs`、`u8`、`hv`、`hu` 四项回环地址。`--hold-seconds` 给后续启动留出前台取证窗口。该窗口从服务检查成功后起算，最长 600 秒，结束时清理本轮自有服务。

#### 启动器兼容准备

默认负载用于直接启动，三项安装元数据只列入源盘点。要准备供启动器识别的副本，给计划、冻结和复制命令都传入 `--launcher-install-evidence`。使用经核实的同版回执，如 `launcher-install-metadata-repair-20261204.json`，其中记录源路径、启动器实际解析时间、安装版本和入口、入口 MD5 一致结论、源/副本三文件 SHA-256，以及三项安装元数据的大小和已读回 SHA-256。程序重新核对当前源构建和三项元数据字节；配置缺失、空文件、证据过期或冻结清单少项均失败。回执应来自真实解析和读回。安装版本 `80.0.0` 与构建标签 `2.8.01` 是不同字段。

重建副本时使用已核实的同版源、证据和专用输出。`$gameCopy` 指向实际游戏根目录，`$freeze` 位于独立回执目录且尚未创建。先实施只读计划，再按需执行冻结和复制。

```powershell
python -B acceptance/local_runtime/plan_client.py --source $gameRoot --target $gameCopy `
  --launcher-install-evidence $launcherEvidence --include-files
python -B acceptance/local_runtime/stage_client.py freeze --source $gameRoot --manifest $freeze `
  --launcher-install-evidence $launcherEvidence
python -B acceptance/local_runtime/stage_client.py copy --source $gameRoot --manifest $freeze `
  --target $gameCopy --launcher-install-evidence $launcherEvidence
```

为已有副本运行只读计划时加 `--existing $gameCopy`。`launcher_precheck_passed` 检查负载缺项、大小、构建和三项元数据的实际 SHA-256。识别及更新结果以启动器实际读回为准。新版改动需重新冻结，旧活动轮次和旧哈希只作历史证据。原外部 `ark40-resource-stage.py` 及其 `held_metadata` 回执保留追溯，新的冻结和复制用仓库入口。

### ARK-40 冷启动观察工作包

`bootstrap_observation` 用于确认当前签名客户端的冷启动行为与首跳，先于 ARK-50 的真实首跳接入。观察窗口内停用本地服务、使用空白测试状态、不登录、不加载 adapter 或采集插件。即使观察成功，`runtime_ready=false`，ARK-39 仍等待真实本地就绪回执。

#### 直接启动的历史冻结输入与三项元数据

| 文件 | 静态判定 | 本轮决定 |
| --- | --- | --- |
| `game_files` | 2,309,952 字节，不透明二进制。启动器 1.6.0 的 `Games.exe` 引用该名称，所扫客户端/SDK 无字面引用。 | 按启动器文件清单候选排除在直接启动输入之外。用打开文件事件复核。 |
| `verify_files` | 1,478,064 字节，不透明二进制。同一启动器二进制引用该名称，所扫客户端/SDK 无字面引用。 | 按启动器校验清单候选排除在直接启动输入之外。用打开文件事件复核。 |
| `config.ini` | 176 字节、非 UTF-8，未匹配常见 INI 节。字面引用也仅见于启动器 `Games.exe`。内容和客户端必要性未定。 | 保持缺席。若观测到读取失败影响启动，只接受固定同版干净发行件或可溯源的正式生成器。 |

上表是直接启动准备阶段的静态推断，来自 ASCII 和 UTF-16LE 字面名称扫描。两份固定服务端 ZIP 和冻结资源索引均未提供三项元数据。2026-12-04 启动器实际对副本根执行 `ReadGameConfig`，报告配置缺失且入口文件有效，随后才尝试子目录 `Arknights`。同日修复在核对同版三文件 SHA-256、官方解析入口及入口 MD5 后仅新增三项安装元数据，共 3,788,192 字节，三项 SHA-256 均读回一致。这个已核实的集合可以用于上述启动器兼容模式。未知 `config.ini` 继续保留原位。账号数据库、SDK 私有状态、启动器缓存和猜写的空配置均无资格加入负载。[官方 PC 安装指引](https://ak.hypergryph.com/news/0717)

修复回执冻结时尚未取得识别结果。随后同日 16:08–16:10 的启动器日志已从副本 `game` 根解析 `80.0.0` 和 `Arknights.exe`，用户现场也看到「开始游戏」。该阶段仍出现版本提示。16:11 的完整性检验随后在 14,412 项中发现五项配置缺失，下载并复制成功。`games.log` 第 51656、51702、51725、51766 行记录了扫描、下载清单、完整性检验成功及复制成功。用户确认此后正常进入登录界面，版本提示消失。校验后的三个准入 SHA-256 仍逐一匹配原构建，三项启动器元数据也与补齐时一致。[ARK-50](https://multica.ai/arkdps/issues/ARK-50)

五项原厂发行配置共 2,432 字节。`distribution_config_inputs.json` 采用 `integrity-five-required-configs-20261204.json` 的精确路径、长度和 SHA-256，供计划、冻结复制及新轮次主机预检共用。相邻账号或会话文件继续排除。旧版缺项冻结包只用于历史研究。进入登录界面后的真实请求 URL、响应、SDK 初始化和本地服务消费仍待取证。

以下命令从仓库根执行。`$freeze` 指向 ARK-40 资源读回附件中的 `ark40-source-sha256.json`，`$inputs` 指向两份固定服务端 ZIP 所在目录。`$work` 是当前执行者专用的、已存在的回执目录。

```powershell
$gameRoot = 'D:\games\Hypergryph Launcher\games\Arknights'
$launcher = 'D:\games\Hypergryph Launcher\1.6.0'
$script = 'acceptance/local_runtime/bootstrap_observation.py'
$helper = Join-Path $work 'bootstrap_wfp.exe'
python -B $script plan --source $gameRoot --launcher $launcher --freeze $freeze `
  --archive "$inputs/localarknights.zip" --archive "$inputs/mysql-8.0.46-winx64.zip" `
  --receipt "$work/bootstrap-plan.json"
g++ -std=c++17 -Wall -Wextra -Werror -O2 -municode -static `
  acceptance/local_runtime/bootstrap_wfp.cpp -o $helper -lfwpuclnt -lrpcrt4 -lws2_32
python -B $script fixture --helper $helper --run-root $work
```

普通权限夹具持有自有监听 socket 和子进程句柄。它用实际 TCP/UDP 回执覆盖 IPv4/IPv6 回环 53，并可用两个 `--local-address <本机网卡数字地址>` 参数扩展到本机单播接口。每个目标先绑定监听再拨号，53 端口上的探针载荷为随机回显字节。它还读取两份同哈希夹具的不同 WFP 路径身份，并实测 Job 最后一个句柄关闭能让自有挂起编排的子进程退出。资源与 App ID 核对属于静态门禁。

#### A. 单独批准规则与自有夹具

经批准后从本机已升权控制台运行下列命令。仅包含新工作目录里的自有 `target\bootstrap_wfp.exe`，同字节的 `control\bootstrap_wfp.exe` 为未命中对照。添加上面的两个 `--local-address` 参数覆盖非回环本机接口。此次普通权限执行没有安装规则。

```powershell
python -B $script fixture --helper $helper --run-root $work --with-rules
python -B $script fixture --helper $helper --run-root $work --with-rules --force-probe-failure
```

第一条必须得到 `fixture_guard_pass=true`。它先测有响应的监听，再装 WFP 动态事务。规则期间必须同时看到目标监听收不到请求、该地址族的本轮 connect 过滤器记录同协议和同端口的 classify-drop、未命中对照仍可通信。回滚后须查询到四条 ID 和子层已不存在，且同路径新进程恢复通信。第二条预期退出非零，验收读取该轮 `fixture-receipt.json` 的 `rollback_confirmed=true`，并保留两轮回执。有失败、超时或事件缺失就停止。夹具通过仅适用于实测套接字与规则。

守卫用 `FWPM_CONDITION_ALE_APP_ID` 匹配完整设备映像路径，按 `ALE_AUTH_CONNECT_V4/V6` 无目的地例外阻断出站。两个 `ALE_AUTH_RECV_ACCEPT` 层一并拒绝测试进程接收入站连接，避免经测试监听口建立双向流。IPv4、IPv6、回环、常规 UDP/TCP 53 以及进程直接发送的 DoH、DoT 和代理连接都在规则定义范围。守卫不启用全局 WFP 日志选项，事件采集已关闭时拒绝安装。正常结束先读取本轮 filter ID 的拒绝事件，再关闭动态引擎并读回删除结果。父管道关闭或固定 45 秒到期同样触发原生会话关闭。超时回收只使用守卫的原进程句柄。[WFP 路径条件](https://learn.microsoft.com/en-us/windows/win32/fwp/filtering-condition-identifiers-) · [动态 WFP 会话](https://learn.microsoft.com/en-us/windows/win32/fwp/object-management)

DNS Client 服务、代理 broker、ACE 驱动或服务、COM/启动器代发和借用现有子进程可能由别的映像或内核发起。路径阻断无法覆盖这些请求，直接 53 夹具也未测试 Windows DNS resolver 的代发。阶段 B 前须用自有程序和受控解析目标证明所选状态边界能阻止代发，或用该构建的确切证据排除每条共享通道。仅观察不到失败日志、仅看到 App ID 或事后发现未知进程都不能放行。一起复核同 SID 的命名管道、全局互斥体、WinHTTP/系统代理与已有服务复用。发现无法隔离的共享组件时，保留停止决策，无需变更系统 DNS、代理、证书或 ACE。[Windows DNS Client](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-dns-client) · [ALE 流与重新授权](https://learn.microsoft.com/en-us/windows/win32/fwp/ale-re-authorization)

#### B. 守卫通过后单独批准一次原签名客户端观察

优先采用已在该构建验证的进程专用数据目录或已有专用 Windows profile。Unity `-logFile` 只定向 Unity 日志。独立工作目录和子进程环境变量可以影响路径解析，但本机夹具实测 HKCU 仍读到原用户 profile。要分别核实 Unity 与 SDK 的 HKCU、LocalAppData、Roaming、Credential Manager、缓存、崩溃/SDK 日志，以及 HKLM 和 ProgramData 的共享写入。当前未知 SDK 范围，因此默认启动关闭。AppContainer 有独立存储机制，当前客户端的 `requireAdministrator` 与 SDK 兼容性仍需自有等价夹具证明。[应用清单的权限语义](https://learn.microsoft.com/en-us/windows/win32/sbscs/application-manifests) · [AppContainer profile](https://learn.microsoft.com/en-us/windows/win32/api/userenv/nf-userenv-createappcontainerprofile)

如无等效隔离且需新建本机测试用户，单独批准新建 `ArkDPS40Obs`。由监督者交互输入仅该测试用户的密码，例如 `New-LocalUser -Name ArkDPS40Obs -Password (Read-Host -AsSecureString)`。使用测试账户登录并加载其 profile，首先以自有程序验证 SID、HKCU、已知目录、SDK 日志落点和无同步账户。只有启动阶段需要管理员组时才把该测试 SID 临时加入内置管理员组（组 SID `S-1-5-32-544`），重新登录后在同一测试 SID 下接受正常提升。用其他管理员凭据提升会切换用户上下文，应停止。回滚时先停止自有 Job、退出该 SID 的会话、移除临时组成员，再通过 `Win32_UserProfile` 仅删除预先记下的 SID 所在的未加载且非 Special 的新 profile，最后 `Remove-LocalUser -SID $testSid`。保留回执并验证该 SID 与 profile 已移除。若程序必须修改 HKLM、ProgramData 或共用 ACE，停止该本机方案的观察。此前不创建账户或改变权限。[Windows 用户配置加载](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createprocesswithlogonw) · [UAC 用户与权限](https://learn.microsoft.com/en-us/windows/win32/dxtecharts/user-account-control)

阶段 A 和 B 可共用同一测试 SID 的一次正常控制台提权，前提是两项分别获批、profile 与共享边界提前全部核验，且 A 完成回滚和证据复核之后才为 B 新开守卫。单独批准 A 不授权启动 B。B 的获批对象及动作如下。

1. 重新运行 `plan`，对照冻结读回、三文件 SHA-256、实际签名和发布者。固定 EXE 为 `D:\ArkDPS-ARK40\CN-2.8.01\game\Arknights.exe`，SHA-256 为 `ca0b6659db246e4db4472d960d4573230d4a66b0d96249423b2ebf63847f3e7a`。用 `Get-AuthenticodeSignature -LiteralPath $exe` 核对签名、`Valid` 和签名者指纹 `2B366F397E64A9494A553B70004E8CA1AAE02B9D`。测试副本路径、SID、签名、构建或清单不符即停止。
2. 只为副本 `Arknights.exe`、`PlatformProcess.exe`、`QtWebEngineProcess.exe`、`CefView\CefViewWing.exe` 保留审查通过的路径和哈希。Stage A 动态 WFP 守卫只适用于自有夹具。真实客户端须先取得下文独立于控制器和守卫的网络边界，再关闭 DNS 与共享组件门槛。
3. 在启动前打开监督者专用的文件/注册表/进程跟踪。例如用已获准的 Microsoft Sysinternals Process Monitor，使用仅本轮所有者可读的独立 backing PML。配置保留短窗口的进程创建/退出及测试路径、相关进程的 `CreateFile`、`ReadFile`、`RegOpenKey`、`RegQueryValue` 元数据。保留一份过滤配置，按进程树和实际出生清理导出，使用缺文件和共享状态访问来判断启动依赖。发现工具需要加载未批准的驱动或写入全局选项时停止并单列权限。原 PML 不随工单分享。[Process Monitor](https://learn.microsoft.com/en-us/sysinternals/downloads/procmon)
4. 在同一已提升测试 SID 的交互会话，通过 `CreateProcessW(CREATE_SUSPENDED)` 对上述唯一签名 EXE 创建一次进程。应用名用完整路径，工作目录为 `game`，参数仅 `-logFile "<本轮专用目录>\unity.log"`。在创建调用中用 `PROC_THREAD_ATTRIBUTE_JOB_LIST` 关联无 breakaway、`KILL_ON_JOB_CLOSE` 的自有 Job。核对 Job 成员身份并保存进程句柄、PID、`GetProcessTimes` 创建时间、会话、映像与 SID，随后才可调用 `ResumeThread`。关联或核对失败时保持边界并清理挂起的自有句柄。当前脚本只启动自有夹具，真实控制器仍待审查。获准后只创建一次，最多观察 20 秒，不进行桌面操作或登录。[Windows 进程创建属性](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute) · [Unity 日志参数](https://docs.unity3d.com/2021.3/Documentation/Manual/PlayerCommandLineArguments.html)
5. 对照进程树与 Job 内成员，按 UTC 和原句柄出生时间识别每个 SDK 子进程。保存配置打开与读取结果（含 `NAME NOT FOUND`）、日志路径、状态变更及所选边界下首个可归属的网络失败。WFP 路线保留本轮 connect filter ID 和 classify-drop，含时间、映像、协议、目的地址和端口。无网 Sandbox 路线保存该来宾的网卡与路由证据，结合于同轮采到的套接字、解析或应用错误，记录 UTC、错误码、可用的协议及目标、实际归属。来宾边界无需产生 WFP filter ID。只有唯一同路径进程或逐连接 PID 证据时才归属。归属有歧义、没有可归属失败、出现未知子进程或共享写入时终止窗口并标记证据不足。导出中去掉账号、私密命令行、请求正文及注册表值。数据交给 ARK-50 定位适配入口。构建准入、PID/出生、真实首跳与正常终局仍按原门槛验收。
6. 优先请求本轮窗口正常关闭，等待时间计入 20 秒。随后结束本轮自有 Job，按下文确认所有受控进程退出，才可撤销独立边界。无法确认则保持边界。保留失败证据，按句柄清理本轮进程和独立运行数据。输出 `bootstrap_observation` 状态、未取到的证据和 `runtime_ready=false`。

#### Stage B 的退出与出站边界

Stage A 的 `hold-blocks` 在管道收到结束信号、管道断开或 TTL 到期后会进入 `FwpmEngineClose0`。guard 自身被终止或 RPC 会话失效时，BFE 也会自动清理动态对象。另一条路径的 `KILL_ON_JOB_CLOSE`、`TerminateJobObject` 和每个成员进程退出没有和 BFE 同步的 API。即便让 guard 持有 Job 句柄，强制终止 guard 仍可同时触发 RPC rundown 与 Job 句柄清理，Windows 未承诺先完成进程退出。延长 TTL 或事后收到 Job 通知也无法约束这个顺序。Stage B 停用这条网络边界路线。[WFP 动态对象寿命](https://learn.microsoft.com/en-us/windows/win32/fwp/object-management) · [Job 终止和通知语义](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) · [进程退出确认](https://learn.microsoft.com/en-us/windows/win32/procthread/terminating-a-process)

`bootstrap_lifecycle_fixture.cpp` 实际创建 Windows Job、根进程及继承 Job 的子进程。模拟控制器和 guard 在 Job 外，可分别按原句柄强制终止。无网络夹具用新文件标记代表独立边界，释放权仅在见证进程。停止进程准入后，正常结束或按 Job 终止，等待根和子进程句柄发出退出信号，再查 `JobObjectBasicAccountingInformation.ActiveProcesses == 0`，最后移除标记。回执记录创建与退出 FILETIME、单调计数和释放瞬间的活动进程数。累计 `TotalProcesses` 仅作诊断。

从仓库根执行，仅运行新编译的 Stage B 自有夹具。将 `$work` 指向执行者可写的回执目录。

```powershell
$fixture = Join-Path $work 'bootstrap_lifecycle_fixture.exe'
g++ -std=c++17 -Wall -Wextra -Werror -O2 -municode -mwindows -static `
  acceptance/local_runtime/bootstrap_lifecycle_fixture.cpp -o $fixture
python -B acceptance/local_runtime/verify_bootstrap_lifecycle.py --fixture $fixture --run-root $work
& ./acceptance/local_runtime/bootstrap_stage_b_inventory.ps1 -Receipt "$work/stage-b-inventory.json"
```

正例覆盖正常结束、控制器异常、guard 异常与超时，要求 `drained < release`。反例 `early-release` 在 guard 被终止后先移除标记，须观测到根进程和子进程仍活着，随后按 Job 恢复清理，预期退出码 3。`proof-withheld` 清理进程后保持标记，预期退出码 4。控制台子系统构建曾把两个 `conhost.exe` 一并纳入 Job，成员核对因此失败并保留标记。使用上述 GUI 子系统构建后，六种场景各匹配预期三次。回执保留早期失败、反例及清理结果。真实网络边界仍待授权与独立验证。

可分别审查两条路线。签名客户端的单次启动另行批准。

| 路线 | 边界与成本 | 最小下一步 |
| --- | --- | --- |
| 已可用的本机 Windows Sandbox 或已有无网来宾 | 从创建开始关闭来宾联网，或使用无虚拟网卡的既有来宾。同一实例全程维持无外网路径，销毁后结束边界。HKCU、共享 DNS、代理和 SDK 均留在来宾。需要额外约 28.36 GiB 负载空间及运行余量。GPU、签名构建图形启动、guest ACE 条件仍未知。 | 监督者先只读核对 `Containers-DisposableClientVM` 启用状态。已启用时，仅批准一次自有程序的 `.wsb` 启动，配置 `<Networking>Disable</Networking>`、禁用剪贴板和设备重定向，只映射夹具来源为只读。核对来宾无联网网卡和无 IPv4/IPv6 外部默认路由，再跑自有父子进程。以后如获准观察游戏，再映射批准的 D 盘测试输入为只读并在来宾中复核副本。需要共享回执时可单独批准一个空的输出映射。 |
| 本机原生与专用 profile | 最小的规则寿命改动是用非动态 WFP 子层和每轮 GUID，规则可跨控制器或 guard 进程退出保留，失败代价是副本的阻断可能残留。静态对象会随 BFE 停止而消失，持久对象也在 BFE 启动时装载。专用 HKCU 无法控制共享 DNS、代理或驱动。 | 仅在接受上述边界且有专用 profile 与共享通道证明时，单独审查自有对象事务的崩溃试验。事先写入 GUID 查询清单，标准回滚只在准入停止、Job 零成员和持有句柄均确认退出后按 GUID 删除。见证进程消失或证据缺失时保持阻断。若要求覆盖 BFE 丢失或不可穷尽的共享通道，采用无外网来宾边界。 |

#### 本机状态与共享通道的最小证据

普通权限盘点中，HKCU profile 与当前 token SID 的已加载 hive 一致。Unity 产品键和默认 LocalLow 目录候选已存在。副本包含 PlatformProcess、QtWebEngineProcess 和 CefViewWing。Dnscache 与 WinHttpAutoProxySvc 是已运行的独立服务进程，BITS 已登记且当前停止。ACE-GAME 和 ACE-BASE 是已登记且当前停止的内核驱动。DNS Client、WinHTTP 和内核进程事件 provider 可以枚举，DNS Operational 日志未启用。监督者后来经正常工具通道确认 `Containers-DisposableClientVM` 已启用、hypervisor 存在、物理内存约 63.1 GiB、Sandbox 0.8.114.0 已安装且 `wsb list --raw` 返回空数组。执行器环境中 CIM 和 WSB 本地服务调用受限。无桌面连接的来宾执行仍待实际验收。

| 缺项 | 以后需要的最小观测 |
| --- | --- |
| HKCU、SDK 本地状态 | 在获准的空白测试 profile 用自有程序比对 token SID、HKCU、Local/Roaming/LocalLow，确认旧 profile 标记不可见。在受控观察中仅导出产品路径有关的文件和注册表操作元数据，核对 SDK、缓存、日志与凭据访问落点。出现旧 profile、HKLM 或 ProgramData 共享写入即停止。 |
| DNS | 在隔离边界内用自有 requester 和自有 resolver 发送唯一测试名，核对 DNS Client 事件的发起 PID、时间、nonce、实际传输方与请求结果。运行前后以 `sc.exe queryex Dnscache` 对照服务 PID。per-call resolver 只覆盖自有夹具的调用形态。无法关联真实代发时保持证据不足。 |
| SDK、WinHTTP 及其他 broker | 使用单次短时的进程、文件、网络记录，按根进程出生、Job roster、映像路径、服务 PID 与连接时序关联 SDK 子进程、WinHTTP 自动代理、RPC/COM/命名管道和 ACE 服务或驱动启动。宿主方案中发现未受约束的 broker 即停止。无网来宾方案仍须采到首个拒绝和归属，才能交付观察回执。 |

只读盘点不发送 DNS 请求或启动 ETW 会话。下面的来宾工作包用于检验本机已有 Sandbox 的自有夹具边界。本机原生与专用 profile 仍是另一条候选路线。[Windows DNS Client 服务](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-dns-client)

#### 无桌面连接的 Sandbox 自有夹具

在宿主用已审查的 Stage B C++ 源编译 GUI 子系统、静态工具链运行库的 `bootstrap_lifecycle_fixture.exe`，复核 SHA-256。宿主的 Python 仅负责准备和监督。以下准备命令生成新 GUID 与只读输入快照，不调用 WSB。从仓库根执行，将 `$fixture` 与 `$fixtureSha` 设置为已审查的自有 EXE 及其 SHA-256。

```powershell
python -B acceptance/local_runtime/sandbox_fixture_host.py prepare --fixture $fixture --fixture-sha256 $fixtureSha
python -B acceptance/local_runtime/test_sandbox_fixture_plan.py -v
```

每轮只映射 `D:\ArkDPS-ARK40\CN-2.8.01\runs\wsb-<GUID>\input` 中固定的 PowerShell 脚本、EXE 和 manifest，且该映射只读。唯一可写映射是同轮新建的空 `output`，宿主计划及 CLI 日志所在的 `host` 不映射。准备阶段保存两方实际路径与固定 XML 到 `host/plan.json`，禁用网络、剪贴板、音视频与打印重定向和 vGPU，内存为 4096 MiB。XML 没有 LogonCommand。[Windows Sandbox 配置](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file)

计划里的 `cli` 为当前用户 WindowsApps 下的 `wsb.exe`，四个参数数组如下。配置 XML 与完整的 `-c` 字符串各占一个参数。审阅 `bootstrap_plaintext` 即可核对编码命令所包含的来宾操作。

| 操作 | 参数数组 | 单次限时 |
| --- | --- | --- |
| 启动前及回读 | `["list","--raw"]` | 8 秒 |
| 启动 | `["start","--id",GUID,"--config",XML,"--raw"]` | 90 秒 |
| 来宾执行 | `["exec","--id",GUID,"-c",COMMAND,"-r","System","-d","C:\\","--raw"]` | 120 秒 |
| 精确清理 | `["stop","--id",GUID,"--raw"]` | 30 秒 |

`COMMAND` 用来宾内置的 Windows PowerShell，使用 `-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand`。执行策略仅用于这一来宾 PowerShell 进程。它先核对 manifest 哈希，再只复制两个固定输入到 `C:\ArkDpsWsb-Local-<GUID>` 并逐个核对哈希，随后从该本地目录执行。原生自有夹具通过 `Start-Process -WindowStyle Hidden` 启动。来宾使用内置运行库。控制器通过映射输出取证。[Windows Sandbox CLI](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-cli) · [Windows PowerShell 进程级执行策略](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_powershell_exe)

后续执行仅由监督者在已验证可访问 WSB 服务的正常工具通道进行。审阅计划与哈希后，使用 prepare 输出的 `$runId` 和 `$planSha`。日常只执行第一条。第二条仅用于宿主中断或清理未确认后的同 GUID 恢复。

```powershell
python -B acceptance/local_runtime/sandbox_fixture_host.py execute --run-id $runId --plan-sha256 $planSha
python -B acceptance/local_runtime/sandbox_fixture_host.py recover --run-id $runId --plan-sha256 $planSha
```

启动前 list 必须解析成功并为空，已有实例时退出且发不出 start 或 stop。用独占文件记录空列表和新 GUID 的启动意图。exec 需要成功的 start 回执明确返回同一 GUID，且第二次 list 仅显示该实例。若 start 超时、返回其他 ID 或回执格式未知，跳过 exec。恢复仅针对原请求 GUID，且只在 start 正确确认它或后续 list 明确列出它时可 stop。最多五次 list 回读、两次精确 stop，轮询间隔为两秒，请求 GUID 连续两次确认为不在列表才满足清理回读。其他实例由原所有者管理。命令超时只回收本次 CLI 调用，不能推断其服务端动作已取消。没有明确归属或回读失败时保存失败和启动意图，后续先复核原 GUID；系统强制结束宿主进程后同样使用原计划复核，不能自动接管其他实例。

| 输出 | 通过条件或用途 |
| --- | --- |
| `host/plan.json`、`start-intent.json`、`start-ack.json` | 固定参数、输入清单哈希、唯一 GUID、空基线及已辨认的 start ID。 |
| `host/cli-*/NN-*.json`、`host/run-receipt.json` | 实际调用 UTC 起止、原始 stdout/stderr 的 Base64、可读解码和退出码或超时。先记录 start 的退出码与 HRESULT，退出码为零时再解析返回 ID。夹具通过需来宾回执有效及 cleanup.status 为 `absent_confirmed`。未知状态保留为 `start_outcome_uncertain` 或 `cleanup_unconfirmed`。 |
| `output/guest-receipt.json` | schema 1、GUID、输入哈希、System SID、会话/构建、本地标记独立且删除、IPv4/IPv6 网卡与活动路由、四组回环 TCP/UDP 正对照、两组自有 Job PID/出生/退出与文件标记时序。只读查询无法完成、出现非回环路径或缺证据均失败。 |
| `output/bootstrap-error.txt`、`guest-error.txt`、`*.stdout.json`、`*.stderr.txt` | 保留相应阶段错误及子进程记录。WSB 无 stdout 回传时从映射输出取证。映射不可用时保留宿主 CLI 失败回执。 |

报告的无外网路径来自禁网配置与来宾活动接口和路由枚举，回环正对照仅发往 127.0.0.1 和 ::1。文件 marker 仍只证明存活见证者内的进程顺序。来宾 System 自测不包含图形用户会话、GPU、原签名客户端、ACE、真实首跳或终局验收。`bootstrap_observation=not_executed`，`runtime_ready=false`，ARK-39 继续等待。原始路线仍为 LocalArknights 与当前 PC 客户端。

#### Sandbox start 意外退出后的诊断与无映射对照

2026-12-03 23:02:53–23:03:04（+08:00）的监督轮次 `2ee5de8a-90e3-46b8-9b70-e25efe7bd249` 返回原生退出码 2151088390，即 `0x80370106`（`HCS_E_UNEXPECTED_EXIT`）。stdout 为空，失败发生于 start，exec 尚未调用。旧回执的 JSON 解析错误遮住了原生首错，旧 CLI 日志已经对本地化 stderr 作过有损解码。五次自动回读与监督者额外一次回读均为空，所有权与清理维持 `start_outcome_uncertain`。该错误表项只描述 VM/容器意外退出，当前证据无法归因到组件、权限、映射或 LocalArknights。保留原轮次及 CLI 文件供复核。[HCS HRESULT 表](https://learn.microsoft.com/en-us/virtualization/api/hcs/reference/hcshresult)

只读脚本在起止两侧各加一分钟，用 UTC 带 Z 的 XPath 查询现有 Application、System、Hyper-V Compute、Worker 与 Hypervisor。任何读回事件缺少原 XML 时间或越出窗口时，该通道记为 `query_time_invalid`。保留实际 XPath、选中事件的原 XML、RecordID、ActivityID、RelatedActivityID、provider GUID、版本及可读的 provider 模板。后续发现的关联 ID 可通过 `-RelatedId` 提供给同一查询。最早回执的 `FilterHashtable` 把 UTC 值按本地时间解释，早查八小时。其窗口结论已经撤回。原回执和通道权限/启用元数据保留。[Host Compute Service 现有日志](https://learn.microsoft.com/en-us/virtualization/windowscontainers/troubleshooting#host-compute-service)

```powershell
& ./acceptance/local_runtime/sandbox_start_diagnostics.ps1 -Receipt $newReceiptPath
```

证据仍不足时可审查一次无映射对照。先从原计划的 SHA-256 复核实际失败轮的 XML 和 WSB 参数，再生成新 GUID。WSB 路径、禁网、全部重定向关闭、vGPU 关闭、4096 MiB 与启动/清理限时继承原轮。XML 的唯一变化是删除含两项宿主目录的 `MappedFolders`。新计划只含 list、start、stop 三组参数；没有 exec 或 connect。以下为静态准备命令。

```powershell
python -B acceptance/local_runtime/sandbox_fixture_host.py prepare-unmapped --baseline-run-id 2ee5de8a-90e3-46b8-9b70-e25efe7bd249 --baseline-plan-sha256 882b6f406fccda97bf607164bbd2ac83b5eb21ed2edf5199bf63e3f3b29b07f1
```

监督者审查后可在正常工具通道用上节的 `execute --run-id $runId --plan-sha256 $planSha` 运行生成的 start-only 计划。start 前需要空列表，成功需明确返回本轮 GUID，且 list 只见本轮 GUID。只有已确认归属的本轮 GUID 才可 stop。两次读回缺席方可确认该运行已清理。超时或异常继续保留启动意图与回执，后续仅对同一计划使用 recover。若无映射启动成功，可排除本机在本次条件下连最小禁网来宾也无法启动的判断，映射交互值得单独核查。若仍出现同一 HRESULT，可确认映射不是该错误在这次观察中出现的必要条件。一次对照不足以锁定映射路径或底层组件，也不验证来宾 exec、原生客户端、图形或 ACE。

2026-12-03 的映射轮和无映射轮均已由监督者完成管理员只读 UTC 重读。两轮各保留 20 条 Compute、Worker、VSmb 事件。Worker 18500 后分别经 263.164 ms 与 157.020 ms 报告 18515 来宾发起重置，之后 HCS 通知为 `0xC0370106`。创建或启动的 `0xC0370103` 为异步 pending，终止的 `0xC0370110` 为 already stopped。事件中的 Compute SystemId 与 Worker 18500/18515 的 VmId 一致。WSB 请求 GUID 与内部身份目前只有轮次及时间关联。3086 渲染出的异常 GUID 可解为内部 ID 的 UTF-16LE 前八字符，只用于诊断呈现疑点。18515 模板只有 VmName 和 VmId，尚无触发重置的组件、bugcheck 或启动原因。无映射轮也创建 Windows 自有 os 和 SharedMemory$ VSmb 端点。用户目录映射的缺席可以复现故障，系统内部端点的出现没有给出故障原因。

下一取证工作包将一次无映射禁网启动与一段宿主 ETW 对齐。优先使用本机已枚举的 Compute、Chipset、CrashDump 及其频道关键词，避免整套 WPR、网络包、进程清单、账户枚举和转储。以 WSB CLI 的 UTC、Compute SystemId、Worker VmId 和 ActivityID 建链。相同内部 ID 或明确关联的 ActivityID 可以将前置错误配对到该 VM。仅有时间吻合时标记为时间关联。公开 Host Compute Service 文档区分 guest crash 通知和系统退出，guest 未送达 crash 报告时不能用空结果排除 bugcheck。[微软 HCS 诊断](https://learn.microsoft.com/en-us/virtualization/windowscontainers/troubleshooting#host-compute-service) · [HCS CrashReport 字段](https://learn.microsoft.com/en-us/virtualization/api/hcs/schemareference#crashreport)

工作包先用 PLA 在 `Service` 命名空间创建仅属本轮的临时 Data Collector Set，读回原生 `Duration` 后才启动。服务安排采集到期，收集器集注册仍须删除。先以同三项 provider 和 16 MiB 环形 ETL 做一次 12 秒探针。独立观察者须见到启动控制器退出后会话仍在、随后自然停止，并读回保存对象与活动会话均已消失。探针失败时中止，按精确名称、所有权标记与输出路径回滚。

在 `SetXml` 和 `Commit` 两阶段，只有当前冻结配置下的 `LogAppend`、`TaskArguments` 与 `SubdirectoryFormatPattern` 可按精确 XPath 接受 `PLA_S_PROPERTY_IGNORED`。所有其他验证项均中止；启动前仍需独立读回已保存的 DCS。[MS-PLA 验证规则](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-pla/f8a66399-fa9d-4535-8528-fd57adfabf6c)

探针通过后，第二个精确名称才可启动目标 25 秒的同配置采集，并接纳普通令牌的一次无映射、禁网、4 GiB WSB 启动。25 秒是配置时长。调度、ETW 停止、读回、删除与 WSB 自己的归属清理分别记录。到期、错误和取消都关闭提交窗口。只有核实本轮归属后才允许停止、删除和读回；归属、操作结果或清理不确定时保留原证据并中止。活动采集、一次 Sandbox 启动以及该新时窗的受保护事件读回分别按工作包范围交监督者审批。本计划只完成离线核验，`bootstrap_observation=not_executed`、`runtime_ready=false`。[Microsoft PLA Duration](https://learn.microsoft.com/en-us/windows/win32/api/pla/nf-pla-idatacollectorset-get_duration) · [Microsoft PLA Service 与 Session 命名空间](https://learn.microsoft.com/en-us/windows/win32/api/pla/nf-pla-idatacollectorset-commit)

### ARK-50 同一启动轮次的 SDK 观察

使用上面的 M1 本机直启入口，增加 `-ObserveSdk` 生成新轮次。冻结计划绑定同一 SID、源代码 SHA-256 和 17 项客户端输入。正常 UAC 的启动授权窗口为 2 分钟，游戏观察窗口为 45 秒，根进程退出确认最多再等 10 秒。观测器保留正常启动得到的根句柄并校验专用副本映像。它按原生 PID 和出生时间记录指定 SDK 文件的使用样本。由同轮 `-logFile` 提取已知配置调用标记、可见的版本 URL 和 SDK 结果字段名。URL 查询串、未知路径、结果值及产品备份留在本轮私有目录。

```powershell
$round = & .\acceptance\local_runtime\prepare_host_direct.ps1 -ObserveSdk | ConvertFrom-Json
& (Join-Path $round.run_root 'invoke_host_direct.ps1') -PlanSha256 $round.plan_sha256 -PreflightOnly
```

通过预检后，用 `$round.execute_command` 显示的正常 UAC 命令执行本轮。每轮使用 `runs\host-direct-normal-<GUID>\private` 的受限 ACL 保存 Unity 日志、备份及 `host-bootstrap.json`。以 `root-only` 的退出回执判定根进程，未确认的子进程退出保留为未知。执行器无法得到提升句柄时，本轮 `runas-error-*.json` 保留原生错误，换有正常交互 UAC 的同 SID 环境执行未消费轮次。文件使用样本无法确认已读取的字节或未采到的短时读取。日志里未出现的 HTTP 路径和响应保留为未知。

直启执行器通过 `runs\.m1-host-direct.lock` 的独占文件句柄原子占用同一台 M1 测试台。拿到句柄后才再次检查游戏进程、预留轮次和备份状态。占用持续到根进程退出处理和回执写入结束。Win32 32 表示已有执行器持有门闩，此轮保留 `launch-refused-*.json` 并仍可重试。门闩文件可能长期存在，其存在与当前所有权无关。占用进程异常退出后，下一轮仍须通过游戏进程检查。

实机轮次 `29be526a` 在 45 秒内取得 65 次文件使用样本。该查询约每 500 毫秒抽查三个名称，零命中仍可能存在读取或短时打开。SDK 观察模式另外尝试读取现有 Security 审计日志，按根映像、PID 和原生出生至退出时窗筛选 `4656`、`4663` 和 `4658`。`4663` 的 `ReadData` 表示使用了经审计的访问权，不能得出每次读取的字节数或精确的调用栈。`file_audit` 区分查询失败、没有匹配记录和已观察到事件。私有回执可能包含副本内的相对文件名，分享时只提取必要摘要。当前用户模式下短读取夹具会保留定向查询的访问错误，事件解析回归不能作为本机事件源可用的证据。[Windows 文件系统审计](https://learn.microsoft.com/windows/security/threat-protection/auditing/audit-file-system) · [事件 4663](https://learn.microsoft.com/previous-versions/windows/it-pro/windows-10/security/threat-protection/auditing/event-4663)

`FileAuditSelfTest` 用自有进程完成 500 毫秒以内的一次文件打开、读取和关闭。退出码 0 要求现有原生事件源也观察到对应序列，缺原生证据时返回 2 并保存原因。使用包含门闩的新候选生成轮次。早期冻结包不具备这道原子占用。

### ARK-50 自有 Frida 夹具

`acceptance/local_runtime/frida_fixture.py` 使用准备包自带的 x64 Python 3.12.10、Frida 17.26.1 及固定 SHA-256 的 Gadget。夹具自行加载 Gadget。控制器通过原生启动句柄核对映像、PID、出生 FILETIME 和夹具构建 SHA-256，认证回环会话后才加载脚本。脚本限于该夹具的四个专用导出。

```powershell
& "$package/python/python.exe" -I -B acceptance/local_runtime/frida_fixture.py `
    --package $package --compiler $mingwGxx --run-root runtime/ark50-frida-check
```

READY 之后，夹具创建随机标记文件并做 32 轮真实打开、读取和关闭。原生 QPC 独立计时，控制器核对每轮标记、句柄、读取长度和关闭结果，再核对真实 WinHTTP 请求、服务端访问记录及返回长度。回执分别记录 1 毫秒以内的轮数及整套事件是否齐全。Gadget 认证令牌随夹具退出删除。[Frida Gadget](https://frida.re/docs/gadget/)

这组回执的被测对象是自有夹具。真实客户端的 SDK 初始化、请求和响应消费仍待取证。在旧 2.8.01 样本中，源安装与专用副本的基础和热更清单版本相同。安装清单、`config.ini` 和两项 SDK 状态文件的存在差异只作为待验证线索。两个时段的 Unity 日志属于不同进程，用户口述的版本提示也缺服务响应正文。`runtime_ready=false`。

专用副本升级后，先确认实际文件版本、布局和构建指纹，再重新冻结准入清单。保留既有未知构建拒绝行为，旧版本哈希和运行回执只用于复核旧构建。

固定国服 2.8.01 旧实机日志经过 `U8Config._ValidateGameConfig`、`CreateGetLatestGameRequest` 和 `BuildGameUpdateV2ApiUrl`。版本 29 元数据中，`SDKInterfaceWIN.HGU8SDKLoadExtraConfig` 是接受 `Int32 index`、返回 `Void` 的 P/Invoke。托管 `LoadExtraConfig` 和 `PublicLoadExtraConfig` 返回 `String`。这为观察提供类型线索，配置来源与时序仍以实机样本为准。仅以属性权限打开专用副本中白名单内的文件，Win32 文件使用查询若失败则保留 NTSTATUS。原安装的 SDK 状态文件保存原位。旧首跳夹具仍用于路由回归，整票的 `runtime_ready` 由真实客户端对 LocalArknights 的请求、响应消费、SDK／资源链及 BetterBattle 就绪共同授予。[Windows 文件信息类](https://learn.microsoft.com/windows-hardware/drivers/ddi/wdm/ne-wdm-_file_information_class)

#### SDK 配置与路由的磁盘数据流

ARK-50 的磁盘分析使用元数据 v29 与 AMD64 PE，不加载 SDK、不打开进程，也不读取五项配置的内容。元数据 SHA-256 为 `b441c2bcee7b8fd309894239156ebff019d36cf76180901f45a8a231e99b0084`，GameAssembly 为 `814b3bc4344cc46df5d1e0b5817acb41510f46d22e611c509688e9829e660c81`。下列地址都是对应模块的 RVA；报告中的 VA 使用 PE 首选基址 `0x180000000`，不是运行时地址。

`inspect_lifecycle_metadata.py --profile sdk-routing` 保留原来的声明输出。新增 `inspect_sdk_routing_native.py` 校验代码模块名、方法数、每个方法指针的可执行区间，再用 image 内方法 token 的低 24 位减一查表，不能用全局方法定义索引充当槽位。泛型方法经 method spec、generic method table 和 code registration 映射。原生字段表补出字段偏移及 static 标志；值类型的偏移含 16 字节对象头，内联值负载须减去它。工具按 AMD64 chained unwind 合并拆开的函数片段，再核实调用指令边界，避免把初始化尾段误报为无名调用者。格式依据为 [Il2CppDumper 的注册结构](https://github.com/Perfare/Il2CppDumper/blob/master/Il2CppDumper/Il2Cpp/Il2CppClass.cs)、[方法 token 查表](https://github.com/Perfare/Il2CppDumper/blob/master/Il2CppDumper/Il2Cpp/Il2Cpp.cs) 和 [Microsoft x64 unwind](https://learn.microsoft.com/en-us/cpp/build/exception-handling-x64)。工具只接受唯一通过校验的映射，失败时停止。

从仓库根运行；`$evidence` 是已存在的独立输出目录，每个输出文件须尚不存在：

```powershell
$game = 'D:/ArkDPS-ARK40/CN-2.8.01/game'
$metadata = Join-Path $game 'Arknights_Data/il2cpp_data/Metadata/global-metadata.dat'
$objdump = 'C:/Program Files/AMD/ROCm/6.2/bin/llvm-objdump.exe'
python -B tools/inspect_sdk_routing_native.py $metadata (Join-Path $game 'GameAssembly.dll') `
  --metadata-sha256 b441c2bcee7b8fd309894239156ebff019d36cf76180901f45a8a231e99b0084 `
  --native-sha256 814b3bc4344cc46df5d1e0b5817acb41510f46d22e611c509688e9829e660c81 `
  --objdump $objdump --output (Join-Path $evidence 'sdk-routing-native.json')
python -B tools/inspect_sdk_pe.py (Join-Path $game 'U8SDK.dll') `
  --sha256 b2cca3f7338d43290dbd0edbaa93b2ac73f44b1ddd43ca515a61255f0d3a7bc9 `
  --objdump $objdump --function-rva 0x64260 --function-rva 0x558b0 `
  --function-rva 0x67e00 --function-rva 0x688c0 --function-rva 0x34710 `
  --function-rva 0x4f600 --function-rva 0x4eab0 --function-rva 0x4f8d0 `
  --output (Join-Path $evidence 'u8-native-dataflow.json')
python -B tools/inspect_sdk_pe.py (Join-Path $game 'hgsdk.dll') `
  --sha256 0a761f71682b48cfbed1ff322a2cc5d64e6fd5b11f0f214cb9edce474f44745b `
  --objdump $objdump --function-rva 0x66e60 `
  --output (Join-Path $evidence 'hg-native-dataflow.json')
```

报告包括输入及工具 SHA-256、类型字段、方法定义索引、参数、flags/static/PInvoke、模块注册、方法 RVA、指令及其引用。静态托管字符串默认只输出长度和摘要；SDK 路径只输出五项已知配置名称。报告维持 `runtime_ready=false`。

| GameAssembly 方法 | 定义索引 | RVA | 已核实的普通代码路径 |
| --- | ---: | --- | --- |
| `U8SDKInterface.PublicLoadExtraConfig` | 321490 | `0x58a8dd0` | 按实例虚表分派；此原生体与其他托管方法共享，不能无条件全局 hook 它 |
| `SDKInterfaceWIN.LoadExtraConfig` | 321740 | `0x5e12810` | 注册 action，取得整数索引，调用 SDK，再返回闭包中的字符串 |
| `SDKInterfaceWIN.HGU8SDKLoadExtraConfig` | 321738 | `0x5e11d20` | static PInvoke：`Int32 index → Void`，调用处也有内联 PInvoke |
| `SDKInterfaceWIN.DataActionCallback` | 321712 | `0x5e112b0` | static：`(Int32 index, String paramValue) → Void`；按索引取出并删除 action，再调用它 |
| `U8Config.ConfirmExtraConfig` | 232252 | `0x6b11e80` | 将 40 字节 `InitExtConfig` 负载存入 `m_extraConfig` |
| `NetworkOptions._FindActiveRouter` | 231898 | `0x6b0b930` | 根据 serverType、enable 及缓存选择路由 |
| `NetworkOptions.BuildGameUpdateV2ApiUrl` | 231901 | `0x6b0adf0` | 从有效路由取 `gameUpdateV2ApiUrl`，构造完整版本查询 URL |
| `SDKInterfaceWIN.HGU8SDKV2Init` | 321721 | `0x5e123c0` | static PInvoke：`String env → Void` |

配置的正常路径为：`U8ExternalTools.InitSystemsWithExtConfig`（`0x2cc9d30`，包含 chained fragment `0x2cc9e1a`）在 `0x2cc9e3f` 调用 `PublicLoadExtraConfig`，在 `0x2cc9e51` 调用 `_HandleInitExtConfigs`（`0x2ccc320`），在 `0x2cc9e92` 调用 `ConfirmExtraConfig`。`_HandleInitExtConfigs` 的非空分支使用 `JsonConvert.DeserializeObject`；空串或解析异常返回 `InitExtConfig.EMPTY`。方法存在 XLua hotfix 分支，静态普通分支不能证明当次运行采用了它。

若解析结果的 `networkOptions` 非空，非空 `routerUrl` 在 `0x2cc9f70` 交给 `Networker.OverrideNetworkRouterUrl`（`0x6ae9420`），写入 `Networker+0x50`；其余网络字段经 `ToNetworkConfig`（`0x6b0b780`）后，在 `0x2cca0c1` 交给 `OverrideNetworkOptions`（`0x6ae9260`）按服务器类型保存。这里没有发现向 `RouteConfig.gameUpdateV2ApiUrl` 赋值。版本 URL 的正常构造路径直接读取当前 RouteConfig 的 `+0x28`，因此仅替换 `networkOptions.routerUrl` 不足以证明版本首跳已转换。

路由缓存只有在 `m_cachedActiveRouter` 非空、`m_cachedServerType == serverType` 且缓存条目 `enable` 为真时复用；否则扫描 routers 中第一个类型匹配且启用的条目，保存条目或 null 及当前类型。没有可用版本基址时，构造函数记录错误并返回空串。非空时调用 `CreateGetLatestGameRequest`（232154，`0x6b07e00`）和 `GetLatestGameRequest.MakeRequestUrl`（`0x6b08730`），追加的静态查询键为 `appcode/channel/version/platform/sub_channel/source`。尚未取得这些字段的实际值、HTTP 方法、响应结构或网络消费证据。

SDK 的回传也已连到原生代码：Windows 包装在 `0x5e128e4` 调用 AddAction，以返回的整数调用 SDK 的 `HGU8SDKLoadExtraConfig`，随后直接读闭包的 `defaultValue` 返回，没有等待异步结果的代码。U8SDK 的同名导出为 `0x3d110`，传 index 到 `0x64260`；后者在 `0x646c7` 调用 `0x558b0`，该函数在 `0x55aaf` 调用 singleton `+0x8` 的回调。`HGU8SDKInitDatacallback`（`0x35220`）将两个回调保存到 `+0x8/+0x10`。托管回调按 index 找回委托，闭包方法 321771 将字符串写入闭包 `+0x10` 的 `defaultValue`。这是静态同步回传路径；实际 action 值、JSON 结构和异常分支仍须同一新 PID 实测。

SDK 文件来源有以下磁盘引用：U8SDK `0x4f600` 拼出 `/U8Data/config/u8ExtraConfig.bin`，调用 `0x4eab0` 后把字符串写入配置 singleton `+0x470`；`0x64260` 后续读取同一偏移。`HGU8SDKInitLibrary` 在 `0x3e076` 调用 PreInit 实现 `0x67e00`，之后在 `0x3e07b` 经 `0x34710` 调用上述额外配置加载。PreInit 在 `0x67e63` 调用 `0x59a50`，其中有 `config.bin/config.gryph` 路径引用；V2Init 的内部实现也会调用它。hgsdk `0x69900` 引用另外两项 SDK 配置名称。它们证明源码路径及缓存关系；实际文件 API 的成功/失败、解码方式及读取先后尚未由运行事件核实，不能用这些引用宣称实际读过文件。

`V2PublicInit<T>` 的泛型实现为 `0x48b5950`。调用者 `U8ExternalTools.<InitSDKWhenRemoteConfigReady>d__50.MoveNext`（`0x2cc2e70`）在 `0x2cc35e1` 取得 NetworkOptions.configuration，根据内联 `Configuration.devsdk`（负载 `+0x60`）选择静态字符串：false 为 `prod`，true 为 `stable`；在 `0x2cc364f` 传给 V2PublicInit。该泛型保存 env 并通过 InvokeNextFrame 调度闭包，`<V2PublicInit>b__2`（321597，`0x49703a0`）再将 env 分派到实例 V2Init，Windows 实现为 `0x5e135c0`。没有证据把 env 当成 URL 覆盖参数。

后续最小测量入口选择唯一的 `SDKInterfaceWIN.LoadExtraConfig` 返回边界及 `BuildGameUpdateV2ApiUrl` 返回边界，分别取得配置结构与原始完整目标；同时记录 InitSystems/ConfirmExtraConfig、SDK 原生 InitLibrary/PreInit/LoadExtraConfig 的调用序号。不能只 hook 可能被内联跳过的 PInvoke stub。`HotUpdateViewController.<_OnStartCoroutine>d__41.MoveNext` 在 `0x1f288e5` 调用 InitSystems，先于其 `StartWorkflow`；登录启动协程也有调用，不能假定只有一次初始化。

#### 窄 SDK 观察器与冻结执行

`acceptance/local_runtime/sdk_route_probe.js` 已实现两个唯一字符串返回边界的观察。配置只公开字段结构、类型、长度和 SHA-256；仅提取已证实的 networkOptions 七个 URL 字段（routerUrl/gameServerUrl/sdkServerUrl/u8ServerUrl/hotUpdateUrl/configUrl/versionUrl），完整地址/模板留在 private_network_targets，字段缺席单列 present=false。其它账号、支付和令牌字段不采原值。版本 URL 的完整原值留在私有回执，公开目标去除查询参数/凭据或只留长度摘要。公开回执递归剥离所有 private_ 字段。只有冻结 policy 精确登记的原始完整 URL 可以替换成数字回环 HTTP URL。未知目标、空/非法配置、异常字符串长度、过期配置、已证覆盖缺失及目标未齐时的版本转换都失败；覆盖的返回边界不会保留原始外部目标。这个保证限于登记的返回边界，未声称隔离 SDK 的所有其它联网途径。

`sdk_route_inputs.py` 从固定 PE 生成模块/入口指纹，拒绝未知模块哈希和共享入口。String 的长度、字符及新建/保留通过登记的 C API，hgsdk 三项导出只记调用序号，不解码参数。源码还登记 U8SDK 的 PreInit 实现体 `0x67e00`，因为 InitLibrary 会直接调用它、跳过命名 PreInit 包装。实际游戏的 String/GC 调用、SDK 时序及返回值仍须实测；原生夹具的等价 API 不证明游戏 GC 行为。

`sdk_route_client.py` 在正常 UAC owner 启动客户端之前布防 NativePcFridaRuntime，收到私有 root-created 记录后复核原生 PID、出生、父进程和映像。它只向运行时暴露这一出生，不扫描/附着已有游戏。会话复用现有 token 认证、普通 Windows DLL loader 和保留/释放生命周期，使用 `create_script → handler → load`，不启动战斗观察器。加载超时不会丢掉仍活跃的脚本所有权。

父 owner 保留原启动句柄和原子启动锁，先完成同 SID/17 项输入及已知 HKCU/LocalLow 备份。控制器发出与 run/PID/出生绑定的停止请求后，父 owner 仅结束自己的 root、确认退出，随后释放脚本和认证会话。从收到原生 root 记录起，加载、全模块等待及后续观察共用 25 秒总期限，owner 原限 45 秒，root 退出等待 10 秒，控制器清理等待最多 40 秒。阻塞的 ReadFile 可能持有 onLeave，因此进程退出必须先于会话释放。保留私有备份，不自动覆盖恢复用户此后产生的状态；未登记 SDK 子进程不附着、不终止，也不声明整棵进程树已清理。

文件事件来自本进程 CreateFileW/ReadFile/CloseHandle，关联允许 SDK 目录下的句柄、返回结果、读取字节和 QPC。相邻未知文件名在公开回执中散列，完整路径只留私有。未跟踪 NtCreateFile、映射读取及异步完成；零命中不能证明 SDK 没读文件。READY 只代表脚本已布防。完整测量要求各已观测调用在自己的验证挂钩之后、配置/版本返回与入口关联、完整目标集就绪且无已证缺口；未观测入口单列未知，不推断漏采。初始目标模块存在或原生状态见证已提前调用时，按受影响入口报告覆盖缺失。DLL loader/静态初始化在模块通知前的活动仍未证明。

以下命令仅运行自有原生夹具，不启动游戏。复用已有夹具的实际 I/O、WinHTTP 消费者和匹配的 Python/Frida：

```powershell
$package = 'D:/ArkDPS-ARK40/CN-2.8.01/ark41-prepare-rc56-332e67a/A/ArkDPS'
& "$package/python/python.exe" -B acceptance/local_runtime/sdk_route_fixture.py --package $package --compiler 'C:/msys64/ucrt64/bin/g++.exe' --run-root '<独立夹具输出>'
```

9a707ad 的历史源码在真实 Frida 会话的 14 个全新自有进程通过：登记目标转换及本地响应消费；空字符串/空对象、非法 JSON、畸形长度、错误目标、错误模块/构建/出生、过期配置、初始化已发生、模块已预载，以及本地不可用。入口事件来自原生调用，文件 nonce/句柄/实读量与原生 QPC 独立对账；没有用 JSON 回放或手工 send 冒充入口。版本函数先返回原始 HTTPS 目标，消费者只在同一脚本替换后才读到本地 33 字节响应。各场景使用同一脚本；空 routes 的候选 policy 另经真实原生拒绝场景验证。SDK 脚本不授予 runtime_ready。2676171 的旧短事件成果保留。

`prepare_sdk_route.py` 只生成新轮次代码/配置包，核对 17 项游戏输入，冻结脚本、入口、SDK、policy、Gadget、代码依赖及准备包 Python/Frida 的哈希。它不复制游戏资源、不运行客户端。源码只接受已登记构建，不能用目录名或新读出的未知哈希放行。policy 默认空 routes，用于捕获并拒绝尚未登记的版本目标；没有将自有候选 URL 冒充实际客户端值。配置期限 120–3600 秒，默认 900 秒。

```powershell
# 仅在已安排的后续执行窗口按需重建，不自动发起 UAC。
python -B acceptance/local_runtime/prepare_sdk_route.py --ttl-seconds 900
# 输出给出 plan SHA、entry SHA、预检和正常 UAC 命令。
```

本轮原冻结包为 `host-direct-normal-c634f8bc-31b0-444d-8d4a-2b16b9ed901d`，plan SHA 为 `d368bbf959993b3b96b0ea57d4993d0ca2636a9586fee642b4e16152ad92d7dd`，脚本 SHA 为 `0489881b23f47fc22d3d807aeff12a199d9c853f94f69bcc409bb31e5a7e2a03`，空 routes policy SHA 为 `62c6040adce04a6083fac8206dffcb069545c15b4d3811e503930bf9cbe8e7f5`。其对应原生矩阵 13/13 通过，78 项包内文件与 35 项既有 Python 文件冻结，包内控制器从准备版 Python 成功导入。这个未消费的包保持原样；源码后续收尾的晚加载、内部 PreInit、完整测量和命令修复没有回写它，当前源码矩阵另留脚本哈希。

执行器 11:11:36Z 的正常 RunAs 在返回句柄前报 `0xc0000142`。监督者在正常会话再次预检通过，于 11:14:47Z 进入 Windows UAC，11:17:01Z 返回“操作已被用户取消”。不推断取消来自点击还是超时。这不是自动审批审查拒绝。attempt、private 和 SDK summary 均未创建，游戏/SDK/Gadget 没有启动，包未消费。停止自动重试；待用户方便处理系统弹窗后由监督者安排一次。若届时已过期，按同候选和同版输入重建计划，不能原地放宽期限或哈希。

2026-12-05 续作取代上述 UAC 等待状态：监督者的 3221db83 新轮已经正常通过 UAC、17 项输入与产品状态备份，普通 Gadget loader 完成验证（0.169 秒）。约 9.2 秒退出来自控制器的 sdk_route_ready_timeout → stop-request，而不是游戏自然早退或 ACE/API 拒绝。GameAssembly 首次宿主采样约 8.75 秒，仅说明旧 8 秒握手不足以代表模块加载完成，不推定未采样 SDK 的读取行为。

当前实现分开两项协议：watcher_armed 只在文件钩子与模块监听安装后确认；全模块 READY 仍要求所有登记模块的路径、哈希、入口均验证并安装成功。8 秒只保护脚本安装/armed 握手，不等待三 DLL 到齐。控制器按消息类型处理 progress/armed/ready/failed/JS error；模块等待使用原 25 秒总期限，不从 READY 重新计时。回执记录 module_seen（含未匹配）、安装阶段、installed/pending，区分等待加载、校验失败、JS 异常与模块总期限；不将 armed 或空 events 追认为完整覆盖。

2e2bfc5 的三模块历史矩阵 7 项和回执保留：它已证明延迟加载可越过旧 8 秒握手、缺失/大小写/指纹/JS 异常的行为；当时 nested_init_load 仍因全局 READY 拒绝 SDK 初始化。3476 实机后来证实当前 U8 入口已先挂钩，后续 hgsdk 只是未来依赖，因此这个拒绝不能用来证明漏采。当前按入口模型如下，取代该旧顺序假设。

```powershell
& "$package/python/python.exe" -B acceptance/local_runtime/sdk_route_modules_fixture.py --package $package --compiler 'C:/msys64/ucrt64/bin/g++.exe' --run-root '<独立多 DLL 夹具输出>'
```

2e2bfc5 的历史 SDK 返回矩阵增加 network_fields_privacy，15 项通过：同一原生配置返回确实留存四个白名单 URL/模板，三个缺席字段保持缺席，公开回执没有原始查询秘密、凭据或非白名单字段值。该轮两个矩阵共享脚本 SHA `6ebdca86b7819eaf9d51863144da63a225e4ad0192ccce4abd12558622c0f08b`，不由 fixture 授予真实 runtime_ready。

准备器仅给 Windows PowerShell 子进程指定标准 WindowsPS 模块路径，避免继承宿主路径导致 Get-FileHash 无法加载。回归用自有临时冲突 Utility 模块实际重现子进程失败，再以同一命令和局部 env 验证 SHA 成功；父环境、全局 PSModulePath、执行策略和 profile 均不改。新轮次必须重新冻结，不复用 9a707ad 原包或 3221 消费回执。本次编码执行器不触发 UAC/游戏，由监督者正常会话进行有新增测量目的的实际采集。

#### 按入口记录覆盖与未来依赖

3476e0bf 实机同一 root33496 的事件为 U8SDK installed(153) → hgsdk pending(154) → HGU8SDKInitLibrary call(155) → 全局 late_ready(156)。这证明旧门禁把后续依赖未加载当成当前入口漏采；并非普通 loader 或 U8 hook 被拒绝。当前脚本分别记录 watcher_armed、模块身份/入口指纹验证安装、完整目标集 READY、每个入口的 installed_sequence / first_call_sequence / call_count / coverage。Interceptor.attach 返回或真实 onEnter 回调本身提供挂钩活动证明；已验证 hook 的首次观测调用可以早于未来依赖的 READY。

初始目标模块（真实游戏包含 GameAssembly/U8SDK/hgsdk）已存在时，先核对模块和入口指纹，再按受影响入口记 initial_module_present 缺口。仅自有夹具使用已验证的原生初始化计数见证；若安装时计数非零，记 initial_entry_state_nonzero，不能把挂钩后的正常计数变化倒算成漏采。没有调用的入口保留 await_first_call/未知，不凭未来依赖、SDK 名称或空日志推断。模块通知前 loader/静态初始化仍不在已证范围。

嵌套调用可以继续加载并安装依赖，但依赖自己的首次观测调用必须晚于其挂钩证明。完整 READY 仍要求全部登记模块/入口验证并安装；版本边界在目标未齐时以 target_set_not_ready 清空返回，未知目标、过期、错出生/模块/构建等拒绝不变。配置/版本返回带模块和入口名，测量统计按入口对账，不要求所有未来依赖在最早 SDK 初始化前已经存在。25 秒加载/观察总预算、45 秒 owner、单实例和私有备份不变。

当前同脚本原生矩阵为三模块 9 项及 SDK 返回 15 项，SHA `6243b9705b47773a767a0dc4ac60acce5a73097bfd13f4c575f703b3c2f424b1`。nested_init_load 的实际顺序为 A installed(53) → A first call(55) → B seen(58) → B installed(63) → 全目标 READY(65) → B first call(66)，随后原生消费者消费本地响应。恢复旧全局门禁会在这个实际原生场景失败，恢复源码后通过。预初始化 DLL 的原生计数在 Gadget 加载前已为1，真实缺口仍拒绝；两个 QPC 读数可处于同一计数 tick，程序顺序和独立计数仍保留，不虚构更细时间。目标未齐的真实版本调用也被拒绝。原生夹具退出后才释放脚本，失败路径同样按本轮句柄收尾。

若已有明确授权且仍存活的临时管理员宿主，项目可用受限 Observe 入口提交新冻结 SDK 计划；这复用已确认继承令牌，不调用 invoke_host_direct.ps1 的 RunAs、不创建新管理员上下文。先确认该通道的 PID/出生/期限；只传 run_root/plan_sha256，不传任意命令，不公开 session config/token。response.ok/ExitCode 为 null 时须核对真实 stdout/stderr、host-bootstrap 和 SDK 回执；它不是客户端验收结论。宿主超时/死亡就停止新实机尝试，保留已拥有 root 的收尾证据。 普通调用者若在 WriteAllText 写 requests 临时文件时被拒绝，属于投递路径写范围失败，不等于 UAC/SDK 失败；请求目录为空且 attempt 不存在时该计划未消费。应恢复该已授权队列在当前任务的写范围，或由维护者通过同一 Observe 入口投递未消费计划，不绕过文件系统限制、不重弹 UAC。

生命周期测试同时保留 2026-11-25 的 `e58fb8…` 历史快照，并为校验后 V080 新增 `b441c2…` 的独立磁盘快照。当前已核实的 D 副本按新 SHA 严格比较；不再将变化的原安装路径与旧快照强行判等，原构建准入表不变。

真实 LocalArknights 响应消费、合成身份认证、必要资源和 BetterBattle 就绪仍未验证，`runtime_ready=false`。保留五项发行配置修复和 8522f31 的静态映射成果；PR 保持草稿，完整交付后才登记既有 ReviewLoop，不新增验收票或评审层。

## ArkDPS 本机 Frida 探针

当前源码已接入 ArkDPS 自己的 Windows x64 Frida 探针和启动管理。先以管理员权限启动 ArkDPS、选择官服 PC 并启用观察者，再正常启动游戏。等待观察者就绪后进入战斗。2026-11-22 已完成 CE-5 的逐次伤害、直接治疗、闪灵吸盾及技能窗口对账，普通 worker 已验证重连和清理。组件按游戏进程生命周期保留。[加载方式与实机覆盖](event-capture.md#arkdps-本机-frida-探针)

## ArkFramework 逐笔伤害与治疗

1. 在已提供 `ark.battle.events.v2` 的 ArkFramework 环境里，把 `ArkDPS.Collector.dll` 放入框架根目录的 `plugins`。在插件管理器加载 `ArkDPS Collector`。它依赖同一环境中的 `damage_meter.dll`。
2. 打开框架根目录的 `exports/ArkDPS/`，确认本次新建了 `events-*.jsonl`，首行是 `header`，且 `test_host` 为 `false`。出现这份文件说明采集器已打开事件服务。DLL 随宿主运行。
3. 进 **CE-5 演习**，带一名能稳定承伤的重装和一名单体医疗。把重装放在医疗范围内，等它受伤并被实际治疗几次，打到结算。记下重装与医疗名字，保留这一份 JSONL。此局用来确认逐笔伤害和非零治疗，协议中没有护盾吸收和技能起止事件。

从源码同时记录持续回复时，在仓库根目录运行下面的命令，把目录换为本机的 ArkFramework 根目录。在桌面连接设置启用「记录手动操作与持续回复」。采集器按原始回放的每笔实际回复保存，已有 CE-5 样本可以直接复核。

```powershell
python app.py --platform native_pc --arkframework-root 'E:\Desktop\ArkFramework\ArkFramework'
```

## 原生累计采样前的准备

- 保持官服游戏正常打开。所有下方命令都在**管理员 PowerShell** 里整条复制执行。每条命令会自动取一个不同的文件名。
- 看到 `recording` 再切回游戏。一个采样结束后再开下一个。能演习就演习，关闭代理指挥。
- 卡片说「停」时，切回 PowerShell 按 **Ctrl+C**。在结算页等的时间算现实秒数。最后一行有 `summary` 就行，`interrupted: true` 表示手动结束。静止补读时 `frame_progress_observed: false` 是预期。
- 打完只告诉我**关卡、演习还是普通、带的干员和技能、照做时有哪一步不同**。文件我直接读取。碰到 `failure`，发最后一行。关卡找不到或缺干员，跳过即可。
- **已有结果可以沿用。** CE-5 已验证伤害、闪灵非零治疗、1×/2×、暂停和胜利结算。1-7 已验证稀音小车的 8,109 物理伤害只归给稀音一次。以下项目补的是另外的证据。[可行性报告](native-pc-feasibility.md)

## 现在可以采

### A · 刚才那局还在时补读，2 秒

只有还停在稀音那局 1-7 才跑。保持暂停，等命令自己结束。它会补读客户端保留的手动动作和此刻的单位集合。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 2 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\summon-witness-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

### B · 放弃后同图重开，1-7 演习，两局共用这一条

已收到 `restart-20261121-125443.jsonl`。它记录了两局及第二局累计清零，命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\restart-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 第一局用任意干员打出几次伤害。打开暂停菜单，选**放弃行动**。
2. 返回关卡页等约 5 秒，再进同一个 1-7。
3. 第二局先空着走约 5 秒，再放干员打出几次伤害。暂停后停采样。

我要核对第一局已经结束、第二局从自己的时钟和累计开始，以及两局的伤害有没有串在一起。

### C · 两台小车、撤下再补，1-7 演习

已收到 `summon-20261121-123256.jsonl`。小车的伤害已经对上。那次记录没给每台小车记编号，下方命令用于补读两台车的编号和撤退记录。

补录 `scene-presence-20261121-151312.jsonl` 已验证两车同场、撤下一台和新车补位。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\scene-presence-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 稀音用上局熟悉的技能和站位。保持 1×。把两台摄影小车沿敌人经过的一条路分开放，守门干员放它们后面。
2. 看到两台小车都已经摆上且有输出后暂停，等约 3 秒。恢复，撤下一台，保持另一台在场。
3. 可部署时补一台到有敌人经过的位置。等补上的也攻击几次，再暂停 3 秒，停采样。

我要看到两个不同的单位编号，撤退后少一个，新车上场后多一个。统计只加共享的小车累计一次。

### D · 打到一半才打开采样，1-7 演习

第一次 `midbattle-20261121-130509.jsonl` 对上了接入时的伤害。补采 `midbattle-20261121-151919.jsonl` 已对上同一名干员接入后的新增伤害和近五秒速率。命令留作复查。

1. 先进入战斗。用一名干员打几次，确认已经有伤害。然后**暂停**。
2. 保持暂停，运行下面这条。等 `recording` 出现后再等约 3 秒。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 120 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\midbattle-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

3. 回游戏恢复 1×，让同一名干员再打几次，暂停，停采样。首份样本应已有伤害，之后只新增这段打出来的量。

### E · 正常的失败结算，1-7 演习

已收到 `defeat-20261121-130606.jsonl`。游戏给出了失败结果，回到关卡页后战斗也已结束。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\defeat-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 先放干员打出几次伤害，再撤走负责守门的干员。
2. 让敌人进蓝门直到出现**战斗失败**。在失败画面停 5 秒，回关卡页再等 5 秒，停采样。

我要对比游戏明确给出的失败结果与 B 的主动放弃。

### F · 本体撤退后再部署，1-7 演习

已收到 `operator-redeploy-20261121-130807.jsonl`。缄默德克萨斯每次上场都有新编号，伤害仍一直接在同一行。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\operator-redeploy-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 带夜刀或一名能较快再部署的干员和守门干员。1× 下让被测干员单独打几次。
2. 撤掉被测干员，守门干员继续挡怪。等被测干员转好，让他重新上场打几次。
3. 然后暂停 3 秒，停采样。告诉我你用的是谁。

我要看同一角色离场时如何保留累计，再部署后有没有接着增加。这项帮我们核对「全周期 DPS」的分母，也就是该干员自己在场多久。

### G · 同一个敌人受击前后的当前 HP，1-7 演习

`enemy-hp-20261121-135345.jsonl` 已验证当前 HP 和暂停。命令留作复查。

在关卡页启动下面的命令，看到 `recording` 后进 **1-7 演习**。开 1×，用米格鲁一类普攻伤害较低的干员拦第一波敌人。让同一个敌人挨几下。看到它还活着时暂停等 3 秒，再继续打。结算回到关卡页后停采样。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 180 --enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\enemy-hp-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

我要核对同一个敌人的编号一直相同，并且在受击后的新一帧能读到较低的当前 HP。最大 HP、击杀原因和每次伤害的来源还需要其他证据。

### H · 本关引用哪个等级的敌人，1-7 演习

在关卡页用管理员 PowerShell 整条运行。看到 `recording` 后进 1-7 演习。等第一只敌人出现，再等约 5 秒，然后切回 PowerShell 按 **Ctrl+C**。采到开场即可。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 50 --enemies --stage-enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\stage-enemies-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

同一个敌人可能有多个配表等级。这里核对这关用了哪个等级、是否带覆盖，以及实际出现的敌人键。确认这些以后，才能决定哪些图鉴数据可用于对照本局。

`stage-enemies-20261121-143120.jsonl` 已通过 1-7 的关卡引用实测。命令留作复查。

### I · 演习标记、主动放弃和正常失败，1-7

在关卡页用管理员 PowerShell 整条运行下面命令。以下三步共用这一次采样。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 240 --game-flow --practice-selection --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\game-flow-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 看到 `recording` 后打开 **1-7 普通行动**的编队页。停约 3 秒，返回关卡页。
2. 打开 **1-7 演习**，也在编队页停约 3 秒。进战斗，放一名干员打几次，再用暂停菜单里的「放弃行动」回来。关卡页等约 3 秒。
3. 再进 **1-7 演习**，让敌人走进蓝门直到出现「战斗失败」。回到关卡页等约 3 秒，然后按 **Ctrl+C**。

我会对照两局进入结算时的场景和结果字段。这个探针把两者分别记下来，便于检查游戏能否区分主动放弃和普通失败。

`game-flow-20261121-145053.jsonl` 已验证普通和演习编队的两种选择、两次演习开战，以及主动放弃和自然失败的不同转换顺序。命令留作复查。

### J · 手动撤退和被敌人击倒，CE-5 演习

在关卡页用管理员 PowerShell 整条运行。看到 `recording` 再进 **CE-5 演习**，保持 1×。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 240 --presence-lifetime char_122_beagle --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\presence-lifetime-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 让**米格鲁**挡住一波敌人，亲手把她撤下。其他干员可以守门。
2. 米格鲁转好后，再把她放到敌人能打到的位置。这次不给她治疗，也不点撤退，等敌人把她击倒。
3. 击倒后继续 3 秒，暂停并按 **Ctrl+C**。告诉我是否完成了两种离场。

这次采样会记录同一名干员的两次在场编号、游戏报告的离场原因和原始时钟。就算画面上看到了离场，也需要样本里有对应时标，才能把它用在全周期速率里。

首轮取得了部署和手动撤退记录，原始时标校验未通过。修正后的 CE-5 补采读到了构建时标和 `HP_ZERO`，也确认这次击倒的死亡时标仍是 `0`。这组采样已读完。

### K · 1× 治疗和多个在场敌人，CE-5 演习

这项单独录。回关卡页，在管理员 PowerShell 整条运行。看到 `recording` 再进 **CE-5 演习**，保持 1×。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 180 --enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\ce5-dense-heal-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 放一名重装挡在敌人经过的路上。放**闪灵**给她治疗。先不放会快速清掉敌人的输出干员。
2. 看到闪灵连续治疗几次、场上有多名敌人后，暂停约 3 秒。
3. 恢复，再等闪灵治疗几次。按 **Ctrl+C** 停采样。

一份记录分别核对两件事。闪灵在 1× 时的近五秒治疗，以及多个敌人同时在场时，能否持续读到各自的编号和当前 HP。

K 实机记录已核对 1× 正治疗和同帧 9 个在场敌人的 HP，以上命令留作复查。

### L · 固定波次，复用正在打的 1-7 或 CE-5

在战斗中暂停，在管理员 PowerShell 整条运行。看到 `recording` 后恢复约 5 秒，再暂停。等命令自己结束。顺手记下界面显示的敌人总数，便于对照波次。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 15 --stage-spawns --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\stage-spawns-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

CE-5 复测共 13 次读取，固定波次配置均为 42。命令留作复查。

## 等我发对应的采样命令再打

下面也都是真实要做的验收。现有命令还记不到所需的目标 HP、护盾消费或逐次结算。现在跑会留下整局总数，缺少要对账的那一笔。我准备好相应字段后会直接发完整命令。

| 要测什么 | 到时这样打 | 看什么才算拿到证据 |
| --- | --- | --- |
| 手动技能和自动技能 | 1-7 演习，用玫兰莎 S1 或一名手动攻击技能干员，先普攻，开一次技能，等结束后再普攻。自动技能另开一局测。 | 技能前、中、后都要有单独归属的伤害。接敌 DPS 还需要两段攻击之间有一段空档。 |
| 敌人 HP、有效伤害与过量 | 1-7 演习，让一个攻击者单独打一个敌人，留出至少一次没打死和一次低血量击杀。 | 同一敌人实例的命中前后 HP、该笔伤害的来源和结算量。这样才能算多打了多少。 |
| 减伤率 | 选熟悉的演习，分别让同一攻击者打普通和高防或高抗目标。我确认目标和技能后给站位。 | 同一笔攻击的公式前后值和对应目标。 |
| 数值盾实际吸收 | 能进入 OF-8 时用闪灵 S2、夜刀、煌 S2。让闪灵的盾先挡到攻击，再等到盾被打破。OF-2 可做另一次自然到期对照。 | 这面盾属于谁，敌人的哪一击扣了多少盾，盾有剩余时自然消失的数据保持单独。[已有站位](experiment-playbook.md#4-守门让实验活到目标事件) |
| 召唤护盾 | 能进入 OF-2 且有凯瑟琳装置时，部署装置保护一名挡在敌人前面的干员。 | 盾实际吸收量只加一次，归给凯瑟琳。 |
| 满血、持续回血和离场召唤治疗 | 有可编入队伍的赫默 S2 时，用同一架无人机轮流覆盖缺血和满血干员。单独做山 S2 自回血的对照。 | 逐次治疗、实际回复的 HP、召唤宿主是否离场，以及这几种数值各自的口径。 |
| 元素积累与爆条 | 有酒神 S1 且能进 OF-2 时，把元素积累集中到同一目标，等它爆条。 | 哪个来源施加了积累，爆条伤害最终归给谁。 |
| 敌情、首领筛选、复活和阶段变化 | H7-4 已解锁时，打到首领阶段转换并留到结算。 | 同一敌人身份、当前和最大 HP、阶段边界，首领输出应能从其他敌人中分开。 |
| 地图 NPC 和装置 | M8-6 已解锁时，让地图自带的单位先输出，再部署自己的干员。 | NPC、地图装置和队伍输出各自归属，不混进同一排行分母。 |
| 卫戍协议与肉鸽 | 模式开放并确认能进后再采。卫戍至少连续两小局，肉鸽挑能确认变形或次数盾的节点。 | 小局切换不串数据。同一个敌人的变形、次数盾和免疫按实际机制记录。 |

关卡和干员是否可用以你的游戏界面为准。后几项用到场景机制时，我会先核对实际地图，再把位置和动作写给你。[已验证的 MuMu 场景](capability-validation.md) · [补充场景](recovery-validation.md)

## ArkDPS 界面版

### 官服 PC 1-7 正式行动

该测试已完成。玩家选择正式行动，日志通过零开局、胜利和单次归档的核对，并复现旧版误报演习。以下旧包命令供复查原始结果。

先从托盘退出旧 ArkDPS。让游戏停在关卡页，把整条命令粘贴到管理员 PowerShell。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-f81f6e3\ArkDPS-win-x64-e8snteah\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-f81f6e3\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

等 ArkDPS 连上。进 **1-7**，点「开始行动」，正常打到胜利并回关卡页。打完告诉我一声。我核对这一局的「正式」标记、胜利和归档次数。

### CE-5 全周期 HPS 和治疗战绩 PNG

先从托盘退出旧 ArkDPS，游戏留在关卡页。把整条命令粘贴到管理员 PowerShell。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-38af2cd\ArkDPS-win-x64-_chimnij\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-38af2cd\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

1. 等 ArkDPS 连上，再进 **CE-5 演习**。部署重装挡敌，放闪灵治疗，等她至少治疗两次。
2. ArkDPS 实时面板选「治疗」，把「HPS 口径」选成「全周期」，看闪灵有没有正数。需要也可在同一面板点「打开到 HUD」对照数字。
3. 从游戏内放弃演习并回关卡页。打开 ArkDPS 历史，选择该局，把历史面板设成「治疗」，速率选「全周期」，点「完整排行 PNG」保存。回报实时 HPS 是否出现、PNG 是否保存成功，日志和战绩由我直接核对。

### PC 与 MuMu 双向切换

两端各打 CE-5 的实测已验证各局从零累计和各保存一次。以下步骤供复查 HUD。

在 MuMu 能正常进入游戏时，复用上面命令启动的 ArkDPS。PC 和 MuMu 各进 **1-7 演习**。每局放一个能打到敌人的干员，打几下即可。

1. 从 PC 战况面板点「打开到 HUD」。在 ArkDPS「连接设置」选 MuMu，检测并选择游戏所在的实例，应用。看主窗口和 HUD 是否等待新来源、随后只显示 MuMu 当前局。打开历史时，之前的 PC 战绩仍可查看。
2. 在「连接设置」选官服 PC，确认原游戏目录并应用。看主窗口和 HUD 是否回到 PC 当前局。重新定位期间若 HUD 保留旧数值，状态条会提示，实时恢复后收起。

### 既有重连和窗口短测

CE-5 固定波次 `42`、游戏重启后 1-7 从零开始和侧栏跟随均已实测。以下 `ba9d457` 命令留作复查。先从托盘退出旧 ArkDPS，在管理员 PowerShell 整条运行。游戏照常启动。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-ba9d457\ArkDPS-win-x64-ga0e5sr1\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-ba9d457\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

1. 在 ArkDPS 点「侧边吸附」，进 **CE-5 演习**，让战斗走约 10 秒。
2. 最小化游戏，再从任务栏恢复。看 ArkDPS 侧栏是否跟着收起和回来。
3. 从游戏内主动放弃，回到关卡页。告诉我侧栏的表现，演习标记和归档我直接查日志。

已有战绩时，可以在历史里选中它并点「完整排行 PNG」保存。HUD 可按上面的双向切换步骤复查。

### 原生出生回执的发布边界（ARK-50）

2e0678c0 实机在 private/root-created.json 的独占写句柄关闭前看见最终文件名，CRT 将共享冲突折叠为 errno 13，导致观察器提前收尾；记录稍后可读，不能归为提权不足。owner 的 Write-Receipt 现在在同目录唯一临时文件写入、Flush(true)、关闭后再原子 Move，拒绝覆盖既有阶段回执并清理失败暂存。读取侧用 CreateFileW 保留实际 GetLastError，仅对缺失、未完成 JSON 与 ERROR_SHARING_VIOLATION(32) 在原期限内重试；AccessDenied(5) 和其他错误立即透传，持续共享锁超时保留原生错误作为 cause。

定向回归：`python -m pytest tests/test_sdk_route_receipt_publication.py tests/test_sdk_route_observer.py -q`。真实 Windows FileShare.None 句柄验证释放后读取成功及持续锁有界超时；另验证 5/33 不重试、生产 PS 函数发布后句柄已关闭、重复发布不覆盖及暂存清理。共享脚本未变化，既有 9 项多 DLL 和 15 项原生返回证据沿用。新的真实轮次必须重新冻结；以上发布修复不授予 runtime_ready。

新鲜 feb159b8 实机已越过出生回执，三个模块验证安装且完整 READY；SDK.DataActionCallback 高频调用耗尽 2048 项事件预算，配置/版本尚未出现，不能计为接入成功。现对无返回值的时间观察入口保留前 8 次调用事件、精确 call_count/calls_summarized、末次 QPC 与已核实 index；配置/版本返回事件不采样，完整事件预算仍有界且溢出失败。真实原生 callback_burst 产生 10000 次调用，校核 8 条样本/9992 次汇总/末次 index=9999，随后同脚本配置、版本转换和本地响应消费仍可观测。选择 --case 只执行本轮相关回归；已有历史证据不改写。

645a4988 轮普通 loader 成功，但在脚本创建前返回 Frida TransportError(timeout was reached)，根进程 12228 已退出；没有取得 SDK 配置/URL，不能将其解释为 ACE 拒绝。SDK controller 另留 sdk_session_stage/sdk_script_stage，区分 runtime readiness、认证端点、device.attach_native、create_script、load 和 armed 等阶段，不修改这些 API 的时限或安全条件。

175b1887 实机取得 LoadExtraConfig(207 字符) 和唯一版本返回，未知目标按空策略拒绝；routerUrl 实际为空串，其他六个 SDK 网络字段缺席，不能从它们推断认证地址。版本目标为 launcher.hypergryph.com/api/game/get_latest，原始查询字段为 appcode/channel/version/platform/sub_channel/source。新增候选映射只精确匹配该完整原始字符串，显式适配到本轮回环同路径的 platform=Windows；其余查询字段保留在私有冻结 original 供对账，不作为本地服务器的查询参数。仅这一来源/路径/六字段次序允许该查询适配，不开放通用 query 或外部回退。原生 windows_query 场景在共享脚本转换后实际发出 platform=Windows 并消费回环响应，未知目标仍拒绝。

当前 ARK-50 的完成范围为真实本地接入与可重建 local-ready；BetterBattle/ArkPie 共存验证由下游 ARK-39 承担，不作为本票的循环前置。

566d36a0 实机版本映射已发生，测量覆盖完整，但当时未采得实际响应消费，不能仅凭 converted/READY 授予本地就绪。为下一有目的测量新增只读边界：GameUpdateSDK.Callback.onLatestGame(实例 String pData，RVA 0x1f2a080)，HGGameUpdateInterface.GetLatestGame(0x6ac9380)，Init(实例 String config、callback→Int32，0x6ac94e0，仅记返回码)，GameUpdateUtils.CheckGameInfoAction(static HGLatestGameInfo、context、options→Boolean，0x1f2b0d0)。后者只读 v29 已核实类字段 code+0x10、version+0x18、action+0x20、updateType+0x24、state+0x30；不读 updateInfo 或账号状态，不改 SDK 决策。回调公开仅结构/摘要及版本、code/action/state/updateType 白名单。新增字段/方法纳入现有磁盘报告 related_types；共享原生夹具实际调用等价边界校核。协议模式服务额外保存私有访问日志（时间、主机路径、状态和长度；不记查询/凭据），以便关联真实游戏轮次，不由访问 HTTP200 单独断言消费。

6402b033 的真实客户端版本消费闭环：同一 root 的版本转换后，私有服务访问增量出现 GET /api/game/get_latest 200、377 字节；随后 CheckGameInfoAction 的 code/action/state/updateType 均为0、version=80.0.0、accepted=true。此轮走 WebApi 分支，SDK onLatestGame/GetLatestGame/Init 未调用，保持未知而非伪造该分支成功。SDK认证/引导/资源尚未全本地化，runtime_ready=false。

候选 ExtraConfig 适配只接受已采得完整配置 SHA256，以及 networkOptions.routerUrl 原值为空串；在该唯一字符串返回边界改为本轮回环根，其他字段保持解析值不变，正常 OverrideNetworkRouterUrl(0x6ae9420，实例 String 参数)另记输入证明消费。配置摘要不符、非空原路由或非回环补丁拒绝，不改盘上发行配置；回滚为结束自有进程后新建无补丁计划。实际原生 router_override/router_hash_mismatch 夹具验证同脚本正常覆盖与错误摘要拒绝，不授予 SDK认证完成。

bounded_rpc 的8秒 Timer 现在直接取消 runtime._rpc 当前登记的 innermost Cancellable；无 runtime 才自建 token，避免嵌套 A/B 遮蔽计时或关闭取消。sdk_rpc_cancellation_fixture.py 使用准备版 Frida17.26.1 的真实 get_device_by_id 阻塞 RPC，缩短测试计时器但断言生产请求8秒，验证无runtime计时、runtime计时、runtime关闭三项都取消实际RPC并清理登记；不附着进程、不加载 SDK。此修复不解释 Frida 内部间歇超时原因。服务 --stop-file 只接受 run-root 下新鲜标记，用于提前结束本轮有界 hold，再按既有生命周期确认 Java/MySQL 和监听回收。

c76acfb4 的新测量实际取得 Windows 引导目标：BuildNetworkConfigUrl(0x6b0af30) 返回 game-config.hypergryph.com/api/remote_config/1/prod/default/Windows/network_config；BuildRemoteConfigUrl(0x6b0b100) 返回同目录 remote_config。两者磁盘映射 alias_count=1。未登记时仍捕获私有原值后拒绝；不能用 routerUrl 覆盖输入就推定这两个 URL 已转换。新增候选只按这两个完整原目标映射本轮回环同路径，使用 Windows 平铺 V080 与该 remote_config 路由，不混用 CN根包装或 YoStar global_net。

NetworkConfig.SetResponse 的已核实原型为实例 String json→Boolean，方法索引232179/RVA0x6b0a290；窄观察器记录返回是否成功、结构/摘要，以及 gs/as/u8/hv/hu 的公开脱敏目标和私有原值。原生返回夹具实际调用此入口，验证同脚本类型读取/返回与秘密剥离。配置缓存与SDK认证仍以实机调用/响应为准，不以字段声明授予本地能力。

31f45b97 实机已将三个精确原目标转换到同一回环服务。私有访问增量出现 get_latest(200/377B)、Windows network_config(200/583B)、remote_config(200/236B)、Windows资源版本(200/79B)；同一 root16364 的 NetworkConfig.SetResponse(String) 返回 true，gs/as/u8/hv/hu 解析为本地目标，之后 HgSdkInit 首次调用已覆盖。SDK合成身份登录和完整local-ready仍未取得。

为观察 SDK 自己的 HTTP 地址，新增 Qt5Core/Qt5Network 的固定 SHA 模块与导出前缀准入，保持原17输入及三文件构建守卫。Qt5Network 的 QNetworkAccessManager.createRequest 是已核实的 this/operation/request/io 四参数入口；只读 URL 经 QNetworkRequest.url→QUrl.toEncoded→QByteArray.constData/size 的正常 API，不猜 SDK秘密指针或对象内部布局。PE x64 体明确 instance this=RCX、值返回 out=RDX；QString.fromUtf8 为 static out=RCX/data=RDX/length=R8。适配复制请求后用正常 setUrl，只替换精确登记的 HTTP 目标；未知 HTTP 使用 Qt 正常空请求并失败，原调用者请求不变；不读请求体/账号/支付字段，不忽略 TLS。原生自有 API stand-in 只验证同脚本调用形状与实际回环HTTP、指纹/长度/秘密剥离，不能充当实际 Qt/SDK 覆盖或认证证据。真实 Qt模块中任何API失败须保留具体API键和私有错误，再按原 owner 收尾。

9fd5bac5 实机五模块路径/哈希/入口均验证安装。SDK QtCreateRequest 实际捕获 GET as.hypergryph.com/app/v1/config（appCode 16字符、platform 1字符），未知策略已正常空请求拒绝，未出现 Qt API 错误。固定 LocalArknights appV1Config 源码的 @RequestParam("appCode") 为必填；因此该 SDK 路由只允许保留已观测的 appCode/platform 完整查询，原始与本地参数必须一致，不开放通用 query。原生 qt_app_query 使用同脚本转换后实际带参数请求回环并消费响应，遗漏/更改参数由策略拒绝。c7fd0991 在 session.create_script 被正确8秒取消、根22500退出，没有SDK新证据；不能归因新JS执行逻辑或当SDK配置不兼容。

be2d164d 实机 SDK 消费闭环：同一 root5612 的 HgAppConfig、HgServerTime 的 NetworkError 均为0，随后 QHgSdkImpl::initReady(true) 实际调用。三处签名由 SDK Qt moc 核实，RVA分别为0x737a0/0x73ca0/0xafb60；不解码 AppConfig/ServerTime 不透明对象。SDK.Message 为托管 static(String methodName,String paramValue)，仅记方法标识、结构/摘要和数字状态，既有轮次零调用不证明 SDK 未初始化。版本、Windows引导和SDK初始化已分别取得真实消费证据，合成身份认证和local-ready仍未完成。

历史低层合成身份试验为显式 opt-in：正常 HGU8SDKLogin(void) 由 SDK 自身 UIFrame 队列分派；只观察自有 LoginWidget 出现，不填控件、不调用按钮槽、不改登录标志。密码业务请求沿同一 SDK 的 NetWorkImpl::post(action302,cookies,headers,body,empty callback)。固定 hgsdk 的构造体0x854f0写入vtable0xe9888，其RTTI为 NetWorkImpl；此类无moc方法，旧扫描器的非零方法筛选未列出它。SDK正常AppConfig回调0x738f2调用 EventRequest get-by-id 包装0x85310，后者调用实际实现0x86220；不是未被调用的显式URL重载0x855f0。只从该真实调用取得对象，通过正常 QObject.inherits("NetWorkImpl") 验证类型、保留实际线程，使用同类post实现0x85c10。QObject销毁会使来源失效并取消尚未执行的工作。此前选择薄包装器/错误类型的实机均被守卫拒绝，不能归为权限问题或认证成功。

SDK调度桥 sdk_dispatch.cpp 只执行上述动作，没有进程发现、注入器、网络客户端、UI输入或账号存储。它由 MSVC x64 /MT 编译，std::function<void()> 的64字节布局与已核实 QtUIFrame@8ccaaf65 的 workAsynPluginThread_UIFrame(0x2200)复制/销毁调用吻合；SDK函数、Qt依赖、普通辅助DLL及入口前缀均固定哈希。桥将正常业务调用投到原SDK线程，保留Qt请求拦截；错误线程、到期或对象销毁不执行请求。QMapDataBase的引用计数释放遵循固定SDK体：0/-1分支和原子减引用后仅对零计数调用0x15a80；该函数接受data而非QMap容器地址。原生夹具保留一次SDK式共享引用，验证桥释放后仍可读、最后引用回收及无错误释放。自有stand-in证明调用/队列/拒绝/生命周期，不加载真实SDK，也不替代真实SDK认证验收。NativeFunction保持普通Interceptor模式，不激活Stalker；主动直接调用的夹具没有取得嵌套请求事件，因此采用SDK普通队列恢复实际事件覆盖。

当前真实客户端计划固定 normal_game_startup=true：在SDK真实初始化、正常更新ReadyToLoginNode和本地网络配置均成立时，仅请求正常进入登录流程；这一步不授予认证。由游戏自己的Start协程调用PublicLogin，适配只给正常SDK业务入口提供合成身份；待真实成功回调和近期账号关联后才请求StartMainLoginProcess。独立SDK探测不再同时驱动真实客户端，避免两个PublicLogin/注销流程争用。合成认证和本地数据消费仍分别验证，首次SDK读取/模块/时间/构建守卫保持。

构建桥：python acceptance/local_runtime/build_sdk_dispatch.py --msvc-env <既有vcvars64.bat> --output <工作区构建目录>。服务启动就绪后，prepare_sdk_route.py --policy <私有精确路由> --synthetic-account <本轮服务private/test-account.private.json> --dispatch-build <构建目录> --ttl-seconds 1800 生成全新包。身份仅接受000前缀的11位合成号码与受限随机密码，私有输入单独复制并哈希固定，序列化相对路径统一为POSIX格式；不接收正式账号或令牌。桥源/DLL/脚本和配置哈希随包冻结，未来构建变化仍拒绝，原17输入不放宽。结束自有进程即可卸载进程内适配，产品状态原备份保留，不自动覆盖共享状态。

5288155b 的 root18800 提前退出与最终host回执发布失败分别保留：controller确认根退出；WindowsPS5 stderr为 NonStringKeyInDictionary，不能据此说管理员宿主死亡。unresolved_descendants 的PID键现在在回执边界转成字符串，真实PS5样例先复现旧失败再验证生产函数发布成功。根退出时保留最后SDK快照；关键配置/目标/SDK阶段及仅观察不吞掉的原生异常另同步写本轮private/sdk-events.jsonl，防止退出时RPC不可读而丢失全部事件。私有字段仍递归剥离，部分日志明确标注不完整；这些诊断不授予runtime_ready。

1a4b49fc 实机 SDK 实际发出本地密码 POST，并把返回 token 用于后续 user/info/v1/basic。b2be1bb6 新轮实际继续消费 basic 并发出 OAuth grant，三者本地访问增量分别为86/197/113字节；这些证明 SDK 业务在推进，尚无 U8 getToken 或游戏 account/login/syncData。basic 查询适配只接受已观测的32位小写十六进制合成 token，原目标和本地 token 必须完全一致；其他参数或删改拒绝。含该值的策略/绑定留在 private-inputs，公开目标去查询且递归剥离 private_。

历史独立SDK诊断使用 il2cpp_runtime_invoke，不猜 IL2CPP隐藏参数：固定 Hypergryph.OneChannel.dll 的 U8SDKInterface.get_Instance(token100663601/static/零参数) 与 PublicLogin(token100663627/instance/零参数)，验证返回对象为 SDKInterfaceWIN 且可赋给基类，并保留返回 Promise。唯一静态调用点32461097来自 LoginViewController._SDKLoginImpl，PublicLogin 本体调 InvokeNextFrame→自身闭包；不写登录标志、不伪造完成回调。候选只在已初始化的自有进程 SDK Tick 退出时一次调用；Dispatcher 的退出不作为 Unity Tick。dc993843 的较早 Dispatcher 试验虽返回 Promise，但窗口/认证入口未调用，不能据此宣布托管登录成功或判断 SDK 拒绝。新增唯一闭包/下一帧分派/初始化完成入口只记调用时序；共享 Tick别名仅证明该本体调用，不解码其参数或追认任何业务分支。

766c4735 实机在 SDK Tick 触发托管 PublicLogin 后，下一帧唯一 LoginContinuation 和 LoginWithPlugin 各调用一次，get_isNativePlugin 的18327次结果末值为true；没有执行 SDKInterfaceWIN.Login/HGU8SDKLogin，也没有 Qt登录窗口或认证请求。此结果定位到 native-plugin 交接，不能把零请求解释为密码/服务拒绝。该轮之后的历史候选在已观察到 LoginWithPlugin 返回后的后续 SDK Tick 一次请求正常 HGU8SDKLogin；保留托管 Promise/插件上下文，仍由SDK真实业务响应授予登录结果，不写字段或回调。该参数零/返回Void来自固定 SDKInterfaceWIN.Login 的PInvoke包装。诊断 Boolean 属性与高频时序一样只留前8个样本、精确调用/返回数与末值；真实10000次属性调用回归确保它不耗尽配置/URL事件预算。5529147f 的旧诊断结果溢出保留为失败，不由新汇总追认为成功。

零售 native-plugin 入口的后续静态映射：HGSDKPluginV2Native.Login=17942800，HGSDKV2.CheckIfInitedAndUpdate=17951584(Boolean)，HGSDKV2LoginDialog.OnRender=17949344，_LoginImpl=17950400；均是唯一体。_LoginImpl 为实例 Void(Int32 type,String phoneNum)，token100664745，flags129。它把 type/phoneNum 序列化并调用当前正常 Options 中的业务委托；正常 _Login 在无缓存用户时选择 type=1。候选仅在真实 NativePlugin.Login、真实初始化检查返回true与该正常 OnRender 返回后，以 runtime_invoke 调用 _LoginImpl(1,本轮合成phoneNum)，验证当前对象精确类型、方法token/参数数/静态性，不读取缓存手机号，不调用按钮槽/写控件，不修改登录/初始化状态。原生夹具独立核对值参数地址、受限合成String参数、Void返回、正常队列和错误实例拒绝；以上候选仍等待实机业务消费，不能由夹具授予runtime_ready。

b37e1832 真实正常插件登录已取得 NativePluginReady=true、OnRender实例与 _LoginImpl 调用返回；本地密码/basic/OAuth仍实际发生，LoginImpl.onUserBasicInfo/onUserGranInfo 两个 NetworkError均为0。两者签名来自 Qt moc 与分派表，RVA0x46880/0x47d50；LoginStepResult 的两个枚举仅记录原始数值，未猜测其成功含义。没有 U8/游戏账号消费，保持未完成。新增 SDKInterfaceWIN.LoadSDKMeta 的唯一对象返回边界（98642320）：先验证 U8.SDK.SDKMeta 精确类型，再按固定v29 token+0x28/extension+0x38读取字符串长度/摘要与extension结构，绝不输出实际 token/appKey/账号值；只在摘要变化时记录，精确调用总数仍保留。原生夹具实际返回同构对象并校核隐私，不以对象字段存在代替真实认证完成。

3cc5099a 实机闭合了正常 SDK Promise 的实际成功回传边界：PublicLogin 唯一成功闭包98658688接到 JSON，字段为 code/isSuc/type，code 摘要与本轮本地 OAuth 合成身份一致；正常静态 GetRecentLoginUserFromSDK(token100664714/flags150/零参数) 返回值也与合成号码一致。SDKMeta.token/extension仍为空，V2路径的空SDKMeta不能单独作为认证失败证据。该历史轮未记录isSuc原始Boolean，所以新增候选只在 isSuc=true、code与精确登记basic令牌关联、近期账号匹配、本地gs/as/u8配置已被正常SetResponse接受后，才允许游戏正常主登录入口。秘密仅留私有，公开只有类型/长度/摘要与关联Boolean。

游戏后续候选使用已由固定元数据/原生体核对的 LoginViewController.StartMainLoginProcess(LoginListener)=32450272/token100810491。原生体先保存listener并显式判空，再进入正常_InvokeU8Auth(String.Empty)；因此只从已捕获并保留的该自有场景Start实例、同一Unity线程以runtime_invoke传null listener，不构造委托或写认证状态。PublicAuth本体调用InvokeNextFrame，后续网络仍走游戏自己的业务路径。POSTImplementation=46967856接收四引用POSTRequest值类型，原生体读取未装箱偏移0/8/16/24；仅观察URL与body结构/摘要，复制值参数并精确映射登记目标，未知目标清空URL并失败，原body/headers不改。原生共享脚本夹具覆盖真实成功调用、SDK isSuc=false拒绝、未知U8目标拒绝和错误SDK实例拒绝；它不授予游戏消费或runtime_ready。

c76e213f 的真实正常 PublicAuth(token100663629/instance/String captcha) 已在本地访问日志留下同一新进程时间窗的 POST /u8/user/v1/getToken 和商品清单请求；该轮未采到托管响应消费，不能仅由200授予成功。新增 _AuthUrl 唯一String返回边界98607952继续精确路由守卫；U8AuthResponse.LoadFromJSON=98685888在正常解析返回后按已证实值类型未装箱布局 result+0/uid+8/channelUid+16/token+24 记录结果和摘要。只有result0、token与本轮合成身份关联后才请求正常更新完成节点交接。HotUpdateViewController.Start捕获并验证自有场景实例；ReadyToLoginNode.Work真实调用后，通过普通runtime_invoke调用其公开OnPanelFinishClick(token100811028/instance/零参数)，由原有工作流SendEvent决定转场，不写就绪/按钮/登录字段、不模拟鼠标键盘、不构造成功回调。正常SDKAuth、解析拒绝、游戏认证目标拒绝与错误SDK结果由同脚本真实原生夹具覆盖，仍待实机消费及游戏就绪证据。

解析方法可能被正常AOT内联；未命中LoadFromJSON不能否定已读取响应。因此另固定 PublicAuth 唯一成功继续边界98659600（U8LoginResult值参数，原生体复制0x38字节）和后续商品清单完成闭包98660640，仅观察真实调用；其同构字段结果/摘要须通过本轮身份关联，并等真实完成闭包后才交接工作流。共享夹具同时实测成功继续、result非零拒绝和未登记目标拒绝，不以解析器零命中或HTTP200改写SDK完成状态。

3db012aa 的真实 PublicAuth 成功继续与商品清单完成回调均已观察，result=0、UID/channelUid/token摘要与本轮本地身份关联；随后正常转场、LoginViewController.Start和主登录入口均实际发生，本地访问增量包括 account/login 与 account/syncData。同期未登记SDK loginout被守卫拒绝并结束该轮，因此尚不授予就绪。固定上游 user.java 对该实际目标 /user/online/v1/loginout 返回 status0/typeA，本地实际合同校验通过后方精确登记，其他目标继续拒绝。新增LoginResponse/SyncDataResponse精确类型及result、UID/secret摘要/时间戳消费观察，和PlayerReady/HomeRequested时序；新原生normal_game_startup夹具证明登录工作流先正常进入、SDK登录只有一次且由游戏调用、成功与拒绝分开。

9b319bad 真实客户端 LoginResponse.result0及UID/secret关联已消费；7e5ca10c 在45秒owner总期限内把控制器观察窗固定为35秒（8秒RPC/构建/过期/覆盖门禁不变），实际取得两次 SyncDataResponse.result0及ts的正常回调消费。完整就绪仍未授予：该轮随后捕获并拒绝未登记的 SDK agreement_version?token 目标。此请求只有一个32位小写十六进制token参数；新增适配仅精确保留同路径/同token，删改/附加字段均拒绝，同脚本原生HTTP夹具验证实际请求与隐私剥离。固定LocalArknights u8.java的响应结构status/data.authorized/isLatestUserAgreement由本地合成账号服务提供，既有上游本地协议链接不是客户端许可替代或全离线承诺。主登录现在等待游戏自己的唯一SDK完成继续32485744返回，已正常发生_InvokeU8Auth时不再代发主登录；不改任何SDK/游戏完成标志。

2026-12-10 08:03Z 离线阶段历史（已由本页开头的新实机结果推进）：保留0819686之后全部10项未提交实现；7e5ca10c已消费SDK/U8/LoginResponse/SyncDataResponse，但在agreement_version目标拒绝后结束，没有PlayerReady/HomeRequested。5dbad85e仅有准备文件，不能算执行，所有12月5旧TTL/管理员宿主和桥均已失效。当前不启动游戏或UAC、不认领旧PID，runtime_ready仍false。未来实机需由监督安排全新管理员会话，先启动本轮固定本地服务/合成身份，再依据新凭据重新冻结精确路由并做17输入预检；不得续写旧计划或只替换其TTL。离线预检只证明输入，不证明本地服务存活或大厅可用。

新增同进程回归实际执行一次成功登录/同步，再返回拒绝的LoginResponse；每个新LoginResponse都会清除上一轮同步诊断，防止后续PlayerReady/HomeRequested携带旧的sync_accepted。旧实现已由该原生回归复现失败，修复后通过。agreement查询的缺失/改值/附加参数分别由Python策略检查和同脚本实际原生请求覆盖；测试进程中仅对畸形策略用局部patch越过Python语义检查，以独立验证JS拒绝，仍保持配置摘要和真实Frida/READY/调用生命周期，生产入口没有旁路。移除JS精确查询守卫的变异会被原生负例捕获。夹具及其受控失败不授予真实就绪。
