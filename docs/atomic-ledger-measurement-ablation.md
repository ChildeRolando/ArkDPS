# 伤害账本测量增量与分组消融

<!-- inventory:start -->
## 增量清单

本清单固定比较实际交付的 dev.29 `6d8b5bd640ad6709ff7e7c64562d588e99c35715` 与
dev.30 `1d1de48f90642dff77d0f5a204b922072fc1d089`，不把后续 dev.31 的
诊断开关、叶数组读取或当前工作区优化倒算进 dev.30。

从两版原提交的实际安装注册表、生产 `nativeCapturePlan` 和 `finalizeNativeCapturePlan`
重新生成：**43 → 99 个计划，新增 56 个 support 地址；字段声明 1,703 → 3,280**。
原有 43 个地址没有删掉；新 56 个计划占 1,424 字段，原 43 个计划净增 153 字段。
全部新增净量 1,577 中，515 是 `trace.*` 诊断字段，1,062 是非 trace 净量。
dev.30 同时增加了完整的业务辅助观测链，不能全部按诊断关闭。

逐字段匹配结果为：1,579 原样、38 几何/role 改动、原计划新增 239、旧字段删除/替换 86、
新计划 1,424。239−86=153；不能只看净数，忽略旧地址上的替换与扩展。
字段签名保留 phase、root、参数槽、指针路径、偏移、长度、类型、guard、投影子树和旧字段 ID；
只有类地址/全局槽的夹具分配地址做了类名归一化。

字段数只计算计划声明。它不包括每次附加的 warm scope、父检查点、cold/publication 图、
312 字节 RecordHeader、FieldState/Segment 元数据、队列复制、消费者验证和 JS 诊断构造。
字符串有类/长度/正文和复读；投影还有分支、次数上限和见证复读，不能把一个字段当一次读取。

### 分组口径

`inventory_group` 是互斥的穷尽清单归属，3,280 字段恰好各归一组；`cost_tags` 允许重叠，
给单组 marginal 消融使用。重叠组结果不能相加冒充总开销。关闭业务组的版本只用于离线测量，
不是可以交付给玩家的等价实现。生产重写必须保留同一时点、身份、顺序、拒绝条件和金额结论。

| 字段组 | dev.30 字段数 | 含义 |
|---|---:|---|
| `body.clock` | 396 | 每个计划自身进入/退出的游戏时钟括号 |
| `body.deep_projection` | 17 | 有界投影树；子节点、次数上限和复读见完整签名 |
| `body.hotfix` | 156 | 活的 hotfix/gate；与纯 trace 重复副本分开 |
| `body.method_identity` | 91 | MethodInfo/RGCTX/泛型 owner/委托方法链 |
| `body.rawcopy` | 35 | Modifier/Snapshot/Guard 等独立字节副本 |
| `body.receiver_class` | 124 | receiver/class 直接见证 |
| `body.reentry` | 12 | 重入开关、limits/depth 数组 |
| `body.scalar_identity` | 1638 | 其余必要参数、值、身份和闭合字段，全部有逐项清单 |
| `body.source_reference` | 20 | 新鲜来源引用、缓存 UID、Unity native 指针与 getter gate |
| `body.string` | 276 | 非 trace 字符串/字符串数组 |
| `trace.native_fields` | 515 | 纯诊断原生字段；dev.29 为 0 |

warm scope 单列 `scope.clock`、`scope.string`、`scope.singleton`、`scope.identity`。
原有 scope 图的生成逻辑没有因这次增量改变；新增 support 却在**每个进入和退出**重新附加它。
普通分支 30 字段/边，Auto 分支 64 字段/边，因此一对 support 回调另增 60/128 个 warm 字段，
还不含它自身的 body/clock。该工作不会因 reducer 先前已经拒绝某个总量而自动停掉。
`engine_capture_pipeline.h` 的支持观测分支还会逐字段核对 body/时钟/scope 的完整性。

以下九个 `support.*` 是互斥的方法族；每一地址只能归入一个方法族，和上述字段成本组是两个轴。

| 方法族 | 地址数 |
|---|---:|
| `support.action_dispatch` | 3 |
| `support.block_notification` | 3 |
| `support.buff_filter_attribute` | 22 |
| `support.context` | 8 |
| `support.effect` | 6 |
| `support.enumeration` | 5 |
| `support.finish` | 6 |
| `support.state` | 2 |
| `support.unknown_action_guard` | 1 |

[完整 field-inventory.csv](../runtime/atomic-ledger-ablation/measurement-inventory/field-inventory.csv)；[完整 plan-inventory.json](../runtime/atomic-ledger-ablation/measurement-inventory/plan-inventory.json)；[完整 scope-field-inventory.json](../runtime/atomic-ledger-ablation/measurement-inventory/scope-field-inventory.json)。

### 全部 56 个新 support

每行在 dev.29 都是“未安装为观测钩子”，不是读取次数未知后补零。
RVA 以模块基址为零，实体方法来自冻结的独立原生 metadata。
字段名后的 `×N` 是该方法两边合计的声明数；同名的不同偏移/长度/phase 没有合并掉，
详见 CSV 中 `field_id` 和完整几何。E/L 列分别为进入/退出声明数。

频率是**原 dev.30 native fixture 的 pure/mixed/negative 三个固定调度各自的回调对数**，
不是实机每秒频率，也不是统计抽样。三条 layout-only/unreached 地址在该表明确为 0；
另一套 804-walk 的纯 ABI 布局补例不能拿来增加 stock 路径频率。

| 分组 | 计划 / 实际方法 / RVA | E/L 字段 | pure/mixed/negative 回调对 | 全部观测字段名及重数 |
|---|---|---:|---:|---|
| `support.enumeration` | `Chain.list_get_enumerator.5d8a470`<br>``Torappu.DoubleBufferedList`1.GetEnumerator``<br>`0x5d8a470` | 11/18 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.generic_binding×2, support.methodinfo×2, support.rgctx×2, support.generic_owner×2, support.generic_nil×2, support.project_list×2, support.iterator, support.iterator_virtual, support.iterator_delegate, support.delegate_method_owner, support.delegate_owner_rgctx, support.delegate_closed_owner, support.iterator_items, trace.support_receiver×2, trace.generic_nil×2 |
| `support.enumeration` | `Chain.forward_move_next.4bef3e0`<br>``Torappu.DoubleBufferedList`1.ForwardEnumerator.MoveNext``<br>`0x4bef3e0` | 17/17 | 6/3/3 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.generic_binding×2, support.methodinfo×2, support.rgctx×2, support.generic_owner×2, support.iterator×2, support.iterator_virtual×2, support.iterator_delegate×2, support.delegate_method_owner×2, support.delegate_owner_rgctx×2, support.delegate_closed_owner×2, support.iterator_items×2, trace.support_receiver×2, trace.virtual×2 |
| `support.enumeration` | `Chain.list_get_current.4bef5e0`<br>``Torappu.DoubleBufferedList`1.ForwardEnumerator.get_Current``<br>`0x4bef5e0` | 17/18 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.generic_binding×2, support.methodinfo×2, support.rgctx×2, support.generic_owner×2, support.iterator×2, support.iterator_virtual×2, support.iterator_delegate×2, support.delegate_method_owner×2, support.delegate_owner_rgctx×2, support.delegate_closed_owner×2, support.iterator_items×2, support.current_pair, trace.support_receiver×2, trace.virtual×2 |
| `support.enumeration` | `Chain.forward_dispose.4bef240`<br>``Torappu.DoubleBufferedList`1.ForwardEnumerator.Dispose``<br>`0x4bef240` | 17/17 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.generic_binding×2, support.methodinfo×2, support.rgctx×2, support.generic_owner×2, support.iterator×2, support.iterator_virtual×2, support.iterator_delegate×2, support.delegate_method_owner×2, support.delegate_owner_rgctx×2, support.delegate_closed_owner×2, support.iterator_items×2, trace.support_receiver×2, trace.virtual×2 |
| `support.enumeration` | `Chain.list_forward_dispose.5d8b720`<br>``Torappu.DoubleBufferedList`1._ForwardEnumeratorOnDispose``<br>`0x5d8b720` | 18/18 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.generic_binding×2, support.methodinfo×2, support.rgctx×2, support.generic_owner×2, support.generic_nil×2, support.project_list×2, support.iterator×2, support.iterator_virtual×2, support.iterator_delegate×2, support.delegate_method_owner×2, support.delegate_owner_rgctx×2, support.delegate_closed_owner×2, support.iterator_items×2, trace.support_receiver×2, trace.generic_nil×2 |
| `support.buff_filter_attribute` | `Chain.buff_context.6cfa20`<br>`Torappu.Battle.Buff.get_context`<br>`0x6cfa20` | 15/15 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.container_context.6f2e80`<br>`Torappu.Battle.Buff.BuffContainer.get_context`<br>`0x6f2e80` | 7/7 | 4/4/2 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.buff_filter_attribute` | `Chain.controller_context.678570`<br>`Torappu.Battle.BattleController.get_context`<br>`0x678570` | 7/8 | 6/7/3 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.context_result, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BattleController×2 |
| `support.buff_filter_attribute` | `Chain.buff_owner.6d0430`<br>`Torappu.Battle.Buff.get_owner`<br>`0x6d0430` | 15/15 | 8/17/4 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.container_owner.6f2f00`<br>`Torappu.Battle.Buff.BuffContainer.get_owner`<br>`0x6f2f00` | 7/7 | 8/17/4 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.buff_filter_attribute` | `Chain.buff_source.6d08c0`<br>`Torappu.Battle.Buff.get_source`<br>`0x6d08c0` | 17/17 | 4/6/2 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, support.source_reference×4, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.buff_uid.6cfdc0`<br>`Torappu.Battle.Buff.get_instanceUid`<br>`0x6cfdc0` | 15/15 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.buff_finished_or_disabled.6cfeb0`<br>`Torappu.Battle.Buff.get_isFinishedOrDisabled`<br>`0x6cfeb0` | 15/15 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.buff_is_finished.6cff40`<br>`Torappu.Battle.Buff.get_isFinished`<br>`0x6cff40` | 15/15 | 6/3/3 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.buff_is_enabled.6cfe30`<br>`Torappu.Battle.Buff.get_isEnabled`<br>`0x6cfe30` | 15/15 | 4/2/2 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.container_valid.6f1400`<br>`Torappu.Battle.Buff.BuffContainer._CheckBuffsActionValid`<br>`0x6f1400` | 7/7 | 2/1/1 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.buff_filter_attribute` | `Chain.target_alive.745360`<br>`Torappu.Battle.Entity.get_alive`<br>`0x745360` | 10/10 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.virtual×2, support.state_machine×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.Entity×2 |
| `support.buff_filter_attribute` | `Chain.target_root_tile.afa320`<br>`Torappu.Battle.Enemy.get_rootTile`<br>`0xafa320` | 9/9 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.virtual×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.Enemy×2 |
| `support.state` | `Chain.state_running.26a3010`<br>`Torappu.StateMachine.get_isRunning`<br>`0x26a3010` | 5/5 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.running×2, trace.support_receiver×2 |
| `support.state` | `Chain.state_contains.5b148c0`<br>``System.Collections.Generic.Dictionary`2.ContainsKey``<br>`0x5b148c0` | 19/19 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.generic_binding×2, support.generic_receiver×2, support.state_dictionary×2, support.state_method_chain×22, support.state_default×2, trace.support_receiver×2 |
| `support.context` | `Chain.context_begin.708f80`<br>`Torappu.Battle.Context.BeginChangeGard`<br>`0x708f80` | 4/5 | 4/4/2 | clock_open×2, clock_close×2, support.receiver×2, support.context_result, trace.support_receiver×2 |
| `support.context` | `Chain.context_set_buff.706720`<br>`Torappu.Battle.Context.ChangeGuard.set_buff`<br>`0x706720` | 5/5 | 2/3/1 | clock_open×2, clock_close×2, support.guard×2, support.guard.context_class×2, trace.context×2 |
| `support.context` | `Chain.context_set_source.706a80`<br>`Torappu.Battle.Context.ChangeGuard.set_source`<br>`0x706a80` | 5/5 | 2/3/1 | clock_open×2, clock_close×2, support.guard×2, support.guard.context_class×2, trace.context×2 |
| `support.context` | `Chain.context_set_target.706b10`<br>`Torappu.Battle.Context.ChangeGuard.set_target`<br>`0x706b10` | 5/5 | 2/3/1 | clock_open×2, clock_close×2, support.guard×2, support.guard.context_class×2, trace.context×2 |
| `support.context` | `Chain.context_set_tile.706ba0`<br>`Torappu.Battle.Context.ChangeGuard.set_tile`<br>`0x706ba0` | 5/5 | 2/3/1 | clock_open×2, clock_close×2, support.guard×2, support.guard.context_class×2, trace.context×2 |
| `support.buff_filter_attribute` | `Chain.buff_update_enabled.6cec30`<br>`Torappu.Battle.Buff._UpdateIsEnabledIfNotFinished`<br>`0x6cec30` | 17/17 | 0/1/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×4, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.mark_clear_derived.6c0390`<br>`Torappu.Battle.Buff.ClearDerivedBuffsIfNot`<br>`0x6c0390` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.target_attributes.7457d0`<br>`Torappu.Battle.Entity.get_attributes`<br>`0x7457d0` | 7/7 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.Entity×2 |
| `support.buff_filter_attribute` | `Chain.attribute_remove.684700`<br>`Torappu.Battle.Attributes.RemoveModifier`<br>`0x684700` | 6/6 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.attributes_empty×2, support.attribute_buff×2, trace.support_receiver×2 |
| `support.buff_filter_attribute` | `Chain.attribute_mask.6cf8a0`<br>`Torappu.Battle.Buff.get_attributeMask`<br>`0x6cf8a0` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.abnormal_flag.6cf720`<br>`Torappu.Battle.Buff.get_abnormalFlagMask`<br>`0x6cf720` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.abnormal_immune.6cf7a0`<br>`Torappu.Battle.Buff.get_abnormalImmuneMask`<br>`0x6cf7a0` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.abnormal_combo.6cf6a0`<br>`Torappu.Battle.Buff.get_abnormalComboMask`<br>`0x6cf6a0` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.buff_filter_attribute` | `Chain.abnormal_combo_immune.6cf620`<br>`Torappu.Battle.Buff.get_abnormalComboImmuneMask`<br>`0x6cf620` | 16/16 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.own×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.block_notification` | `Chain.block_notify.73b470`<br>`Torappu.Battle.Entity.OnBlockDamage`<br>`0x73b470` | 25/25 | 1/0/0 | clock_open×2, clock_close×2, support.modifier×2, support.source×6, support.source.data×4, support.target×6, support.receiver×2, trace.modifier×2, trace.source_uid×2, trace.target_uid×2, trace.source_native_present×2, trace.source_class×2, trace.source_id×2, trace.target_native_present×2, trace.target_class×2, trace.target_id×2, trace.source_character_uid×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.Entity×2 |
| `support.block_notification` | `Chain.block_container.6e1870`<br>`Torappu.Battle.Buff.BuffContainer.OnBlockDamage`<br>`0x6e1870` | 26/26 | 1/0/0 | clock_open×2, clock_close×2, support.modifier×2, support.source×6, support.source.data×4, support.target×6, support.receiver×2, support.own×2, trace.modifier×2, trace.source_uid×2, trace.target_uid×2, trace.source_native_present×2, trace.source_class×2, trace.source_id×2, trace.target_native_present×2, trace.target_class×2, trace.target_id×2, trace.source_character_uid×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.block_notification` | `Chain.block_buff.6c3980`<br>`Torappu.Battle.Buff.OnBlockDamage`<br>`0x6c3980` | 34/34 | 1/0/0 | clock_open×2, clock_close×2, support.modifier×2, support.source×6, support.source.data×4, support.target×6, support.receiver×2, support.buff×12, support.buff.key×2, trace.modifier×2, trace.source_uid×2, trace.target_uid×2, trace.source_native_present×2, trace.source_class×2, trace.source_id×2, trace.target_native_present×2, trace.target_class×2, trace.target_id×2, trace.source_character_uid×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.finish` | `Chain.buff_finish.6c4a00`<br>`Torappu.Battle.Buff.OnFinish`<br>`0x6c4a00` | 15/15 | 0/1/0 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.action_dispatch` | `Chain.buff_actions.6ce230`<br>`Torappu.Battle.Buff._RunActions`<br>`0x6ce230` | 18/20 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, support.reentry_enabled×2, support.reentry_limits×2, support.reentry_depth×2, support.snapshot, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, trace.chain_snapshot, total.hotfix.Buff×2 |
| `support.action_dispatch` | `Chain.buff_core.6cddb0`<br>`Torappu.Battle.Buff._RunActionsCore`<br>`0x6cddb0` | 18/20 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, support.reentry_enabled×2, support.reentry_limits×2, support.reentry_depth×2, support.snapshot, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, trace.chain_snapshot, total.hotfix.Buff×2 |
| `support.action_dispatch` | `Chain.buff_valid.6cc4c0`<br>`Torappu.Battle.Buff._IsActionValid`<br>`0x6cc4c0` | 15/15 | 4/3/2 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.context` | `Chain.context_snapshot.709130`<br>`Torappu.Battle.Context.TakeSnapshot`<br>`0x709130` | 5/7 | 2/3/1 | clock_open×2, clock_close×2, support.receiver×2, support.context.modifier_stack×2, support.snapshot, trace.support_receiver×2, trace.chain_snapshot |
| `support.context` | `Chain.context_modifier.7068d0`<br>`Torappu.Battle.Context.ChangeGuard.set_modifier`<br>`0x7068d0` | 24/24 | 2/1/1 | clock_open×2, clock_close×2, support.modifier×2, support.source×6, support.source.data×4, support.target×6, support.guard×2, support.guard.context_class×2, trace.modifier×2, trace.source_uid×2, trace.target_uid×2, trace.source_native_present×2, trace.source_class×2, trace.source_id×2, trace.target_native_present×2, trace.target_class×2, trace.target_id×2, trace.source_character_uid×2, trace.context×2 |
| `support.context` | `Chain.context_dispose.706030`<br>`Torappu.Battle.Context.ChangeGuard.Dispose`<br>`0x706030` | 5/5 | 4/4/2 | clock_open×2, clock_close×2, support.guard×2, support.guard.context_class×2, trace.context×2 |
| `support.effect` | `Chain.effect.655970`<br>`Torappu.Battle.BattleController.CreateEffect`<br>`0x655970` | 12/12 | 1/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.effect_target×6, support.effect_target.virtual×4, support.effect_source×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BattleController×2 |
| `support.effect` | `Chain.effect_direction.655af0`<br>`Torappu.Battle.BattleController.CreateEffect`<br>`0x655af0` | 12/12 | 1/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.effect_target×6, support.effect_target.virtual×4, support.effect_source×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BattleController×2 |
| `support.effect` | `Chain.effect_ignore.b4a040`<br>`Torappu.Battle.Unit.TryIgnoreEffect`<br>`0xb4a040` | 9/9 | 0/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.getter_virtual×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.Unit×2 |
| `support.effect` | `Chain.effect_ignore.af06c0`<br>`Torappu.Battle.Enemy.TryIgnoreEffect`<br>`0xaf06c0` | 9/9 | 1/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.getter_virtual×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.Enemy×2 |
| `support.effect` | `Chain.effect_animator.625d20`<br>`Torappu.Battle.EmptyAnimator.TryIgnoreEffect`<br>`0x625d20` | 9/9 | 1/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, support.effect_whitelist×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.EmptyAnimator×2 |
| `support.effect` | `Chain.effect_animator.6968c0`<br>`Torappu.Battle.UnitAnimator.TryIgnoreEffect`<br>`0x6968c0` | 8/8 | 0/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.virtual×2, trace.support_receiver×2, trace.virtual×2, trace.support_hotfix×2, total.hotfix.UnitAnimator×2 |
| `support.finish` | `Chain.finish_execute.10fecc0`<br>`Torappu.Battle.Action.Nodes.FinishBuff.Execute`<br>`0x10fecc0` | 9/9 | 0/1/0 | clock_open×2, clock_close×2, support.receiver×2, support.finish_flags×2, support.finish_snapshot×2, trace.support_receiver×2, trace.chain_snapshot×2, trace.support_hotfix×2, total.hotfix.FinishBuff×2 |
| `support.finish` | `Chain.buff_mark.6c18f0`<br>`Torappu.Battle.Buff.MarkFinish`<br>`0x6c18f0` | 15/15 | 0/2/0 | clock_open×2, clock_close×2, support.receiver×2, support.buff×12, support.buff.key×2, trace.support_receiver×2, trace.buff_key×2, trace.buff_uid×2, trace.support_hotfix×2, total.hotfix.Buff×2 |
| `support.finish` | `Chain.container_check_finished.6f1610`<br>`Torappu.Battle.Buff.BuffContainer._CheckFinishedBuffs`<br>`0x6f1610` | 6/6 | 2/1/1 | clock_open×2, clock_close×2, support.receiver×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.finish` | `Chain.container_remove_finished.6f2940`<br>`Torappu.Battle.Buff.BuffContainer._FinishAndRemoveBuff`<br>`0x6f2940` | 6/6 | 0/1/0 | clock_open×2, clock_close×2, support.receiver×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.finish` | `Chain.container_finish.6f2a30`<br>`Torappu.Battle.Buff.BuffContainer._FinishBuff`<br>`0x6f2a30` | 6/6 | 0/1/0 | clock_open×2, clock_close×2, support.receiver×2, trace.support_receiver×2, trace.support_hotfix×2, total.hotfix.BuffContainer×2 |
| `support.unknown_action_guard` | `Chain.unknown_action_execute.10fdeb0`<br>`Torappu.Battle.Action.Nodes.CreateBuff.Execute`<br>`0x10fdeb0` | 10/10 | 0/0/0 | clock_open×2, clock_close×2, support.receiver×2, support.action_node×2, support.action_snapshot×2, trace.support_receiver×2, trace.chain_snapshot×2, trace.action_fields×2, trace.support_hotfix×2, total.hotfix.CreateBuff×2 |

[完整 support-inventory.csv](../runtime/atomic-ledger-ablation/measurement-inventory/support-inventory.csv)；[完整 support-inventory.json](../runtime/atomic-ledger-ablation/measurement-inventory/support-inventory.json)。

`CreateBuff.Execute` 的 descriptor 虽叫 `diagnosticOnly`，实际职责是发现未知 action 后拒绝完整总量。
`block_notify` 虽映射为 trace 角色 `block_damage_observer`，仍参与业务闭合。
这两者都不能因名字含诊断就关闭。真正的 fallback `traceHooks` observer 则只在支持链不可用时
提供诊断，不赋予总量资格，另属 `diagnostic.trace_witness`。

### 原有 43 个计划的全部变化

下表覆盖所有保留地址，包括字段数未变但 role、几何、参数 mask 或其消费者变了的地址。
新增 trace 在旧 43 上占 132 字段，新 support 上占 383；两者合计 515。

| 计划 | RVA | dev.29→30 字段 | args mask | 字段变更统计 |
|---|---|---:|---:|---|
| `Character.OnSkillStart` | `0x68f000` | 80→80 | 1→1 | unchanged:80 |
| `Character.OnSkillFinish` | `0x6bf000` | 80→80 | 1→1 | unchanged:80 |
| `Character.OnAfterSkill` | `0x6ef000` | 128→128 | 7→7 | unchanged:128 |
| `Buff.OnTakeDamage` | `0x6c7170` | 94→110 | 3→3 | unchanged:86, new_field:24 |
| `Entity.ApplyModifier` | `0x733590` | 130→146 | 3→3 | unchanged:112, new_field:34 |
| `Entity.OnAfterOutputDamage` | `0x739f10` | 66→70 | 3→3 | unchanged:66, new_field:4 |
| `Entity.OnTakeDamage` | `0x73db90` | 99→99 | 3→3 | unchanged:91, new_field:8 |
| `Unit.OnTakeDamage` | `0xb47250` | 93→99 | 3→3 | unchanged:91, new_field:8 |
| `BlockDamage._AssignDynamicVar` | `0x116e4f0` | 77→95 | 31→31 | unchanged:65, changed_geometry_or_role:2, new_field:28 |
| `BlockDamage.Execute` | `0x116dba0` | 84→114 | 11→15 | unchanged:74, new_field:40 |
| `BattleController.OnCharacterFinished` | `0x5bf000` | 80→80 | 6→6 | unchanged:80 |
| `Enemy._UpdatePlayerSideAndMapLayer` | `0x8ff000` | 25→25 | 1→1 | unchanged:25 |
| `Enemy.Born` | `0x83f000` | 25→25 | 1→1 | unchanged:25 |
| `BObject.OnRecycle` | `0x86f000` | 18→18 | 1→1 | unchanged:18 |
| `Enemy.DoFakeDeath` | `0x92f000` | 18→18 | 1→1 | unchanged:18 |
| `Enemy.DoReborn` | `0x95f000` | 18→18 | 1→1 | unchanged:18 |
| `Entity.SetHpInternal` | `0x10f000` | 11→11 | 1→1 | unchanged:11 |
| `Entity.SetHpInternalDirectly` | `0x13f000` | 11→11 | 1→1 | unchanged:11 |
| `Entity.OnAttributeDirty` | `0x16f000` | 11→11 | 7→7 | unchanged:11 |
| `Enemy.OnFinish` | `0x98f000` | 18→18 | 3→3 | unchanged:18 |
| `Total.sp.766220` | `0x766220` | 42→46 | 3→3 | unchanged:40, new_field:6 |
| `Total.buff_container.6ebed0` | `0x6ebed0` | 42→44 | 3→3 | unchanged:40, new_field:4 |
| `Total.container_getter.745ab0` | `0x745ab0` | 9→9 | 1→1 | unchanged:7, new_field:2 |
| `Total.mode_pre.ce7ae0` | `0xce7ae0` | 44→46 | 7→7 | unchanged:42, new_field:4 |
| `Total.mode_finalize.ce7b70` | `0xce7b70` | 44→46 | 7→7 | unchanged:42, new_field:4 |
| `Total.cancel.954e20` | `0x954e20` | 40→42 | 1→1 | unchanged:38, new_field:4 |
| `Total.getter.b4c9e0` | `0xb4c9e0` | 12→13 | 1→1 | unchanged:10, new_field:3 |
| `Total.animator.625ab0` | `0x625ab0` | 44→46 | 3→3 | unchanged:42, new_field:4 |
| `Total.animator.62f560` | `0x62f560` | 44→46 | 3→3 | unchanged:42, new_field:4 |
| `Total.animator.645370` | `0x645370` | 46→46 | 3→3 | unchanged:42, new_field:4 |
| `Total.action_util.1299800` | `0x1299800` | 20→42 | 15→15 | unchanged:12, new_field:30 |
| `Total.unknown_action_util.12995c0` | `0x12995c0` | 4→4 | 7→7 | unchanged:4 |
| `Total.lua.a4b670` | `0xa4b670` | 4→4 | 1→1 | unchanged:4 |
| `Total.constructor.954390` | `0x954390` | 4→4 | 255→255 | unchanged:4 |
| `Total.constructor.954200` | `0x954200` | 4→4 | 127→127 | unchanged:4 |
| `Total.assign_modifier.9513c0` | `0x9513c0` | 4→4 | 3→3 | unchanged:4 |
| `Total.reset_action.11799f0` | `0x11799f0` | 4→4 | 15→15 | unchanged:4 |
| `Total.action_dispatch` | `0x4bc60` | 14→38 | 31→31 | unchanged:14, new_field:24 |
| `BattleController.set_state` | `0x5ef000` | 44→44 | 3→3 | unchanged:26, changed_geometry_or_role:18 |
| `BattleController.Destroy` | `0x58f000` | 47→47 | 1→1 | unchanged:29, changed_geometry_or_role:18 |
| `BattleFormula.CalculateDamage` | `0x105ef000` | 12→12 | 31→31 | unchanged:12 |
| `BattleFormula.CalculateDamageInternal` | `0x105ff000` | 4→4 | 9→9 | unchanged:4 |
| `AttackInfo.GetFinalAtk` | `0x1060f000` | 5→5 | 1→1 | unchanged:5 |

旧 `BlockDamage.Execute` mask11 没有 args[2]；dev.30 的 mask15 为诊断额外持有 source type，
不能把旧包缺失槽当 0。来源引用的新投影和 getter gate、`total.raw_*` 独立字节、实际 hotfix
gate 等属于业务证据；`trace.*` 同值副本、对象别名、额外 ID/文本、首失败解释则属于诊断。

### 旧有逻辑与新增执行不能混算

1. **确实新增的观测**：上表 56 个原先没有安装的 hook、每边 warm-scope 括号、body/gate/
   receiver/泛型/投影/副本读、off-domain 过滤和 retained ancestor 绑定。
2. **旧地址上的新测量**：153 个净字段增量之外，还有 38 几何/role 改动和 86 删除/替换，
   特别是来源弱引用、raw Modifier/Snapshot、实际 dispatch/hotfix 及额外 args[2]。
3. **旧业务函数现在走得更深**：`atomicShieldTotalOpen/Role/RoleExit/Buff*/Execute*/Close`、
   `atomicShieldCopyAssign*`、`atomicFrame*` 等在 dev.29 已有。dev.30 修正原生 Assign/copyback/
   Dispose/状态分支并增加独立支持链，使过去在首拒绝处停止的 worker 验证继续执行；不能按
   “函数名原来就有”认定成本没增加，也不能把这些都计为新函数。原生 producer 则按计划捕获，
   不受 worker 已拒绝的状态反向控制。这两种执行变化必须分别测量。
4. **真正新增的 worker 验证**：group-status API、support body/clock/scope 完整性、实际父
   invocation、枚举/状态/Context/重入/字节 copyback/Finish/effect 白名单和来源身份验证。
5. **纯诊断**：Trace Enter/Leave/Open/Publish、每边 trace 读、alias/invocation 表、edge/窗口
   保留、JSON size/trim/pattern、first witness、来源失败端点、未准入救援。22/8/2 选择配额发生
   在构造之后，仅限制保留输出，不限制之前每次捕获、读取、分配与序列化。
6. **停止与消费者**：停止扫描/own 值导出/3 MiB+256 KiB 边界，宿主校验/deepcopy/JSON 和
   desktop 逐字段投影另计。它们不是游戏线程 hook；不能将 stop-only 成本解释成每次接敌成本。

以下是全部可命名 JS/Python 函数/方法的新增或修改，完整行号和函数摘要由机器清单给出。
callback 对象、描述符常量、C++ 模板/结构和所有其余语句也由 14 个生产文件的变更区间清单覆盖，
不以命名函数清单替代完整源码差异。

| 分组 | 新增/修改入口 |
|---|---|
| `business.existing_ledger_or_binding` | `atomicEmitHpCommit`(modified), `atomicFrameEnter`(modified), `atomicFrameExit`(modified), `atomicHpWrite`(modified), `atomicShieldCopyAssignEnter`(modified), `atomicShieldCopyAssignExit`(modified), `atomicShieldExecuteEnter`(modified), `atomicShieldExecuteExit`(modified), `atomicShieldResource`(modified), `eventQuality`(modified), `recordHpContext`(modified) |
| `business.source_identity` | `probeAdapter.configureSourceReference`(added), `atomicReadSourceReference`(added), `atomicSourceEndpoint`(added), `atomicSourceReferenceEnabled`(added), `atomicUseSourceReference`(added) |
| `business.support_proof` | `atomicShieldCaptureReject`(added), `atomicShieldChainBindActions`(added), `atomicShieldChainBits`(added), `atomicShieldChainBytes`(added), `atomicShieldChainClock`(added), `atomicShieldChainCurrent`(added), `atomicShieldChainEnter`(added), `atomicShieldChainEnumEnter`(added), `atomicShieldChainEnumExit`(added), `atomicShieldChainEnumView`(added), `atomicShieldChainEqual`(added), `atomicShieldChainExit`(added), `atomicShieldChainHelperEnter`(added), `atomicShieldChainHelperExit`(added), `atomicShieldChainNative`(added), `atomicShieldChainParent`(added), `atomicShieldChainReentry`(added), `atomicShieldChainReentryEqual`(added), `atomicShieldChainStage`(added), `atomicShieldChainWord`(added), `atomicShieldChainWrite`(added), `atomicShieldRequireCopy`(added), `atomicShieldRequireReentry`(added), `atomicShieldScalarReject`(added), `atomicShieldStateDefault`(added) |
| `business.total_closure` | `atomicShieldTotalActionCount`(modified), `atomicShieldTotalActionNode`(modified), `atomicShieldTotalActions`(modified), `atomicShieldTotalBuffEnter`(modified), `atomicShieldTotalBuffExit`(modified), `atomicShieldTotalCaught`(modified), `atomicShieldTotalClose`(modified), `atomicShieldTotalEarly`(added), `atomicShieldTotalExecuteEnter`(modified), `atomicShieldTotalExecuteExit`(modified), `atomicShieldTotalFail`(modified), `atomicShieldTotalFromFloat`(added), `atomicShieldTotalGuard`(modified), `atomicShieldTotalIdentity`(modified), `atomicShieldTotalInnerGuards`(added), `atomicShieldTotalOpen`(modified), `atomicShieldTotalOriginalShape`(modified), `atomicShieldTotalReject`(modified), `atomicShieldTotalRole`(modified), `atomicShieldTotalRoleExit`(modified) |
| `consumer.diagnostic_projection` | `_project_shield_total_trace`(added), `_project_shield_total_trace.classes`(added), `_project_shield_total_trace.integer`(added), `_shadow_diagnostics`(modified), `_shadow_diagnostics.shield_total_capture`(modified), `_valid_shield_failure_witness`(added) |
| `diagnostic.trace_witness` | `atomicShieldArrayFacts`(added), `atomicShieldFailureWitness`(added), `atomicShieldTraceAdmitted`(added), `atomicShieldTraceAlias`(added), `atomicShieldTraceBlackboard`(added), `atomicShieldTraceCurrent`(added), `atomicShieldTraceEdge`(added), `atomicShieldTraceEnter`(added), `atomicShieldTraceInvocation`(added), `atomicShieldTraceLeave`(added), `atomicShieldTraceNotAdmitted`(added), `atomicShieldTraceOpen`(added), `atomicShieldTracePublish`(added), `atomicShieldTraceRead`(added), `atomicShieldTraceTrim`(added), `atomicShieldUtf8Bytes`(added), `atomicShieldWitnessAlias`(added), `atomicShieldWitnessPattern`(added), `atomicShieldWitnessRva`(added) |
| `native.owned_read_bridge` | `__arkdpsNativeCall`(modified), `__arkdpsNativeGroupStatus`(added), `__arkdpsSealedProvider`(modified) |
| `native.plan_owned_observation` | `nativeCapturePlan`(modified), `prepareNativeCaptureMetadata`(modified), `probeAdapter.captureAuthorityRead`(added), `probeAdapter.captureTraceRead`(added), `probeAdapter.diagnosticObserverAvailable`(added), `probeAdapter.supportCaptureReady`(added), `probeAdapter.supportObserverAvailable`(added) |
| `setup.readiness_installation` | `atomicShieldReadinessReason`(added), `installAtomicShieldTotalHooks`(modified), `resolveAtomicShieldTotalMethods`(modified) |
| `stop.host_export` | `NativeHookEventProbe._audit_stopped_diagnostics`(added), `NativeHookEventProbe.stop`(modified), `_stopped_diagnostic_context`(added), `retained_atomic_diagnostic_tail`(added), `unadmitted_atomic_diagnostic`(added) |
| `stop.journal_retention` | `ArkdpsEventStore.retainedContextSnapshot`(added) |
| `stop.probe_export` | `rpc.exports.stop`(modified) |

[完整 runtime-function-diff.json](../runtime/atomic-ledger-ablation/measurement-inventory/runtime-function-diff.json)；[完整 source-file-diff.json](../runtime/atomic-ledger-ablation/measurement-inventory/source-file-diff.json)。

### 全部生产文件、执行位置与可隔离边界

| 文件 | dev.29→30 增量及发生位置 |
|---|---|
| `event_probe_native_pc.js` | 生产 plan/body/trace/source-reference、support capability、group/optional owned-read 入口；设置期生成，回调期逐项执行。 |
| `event_probe_runtime.js` | 56 support 安装与真实业务验证、既有总量闭合修正、trace/witness/source endpoint；消费者 worker；Frida 仍使用同一业务实现。 |
| `event_probe_store.js` | 新 `ArkdpsEventStore.retainedContextSnapshot`：停止时扫描已拥有的 contexts，不推进 read/ACK。 |
| `desktop_bridge.py` | 新 trace/witness/source endpoint 的严格白名单与投影、日志输出；不读取游戏内存、不赋予金额。 |
| `native_pc/native_hook_source.py` | stop-only 两域校验、深拷贝、有界 JSON 长度检查、停止回执导出。 |
| `native_pc/native_event_runtime/bridge.js` | sealed provider 新增 `__nativeOwnedGroupStatus` 与有界形状验证；worker JS→native 查询。 |
| `native_pc/native_event_runtime/engine.cpp` | support 祖先筛选、off-domain active/grace/TLS 路径、suppressed depth；采样前 16 replay 栈闭合检查与 quiet proof。 |
| `native_pc/native_event_runtime/engine_capture_lane.h` | suppressed depth 与并发/回收边界；没有记录的 off-domain helper 仍经过 thunk/active/TLS，不能称零成本。 |
| `native_pc/native_event_runtime/engine_capture_pipeline.h` | 新 support/diagnostic profile；support 每边 warm 括号/body/结果扫描；不借 cold/parent/publication。 |
| `native_pc/native_event_runtime/engine_capture_plan.h` | 两个 observer profile、祖先列表、clock/stage 约束、独立 role/capability 以及可选诊断读合同；编译期工作单列。 |
| `native_pc/native_event_runtime/native_capture.cpp` | `capture_append(optional)` 保留读取/状态，只限制可选失败的传播；不是跳过失败读取。 |
| `native_pc/native_event_runtime/native_capture.h` | 上述 optional API 声明，行为由同一 C++ 解释器执行。 |
| `native_pc/native_event_runtime/owned_replay_js.h` | 新 group-status JS 入口、role index 查找、group 逐字段状态与并发拒绝；worker native 边界。 |
| `native_pc/native_event_runtime/owned_replay_view.h` | 新 `group_info` 查询已拥有字段的数量/错误；没有补读 live game。 |

QPC/约 1/128 时钟计量、FPS 独立观测、1 GiB 队列预算和已有 host request/pressure 记录不是
这 14 文件增量中的新产品测量策略。RecordHeader 仍为 312 字节；旧字段/旧队列复制的**次数**
会被新增回调放大。scope 字段与这些固定成本必须进入完整回调测量，不能只测 helper 本体。

本节只给来源和穷尽覆盖，不据字段数给 CPU 排名，不拿 helper microbench 宣称实机性能通过。
后续结果必须分别给：固定输入/完整实际 pipeline、各组 marginal、读次数/字节/阶段墙钟、
队列/worker/host 位置和测量覆盖；有效金额/未知/拒绝条件保持独立回归。

<!-- inventory:end -->

<!-- source:start -->
## 来源与复现

此处所有包均是离线只读输入，没有连接或重启游戏。两版归档中的 14 个变更生产文件都逐项
核对 release 文件 SHA-256，并与对应 Git blob 比较。文本比较只归一化 CRLF/LF；没有替换
实机包的函数、计划、金额、成功状态或丢失字节。

| 输入 | dev.29 | dev.30 |
|---|---|---|
| Git 提交 | `6d8b5bd640ad6709ff7e7c64562d588e99c35715` | `1d1de48f90642dff77d0f5a204b922072fc1d089` |
| ZIP SHA-256 | `1adfc348f5e6d3ca68379b5ab29ccd399d5477c782828c74ba24f23575241fbc` | `54a26e2265eb92bf058d0b984dd917e5c696bfaf6a79a3cd18c177ca4af3e948` |
| release.json SHA-256 | `1607f0aaec435dc76b5e3f91201a52c8aa9c8e712652c55c4fbe707e1f2e4b8a` | `dead712969c910bd2aace9aa47b41726bbaf935b28536d232e55bdd8ae25c68a` |
| DLL SHA-256 | `9c35ed58391289e26a0d5fad8b5b7e53631c01dc17c5eb086dc14640cbd8de42` | `1d271ab4f8431ab682981c2a874087e485b7025d925d1b9b8fd705c0df6a440f` |

- `generate_plans.js` 从固定 Git 源码副本加载该版真实 fixture 安装注册表，调用该版实际 builder/
  finalizer，并仅导出实际捕获成功的 owned memory。缺失字段保留 `fixture_missing_fields`，
  不补造任何字节。`dev29-plans.json` 为该版 pure/mixed；`dev30-plans.json` 为独立原生
  pure/mixed/negative。两版 schedule 不等价，不用它们的次数差直接推断实机频率差。
- 两版分别得到 43/99 完整合同；dev.30 原生 fixture 的 56 support 观察中，
  `Unit.TryIgnoreEffect`、`UnitAnimator.TryIgnoreEffect`、`CreateBuff.Execute` 在这些 stock
  schedule 中没有调用，表中保持 0。额外 ABI/layout-only 覆盖属于独立证据。
- 机械 capabilities 使用已有缓存的 `capabilities.json`；七个 lowered projection、observer
  version 和完整合同约束保留。dev.31 特有的叶数组能力不会改变 dev.29/dev.30 源码分支。
  实际 C++ 解释、动态频率和完整 scope 成本由后续各原版 core 实验单独绑定。
- `build_inventory.py` 验证全部 99/56/3,280 覆盖、旧 43 保留、完整字段归组和 14 文件实际包
  对账，输出逐字段、逐方法、函数与源码变更区间。归档和衍生 JSON 的 SHA-256 均在回执。
- 真实 dev.29 TW-8 的平稳 FPS、dev.30 的队列耗尽和 dev.31 的低 FPS/发布饥饿分别记录在
  `runtime/incident-dev31-stutter/live-audit/old-package-receipt.json`、
  `runtime/incident-dev30-contact-stutter/live-pressure-audit/{receipt,fps-receipt}.json`、
  `runtime/incident-dev31-stutter/live-audit/receipt.json`。它们与夹具/消融结果分开解释。

复现清单（仅 Node/Python，原始版本和字段归组不会读取当前优化中的生产源码）：

```powershell
python -B runtime/atomic-ledger-ablation/measurement-inventory/build_inventory.py
```

原版计划重生使用 `generate_plans.js <源码副本目录> <capabilities.json> <输出JSON> dev29|dev30`。
固定源码副本由相应提交 `git archive` 取得；实际包 ZIP 与 source receipt 由 native 实验冻结，
校验任何一个输入不匹配都会失败。`receipt.json` 给出脚本和全部输入的摘要。

<!-- source:end -->

## 重写的依据与边界

已撤回的 dev.31 说明，关闭纯诊断并不足以恢复性能。dev.30 新增的业务辅助观测仍会在
每次进入、退出复制完整 warm scope；字段采集、快照元数据和消费者验证还会随调用次数
一起放大。空 Hook、队列复制、实际字段读取、QuickJS 验证和宿主发布分别测量，不能把
它们合成一个不明来源的“Hook 时间”，也不能用单项提速宣称游戏 FPS 已恢复。

这次重写只为五个已核对机器码的 getter 引入 `receiver_only` 合同：`buff_uid`、
`buff_is_enabled`、`buff_is_finished`、`buff_owner`、`container_owner`。
它们必须满足各自已初始化、实际类槽、需要时的类构造完成、对应 hotfix 为 nil 等前置；
`buff_is_finished` 还必须处于 `executing == 0` 分支，`buff_owner` 的容器与子调用必须一致。
初始化、委托或未闭合分支仍不能获得这个资格。

权威来自固定游戏 PE/metadata 的机器码读写集合，而不是名字像 getter，或某次夹具恰好通过。
[版本与五段代码摘要](../tests/fixtures/atomic/support-receiver-effects.json)进入常规静态测试；
有相同指纹的本地磁盘文件时还逐段验证代码 SHA-256。没有启动、附加或读取游戏进程。
实际客户端指纹与当前支持表不匹配时，原有构建校验继续拒绝实时采集。

原生端只实现“自身观测”的机械合同，不决定哪些游戏方法纯净：新的严格数值 capability
等于 1 时，JS 才把这五个方法交给新合同。旧 DLL 或能力缺失仍生成完整原计划。
新合同有独立事实标志，不伪造 warm scope revision，也不声称拥有 cold、publication 或
parent checkpoint 图；编译器与记录解码器拒绝两种合同的冒充和混合。完整路径继续保留。

接收者、UID、key 指针、实际 getter 输入/返回值、所有权子调用、物理父调用、线程、mode
epoch 和本次现场时钟仍检查；并发、必要字节缺失或所需一致性检查失败会使本次总量未知。
完整父路径仍校验原 key 内容。已经证明不依赖战局全局根或 key 内容的局部 getter，
无需复制它们来证明本次结果；未知 helper 仍保留完整 scope 与原有 ABA 拒绝。
因此，局部 getter 中无关全局根 A→B→A 的可接受性是有读写集合依据的域扩展，
不是声称与旧实现的所有拒绝行为相同。

诊断字段由现有独立开发开关控制。移除业务重复读取不会替诊断开启背书，诊断输出
也不能替代金额证明。下列消融中删除业务字段的对照只用于归因；仅上述有权威依据且
通过正反例验证的重写可进入生产源码。

## 原生机械合同与实际 DLL 验证

`receiver_only` 的原生实现已经通过编译器、完整 `capture_scope_point`、实际 C 入口/退出、
队列和 QuickJS packed replay 专项。`RecordHeader` 使用原有 padding，编译后的大小仍为
312 字节；新事实仅标记本次采用自身采集策略，不赋予共享场景或金额权威。

| 验证层 | 结果与实际覆盖 |
|---|---|
| 纯 C++ compiler/walker/owned view | 24 种非法合同拒绝；自身字段与双侧时钟完整；提供 warm/publication 图时共享读取仍为 0；读取失败和时钟变化保留自身失败状态；默认/full 策略继续捕获 warm 图 |
| 实际 C 入口、队列、真实 QuickJS | 4 条原生记录，其中 2 条 local；26 个原生 flag/claim 混用负例、8 个 JS wire 负例拒绝；自身 body 与双侧 clock 从实际 owned view 读取；拓扑、并发与 mode 事实保留 |
| 重新构建的实际 DLL | 全部 23 个生产源码摘要与当前文件逐项一致；全部 C、C++、MinHook 和 assembly 重新离线构建 |
| 实际 MinHook/assembly 自有进程 | 10 个新建进程全部通过：6 个旧 full 合同场景、4 个 local 场景；覆盖正常、缺字段、可选坏字段、域外过滤，以及原独立采样/read/ACK/quiet stop；失败码均为 0 |

两项专项结果为 `2 passed`，JUnit 与逐项源码绑定位于
`runtime/atomic-ledger-ablation/native/local-scope-junit-v2.xml`、
`native/local-scope-tests-v2/*/receipt.json`。实际 DLL 的 SHA-256 为
`7a52dda89b0e80897acaf3da5148d65670255a22f09ce1c04e5dea44f62d0ddf`；
构建与 10 个进程的完整回执分别为 `native/local-scope-dll/build-receipt.json` 和
`native/local-scope-dll/smoke-receipt.json`。聚合绑定回执为 `native/local-scope-verification.json`。
这些路径均在 `runtime/atomic-ledger-ablation/` 下。

实际 C 专项中的 MinHook/assembly 是 stub；单独的实际 DLL 场景补上了真实 Hook 验证。
这 10 个小场景没有执行全部 56 个业务 helper 的持续关卡负载，也没有启动、附加游戏或
验证 FPS。新 DLL 只是离线构建证据，不是新的发布包。

原生实现与 JS 实现由另一位实现者分别独立审查。原生五文件审查见
`worker/native-policy-independent-review.json`，反向 JS 审查见
`native/js-local-independent-review.json`。后者还在内存副本中反转严格数值 capability
判定，原有完整金额仍为 10，但新增的 local 正例断言失败，确认测试能识别失效的新分支；
没有编辑生产文件。没有加入会拒绝合法派生 Buff 的 exact-class 限制。

## 实际空 Hook 与域外过滤对照

以下使用 dev.29/30/31 实际包中的原 DLL，在新建自有进程内调用同一个原生测试函数。
每项预热 1,000 次、计时 10,000 次，三个轮次交错改变顺序，表中是每次函数调用的中位数。
各项都包含相同的 ctypes 调用和原函数，校验返回值总和；初始化与测后排空在计时区外。

| 实际包 | 已加载 runtime、无 Hook | 空采集 Hook | 域外 support 过滤 |
|---|---:|---:|---:|
| dev.29 | 0.85374 µs | 2.48776 µs | 不支持该合同，不造对照 |
| dev.30 | 0.84515 µs | 2.51215 µs | 1.28285 µs |
| dev.31 | 0.85072 µs | 2.55977 µs | 1.27591 µs |

“空采集”包含真实 MinHook/assembly、进入/退出记账、两个各 312 字节的空字段记录入队，
以及后台无业务回调的 QuickJS replay；它不是纯 assembly 指令计时。域外过滤仍承担
线程身份和祖先检查，但不捕获自身时钟、字段或记录。不能把这个低负载对照当作完整
伤害链成本，也不能由几微秒的差异推断实机 FPS。

最终 24 个测点全部在计时后观测到 `failure_code == 0`、`reserved == processed`，再分别
通过 quiet stop。空采集含预热共 22,000 条记录，另外两类为 0 条。原始逐点数据、进程 PID/
创建时间、DLL/执行 JS 摘要与排空过程在 `native/physical-v2-results.json`；汇总与界限在
`native/physical-summary.json`，驱动为 `native/physical_hooks.py`。

最初的 `physical-results.json` 只验原函数 checksum，缺乏逐点 capture 健康证明，因此不
采用其时间结论。追加健康门后的第一次尝试在 backlog 尚未排空时直接 stop 失败，原日志
保留为 `physical-v2-failed-stop-*`，不把它推断为生产 publication 或 capture 故障。最终运行
在计时区外先观测队列追平，再检查 quiet stop；采用的是这份完整健康回执。上述所有
physical 路径均相对 `runtime/atomic-ledger-ablation/`。

## 完整采集点的分组消融结果

实际 dev.30 原生源码分别编译为同一个实验驱动，用原版生产 builder/finalizer 导出全部
99 个计划；普通 30 字段与 Auto 64 字段 warm 图分别执行。每组保持预算、输入和调用顺序，
运行三轮，每边每轮 8 次，交替正反组序。组内只在实验计划副本上抑制指定字段执行，
保留原字段索引与阶段；**被删除组所承担的业务证明随之丢失**，不是可交付配置。

每边先用严格 reader 检查真实管线请求的全部字节均存在于原始 owned fixture，再用真实
RPM 计时；没有填补丢失字节或将未知改成成功。786 个 authored 进入/退出中，22 个普通
采集点原始字节不足，所有组一致排除，剩余 764 个点全部进入对照。它覆盖 stock 三个
完整案例的可测采集点，不能冒称完整 engine 吞吐；缺失的外层点由业务回放验证单列。
主表为 mixed 单根案例的 333 个可测点，控制组没有字段错误。

| 单独抑制的字段组 | 普通分支耗时变化 | Auto 分支耗时变化 | 丢失的依据 |
|---|---:|---:|---|
| 自身时钟 | −3.1% | −2.3% | 现场时点和成员括号 |
| 深层投影 | −1.1% | −0.9% | 有界容器/元数据树 |
| Hotfix | +1.6% | −0.8% | 原生/委托分支资格 |
| 方法身份 | −3.6% | −2.8% | 泛型、委托与实际方法绑定 |
| 原始字节副本 | −1.8% | +0.8% | Modifier/Snapshot 等独立比对 |
| 接收者 class | −2.2% | +0.8% | 对象 class 开闭稳定 |
| 重入数组 | −19.9% | −12.0% | limits/depth 与实际重入状态 |
| 其他标量/身份字段 | −8.3% | −3.5% | 各方法自己的输入、输出和身份 |
| 新鲜来源引用 | +1.8% | −0.1% | source UID/native 引用绑定 |
| 业务字符串 | −2.5% | −3.8% | 名称/key 等闭合信息 |
| 纯 trace 字段 | −7.4% | −6.0% | 诊断细节，不提供金额权威 |
| warm 图时钟 | −2.8% | −3.9% | 图时点一致性 |
| warm 图身份 | −28.3% | −47.3% | 全局根/模式/战局身份 |
| warm 图 singleton | −4.8% | −5.5% | 实际全局单例/门控 |
| warm 图字符串 | −13.6% | −9.8% | 实际关卡身份文本 |
| 整张 warm 图 | **−50.2%** | **−63.9%** | 上述共享作用域证明全部失去 |

控制组每根累计采集耗时为普通 **13.698 ms**、Auto **19.428 ms**。追加实际私有入队后为
13.780/19.701 ms；消费侧 pop 不计入游戏线程区域。小幅正负变化受三轮噪声影响，不能把
“删字段后略慢”解释成该字段有性能收益。每组原始三轮、次数、字节、元数据和排除项均
保留；关掉 count/guard 还可能连带减少后续投影，因此各项 marginal **不能相加**。

这支持了 dev.31 仍有高额同步采集开销的机制解释：在原 dev.30 固定 mixed 夹具中，单独
抑制 trace 使采集耗时下降 6.0%/7.4%，这不是可相加的成本份额，也不能据此分摊实机 CPU。
较大的边际成本来自大量辅助方法每边重新复制整张 warm 图，以及重入/自身数据。
空 Hook 框架的变化很小，但新增
56 个地址扩大了同步采集、记录复制和消费者验证的次数；业务已经拒绝总量时，原生采集
也不会自动停止这些读取。扩大队列只能延后持续入队快于消费时的耗尽，不能消除这些工作。
dev.31 的 101.54 秒成功样本断档另有严格宿主发布条件无法对齐的问题，不能归因为队列满。

原始结果：`native/group-run-4-dev30-auto.json`、`native/group-run-5-dev30-ordinary.json`；
可比较的汇总与逐组表为 `native/group-summary.json`、`native/group-summary.csv`，均位于
`runtime/atomic-ledger-ablation/`。早期 attempt 1/2 及 attempt 3 的 Auto 分组结果保留但
不采用：独立审查先后发现实验 reader 的区间合并、导出名称别名及 scope 原始 field ID
与编译数组顺序混淆；已修正映射并逐 role 校验、重新执行三轮。attempt 3 的当前源码
capability 0/1 整链对照没有单组 scope 删除，不受该映射问题影响。

## 必要测量重写后的完整业务对账与可测采集成本

下面两列使用相同当前源码、诊断关闭、相同完整 producer 和输入，只改变严格 capability
0/1：0 走旧完整合同；1 对五 getter 使用有依据的局部合同与 typed own 字段。99 个计划
都保留，五 getter 不再采集整张 warm 图以及无关 Buff source/actions/整片 flags/key 正文，
仍捕获接收者 class、UID/key 指针、实际输入/结果和所有前置事实。所有其他 helper 原样。

| mixed 单根的可测采集工作 | 普通：完整→精简 | Auto：完整→精简 |
|---|---:|---:|
| 累计采集耗时，中位数 | 10.363 → **8.892 ms** | 16.055 → **13.157 ms** |
| 耗时下降 | **14.19%** | **18.05%** |
| 真实读取次数 | 21,471 → 17,591 | 32,657 → 25,989 |
| 读取字节 | 219,677 → 185,855 | 498,669 → 395,311 |
| 含头、元数据的记录字节 | 1,310,325 → 1,100,167 | 2,247,317 → 1,803,623 |

主表采用最终逐轮交错的 policy 对照：三轮，每点 16 次，第二轮反转 full/local 执行顺序，
各输入由独立自有进程执行。pure/negative 案例的普通采集耗时下降分别为 16.63%/11.12%，
Auto 为 14.41%/15.02%。原先分块执行三轮的 mixed 观测为 18.17%/22.74%，保留在
`native/group-summary.json`，不混成一次结果。最终交错回执为
`native/paired-policy-receipt.json`，包含全部逐轮值和输入/二进制来源；主表读次数、字节
与原三轮完全相同。时间是本机观测，不是置信区间或实机收益承诺。
capability 两档在各自普通/Auto 三案例的完整业务报告、金额和未知状态逐项一致；当前
mixed 结果为 10，pure 为 40。相同调用序列均为 786 边，可测范围均为上述同一 764 边。
逐字段静态声明只从 2,765 减到 2,759：新增前置字段抵消了部分自身字段缩减，而且每边
附加的 warm 图本来不计入静态声明。这也是不能用字段净数估算性能的直接例子。

这是有效的离线节省，**尚未证明严重掉帧已经解决**。剩余 51 个 helper 继续有完整作用域，
单根采集仍以毫秒计；host 发布饥饿也未因这次改写自动修复。本轮不生成新的 dev 实机包，
不要求用户重复战斗，dev.30/dev.31 的实机失败状态保持。后续性能收束应继续依据实际
方法读写集合与整链成本验证，实机恢复需要最终候选的独立证据。


<!-- actual-quickjs-root-results:start -->
## 实际 QuickJS 完整 producer 对照及边界

本轮在真实 QuickJS 2025-09-13 中执行现成 stock producer 的 pure、mixed 完整业务链，比较 capability 0（完整 scope）和 1（5 个 getter 的 receiver-only scope），diagnostics 均为 false。共执行 16 个 root：4 个原 owned 兼容 reader 功能控制，另每组 3 轮、共 12 个 support native-view root。后者的 support 回调使用生产 C++ `OwnedReplayView`、sealed provider 和真实 typed graph packet；普通回调仍使用 fixture 的 owned 兼容 reader，pure 每 root 为 238 个真实 support 回调加 50 个普通兼容回调，mixed 为 288 加 52。不能把普通兼容 reader 的时间当成生产 native ordinary 回调成本。

16 个 root 的完整 events、total capture、replay complete/late-live/owned/projection 健康均与最终 Node 四 case 基线逐项一致；pure 盾额 40、mixed 盾额 10，均 verified。所有真实 native bind/end 平衡、native_errors=0。capability 1 的 local 回调为 pure 60、mixed 82 次，其自身 graph-format-1 调用、scope 字段、trace 字段均为 0；其余完整 scope 继续执行。真实 graph-format-1/format-2-recognition 调用各自为 pure 238→178、mixed 288→206，没有把 native typed 路径降成不执行。两份仅修改 runtime bundle 的负向副本也被门禁杀死：删除真实 scope clock 字节产生 native structural failure 9，绕开 native_view 则不能满足 typed graph 实际调用必须大于 0。没有修改生产文件或既有 fixture 来通过这些负向检查。

以下单位均为每个完整 root 的毫秒，为三轮中位数。只计实际 `hook.call`；fixture 初始化、VM 属性同步、capture/JSON、contract compile、native bind/end 均在计时之外。native bind/setup 另有计数，不把它混入生产 worker 时间；测试 shim、计时器和计数包装也不等同于 DLL 的完整执行环境。

| 范围 | pure cap0→cap1 | mixed cap0→cap1 |
|---|---:|---:|
| 完整回调集合（support native + ordinary compat） | 78.332→76.527（-2.30%） | 89.618→84.172（-6.08%） |
| 仅真实 support native 回调 | 33.085→30.705（-7.19%） | 39.575→35.259（-10.91%） |
| 5 个 getter 的回调小计 | 8.067→5.499（-31.83%） | 11.081→7.317（-33.97%） |
| 普通兼容回调 | 45.247→45.627 | 49.839→48.913 |

整体幅度只有 2–6% 有本次拆分数据支持：优化直接覆盖的只是 5 个 getter，cap1 后仍保留 pure 178、mixed 206 次完整 typed scope 验证，普通兼容回调也仍计入完整回调集合。不能把 getter 局部约 32–34% 推成整链提升。为避免中位数不可直接相加产生误解，另保留逐轮分解；三轮均值的 support 减少量 pure 2.502ms、mixed 3.824ms，普通兼容部分分别变化 +0.453ms、-0.682ms，完整集合分别减少 2.049ms、4.506ms。这里普通部分的变化只描述这份有限 harness，未证明生产普通回调的成本或收益。

这组结果没有覆盖原游戏函数执行、采集 hook/guard/read、queue、完整引擎调度、IPC、战绩读取/导出、UI 或实机 FPS，不能称作全链吞吐或流畅性验收。56 个 support method 的逐名/role/group 回调统计（包括本场景零调用项）已经完整保留，且按 method 求和严格等于直接采集的 support clock；没有用几个热点替代全量清单。

证据位于 `runtime/atomic-ledger-ablation/quickjs/`：`full-chain.stdout.json` 是 16-root 原始完整报告，`full-chain-receipt.json` 保存逐 root 计时、Node 完整业务对账、20 个 bundle 来源 SHA 与构建收据绑定，`build-command.json` 保存 compiler、53 项原生/QuickJS 源、头文件和实际链接对象 SHA 及构建前后不变检查；`support-role-timing.json` 为 56 method×2 场景的完整细分，`timing-decomposition.json` 为逐轮加法分解，`negative-receipt.json` 保存两份负向副本及正式 bundle 按 SHA 恢复的证据。最终生产 JS 为 runtime `603d40584073ed82a8a09f83d7d67712b3c1437a1bcabce11495f434b5908de8`、adapter `01ea0f62cf3ee2139f275f028705487f48a379d5f541070da9b78ae65ce7294c`。所有来源在运行前后均未变化。

若迁入测试，适合把这份有限 harness 收缩成实际 QuickJS 的 pure/mixed×cap0/1 功能门禁：完整事件/金额/健康等于 Node、真实 typed graph 调用大于 0、local 自身 scope/typed graph 为 0，并保留两项失败注入。三轮毫秒数应作为显式性能实验保留，不直接写成依赖机器状态的常规 CI 阈值；也不扩展成通用 Node 模拟器。这组 QJS 实验未修改其已有 producer fixture，runtime 实验代码未打入正式包。
<!-- actual-quickjs-root-results:end -->

## 变更控制与回归

本次扩展现有 `support_observer` 采集合同，没有新增业务归约层。C++ 只负责采集策略、
现场字节和不混用共享事实；五个方法的版本、读写集合、资格与金额判断仍由 JS 持有。
Python 账本、战绩和 WPF 未改。相关不变量与可执行检查如下。

| 不变量 | 强制检查 |
|---|---|
| 游戏指纹、方法与实际读集有来源 | `test_support_local_scope.py` 的 descriptor/metadata/host 指纹一致、可选实际 PE 逐段 SHA 校验；effect fixture 不给未知方法资格 |
| 自身合同不能冒充共享作用域 | `test_native_support_local_scope.py` 的 compiler、原生 header 和 packed wire 混用负例 |
| 时点、身份、拓扑、并发与金额失败保持未知 | `test_support_local_scope.py` 的 clock/UID/key 指针/class/container/parent/mode/hotfix/init/return 负例，未闭合 helper 的 ABA 仍拒绝 |
| 继承的 base getter 域与旧 DLL 兼容 | capability 0/缺失/非法值完整报告一致；派生 Buff 正例和完整父调用区间对照 |
| 诊断不影响正式金额，回放不补读 live | 诊断 on/off、两个 poison-live 正例、原诊断隔离门，以及实际 QuickJS 完整业务对账 |
| 原生 ABI、来源及采集/read/ACK/退出 | 312B 编译断言、23 源新 DLL、10 个自有进程和旧 full 合同回归 |

唯一新增的语义是已有 observer 的 `receiver_only` 策略：具体压力是无关全局图被逐 getter
反复复制；独立变化轴是“某方法的已证效果是否需要共享图”；原 full 合同继续拥有未闭合
方法。若将游戏 RVA/效果判断塞入 C++ 通用 walker，会混淆事实采集与金额权威，因此
语义表留在 JS，原生只验证机械形状。后端能力未支持新策略时继续 full；必要事实失败则
本根未知，不借诊断、缓存或邻接根补证。这些是既有所有权内的有界扩展，没有另建治理体系。

广范围回归覆盖 **3,169 个唯一用例**：完整执行保留 3,167 通过及 2 个失败，生产和其他测试
源码在该次运行前后未变。两项失败都在旧测试截取 builder 后缺少既有
`nativeSourceReferenceMetadata` 绑定；用原 `f29921b` 的 adapter 与原测试亦复现同一错误。
仅在这两个独立测试 context 中初始化该可选绑定为 null，未删除或放宽断言；对应文件的
13 项复测全部通过。此为合成通过覆盖，**没有声称修正测试后又完整重跑一次全部用例**。
完整 JUnit/失败、基线复现、修复复测、全部源摘要及两处变动核对见
`runtime/atomic-ledger-ablation/verification/final-regression-receipt.json`。

最终源码重新生成四份普通/Auto×full/local 的采集输入，逐字节等于被计时的输入，回执为
`native/final-export-reproduction.json`。诊断开关/包边界、账本与战绩相关门以及
`test_no_legacy_tk.py` 包含在上述回归内。没有执行本机交互 WPF 验收或新的游戏战斗。
