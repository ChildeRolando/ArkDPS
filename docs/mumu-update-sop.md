# 明日方舟客户端更新适配流程

MuMu 和 PC 的例行更新以构建指纹、采集布局证据和离线回归为验收依据。已验证的构建继续使用现有配置。下面的检查产出可审阅候选；实际发布仍须独立回执。实机对局用于按需验证运行期行为。

## 1. 识别实际构建

MuMu 从仓库根目录运行 `python tools/check_mumu_update.py`。工具查询鹰角官服 Android 下载入口，读取 APK 中的 ARM64 `libil2cpp.so` 和 `global-metadata.dat`，以两个 SHA-256 匹配 [Android 构建配置](../vendor/ark-source/tools/enemy_health/android_runtime_build.py)。

| 退出码 | 结果 | 后续步骤 |
| --- | --- | --- |
| 0 | `known_layout` | 现有配置适用，保存检查回执。 |
| 1 | `layout_review_needed` | 以两个指纹去重，启动构建对比。 |
| 2 | `download_error` | 记录下载或校验错误，稍后重试。 |

维护者可先用 `--release-only` 查看下载地址、APK 长度和服务端返回的标识，再计算布局指纹；这个元信息检查不能替代独立素材检查。本流程不增加定时服务。这个入口覆盖官服 Android，渠道服按各自的分发包取证。

PC 按渠道记录启动器更新后的安装文件。用 [PC 构建校验](../native_pc/probe_native_pc.py) 的 `verify_build` 核对 `Arknights.exe`、`GameAssembly.dll` 和 `global-metadata.dat` 的 SHA-256，可在游戏关闭时进行。三项都必须匹配同一构建。显示版本号用于记录测试覆盖，采集准入以文件指纹为准。

## 2. 核对布局变化

在隔离候选提交中更新构建配置，保留来源、文件摘要、可取得的运行库 Build ID 和每项布局的验证依据。逐项核对战局入口、固定时钟、累计伤疗、编队归属、敌情及观察者使用的字段和方法签名。MuMu 使用 [Android 布局生成入口](../vendor/ark-source/tools/enemy_health/update_from_unpack.py) 对比布局产物。PC 核对 [累计快照布局](../native_pc/pc_runtime_layout.py) 以及 ArkPie 和 Frida 的事件探针。磁盘产物无法确认的项目记录为待核对。

只有通过校验的功能才启用。累计快照校验通过后，观察者失败可以退回累计伤害和治疗。未知布局或身份校验失败时停止实时读取，历史战绩可继续使用。构建登记、条件回归和诊断应在同一候选中更新。

### 生成展示素材候选

素材更新与布局核对独立取证。由维护流程调用 `game_assets_update.update_game_assets(target, sources, candidate_dir, *, expected=None, previous_root=None, revisions=None)`，并根据回执决定后续步骤。命令行使用同一接口。

```powershell
python tools/update_game_assets.py .\asset-request.json .\runtime\asset-candidate
```

请求中的 `target.version` 为目标游戏更新身份，可附带渠道和构建身份。以下示例锁定一份既有角色表，适合验证角色提取和回退。

```json
{
  "target": {"version": "locked-source-check", "channel": "CN"},
  "previous_root": ".",
  "sources": [{
    "name": "cn-characters",
    "kind": "characters",
    "provider": "Kengxxiao/ArknightsGameData",
    "revision": "6f63c14e27b847ef74b53b00fe51fc322b3cd7ff",
    "path": "zh_CN/gamedata/excel/character_table.json",
    "sha256": "eb6fff6fb3ce605bd60db2206a644625a3d145b4c46fa126f218cd51df4f1f1d",
    "rights": "Hypergryph / 上海鹰角网络科技有限公司"
  }]
}
```

- `sources` 为逐文件锁定清单。名称在同一请求中唯一，`priority` 默认为 `0`，数值较高的有效来源优先。同优先级的不同值需要审核或回退。下载使用既有上游的完整提交与源路径。提供 `local_path` 可离线复用同一摘要的文件或使用另有锁定来源的本地表。CLI 的输入文件路径及 `previous_root` 相对于请求文件。
- `characters` 按原生 ID 从角色表提取干员、召唤物、装置及表中实际存在的 NPC。`enemies` 读取图鉴的 `enemyData` 并提取展示字段。`units` 接受指定 `category` 的已锁定原生 ID 到名称或展示字段对象的映射，可用于地图 NPC 等补充表。`portrait` 每项锁定一个 PNG，同时填写 `category` 和 `id`。关卡输入使用 `stages`、`roguelike` 和 `zones`。已知难度变体与展示字段相同的同关卡条目可作为别名。同优先级、同原生关卡、类型、短码和区域一致的记录中，缺名称可由唯一的非空名称补全，保留各输入来源；不同非空名称仍为冲突。先识别难度变体，再补全普通关卡，不将变体专用名称填入普通关卡。
- 仅更新干员名称时，分别锁定同一版本的 `character_table.json` 和 `char_patch_table.json`，两项均使用 `kind: "operator_names"`。入口读取主表及 `patchChars` 中的干员名，排除召唤物、装置及富文本说明。转职形态保留独立 ID，按 `skin_table.json` 中的 `buildinPatchMap` 与 `charSkins` 核对默认头像，不能直接用 ID 猜测 PNG 文件名。同名职业可用下述修订区分。
- `expected` 可提供 `operator`、`summon`、`enemy`、`device`、`npc`、`stage` 的预期 ID 列表。单位匹配需要目标资料证实名称和头像，关卡匹配需要证实名称和适用的别名。省略类别表示预期未知，回执给出 `null`。沿用旧映射可以继续展示，对应字段的目标覆盖仍待证实。关卡只有目录短码时保留该行及有效别名，读取时显示短码，同时报告缺名称，名称覆盖仍为部分或未证实。
- `revisions` 包含修订 `version` 和 `edits`。每项填写 `category`、`id`、`basis` 和 `reviewed_by`，可修订 `name`、指定单位 `portrait` 的来源名称，或填写关卡 `alias_of` 的原生关卡 ID。已审核修订优先并随快照延续；再次提交审核项可修订已保存的值。审核别名可指向旧快照中只有目录短码的关卡，包括同批审核中恢复的目标；可读短码不代表名称覆盖已证实。

候选目录须为新路径。可交付状态为 `updated`、`unchanged` 或 `degraded`。清单 SHA-256 即素材版本。回执包括按类差异和覆盖、来源、旧快照身份及逐项回退。候选目录内的 `update-report.json` 使用相对清单路径，供维护和构建审阅。校验失败时回执返回 `failed`，CLI 退出码为 1，回退到可用旧库或最小空库。上游省略旧 ID 时保留旧行及来源，包括缺名称、缺头像的合法空行；已有缺项继续标为原有问题。关卡冲突和拒绝别名修订的回退在全部映射处理后计算：旧原生关卡或旧别名目标提供名称或目录短码时，分别记录 `previous_stage` 或 `previous_alias`，否则记录 `short_code`；拒绝别名后实际使用本轮已验证的原生关卡时记录 `verified_stage`。本轮验证或审核后生效的别名记录 `verified_alias`，仅沿用旧别名时记录 `previous_alias`。预期别名指向缺名目标时，单独报告该别名的 `missing_name`、来源和 `short_code` 回退；即使旧快照未保存该告警，也按旧别名的实际缺项判断为原有问题。候选校验通过 T01 读取器比较原生关卡的完整展示结果，包含短码、名称、实际标签和已知标志；名称相同、摘要自洽但短码错误的候选也必须隔离。先审阅回执，再选用候选。

T02 回执的 `status` 保留完整快照摘要的变更结果，另提供 `asset_status` 供维护报告使用。后者比较经读取器校验的新旧清单，仅排除 `target.version` 显示版本及其派生的 `verification.target_sha256` 变化；素材文件摘要、来源、provenance、本地修订、资源目标、渠道、覆盖、字段核实结果和告警仍参与比较。该比较不会改写快照：包内 `verification` 继续绑定包括显示版本在内的完整目标身份，篡改目标而未更新证据的候选仍被拒绝。只更新二进制并递增显示版本时，新快照仍保存新目标及完整 SHA-256，素材状态为 `unchanged`；降级和失败仍优先返回 `degraded` / `failed`。素材未变不证明已覆盖目标资源。

上游尝试重映射已审核别名时，预期别名的缺名告警仍按最终采用的映射和目标来源生成，并按旧快照判断新旧缺项。被拒绝修订的告警与最终映射的缺项分别记录；只有原因和实际回退等价的回执才合并。

`tools/build_portraits.py`、`tools/build_enemy_portraits.py`、`tools/build_trap_names.py` 和 `tools/build_stage_names.py` 均使用同一请求文件和候选目录参数。旧的单表或单图集输出参数已由完整候选入口替代。

## 一次维护与恢复记录（ARK-57）

维护者在干净、已提交的候选检出中运行一次入口。MuMu 官服复用上面的 APK 检测；PC 官服/B服复用 `verify_build` 对三项安装文件的完整构建校验，并核对渠道，拒绝混搭及错渠道。不会启动游戏、改布局登记、激活素材或发布软件。

```powershell
python tools/run_game_maintenance.py .\runtime\maintenance-request.json .\runtime\maintenance
```

请求在原素材请求的 `target`、`sources`、`previous_root`、`expected`、`revisions` 之外，增加以下维护字段。文件路径相对于请求文件；检查命令从候选仓库根目录运行。

| 字段 | 要求 |
| --- | --- |
| `candidate_commit` | 当前干净 HEAD 的完整 SHA，代码或布局修复后使用新提交。 |
| `platform` / `channel` | `mumu/official`、`pc/official` 或 `pc/bilibili`。PC 同时提供 `game_root`。 |
| `target` / `resource_evidence` | `target.version` 是显示版本；`target.resource_revision` 独立标识本次资源。`resource_evidence.provider` 记录可审阅来源（URL、文件或维护记录），`revision` 须对应该资源身份。其 `expected_source` 另含清单来源 `provider`、来源版本 `revision` 和绑定实际 `expected` 内容的 `sha256`。缺少目标或清单依据、版本/摘要不匹配时，保留原请求及明确缺口，覆盖为未证实，完成带警告。 |
| `checks` | 可省略，默认运行维护、素材、Android 检测、PC 构建与旧 UI 封存专项。替换时每项含唯一 `name`、`kind`（offline/live）、参数数组 `command`，可设 `required`（默认 true）、`timeout`（默认 300 秒，1–1800）。至少一项必需离线检查。按影响补齐采集、统计、归档等相关回归。 |
| `check_inputs` | 检查还依赖仓库外文件时列出其路径，纳入输入摘要。候选代码、命令中的文件及有效参数也绑定本轮。自定义检查须在该检查的 `environment_inputs` 数组列出影响结果的其他环境变量名；不得列秘密或凭据，回执会保存所列变量的值或缺省标记。 |
| `live_required` / `live_reason` | 静态输入无法确认的运行期变化设 true，须提供必需 live 检查并显式设 `isolated_test_instance=true`；否则填写不需实机的理由。live 命令使用附录现有隔离验收入口，禁止占用用户桌面。 |
| `uncovered` | 明确列出未实测机制；离线合成通过不能写成实机通过。 |

来源锁定、下载、解析、合并、修订和候选生成仅由 `game_assets_update.update_game_assets` 完成。维护工具只传公开接口输入、保存回执，并用公开读取器核验完整候选，不补写素材私有文件。纯资源更新或 `known_layout` 均执行这一步。`sources: []` 仅表示明确请求沿用旧/部分资料，不表示已经核对上游最新资料。

`expected_source.sha256` 是 `expected` 对象的规范 JSON 摘要：`json.dumps(expected, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)` 后加一个 LF，以 UTF-8 编码计算 SHA-256。来源与清单依据齐全只表示允许核对，逐类匹配、缺失、冲突和覆盖仍完全由 T02 计算。缺少上述依据时维护入口向 T02 传 `expected=None`，保留请求内的原清单和摘要供审阅，不把固定输入中 ID 匹配冒充本次资源覆盖；报告的 `resource_coverage_evidence` 和 `maintenance_warnings` 明确列出缺口。

证据放在输出目录的输入摘要子目录。输入身份包含目标及候选提交、全部来源锁定和本地实测摘要/不可用状态、旧 assets 全部文件摘要、本地修订、预期清单摘要或缺省标记、布局/二进制结果及有效检查参数。任一输入改变产生独立记录，重新生成候选并运行检查；回归过程中输入或候选变化拒绝完成。

PC 身份直接使用 `verify_build` 回执中三项文件的实际摘要。在生成/复用候选前以及签发完成回执前，重新读取磁盘并与该组摘要逐项比较；启动器切换或文件丢失时保存 `inputs_changed / blocked` 状态，保留原验证指纹且不生成完成报告，重跑须重新校验布局。检查身份和逐项回执保存 `PYTEST_ADDOPTS`、`PYTEST_PLUGINS`、`PYTEST_DISABLE_PLUGIN_AUTOLOAD`、`PYTHONPATH`、`PYTHONHOME`、`PYTHONHASHSEED`、`PYTHONUTF8`、`PYTHONIOENCODING`、两个素材根配置及声明的 `environment_inputs`。检查子进程使用该次捕获的环境；这些有效参数变化使旧成功回执失效，运行中变化拒绝完成。

`state.json` 原子保存阶段、独立候选和检查回执。相同输入重新检查布局，并复用通过读取校验且逐文件摘要一致的候选及成功检查日志；失败检查、缺失/变动日志或不可用来源会重试。通用输入复核或 PC 指纹复核发现漂移，或输入/候选身份无法复核时，在保存 `inputs_changed / blocked` 的同一次原子写入中，将现有检查回执标记 `invalidated_by: inputs_changed`，保留实际退出码和原日志。生成后的素材候选在验证期间变化时，同样原子保存 `candidate_changed / blocked` 和 `invalidated_by: candidate_changed`；即使恢复原字节、回到原身份，也必须重新运行这些检查，不能复用阻断轮次的通过结果。中断发生在候选完成而回执未保存之间时生成新目录，保留原目录取证。每轮开始归档上一份终态报告，避免未完成重试暴露旧完成报告。进程锁防止同输入并发写入；硬终止遗留 `running.lock` 时先核对其中 PID 已退出，并与 `multica daemon status --output json` 核对，之后仅移除这份锁再重跑，不按进程名终止服务。

锁定输入时，通过 T02 的只读公开接口 `game_assets_update.inspect_previous_snapshot(previous_root)` 取得按候选生成相同规则校验并选择的旧快照凭据，存入输入身份的 `previous_selection`（类型、路径、版本、manifest 摘要；无可用快照明确为 `empty_catalog`）。凭据同时包含 `validation.invalid`（没有可用旧快照）和 `validation.primary_invalid`（主清单存在但校验失败），由同一次 T02 读取产生，并在实际生成的 `fallback` 中原样返回。维护层不自行解析清单或重写选择规则。

T02 返回新候选时，先以 `asset_input_verification=pending` 原子保存产物与原回执。开始任何检查前，复核本轮全部绑定输入、候选提交、候选文件及 PC 指纹，并将 T02 回执实际采用的完整 `fallback` 与绑定的 `previous_selection` 逐项核对。全部通过后才原子保存 `verified`，允许同输入恢复复用；生成期间替换快照，或主快照短暂缺失、损坏后改用备用快照或空库，即使返回前恢复原字节，也不能把选择不符的候选登记为已验证。复核失败或完成原子保存前中断，候选仅保留取证，重跑生成新目录并重跑依赖检查。缺少此标记的旧状态也重新生成；已独立完成输入复核的候选仍可在后续检查中断后正常复用。稳定输入本来没有可用主快照时，实际采用绑定的备用快照或空库仍可带警告完成并正常复用。

新检查的实际退出码和日志先以 `input_verification=pending` 保存；仅在本轮输入、候选提交、素材候选及 PC 指纹最终复核通过后，随一次原子终态写入提升为 `verified`。只有已提升、成功且日志摘要匹配的回执可以复用。最终复核或原子写入前中断，恢复原字节也必须重跑待复核检查；原日志及独立校验通过的素材候选保留。缺少此标记的旧回执同样重跑，不推断已完成复核。

每项新检查保存实际回执后、开始下一项检查前，立即复核绑定输入、候选提交、素材候选及 PC 指纹，沿用上述原子阻断和回执作废规则。下一项检查恢复原字节不能掩盖上一项检查使用了变更输入；逐项复核通过也仍保留 pending，必须等待最终复核和原子终态写入。固定输入回归分别让首项真实子进程读取变更后的 PC 文件或显式检查输入，第二项才恢复原字节，验证在第二项启动前阻断；恢复后与空目录运行均实际重跑、退出 7，原日志保持不变。

`report.json` 保存目标/渠道、实际二进制摘要、资源证据、来源身份、旧/新快照版本、逐类预期/匹配/缺失/冲突 ID、差异、实际回退与新旧 warning、检查命令/退出码/日志摘要以及未覆盖机制；`report.md` 为审阅入口。回执分别记录：

- `layout_status`：已知布局、待审查或检查失败；素材完成不改变采集准入。
- `asset_status` / `asset_coverage`：素材状态取自 T02 的同名字段，与完整快照身份及目标覆盖分别记录；显示版本递增不单独判定素材已更新。无可靠清单保持 unverified，上游下载成功、零差异或旧快照存在均不证明最新。
- `validation_status`：必需检查的实际结果；失败或未取得证据不能被素材 warning 掩盖。
- `automation_status`：completed、completed_with_warnings 或 blocked；阻断时 `stop_stage` 指向布局、素材或验证阶段，输入变化/中断保留在 state 中。
- `review_status=pending_review`、`publication_status=not_published`：每次运行和恢复都等待独立审阅，绝不自动发布。

资料缺项、冲突、上游滞后/不可用且可回退时允许 completed_with_warnings；校验失败、未知布局及必需回归失败仍阻断。所有素材 warning 只在开发维护报告/构建域出现。候选完成不等于资源覆盖完整、全部机制实测或已发布。审阅后继续下面的完整包、增量包与回退流程，只有原发布流程的实际回执才能记录已发布；本入口不写发布状态。

固定输入验收见 `tests/test_game_maintenance.py`：已知二进制下纯资源变化、素材未变、上游滞后/不可用、有/无旧库、布局未知、强制检查失败、中断恢复、所有绑定输入变化、候选/日志篡改和渠道混搭；另覆盖布局验证后/检查中磁盘文件替换及恢复、真实 pytest 筛选器变更后的退出码 5、自定义环境变化，以及资源目标/清单证据缺失或不匹配。素材消费、统计身份及历史原文仍由 T01/T02 和原专项回归保护。

中断恢复回归还覆盖第一项检查落盘、第二项检查前中断，再恢复 PC 文件或显式检查输入并与空目录运行对照：两者均实际重跑并以退出码 7 阻断，旧日志保持不变；原子终态写入前中断及无复核标记的旧回执也不得复用。

素材生成恢复回归使用真实 T02 和读取器：身份登记原旧快照后，生成前替换为另一份格式正确快照，分别保持替换文件至复核、以及在 T02 返回前恢复原字节；另将主快照短暂移走或损坏，分别在有/无备用快照时生成，再在返回前恢复。选择不符均在检查启动前阻断；恢复原快照重跑与空目录产物摘要和实际名称一致，拒绝的候选目录保持原样。主清单在损坏与缺失之间双向短暂切换，即使选中同一备用快照或空库，校验状态不符也须在检查前阻断；恢复与空目录运行的摘要、告警及完成状态须一致，不能复用待核实候选或检查回执。稳定缺失/损坏主快照、有/无备用快照四种降级输入仍可完成并复用。另覆盖候选已保存但输入复核未完成时中断，以及无素材复核标记的旧状态。

pytest 筛选器夹具显式指定自身 `--rootdir`，保持 CI 仓库与临时目录跨 Windows 盘符时仍只收集该固定用例；自动推断盘符根目录产生的系统目录权限错误不作为成功或跳过处理。

纯二进制更新回归分别保持和递增显示版本，核对新的布局指纹、独立素材未变回执、完整新快照摘要、实际检查及同输入恢复。纯资源更新对照以前一候选为旧快照，保持布局指纹并更新资源与来源。T02 专项另核对来源、资源身份、内容和覆盖变化不会被显示版本比较排除，损坏候选和资料降级保留原门禁。


## 3. 运行离线回归并构建

与软件说明及素材包一同交付时，按 [更新系统联合候选](windows-release.md#更新系统联合候选ark-61) 收口。同一候选的维护矩阵以纯资源变化、上游滞后、未知布局和必需回归失败分别保留报告及真实子进程退出码；旧/部分素材的完成状态不授予布局准入，也不意味着资源已最新或已经发布。CI 的合成布局证据与本 SOP 的实际游戏构建、按需实机回执分别登记。

同一候选需覆盖新版和保留支持的旧版布局，验证错误指纹与混搭文件会被拒绝。运行受影响的快照、事件、归档和回放回归，用受控用例核对变动的字段和边界。保存构建摘要、布局证据与测试结果。已知构建且配置无需变更时保留布局检测回执，仍须独立调用素材更新接口并运行受影响离线检查；二进制未变不能证明素材未变或最新。

用通过检查的采集提交构建完整包和增量包，验证文件哈希、嵌入式 Python 启动及包内清单，分发沿用 [Windows 发布流程](windows-release.md)。保留上一个完整包用于回退。

## 附录　按需实机核对

遇到静态产物无法确认的运行期行为、新增采集机制，或收到与离线证据冲突的用户报告时，针对缺口安排实机核对。台前手打和 MAA 固定关卡均为按需诊断。PC 的现有入口见 [官服 PC 实机手册](native-pc-player-test-guide.md)。

启动 MuMu 后还需单独启动明日方舟。先在离线环境完成构建、校验和清理准备。只在专用实例空闲时开展本轮测试，取回原始记录后立即释放本次资源，确认退出后再离线复核。

一次性准备独立 MuMu 实例、测试账号和固定编队。保存一份能完成指定普通关的本地 MAA Copilot 作业及其 SHA-256。无人值守优先选择能从大厅自动导航的免理智关卡。演习需要预先选择相应入口，MAA 的自动导航使用普通作战入口。测试实例预先登录并准备好 Frida 17.26.1 端点。可先用 [MAA 连接预检](../acceptance/maa_preflight.py) 核对 ADB Lite 和 ADB 服务保留选项。

候选分支通过专项回归后，用完整提交 SHA、预期版本、关卡和作业哈希启动 [实战验收入口](../acceptance/run_mumu_update_acceptance.py)。采集器先从产品 CLI 建立连接。只有候选身份、预期游戏版本和观察者就绪均匹配时才提交一个 MAA 作业。保存 MAA 回调、`READY.json`、`capture.jsonl`、`summary.json`、战绩和对账回执。

```powershell
python acceptance/run_mumu_update_acceptance.py --isolated-test-instance `
  --adb $TestAdb --serial $TestSerial --frida-remote $TestObserver `
  --python $CapturePython --maa-root $MaaRoot --copilot $JobPath --job-sha256 $JobSha256 `
  --stage $NativeStageId --expect-head $CandidateCommit --expect-version $AndroidVersion `
  --output $NewEvidenceDir
```

`$CapturePython` 使用装有 Frida 17.26.1 的 Windows Python，`$NativeStageId` 使用游戏采集记录中的原始关卡 ID。MAA 按固定作业内的 `stage_name` 从大厅导航。测试实例已经停在关卡详情页时，可使用 `--stage-detail-ready`。

[MuMu 更新验收](../acceptance/verify_mumu_update.py)先核对候选身份、就绪的观察者、稳定大厅和同一局的连续发布。对当前 ARM64 写端，[C8 验收](../acceptance/verify_mumu_c8.py)读取原始命令行日志，核对受保护的战局对象、原击及根提交、按来源归约的战绩、原生累计增长、终局回执和已保存的胜利记录。最后一份可见样本可能仍在等待 Destroy。终局以已确认的完整事件前缀和历史记录为准。对账单局时只指定该局的战绩文件。

旧 v7 实战证据仍按原始事件顺序核对 Float32 分类累计。C8 检查独立原生累计增长和账本付款，报告明确标记 `native_f32_replayed=false`，不能把原生计数差额分摊到逐击结算。旧档、离线夹具和实战的证据分别登记。护盾、召唤、卫戍及其他机制按受影响的功能增加专项作业。参见[MuMu 异步采集与复核](mumu-arm64-worker.md)。

出现维护、登录失效、界面识别失败、关卡变化或对账失败时，保留证据并报出停在哪一步。固定作业可自动执行对局、取证和对账。

当前验收入口从已更新、已登录的测试实例开始。部署无人值守时，由专用实例的运维流程安装对应的官服 APK、启动游戏并处理登录。定时触发和测试实例配置均在执行环境中完成。
