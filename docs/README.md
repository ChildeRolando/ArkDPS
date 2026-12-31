# ArkDPS 文档导航

从 [README](../README.md) 下载和使用 ArkDPS。开发前按任务查阅 [AGENTS.md](../AGENTS.md)。

## 先读

- [V1 设计基线](v1-design.md) — 已确认的产品规则、GUI/HUD、统计口径与验收边界。
- [产品设计访谈](design-interview.md) — 设计问题与取舍过程。
- [皮肤与控件重构](visual-redesign.md) — 皮肤构图、控件与图标的约定，附无窗口复查方法。
- [开发备忘](development-notes.md) — 范围决定、已知限制和阶段结论。

## 实验与实证

- [PC 原生结算与责任链实验](native-settlement-study.md) — 同次执行、记功、效果与目标的独立证据，以及和 C8 对照的边界。
- [采集性能与伤害账本联合重构章程](ledger-performance-integration.md) — 伤害账本退役路线图、账本与性能对照、实测时机、分配置验收、同局归因和公开放行边界。
- [rc.47 维护者验收记录](release-evidence/rc47.md) — 完整保留原发布准备、采集实现、验证结果与未完成事项。
- [rc.42 维护者验收记录](release-evidence/rc42.md) — 完整保留原重构说明、性能证据与发行验收记录。
- [rc.14 维护者验收记录](release-evidence/rc14.md) — 完整保留原 PC 实机数据、启动迁移与已知问题记录。
- [H7-4 开局与嵌套结算根因修复](h7-4-root-fixes.md) — rc.46 实机失败证据、普通 PC 冷绑定发布与零帧前缀、敌情血池下限和干员时长。
- [手动对局性能计时](performance-timings.md) — 低开销开关、原生/宿主/WPF 阶段、日志解释与 rc.43 私有计时包验收。
- [PC 原生现场采集与单消费者](native-capture-worker.md) — Frida 与 ArkPie 的原生入口、共享 DLL、现场复制、队列、C8 重放、发布与恢复。
- [MuMu ARM64 异步采集与 C8 验证](mumu-arm64-worker.md) — 三入口共享核心、Android 12 和 15 自有应用回执、连局审计与游戏实测边界。
- [敌方 HP 轻量采集合同](native-hp-lightweight-contract.md) — 按产品需求取消精确敌方回血指标，保留结算、关键事件与快照刷新；计划边界及严格水位。
- [原子结算账本](atomic-settlement-ledger.md) — 原击与真实扣款分账、跨目标守恒、逐击盾总量证据、旧版兼容及去旧复核。
- [dev.30 验收记录](atomic-ledger-dev30-acceptance.md) — 两场 TW-8 严重掉帧并队列耗尽，实机失败，停止重复试打及发布。
- [dev.31 性能失败记录](atomic-ledger-dev31-acceptance.md) — 关闭诊断后仍严重掉帧并出现 101.54 秒成功样本断档，停止试打；保留离线范围与旧包恢复证据。
- [dev.29→30 测量增量与分组消融](atomic-ledger-measurement-ablation.md) — 全量测量清单、原生与消费者成本归因、必要测量重写及离线验证边界。
- [dev.32 全 56 点采集失败](atomic-ledger-dev32-acceptance.md) — TW-8 卡顿与短停更，已按首正伤害更正 FPS 口径，停止重测全组。
- [dev.35 PC 伤害账本验收结果](atomic-ledger-dev35-acceptance.md) — TW-8 接敌后平均 59.94 FPS，3436 条事件连续，1276/1278 笔采用新 HP。列出 8 次刷新迟滞、逐干员对账和完整盾缺证范围。
- [dev.33 / dev.34 观测点二分](atomic-ledger-dev33-34-acceptance.md) — A 出现队列失败，B 暂停。历史定位包不再安排试打。
- [dev.23 集中验收](atomic-ledger-dev23-acceptance.md) — 独立名义、公式、盾层及终态完成离线链路后的场景、通过标准与留存位置。
- [dev.24 集中补验](atomic-ledger-dev24-acceptance.md) — 仅补真实盾复制链、跨普通局零点及独立终局累计证书。
- [dev.25 纯盾补验](atomic-ledger-dev25-acceptance.md) — 已通过：完整 TW-8 的纯盾新凭证、实际角色技能金额、终局及保存回放。
- [dev.26 集中验收](atomic-ledger-dev26-acceptance.md) — 独立普通名义、原生完整数值盾与明确零，一场 TW-8 核对实际入账和保存。
- [dev.27 集中补验](atomic-ledger-dev27-acceptance.md) — 修复真实回调顺序、辅助水位扰动和晚终局尾段后，一场 TW-8 核对完整总盾、持续消费与保存。
- [dev.28 完整正盾补验](atomic-ledger-dev28-acceptance.md) — 保留 dev.27 已通过项目，补齐只读判定节点后，以一场 TW-8 验证完整正盾实际入账与保存。
- [dev.29 完整正盾验收结果](atomic-ledger-dev29-acceptance.md) — TW-8 原有分量及保存通过，230 笔正盾仍无完整正总量；暂停重复试打，先修复原生 oracle 和原始观测。
- [按业务消费者裁剪原生伤害取证](native-capture-demand.md) — 全伤害/公式钩子字段账、逐边取证合同、计数与混合负载验证。
- [HP 叶子事实组研究合同](native-hp-leaf-facts-contract.md) — 已移出产品装配的研究原型、原断言与未完成边界。

- [官服 PC Frida 生命周期与恢复约束](native-pc-frida-state-machine.md) — 状态转换、资源所有权、请求世代与覆盖验证。
- [ARK-39 Framework 历史支持草稿（已撤回）](ark39-framework-support-draft.md) — 保留原启动失败与 Host 控制；12月12日已证实采集与沙箱复位，无损退出仍未通过，未发送咨询。
- [ARK-42 连续运行与复位复核](range-series.md)  核对连续十轮、战中动作失败和等待超时后的独立复位。
- [ARK-41 留存记录的离线协调入口](native-pc-player-test-guide.md#ark-41-留存记录的离线协调入口) — 候选准备、逐轮完整性与 SDK 收尾告警、离线派生负例及实际复核证据。

- [单局战斗事件与计算要素挖掘](battle-event-research.md) — 当前采集边界、公开线索、事件矩阵和验证顺序。
- [ARK-48 外部脚本调用](range-session.md)  配置普通关、等待生命周期通知、外部放行和复核回执。
- [实机实验手册：MAA 作业、关卡路线与守门](experiment-playbook.md) — 怎么选图、查路线、写作业、守门和判定。
- [底层能力实测](capability-validation.md) — 护盾、召唤归属、历史恢复的首轮实测。
- [累计恢复与召唤归属补充实验](recovery-validation.md) — 设备端观察器、并发召唤、技能配置纠错。
- [OF-2 只读采集实机测试站位](of2-test-plan.md) — OF-2 路线、时序与具体站位。
- [重连后的历史数据](reconnect-research.md) — 已知证据与未决能力。
- [MAA 实验作业目录](../acceptance/maa/README.md) — ARK-49 官服 Android 2.8.01 的资源与实例缺口、OF-2 复核、历史作业及回调。

## 调研与对标

- [官服 PC 采集预研](native-pc-research.md) — CE-5 演习的日志与只读访问结果、复现命令和剩余验证项。
- [官服 PC 只读适配可行性报告](native-pc-feasibility.md) — 与 MuMu 的能力差距、实机证据与验收条件。
- [官服 PC 实机验收手册](native-pc-player-test-guide.md) — ARK-39 双配置 SK-5 采集与复位实证、退出异常 no-go、实际回环目标及观察边界，以及其他玩家实验。
- [同类 DPS 工具架构调研](dps-tool-prior-art.md) — Details!/Skada/ACT/Deucalion/ArcDPS 的可借鉴设计与 ArkDPS 差距。

## 发布

- [rc.47 用户发布说明](release-rc47.md) — 已完成的统计与敌情显示变化。
- [rc.42 用户发布说明](release-rc42.md) — 已完成的技能、小局与旧战绩显示修复。
- [rc.14 用户发布说明](release-rc14.md) — 已完成的官服 PC 统计、MuMu 自动检测及启动行为变化。
- [Windows WPF 便携包构建与发布验收](windows-release.md) — 当前唯一分发入口：构建、验收、CI 与许可边界。
- [明日方舟客户端更新适配流程](mumu-update-sop.md) — MuMu 和 PC 的构建校验、布局核对、离线回归及按需实机核对。
- [旧 ARK-14 Tk 候选归档](archive/legacy-tk/windows-release-ark14.md) — 已封存的 PyInstaller/Tk 候选记录，只作历史追溯。
- [变更日志](../CHANGELOG.md) — 候选版本的变化与交付状态。

## 实现契约

- [ArkPie 同进程恢复合同](arkpie-recovery-protocol-plan.md) — 请求、管道、队列与采集端的恢复边界，及 ARK-31 至 ARK-35 隔离验收矩阵。
- [从采集钩子到展示的重构规划](collection-refactor-plan.md) — 基于测12源码冻结的并行实现清单、状态机、唯一归属与删除次序。
- [采集链重构实施记录](collection-refactor-implementation.md) — D01–D26 的代码收敛、阶段回归、私测交付与仍未完成的实机性能验收。

- [WPF 桌面运行时与同包分发](desktop-runtime.md) — C#/Python 所有权、唯一 stdio v1 协议、运行时与可选依赖打包、离线验收边界。

- [连接配置与 MuMu 自动检测](connection.md) — 连接目标、版本门禁和诊断。
- [用户体验改善计划](experience-plan.md) — 授权与删除、数据范围、一次性诊断反馈及客户端离线验证。
- [统计核心输入契约](statistics-core.md) — 离线统计核心的输入与口径。
- [累计、生命周期与本地战绩](snapshot-adapter.md#本地战绩ark-8) — 冻结交接、版本化 BattleRecord、最近 100 局读取及故障诊断。
- [实时事件采集入口与验收](event-capture.md) — 可选观察器、共享采集入口、覆盖语义和宿主机验收命令。
- [事件探针与共享统计接口](event-probe-interface.md) — MuMu/PC 探针契约、质量声明、共享统计口径和离线一致性回归。
- [PC 自研事件后端内部候选](internal-event-backend.md) — 合作生产者接入、受控验证及候选包。
- [PC ArkPie 事件后端](native-pc-native-hooks.md) — 设置与启动、标准便携包集成、离线同局对账及历史实机验收记录。
- [事件队列预算与窗口重试](event-queue-memory.md) — 全进程有界内存、待生效设置、后台准备/回收，以及健康观察器的窗口忙重试。
- [探针复用审计与修复边界](event-probe-reuse.md) — 实际 MuMu 基线、技能与嵌套结算断点、局部缺口及共同业务回归。
- [GUI/HUD 共用面板模型](panel-model.md) — 面板配置、排序、柱长与占比口径（Tk 实现已封存）。
- [设置、托盘与窗口配置恢复](settings-and-layout.md) — 布局版本与迁移、可达位置、托盘生命周期、事件观察开关与退出清理（Tk 历史章节已封存）。
- [ADR 0001：总伤害包含过量部分](adr/0001-damage-totals-include-overkill.md)
- [ADR 0004：过量伤害作为独立事件派生指标](adr/0004-overkill-as-separate-event-derived-metric.md)
- [ADR 0003：WPF 展示与 Python 子进程](adr/0003-wpf-python-worker.md)
- [ADR 0002：接敌伤害与治疗使用独立活跃区间](adr/0002-separate-engagement-windows.md)
- [ADR 0006：元素爆条伤害按最后元素损伤来源归属](adr/0006-elemental-burst-attribution.md)
- [ADR 0007：皮肤可独立构图，沿用共同的操作和统计含义](adr/0007-skin-composition.md)
