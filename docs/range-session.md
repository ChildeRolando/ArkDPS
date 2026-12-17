# 从外部脚本运行本地普通关

使用[场景运行入口](../acceptance/local_runtime/range_session.py)连接已经部署的离线靶场。需要两处目录，分别是可信的控制器根目录和本次运行的新目录。下文命令从本仓库根目录运行。示例使用本地 CN PC 2.8.01，替换场景、版本或次数前先检查对应控制器是否支持。

游戏副本、测试服务和用户确认的专用窗口由靶场维护。外部运行入口使用普通权限，不申请管理员授权，不选择或启动采集器。窗口失效、资源忙、版本不匹配和配置错误都会保留失败原因，不会重发战斗命令。

## 发起运行

令 `RANGE_ROOT` 指向控制器，`RANGE_OUTPUT` 指向尚未使用过的目录。调用进程选择已有测试窗口。第二个终端使用同一组目录。

```powershell
$Scene = Join-Path $env:RANGE_ROOT 'p0_sk5/realtime/ordinary-linked.json'
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT run --scene $Scene --client 2.8.01 --count 1
```

该命令等待整批回收后返回。使用 `ordinary.json` 可以自动开战。外部模式下，每次收到就绪事件时有 32 秒给出一次放行。批量执行会在每轮回收后以新身份启动下一轮。不同批次使用新目录。双倍速由实时场景的 `speed` 字段指定为 2。精确帧试验另走机制测试入口。

## 等待并按本局放行

本例不接采集器。把以下代码作为独立 Python 进程从仓库根目录运行。批次有多轮时按实际的轮数逐轮订阅。订阅不会自行启动客户端。

```python
import os
from acceptance.local_runtime.range_session import Session

session = Session(os.environ["RANGE_ROOT"], os.environ["RANGE_OUTPUT"])
batch = session.wait_batch(timeout=90)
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

## 留存并复核

运行目录下的 `outcome.json` 是整批结果，`execution.log` 保留执行输出。`batch/run-NNN/` 内有本轮配置、动作、实际帧和生命周期原件。未进战斗时可以没有战斗结果。异常中止时保留 `batch/stopped.json`。批次关闭后导出 `index.json`，包括环境、逐轮文件摘要、首次失败和资源回收。输出目录和原始索引仅在本机保留。

把首次导出的 `index_sha256` 单独保存为 `$OriginalDigest`。无需再开测试窗口即可复核留存原件。复核中断索引会返回 `interrupted` 和非零退出码。文件缺失或身份不符也会拒绝通过。

```powershell
python -B -X utf8 -m acceptance.local_runtime.range_session --controller $env:RANGE_ROOT --output $env:RANGE_OUTPUT verify --sha256 $OriginalDigest
```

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
