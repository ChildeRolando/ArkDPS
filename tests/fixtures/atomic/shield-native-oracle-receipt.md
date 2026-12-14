# Independent native oracle receipt

Status: **Frozen bounded-domain verification passed: 592 matrix tests and 14 independent source-review tests, 2026-12-04.** The earlier91/492 green results remain historical; their stronger native-input claim was withdrawn and is not used as final evidence. No live acceptance, PE execution or complete Unity simulation is claimed.

Independent reviewer: `native_branch_oracle`. Starting worktree HEAD: `7d420631e20c13cf2dd655c09633ab83046fe7e8`. Producer and adapter changes were written by other agents. This review did not edit the production JS/adapter or the old business fixtures.

## Evidence and independence

- PE SHA256: `814b3bc4344cc46df5d1e0b5817acb41510f46d22e611c509688e9829e660c81`.
- Metadata SHA256: `b441c2bcee7b8fd309894239156ebff019d36cf76180901f45a8a231e99b0084`.
- `shield-native-branch-provenance.json`: exact native FP primitive bytes, constants and original audit hashes. Recheck with `runtime/atomic-ledger-native-branch-oracle/prove-primitives.py`.
- `shield-native-chain-byte-proof.json`: 27 complete native method byte hashes, 21 checked call sites, enum hash identity and the complete nonzero event reentry limit table. Recheck with `runtime/atomic-ledger-native-branch-oracle/prove-chain.py`.
- `shield-native-chain-metadata.json`: class fields and methods resolved directly from the pinned disk metadata/PE. Recheck with `runtime/atomic-ledger-native-branch-oracle/build-chain-metadata.py`.
- `tests/shield_native_branch_oracle.js` imports only the independent primitive provenance. It does not import producer code, producer specifications or successful certificates. It rejects authored absorbed/predicate results.
- `tests/event_probe_shield_native_chain_fixture.js` reuses generic owned-memory/setup machinery, replaces its metadata and entire business body, and invokes the actual registered producer callbacks. Missing hooks are reported, never synthesized. Expected amounts come from native numeric inputs. The producer still chooses readiness, admission and certificates.
- `tests/test_shield_native_chain.py` independently asserts emitted certificates and actual reader, Stats, skill, terminal ACK, history and replay results. Shared helpers only drive those real services. Producer-author tests are not counted as independent review.

## Findings corrected during this review

1. Assign gets the opening by-value Modifier. Block adds absorbed damage to its separate local afterward and writes the ActionSnapshot last. Pure `40/50` absorbs40; mixed `40/10` absorbs10 and leaves30. Negative-debit `40/10` stores dynamic `-30`, rather than an authored predicate result.
2. Cancel first queries cancellation while local delta1/cancel0, then writes delta0/reason3 or4. The first Block cancellation query also occurs before Assign.
3. Event54 local refs, each Context guard, every TakeSnapshot result, the distinct ActionUtil snapshot, Core return and caller return are independent holders. Other Buffs are not the active OnTakeDamage Buff.
4. Each Container pushes one guard outside its entire enumeration, replaces its Modifier for each subscriber, disposes once after the enumeration and then checks finished Buffs.
5. Empty event54 arrays skip RunActions; empty event1 arrays still run it. FinishBuff.Execute calls MarkFinish, not OnFinish inline. Finish1 is delayed through `_CheckFinishedBuffs → _FinishAndRemoveBuff → _FinishBuff`, after Container guard disposal. Its Context is independently supplied; it is not guessed from the outer damage Snapshot.
6. An adversarial Finish1 before Container disposal originally still obtained total10. The new independent test caught this; the producer now requires its own removal/finish chain and disposed Container lease. The failing test was retained until repaired.
7. Enemy has its own TryIgnoreEffect implementation `af06c0`, slot108 and hotfix `+698`. It must not be assigned Unit's `b4a040` virtual pointer to obtain a passing test. Both paths call getter slot162 and animator slot40. Incidental effect getters are distinct from the genuine Unit damage tail.
8. EmptyAnimator.TryIgnoreEffect is `625d20`, slot40, with its own whitelist/three relevant hotfix gates. UnitAnimator's base implementation is `6968c0`. The declared EmptyAnimator whitelist is null; non-null whitelist behavior is outside this fixture's positive domain.
9. Core's final argument is the event hash index, equal to the event number on pinned helper `479dcd0`. Draft index0 was corrected to10/54/1. Buff's cctor enables its event reentry guard. The fixture now seeds the real default, complete limit table, per-Buff byte depth array and native increment/decrement order. Events10 and54 have limit2; events1 and111 have zero limits. The corrected matrix was rerun.
10. Core helper `706ba0` is `set_tile`, reached through owner alive slot40 and rootTile slot52. It is not set_mainTarget. The declared Enemy root tile and external mainTarget are null independently.
11. FP.FromFloat performs a single-precision multiplication then truncates; FP.AsFloat rounds int64 to float before a separate multiplication. A real int64 double-rounding counterexample is tested. IsZero and LE use strict epsilon42950. Abs(MIN64) uses the native static value MAX64-1, as proven by the wrapper/raw/static-constant byte chain.
12. Fixed-value capture originally stopped at a preceding dynamic key, omitting a later value key. The independent owned fixed test exposed the missing captured read; the capture plan was repaired without reordering valid inputs to hide it.
13. Generic scalar stand-in cells incorrectly serialized unaligned packed Bool regions and odd byte lengths. The new fixture retains explicit byte writes for the nine-byte Buff flag region and two Finish flags. This mechanical repair does not supply callback results or authority.
14. Modifier.ignore_for_sp is a true Bool input and raw+38 is preserved. The stock SpController.OnTakeDamage body only reads it and does not write extra+50. The true-input control is accepted. This does **not** establish that Morphs caused the earlier 28 live observations; that remains a separate live hypothesis.

## Executed matrix

Command: `python -m pytest tests/test_shield_native_branch_oracle.py tests/test_shield_native_chain.py -q --tb=short`

Historical result before the later Core/domain audit: **91 passed in18.08s**. This was33 numeric tests and58 callback/business tests. It is not final acceptance of the subsequently corrected candidate. No game was attached and no package was built or distributed by this reviewer.

| Area | Independently asserted cases |
|---|---|
| Positive amounts | pure40/50→40 shield/0 HP; mixed40/10→10/30; negative-debit→10/30 with dynamic-30; zero resource→0/40; fixed value→10/30; ignore_for_sp=true; filtered and ignore-cancel exact no-ops; reason4 |
| Copies/events | nonempty54 predicate, empty54, nested cancelled Block54; delayed1 with external extra0 and extra7;100/(10,20)→30/70;100/(10,90,50)→100/0 and final early-false Block; other Buff54 holders and one Container dispose |
| Business chain | pure, mixed, zero-resource, multilayer, depleted-then-false: reader→Stats→skill exactly once→terminal ACK→history persistence→raw observation replay |
| Producer faults | missing TakeSnapshot hook/owned Snapshot; changed Context copy/ref writeback; early Finish1; wrong incidental-getter parent; wrong target slot108/animator slot40; inner Modifier, RunActions, Enemy and animator hotfixes; transient fresh source/target UID drift |
| Consumer faults | amount, one raw bit, source identity, layer identity, missing atomic close with contiguous transport sequence; all rejected before money, skill state or ACK prefix mutation |
| Declared unknown native inputs | no-resource mode; negative resource; locked value; inherited entry extra. No total certificate is admitted from their endpoints |

All normal owned callbacks in this matrix had no late live reads, no owned-read failures and no projection failures. The missing-owned-Snapshot case explicitly removes its evidence and verifies refusal; it is not counted as a normal available capture.

For the transient fresh-UID faults, independent HP30 and refusal of total are asserted. The shield-incoming identity receipt is broken, so these tests do not pretend to establish a replacement nominal40 certificate. Other producer faults retain nominal40/skill40. Whether the earlier formula can provide an independent replacement across that identity discontinuity is not proved by this receipt.

## Branch boundaries and remaining limits

The following later independent audit invalidated the stronger interpretation of the earlier91/492 passing results. It is not a production regression or permission to request another game run:

- The old fixture left Buff.enabled(+1fe)=0, so real Container dispatch would have skipped it. It also left Buff.source cachedUID(+20)=0 while forcing actor into Snapshot.source, and omitted Entity+38 StateMachine. Those were unreachable declared inputs. The fixture now supplies enabled/requested/wasEnabled1, cachedUID10 matching a live actor with nonzero Unity cachedPtr, a standard-int StateMachine Dictionary input, and the actual getters and Context setters. Snapshot.source comes from the Context source value.
- Independent Core/RunActions inventory exposed21 ordinary helper nil slots and exact target alive/rootTile virtual calls. The original tests did not reject every transitive alternative body. `runtime/atomic-ledger-native-branch-oracle/core-closure/finite-closure.json` and `.md` retain that discovery and all explicit unknown boundaries.
- Project DoubleBufferedList is not a CLR primitive. Real code-registration/MethodSpec mappings independently establish closed nil slots40/50/60/68, iterator virtual slots4/5/6, its Dispose delegate and underlying standard List domain. The fixture now schedules the actual pre-copy enum calls, physical value ObjectPtr entries, nested loop count and iterator pool reuse. See `core-closure/enumerator-contract.json`.
- Correctly active Buffs make MarkFinish execute a previously omitted mandatory pre-copy disable path: inline set_isEnabled1b0 → Update708 → OnDisable308 → empty attribute removal and RunActions25 → forceFinished1fa → ClearDerived748. Empty event25 returns its distinct Snapshot without writing the original damage ref. The corrected schedule is10/25/1. The initial rejection was repaired; new mixed controls exercise that schedule. This does not retroactively validate the old unreachable fixtures.
- The post-copy Finish tail is now supplied nonNULL Attributes/empty HashSet, EventPool and listener collections, and a valid next-frame recycle bucket/equality delegate. Their source-backed signatures permit only a conditional owned no-alias opaque feedback boundary after the actual local Container disposal and completed copyback. They are not claimed stock-pure, do not authorize additional shield, and do not erase any observed later raw-holder write. Nested event54 feedback can have a live ancestor Container; the local and ancestor leases must be distinguished explicitly.
- A stale ObjectPtr representation (cache10, live reused actorUID11) is accepted by the native target-damage path while Modifier.get_source returnsNULL. The preserved pre-fix counterexample exposed fresh-character misattribution in the base collector. It is not evidence that such a transition occurred in a live game. Independent post-fix consumer/stop-journal tests forbid character cash and fake top-level commits while retaining the actual100→70/30 HP endpoints as raw diagnostics. Known-root/unknown-child writes retain an unverified/unattributed target audit. The final14-test source-bound run passed after the State/witness changes; its current inputs were rechecked individually.

Historical green numbers do not justify another game run. The final source-bound result below was obtained after the producer and this finite-domain fixture were frozen. Native plan compilation, actual DLL mechanics and private-package verification retain their separate gates; this matrix does not replace them.

- All listed native early-false numeric conditions are exercised by the numeric oracle: cancelled/zero/epsilon, damage0/4, nonzero targetType, damage mask, apply-way mask and ignored cancellation reason. Physical positive-root business coverage includes the filter and ignore-cancel paths. Damage/target types outside the admitted root domain are not relabelled positive totals merely because their Block action is an exact no-op.
- Dynamic precedence, fixed resource, zero/missing resource, absorbed/full-input debit, pure/mixed remainder, reason3/4, locked raw value, negative resource, no resource, FP boundary/overflow and null/hotfix refusal have separate model checks. Overflow retains native wrapped bits and is outside positive monetary authority.
- Cancel-refused is a native branch but is unreachable from this declared immutable stock input domain: initial cancellation and the same ignore mask are checked before any intervening stock write to those fields. Alternate/concurrent mutations are unknown, rather than a fabricated reachable positive test.
- Null receiver/exception paths have no fabricated normal endpoint. Alternate hotfix bodies, foreign virtual implementations, foreign event actions, non-null effect sources, non-null animator whitelists and arbitrary CreateBuff/skill/projectile behavior are not simulated here. The adversarial observer tests show refusal, not execution of those alternate bodies.
- Reentry-limit blocking/logging is not covered as a positive chain. Declared event depths remain below native limits. Unrestricted Unity object lifetime, native memory races, game-specific ability definitions and hook performance require separate evidence.
- Full real engine/TLS/ring/DLL capture, large AOE and live game acceptance belong to separate owners/checks. This receipt does not infer them from Node owned-memory callback tests.
- The legacy synthetic amount/order fixture families remain separate compatibility/audit artifacts. Their migrated consumer-wire contracts are explicitly labelled; their prior passing results are not native positive coverage.

## Later scalar-boundary and persistent-evidence review

The one-key StateMachine Dictionary restriction was an explicit initial input domain, not adequate coverage of ordinary multi-state enemies. Independent pinned `get_isRunning → ContainsKey → FindEntry` auditing now proves a narrower no-alias scalar observation boundary. These methods receive only the StateMachine/dictionary and an Int32 key; standard comparison never loads the IStateNode value or the current Modifier/Context/Snapshot. The admitted implementation requires dictionary.comparer NULL, an already initialized actual default comparer with exact code/name/argc/owner/Int32 primitive MethodInfo identities, unchanged entry/leave identities, and the actual observed bool. Custom comparers, derived implementations and a NULL default cache remain unknown. GenericEqualityComparer is **not sealed** in this metadata; exact operation identity is required.

The independent State suite passes18 tests: four actual reader/Stats/skill/ACK controls with1,257,600 colliding and2000 states, thirteen effective refusal cases, and one deliberate missing-RGCTX capture. The latter retains explicit `support.state_default` capture failures while ordinary HP30/nominal40/skill40/ACK survive and shield total is withheld; it is not counted as normal complete capture. No dictionary-size limit or JavaScript bucket traversal is part of production monetary authority. The fixture's standard collection traversal supplies a reachable input result; the oracle's expected money remains independently40 nominal/30 HP/10 shield. The first test attempt's three failures were an incorrect test assertion comparing an authority label to an amount; its log is preserved.

`shield-native-copy-witness-layout.json` freezes the disk-derived0x98 Modifier/0x100 Snapshot and reference-object0x38 Block prefix for CI without a game installation. Pointer lanes, UID scalars, nested AttackInfo and padding cover every byte exactly once; four persistent tests check coverage, boxed-to-raw offsets and the reference-object monitor header at+8. The closure gate contract also lives in the existing frozen chain metadata, so CI does not import ignored runtime audit JSON.

Five raw-lane tests now exercise a valid control and four actual owned faults: Modifier.originValue, Snapshot.atkScale, Snapshot.ability and Block.monitor. The faulty business calls finish without late/owned-read/projection failures, retain HP30/nominal40/skill40 and final ACK, and refuse total. Their complete normalized copies survive real Probe.stop→Session.close→journal file readback. Scalar faults are localized by raw bytes; reference faults are localized by root-alias differences while every pointer lane is zeroed. Native quiet is a bounded transport reply in these tests, not a claim that the DLL was shut down here.

## Final frozen-source result

The accepted matrix is33 numeric,62 chain,73 finite-closure,18 State,4 layout and5 raw-lane tests, plus172 integration and225 array contracts: **592 passed in212.27s**. The integration/array groups contain both genuine native controls and separately marked consumer-wire overlays; their total count is not a count of native positive chains. The source review independently passed **14 tests in4.04s**.

- Runtime SHA256: `4b356b3c78b80bd1ef2b1d2c0ac78111b1ad73ba3d2f370133a193e25daf69e4`.
- Adapter SHA256: `1a4e02221d896394ef60f62fd4bde7be9b66c74e51ac990f514b8b3110b8896f`.
- Matrix: `runtime/atomic-ledger-native-branch-oracle/source-bound-matrix-attempt-4.json`, SHA256 `c0971900b2a73b99537b1e75634e7c8147c7181f3a26f3876cf2973e0e43ee03`;134 source/data inputs unchanged during execution and revalidated afterward. Their exact bytes are preserved in `source-bound-matrix-attempt-4-sources/`.
- Source review: `runtime/atomic-ledger-native-branch-oracle/stale-source-after-fix-attempt-4.json`, SHA256 `40e5840f108ae9dee60297bac4d1812d1e434f9784c69499049028965273e338`;124 inputs unchanged and revalidated afterward.
- Combined current-input verification: `runtime/atomic-ledger-native-branch-oracle/final-independent-verification.json`, SHA256 `6dede7c092680c4b90cba694fa85a101a523e6f38fc22ef53818a9dee9b30a13`.

Attempt3 also passed592 tests on an earlier frozen JS candidate. It is preserved as intermediate evidence only: the real native compiler later rejected that candidate's oversized projection node. The final adapter splits the projection into legal spans; its independent callbacks are tested here, and its real compiler/DLL acceptance belongs to the separate mechanical receipt. Attempts1/2 remain the original492-test runs with source drift and are not final evidence.
