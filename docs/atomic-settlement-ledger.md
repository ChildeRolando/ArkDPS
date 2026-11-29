# 原子结算账本（调用栈归属 + 真实掉血分账）

状态：影子模式已落地（rc.54 之后）。账本在每个根事务内维护并自检；新证据
`atomic_settlement` 默认不进入线上 wire，需 `arkdpsAtomicLedgerWire=true`
才由读取路径附加，供实机影子对账后再切换主路径。

## 背景

父级 `ApplyModifier` 退出时用"总差值减子帧"反推父的真实伤害，在玛恩纳三技能
与六卡西米尔这类真伤插队、子先打死目标、三层嵌套、同次 `ApplyModifier` 内
MaxHP 重设或跨目标溅射时，会退化成按致死顺序枚举的拓扑白名单
（`verifiedInterleavedParent`、`children_before_parent`、`!steps.some(step=>step.tree)`
等）。任何未覆盖的排列同时改变归属与有效性。

本方案把两件事拆开记账：

- **归属（调用栈）**：`Entity.ApplyModifier` 的进入/退出只声明"这一帧作用于
  哪个目标"，形成有界调用栈与父帧引用。
- **真实掉血（原子流水）**：底层 HP/护盾写入钩子（`Entity.SetHpInternal`、
  `SetHpInternalDirectly`、`Entity.OnAttributeDirty`、`BlockDamage._AssignDynamicVar`）
  在每笔真实 `delta` 发生时，直接把该增量记到当前线程栈上"最近一个目标匹配
  的活跃帧"。

根帧退出（线程栈 1→0）时，对该根事务触及的每个目标做唯一守恒校验：

```
observed_hp_drop     = hp_before - hp_after
accounted_hp_drop    = Σ扣血 - Σ治疗 - ΣMaxHP重设
observed_shield_drop = shield_before - shield_after
accounted_shield_drop= Σ扣盾 - Σ得盾
```

守恒即核实，与死亡顺序、树深、是否穿插 MaxHP 重设/护盾完全无关。

## 实现位置

所有业务实现都在注入游戏的共享运行时 `event_probe_runtime.js`（Python 与原生
宿主按固定边界组装 store/context/adapter/runtime）。`native_pc/native_event_runtime/engine.cpp`
是 QuickJS 传输/回放宿主，按 [敌方 HP 轻量采集合同](native-hp-lightweight-contract.md)
不承载 HP 语义；本轮不改 C++。

- 帧：`atomicFrameEnter/atomicFrameExit`——只压栈/弹栈，容纳每帧 `effective_hp_loss`、
  `effective_shield_loss`、`effective_hp_heal`、`nominal_amount`、起止零血标记。
- 原子记账：`atomicHpWrite`、`atomicShieldWrite`、`atomicMaxHpRebase`——由既有 HP
  setter / 盾回调 / 属性重设钩子驱动；每笔 `delta` O(1) 归账，未归属的真实扣血
  也进入目标总账，保证守恒式覆盖全部真实流水。
- 根事务：`atomicTransactions`（按结算域 + 线程键控，容量 8；栈 32、帧 64、目标 16），
  超限严格置 `overflowed` 并整笔拒绝，从不静默截断。
- 守恒：`atomicCloseTransaction` 逐目标计算并写 `verified`；证书随帧挂到对应
  `scope.atomicCertificate`，并在其结算事件已发布时登记到按序列号的旁路表。

## 硬约束（沿用 [PR #75] 红线与轻量合同）

- 游戏回调内只做有界结构写入：定长数组/小 Map，不为延迟对象分配，不晚读已借出的
  `Modifier&`、目标指针。HP 端点全部来自 setter 钩子，不在退出时再读一次现场
  （性能门禁 `native_pc_autochess_performance_fixture` 的读预算保持 1740）。
- 非当前线程修改目标时时标 `crossThreadDirty`；未观测数值的护盾变动标
  `hasUnclockedShield`；二者都使该目标拒绝守恒，绝不猜测。

## 影子模式与切换

- 默认 `arkdpsAtomicLedgerWire=false`：账本照常运行并计入 `eventQuality()` 的
  `atomic_ledger_*` 计数，但 wire 事件与金哈希不变，现有审计器零影响。
- 开关判定统一在 `native_pc.internal_entry.atomic_ledger_wire(root)`：便携包
  `metadata/release.json` 声明 `atomic_ledger_wire: true` 即开启（测试包由
  `tools/package_windows.py --atomic-ledger-wire` 写入该键与 README 说明），
  源码目录则退回环境变量 `ARKDPS_ATOMIC_LEDGER_WIRE=1`。ArkPie（`native_hook_source`）、
  PC Frida 与 MuMu（`event_observer`）三条注入点读同一判定。
- 打开后读取路径用 `atomicDecorateEvent` 附加 `atomic_settlement`（顶层与
  `proof` 各一份），不改 `amount`、`hp_*`、`real_delta` 或事件顺序。
- 开启且调试模式打开时，`desktop_bridge` 把每个 `drain` 批次的 `damage_settlement`
  归约为扁平记录（`_per_hit_journal`）写入采集 journal：只保留结算事实与脱敏后的
  证书（`_sanitize_atomic_certificate`，丢弃未列字段如裸指针），单次运行上限
  20000 条，其余批次不再落盘但统计照常。
- Python 侧唯一入境点是 `event_probe.event_processing_payload` →
  `validated_atomic_settlement`：严格校验证书形状、类型与守恒，任何不合格即丢弃，
  以扁平字段 `atomic_settlement` 传给消费者；`amount` 永不由证书改写。

## 验收

`tests/event_probe_atomic_ledger_fixture.js` 让每一次 HP 变动都走真实 setter，
覆盖方案第四阶段四类高危组合：

| 用例 | 断言 |
| --- | --- |
| 子先死、父全溢出 | 子帧各 1、父帧 0，全部 `verified`，父帧 `effective_hp_loss=0` 合法 |
| 父先扣一段、子插队、父末段致死 | 根帧 172、子帧 600，各自独立入账 |
| 三层树形嵌套 | 叶 3 / 中 4 / 父 10，互不合并 |
| 同 `ApplyModifier` 内 MaxHP 重设 | `total_maxhp_rebase=-50` 抵消重设；帧只记真实 30 |
| 跨目标溅射 | 只记命中目标 30，另一目标不进该帧账本 |

`tests/test_event_probe_atomic_ledger.py`（JS 产出）与
`tests/test_atomic_settlement_payload.py`（Python 校验）覆盖上述断言与负例
（未守恒、溢出、未知字段、错误类型一律丢弃）。

## 未完成

- 尚未在实机（玛恩纳三技能 + 六卡西米尔守擂）开启 `arkdpsAtomicLedgerWire`
  做旧/新影子对账。切换主路径（方案第三阶段彻底删除 `verifiedInterleavedParent`
  等拓扑代码，改由原子证书单写 `effective_damage`）须先完成该实机零误记证明。
- 底层写入点覆盖度以守恒残差为准：若某些机制绕过已挂钩的写入点，差分
  `observed_hp_drop - accounted_hp_drop` 会精确定位，而不是靠致死顺序打补丁。
