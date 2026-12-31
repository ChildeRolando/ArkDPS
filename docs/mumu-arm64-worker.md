# MuMu ARM64 异步采集与 C8 验证

本页记录当前源码和两阶段验证。PC Frida、PC ArkPie 与 MuMu 已使用同一套原生现场复制、嵌套顺序、有界队列、后台重放、C8 结算和发布确认逻辑。两个 PC 入口使用同一个 DLL。MuMu 从同源代码编译 ARM64 组件。此处的设备证据来自自有应用，未证明新版在明日方舟内的首次连接、战斗表现或帧率，也未发布新版本。

## 当前接入

| 职责 | 实现 |
| --- | --- |
| 采集与结算 | [共享核心](../native_pc/native_event_runtime/engine.cpp)校验现场的必读区间和嵌套顺序，按预算入队。只把已闭合、已重放的前缀交给读取方。采集回调不逐击执行 JS，也不等待后台确认。 |
| 平台调用 | [Android 桥](../mumu/native/android_bridge.cpp)适配 ARM64 ABI、进程模块和本地生命周期。[控制脚本](../mumu/arm64.js)管理监听器和请求。脚本持有回调代码直至停机。旧脚本失效后不得用旧确认回执续接新会话。 |
| 来源与绑定 | [组件校验](../mumu/capture.py)核对构建清单、二进制、控制脚本及共享写端。每次传输有独立临时目录。宿主在接入时固定启动标识、进程启动时刻、PID 与游戏版本。[Android 绑定](../mumu/binding.py)再逐次核对五个战局对象、原生世代、关卡和固定点时钟。 |
| 读取与确认 | [共用协议](../native_publication.py)绑定采样标记、分页、终局和确认游标。队列失效后须有新的恢复回执，覆盖缺口不会补记。诊断开启时三端均记录请求和 ACK 的游标，关闭时不产生这项日志。 |
| 卫戍与终局 | Android 防御仍只统计本家。在场证据只能附加到已封存的回执。进入结算画面可先保留最后的战斗阵容。Destroy 的原始前缀经同源验证后只归约一次，再确认并封存历史。原生累计与 C8 账本独立，缺少终局计数凭据时保留未知。 |

生产来源为 `assemble_probe_source('mumu')`（v6）。它与 PC v5 装配同一组脚本，运行时均接受 v8 能力 8。MuMu 日志的来源协议为 `mumu-arm64-c8-v1`。旧 v7 的 v3 装配仅用于 `mumu_v7_archive` 夹具。组件缺失、版本不符或证据损坏时不能退回旧写端。已封存 v7 档案按原口径读取，不能从旧金额推算新账本的原始写入。

## 离线验证当前入口

从仓库根目录运行。需要 Python、pytest 和 Node。回放只读[脱敏回执](../tests/fixtures/mumu_async)，无需启动模拟器、连接 ADB 或编译游戏客户端。

```powershell
python -B -X utf8 -m pytest -q --assert=plain tests/test_mumu_async_worker_recorded.py tests/test_mumu_async_recovery.py tests/test_mumu_async_terminal.py tests/test_mumu_async_player_tail.py tests/test_mumu_async_series.py
python -B -X utf8 tests/mumu_async/verify_worker.py tests/fixtures/mumu_async/c8-12.json.gz tests/fixtures/mumu_async/c8-15.json.gz tests/fixtures/mumu_async/c8-pc.json.gz
```

[核验程序](../tests/mumu_async/verify_worker.py)先核对自有场景、提交、组件、完整停机与资源归还，再比对回调边、复制字节、队列字节和相对序号下的每一条结算。比较时保留数值和归属，只处理进程地址、预热偏移等有独立凭据的差异。三入口对同一尾段的九条记录得到同一摘要。每次 Android 完整运行的七笔原击记入 HP 260、护盾 20。另有 40 点资源扣减缺少可验证的归属，保持未分配。确认水位依次为 3、5、7、16。提前确认 16 被拒，重复读取未增加金额。

| 自有场景 | 每次回调边数 | 现场字节 | 入队字节 |
| --- | ---: | ---: | ---: |
| 直接伤害 | 14 | 9,107 | 25,723 |
| 20 层增益 | 54 | 11,767 | 44,943 |
| 护盾 | 20 | 13,525 | 54,441 |

设备采集时的代码为 `8096b78`，Android 12（API 32）和 Android 15（API 35）各执行两次完整流程、一次会话丢失、一次必读证据缺失和一次生产组件拒绝缺少游戏模块的进程。每个平台的五次检查在同一个自有应用进程中完成。成功路径使用测试入口、受控对象和真实原生工作线程。生产组件在缺少模块时的拒绝不能证明游戏内初始化成功。PC 使用自有进程。Android 记录线程 CPU 时间，PC 记录周期，不能相除推算游戏加速比。

后续宿主改动在离线环境核验。[连局夹具](../tests/test_mumu_async_series.py)用 Android 写端产生实际事件和开局凭据，在独立样本、模拟传输和历史存储中验证两次开局。另用原生样本模拟单局胜利，对比最后一份可见样本和之后确认的历史。卫戍[尾段测试](../tests/test_mumu_async_player_tail.py)保留原生事件，单独提供合成玩家表，核对普通读取和终局读取的本家口径。以上均属于合成验证。

## 原始日志复核

- 桌面日志使用 `python tools/audit_ledger_coverage.py <分片目录> --head <完整提交> --history-dir <对应战绩目录>`。普通连局要求每局都有开局凭据、完整前缀和已确认终局，每局单独对账。
- Android 命令行日志使用 `python tools/audit_ledger_coverage.py <含 capture.jsonl 的目录> --mumu-cli --head <完整提交> --history <单局战绩文件>`。也可提供 `--history-dir` 对账普通连局。命令行日志与桌面分片不能混用。缺失前缀、分段重启或未确认停机都不能算作一次完整验收。
- [更新验收](mumu-update-sop.md)另核对大厅、进程身份、真实发布时间、独立累计增长、关卡与胜利战绩。历史逐击 Float32 检查只适用于旧证据。组件构建见 [Windows 分发说明](windows-release.md)。

## 实例使用边界

在实例空闲前完成构建、测试输入和限时清理流程的准备。一次只使用一个空闲实例。模拟器启动不会自动启动明日方舟，自有 APK 验证也不需要打开明日方舟。测试完成或失败时只回收本次创建的资源，确认实例关闭和租约释放后再离线分析或开发。记录软件版本、输入摘要、回执、清理结果与未覆盖场景。已由其他会话启动的实例保持原状。

## 第一阶段原型记录

以下为 2026-12-31 早期原型，基线 `eaa0bf4`、自有程序代码 `c9cb540`、回执 `24a5216`。当时产品 MuMu 仍使用 v7。原型证明了转译环境的调用约定和精简计划。完整入口、持久工作线程和当前打包以本页上半部分为准。

### 原型离线核验

在仓库根目录运行以下命令。需要 Python、pytest 和 Node，不需要 MuMu、ADB、Root、Frida 或 NDK。

```powershell
python -B -m pytest -q tests/test_mumu_async_recorded.py
```

[回归入口](../tests/test_mumu_async_recorded.py)先核验两份[完整的自有 APK 回执](../tests/fixtures/mumu_async)的 SHA-256，再运行[严格核验](../tests/mumu_async/verify_run.py)。它按现场记录重新执行当前 C8，逐字段比较设备返回的全部事件、终局、确认和读回结果。变更 C8 后如果有差异，应查清原因，保留原回执。两份普通 JSON 可通过下列命令比较。

```powershell
python tests/mumu_async/verify_run.py --require-device-c8 a12-worker-01.json a15-worker-01.json
```

严格模式拒绝只有离线重放结果的早期回执。回执缺少关机确认、出现清理错误、构建摘要不一致或仅含部分前缀，也不能通过。比较排除的唯一 HP 字段是每次新建线程的系统编号。排除前先核对它与各自的采集线程相同。

### 原型设备验证

- 两次使用同一份 `org.arkdps.owned.armprobe`，只含 arm64-v8a 库。Android 12 运行 API 32，Android 15 运行 API 35。两个实例都是 x86_64 上的 `libnb.so` 转译环境，Frida 17.26.1 的 emulated 会话报告 arm64、8 字节指针。应用没有请求 Android 权限。
- [原生回调](../tests/mumu_async/probe.js)只接本应用定义的函数，覆盖整数寄存器、栈参数、浮点数、x8 间接返回和父子调用。[采集端](../tests/mumu_async/probe.cpp)复用 PC 的 `native_capture.cpp`、`CaptureQueue` 和 `EngineWorker`。固定读取范围独立核验。返回前复制，队列里只有自有值。控制器可以等整批结果，生产线程不等后台。
- [嵌套扣血](../tests/mumu_async/owned_hp.cpp)让父子先后写同一目标，子进入时单独取父的实际变更。场景在返回前覆盖临时对象，后台等生产者结束才读记录。每个完整场景在消费线程新建隔离 QuickJS，使用 PC 的已校验源包、补丁、内存分配器和上限。[重放装配](../tests/mumu_async/worker_bundle.py)包含当前 PC 的完整 C8 源码，在夹具中模拟托管对象、作用域和终局信号。设备读取终局并执行真实 `ackEvents`。离线端再用 Node 重放和 Python `preflight_settlements` 校验每笔归属。
- 两系统各有 7,730 条有效算术记录，另有正常和重建后共 16 条 HP 记录。每次完整 HP 事务有 8 条记录、13 次计划读取、296 字节计划读取量、392 字节有效载荷、776 字节入队。来源 10 扣 20，来源 11 扣 7，目标 510 从 100 经 80 到 73。子先闭合，原击序号依次为 1、2，根提交和 ACK 均为 3。没有后台补读。
- 队列满、拒绝必读字段、漏读父检查点均发布零条。最后一种在第 4 条失败，前三条仅被消费，不启动虚拟机。恢复指同一 APK 中新建采集批次。另用算术记录离线覆盖 PC 发布前缀、拒绝超前确认、重复读和存储释放。

### 原型采集线程开销

每个系统跑完无监听、JS 转发、原生三种顺序的全部六种排列。每组 64 次迭代，每次迭代有 5 个函数、10 个进出回调边。两种监听各测 3,840 个回调边，均复制 101,376 字节，入队 285,696 字节。JS 对照逐边转交同一个 C++ 写入器，原生组逐边进入 JS 的次数为零。下表是采集线程 CPU 时间中位数，单位为微秒。无监听按相同算术工作量折算，实际没有回调。

| 实例 | 无监听 | JS 转发 | 原生 | 原生首组 | 生产者结束前已消费 |
|---|---:|---:|---:|---:|---:|
| Android 12 | 0.244 | 10.103 | 1.745 | 13.276 | 1,804 / 3,840 |
| Android 15 | 0.219 | 6.927 | 1.549 | 13.860 | 1,701 / 3,840 |

预热与实测使用不同生产线程。首组开销显著，所有组均纳入中位数。计时来自线程 CPU 时钟，未测硬件周期。每次新建 VM、装配测试环境、重放和销毁合计约 213–408 毫秒，独立于生产线程计时。数据仅说明本组自有函数的回调成本，不能推算游戏帧率或现有 MuMu 产品的提速比例。

### 原型构建与资源使用

[构建器](../tests/mumu_async/build_probe.py)使用本地 NDK r25c、API 24、JDK 8、Android Build Tools 30.0.3 和 API 30、35 的 android.jar。工具和临时签名都在忽略目录中。传入 PC QuickJS 压缩源包的缓存目录和新的输出目录，构建过程不连接设备。

```powershell
python tests/mumu_async/build_probe.py runtime/mumu-async/new-build --cache runtime/native-pc/native-event-runtime/dependencies
```

先准备离线构建、校验与回收脚本。一次只用一个空闲实例，已启动的实例留给原使用者。仅在核验自有 APK 包名、文件摘要和进程身份后运行[采集子进程](../tests/mumu_async/collect_owned.py)。结束、异常或超时时清理本轮转发、服务与应用，恢复临时 ADB 身份，关闭本轮启动的实例并确认退出。归还之后再读取回执、分析数据或开发。机器专属的启动器、认证材料和二进制不随仓库和产品分发。

### 原型证据的边界

早期原型只覆盖单生产线程、专用小记录和受控地址，未接入完整引擎。此后的第二阶段验证了常驻工作线程和统一协议。真实游戏的对象布局、来源归属、长局并发和高压力积压仍需独立证据。
