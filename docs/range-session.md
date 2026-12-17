# 从外部脚本运行本地普通关

使用[场景运行入口](../acceptance/local_runtime/range_session.py)连接已经部署的离线靶场。需要两处目录，分别是可信的控制器根目录和本次运行的新目录。下文命令从本仓库根目录运行。示例使用本地 CN PC 2.8.01，替换场景、版本或次数前先检查对应控制器是否支持。

游戏副本、测试服务和用户确认的专用窗口由靶场维护。控制器须提供 `integration.scene_batch`、`integration.scene_follow`、`integration.series_index` 和 `integration.scene_series`。外部运行入口使用普通权限，不申请管理员授权，不选择或启动采集器。窗口失效、资源忙、版本不匹配和配置错误都会保留失败原因，不会重发战斗命令或改用 GUI。

## 发起运行

仅在允许实机测试、授权有效且专用副本空闲时运行。暂停实机期间只做下文的只读查询和复核。令 `RANGE_ROOT` 指向控制器，`RANGE_OUTPUT` 指向可写父目录下尚未使用过的目录。调用进程选择已有测试窗口。第二个终端使用同一组目录。

```powershell
$Scene = Join-Path $env:RANGE_ROOT 'p0_sk5/realtime/ordinary-linked.json'
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT run --scene $Scene --client 2.8.01 --count 1
```

该命令等待整批结束后返回。使用 `ordinary.json` 可以自动开战。外部模式下，控制器从发布就绪事件起给出 32 秒的放行窗口，以事件中的 `start_by_ns` 为准。普通场次 `--count` 为 1 至 30。控制器串行复位，确认上一轮进程、服务和通道已回收后才以新身份启动下一轮。无法确认回收时停批。资源冲突返回 `resource_busy`，不抢占运行中的任务。不同批次使用新目录。

实时场景使用 `speed=1` 或 `speed=2`，以 `ended.natural=true` 和实际终局帧确认自然结束。主动离场、精确帧试验均不计入实时自然结束。精确帧试验另走机制测试入口。卫戍四人独立记录，本入口没有通过四人实战验收。

## 等待并按本局放行

本例不接采集器。把以下代码作为独立 Python 进程从仓库根目录运行。批次有多轮时按实际的轮数逐轮订阅。订阅不会自行启动客户端。

```python
import os
from acceptance.local_runtime.range_session import Session

session = Session(os.environ["RANGE_ROOT"], os.environ["RANGE_OUTPUT"])
batch = session.wait_batch(timeout=90)
print(batch, flush=True)
slot = 1
for event in session.follow(batch, slot, timeout=620):
    print(event["run"], event["battle"], event["seq"], event["state"], flush=True)
    if event["state"] == "ready" and "start_by_ns" in event:
        answer = session.start(batch, slot, event, without_recorder=True)
        print(answer["request_sha256"], flush=True)
```

配合采集器时，由验收脚本确认采集器已就绪，再使用默认的 `session.start(batch, slot, event)`。默认模式在离场后留出最长 45 秒供外部封存。明确不接采集器才传入 `without_recorder=True`，由原放行文件及其回执摘要确认。未就绪时可以等待超时，保留失败与回收记录。

按批号、轮次、运行号和进程出生时间关联本局。`started` 之前战斗号为 0。客户端分别发出就绪、请求、开战、战斗中、自然终局、离场和回收事件。失败路径可直接从就绪进入失败并回收。`released` 表示离场，`reclaimed` 表示资源已确认回收。胜利并不保证指定动作已经完成。主进程强停即使最终回收也保留失败。

用 `session.status(batch, slot)` 回读状态。中断后使用 `session.follow(batch, slot, after=last_seq)` 续读。若放行结果未知，先查原请求与回执，不重新放行。订阅超时仅结束本次等待，正在执行的控制器仍由它自己的时限和回收流程负责。

### 按运行号与战斗号查询

从上面的输出取批号、运行号和当前战斗号，分别作为 `$BatchId`、`$RunId`、`$BattleId`。下列命令和 `session.lookup(batch, run, battle)` 都按本批的下发记录找到唯一的运行，返回从就绪到当前的事件。战斗号在不同客户端进程间可以重复。未开战或等待超时时用 0，开战后用 `started` 中的正整数，返回结果仍包含开战前的事件。

```powershell
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT status --batch $BatchId --run $RunId --battle $BattleId
```

运行号缺失或重复返回 `wrong_run`，战斗号不符返回 `wrong_battle`。命令失败时退出码非零，错误对象含 `retry=false`。查询成功仅代表已读到当前记录。即使最后一条是 `reclaimed`，也要查看整批首败和各轮动作结果。

## 留存并复核

运行目录下的 `outcome.json` 是整批结果，`execution.log` 保留执行输出。新运行使用 `arkdps.external-run/2`，启动前将场景原文保存为 `scene.json`，仅在传入 `--fault` 时保存 `fault.json`。控制器读取这两份副本。保留原始字节，避免改动缩进、键序或换行后丢失原摘要。

`batch/run-NNN/` 内有本轮配置、动作、实际帧和生命周期原件。未进战斗时可以没有战斗结果。异常中止时保留 `batch/stopped.json`。批次关闭后导出 `index.json`，包括环境、逐轮文件摘要、首次失败和资源回收。输出目录和原始索引仅在本机保留。

完整索引的 `attempts` 逐轮记录下列独立事实。未完成轮次另看 `interruption` 和 `stopped.json`，缺失的终局或动作不能补作零值。

| 字段 | 读法 |
|---|---|
| `execution` | `completed`、`scene_failed` 或 `external_not_ready`。动作失败和实际胜负分开看 |
| `scenario_data`、`raw` | `recorded` 表示有场景记录，`no_battle` 表示未开战。原件缺失会导致复核失败 |
| `external_capture` | `not_requested` 表示未请求采集，`not_started` 表示未开战，`unknown` 表示缺少独立采集证明。数据是否完整由外部脚本确认 |
| `external_validation` | 保持 `not_run`。采集器选择、配置切换、战绩封存、账本、后端对照和性能判定均归调用方 |
| `process_reclaimed`、`service_reclaimed`、`process_exit` | 分别核对进程、服务回收和退出方式，保留 SDK 晚退 |

把首次导出的 `index_sha256` 单独保存为 `$OriginalDigest`。无需再开测试窗口即可复核留存原件。

```powershell
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT verify --sha256 $OriginalDigest
```

运行和复核都会用 `series_index --verify` 从原件重建索引。只有 `completed` 返回退出码 0。

- 控制器非零退出时，若完整索引与原件确认普通轮失败或所请求的 `--fault` 演练未通过，运行和复核都返回 `controller_failed`，保留 `exit_code`、`batch`、`counts` 和 `first_failure`。自然胜利不能抵消必需动作失败，末轮成功也不能抵消基线或恢复轮失败。未请求演练时忽略 `drills_verified`。成功仍须通过 `scene_series` 的整批检查。
- 复核会核对配置副本的 SHA-256、解析内容和原请求中的故障配置有无。完整和中断批次都按索引的 `report_sha256` 核实 `batch/batch.json`。执行日志中每条带批号的汇总都须与该文件去掉 `scenes` 后一致，成功日志还须以该汇总结尾。
- 控制器逐轮输出的结果没有批号。运行和复核都会按重建索引中 `attempts` 的顺序核对每条结果。日志的 `home` 和 `final_frame` 分别对应索引的 `slot` 和 `frame`，其余五项为 `run`、`case`、`pid`、`execution` 和 `outcome`。成功日志须逐轮齐全。中断前每个已完成轮次最多出现一次，零下发时不能有战斗结果。串批、重复、乱序或字段冲突均返回 `changed_execution`，即使同步替换日志摘要、保留正确的末行汇总也会拒绝。
- 中断索引返回 `interrupted`。资源冲突等控制器错误和旧版强停堆栈可以没有批次汇总行。仅留存索引及批次原件时，仍可复核中断，不能据此认定成功。
- 旧版 `arkdps.external-run/1` 未保存输入副本。12 月 17 日三批样例按首次索引摘要查找[已核实的原配置摘要](../acceptance/local_runtime/evidence/ark48-external-session-20261217.json)。其他旧批次只能复核与本入口 `write` 序列化格式一致的配置，无法还原原始字节时拒绝通过。

## 1-7 实机样例

[2026-12-17 脱敏结果](../acceptance/local_runtime/evidence/ark48-external-session-20261217.json)使用两次独立运行。正常速度由客户端确认。成功样例从开战到终局实际用时 180.18 秒。外部脚本在就绪后 645 毫秒放行一次，两个部署在第 360、470 帧提交，分别在第 361、471 帧确认。第 4377 帧自然胜利。独立脚本收到七条同局事件，主进程退出 0，SDK 子进程随后异常退出，进程与服务均已回收。功能通过，无损退出未通过。

先前一次在第 4379 帧自然胜利后关窗超时，主进程强停，仍保留为失败。两局不能证明等待时长是唯一原因。成功样例明确未接采集器，产品数据未校验。此处覆盖本地场景运行和外部通知。

## 1-7 双倍速复位实测

2026-12-17 在同一 CN PC 2.8.01 专用副本使用本入口运行五轮。独立脚本逐轮调用 `follow` 订阅，再调用 `status` 回读。收到 31 条通知和五份终态，逐条对应同一批的原始文件。[脱敏结果](../acceptance/local_runtime/evidence/ark48-external-session-20261217.json)的 `recovery` 部分保留两类预设失败。重算这些结果不会启动客户端。

| 轮次 | 实机结果 | 通知数 |
|---|---|---|
| 基线 | 第 4380 帧自然胜利 | 7 |
| 动作失败 | 第 487 帧确认技能不可用，未提交技能。第 4414 帧自然胜利，动作仍记失败 | 7 |
| 动作失败后复位 | 新实例第 4379 帧自然胜利 | 7 |
| 外部未放行 | 截止后 1.069 毫秒返回超时，战斗号为零。4.534 秒后回收，未重发 | 3 |
| 等待超时后复位 | 新实例第 4378 帧自然胜利 | 7 |

演练时用自动开战的主配置，命令末尾加 `--fault $Fault` 并指定 `--count 1`。故障配置只变更动作，本次使用一项在指定帧不可用的必需技能。订阅全部五轮，在第四轮只等待，不调用 `start`。批次的 `completed` 表示演练按计划执行完毕，`counts.failed` 仍为 2，`first_failure` 指向第二轮。五次主进程退出码均为 0，SDK 晚退告警保留。未接入产品采集器，未验证业务数据。

### 复现这五轮

以下代码使用靶场自带的 1-7 自动场景，复制配置后只增加一项必需动作。在仓库根目录运行，两个文件名都应当未被占用。换关卡或阵容时，要同时调整动作，避免把无关的失败当作本例的预期结果。

```python
import copy
import json
import os
from pathlib import Path
from acceptance.local_runtime.range_session import write

root = Path(os.environ["RANGE_ROOT"])
source = root / "p0_sk5/realtime/ordinary.json"
normal = json.loads(source.read_text(encoding="utf-8-sig"))
normal["speed"] = 2
fault = copy.deepcopy(normal)
fault["battle"]["actions"].append({
    "op": "skill", "actor": "char_124_kroos", "row": 2, "col": 5,
    "frame": 480, "window": 6
})
write(Path("ordinary-2x.json"), normal)
write(Path("skill-too-early.json"), fault)
```

另选一个未用过的 `RANGE_OUTPUT`，保持第一节的控制器目录。从仓库根目录运行以下命令。订阅进程可从第 1 轮起依次调用 `session.follow(batch, slot, timeout=620)`，收到事件只记录，不发放行。

```powershell
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT run --scene ./ordinary-2x.json --client 2.8.01 --count 1 --fault ./skill-too-early.json
```

## 2026-12-18 离线复核

以上实机证据对应 12 月 17 日的外部入口（仓库提交 `0ea02bb`）。使用新增的按号查询、订阅续读和退出码复核重读同一批原件，正常速度 7 条、双倍速 31 条通知均与独立脚本记录相符。另核对关窗强停的 7 条通知，原索引仍为 `interrupted`，不计成功。未新增客户端启动。连续十轮与复位组的统计口径见[普通关连续运行复核](range-series.md)。
