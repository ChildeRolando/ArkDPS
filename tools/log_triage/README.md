# 日志筛选与留存（开发工具）

调试模式下采集日志会以 61 MB/分钟（爆发段 215 MB/分钟）的速度填满 512 MiB 目录，然后
**整文件删除**最旧的分片。2026-12-08 的实测抓包里，8.5 分钟就把盘填满，已经删掉了约
2 小时 45 分的记录。

占用 84% 的是 `desktop_enemy_state_delta_v1`，15% 是 `lifecycle_observation`；真正与故障
相关的记录加起来不到 10 KiB。所以本工具**不负责省盘**，它负责在证据被删掉之前把它抄走。

背景与取舍见 [ADR 0007](../../docs/adr/0007-log-triage-store.md)。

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

## 两个区域

| 表 | 内容 | 上限 |
| --- | --- | --- |
| `raw` | 最近 30 分钟的全部记录，zlib 压缩，带原始 SHA-256 | 按时间逐行过期，约 137–480 MB |
| `kept` | 规则命中的记录 + 前后文，同样压缩与校验 | 6 GB 报警，10 GB 自动清理 |

规则命中时立即复制进 `kept`，不等 Agent 上线——30 分钟后 `raw` 里那行就没了。

`kept` 超 10 GB 时按「先删已解决、同组最旧优先」清理；未解决的证据最后才动。

## 命令

```
python tools\log_triage\cli.py watch            # 常驻
python tools\log_triage\cli.py import           # 一次性导入
python tools\log_triage\cli.py stats            # 体积与预算
python tools\log_triage\cli.py search "关键词"   # 检索留存（默认）；--table raw 检索最近窗口
python tools\log_triage\cli.py episode 1085     # 某条记录的前后文，逐行显示 SHA 是否一致
python tools\log_triage\cli.py promote 1085     # 手动把 raw 记录提升进留存
python tools\log_triage\cli.py mark 12 13 --resolved
python tools\log_triage\cli.py rules            # 列出当前规则
python tools\log_triage\cli.py budget           # 立即执行一次清理
```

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
已知设计内重试（`native_clock_busy` / `observer_retry` / `event_barrier_busy`）不保留。

**规则命中只表示「值得保留」，不表示「这一定是 BUG」。**

## 给 Agent 用（MCP）

`mcp_server.py` 是手写 stdio JSON-RPC 服务，不需要任何第三方包。注册到
`C:\Users\Roland\.claude.json` 的 `mcpServers`：

```json
"arkdps-log-triage": {
  "type": "stdio",
  "command": "<python.exe 绝对路径>",
  "args": ["<仓库>\\tools\\log_triage\\mcp_server.py"]
}
```

工具：`search` / `episode` / `timeline` / `stats` / `promote` / `mark` / `alerts`。
`promote` 与 `mark` 是仅有的两个写操作；预算清理不暴露给 Agent，由服务自己跑。

## 边界

- 只读 `captures/`，不改采集端行为。
- 不放进 `collector/`，不随发行包分发（`collector/**/*.py` 会被打包清单校验）。
