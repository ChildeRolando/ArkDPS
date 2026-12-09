# ADR 0007：日志留存改为「SQLite 双表 + 手写 JSON-RPC」，而不是筛选器 + MCP 库

- 状态：已接受
- 日期：2026-12-09
- 相关：[桌面运行时](../desktop-runtime.md)、[statistics-core](../statistics-core.md)、`tools/log_triage/`

## 背景

调试模式下的采集日志按 64 MiB 分片，目录到 512 MiB 就整文件删除最旧的分片
（`desktop_audit.py` 的 `CAPTURE_SEGMENT_BYTES` / `CAPTURE_TOTAL_BYTES` / `_make_room`）。
2026-12-08 的实测抓包在 8.5 分钟内填满 498.5 MiB，并已删掉 87 个分片、约 2 小时 45 分的记录。

对同一批文件的体积分解显示，占用与故障无关：

| 记录 | 体积 | 占比 |
| --- | --- | --- |
| `desktop_enemy_state_delta_v1` | 419 MiB | 84.0% |
| `lifecycle_observation` | 76 MiB | 15.2% |
| 其余 12 种 | 4 MiB | 0.8% |

而断连相关的记录全部加起来不到 10 KiB（`capture_error` 0 条、`observer_error` 0 条、
`lifecycle_observation` 中 `kind=gap` 2 条 649 B、`lifecycle_state` 中 `state=gap` 2 条 144 B）。

所以「缩小收录范围」不能解决磁盘问题：把 0.8% 里的 10 KiB 全留下，盘照样会被正常遥测填满。
真正的问题是整文件删除会在无人值守时静默丢弃稀有证据。

## 决定

1. **两级留存，同一个 SQLite 文件。** `raw` 表装最近 30 分钟的全部记录，逐行按时间过期；
   `kept` 表装被规则命中的记录连同其上下文，受独立字节预算约束。不再依赖整文件轮转。
2. **原始行压缩后入库并保留原始 SHA-256。** 实测 zlib 对最大的两条记录分别为 13.4× 与 12.2×，
   30 分钟约 137–480 MB，10 GB 预算可容纳约 30 小时。读回时逐行校验，证明未改写。
3. **命中即抄，不等 Agent。** 出厂规则在写入时执行；命中记录与其前后文立即复制进 `kept`。
   理由是把判断推迟到 Agent 上线，会让 30 分钟窗口先把它删掉。
4. **出厂规则声明式（`rules.json`），不入库执行 Agent 自写脚本。** Agent 的检索式规则留在
   MCP 客户端一侧，改动不需要迁移数据库。
5. **MCP 服务手写 stdio JSON-RPC，不引入 MCP SDK。** 本机三个解释器都没有 `mcp` / `fastmcp`，
   而随发行包分发的手写服务器（`codex-exec`）已证明这条路可行，且在 Python 3.12.10 自带的
   SQLite 3.49.1（FTS5 / JSON1 / WAL 可用）上零第三方依赖。
6. **不放进 `collector/`，不随发行包分发。** `native_pc/native_hook_source.py` 会把
   `collector/**/*.py` 纳入打包清单校验，把开发工具放进去会破坏包校验。工具位于 `tools/log_triage/`。

## 影响

- 采集端行为不变：日志仍按原样写入 `captures/`，本工具只读。它的价值是「抢先留存」，不是「省盘」。
  真要省盘需另开改动去压缩 `desktop_enemy_state_delta_v1` 的全量重发（`multiplayer` 占 63%）。
- 预算淘汰顺序固化：先删 `resolved=1`，同组内最旧优先；未解决的证据最后才动。
- 报警只在跨过 6 GB / 10 GB 的那一刻写一次 `ALERT.json` 并发一条通知，不重复刷屏。
- 默认盯一个采集目录（`triage.config.json` 的 `captures`）。换发行包要改这一行。

## 未覆盖

- 跨 run 的关联分析（同一局战斗被拆到多个 run）。
- Agent 自写规则的执行沙箱与超时。
- `raw` 表按字节上限（而非只按时间）封顶。

## 补充：模型作为异步判定阶段

需求进一步明确为「无人值守侧随采集实时调用模型，让它给每个报错事件组打标签并裁剪
收录范围」。实测把设计限定成「异步」：

| 手臂 | 实测 |
| --- | --- |
| `codex exec` | 当天额度耗尽，不可用 |
| `claude -p`，Opus，空目录 + 禁用工具 | **6.4–8.3 秒** |
| `claude -p`，未隔离工作目录 | **125 秒**（模型转去翻目录） |
| `claude -p`，prompt 走 argv | 失败：多字节 prompt 被 `.cmd` 截断，模型称「没有日志」 |

因此：

1. 模型**不进入写盘路径**。规则命中先同步抄走，模型事后在独立线程里标注。
   模型不可用只丢标签，不丢证据。
2. 标注写入 `kept` 的新列，**不删除记录**。判成 `noise` 只是标记；删除仍由预算
   按「已解决优先、最旧优先」决定。
3. 手臂可插拔（`claude` / `codex` / `off`），默认 `claude` + `opus`。判定失败会
   写入 `unknown` 并让队列前进，避免一个坏手臂永久阻塞后续事件组。

