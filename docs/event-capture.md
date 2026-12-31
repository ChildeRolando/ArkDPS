# 实时事件采集入口与验收

当前 WPF 桌面由 `desktop_bridge.py` 子进程消费同一 `CollectionSession`，不修改本页采集语义；UI/worker 协议与分发见 [桌面运行时](desktop-runtime.md)。旧 Tk 入口已随 `archive/legacy-tk` 封存（[ADR 0005](adr/0005-seal-legacy-tk.md)），不再可运行；旧候选实机记录为历史证据，不自动认证新的 WPF。

2026-11-26起，产品事件和快照诊断统一由`CollectionSession → BattleRuntime`执行；旧`capture_battles.py --seconds`仅保留证据文件格式适配，回放入口继续可读旧日志。敌方命中采用[单证书输出](event-probe-interface.md#单证书输出与独立原生观察)，原生累计、逐击名义量、实际扣血、盾贡献分别保留。静态/回放/自有进程检查不等于实机FPS验收。

## PC C8 的来源凭据

从 dev.66 起，PC C8 不再为归属发布 `elemental_bar`，也不在嵌套命中返回前抢先读取积条。所有已知 HP 伤害操作使用同一原击登记条件。显式空来源与读取失败、实例冲突分开，前者在独立身份和资源证据通过后可以登记原击，但不能据此给玩家或角色分配。未知伤害语义仍可进入资源流水。元素条变化的原生研究独立于正式事件。早期协议的解码和已存档结果仍可读。

PC 的 `Buff.OnTakeDamage` 入口仅保留直接字段、引用与实例编号。没有执行挡伤的调用无需跟随角色和字符串指针。真正执行时再读取并核对目标、原击来源、Buff 来源与键，贯穿赋值和写回。身份冲突只使相应的盾证明失效，不能覆盖独立 HP。PC 两种入口均要求原生核心和重放端识别 `buff_identity_demand: 2`。见[资源流水回归](../tests/test_ledger_resource_flow.py)和[原生传输测试](../tests/test_owned_buff_transport.py)。

`atomic_hp_commit.observations[]` 可以附带 `source_identity`，保留已采到的来源键、实体实例 UID 和可用的角色数据 UID（`version=1,key,instance_uid,character_uid`）。这两个 UID 不可互换。凭据只在同一次调用的目标、来源、操作和作用域验证通过后生成，沿用采集端已有值，不再读游戏。明确空、不可读、冲突仍由 `source_status` 区分。资源转移和已有分量先写入，剩余空间不足时先舍弃来源明细。观测缺失或凭据不全保留未知。

来源凭据不声明玩家、干员归属或可支付金额。没有原击的扣血仍计入生产端未分配诊断。完整交付了关联凭据时，由消费端结合当局编队判断影响范围。采集断流、跨线程冲突及原有质量标志仍生效。新旧读写端随候选包配套使用，老版本读取器不保证能解析新增字段。

## 官服 PC 观察者接入

### PC 事件后端

标准便携包支持 Frida 与 ArkPie 后端，在设置页「PC 事件后端」选择。若遇“检测到环境存在异常”报错，选择「ArkPie」。
应用设置后等待监听就绪，再正常启动或重启游戏。Frida 和 ArkPie 通过各自的原生回调接入[同一采集核心](native-capture-worker.md#两种-pc-接入方式)，后台重放后发布逐次伤害、治疗、实际吸盾、技能起止及敌情。
[ArkPie 后端](native-pc-native-hooks.md)保留了 2026-11-24 的用户实机验收记录。本次统一后的版本尚无实机验收。

### ArkDPS 本机 Frida 探针

历史整合基线 2208 已通过 CE-5 逐实例扣血、治疗、实际吸盾和技能效果对账，具体数值、源提交及未观测弹药结束的限制见 [rc.14 维护者验收记录](release-evidence/rc14.md#原始记录完整保留)。下面保留早期排障记录，其中的失败与待验收状态属于各自旧候选。

「卫戍队友DPS」支持具有多战场视野的官服和 B 服 PC 客户端。MuMu 及其它端的防御按本家统计，协防和首领按各自战场处理。队友输出对比使用原生身份接口。`event_probe_native_pc.js` 在既有 envelope 的五根与精确时钟边界内读取完整玩家、ChessInst 和 data UID；每个事件的阶段 scope 在原始时钟处生成，不能在延迟入队时用当前阶段补标签。`nativeGeneration` 的原有进程/战局绑定保持独立。接收端通过 `autochess_context.py` 校验完整单帧身份，再把同一份已接受批次送入各玩家已有统计核心；没有复制 MuMu 的金额、技能或减伤公式。

中途建立基线时，基线前事件仍不重放。探针仅从未确认队列附带有界的技能起点身份证据，用于标记相应 UID 的初始技能状态。仅零帧、零时钟、零累计且前缀证据完整时可确认初态。初态未知时，伤害照常入账。收到同一角色已核实的技能生效事件后，继续分类后续命中，早期未核实命中保留在覆盖说明中。

2026-11-22 的只读实机诊断已核验原生 `BATTLE=4`、`HELP_BATTLE=5`、四家账号表及各家的角色 data UID。第 4 轮分帧页中读取到四组共 15 名角色；协防又确认同一 `playerIndex=3` 的 `side` 从 3 变成 1。这些页仅是各自同帧的诊断证据，没有拼成一份生产名单，也不认证逐次伤害完整覆盖。最终诊断保存 3528 条样本；第 13 轮替换心跳文件遇到 Windows 拒绝访问而结束，失败状态与已保存数据摘要均保留。本机证据位于 `runtime/autochess-live-rc15/round-watch-20261122-204540-308181/`。较早的协防回放、身份诊断和合成 Node/生命周期测试均不能替代新 PC 采集端的防御四家实机对账。

rc.16 实机未通过防御验收：记录中反复出现 `gap/read_unavailable`，只有协防存在已归账输出。另一次只读诊断在通过外层同帧守卫的原生样本中复现 `roster_status=unavailable / counter_list_size`，来自旧 `BattlePlayerData` 列表的 0–4 上界；读取入口在绑定新事件身份前就拒绝了样本。证据保留于 `runtime/event-probe-verification/rc16-live-audit/`。修复仅对受守卫的卫戍关卡允许提交显式 `events_only` 候选，保留旧累计、编队各自的不可用原因；缺少同帧事件身份时仍拒绝接纳和确认，不能回退到按角色名累计。其他关卡的旧读取条件保持。

rc.17 在同一游戏进程重新连接后，已于第 11 轮防御取得四家正观察伤害和 31 个角色账本；冻结 975 条观察、69 次发布及 4 份关联历史，用包内 Python 3.12 重放后精确一致。但实测存在明显卡顿，采集发布曾断档 13.843 秒；第 12 轮没有正输出且未记录协防，因此仍未通过完整实机验收。证据位于 `runtime/event-probe-verification/rc17-live-audit/runs/20261122T155448.993751Z/`，不能用离线处理加速代替游戏性能验收。

后续性能候选仅在自有 Frida、已受守卫的卫戍关卡中省略旧 roster/presence 身份遍历和手动动作读取；角色累计仍为已有初始技能检查及诊断保留，不分派为玩家金额。其他平台、关闭观察者、外部 provider 和阶段未知时沿原读取路径。探针身份表仅在两遍完整可变字段校验及本次五根、时钟、状态、关卡守卫成功后复用；变化时重读或返回未知，不缓存 partial/unknown。同一对象内的批量读取继续逐字段核对完整指针，不能只比较低位。该性能候选尚未取得实机卡顿改善证据。

2026-11-22 已在普通官服 PC 新进程中跑通独立 Gadget 启动加载，随后通过 ArkDPS 原有 `CollectionSession` 加载完整 `event_probe_native_pc.js`。一局 CE-5 已完成四类事件对账。正常 CLI 与桌面 worker 现由 `NativePcFridaRuntime` 在连接快照前管理启动和重连。普通 worker 在第二个新游戏进程中自动载入了组件，修正启动阶段访问快照的时序后，已在同一进程验证完整探针重连就绪及清理。[首次启动加载](../runtime/native-pc/frida-development/watch-game-20261122.json) · [完整探针就绪](../runtime/native-pc/frida-development/game-capture-20261122-01/READY.json) · [正常 worker 初始失败](../runtime/native-pc/frida-development/normal-worker-smoke-initial-failure.json) · [正常 worker 重连](../runtime/native-pc/frida-development/normal-worker-smoke-reconnect.json)

现行 Frida 入口由 `NativePcFridaRuntime` 在新游戏启动早期装入固定版本的官方 Gadget。端点认证后，`NativePcFridaObserver` 加载安装脚本和共享 DLL，PC 业务脚本只在 DLL 的后台引擎内运行。源码与桌面入口共用此默认路径。`--no-events` 关闭观察及启动监听，`--frida-remote` 继续用于 MuMu。

早期生命周期候选曾在首次探针中出现类元数据展开缺陷，见 [2026-11-22 字段表失败及重连](#2026-11-22-字段惰性展开与手动重连)。

PC 探针按匹配构建校验 IL2CPP 字段与方法签名，适配 Microsoft x64 的定点数参数、大型 Modifier 的间接传参与隐藏返回地址。每笔伤害、直接治疗、实际吸盾和技能事件沿用 MuMu 事件种类和顺序。直接治疗记录结算量。数值盾记录同一次回调中的入伤和盾值变化，并保留施盾来源；当前已识别范围沿用 MuMu 的护盾实现。未识别的盾上下文报告覆盖缺口。技能开始和结束按效果回调处理，并保留干员退场的结束证据。

`mark/read/ack` 队列保留确认前的记录，回调在途计数与世代约束同帧累计。PC 标记还带进程编号、五个战局所有权引用、关卡和原始 Q32.32 时钟。主机使用采样器相同的战局切换规则计算候选绑定，再要求独立的受守卫快照与前后两份标记一致。只在这次核对通过后入账。启动时等待类和静态数据初始化，版本、身份或调用约定不符时停止发布对应事件。

2026-11-21 的 `edf396b` 工作树候选已通过生产脚本的受控执行测试，覆盖伤害、治疗、两笔实际吸盾、技能起止、确认重读与跨局隔离。真实 Windows 自建 C++ 子进程中的 Frida 回归确认了大型结构返回和参数解析。官服 PC 实机尚未连通：旧进程与用户重启后的大厅进程均在加载 Frida agent 时返回 `ProcessNotRespondingError`，探针脚本未执行。管理员令牌、所需访问句柄及所检查的进程策略已核对；相同环境能连接自建进程。独立 Frida 17.27.4 对照同样失败。失败原因仍待定位。诊断与自建进程回执保存在本机 `runtime/native-pc/frida-development/`，它们没有认证官服战斗覆盖。

2026-11-22 继续按官方 Frida 源码、Gadget/GumJS 文档、Windows 消息 Hook 文档及 ArkFramework 启动器源码扩展验证。结果按运行对象分开记录：

| 路径 | 自有进程 | 已运行的官服 PC |
| --- | --- | --- |
| 本机 attach，17.26.1、17.27.4 与旧加载器版本 17.24.3 | 能建立会话 | 均在探针执行前失败 |
| 官方 Gadget，由普通远程 `LoadLibraryW` 加载 | 17.26.1、17.27.4 均能认证连接并执行脚本 | 加载线程结束，未观察到 Gadget 模块或监听 |
| 指定窗口线程的 `WH_GETMESSAGE` 引导 | 管理员控制通过，Hook 与桥接 DLL 正常清理 | 桥接 DLL 未载入、回调未执行，Hook 与配置已清理 |
| 指定窗口线程的 `WH_CALLWNDPROC` 引导 | 管理员控制通过，消息传递和清理正常 | `WM_NULL` 正常返回，但桥接 DLL 未载入、回调未执行，临时资源已清理 |
| 官方静态 GumJS 17.26.1 嵌入自建宿主 | JS、Interceptor、消息往返与卸载通过 | 尚未加载 |

在我们自己的诊断进程里跟踪 Windows 线程创建返回值，观察到游戏中的 Frida 工作线程以 `0xDEADC0DE` 提前退出。对相同 Windows 模块入口的只读比较还发现，目标中的 `LdrInitializeThunk` 和 `NtCreateThreadEx` 与控制进程不同。现有证据不能确认具体拦截模块或分支。游戏窗口未最小化、未挂起，限时 `WM_NULL` 响应正常。自有进程通过证明测试路径可工作，不证明官服游戏内兼容。[线程返回记录](../runtime/native-pc/frida-development/thread-result-tracer-game.json) · [窗口线程失败记录](../runtime/native-pc/frida-development/hook-control/game-window-thread.json) · [窗口响应记录](../runtime/native-pc/frida-development/ui-game-result.json) · [嵌入 GumJS 控制](../runtime/native-pc/frida-development/gumjs-own-control/receipt.json)

独立启动加载实验已通过。`watch-gadget.py` 先按构建、可执行文件完整路径和创建时间核对目标，只接受开始等待之后的新进程；观察到新游戏约 15.8 毫秒后，约 51.6 毫秒开始普通 `LoadLibraryW` 调用。官方 Gadget 随后成功认证并执行控制脚本，返回同一 PID 的 Windows x64 身份。实验不修改游戏目录。Gadget 按游戏进程生命周期保留，只在本机带随机令牌监听。退出采集时脚本和会话可释放，组件随游戏正常退出结束。相同路径的自有进程控制与管理员复测验证了正常退出后的监听和配置清理。[自有启动控制](../runtime/native-pc/frida-development/watch-owned2-admin.json) · [新游戏启动实测](../runtime/native-pc/frida-development/watch-game-20261122.json) · [Gadget 官方文档](https://frida.re/docs/gadget/) · [GumJS 官方接口](https://github.com/frida/frida-gum/blob/17.26.1/bindings/gumjs/gumscript.h)

本轮 CE-5 的独立验证基线为第 6 帧，结束为第 6066 帧，共 954 份有效样本。原始事件序号 1–1477 连续，基线前 3 条单独保留，不将基线前时段认证为完整覆盖。

| 实测项目 | 结果 |
| --- | --- |
| 逐次伤害 | 244 笔对外结算按 MuMu 口径与逐干员原生累计一致。另有 167 笔自伤保留在原始日志，未计入对外伤害。 |
| 直接治疗 | 74 笔名义治疗合计 53868.298883；同笔实际 HP 回复合计 14424.249665，与原生全局治疗 14424.25 在 Float32 累加误差内一致。 |
| 实际吸盾 | 5 笔闪灵二技能各吸收 316.5，合计 1582.5，入伤、盾值变化及施盾来源均有原始证据。 |
| 技能窗口 | 41 个窗口与统计结果一致，其中 39 个有明确结束回调，2 个在战斗结束时截断。重复开始通知未重复计窗。 |

五笔护盾样本均为破盾，未认证非破盾部分吸收或其他盾类型。本轮 244 条普通 `damage_settlement` 的严格 HP 证据仍不完整；其中 242 笔相邻伤害事件有 HP 前后证据，两笔仍未知。该证据门槛与 MuMu 原探针相同，统计保留有效扣血、过量及相关技能统计的不完整状态。该实测支持以上已观察机制，不认证所有游戏机制。[逐笔对账及原始摘要](../runtime/native-pc/frida-development/game-capture-20261122-01/independent-audit-709d131497/receipt.json) · [继承的结算证据门槛分析](../runtime/native-pc/frida-development/game-capture-20261122-01/independent-audit-709d131497/settlement-emitter-analysis.json)

#### 2026-11-22 生命周期候选启动失败

候选 `2c2133f3e5a8222cc6e7276f1e4e3179f0aaa57c` 在用户重启官服游戏后进入 `process_failed/startup_failed`，错误为 `WinError 299`；租约仍为 `loading`、`pending_loader=false`，本机 27382 端点未监听。本次未建立事件连接。已保存的状态不能唯一判断失败发生于首次模块准备还是线程结束后的模块验证。[原始失败回执](../runtime/native-pc/frida-development/live-299-20261122-124213/receipt.json) · [启动状态记录](../runtime/native-pc/frida-development/live-299-20261122-124213/bootstrap-events.jsonl)

代码审计发现，原型在进入加载前等待模块查询和 Windows loader export 就绪，迁移后的首次 Gadget 查询却在等待循环外；此外，线程结束后的模块查询失败也不能作为重新加载的依据。返修须分别覆盖提交前的有界准备重试、提交后继续验证原操作，直接回归入口为 `tests/test_native_pc_windows_loader.py`，约束见[加载的两个阶段](native-pc-frida-state-machine.md#windows-加载的两个阶段)。该候选此前 742 项回归和自有进程控制通过，不认证本次官服启动；后续候选连接结果见下节，原 CE-5 对账范围及覆盖缺口保持原记录。

#### 2026-11-22 冷启动就绪与重复重试缺陷

发行候选 `10d66b60e089514d8a7ac0ca0d4d6e07c103a982`（`1.0.0-rc.2026112202`）已在新游戏实例冷启动加载、认证并最终达到完整探针就绪，手动重连后也再次就绪。但首次就绪前发生 15 次 `access violation accessing 0x10`，脚本失败后的主动清理被误归为端点故障，使认证世代从 1 增至 16，手动重连后为 17。本轮证明建立过完整探针连接，同时保留初始化准入及清理归因缺陷，不是完整生命周期验收通过。[不可覆写的实机回执](../runtime/native-pc/desktop-fsm-fix-20261122-130142/observed-game-52372-receipt.json) · [原始启动记录](../runtime/native-pc/desktop-fsm-fix-20261122-130142/observed-game-52372-startup.jsonl)

返修在原类绑定前后验证初始化计数、晚期字节、退出字节及初始化锁 owner/depth，完成初始化且元组稳定后才准入。类枚举新增空行防护，必需类、布局和其他读取错误仍保留失败；受控空行可复现相同地址异常，不能据此唯一定位这 15 次现场异常。主动清理使用物理会话独立的释放意图，迟到旧回调无副作用，真实当前会话断线仍按资源释放后重新认证处理。[初始化及断开约束](native-pc-frida-state-machine.md#探针初始化与断开归因)列出对应回归。上述返修的离线和自有进程控制结果不能替代返修包的新实机验证。

#### 2026-11-22 字段惰性展开与手动重连

候选 `b49ccd0bf96fe1b9e386b96aeb49e96d33e47390`（`1.0.0-rc.2026112203`）在真实新游戏进程中完成组件加载和认证，首次完整探针在 `fieldOffsets`（14:68）至 `<eval>`（163）的 `BasicSkill` 字段检查处报 `access violation accessing 0x10`。该路径在字段数非零时直接读取尚未展开的 `Class.fields`。全局 VM 门槛通过不能代替各个类的元数据准备。此次主动清理没有制造伪断线重试，认证世代保持 1；手动重连后为 2，完整探针就绪。首次失败仍保留，此结果不等于完整生命周期验收通过。[实机错误与重连回执](../runtime/native-pc/desktop-fsm-fix-20261122-132153/lazy-field-failure/receipt.json) · [保留原始堆栈的启动记录](../runtime/native-pc/desktop-fsm-fix-20261122-132153/lazy-field-failure/startup.jsonl)

返修将字段与方法统一改为官方元数据 API 枚举，触发 `SetupFields` / `SetupMethods`，随后保留数量、原表、声明类及名称、偏移、签名的硬校验，不把缺失改成等待，也不通过 `il2cpp_runtime_class_init` 执行静态构造。元数据接口可能写入缓存或分配静态存储。[字段及方法的离线代码证明](../runtime/native-pc/desktop-fsm-fix-20261122-132153/il2cpp-lazy-metadata-binary-proof.json)与受控夹具分别覆盖二进制机制和实际 JS；该返修仍须独立实机验证，不以旧候选的手动重连成功代替首次初始化验证。

### ArkFramework V2 逐笔采集插件

`ArkDPS.Collector.dll` 由 ArkDPS 构建，以 `damage_meter.dll` 为直接依赖。后者在战斗结算时生成带全局序号、逻辑帧和帧内序号的 V2 事件。ArkDPS 每次从上次写入的序号继续读取，保留来源、召唤物宿主、目标、计算量、实际 HP 变化量和覆盖标记。`kind=2` 表示伤害或治疗结算，其中 `damage_type=4` 表示上游识别出的治疗。`kind=3` 表示元素积累。上游未提供实际吸盾量、施盾者或技能的生效和结束回调，计算量与实际扣血之间的差额不能归作吸盾。[上游 V2 契约](https://github.com/Mon4terTeam/ArkFramework/blob/a2ae65f37282c9ba2d64b759ce918ecaa82be87d/include/ark/battle.h)

每次加载插件都会在框架根目录的 `exports/ArkDPS/` 创建一份 UTF-8 JSONL。首行记录宿主 PID、进程创建时间和测试宿主标记。`batch.events` 保留 V2 原始记录，`partial`、`overrun` 或 `gap` 表示覆盖受限。中途加载时首批可能含服务保留的本局早期记录。V2 的 `battle` 是该服务自己的战局编号。当前 DLL 单独交付，WPF 战绩仍使用 ArkDPS 原生累计。实机操作见[演习步骤](native-pc-player-test-guide.md#arkframework-逐笔伤害与治疗)。

2026-11-21 官服 PC 实测，CE-5 从开局第 0 帧录到结束第 6049 帧。采集文件的 PID 和进程创建时间与本次游戏一致，`test_host=false`。本局序号从 1 连续到 1162，批次未报告缺口或溢出。与 BetterBattle 同局回放按逻辑帧、来源、目标和实际量逐笔核对，同帧重复命中保留重数。

| 结算 | 笔数 | 实际量合计 |
| --- | ---: | ---: |
| 对敌伤害 | 230 | 221,000.00 |
| 我方承伤 | 38 | 14,281.72 |
| 闪灵直接治疗 | 23 | 11,879.85 |

按两份文件各自的原始顺序逐行比较，排除回放单列的 46 笔持续回复后，291 笔的帧、来源、目标和实际量依次相同。53 个逻辑帧各有多笔伤疗，共 115 笔，单帧最多 4 笔。第 388 帧的序号 63 是 30.78 物理伤害，序号 64 是闪灵对米格鲁实际回血 500。该基准保留同帧重复命中，可供独立 PC 事件源核验顺序。本局没有可核验的实际吸盾和技能生效、结束记录。

这 291 笔在回放中全部匹配。第 388 帧闪灵治疗米格鲁，结算治疗量 727.95，实际回血 500。另有 8 笔元素积累单独记录。10 笔对敌伤害和全部 38 笔我方承伤缺少攻击方 ID。本次原始 JSONL、结束帧回放与终局累计保存在本机 `runtime/native-pc/2026-11-21-battle/arkframework-ce5-34020/`。

Collector 1.1.0 在每笔直接治疗中新增 `direct_healing.amount` 和 `direct_healing.actual_hp_restored`。前者是 MuMu 统计治疗使用的结算量，后者是实际回血。1.1.0 在受控宿主回放后，也在同一官服游戏进程重新加载，从 V2 读回上局留存的 1,162 条事件。两份实机文件的进程创建时间一致，序号均为 1–1162，每条事件的原有字段都相同。闪灵的 23 笔结算量合计 16,742.85，实际回血合计 11,879.85。两次加载对应同一局，只统计一次。本次候选基于 `edf396b` 工作树，实机客户端的 GameAssembly SHA-256 前缀为 `cf7956bf88a6`。

启动 WPF 或无界面 PC 采集时，传入 `--arkframework-root <框架目录>` 可在开启事件记录时读取 BetterBattle 的 `battle_timeline.json`。ArkDPS 单独保存原始战局的 type 6 持续回复，包括每笔逻辑帧、来源与目标的 ID、实例 UID 和实际量。该局有 46 笔共 366.875，按 MuMu 口径单列，HPS 沿用原生直接治疗。每次读取替换该回放的已录结果，避免重复累计；出现时间线分叉或跳转时，文件中的覆盖状态会反映这一点。回放身份由关卡、种子和创建时间标识，独立于 V2 战局编号。WPF 的文件保存到 `runtime/captures/<运行名>.arkframework/`，无界面采集保存在该次输出目录的 `arkframework/`。

当前公开数据只给出瞬时盾量和层数，没有该次实际吸收与施盾者。技能逐帧状态也缺少同一帧内与伤害的先后顺序。该 ArkFramework 数据源不能按 MuMu 口径确认实际吸盾或技能生效、结束；当前自有 Frida 探针的覆盖见上节。[逐帧状态说明](https://github.com/Mon4terTeam/ArkFramework/blob/a2ae65f37282c9ba2d64b759ce918ecaa82be87d/docs/ExternalBridge.md)

源码位于 `native_pc/arkframework/`。用 Windows x64 C++17 编译器及 CMake 3.22 或更高版本构建。`ARKFRAMEWORK_INCLUDE_DIR` 指向含 `ark/plugin.h` 和 `ark/battle.h` 的 SDK 目录。插件针对上面固定提交的宿主 ABI 与 ImGui 版本构建。

```powershell
cmake -S native_pc/arkframework -B runtime/native-pc/arkframework-build -DARKFRAMEWORK_INCLUDE_DIR="D:/src/ArkFramework/include"
cmake --build runtime/native-pc/arkframework-build --config Release
```

### 原生快照与同帧观察者

ArkDPS 通过原有只读句柄采集游戏的手动操作日志，覆盖部署、撤退和手动技能指令。它和累计数据共用战局与逻辑帧守卫，单次最多读最近 64 条原始日志记录。WPF 在连接设置中使用「记录手动操作」，无界面采集使用 `--no-events` 关闭。

在 WPF 与无界面采集的 JSONL 中，`published` 样本的 `native_action_journal` 字段记录可用状态及日志尾部。`journal_index` 在游戏战局内排序，相邻采样可以重叠。`user_game_time` 使用游戏的 `userFixedPlayTime` 时钟，外层 `frame` 是读取帧。`tail_truncated` 标明已省略更早的原始条目。解析失败保留 `unavailable` 和原因，累计统计仍可发布。手动技能指令与实际技能生效、结束是不同记录，手动操作日志独立于下面的战斗事件覆盖和 `--require-events`。

已验证来源可以通过 `CollectionSession` 的 `observer_factory` 注入观察者，启用战局生命周期并传入 `frida_remote=None`。无界面采集入口 `app.main` 和桌面桥接入口 `desktop_bridge.main` 都接受可信调用方显式传入的 `native_pc_observer_factory`，只在选择 PC 且启用事件观察时传入会话。无界面采集沿用 `--require-events` 验收。观察者启动失败时不写就绪文件，事件流失效时保留失败证据。工厂、启动、失败后的资源释放、下一局重试及状态仍由会话管理。当前 PC 发行入口已默认配置自有 Frida 逐次事件来源；原生累计快照与其共用会话和归档。

PC 的原生累计和编队在 `read_lifecycle()` 的一次事务中采集。`BattleFeed` 在这次事务前后分别取观察者水位。两次水位必须同帧、同游戏时间、同序号和同回调世代，且没有正在执行的事件。两个水位、批次以及可选的终局水位必须携带相同的 `native_session` 与 `source_build`，也必须与快照一致。原生战局身份作为不透明值比较，统计与归档继续使用 `feed:generation`。

同轮防御 `4` 切到协防 `5` 可以构成旧观察范围的结束候选；只有同一观察者的序号、原生身份、质量与静默屏障都证明没有旧尾部时，才在旧的已接收水位收尾。回调入口 epoch 是活动计数，已闭合且没有产出事件的回调可以使它增加；当前获取窗的前后 epoch 必须相同、为非负整数且不小于旧水位，不能把活动增加等同于未读事件。PC 时钟重置会使自有采样器的 battle serial 增一，并改变散列后的 `native_session`。这条专用收尾路径独立核验两次原生读取的进程出生、五根、关卡、构建、原始时钟、serial 恰增一及会话散列，同时要求观察器 native generation 恰增一、事件序号不变、回调窗闭合及质量不变。缺少原生 guard、跨来源、未读尾部、在途回调、epoch 回退或质量变化仍保留缺口；新阶段时钟不能成为旧范围终点，也不能补出干员本体离场时间。

PC 观察者须实现 `read_through(sequence)` 和 `commit_events(sequence)`，前者只提供该水位和之前的事件，后者在统计接收成功后才确认可释放的前缀。跨帧或回调未结束时重试。批次有断号、乱序、同批冲突的重复记录，或有记录超出水位的序号、逻辑帧或游戏时间时，整批都不能用于来源归属或入账，也不确认该水位。批次身份不符或事件证据失效时，保留之前已验证的事件并继续发布该局原生累计。伤害、接敌、护盾和技能分别以 `damage_unknown`、`engagement_unknown`、`shield_unknown`、`skill_unknown` 的明确布尔 `false` 表示该项覆盖可用。减伤须同时声明 `mitigation_ready=true` 和 `mitigation_unknown=false`。缺声明的指标保持未知，已验证的部分观测值仍可保留。

确认响应超时后，消费端保留已经入账的事件和已完成的归档。后续可以确认同一战局新入账的水位，或在确认观察者身份、战局和水位后重试原确认。重读的 PC 事件按首次接受的原始记录校验。内容一致的重读不重复入账，编队补齐后的归属只用于新事件。原始记录冲突时，该批次不能用于归属或入账。初次累计基线已覆盖的旧记录不计入逐次统计。发布端确认操作必须可重复，并且只能释放对应战局中已确认的前缀。

PC 敌情使用已验证的敌人名单作为起点，复用同一个事件归并器处理 HP 变化、重生、最大 HP 和离场。合格事件仍可更新敌情，过期的名单快照单独保留观测时间和状态。敌人事件发生缺口后回退到原生名单和 HP。只有从零帧、空名单开始且入场和状态事件完整、各实例容量明确时，才能认证已入场总 HP。关卡计划仍使用独立证据。

对于在同一采集窗口内确实发生伤害、治疗、实际吸盾和完整技能起止的 PC 战斗，可用 `python acceptance/verify_live_events.py <无界面采集目录> --pc-settlements` 核对 `summary.json` 和 `capture.jsonl`。报告分别核算原生累计增量、实际扣血、吸盾和技能持续时间。报告的结论限于输入日志的数值和顺序，实机来源仍须由对应战斗的采集记录确认。

当前测试通过同一会话核对伤害、治疗、护盾和技能期事件入账、终局以及单次归档。负对照覆盖迟到或错局的水位和批次、跨回调重试、缺少覆盖声明、错误的终局身份，以及缺少有界读取或提交确认。敌情投影也通过了快照过期时事件继续推进、真实缺口退回快照、重复前缀保留和总 HP 覆盖的离线对照。Windows 实时逐次事件来源仍待实机验收。

提交 `c9cd9584bbfd105bf1a56623e1aca6e550e581c9` 的隔离源码通过 1069 项相关 Python 回归。旧 MuMu 实机记录离线重放核对了 2004 个发布累计标量、四个技能窗口和 28 笔治疗，研究护盾原始样本中的吸收量与 HP 变化也对账一致。双端 CE-5 的旧 MuMu 记录仍保留终局事件缺口。严格比对较旧的整份投影时记录了版本差异，例如旧版空的分型过量映射在当前版会显式写出四个零值。回执分别保存这些结果和输入摘要。[已保存事件回放回执](../runtime/native-pc/observer-migration-offline-20261121-repo/receipt.json)

包含 worker 与敌情接入的 `44f04f0edcca1797a7ae5471ea4711e85bf5d98f` 通过 1135 项隔离源码回归。重新运行上述实机记录对账后，原档摘要与已验证的对账结果一致，旧投影的严格比较差异保留在独立回执中。[更新后的离线对账回执](../runtime/native-pc/observer-migration-offline-44f04f0/receipt.json)

提交 `c27fba72e445de629dd6280bbb322f2aff1a2379` 的隔离源码通过 805 项相关回归。PC 受控对照验证了断号和越过水位时继续发布原生累计，确认超时后同局事件继续入账，以及结束后重试确认时战绩只归档一次。按相同输入重放 MuMu 实机记录，再次核对 2004 个已发布累计标量。旧投影的严格比较差异仍保留，Windows 实机逐次事件仍待接入。[事件回放回执](../runtime/native-pc/observer-migration-offline-c27fba7/receipt.json)

提交 `1c17a4a19dbb0aef175f84fa9476b44d425527ad` 的隔离源码通过 809 项相关回归。受控 PC 流在确认超时后补齐阵营信息，相同重读仍可衔接新事件，首次归属为未知的旧命中保留原判定。改动金额或来源 UID 的重读会被拒绝，原生累计继续发布。首次累计基线确认超时也能继续采集。MuMu 实机回放仍通过上述数值对账。[重读修复后的回放回执](../runtime/native-pc/observer-migration-offline-1c17a4a/receipt.json)

提交 `fbb9aa4a7158bd9b5bfb8b2e343e9b0820d952e4` 的隔离源码通过 219 项入口与生命周期回归。无界面入口用受控 PC 观察者验证就绪、逐次入账和确认，启动失败对照没有生成就绪文件。`--no-events` 对照继续发布原生累计。桌面桥接入口验证了显式传入观察者、默认值和关闭观察的传递。实机数据源的覆盖见[接口核查](native-pc-research.md)。

## MuMu 观察者

当前主线 ARK-5 已在 `af18904ab89b417c87665f9dbfa731e2348cfa7a` 获独立 PASS，并合入 `b999a4c9a236331b95a07cfa0e90e8dd97e9d6be`。234 项回归及默认入口、启动失败降级、显式关闭的新实机证据通过。宿主机已在 2026-11-07 22:37:54Z 结束设备操作；下文早期“待返修/独占”是历史过程，当前串行占用以最新讨论为准。

ARK-6 在此基线上整合跨局所有权：GUI 和命令行启用生命周期模式，`BattleRuntime` 分配 ID，快照和 `LiveEventCapture.ingest()` 共用一个适配器。跨帧重试保留队列；新局重建基线并隔离旧事件；同进程不因换局重挂载。首个终局先处理可靠水位再冻结，累计修订与一次归档沿用同局 ID。新日志的 `lifecycle_observation.events` 保留屏障/drain，`published.native_rows` 保留原生来源，`rows` 为窗口投影；独立对账器兼容两种日志。新候选的跨局实机尚未验收，范围和当前 MAA 错误证据见 [生命周期交接](snapshot-adapter.md)。

伤害、敌人入场和技能事件共用有序队列。主机读到稳定水位后按序号取事件，入账成功再确认该水位，探针收到确认后才释放这一段。读取响应丢失时从已入账的水位重读，确认响应丢失时可重复确认。未确认事件积压达到上限后，继续写入会明确报采集缺口。为兼容历史回放，日志中的事件批次字段仍为 `drain`。

新版观察者在原生角色数据布局验证成功后，会记录来源的角色 UID。主机用同局已验证的编队 UID 关联角色形态和原生累计键。同一累计键出现不同归属时，会保留该键的归属缺口。有序队列继续处理其他来源和敌人状态，未确认的元素来源也会清除该目标此前的元素归属，避免把爆条记给上一位干员。采集就绪日志记录 UID 证据是否可用。回调来源可以是继承了 `Character.data` 的 `Token`，包括游戏标为敌方阵营的召唤物。探针先核对类继承链，再读取同一角色数据 UID。卫戍账本继续用该 UID 和已核实的宿主绑定归属每笔结算。

卫戍的召唤物结算和元素积累可以随事件附带同帧核验的宿主 UID、角色键与阵营。主机用本小局的已核实宿主确认玩家归属。召唤物刚退场时，紧邻上一帧的已核实绑定也能覆盖其间收到的事件。跨小局或身份冲突时保留未知。当前小局的无来源旧式元素爆发记录只保留事件回执，实际伤害和目标归属由逐次结算与元素条事件确定。

被减伤率由同一击的公式前伤害 `mitigation_before` 与结算来伤 `mitigation_after` 计算。探针观察 `BattleFormula.CalculateDamage`、`CalculateDamageNoEvent` 和 `AttackInfo.GetFinalAtk`，一次嵌套公式只取一个主结果。有来源的结果按同线程、同逻辑帧、来源与目标指针、伤害类型和定点来伤值配对到 `Entity.ApplyModifier`。公式来源为空时，在通用的 `Modifier.NewDamageModifierAfterCalculate` 上确认来源、目标实例、公式前后值和返回对象，再用同一组原生字段核对结算入口。两个重载都保留 `originAtk`。八参数重载的 `rawValue` 可携带独立参考值。实机中，机械师召唤物的一击主公式为 286 → 228.8，另一个公式返回 457.6，后者填入 `rawValue`。歌蕾蒂娅位移法伤也经该工厂生成 `Modifier`，一次实机样本为 397.66655 → 198.83327。

最终来伤取同一 `Modifier` 结算结束时的值，包含公式后的伤害修正，取值在护盾吸收和 HP 实扣之前。干员或召唤物对非友方的 HP 伤害参与配对，含原生干员累计收录的可破坏装置。干员自伤和友方目标沿用接敌与技能伤害的排除规则。每个原生累计来源独立对账，整局覆盖完整时显示被减伤率。有缺口时，「已观察减伤率」显示已验证命中的加权结果及配对击数。缺少原生公式前值的直接结算仍保留伤害金额和覆盖缺口。原始日志附带有界的匹配诊断。

Android 2.7.91 的 H7-4 样本中，弱点伤害会在一次外层公式内尝试物理和法术分支，随后在原 `AttackInfo` 上再次调用 `GetFinalAtk`。若公式内未能确认前值，探针在同线程同帧关联这次读取，并核对公式返回值、工厂入参和输出、实际结算的来源与目标实例、伤害类型及 `Modifier.originAtk`，再把前值附到原伤害事件。H7-4 中两条结算路径的 173 击原生回调均已重放通过，包含赤刃明霄陈三技能的 28 击物理和 134 击法术。

2026-11-13 的 Android 2.7.91 H7-4 原生探针记录了两条元素路径。元素损伤条样本调用 `CalculateElementDamage`，写入元素条并记录归属。元素 HP 伤害（类型 5）样本调用 `CalculateDamage`，从同一份 `AttackInfo.GetFinalAtk` 读取前值，经通用工厂写入 `originAtk` 后由 `ApplyModifier` 结算。两局验证 33 次元素 HP 结算，其中 23 次爆条的原生来源为空，且都嵌套在打满元素条的回调内。探针通过同线程、同帧、来源及目标实例、工厂返回和结算字段确认后，把前后值写入现有 `elemental_burst` 事件。爆条先发出已核对的同实例触发条事件，随后发出实际 HP 扣减和爆条事件，避免爱国者转阶段后使用旧来源或漏归属。无来源爆条的配对额随爆条补计，有来源的元素扣血沿用逐来源对账。采样使用桌面包 `898deff` 和独立诊断探针，原始记录位于本地 `runtime/elemental-terminal-probe/h7-4-20261113-231142.jsonl`，没有覆盖所有类型 5 的生成方式。

首领伤害从同一批结算事件派生。目标按游戏敌人图鉴的精确 ID 和 `enemyLevel=BOSS` 分类。逐来源对账排除友方和自伤，验证后的结算伤害用于溢出总伤，扣除同一击的过量伤害得到有效伤害。图鉴缺少目标、事件缺失或结算与原生累计对不上时，对应的首领伤害保持未知。

Android 2.7.91 的实机跟踪确认，维什戴尔、机械师及其召唤物的样本经 `BattleUtil.CalculateDamageBySource`、伤害公式和通用工厂进入 `Entity.ApplyModifier`。两局肉鸽旧记录中，维什戴尔对普通敌人的 220 击均已配对，另有 26 击命中恶笼草装置，结算值已进入原生累计。新配对范围由结算目标与干员归属共同确定。日志对正值漏配保留来源、目标、伤害类型、来伤和调用地址，供追查其他原生生产路径。

敌人的入场、HP 变化、假死、重生和结束按同一战局内的实例 UID 归并。HP 事件携带实际结算后的 HP。假死等待重生，最终离场由 `Enemy.OnFinish` 确认。快照提供开局或中途接入时的存量和计划信息，并补齐事件缺口或缺失字段。事件覆盖完整且快照已初始化时，敌情随已提交的事件批次刷新。已入场总血量按已确认实例及其重生阶段累计，缺少 MaxHP 的实例保留原生 HP 下限。关卡预估血量、已观察回血和含回血累计可承受量分别显示。

敌情页的我方对敌扣血来自 `Entity.OnAfterOutputDamage` 的实际 HP 扣减。结算事件与敌方血池按同一实例 UID 和 EID 匹配。敌情快照确认的装置可纳入该口径，其他目标的输出继续计入各自的干员统计。目标或归属证据不足时，敌情页显示已确认下限。该值从事件基线累计。

第三代事件在原队列里提交 `damage_settlement`。一般结算使用输出回调的有符号 HP 扣减，并在同线程同次 `Modifier&` 调用中关联护盾和公式证据。数值盾吸收以 `BlockDamage._AssignDynamicVar` 的余额变化和吸收参数核对，无法确认属于同一次调用时保留缺口。无来源爆条通过同一目标 UID 的已观察元素条记录尝试归属。第三代记录向敌情提供同一笔 HP 扣减，扣盾留在干员有效伤害。

同一实例变形时，HP 事件可带游戏原生的最大 HP。血条使用当前形态的最大 HP，已入场总血量记录该阶段观察到的最大容量。若出生当帧或下一逻辑帧，在首次掉血前从旧上限满血同步调整到较低的新上限满血，按结算后的上限开始累计。普通回复只更新当前 HP。当前 HP 超出旧的最大 HP 且缺少属性证据时，累计血量按已观察到的下限显示。

已由敌情快照确认的场景装置也可按 UID 接收实际 HP 和已验证的 `Entity.OnFinish` 终态。装置状态事件需与快照实例匹配后才进入敌情统计。

需要排查逐击的原生 HP 上下文时，启动 ArkDPS 前设置 `ARKDPS_TRACE_HP_CONTEXT=1`，在采集日志中记录 `hp_context`。默认仍采集伤害结算、减伤配对和敌人状态等统计事件。

各平台的 ArkDPS 事件探针默认合并同一敌人在同一逻辑帧、同一战斗范围内的连续回血。只合并前后 HP 精确衔接且最大 HP 一致的正向写入，保留每段首笔，并在其他统计事件或采集水位前提交合并后的尾笔。入场、损血、假死、重生与离场仍逐笔观察。设置 `ARKDPS_COALESCE_ENEMY_HP=0` 可录制逐次回血，用于同关对照帧时间、更新间隔和结算统计。

[原子结算账本](atomic-settlement-ledger.md)默认关闭。开发内测包可通过清单 `atomic_ledger_wire: true` 启用，源码运行可设置 `ARKDPS_ATOMIC_LEDGER_WIRE=1`。影子结论通过既有 `hp_context` 交付，不改变伤害事件和统计结果。

测试包开启调试模式后，在 `collector\runtime\captures\wpf-*.jsonl` 查找 `atomic_settlement_shadow` 批次。以 `event_sequence` 对照同局的旧结算；`hp_verified` 仅认证 HP，不能作为护盾结论。

标准便携版的观察者启用后，采集 worker 会在连接并确认游戏初始化完成时准备选定实例的事件端点。端点已就绪时复用现有服务。端点不可用时核验设备端文件，必要时从包内准备 Frida 17.26.1 Android x86_64 服务并启动。MuMu 端点暂不可用时等待并自动复查。已就绪会话掉线时按下文的同局恢复流程处理。

采集 worker 每 5 秒检查本机事件端点，必要时恢复 `27043 → 27864` 转发和服务。模拟器重启导致采集连接丢失时，worker 会重新解析实例并重连。启动在设备端串行化，每次新启动使用独立的 Frida 临时目录。健康检查同时确认设备端监听和主机转发可达。

`app.py` 的窗口、`start.cmd` 和 `--capture-seconds` 共用 `CollectionSession`。默认事件端点为 `127.0.0.1:27043`，`--frida-remote host:port` 可覆盖端点，`--no-events` 或 API 的 `frida_remote=None` 可以关闭事件。源码和命令行采集沿用开发者准备的端点。采集结束时卸载此次会话的 worker 脚本；已安装线程隐藏的脚本在会话关闭前转为常驻（eternalize），继续服务于常驻代理。

当前 MuMu 源码只建立一个 ARM64 emulated 观察会话。它与两种 PC 入口共用有界采集队列、后台重放、C8 写端和宿主确认逻辑。旧同步写端只用于历史回放。进入结算画面后仍可能显示“记录中”。有完整终局证据、独立时钟和确认回执时，宿主才封存最后的事件前缀。缺失的事件保留覆盖缺口。接入与复验见 [MuMu ARM64 异步采集](mumu-arm64-worker.md)。

Android 15 首次接入时游戏退出的根因是游戏内已有的周期扫描线程会在 `/proc/self/task/<tid>/status` 的 `Name:` 行读到 Frida 代理线程名（以及观察者自己创建的原生线程名），随后调用 `sys_exit_group(0)`。rc.68/69 的临时实现用额外辅助会话按固定线程名列表改名并每 50ms 轮询，依赖名称、计时和 Android 版本；rc.70 移除该实现后问题复现。当前实现不再匹配线程名、不等待扫描周期、不区分 Android 版本：`mumu/cloak.js` 在观察会话创建后第一个加载，读取 Frida 自身的 `Gum.Cloak` 线程登记表，对 libc 目录读取（`opendir`/`closedir`/`readdir` 及其同址别名 `readdir64`、`readdir_r`、`readdir64_r`）过滤 `/proc/self/task` 与 `/proc/<pid>/task` 的返回项——登记表里的线程 id 不出现在结果中。脚本在会话关闭前 eternalize，因此常驻代理线程的隐藏持续到进程结束。观察者为采集创建的原生启动线程和引擎工作线程由自有库 `libarkdps_events.so` 的 `std::thread` 创建，不是 GLib 线程，Frida 不会自动登记；`mumu/arm64.js` 在启动原生采集后通过 `ArkDpsAndroidCloakBegin`/`WorkerThreads`/`TakeThreads`/`ReleaseThreads` 同步取得这两个线程的 id，先调用 `Cloak.addThread` 再放行初始化，避免未登记线程运行。过滤状态（`installed`/`already`/`cloaked`）经 `rpc.exports.status()` 记录到 `probe_modes['cloak']`。若进程已有常驻过滤器（重连），新会话只加载无操作探测脚本并正常卸载。自有应用回执不能证明真实客户端首次连接或连续作战的稳定性。

MuMu 连接先校验进程身份与游戏版本，通过只读通道确认已登录大厅或战局已就绪。即使快速检查成功，也要先定位持续采样所需的生命周期读取器，核实运行中的构建，才能启动事件观察者。定位暂不可用时沿用初始化阶段的重试间隔。端点准备完成后，再通过已绑定的读取器核对场景与进程身份。若已进入转场，继续等待，已定位的战局仍可发布有效的伤害和治疗快照。快速检查未通过时也可用这个读取器证明场景已就绪。进程替换或版本失效会中止本次连接，关闭已创建的观察者。日志中的 `observer_game_init_probe` 记录快速检查和备用检查的结果。

快照与编队暂时跨帧、`SampleUnavailable` 或 `RosterUnavailable` 会重试，保留观察器队列，不制造事件缺口。基线要求前后标记同帧同时间、序号及回调入口计数一致，并且没有在途回调。普通 MuMu Android 关卡在战斗中（状态 2、非卫戍、非 `events_only`）不要求受守卫快照与两侧标记同帧：两侧标记仍各自通过静止、时钟和作用域检查并包围快照，早于快照帧的回调计入新基线，晚于快照帧的回调保留在队列中等待后续累计样本确认，快照帧内的回调仍按歧义重试。战斗中首次接入时，以首个稳定配对或该跨帧证明为事件覆盖起点，基础快照保留此前已采集的累计。后续同样取得稳定配对，再提交有序事件和水位。真实换局/时钟回退拒绝串局；观察器丢失、来源冲突或序列缺口封存事件覆盖，正常采集入口仍可继续原生累计。未知护盾机制关闭覆盖。自然结束只有最终水位已到结束时间时才保持覆盖完整，接敌尾部按结束时间截断。

输出中的 `statistics` 是统计核心与宿主归并结果；原来的原生 `rows` 仍供现有伤害窗口使用。`event_status` 为 `unavailable`（用户关闭）、`attaching`、`ready`、`recording`、`failed`（启动失败）、`gap`（运行中断）、`finished` 或 `stopped`；`event_error`、`event_watermark` 与每行覆盖字段必须一起保留。依赖缺失、Frida 版本不符、远端不可达或挂载失败时，清理已创建的观察器，保留失败原因，继续原生伤害和治疗快照，护盾与接敌时间保持未知；运行中断只保留已观察的可靠前缀。可恢复的单事件问题（未验证护盾、护盾回调缺少上下文、非玩家来源、无法识别的伤害类型）只把对应护盾或该来源的过量标为未知，不关闭其他干员的伤害、接敌与过量覆盖；只有记录级失败（非法金额、缓冲溢出）才关闭整个事件覆盖，并在 UI/日志中显示实际错误文本。不会在当前局重挂载，下一局新建会话时按认证条件重新尝试。未经认证的游戏版本或无法确认的进程身份仍拒绝整个连接，不发布数值。新字段的显示界面由后续 GUI/HUD 工单负责。

普通命令行采集允许上述降级，`READY.json` 在连接与可选观察器启动/清理完成后写入，并包含 `event_status` 和 `event_error`。验收使用 `--require-events` 要求事件覆盖，启动失败不写 READY，运行缺口记录失败并清理退出；该选项不能与 `--no-events` 合用。`acceptance/run_event_acceptance.ps1` 已固定传入此选项，避免把快照降级误记为事件验收通过。

### 2026-11-21 用户反馈：MuMu 6.8.8 上的事件不可用与游戏闪退

- 用户最初反馈事件不可用。旧便携包带有 Windows Frida 客户端，采集日志显示 MuMu 内的 Frida 服务端找不到或无法执行。rc.11 将设备端服务纳入便携包，由 ArkDPS 准备和启动。
- 用户在 MuMu 6.8.8 的 Android 15 实例上使用 rc.11，报告唤醒时游戏闪退。送回的采集日志记录了观察者接入断管，以及随后基础快照通道未收到 `memsrv v5` 握手。现有证据缺少 Android 崩溃堆栈，闪退的具体故障点仍未确认。
- 用户改用 Android 12 实例后反馈恢复正常。该结果来自单个用户的复测。为这次反馈提出的 MuMu 版本门槛方案随 rc.12 和衍生的 rc.13 候选一并撤回。

### 2026-12-29 实机复核 MuMu 6.8.8.0 的 Android 15 首次挂载

官服 2.8.01，Android 15（API 35，x86_64，ARM64 游戏）。基线为发布包 rc.67（`fba2acd`），诊断实验基于 `26c0733` 工作树。MAA 6.24.0-beta.1 用于唤醒和恢复到大厅，实验没有进入关卡。每轮核对进程出生标识及挂载前的代理映射。独立进程共十个，均在首次建立会话后退出，其中六个没有调用统计脚本的加载操作。只启用原有累计通道的同进程对照在大厅完成 139 次轮询。未挂载就结束的等待初始化轮次另计。

两次对照在只跟踪目标进程及其线程的独立内核跟踪实例中捕获到整组退出。正常加载路径和停在脚本创建前的路径中，调用 `exit_group` 的都是挂载前已有的 `pool-3-thread-1`。Android 各次均报告 `EXIT_SELF`，退出码为零。只建立原生会话、不加载 ARM 代理也出现相同退出。另一次用官方 17.32.3 客户端及服务端对照仍然退出。线程名称和最后到达的采集步骤均不足以确定调用方所属组件或退出原因。尚无证据表明调整脚本、切换版本或重复挂载能恢复逐次统计。此现象与 Android 12 重复挂载时的原生信号退出分开记录。

本机验收目录 `mumu-android15-20261229/` 中的 `exit-replay.json` 保存了逐轮核验结果，`first-i/steps.jsonl` 和 `first-j/steps.jsonl` 保存了两次内核归类。内核跟踪只用于专项实验。本次诊断补丁按进程身份和时间窗核对 Android 退出记录，缺证时在原有超时预算内补查一次。反馈中的 `mumu_attach_step` 表示宿主最后到达的步骤。仅有明确的自行退出码时才区分零和非零。诊断不改变统计模式、首次接入条件或重连策略。

### 2026-12-29 旧候选连接调查（历史记录）

同一环境（MuMu 6.8.8.0、Android 15 API 35、官服 2.8.01、Frida 17.26.1）的后续只读实验取得根因证据：Android 15 的游戏进程内存在一个每约 4 秒运行一次的既有线程 `pool-3-thread-1`，它逐个打开 `/proc/self/task/<tid>/status`，每字节读取一次直到读到 `Name:` 行。关键时刻的独立内核跟踪显示，它读到 Frida 线程 `gmain` 的 `status` 后没有继续读完该文件，紧接着调用 `sys_exit_group(error_code: 0)`（绕过 libc 退出函数），随后全部线程 `sched_process_exit`。同名等待线程有 2 秒与 4 秒两种周期，只有 4 秒的在 `/proc/self/task` 上触发退出。Android 12 实例没有这个 `pool-3-thread-1` 扫描线程，因此原有挂载在 Android 12 上存活。游戏安全库 `libtersafe2.so` 静态字符串包含 `/proc/%d/task/%d/status`、`TracerPid` 和 `safe_ptrace` 等路径；没有取得动态调用栈，不能确认该线程属于哪一个保护组件。

复现与对照覆盖了只建立会话、只加载 native 代理、官方 Frida 17.32.3、不同脚本内容等路径，均在下一扫描周期退出；在进程外用 `adb shell` 写 `/proc/<tid>/comm` 被拒绝，而在本进程 Frida 内用 `File.writeAllText('/proc/self/task/<tid>/comm', ...)` 可将本进程其他线程改名并回读确认。基于此新增 `mumu_thread_guard.py`：`FridaEventObserver` 对 Android ≥ 15 先通过 `schedstat` 等扫描线程完成一次周期，再建立 native realm 辅助会话；辅助脚本用 libc `opendir`/`readdir` 枚举 `/proc/self/task`，将 `gmain`、`gdbus`、`gum-js-loop`、`pool-spawner`、`pool-0`/`pool-N`、`frida-agent-emu` 等 Frida 线程名重命名为普通短名，并在 50ms 周期内复查新线程。它不调用 `Process.enumerateThreads()`（在 emulated realm 会触发 ARM 代理 SIGABRT，见上文 Android 12 记录），仅修改本进程内的线程显示名。辅助会话失败、非 Android 15 或设备命令不可用时自动跳过，保持原接入路径。

2026-12-29 实机验证：真实 `CollectionSession`、观察者租约和完整事件探针在该 Android 15 实例的大厅 9.30 秒内到达 `ready`（`mumu_attach_step=ready`），8 秒观察窗口内游戏进程存活并跨越约两轮 4 秒扫描，11 个 Frida 线程已改名；映射仍只有一组 ARM 代理（inode 3932279）和一份 native memfd（inode 20043），租约归属校验通过。关闭采集器后游戏继续存活。同一进程再次连接时租约复核为 `reuse`，观察者再次 `ready` 且存活，关闭后仍存活。验证不包括战斗内事件对账、长时间运行、Android 16+ 或其他游戏的保护变化；本段验证时游戏在大厅，未进入关卡。证据归档在 [runtime/mumu-android15-thread-guard-20261229/](../runtime/mumu-android15-thread-guard-20261229/)（含内核跟踪片段、两次实机探针日志、设备属性和脚本）；前序诊断报告见本机 `.codex/visualizations/2026/12/28/01a2bd2f-7d69-7cd3-bc57-7dc4a4437703/mumu-android15-20261229/Android15首次挂载实机诊断.md`。代码候选提交为 `dad9178`（基于 `dcbfdeb` 的 `codex/fix-issue-113` 分支）。

### 2026-12-29 战斗内完整事件对账与连续作战实机验证

同一 Android 15 实例（MuMu 6.8.8.0、官服 2.8.01、Frida 17.26.1、MaaCore v6.24.0-beta.1）上，在代码候选 `dad9178`（文档工作树 `47992b3`）的干净工作树上用真实 `app.py --platform mumu --require-events --require-progress --stage OF-8` 与完整事件探针验证一局不中断战斗。大厅连接时观察者为首次挂载（`observer_starting.agent=first`），`observer_ready` 后由 MAA 导航至 OF-8 详情并进入战斗；本次使用该账号当前编队（德克萨斯、新能天使、风笛、夕、年等，6 名干员中 5 名实际入场，沿用原 OF-8 位置与方向，不暂停）。战斗从 frame 25（game_time 0.83s）连续记录到 frame 7103（236.77s），水位 sequence 0 → 495：58 个发布样本为 `recording`、514 个为 `finished`，累计 572 个发布样本、采集墙钟 480.26 秒（首条发布至 `finished` 约 260 秒连续运行，跨越约 65 个 4 秒扫描周期）；整个采集期间无 `failure`、`cleanup_error`、`observer_error`、`observer_waiting` 或 `observer_snapshot_fallback`，1,112 次 `retry` 都是跨帧/生命周期对齐的可重试读取。采集结束时同一游戏进程 PID 21851 存活，9 个 Frida 线程保持 `wq...` 名称，映射只有一份 ARM 代理（目录 `arkdps-frida-40e76b106a354e3e9083cf1e5cae77b8`，inode 3932279）和一份 native memfd（inode 22245）。

离线完整事件对账用 `verify_segments.verify_segment` 的 Android 专用路径：495 条事件（`damage_settlement` 134、`damage` 204、`skill_start` 20、`skill_end` 31、`enemy_enter` 59、`enemy_finish` 42、`character_born` 5），134 次正伤害总计 156,115.3471571533，15,970 次原生分列单精度精确核对、8,007 次归属/累计核对、58 个生产者屏障全部通过；5 名干员分别 20/55/31/27/1 击，基线前与末水位后事件均为 0。本局最终以 Mission Failed 结束（未以通关为验收目标，结算画面与日志保留）；旧通用校验器 `verify_live_events.verify` 因不处理 Android `character_born` 事件而返回错误，Android 专用路径已通过，`verify_segment` 将两者分开记录。证据归档在 [runtime/mumu-android15-battle-20261229/](../runtime/mumu-android15-battle-20261229/)（含 `battle-1/capture.jsonl`、`summary.json`、`battle-1-proof.json`、MAA 回调、截图和驱动脚本）；首次失败尝试为旧编队 `of8-job.json` 的干员不在当前编队，立即被发现并归档在证据目录的 `attempt-2-zero-deployment/`，未计入通过证据。未覆盖：过关胜利、长时间循环多局、战斗内断线重连、Android 16+ 或其他关卡/游戏。

### 2026-12-30 普通 Android 战斗跨帧基线与用户闪退日志复核

用户反馈从 rc.67 更新至 rc.68 后，MuMu 12 的 Android 15 实例不再闪退，但界面一直停在「等待进入战斗」，日志出现 `capture_retry` / `event_barrier_busy`、`before_first_sample=true`。原因是普通 Android 关卡仍要求累计快照与两侧事件标记同帧；该环境的 `mark → 受守卫快照 → mark` 实测跨越约 3 帧（例如 `before frame 425`、`snapshot 425`、`after 428`），战斗中基线无法建立。修复仅对普通 MuMu Android 战斗累计增加逐事件帧证明：两侧标记各自静止且包围快照，快照帧内的回调继续重试，早于快照帧的回调计入新基线，晚于快照帧的回调不确认、保留给后续样本；终局、卫戍、未知阶段和 `events_only` 路径不放宽。代码候选为 `e21db33`，单元回归见 [tests/test_android_ordinary_event_window.py](../tests/test_android_ordinary_event_window.py)。

2026-12-30 实机与回放：同一 Android 15 实例（MuMu 6.8.8.0、官服 2.8.01、Frida 17.26.1、MAA 6.24.0-beta.1）上，在工作树 `bb2aef4`（包含上述修复的未提交改动）运行真实 `app.py --platform mumu --require-events --require-progress --stage OF-8`，中途接入仍在进行的一局 OF-8。基线 frame 4884 / game_time 162.80s、水位序号 1，连续记录到 terminal frame 7165 / 238.83s、序号 141；75.5 秒战斗内有 161 个发布样本（`state=2`）全部携带跨帧窗口证明，195 个发布样本中仅有 4 次重试（2 次快照帧回调歧义、1 次 `Entity.ApplyModifier` 在途、1 次终局快照不可用），无错误或断流。140 条新增事件（damage 56、enemy_enter 27、damage_settlement 17、skill_end 16、skill_start 12、enemy_finish 12）按顺序接纳，夕累计伤害增量 37436.0605 与逐次事件合计 37436.0599、年 804.7700 与 804.7700 在单精度累计范围内一致。提交 `e21db33` 上以同一原始 `capture.jsonl` 重跑 `acceptance/verify_live_events.py` 返回 `complete: true`、`capture_error: null`、`android_binary32_ordered_exact`、`final_sequence: 141`、2,925 次 Android 归属/累计核对通过。证据归档在 [runtime/mumu-android15-midbattle-20261230/](../runtime/mumu-android15-midbattle-20261230/)（`capture.jsonl`、`summary.json`、`verification-e21db33.json`、`READY.json`）。未覆盖：Android 16+、其他普通关卡、长时间多局、战斗内断线重连。

同期复核用户提供的 14 份采集日志与 `mumu-last-incident.json`（归档于 [runtime/mumu-android15-user-logs-20261230/](../runtime/mumu-android15-user-logs-20261230/)）：全部来自 rc.60、rc.66 或 rc.67，没有 rc.68 日志。最新 rc.67 记录（2026-12-30 05:35–05:41 UTC）显示观察者 `ready` 后约 2 秒产生 `first_sample`，紧接着 `lifecycle_state=end` 与 `mumu_incident`（Android 15、`mumu_observer=detached`、`mumu_attach=first_in_worker`、`mumu_since_ready=under_5s`、`process_check`），与 rc.67 缺少 Android 15 线程名保护的既有闪退根因一致；随后连接持续 `RuntimeError`。这些日志证明更新前的闪退，rc.68 已包含线程名保护；rc.68 的「已连接但停在等待进入战斗」由本段修复的跨帧事件窗口覆盖。

### 2026-12-31 MuMu Android 15 首次逐击接入退出的根因修复与实机验证

环境：MuMu 12 实例 1、Android 15（API 35）、官服 `com.hypergryph.arknights` 2.8.01、Frida 17.26.1、MAA StartUp 唤醒至大厅。基线为 rc.70 候选 `ea7d634`；工作树为 `fix/mumu-a15-cloak`，包含 `mumu/cloak.js`/`mumu/cloak.py`、观察者接入、`mumu/arm64.js` 的线程登记和 `libarkdps_events.so` 重建。

- 无 worker 的独立探针先确认：只加载 `mumu/cloak.js` 时，进程内 12 个已登记的代理线程在 libc 目录结果中全部隐藏，游戏在 10 秒内保持存活。
- 复现基线：完整观察者加载 worker 后，`mumu_attach_step=wait_ready` 阶段约 4 秒内游戏即退出（`AndroidObserverStartupTerminated`，证据见本目录 `verify_before.log`）。原因是 `libarkdps_events.so` 的 `ArkDpsAndroidStartBound` 启动的原生启动线程和 QuickJS 引擎工作线程是 `std::thread`（非 GLib）线程，未在 `Gum.Cloak` 登记，其 `comm` 继承调用方线程名而被扫描线程识别。这证明仅隐藏 Frida 代理线程不足以解决首次接入退出。
- 修复后按同一真实 `CollectionSession` 流程复验（`verify_after.log`）：首次连接 `observer_ready`（9.88 秒），`probe_modes['cloak']={'installed': True, 'already': False, 'cloaked': 12}`；接入状态保持 24 秒（约 6 次扫描周期）游戏进程 24903 存活；关闭会话 `cleanup={}`，关闭后继续 48 秒（约 12 次扫描周期）存活。第二次连接（`agent=reuse`）`observer_ready`（7.91 秒），`probe_modes['cloak']={'installed': False, 'already': True, 'cloaked': 10}`，接入 24 秒与关闭后 24 秒均存活，说明常驻过滤器和重连时新增原生线程的登记都生效。主机 `adb` 读取 `/proc/<pid>/task` 仍可见 `gum-js-loop`/`gmain`/`gdbus`/`frida-agent-emu`/`pool-spawner` 等名称，游戏视角已被 libc 钩子过滤。
- 未覆盖：战斗中长时间运行、连续多局、Android 12/16+ 与其他游戏；过滤只挂钩 libc 目录 API（opendir/closedir/readdir 及其别名），若目标改用原始系统调用枚举将绕过；实现依赖 Frida 17.26.1 的 `Gum.Cloak` 登记表与 `eternalize`。证据归档在 [runtime/mumu-android15-cloak-20261231/](../runtime/mumu-android15-cloak-20261231/)（`verify_before.log`、`verify_after.log`、`verify_integration.py`、`device.txt`、重建组件的 `libarkdps_events.build.json`）。

## 宿主机实机操作

设备由当前取得窗口的执行角色串行操作，开测前核对兄弟运行和宿主机最新占用。先按[实验手册](experiment-playbook.md)核对关卡、零理智、实验编队和部署；保留 MAA 回调，禁止理智药、源石和养成。采集命令不导航或部署。

用 `acceptance/prepare_event_job.py <原作业> <新作业>` 派生固定作业：在原部署序列之前增加暂停、45 秒主机等待和恢复。这样首次定位扫描及编队快照有时间建立基线；游戏时间保持冻结。保留原作业和派生作业，不能将等待时间当作游戏时间。OF-8 使用 `of8-shield-break.json`，OF-2 使用纠正山技能策略的 `of2-summon-shield.json`，山 S2 仍只使用一次。

在仓库根目录对精确、干净提交运行以下命令，将占位值替换为候选 SHA 和本次路径：

```powershell
& C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -File acceptance/run_event_acceptance.ps1 -Head <SHA> -OutputDirectory <本次新目录> -Stage OF-8 -MaaJob <派生作业> -MaaLog <本次MAA回调.jsonl> -StopFile <本次停止文件>
```

上述命令不传 `--frida-remote`，使用正式默认端口；只有需要覆盖时才传 `-FridaRemote`。必须等 `READY.json` 出现再由 MAA 进入战斗。首次有效配对在控制台输出 `BASELINE`；确认暂停窗口内已产生第一条 `published` 记录后继续固定部署。`-Seconds`（默认 180）从有效基线之后开始计墙钟时间，定位另有 240 秒上限，基线有 90 秒上限。作业最后暂停且回调完成后，协调者可创建指定 StopFile，采集会在本轮前台调用中收尾。运行前不能已有停止文件。每次使用新的产物目录，失败证据也保留。

产物包含 `capture.jsonl`（原始快照、编队、屏障、drain、发布结果和错误）、`READY.json`、`summary.json`、原始 MAA 作业副本、指定的 MAA 回调副本及 `sha256.json`。`summary.error=null` 和 `--require-progress` 通过只证明采集命令完成；还须按票要求对账两组新样本的实际吸收、部分盾破、零吸收、来源/宿主与原生累计。历史数据只用于回归，不能替代新实机证据。

原候选 `1fc1c5cea400b4fc8ffc006358c31c1f7c936253` 的两组新实机证据已完成独立对账，见下文；默认启用和启动失败降级的返修另由确定性测试覆盖，尚未在返修提交上重采实机。宿主机独占设备的分工保持不变。

宿主机已在精确候选 `e58153c5165b6fbeed02794cb50c8893325bbf3a` 跑通 OF-8 导航、暂停基线和部署，报告采到 42 条伤害、8 条治疗和 7 条护盾事件，之后 mark RPC 恰好跨逻辑帧而被当作断流。该轮不是完整验收通过。原始产物位于本机 Review Loop `state/review-queue/evidence/ark-5-live-work/host-acceptance/of8-e58153c-01/product/`。窄修复已纳入作者工作树：RPC 跨帧返回 retry 标记，Python 保留队列重试；回调内读时钟失败、非法时钟及真实 error/stopped 仍关闭覆盖。宿主机报告窄修复的 207 项测试和 JS 语法检查通过，正在独立候选 `aef605125f6f02e9fe09ed3404e3f46249769f1c` 上复跑；正式作者候选的最新修改和最终两组验收仍待完成。

宿主机报告旧 PID 2798 第一次挂载与卸载有成功记录，紧接着第二次挂载于 05:46:17.300 发生 SIGSEGV / SEGV_MAPERR，fault addr `0x10`，线程 `frida-agent-emu`（tid 27666）断连并崩溃；日志为同目录下 `of8-4e97b6c-02/android-crash-buffer.txt`。新 PID 27959 和 32573 各自首次挂载均能就绪。尚未确认根因或证明重复挂载安全。当时的后续验收按每轮新游戏进程隔离。采集器本身不重启游戏。

2026-12-29 在 MuMu Android 12、官服 2.8.01、Frida 17.26.1 复核。OF-8 详情页和战斗暂停页各复现一次新宿主启动时游戏进程崩溃。两次均为 `frida-agent-emu` 线程的 SIGABRT，主缓冲区 CRASH 标签记录的栈顶均为 `frida-agent-arm64.so+0xff41b8`。系统退出记录只显示信号 6。旧验收记录的信号不同，不能断言三次都在同一函数出错。实测旧会话、宿主和临时服务都已退出，游戏仍能保留已删除文件的映射。每次成功的独立服务再次接入均留下更多映射。

桌面同源重扫先核实设备、进程出生标识、观察器和脚本。健康且没有待决请求或 ACK 错误时，保留采集会话和事件游标。短暂无法核实身份时丢弃本次采样，沿现有轮询恢复。连续无法核实达一个重连间隔后，下一次失败交给普通重连路径。确认进程变化仍立即失效。

[Frida 17.26.1 的模拟执行实现](https://github.com/frida/frida-core/blob/17.26.1/lib/agent/agent.vala#L1431-L1519)在 NativeBridge 没有卸载接口时保留底层代理。ArkDPS 正常退出仍逐个移除回调、卸载脚本、断开会话。旧映射既不等于活动脚本，也不能作为任意服务再次接入的许可。

桌面端和命令行共用 `Collector.observer_lease`。从准备端点之前到旧脚本和会话释放完毕，对同一游戏 PID 互斥。连接原服务须核实游戏代际、唯一一组代理映射、ADB 转发目标、实际监听进程、服务的独立目录及对应 ARM 文件的 inode，启动前后核对归属。原生 memfd 通常标为已删除，不能据此认定服务已丢失。正常采样不轮询模块。服务不匹配、占用或证据不完整时进入 `waiting_observer`，自动重新核验，期间不发布新样本。设备端服务被外部终止后，新的服务无法认领原代理。

不同采集进程建立独立会话和事件水位。首个已验证的累计值是本段基线，重连后用新增原始事件和同一时段的原生分列增量对账。验收重复连接须同时比对 `process_instance`、PID 和 `native_session`，并单列断连窗口。诊断的 `mumu_agent` 记录首次、同服务复用、归属冲突或等待，`mumu_attach` 仍只统计本次 worker 内的启动次序。

复验时用 MAA 控制同一局，以独立目录运行多次 `--require-events --require-progress`。分别覆盖暂停交接和战斗继续推进的交接。逐段运行 `acceptance/verify_live_events.py`。有类型证据及基线后正向更新的 MuMu 记录，按游戏单精度分列逐次相加，逐个发布水位核对，回执标为 `android_binary32_ordered_exact`。逐击名义量与原生累计分开对账。干员此前有累计、本段尚未命中时，必须由完整空账本和原始事件共同证实，不能把缺值一律当成零。

系统退出记录和崩溃缓冲区以外，失联后还核对主缓冲区目标进程的 CRASH 行。要求记录来源、故障线程、游戏主进程、时间窗匹配，合并同一故障的两份记录，冲突则保留未知。模块偏移只用于本机复核，不加入反馈。

排查断连时，先查看 [MuMu 异常摘要](experience-plan.md#主动反馈具体问题)。同一条 `observer_ready` 后跟 `connection_failed` 的时间线也能由主动关闭游戏产生。只在主进程退出记录或与之匹配的崩溃记录明确时归类为崩溃。脱离、收到信号、子进程退出和游戏无响应要分开看，崩溃线程类别无法单独确定具体故障代码。

新采集结束后，`python acceptance/verify_live_events.py <产物目录> --source-owner char_147_shining=char_147_shining --require-partial` 可独立核对闪灵的观察事件前缀、实际吸收证明与发布结果。凯瑟琳组使用 `--source-owner token_10041_cathy_catsld=char_4162_cathy --require-partial --require-zero`。校验器只承认该次基线之后、最后水位之前的连续事件，重复内容只计一次，缺失或冲突拒绝；检查动态盾量减少、来袭伤害、部分破盾和零吸收，并对账有完整原生快照的累计。它不能替代观察器回调完整性和 MAA 实际部署的实机审查。

失败采集默认拒绝。仅诊断已封存的可靠前缀时可加 `--allow-incomplete-prefix`；报告保留采集错误并明确 `complete=false`，即使数值对账成功也不能算完整实机验收。

Android MAA 作业按原始 `summary.json` 核对发布数与末次发布。截去[OF-2 留存窗口](../acceptance/maa/README.md)第 92 条事件及后续发布时，剩余 91 条仍连续，但与汇总不符，验收失败。此类作业禁用 `--native-session`，避免按残余日志重建汇总。原生 PC 多局日志仍可指定会话。

遇到未知事件状态或会话切换时，前缀诊断只读取截至上一次可靠发布的原始事件。之后的 `drain` 和 `lifecycle_observation` 不能补齐此前缺失的序号。暂停作业的完整窗口只证明该段可对账。MuMu 胜利验收还会拒绝原始事件序号超过末次发布水位的记录。

## MuMu 战斗内自动复联

采集进程、累计通道、设备端服务、Frida 会话各自有独立寿命。曾就绪的 MuMu 会话收到可恢复的断开回调并确认已脱离后，采集线程在下一次读取时接管恢复。持有原游戏进程的独占锁，清理旧会话并撤销它的回调、未确认水位和暂停尾部。复查进程和服务归属，通过后在原服务上创建新会话。无法核实归属时等待并自动重试，不并行加载第二套代理。进程替换、主动关闭、脚本错误、普通采样忙和 ACK 拒绝都不能单独触发热挂载。

同一战斗的旧片段以 `mumu_observer_reconnected` 封存。新片段独立取得同帧的事件水位和累计基线，序号可以回到零，也可能已经有新事件。水位及之前的事件不计入新增逐击。累计值保留断开期间游戏已结算的伤害，全局逐击覆盖仍标为不完整。重挂时已结束的战斗不会把覆盖缺口带到新战斗。用户已暂停逐次采集时，先向新会话重发暂停请求，忙时用同一会话重试确认。

普通桌面日志按 `iteration` 关联 `observer_disconnected`、`observer_ready` 和 `observer_recovered`。前两项分别表示确认掉线和新会话就绪，最后一项附上首次有效的战斗帧和事件序号。大厅或主动暂停没有新的战斗水位。依据 `observer_waiting.code` 排查归属或端点等待，首个水位无效时查 `observer_recovery_failed`。

## ARK-13 的跨局重试

对于未进入上述重连或等待流程的临时观察器，`CollectionSession` 连接时尝试一次，首次观察到的战局沿用该结果。本局失败后继续累计快照，直到 `BattleFeed` 通过可靠配对确认新的战局代次，才允许再尝试一次。显式关闭事件时不尝试，健康观察器继续跨局复用。重复轮询和跨帧重试不增加挂载次数。

`BattleRuntime.poll()` 在代次确认后让现有会话准备观察器；重试期间先接纳已确认的新局原生快照、交接旧局归档，再取得新观察器的同帧屏障。新事件水位只从该屏障开始；即使屏障暂时繁忙，也保留首次原生累计和一次归档，不重新挂载、不回填旧事件。重试失败仍保留快照，下一代次才再试。日志中的 `observer_retry` 记录代次、前状态和新状态；重放仍只从原始生命周期观察重建统计。

健康观察者复用时，结算覆盖状态按当前小局记录。主机从与累计快照配对的同帧标记读取结算覆盖，队列读取仍按事件序号交付。这样晚到的队列读取不会把其他小局的缺口写进本局。逐笔可核实的结算继续计入，有证据的缺口仍保留在对应小局。

`tests/test_event_retry.py` 覆盖这些边界。最初五项复现于 `6d58b72` 实际失败，两项健康/关闭对照通过。确定性回归与新的实机恢复证据分开登记；旧候选的断开、倍速与护盾实机记录不改写成返修候选的实测结果。此前同 PID 重复挂载的崩溃风险仍按上文记录保留，不据此承诺全部环境安全。

## 结算帧的发布与修订

事件时间线在可靠的结束水位处关闭。此后只接纳同一战斗、同一结束帧、同一游戏时间且状态为 3 的结算累计快照；晚到的原生累计归属原局，不创建新战斗，也不延长事件覆盖或参战区间。不同会话或回退的累计仍是错误。

同一战斗进入状态 3 时，即使场景正在切换，也会尝试读取带水位的结算快照。终局快照暂时读不到时，保留事件队列，等待下一次可靠采样。若战斗对象先消失，可用 `BattleController.OnDestroy` 的终点标记确认已入账水位。标记需要通过战斗对象与日志对象的双向归属校验，且析构调用前后的游戏帧、时间和回调计数一致。主机只用与最后一次完整原生快照及已入账水位完全一致的标记结束覆盖。晚到的事件、缺失的快照或中途断流仍保留缺口。

同日 H7-4 手动退战直接调用 `OnDestroy`，未进入状态 3。正常胜利在第 8186 帧经 `FinishGame`、`_DoFinishGame` 进入状态 3，退出结算界面时同帧销毁。桌面包 `898deff` 这次正常收齐结算水位 2804，包含自上次快照后新增的 44 条事件。将该局桌面日志与诊断探针的 18 次元素伤害逐击对齐后重放，11 次无来源爆条均可归属，补回塔露拉对爱国者的约 7000 点有效伤害，且塔露拉整局公式对账通过。修改后的水位规则通过离线回归。

`snapshot_revision` 标识累计快照修订。每次发布必须同时包含当前原生累计和用该累计更新的统计结果，不能把新原生值与旧面板拼成一次发布。重复的稳定结算快照不增加修订号。发生修订的来源没有可用的修订发生时间，其近期速率置为未知；未修订来源保留已有历史。事件序号、水位、结束时间和已观察事件累计保持冻结。原生累计变化不自动证明事件覆盖完整，离线验收仍须独立比较原生增量与事件和。

宿主机反馈的 OF-8 候选 `aef605125f6f02e9fe09ed3404e3f46249769f1c` 已从基线第 20 帧运行至第 2964 帧、序号 120，跨帧 RPC 读取重试有效。闪灵归属 `char_147_shining`，事件 95、100 均为盾值 316.5、入射 372、剩余 0 的部分破盾，闪灵吸收累计 753.5000018。MAA 在最后暂停动作前自然结算，因此不能把该轮记作暂停成功。该轮同时暴露煌在第 2964 帧的原生累计从 28985.8828125 补齐至 31899.103515625，而面板仍冻结旧值的问题；上述发布语义及回归针对这一缺陷。此处为宿主机报告，尚待在修复候选上重新验证及独立原始日志对账，不能作为整票验收通过结论。OF-2 验收另行进行。

## 已完成的原候选实机证据

宿主机随后在 `1fc1c5cea400b4fc8ffc006358c31c1f7c936253` 使用 MuMu 12、官服 Android 2.7.91、MAA 6.21.4、Frida 17.26.1，分别以新游戏进程完成两组采集。产物位于本机 Review Loop `state/review-queue/evidence/ark-5-live-work/host-acceptance/` 的 `of8-1fc1c5c-01` 与 `of2-1fc1c5c-01`。每组保留原始事件、快照、逻辑帧、水位、作业、MAA 回调、SHA-256 清单与 `reconciliation.json`。独立评审已核对这两组文件哈希及对账结果。

- OF-8：事件 1–123，结束帧 2964，闪灵 S2 吸收 753.500002，部分破盾序号 95、100。煌原生伤害增量 31899.103516，事件增量 31899.100678；晚到结算的原生值与统计发布一致。
- OF-2：事件 1–92，凯瑟琳装置吸收 155.779993，归宿主 `char_4162_cathy`，部分破盾序号 51，11 条零吸收回调不增加累计。

复核命令分别为 `python acceptance/verify_live_events.py <OF-8目录>/product --source-owner char_147_shining=char_147_shining --require-partial` 和 `python acceptance/verify_live_events.py <OF-2目录>/product --source-owner token_10041_cathy_catsld=char_4162_cathy --require-partial --require-zero`。这两组来自显式指定端点的原候选，不能外推为返修提交的默认启动或缺依赖实机验证。`tests/test_collection_session.py` 覆盖默认启用、关闭、认证拒绝、启动失败清理后继续快照与运行中断；`tests/test_capture_cli.py` 覆盖正式参数默认值及普通/严格验收模式的降级行为。

## ARK-25：伤害事件的过量证据

`event_probe_android2791.js` 在 `Entity.ApplyModifier` 返回时，对 `targetType=0` 的伤害事件追加目标 ID、签名 `realDelta`、目标 HP 前后、`killed`、`type`/`targetType`/`cancelReason` 以及同帧已验证护盾吸收量。`amount` 取原生 `m_value`；捕获样本（frame 697）证明它是吸收前的来伤值，因此 `shield_absorbed` 必须由统计层显式扣除，不能假定 `m_value` 已含吸收后的结果。探针只在同帧该目标的吸收可验证时给出吸收量；该目标在该帧出现无法解析的护盾/抵挡回调或非玩家护盾时传空，击杀对应过量即为未知。

证据只在 HP 差值与 `realDelta` 一致、目标 ID 可读且符号正确时序列化。若元素损伤条后的伤害回调目标指针为空，探针会用同帧同来源最近一次 `elemental_bar` 的目标指针/HP 作为候选，再走同一 HP 一致性校验；候选不匹配、过期或 HP 不可读时仍不序列化证据。任一读取失败不关闭伤害/治疗/护盾事件流，只让该次伤害缺少证据，统计层随即将对应干员的过量标为未知。来源 ID 读取失败时探针上报 `damage_unknown`（全队过量未知）与 `engagement_unknown`；无法识别伤害类型而被丢弃的事件按来源上报 `unknown_sources` 与 `engagement_unknown_sources`，使接敌分子显示未知而不是少算。`Statistics` 只在目标实际 HP 归零时计算 `amount - shield_absorbed - (-realDelta)`，并在 `overkill_coverage_complete` 中记录事件覆盖与证据完整性；旧探针或旧历史没有这些字段时过量未知，不补零。

本节的 JS 偏移与实机行为尚未在设备上验证（依赖 ARK-21）；当前验收使用合成事件覆盖普通命中、击杀、护盾完全吸收、召唤归属与覆盖缺失。设备恢复后须至少补一局击杀样本的逐干员总伤害/过量对账。
