# 原子结算账本：内测影子对账

当前只验证 HP 写流水的归属与守恒，不改变统计事件，不切换主路径。内测包从 dev.2 的源码（`9b3a713`）出发，未采用 dev.3–5 的读时事件装饰和副本缓存。

## 证据如何流动

- 共享探针的 `ApplyModifier` 声明线程、来源和作用目标；HP setter 按当前线程最近的目标匹配帧记账，MaxHP 重设单独计。护盾回调可提供已观测扣盾值，但目前没有独立的护盾总量端点，`shield_verified` 保持 `false`。
- 根帧关闭时，对根目标使用原有 modifier 采集计划里**拥有的退出边** HP、目标引用和 UID，与进入 HP 和已观测流水对账。`hp_verified` 要求独立关闭观测及 `hp_before - hp_after == Σ扣血 - Σ治疗 - ΣMaxHP重设`。跨线程重叠、流水断档、容量溢出和残差均不发成功判定。跨目标若缺根关闭时的独立端点，明确记录 `closing_hp_unavailable`；不会晚读已退出的子帧指针。
- 根关闭后才输出 `atomic_settlement_shadow`，以 `event_sequence` 关联原结算、以 `root_frame_id` 关联根事务。它进入既有 `hp_context` 诊断通道，沿用同一保留、字节预算和 ACK 回收，不创建新业务事件序号。诊断的交付水位可能晚于原事件；若没有后续可交付的稳定水位，不能承诺该笔诊断落盘。原生 publication 不需另设缓存或装饰器。
- `desktop_bridge` 从实际 lifecycle drain 投影无指针诊断，调试模式下单次运行最多 20000 笔，达上限写标记。旧内测包在业务事件上附加的 `atomic_settlement` 不会被转成统计参数。原有金额、回合归属、重读和成员校验均不变。

## 内测与放行条件

`tools/package_windows.py --version 1.0.0 --dev-label <n> --atomic-ledger-wire` 生成开发内测包，不占用 RC，不连接更新渠道。包清单包含 `atomic_ledger_wire: true`，不需手工传环境变量。源码运行仍可显式设置 `ARKDPS_ATOMIC_LEDGER_WIRE=1`。

启用「设置 → 诊断工具 → 调试模式」。本轮实机先验证卫戍换回合后接敌数据继续更新，再验证玛恩纳三技能 + 六卡西米尔。退出后在 `collector/runtime/captures/wpf-*.jsonl` 查看 `atomic_settlement_shadow`：对照同局相同 `event_sequence` 的 `legacy_complete`、`hp_verified`、`effective_hp_loss` 和账本残差，不按不同局的总伤害推算。不要提交 `native-hook-sessions` 或其他会话文件。

离线回归覆盖：旧防御回合尾段与新防御回合首击同在保留前缀时，质量代号推进一位仍保留各自原归属；以及 owned HP 捕获、最后一次 setter 后漏写、诊断经原生 publication 双读不改业务记录并可 ACK 回收、旧内测字段不会破坏统计入口。

这不是上线许可。真实 dev.4 日志只确认了旧回合戳撞到新窗口的拒收，未保留可原样重放的完整成功/失败包；离线测试重建的是一种已证实可触发同类拒收的形态。实机需再确认连续采集，以及可核实的 HP 结算可信；护盾与跨目标根关闭证据仍缺，星号在影子模式下仍可出现。

## dev.7：离场先于 HP setter 返回的闭合证据

2026-11-30，dev.6 的官服 PC（GameAssembly 指纹 cf7956bf…）日志有 839 笔结算和 839 笔影子诊断，无 capture_error / partial_prefix_event。第 13 回合旧路径有 34 笔未核实：9 笔通过 HP 守恒且扣血为 0；25 笔为致死残差。后 25 笔全部存在同帧、同游戏时间、同 UID 的 Enemy.OnFinish（离场事件的 target_instance 对应伤害的 target_uid），且离场入口 HP 已为 0。日志没有原始 setter 调用栈，故只能确认相关性，不能声称离线已恢复这 25 笔真实归属。

共享运行时存在可确定复现的缺口：HP setter 扣至 0 后触发 OnFinish；OnFinish 调用 omitPendingHpWrite，将仍活动的 setter 置为 superseded；setter 返回时连影子记账也被跳过。普通生命周期流水为防回收而丢弃该旧写入是既有行为，不应撤销这条保护。

修复仅延伸影子事实的关闭观测：setter 进入时保存当时事务与最近匹配归属，OnFinish 使用已有采集计划拥有的 UID、目标 ID、HP 和独立时钟，在原 write 被 supersede 之前闭合它。必须是真实的同线程在途 writer，且事务/归属未变化、对象身份和时钟吻合；无 writer、已失效、跨线程、非零 HP、假死或属性重设均不能借用离场值补伤害。通过后该 write 标记为已记账，重复离场、随后 setter 返回或回收不能再次记入。

新增诊断字段 completed_hp_writers / terminal_hp_writers 用于实机确认闭合点，不作为金额来源。HP 守恒仍与根 modifier 退出的独立 HP 事实对账；没有这份关闭证据仍拒收。统计事件、ACK、旧结算结果和护盾未知边界不变。dev.7 的人工放行只验证本缺口是否覆盖实机场景，不能代替切主路径的全量放行。

## dev.8：假死关闭观测与 Boss 等待交接

2026-11-30，dev.7 官服 PC（GameAssembly 指纹 cf7956bf…，候选 `612e4ce`）的 1500 笔结算全部有同序号影子诊断，其中 1498 笔 HP 守恒。仅剩一个根事务的两条诊断未通过：第 15 回合，砾物理帧观测扣血 453.0750028192997，嵌套真伤帧缺 223.03538546315394；相邻同 UID、同帧与同游戏时间的 `Enemy.DoFakeDeath` 生命周期事件已有 HP=0。42 笔旧嵌套未核实结算全部通过 HP 守恒，其中玛恩纳 26 笔。这里是同局逐击相关性，不是从总伤差额推定归属，也不是恢复出的真实调用栈。

可离线复现的原因与普通死亡相同：假死先使在途 setter 失效，其返回边不再记账。现在 `OnFinish` 与 `DoFakeDeath` 复用同一个关闭校验，后者使用已有 owned 入口观测，在生命周期 suppression 之前闭合真实 writer；没有增加原生字段计划、现场晚读、事件副本或第二套 C++ 业务。新增 `fake_death_hp_writers` 区分假死关闭；`terminal_hp_writers` 仍只计普通离场。非零/缺失 HP、已失效/缺失 writer、身份/线程/时钟/归属变化、MaxHP 属性写均不能据此补伤害。无论影子成功与否，假死退出入口前仍使旧 writer 失效；重生不会恢复它。没有 setter 观测的同事务重生仍拒绝守恒，不把恢复的 HP 当伤害、治疗或 MaxHP 重设。

同份日志的 5 条归档有 1 条 gap：第 15 回合由 Boss 战斗阶段 6 转到同回合 Boss 等待阶段 101，旧候选策略不识别该交接，因而未保留 successor 的最终水位证据。策略现仅增加**同回合 6→101** 候选；不放行其他战斗阶段到 101，也不放行下一回合 101。归档仍必须通过既有源身份、时钟、scope、quiet/epoch、质量和消费水位证明。若有旧尾段，仍先按原 scope 读入并消费，之后才能 ACK；不把尾段归给准备阶段，也不新建战斗。缺证明仍归档为 gap。

离线覆盖无尾段、旧尾段消费/ACK/重放、各种原始 successor 证据损坏，以及 owned 假死/重生入口零晚读、正常/直接 setter、重复假死和开关前后业务事件一致。dev.7 日志没有保留被旧策略丢掉的 101 successor 原始 marks，故不能声称已对该真实 gap 做完整成功重放。dev.8 实机需确认假死 witness 实际触发、对应根事务守恒，以及 6→101 交接保留证据后能否完整归档；其他未覆盖拒收依然可能出现。仍未切统计主路径。
