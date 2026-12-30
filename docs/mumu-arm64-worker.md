# MuMu ARM64 异步采集验证

2026-12-31，基线 `eaa0bf4`，设备测试代码 `c9cb540`，封存回执 `24a5216`。本项属于[联合重构 M6](ledger-performance-integration.md)。Windows 上的 Frida 与 ArkPie 已共用 [PC 原生采集核心](native-capture-worker.md)。本次在 MuMu 的自有 APK 上验证了同源代码和 C8，产品 MuMu 仍使用 v7。未进入游戏，未更改发行包。

## 在其他工作树离线核验

在仓库根目录运行以下命令。需要 Python、pytest 和 Node，不需要 MuMu、ADB、Root、Frida 或 NDK。

```powershell
python -B -m pytest -q tests/test_mumu_async_recorded.py
```

[回归入口](../tests/test_mumu_async_recorded.py)先核验两份[完整的自有 APK 回执](../tests/fixtures/mumu_async)的 SHA-256，再运行[严格核验](../tests/mumu_async/verify_run.py)。它按现场记录重新执行当前 C8，逐字段比较设备返回的全部事件、终局、确认和读回结果。变更 C8 后如果有差异，应查清原因，保留原回执。两份普通 JSON 可通过下列命令比较。

```powershell
python tests/mumu_async/verify_run.py --require-device-c8 a12-worker-01.json a15-worker-01.json
```

严格模式拒绝只有离线重放结果的早期回执。回执缺少关机确认、出现清理错误、构建摘要不一致或仅含部分前缀，也不能通过。比较排除的唯一 HP 字段是每次新建线程的系统编号。排除前先核对它与各自的采集线程相同。

## 设备上执行了什么

- 两次使用同一份 `org.arkdps.owned.armprobe`，只含 arm64-v8a 库。Android 12 运行 API 32，Android 15 运行 API 35。两个实例都是 x86_64 上的 `libnb.so` 转译环境，Frida 17.26.1 的 emulated 会话报告 arm64、8 字节指针。应用没有请求 Android 权限。
- [原生回调](../tests/mumu_async/probe.js)只接本应用定义的函数，覆盖整数寄存器、栈参数、浮点数、x8 间接返回和父子调用。[采集端](../tests/mumu_async/probe.cpp)复用 PC 的 `native_capture.cpp`、`CaptureQueue` 和 `EngineWorker`。固定读取范围独立核验。返回前复制，队列里只有自有值。控制器可以等整批结果，生产线程不等后台。
- [嵌套扣血](../tests/mumu_async/owned_hp.cpp)让父子先后写同一目标，子进入时单独取父的实际变更。场景在返回前覆盖临时对象，后台等生产者结束才读记录。每个完整场景在消费线程新建隔离 QuickJS，使用 PC 的已校验源包、补丁、内存分配器和上限。[重放装配](../tests/mumu_async/worker_bundle.py)包含当前 PC 的完整 C8 源码，在夹具中模拟托管对象、作用域和终局信号。设备读取终局并执行真实 `ackEvents`。离线端再用 Node 重放和 Python `preflight_settlements` 校验每笔归属。
- 两系统各有 7,730 条有效算术记录，另有正常和重建后共 16 条 HP 记录。每次完整 HP 事务有 8 条记录、13 次计划读取、296 字节计划读取量、392 字节有效载荷、776 字节入队。来源 10 扣 20，来源 11 扣 7，目标 510 从 100 经 80 到 73。子先闭合，原击序号依次为 1、2，根提交和 ACK 均为 3。没有后台补读。
- 队列满、拒绝必读字段、漏读父检查点均发布零条。最后一种在第 4 条失败，前三条仅被消费，不启动虚拟机。恢复指同一 APK 中新建采集批次。另用算术记录离线覆盖 PC 发布前缀、拒绝超前确认、重复读和存储释放。

## 采集线程开销

每个系统跑完无监听、JS 转发、原生三种顺序的全部六种排列。每组 64 次迭代，每次迭代有 5 个函数、10 个进出回调边。两种监听各测 3,840 个回调边，均复制 101,376 字节，入队 285,696 字节。JS 对照逐边转交同一个 C++ 写入器，原生组逐边进入 JS 的次数为零。下表是采集线程 CPU 时间中位数，单位为微秒。无监听按相同算术工作量折算，实际没有回调。

| 实例 | 无监听 | JS 转发 | 原生 | 原生首组 | 生产者结束前已消费 |
|---|---:|---:|---:|---:|---:|
| Android 12 | 0.244 | 10.103 | 1.745 | 13.276 | 1,804 / 3,840 |
| Android 15 | 0.219 | 6.927 | 1.549 | 13.860 | 1,701 / 3,840 |

预热与实测使用不同生产线程。首组开销显著，所有组均纳入中位数。计时来自线程 CPU 时钟，未测硬件周期。每次新建 VM、装配测试环境、重放和销毁合计约 213–408 毫秒，独立于生产线程计时。数据仅说明本组自有函数的回调成本，不能推算游戏帧率或现有 MuMu 产品的提速比例。

## 构建与资源使用

[构建器](../tests/mumu_async/build_probe.py)使用本地 NDK r25c、API 24、JDK 8、Android Build Tools 30.0.3 和 API 30、35 的 android.jar。工具和临时签名都在忽略目录中。传入 PC QuickJS 压缩源包的缓存目录和新的输出目录，构建过程不连接设备。

```powershell
python tests/mumu_async/build_probe.py runtime/mumu-async/new-build --cache runtime/native-pc/native-event-runtime/dependencies
```

先准备离线构建、校验与回收脚本。一次只用一个空闲实例，已启动的实例留给原使用者。仅在核验自有 APK 包名、文件摘要和进程身份后运行[采集子进程](../tests/mumu_async/collect_owned.py)。结束、异常或超时时清理本轮转发、服务与应用，恢复临时 ADB 身份，关闭本轮启动的实例并确认退出。归还之后再读取回执、分析数据或开发。机器专属的启动器、认证材料和二进制不随仓库和产品分发。

## 进入产品前还缺什么

采集用单生产线程、专用的小型记录和确知地址范围。C8 接收的对象布局和战局边界来自自有内存夹具。仍需独立验证 Android 的字段布局、实例与来源归属、真实帧和战局边界、盾层写入、并发顺序、常驻 VM、暂停重连和高压积压。PC 的 Windows 线程生命周期和管道不能原样用于 Android。保留现有 MuMu 写端与旧档读取，不能用历史 v7 金额生成缺失的写入者、父检查点或根提交。
