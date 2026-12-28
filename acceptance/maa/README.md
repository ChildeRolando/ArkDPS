# MAA 底层能力实验作业

## ARK-49 · 2026-12-15 官服 Android 2.8.01 / OF-2

**本机现有材料的结论为 no-go。** [结构化回执](../local_runtime/evidence/ark49-android-maa-20261215.json)沿用 ARK-41 的空轮次汇总，`offline_fail`、退出码 1、实际启动 0 次。未发 ADB 命令，未使用或升级用户实例，未操作桌面。PC 的三次 SK-5 沙箱启动单独保留。Android 可选扩展不影响 PC 和父规格验收。

| 核对对象 | 已取得的证据 | 仍缺的证据 |
| --- | --- | --- |
| 客户端与模拟器 | 官服 APK 含两种 ARM 库。按 `arm64-v8a` 计算的双摘要命中 2.8.01。宿主登记 MuMu 6.8.8.0、雷电 9.5.46.0 | 项目和专用测试目录没有分配到可独占、复位的 Android 实例。来宾系统版本、ABI、已安装游戏指纹均未知 |
| 本地服务与资源 | 固定 LocalArknights `7bb8769` 的 Android 配置声明 2.8.01，资源为 `26-11-27-15-06-12-14016618`。官服 APK 内置清单为 `26-11-20-07-13-06-54636737`，含 2,617 项 | 服务 ZIP 无配套热更清单，ARK-40 专用目录中仅找到 Windows 清单。现有 Windows 选择器拒绝 Android 清单。需冻结对应 Android 清单和资源字节，并验证 SDK、本地登录和资源请求。版本差异本身不能证明客户端启动必然失败 |
| 候选与 MAA | 核实 ARK-41 专用包 `17594bac` 和 695 个文件，含 Frida 17.26.1 与 Android x86_64 服务端。MAA.exe 文件版本 6.23.3，MaaCore 和任务资源按摘要登记。现有选关检查将 OF-2 唯一映射到 `activities/act3d0/level_act3d0_02` | 模拟器来宾与游戏进程的 ABI 须分别确认。未加载 MaaCore 或执行 GumJS，未证实大厅导航、自动操作及正常结算 |

**原件对照。** [历史 OF-2 采集](../../docs/event-capture.md)使用 `1fc1c5c`、2.7.91 和 MAA 6.21.4。实录作业在 [召唤盾作业](of2-summon-shield.json) 前增加暂停、等待、恢复，并将末段等待从 8 秒调到 44 秒。两者最后都点暂停。按逻辑帧 27–3068 重算，494 次发布、92 条事件可对账，结束时仍为 `recording`、`ended=false`。当前候选的胜利归档校验拒绝该旧包。保留原作业和[导航任务](of2-navigation-tasks.json)。

**复核。** 从仓库根目录运行以下命令。第二条使用历史 `of2-1fc1c5c-01/product` 目录，第三条只运行离线回归。ARK-49 原票附件 `recheck-ark49.py --help` 列出静态复核输入，`--official` 会重新读取官服分段数据。比对日期、ETag 和摘要后再引用结果。脚本退出 0 仅说明复核完成。

```powershell
python -B -X utf8 tools/check_mumu_update.py
python -B -X utf8 acceptance/verify_live_events.py $Of2Product --source-owner token_10041_cathy_catsld=char_4162_cathy --require-partial --require-zero
python -B -X utf8 -m pytest -q tests/test_verify_live_events.py tests/test_verify_mumu_update.py tests/test_run_mumu_update_acceptance.py
```

**重开条件。** 取得独立实例和匹配资源后，从已登录的稳定大厅、固定合成账号和编队开始。沿用[单关入口](../run_mumu_update_acceptance.py)绑定实例、候选包内 Python 和采集目录、作业摘要及观察者就绪。使用 Copilot 列表导航，另行验证去掉暂停并能正常通关的作业。逐局核对进程出生、场景世代、实际部署与命中帧、来源零起点、事件序列及根提交、覆盖、金额、正常终局、尾部 ACK 和唯一归档。现有[胜利核验](../verify_mumu_update.py)只覆盖发布窗口，允许非零基线。未知或漏尾仍失败。每次重置后使用独立输出，至少连续三次，保留首败。完全离线另验外网阻断冷启动。

## 历史实验作业

实测 MAA 6.21.4、MuMu 12、Android 客户端 2.7.91。这些是研究作业，不是通关作业。

实验方法（选图、路线查询、作业编写、守门与判定）见[实机实验手册](../../docs/experiment-playbook.md)；本页只登记具体作业和执行记录。

先打开对应关卡的详情页，再通过 MAA 自动战斗加载 JSON。首次启用自动编队，选择可覆盖的编队槽；本次使用第 2 队。不要启用理智药、源石或助战。实验账户拥有夜刀、闪灵 S2、煌 S2；不会自动培养干员。

`of2-shield.json` 部署闪灵与夜刀后暂停，用于隔离短时盾吸收和自然到期。

`of8-shield-break.json` 按路线部署夜刀 `[3,2]` 朝上、闪灵 `[2,3]` 朝右、煌 `[3,5]` 朝右，开启煌技能自动使用，观察后自动暂停。坐标是左上原点的 `[列,行]`。本机两轮均停在第 2964 帧，夜刀已经阵亡；其累计仍可读取。不要把暂停帧写成适用于所有机器的常量。

作业中的 `post_delay: 70000` 是 MAA 主机延迟参数，不能作为游戏逻辑时间依据；速度、加载与 MAA 内部调度会影响墙钟对应关系。采样必须使用客户端逻辑帧。

事件采集应在点开始行动前就绪，暂停后读取带帧校验的累计快照，再卸载探针。只运行作业不会自动产生 ArkDPS 的事件证据；事件采集仍是独立研究工具，尚未集成正式采集器。

OF-8 首轮成功自动编队及执行。一次复跑因返回地图后未重新选中 OF-8 而在 `BattleStartAll` 识别失败，未进入战斗；重新选中关卡详情后，复用当前编队执行成功。失败与成功回调均保留在 `../capabilities/maa-experiment-callbacks.json`，不把失败轮算作验收。

实机配置、敌人路线、结果与未覆盖机制见 [能力报告](../../docs/capability-validation.md)。离线重算：

后续恢复实验见 [补充报告](../../docs/recovery-validation.md)。`of2-summon-shield-original-invalid.json` 留存山技能误设为反复开启的历史版本，**不可作为正确作业使用**；`of2-summon-shield.json` 和 `of2-drone-healing.json` 已将山二技能设为使用一次。原始梅尔并发与冷读作业不含守门干员，保持历史执行内容。作业文件存在不表示对应实验已验收。

```powershell
python acceptance/verify_capabilities.py
```
