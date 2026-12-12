# 采集日志事件语义表

给日志分诊 Agent 和人看的速查表：每条记录是什么意思、哪些字段能说明问题、哪些只是
正常重试。标了代码位置的事实都可以在仓库里核对；新增记录类型时同步更新本表和
[`desktop_audit.KEY_EVENTS`](../desktop_audit.py)。

## 1. 文件与行格式

- 目录由**正在运行的包**决定：`<包根>/collector/runtime/captures/`。
- 文件名：`wpf-<UTC 时间>-<32 位 run id>-part-NNNNNN.jsonl`。每个分片 64 MiB；目录上限
  512 MiB，超限时**整文件**删除最旧的（[desktop_audit.py:87](../desktop_audit.py)）。
  分片被删后内容无法恢复，这是分诊工具存在的理由。
- 一行一个 JSON 对象，信封是 `{"kind": "...", "data": {...}}`。每个分片的第一行是
  `{"kind": "log_header", ...}`，含构建、平台、设置和环境（[log_context.py:289](../log_context.py)）。
- **调试模式**写全部记录；**普通模式**只写 `KEY_EVENTS` 里的关键事件，外加低频
  `native_source_diagnostics`（[desktop_audit.py:241](../desktop_audit.py)）。所以普通模式
  日志里**没有** `lifecycle_observation`，缺 gap 诊断不一定是故障。
- `lifecycle_state` 只在生命周期观察类型变化时写；非调试模式下，含 `gap` 的转换最多
  每 30 秒写一次（[desktop_bridge.py:1967](../desktop_bridge.py)）。

### 帧率日志

帧率监视器独立写入同一运行目录下的 `performance/fps/`，即使关闭调试模式或战局采集阻塞，仍可写入 `game_fps`。分诊工具选择一个包后，同时监视这套日志和 `captures/`。两个写入器各自生成文件名，匹配同一次桌面运行要核对各分片头的 `data.desktop_run_id`。

PC 上的 `window_start_utc` 和 `window_end_utc` 是游戏进程的 DXGI 秒窗。`observed_at_utc` 是采集器获知结果的时刻，可能晚于秒窗结束。Android 的 `bucket_end_ns` 来自设备时钟，`observed_at_utc` 才是主机上的观测时刻。只有 `status=ok` 的有效窗口才能参与低帧率判定，包括真实的 0 FPS。

在分诊控制台打开低帧率事件的「上下文窗口」，可检查同一桌面会话中、帧率窗口附近的采集性能与生命周期记录。关联记录提供分片、行号与原文 SHA-256。只保留定位的大型样本还能查看已记录的回合、阶段或帧。缺失的早段分片、未开启的诊断或没有可匹配时间的记录都会限制归因；低帧窗口本身只证明渲染帧率偏低。

## 2. 两层 `kind`

- 信封的 `kind`：记录类型，见下文各表。
- `lifecycle_observation` 的 `data.kind`：观察结果类型（`waiting` / `preparing` /
  `sample` / `gap` / `end` / `terminal` / `scope_unavailable`）。
- 另外还有战局状态机的 `state`：`waiting` / `preparing` / `playing` / `frozen` /
  `finalizing` / `ended`（[battle_lifecycle.py:1537](../battle_lifecycle.py)）。它和
  `data.kind` 不是一回事，别混用。

## 3. 生命周期与观察

`lifecycle_state`（`data.previous` / `data.state`）记录**观察类型**的切换。看到
`previous=playing state=gap` 说明采集从正常取样掉进了 gap，但这条本身不说明原因。

`lifecycle_observation` 的 `data` 字段：`feed`、`sequence`、`generation`、`kind`、
`sample`、`roster`、`reason`、`events`、`lifecycle`、`round_reset`、`read_error`、
`autochess_successor`（[battle_lifecycle.py:378](../battle_lifecycle.py)）。

| `data.kind` | 含义 | 关键字段 / 判断 |
| --- | --- | --- |
| `waiting` | 没在战局里，或在等待可读状态 | `reason`；没有 `sample` |
| `preparing` | 检测到新战局，正在建立计数器/事件边界 | `events` 里可能有 successor tail；`generation` 递增 |
| `sample` | 正常快照（伤害、治疗、敌情、编队） | `reason` 可能是 `empty_roster` / `awaiting_character_output` 等；`events.drain` 是事件批次 |
| `gap` | 读取失败，快照覆盖中断 | `read_error = {type, message, diagnostic}`；`reason` 通常 `read_unavailable`。**这是断连证据的核心** |
| `end` / `terminal` | 战局结束 / 终局边界 | `events` 里可能有终局 mark、drain、probe contract |
| `scope_unavailable` | 原生自走棋战场范围无法确认 | `reason`；不是读取失败，但不能当作有效覆盖 |

`read_error` 的 `type` 为异常类名（如 `SnapshotGap`、`NativeClockBusy`、
`BattleChanged`、`OSError`），`message` 是首行截断，`diagnostic` 是结构化根因
（[collector.py:60](../collector.py)、[battle_lifecycle.py:751](../battle_lifecycle.py)）。

常见根因串：

- `battle_object_class_mismatch`：战斗对象类不匹配，整帧被丢弃。2026-12-08 实机确认，
  是断连根因（规则 `battle-object-class-mismatch`）。
- `partial`（出现在 `stream_gap_failure.reason`）：保留前缀被拒，sequence/scope/clock
  不一致。
- `NativeClockBusy`：原生时钟在校验期间变化，属于可重试的窗口冲突。

## 4. 原生 PC 后端

| `kind` | 含义 | 关键字段 |
| --- | --- | --- |
| `native_hook_request_timing` | 每次原生请求的耗时，不是错误 | `op`、`outcome`、`transport_ms`、`binding_ms`、`batch_size`、`active`、`reason` |
| `native_hook_request_failed` | 原生请求失败 | `op`、`error_type`、`win32_error`、`code`、`replay_*`、`sampling_*`、`queue_failure`、`runtime_failure`、`publication_failure` |
| `native_hook_transport_recovery` | 传输恢复过程 | `outcome` ∈ `attempting` / `recovered` / `retry` / `rejected`；`op`；`native_pipe_failure` |
| `native_replay_recovery_required` | 事件流已断，必须重新回放恢复 | `generation`、`runtime_failure` |
| `native_capture_pressure` | 捕获压力/重试状态 | `phase` ∈ `pending` / `recovered` / `steady` / `waiting`；`reason` ∈ `native_*_not_ready` / `native_*_unavailable` / `native_publication_token_expired` / `other` / `none`；`async_capture` |
| `native_source_diagnostics` | 每 ≤10 秒一份的来源诊断，普通模式也写 | `pid`、`process_created_filetime`、`queue_epoch`、`recovery.*`、`vm_memory`、`retained_state`、`last_runtime_failure`、`last_pipe_failure` |
| `native_prepare_started/completed/failed/closed` | 原生组件启动生命周期 | `status`、`code`、`pid`、`created_filetime`、`loader.*`、`preparation.*` |
| `native_prepare_trace_overflow` | 启动跟踪丢了记录 | `dropped_records`、`total_dropped_records` |

判断要点：

- `timing` 不是失败，只有 **持续高延迟**或与 gap 同时出现时才可疑。
- `pressure` 是重试压力，`pending`→`recovered` 说明系统自愈；`retry`/`rejected`
  的 transport recovery 和 `native_replay_recovery_required` 才是流断掉的信号。
- `code` 里 `native_permission_denied`、`native_unsupported_build`、`native_build_changed`、
  `startup_failed`、`loader_*` 是启动失败的分类，优先看它而不是看异常文本。

## 5. 观察器、连接与采集

| `kind` | 含义 | 关键字段 |
| --- | --- | --- |
| `connected` / `connection_failed` | 连接结果 | `pid` / `revision`、`platform`、`code`、`error_type`、`win32_error` |
| `observer_ready` / `observer_waiting_game_init` / `observer_game_init_ready` | 观察器就绪过程 | `pid`、`source` |
| `observer_attach_blocked` | 无法附加到游戏进程 | `code`、`pid` |
| `observer_error` / `observer_cleanup_error` | 观察器错误 / 清理错误 | `error_type`、`code` |
| `observer_retry` / `observer_recovery_deferred` | 重试与延后恢复 | `generation`、`status`、`code` |
| `observer_snapshot_fallback` | 回退到快照模式 | `code`、`event_status`、`pid` |
| `capture_retry` | 采样重试 | `error_type`、`code`、`window_failure` |
| `capture_error` | 采样失败 | `error_type`、`code`、`cursor_failure`、`window_failure`、`stream_gap_failure` |
| `event_gap` | 事件覆盖缺口 | `error_type`、`code` |
| `capture_health` | 采集时钟的健康状态 | `phase` ∈ `stale` / `still_stale` / `recovered`；`code`；`age_ms`、`gap_ms`、`attempt_ms`、`retry_count`、`generation` |
| `worker_started` / `worker_stopped` | worker 生命周期 | `cleanup_ok`、`pending_history_count` |
| `history_error` / `history_notice_error` / `history_saved` | 历史写入结果 | `code` / `written` |
| `event_capture_segment` / `event_capture_control` | 事件分段 / 暂停控制 | `reason`、`revision`、`feed`、`queue_reset` / `paused`、`supported` |
| `environment` / `game_fps` | 环境变更 / FPS 采样 | 由 `LogContext` 白名单 / FPS 结构 |

`capture_health` 的 `code` 取值包括 `sample_gap`、`publication_delay`、`callback_busy`、
`native_clock_busy`、`event_barrier_busy`、`observer_retry`、`mapping_unavailable`、
`autochess_scope_unverified`、`lifecycle_transition`、`sample_unavailable`、`read_failed`、
`capture_retry`（[desktop_audit.py:292](../desktop_audit.py)）。

`capture_retry` 的**已知良性**原因：`native_clock_busy`、`observer_retry`、
`event_barrier_busy`。其它 code（`host_gap_source_preserved`、`unclassified`）才值得
留存；这条判断写在 `rules.json` 的 `capture-retry-unknown-code` 里。

重复类关键事件（`connection_failed`、`capture_retry`、`capture_error`、
`history_error`、`observer_error`、`frida_keepalive`、`native_pc_bootstrap`）在普通模式下
相同内容只写一次；`capture_error` 额外有 10 秒窗口（[desktop_audit.py:288](../desktop_audit.py)），
所以条数不代表事件次数。

## 6. 性能记录

`performance_timing` 与 `native_performance_timing` 只保留有界数字摘要：
`source` ∈ `collector` / `native_runtime` / `presentation` / `worker_stdio`；
`phases` 里是 `calls` / `inclusive_ns` / `exclusive_ns` / `max_ns`。它们永远不是
统计输入，只能用来解释“为什么慢”。

## 7. 分诊库里的对应关系

- `raw`：读到的每一行原始 JSON；`body` 是 **zlib 压缩**的原始字节，`sha` 是校验。
- `kept`：规则命中的留存。`seed=1` 是触发规则的那一行，`seed=0` 是它前后的上下文。
  一条 seed + 上下文 = 一个“事件组”。
- 规则命中只表示“值得保留”，**不表示一定是 bug**；`rules.json` 的 `severity` 是
  分诊优先级，不是结论。
- `part` 是“构建名/文件名”，不是日志里的字段；`line_no` 是该分片内的行号。
- `episode` / `context` 命令会自动解压并校验 SHA，直接看文本即可。

## 8. 调查方法

在仓库根目录执行（路径相对当前工作树）：

```
python tools/log_triage/cli.py annotations                 # 已有标签分布
python tools/log_triage/cli.py episode 200 --table kept    # seed 及留存上下文
python tools/log_triage/cli.py context 200 --before 60 --after 60
python tools/log_triage/cli.py search "battle_object_class_mismatch" --table raw --limit 50
python tools/log_triage/cli.py search "gap" --table kept
```

同一份数据也可以开网页控制台看：`start-triage-gui.cmd`（或
`python tools/log_triage/gui.py --open`）。事件组页的“上下文窗口”与 `context` 等价，
“原始记录”把同一条记录格式化成缩进 JSON；`--no-watch` 用来只看已有数据库。

`context` 按 seed 的 `part` + `line_no` 找到**原始记录**窗口并打印完整 JSON（单条超过
`--max-chars` 才截断），是判断“日志原话”的首选。`raw` 只保留 30 分钟；过期后它会自动
退回 `kept` 里同 run 的留存副本并在输出里注明。需要自定义查询时直接开只读连接：

```python
import sqlite3, zlib, json
db = sqlite3.connect('file:<数据库路径>?mode=ro', uri=True)
for row in db.execute('SELECT id, kind, body FROM raw WHERE id BETWEEN ? AND ?', (a, b)):
    print(row[0], row[1], zlib.decompress(row[2]).decode('utf-8', 'replace'))
```

推荐顺序：先读本文 → 再读 `docs/desktop-runtime.md` / `docs/event-capture.md` /
`docs/statistics-core.md` → 用 `context` 看原文 → 用 `search` 对齐同一 run 的其它记录 →
用 `Grep` 在代码里找 `kind`、`code`、错误串 → 最后下结论并引用行号/记录 id。
