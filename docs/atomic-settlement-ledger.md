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
