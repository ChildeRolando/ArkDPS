# Windows WPF 便携包构建与发布验收

产品 UI 只有 WPF（`desktop/ArkDPS.Desktop`）。Tk 面板已封存，其构建、自检与 ARK-14 发布记录整体归档在
[`docs/archive/legacy-tk/windows-release-ark14.md`](archive/legacy-tk/windows-release-ark14.md)，不再产出、不得运行，
也不得作为当前候选的验收证据。决定与日期见 [ADR 0005](adr/0005-seal-legacy-tk.md)。

## 状态与权威来源

Windows x64 便携包的已发布版本和各版说明见 [GitHub Releases](https://github.com/ChildeRolando/ArkDPS/releases)。

便携包的清单位于 `metadata/release.json`。清单记录发行版本、源提交 `head`、载荷文件的逐文件 SHA-256、协议和运行时版本。启用应用内更新的标准包还包含 `update_protocol: 1`。复核时记录源提交、ZIP 摘要、命令、原始日志和截图。

### 三入口原生组件与账本

默认 Windows 事件包同时提供 PC Frida、PC ArkPie 和 MuMu。PC 两个入口共用原生 DLL。MuMu 使用同源构建的 Android ARM64 组件。三个入口共用采集核心、C8 结算和宿主确认协议，清单声明 `pc_settlement_version: 8` 和 `mumu_native_events.settlement_version: 8`。禁止混入 `atomic_*` 开发声明、历史同步写端或旧辅助脚本。历史记录按原协议读回。

Android 构建使用 NDK r25c（`25.2.9519653`），目标为 `aarch64-linux-android24`。[Windows CI](../.github/workflows/windows.yml)准备该版本并设置 `ANDROID_NDK_HOME`。本机可指向已有同版 NDK。已有经校验的依赖缓存时，从仓库根目录离线执行以下命令。第二条命令要求 PC 原生组件也已按同一份源码构建。

```powershell
python -B -X utf8 mumu/native/build.py --offline --cache runtime/native-pc/native-event-runtime/dependencies
python -B -X utf8 tests/mumu_async/verify_package.py
```

默认构建优先复用经过源码、依赖和写端摘要核验的组件。可用 `--mumu-worker <libarkdps_events.so 的路径>` 指定仓库中已验证的二进制。其同目录必须有 `libarkdps_events.build.json` 和 `Android-NDK-NOTICE.txt`。显式路径失效时构建失败。共享引擎、计划或写端变更后，重新核对两端的构建清单，不能沿用摘要已过期的组件。安装目录包含 `collector/mumu/arm64.js`、同目录 SO 和清单，以及 `licenses/Android-NDK-NOTICE.txt`。组件自检只覆盖安装材料，完整包和增量更新仍须独立验收。

标准构建使用 `python tools/package_windows.py --output runtime/packages`。本地以 `--version 1.0.0 --dev-label <正整数>` 验证相同装配时禁止应用内升级。切换前分别检查标准构建的更新层和开发包的实际载荷。缺失、矛盾的清单和旧 PC 实时应答均应在记账前失败。参见[平台边界回归](../tests/test_pc_ledger_platform.py)。

验证新候选时，`verify_windows_release.py verify-candidate` 在确认完整包和增量包清单一致后，还检查两平台的账本声明、采集文件及写端清单。开发标记、旧写端和研究脚本均不能进入更新包。旧版安装仅作为升级来源时仍按其原清单核验。加载监听器前核对安装目录，缺少发行清单的残缺安装不能按源码目录启动。

`--with-native-hooks` 仅用于有开发编号、显式提供已核验 DLL 的无 Frida 候选。`--with-native-study` 仅可配合该变体，普通包不加载结算研究。旧文档里的 `--atomic-*` 命令只用于追溯当时版本。额外观察不能由调试日志或环境变量带入标准包。

离线微基准、DLL 自有进程测试和打包自检均不代表游戏 FPS 已通过。

## 下载与更新

适配环境、解压与启动步骤见 [README](../README.md#下载与启动)。可用 `Get-FileHash <zip> -Algorithm SHA256` 对比随包发布的 `.zip.sha256` 文件。验证未发布的候选时，从对应提交的 CI 运行下载 `windows-wpf-candidate-<sha>`。

支持应用内更新的标准便携版启动后会在后台检查并下载新版，设置页也提供「检查更新」。下载完成后，用户可点击「重启并更新」确认切换。下载优先使用 GitHub Release 的增量 ZIP（`ArkDPS-<版本>-win-x64-update.zip`）：只含 WPF 应用层与 worker 载荷，Python 运行时、Frida 组件、游戏头像图集与 .NET 运行时从本机已安装版本的对应文件复用（逐文件 SHA-256 校验后才复用，最终仍按包内清单校验完整目录）。发行页同时发布两种资产；先卸载全部旧版本或增量清单不可复用时走完整包。先按 GitHub API 提供的 SHA-256 校验 ZIP，再按包内清单校验解包后的文件。稳定版只接收稳定版本，预发行版可接收更新的预发行版或稳定版。手动下载入口仍指向对应的 GitHub Release。

自动检查在启动后随机等待 1 至 31 秒，手动检查可立即唤醒并共用同一次请求。客户端先从项目的 HTTPS 缓存读取发行目录开头 1 KiB。如果首条完整记录已经能确认本机版本最新，就结束检查。否则读取压缩目录，按原有渠道、撤回清单和资产规则筛选版本。进程内最多复用 60 秒。检查缓存使用固定路径，不附加用户标识、设备信息或本机版本号。

缓存每 5 分钟同步一次 GitHub 公开发行记录。缓存超过 10 分钟、请求超过 3 秒或响应异常时，客户端自动直连 GitHub API，并暂停请求缓存 60 至 120 秒。更新说明按资产编号、大小和 SHA-256 核验。说明缺失或不匹配时可从 GitHub 取回。增量包和完整包始终从 GitHub 下载，优先使用发行附件直链，必要时尝试 GitHub 资产 API。明确的 API 限流仅暂停 API 请求，直到服务端指定的恢复时间。只有共享层无法复用时才会自动改用完整包，校验冲突时不会换地址绕过验证。

重启更新前或出现资产冲突时，优先向 GitHub 复核发行状态。若 GitHub 暂不可用则尝试重新读取项目缓存。两个来源都不可用时保留原有离线切换规则，已验证的本地包仍可使用。

排查时可在本机 `collector/runtime/wpf-update.log` 中查找 `event=update_failed`。检查阶段的 `phase=check` 对应当前版本，准备阶段的 `phase=stage` 对应目标版本。记录含错误分类、耗时、可用的 HTTP 状态码和限流恢复时间。普通 403 不足以认定限流。这些诊断字段不随体验报告发送。同一更新连续重试会累计多次准备失败。

### 观察者

标准便携包内置 PC 共享采集组件，以及 [Frida 17.26.1](https://github.com/frida/frida/releases/tag/17.26.1) 的 Windows 客户端、PC Gadget 与供 MuMu 12 x86_64 Android 使用的设备端服务。观察者默认开启。MuMu 在选定实例、客户端构建通过校验且游戏完成初始化后，自动准备并启动包内服务；已有可用服务时复用。PC 需要先启动 ArkDPS，再正常启动游戏，在设置页确认自动就绪。首次准备使用本地包内文件，无需联网或手动下载。

PC Frida 新建连接只使用本机 27482，避开靶场 SDK 的 27382–27389。旧进程保留原有连接时，只能按已校验的同一份租约和配置使用原端口。端口占用时等待释放，不尝试其他监听。联测时先让面板等待新进程，核对靶场和面板分别认证的游戏进程号与创建时间，匹配后再开战。

如果服务准备失败，设置页的连接诊断会显示原因。实时页仍可显示伤害与治疗累计，缺少事件证据的指标显示为未知。修改连接设置后可点击「应用设置并重连」。[事件采集与验收](event-capture.md)

### 升级与回退

rc.14 起，程序的 Windows manifest 固定为 `requireAdministrator`，取消 UAC 提示不会启动。尚未要求管理员权限的旧根启动器使用不同的进程创建方式，不能可靠启动新版，所以本轮须手动下载完整 ZIP，按下面步骤迁移，并从新目录启动。单次以管理员身份运行旧版完成应用内更新，不会替换旧根启动器，不能消除以后的权限启动失败。

应用内更新沿用原来的 `ArkDPS.Desktop.exe` 启动入口。新版本使用独立的程序目录，继续读写原目录的 `collector/runtime/`。新版本启动校验失败时，程序恢复至上一个可用版本。

首次从旧版迁移或需要手动更新时，退出旧程序并备份 `collector/runtime/`。把新 ZIP 解压到新目录，复制备份的整个 `collector/runtime/` 后启动。需要手动回退时可重新启动保留的旧目录。布局与连接格式迁移由现有 store 处理，损坏或未来版本的诊断见[设置与布局](settings-and-layout.md)。客户端更新后，已适配的构建可以继续采集。遇到未适配的构建时仍可浏览已有历史。

## 构建候选

正式包从 `main` 的干净已提交工作区构建。明确标注的独立实验变体可从隔离候选分支的干净提交构建；
仍须通过相同的 HEAD 精确及工作区干净校验，不能把开发目录的未提交改动直接拼入分发包。
Windows CI 使用 CPython 3.10.10 与 .NET 10 SDK。

```powershell
python -m pip install -r requirements-windows.txt -r requirements-test.txt
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest tests -q --assert=plain
python tools/package_windows.py --output runtime/packages
```

构建器先验证「HEAD 精确 + 工作区干净」，构建并核验 PC 共享采集 DLL。WPF 发布为根目录下的单文件应用，使用 `collector/dotnet` 中随所选 SDK 分发的同补丁版本 .NET 运行时。应用启动器只搜索该相对路径，发行清单记录运行时版本与文件摘要。根目录布局兼容 rc.48 的更新器。构建器还会解包固定 SHA-256 的
CPython 3.12.10 embeddable 运行时、下载并核验固定的 Frida 17.26.1 wheel、PC Gadget 与 Android x86_64 服务端，核验生成 EXE 的管理员 manifest，然后按 `BACKEND` 白名单复制
worker 源码与资源。`BACKEND` 不含任何 Tk 模块，构建结束前还会断言包内 manifest 不存在
`tkinter` / Tcl / Tk 文件，并用包内 Python 执行 `import desktop_bridge` 且断言 `"tkinter" not in sys.modules`。
标准事件包同时产出增量 ZIP（`-update.zip`，仅 WPF 应用层、worker 载荷与完整清单）。分层更新校验要求 `metadata/release.json` 中的 `update_executable` 为 `"ArkDPS.Desktop.exe"`，且 `update_shared_paths` 为非空数组。数组列出从已安装版本复用的路径（Python 运行时、Frida 组件、头像图集、.NET 运行时与设备端服务许可），每项都必须是清单文件列表中的有效共享层路径。

已发布的便携包使用 `ArkDPS-<版本>-win-x64.zip` 命名，RC 在 GitHub 标为预发行。复现某个发布包时，切到该版本的构建提交，再按该提交的构建器参数与清单格式操作。构建器可用 `--version` 指定包版本。

### 独立素材快照交付

默认使用检出中的素材快照；维护候选通过 `--game-assets-candidate <候选根目录>` 选择，输入为公开素材更新接口生成的独立目录。素材模块在打包前验证整份名称、关卡、图集、来源引用、摘要和像素数据，再复制并复验。候选损坏时选择检出中的可用旧快照（含次级快照）；均不可用时生成最小空库。不会修改输入目录，也不会让坏候选的名称搭配旧头像生效。统计使用的首领分类文件不属于可覆盖的展示载荷。

包内只激活 `collector/assets/game-assets.json` 指向的完整版本。发行清单 `game_assets.version` 为该清单内容 SHA-256；所有引用文件、来源声明与许可仍纳入发行文件摘要。`collector/game-assets-build.json` 保存实际选择、被拒候选、覆盖和维护告警，随应用层进入完整包与增量包。构建输出另有 `<完整ZIP文件名>.game-assets.json`，绑定源码 HEAD、素材版本、完整/增量 ZIP 摘要及相同构建回执。这些报告属于维护域，产品不读取其告警，不新增素材诊断入口。

旧/部分素材允许构建成功；覆盖未证实仍报告 `degraded` 和 `expected: null`，成功打包不证明已覆盖最新游戏资源。声明覆盖的候选必须包含全部类别的预期 ID、匹配/缺失/冲突划分及一致状态，匹配项还须具备实际名称、头像（关卡可用别名）和已验证来源证据；矛盾声明按坏候选回退。构建回执合并清单告警与所选快照实际缺名/缺头像，按问题和回退去重并保留类别、ID、来源及回退；默认旧快照的已知缺项同样报告。增量共享策略保持协议 1：素材清单、名称、图集或坐标文件只要处于共享层，就必须逐项匹配**目标**摘要才能复用；任何缺失、损坏或变化均走既有完整包回退。重启后 Python 核对整份目标快照，WPF 固定同版文件并消费其图集描述，不热替换缓存。

`python -m pytest tests/test_game_assets_package.py -q --basetemp runtime/asset-package-validation` 使用自有运行时替身运行真实打包/ZIP 路径和真实无窗口 Windows 更新器，覆盖仅名称、仅头像、仅关卡、坐标变化、共享文件缺失/损坏、完全相同素材、坏候选和首次空库回退。Python 新进程从安装目录导入包内实际 reader，WPF 新进程核对目标版本、头像像素与离屏 PNG；历史/JSON 投影在 pytest 进程核对。场景目录的 `receipt.json`、`reader.*.txt`、`python-reader.*.txt` 和 `installed-target.png` 是离线证据。替身可验证载荷和读取一致性，不代表真实程序启动事务、UAC、游戏采集或交互验收通过；这些继续遵循现有隔离 Windows 发布门禁。

旧人工修订由本轮锁定输入确认时，清单同时保留修订依据与确认来源，同一候选的新关卡等资料可一起交付；未被确认的修订继续优先展示，但不据此证实覆盖。当前格式须由更新接口将修订序列化到目录及字段来源中；打包拒绝其中非空的 `unit_overrides`，即使另填 `basis` 也不能用旧名称来源或合成来源为新展示值背书。既有旧格式的已审核覆盖仍可交付，并可通过更新接口转换成当前格式。打包复用来源锁的字段/格式校验：当前格式快照中每个有实际展示值的字段均须保留有效来源引用，无预期 ID 或仅声明部分类别也不例外。来源记录的 `name`、`kind`、`priority`、`reviewed_by` 或 `availability` 标记表明其采用当轮格式，必须有提供者、相对路径、提交或版本、合法 SHA-256、权利声明及 `availability: verified`；删去状态不会转为旧来源。既有聚合来源和已审核旧修订仍可作溯源，不能独立证实本轮覆盖。当轮证据缺字段或格式错误时拒绝候选，构建回执记录实际旧快照或最小空库回退。空展示值与不可用且未被字段引用的输入仍允许按既有规则降级。

构建按已校验覆盖表中的预期 ID 重算逐项缺名/缺头像，包括完全没有目录行或别名的新关卡。即使候选漏写该项 warning，包内维护回执仍补足类别、ID 与 `short_code` 等实际回退，并保留合法部分素材及其覆盖状态；不改写输入快照，也不向用户传播这些告警。`tests/test_game_assets_package.py` 的真实 ZIP 用例覆盖正常候选、已有/新增 ID 的额外覆盖、有/无旧快照、旧修订转换，以及预期关卡无目录行时告警保留、补足与去重。

关卡覆盖中的每个冲突 ID 必须有结构化 `conflict` 告警，保留有效来源及问题描述。打包按最终关卡/别名映射核对回退：保留的关卡、可用别名与无映射的短码不能互相冒充；冲突字段不能独立证实自身。缺告警、缺来源或回退与实际映射矛盾时拒绝整份候选，记录旧快照或首次最小空库的实际选择。完整 ZIP 回归同时覆盖合法降级、上述损坏回执、当前审核别名及保留别名，并校验安装后的展示、发行摘要和输入字节不变。

五类单位同样逐类别核对覆盖冲突集合与 `conflict` / `category_conflict` 告警，不限于预期 ID。每条告警按名称或头像字段校验来源和最终值：实际保留名称才可报 `previous_name`，否则为 `native_id`；实际保留头像才可报 `previous_portrait`，否则为 `placeholder`。冲突字段不得同时声明本轮已核实。合并时将实际单位冲突另存为 `verification.unit_conflicts`，按类别、ID、字段、冲突代码保留完整集合，即使该字段没有最终值；打包逐条核对告警后再投影到按 ID 的覆盖表。同一单位的名称、头像或不同冲突类型不能互相代替，缺少该证据的当前候选须重新通过更新接口生成。合法冲突在目标清单之外仍使构建降级；漏告警、无效来源、字段或回退矛盾拒绝整份候选，构建回执记录旧快照或首次最小空库的实际选择。包级回归核对五类单位的名称/头像、分类冲突、发行文件摘要和输入字节不变。

分类冲突告警中的来源可以解释未采用的头像提案。仅当不可用引用确属该类别、ID 的头像，且有同字段、同来源与实际回退一致的 `source_unverified` 回执时，允许其作为被拒提案留在告警中；文件缺失、版本未填及输入摘要格式错误均可如此记录，但不宣称失败来源已核实。实际采用字段的来源仍须严格通过核验。合法头像降级不丢弃同候选中已核实的新关卡。完整 ZIP 回归覆盖有/无旧头像、新关卡保留，以及失败回执缺失、字段、来源或回退错误时拒绝候选。

当前更新接口还将最终字段的本轮核实结果写入清单 `verification`：`target_sha256` 绑定目标身份，`fields` 按类别/ID/字段保存字面布尔 `verified`、实际展示值的 `value_sha256` 和所选 `sources` 引用到来源记录摘要的映射。打包逐项对账，不以旧来源仍可用推断本轮核实；因此相同别名映射的 `verified_alias` 与 `previous_alias` 只有各自唯一的合法状态。字段证据缺失或与目标、值、来源不符时拒绝候选。当前格式同时强制完整的逐类别 `coverage`，所有 expected 均未知时仍保留并核对冲突集合与告警；不能以缺 coverage 或旧式 `unverified/expected:null` 跳过校验。真正旧格式快照继续兼容旧覆盖声明。完整 ZIP 回归覆盖别名核实状态双向互换、未知/已知预期清单、旧快照/首次构建回退；字段证据另有目标、值、来源及缺失/类型损坏回归。

被保留素材引用的旧聚合来源逐路径校验提供者、相对路径、版本、权利声明和输入 SHA-256。旧快照没有 `inputs` 时，可使用已校验的同路径 `files` 摘要；更新接口重写目录后会保留原路径到摘要的 `inputs` 表。原路径已不在候选文件表时，该输入摘要不得缺失或无效；显式摘要也不得与同路径成员摘要冲突。损坏候选走旧快照或首次最小空库回退。包级回归同时验证合法保留旧名称并交付新关卡、缺失/损坏来源摘要、有/无旧快照、实际 ZIP 内容及旧快照字节不变。

仅替换已有头像时，保留其他头像的旧图集像素和坐标；过滤后的索引作为独立产物写入 `assets/updated_portraits/<索引内容SHA-256>/manifest.json`，快照中的图集描述和头像定位同时指向它。原索引路径与输入摘要继续留在来源记录中，不将重写产物冒充原始输入，也不放宽同路径摘要校验。未改写的索引保留原路径。`test_full_zip_replaces_bundled_portrait_and_preserves_other_cells_and_sources` 通过公开接口分别替换随包干员、敌人和装置头像，验证完整 ZIP 中新头像、其余条目/像素、来源摘要、确定性重放和后续快照复用。

产品图标 `collector/assets/arkdps.ico` 随应用层进入完整包与增量包。只更换图标时可继续复用校验一致的头像和运行时。素材成员不得占用产品图标 `assets/arkdps.ico` 或激活清单路径，按 Windows 的大小写及尾随点/空格规则比较，目录形式的冲突也会拒绝并选择旧快照。产品文件全部复制后、发行清单生成前，再以最终分发字节校验整份素材及回执版本；若此时已被改写则构建失败，不生成成功 ZIP。包级回归包含覆盖声明范围外的名称/头像来源缺权利声明、产品图标冲突及暂存后字节改写。

### 更新说明文案

更新日志面向普通用户，只描述本次已完成的功能变化和已修复的现象。保留用户实际可见的功能和设置名称、适用平台与游戏版本；逐条确认能回答「这次做了什么，用户会看到什么变化」。实现原理、代码和文件名、内部字段、提交或工单编号、测试数量、构建与验收过程等技术细节只写入开发文档或评审记录，不进入更新日志。

禁止在更新日志中列出尚未修复、尚待验证、计划处理的问题或风险清单；这些内容保留在维护记录中。必要的安装、迁移和启动操作写入独立使用指引。删去未完成事项时，保持每条已完成改动的实际范围，纯开发维护条目不编造成用户功能，也不把局部修复夸大成全部解决。

这条原则同时适用于 `CHANGELOG.md` 的全部历史条目、GitHub Release 正文，以及更新前后弹窗使用的说明正文。整理旧条目时保留版本顺序和功能事实。发布前按这条原则逐版审阅，再从同一份条目生成对外正文。

### 更新说明与发行回执

2026 年 12 月 15 日（北京时间），项目组撤回了已公开的 `v1.0.0-rc.62`（Release ID `482201090`，提交 `dd65f3cf5fcb90e08fe737f6cc50d321e18b2e07`），以修订体验计划和一次性反馈的隐私说明。原版已转为草稿，公开发行列表恢复到 rc.61。保留原始发布记录，修订版使用新的版本号，以便已安装 rc.62 的用户正常升级。

[`CHANGELOG.md`](../CHANGELOG.md) 的二级版本标题界定正文，版本内的小节使用三级标题。[`tools/public_releases.json`](../tools/public_releases.json) 记录历史公开资格，包括精确版本、标签、标签提交、Release ID、发布时间和公开证据。曾公开后撤回时保留原记录，将状态改为 `withdrawn` 并加入撤回证据。缺乏公开证据的版本或区间留在 `unverified`。初始化以 GitHub 公开 Release 和标签为证，rc.6 的正文依据原公开说明补入。rc.12、rc.13 的撤回记录未证实曾公开，rc.14 与 rc.34 之间也缺乏完整的公开记录，均保留为缺口。

标准包从构建提交读取这两个来源。完整包、增量包和独立 `ArkDPS-<版本>-release-notes.json` 含相同的说明字节。包内位置为 `collector/release-notes.json`，每次应用更新随应用层交付，摘要由 `metadata/release.json` 及 ZIP 校验覆盖。独立文件有自己的 `.sha256`。schema 1 的 `target` 绑定版本、标签、提交和正文，意图为 `planned`。 `history` 按数值降序列出低于目标的已公开或已撤回记录，正文缺失时用 `null`；`missing` 给出版本或开区间及原因。`source` 记录构建提交中两份源文件的 SHA-256。CI 的 `999.0.0` 使用 `--test-release-notes` 读取独立夹具，意图为 `test`，发布门禁会拒绝该包。

WPF 更新前从通知或「设置 → 版本与更新」打开同一个说明窗口。说明按已装版本之后至所选目标（含目标）显示，区间内公开 RC 不受安装渠道过滤。旁路说明按 Release、标签、资产 ID、大小和 SHA-256 核对。发行检查已确认公开的版本若未出现在说明产物中，按版本标明缺少正文。缺失、无效编码、超时和未核实的范围会标明并可重试。完整与增量 ZIP 通过原校验后，预览切换至由包清单校验的正文；两份摘要不同时会提示。已观察到的撤回或同标签资产变化会使旧候选失效，发现更高版本时由用户显式切换。

安装事务在原有交接和提交选择记录内带可选的说明绑定，包括来源版本、目标、标签、Release ID、候选身份摘要、旁路说明摘要及包内说明摘要。确认重启时同时记录已用于渲染的区间内公开版本证据，包括已知发布日期和撤回状态，使离线读取能补回包内说明遗漏的版本。当前应用通过现有交接管道有界地传送绑定，安装助手在应用锁内核对暂存发行身份，身份不匹配时沿用上一版本恢复流程。候选收到 Proceed 后可从对应的已提交选择记录读取绑定，正文仍按包内清单与所绑定的摘要读取。旧父更新器继续使用现有 Ready／Proceed 流程，包内说明缺失时摘要为空。

维护者先运行离线核验，从计划发布提交创建精确 Git 标签和 GitHub 草稿。草稿正文使用候选的 `ArkDPS-<版本>-release-body.md`，附件包括两个 ZIP、独立说明和三份对应的 `.sha256`。RC 草稿应标记为预发行。

更新模块在共享 `collector/runtime/upgrade-history.json` 保存 schema 1 的成功运行身份（版本及运行发行清单 SHA-256）、完整离线说明快照和逐组已读标记。主窗、worker 握手、首份快照及现有 Proceed 提交完成后，才把来源区间、正文和新成功基准原子落盘并安排窗口；Probe、Recover 与未完成启动不推进该记录。A→B 未读后升级 B→C，本次仍为 `(B,C]`，此前未读通过窗口的通知组选项单独查看；关闭只确认已经实际呈现的组，退出应用或崩溃不代替关闭阅读窗口。同版恢复未读，降级隐藏更高版本内容。设置的「本次更新内容」只读取保存内容，不检查网络或发起安装；源版本目录裁剪不影响正文。

降级后重新升级到同一发行包也创建新的通知 ID，保存本次安装区间。安装助手在既有 selection 提交时生成可选 `InstallationId`；说明记录把已处理的 `LastInstallationId`、成功身份与正文一起原子保存。失败回退保留高版成功身份后，未处理的新安装优先重放已验证绑定，依据实际来源判定升级：同包重装、同标签替换包，以及高于恢复版但低于旧成功记录的合法目标均保存本次区间并允许确认实际呈现的组；同版重启复用已处理事务。缺失或无效绑定不能仅凭新安装 ID 把降级变成升级。旧父更新器缺少此字段时继续使用成功身份、可靠来源或本版模式，不增加交接消息。窗口按最新通知 ID 区分本次与此前未读，不按相同目标发行包合并。runtime 路径对应的跨进程互斥覆盖记录读取、修改和原子提交，避免多个实例互相覆盖已读确认。说明文件超限、损坏或读取失败只形成正文缺口，不阻止已验证的就绪身份落盘或旧正文离线重看。

显式 Recover、旧启动器识别出的恢复会话及普通手动降级会话均允许离线重看，关闭窗口不写入已读。没有可重放的新安装绑定时，就绪处理依据写入前的成功版本返回本会话的已读权限；普通手动降级仍保存实际成功基准，供之后的真实升级计算来源。隔离夹具检查打开、呈现及关闭后记录字节不变，并在回执标记 `recovery_notes_read_only_verified`。`verify_hot_update.py` 的 `manual_downgrade_read_only` 场景迁移含低版未读组的 runtime 后关闭说明；`recovery_same_package_reinstall` 在真实 DLL 损坏回退并修复后通过既有 Recover 子进程协议重进旧版，实际安装同一包，`reinstall_relaunch_deduplicated` 检查再次重启不新增通知。`recovery_replacement` 与 `recovery_lower_target` 分别从实际成功记录的同一检查点分叉，用独立临时 CHANGELOG/目录生成同标签替换包和较低目标的合成完整包，经实际发现、校验、Probe/Proceed 和窗口验收；各自的 `_relaunch` 检查关闭确认、离线重看与去重。回执记录变体包和清单摘要，原始候选不被改写。这些场景使用离线夹具重放恢复入口，不代表实机采集。

读取已提交说明前先规范化运行目录，再沿用既有暂存 `.source` 凭据核对说明绑定。旧父进程可能在 JSON 交接中省略发现元数据，不能据此重新推导候选身份并丢弃原区间或已知缺口；绑定目标、正文摘要和暂存来源仍需一致。专项回归同时覆盖真实 `AppContext.BaseDirectory` 的尾部分隔符和旧序列化往返。

旧父更新器不需要新增回执或字段：新版收到原 Proceed 后，使用已提交选择及已校验包内说明；来源优先取保存的成功运行身份，其次取能验证的 Previous 或原根包声明载荷。根包允许存在独立 runtime/更新控制目录，但每个声明载荷仍须通过原路径和摘要校验。没有可靠来源仅展示当前版日志一次，不展示内部基准状态。`UpgradeHistoryTests` 覆盖原子写入失败、连续未读、手动 runtime 迁移、目录独立正文、回滚/降级以及旧父无字段路径；隔离 `verify_hot_update.py` 另检查完整包、增量包和 rc.48 的真实跨进程窗口、未读恢复、关闭及离线重开，并保存 `process-*.notes.png` 与生命周期回执。合成验收不代表实机采集通过。

```powershell
python tools/verify_windows_release.py verify-candidate --directory $packageDir --version $version --head $commit
python tools/verify_windows_release.py verify-draft --directory $packageDir --version $version --head $commit --release-id $releaseId --receipt draft-receipt.json
```

草稿核验比对提交中的来源、包内清单和逐文件摘要、GitHub 标签提交、Release 身份与正文，以及六个发行资产的 SHA-256、大小和 ID。人工通过现有门禁公开草稿后，核验同一 Release 与同一组资产，取得实际发布时间和发行回执。两次核验都要求精确 Git 标签已存在且指向候选提交。仅存在同名分支时，核验失败。

```powershell
python tools/verify_windows_release.py record-publication --directory $packageDir --version $version --head $commit --release-id $releaseId --draft-receipt draft-receipt.json --receipt publication-receipt.json
```

保留发行回执作为发布证据，将其中的 `catalog_entry` 加入公开目录，供下一次构建使用。

`requirements-test.txt` 单独固定 pytest 与 Pillow（Python 包名 `PIL`）：后者仅用于测试中独立解码 PNG，
不是产品运行时依赖。`requirements-windows.txt` 只保留事件客户端 pin。

### PC ArkPie 事件后端

标准 Windows x64 包同时包含 Frida 与 ArkPie 事件入口，两者使用同一份 `ArkDPS.NativeEvents.dll` 和[异步处理链](native-capture-worker.md#两种-pc-接入方式)。Frida 另需 `native_pc/frida_capture.py`、客户端和 Gadget。
设置页可直接选择「ArkPie」。若遇“检测到环境存在异常”报错，选择此选项，应用设置后按提示重启游戏。
后端选择与游戏目录保存在既有连接配置中，更新继续沿用设置和战绩。

构建标准包时会自动构建共享 DLL。也可显式提供已构建的组件和相邻构建清单。以下命令生成 DLL 并从同一路径打包。

```powershell
python native_pc/native_event_runtime/build.py
python tools/package_windows.py --native-hook-dll runtime/native-pc/native-event-runtime/ArkDPS.NativeEvents.dll --output runtime/packages
```

仅在依赖和许可证缓存齐备时可给 `build.py` 增加 `--offline`。默认缓存目录在 DLL 输出目录下的 `dependencies/`，也可用 `--cache` 指定。两种入口不需要分别构建。

DLL 的相邻 `.build.json`、构建清单声明的全部运行时源码及 QuickJS、MinHook、nlohmann-json 三份许可均随包分发。
`metadata/release.json` 的 `native_pc_native_hooks` 记录 provider、协议、路径、摘要及受支持的客户端构建。

发行类型、ABI/载荷支持与实机验收是不同事实。新构建默认 `performance_verified=false`、`autochess_handoff_verified=false`，标准包不会因这两项未验收而拒绝加载；加载仍严格验证字面布尔、组件/构建支持及实际载荷摘要。启动测试包仍必须为 experimental 且两项均为 false。旧发布清单中的 true 可读取，但不替本次候选或当前运行提供实机性能、稳定性或卫戍交接背书；启动成功也不改写验收事实。
组件在加载前核对发布清单、构建清单和实际文件；客户端构建匹配后才启用观察。
停止观察会撤下 Hook，DLL 保留映射至游戏正常退出。

2026-11-24 的用户实机反馈只适用于当时对应构建，包含卫戍实际输出和流畅度反馈；后续源码或载荷候选需要各自的实机证据。
具体构建、历史对账与实测范围见[PC ArkPie 事件后端](native-pc-native-hooks.md)。
构建检查继续核对载荷摘要、包内 Python 和 worker 握手；交互式 WPF 检查由隔离 CI 执行。

#### 托管 Windows 队列恢复夹具

`queue-recovery` 使用同一提交的 DLL 源码与 `tests/native_queue_recovery_owned.py`。套件回执分别记录 `retained-then-raw` 和 `raw-then-retained`，每种顺序在一个自有进程内连续换代两次。两个场景都核对丢失回复后的原回执、首个新页前再次断管、旧窗口与 ACK 拒绝、真实 ACK 和结构性错误后的停用。宿主对账由 `tests/test_native_queue_recovery_lifecycle.py` 覆盖。

恢复基线的负例已确认，同一个 ACK 序号在两个世代均获准。此运行的夹具和 DLL 源码提交均为 `72788b2291dcd10ab652d6aabe24e4983cce7b41`，其中 DLL 源码沿用 `805939a`。 [托管 Windows 基线回执](https://github.com/ChildeRolando/ArkDPS/actions/runs/46911974861)

## 验收

日常开发按 [开发代理指南的本地验收规则](../AGENTS.md#运行与验收) 选择专项检查。下面的命令用于交互式验收，优先在隔离的 Windows CI 中运行。`--offline` 和独立的 state 目录只隔离游戏连接和数据，脚本仍会占用当前 Windows 桌面的鼠标。

```powershell
python acceptance/verify_wpf.py --output runtime/wpf-source
python acceptance/verify_wpf.py --bundle runtime/packages/<解压目录> --output runtime/wpf-bundle
python acceptance/verify_wpf_package.py runtime/packages/<构建包>.zip --output runtime/package-validation
```

`verify_wpf.py` 驱动真实 WPF 与真实 stdio 握手，覆盖合成历史、四套皮肤热切换后的历史搜索与连接设置输入框选区、HUD 几何/锁定/透明度恢复、
历史页进入自动刷新与归档后自动更新、事件不可用原因与恢复入口、PNG 导出和新进程重启恢复。
`verify_wpf_package.py` 在新目录验证清洁解压、载荷摘要、使用包内 Python/.NET 运行、v1 → WPF v3 布局迁移和 WPF 重启恢复。
WPF 验收用模拟 GitHub 响应检查版本、下载入口和网络错误。

`verify_hot_update.py <当前ZIP> <新版ZIP> --layered-target <增量ZIP> --legacy-source <rc.48 ZIP> --output <目录>` 使用真实标准便携包和模拟 GitHub 响应。验收覆盖已发布的 rc.48 下载完整包并经原入口再次启动、仅提供完整资产时更新、同时提供两种资产时只下载增量 ZIP，以及本机共享文件不匹配时下载完整包。主进程回执记录实际请求的资产及读取字节数，验收还会按发行清单比对新版载荷，检查 worker 握手、设置与战绩。新版启动失败、旧版退出失败、切换中断和摘要不匹配也分别验收。

**这些都是明确标注的合成数据。** 私有窗口接收点击不是 MuMu/游戏接收点击；物理托盘图标不可定位时回执明确
`NOT VERIFIED`。混合 DPI 与实机项仍以独立验收为准，不得把离线回执当作实机通过证据。

## CI

`.github/workflows/windows.yml` 在 Windows runner 上：安装固定依赖 → `tools/prepare_windows_ci.py` 设定隔离桌面 →
全量 pytest → 构建 WPF → 生成便携候选 ZIP → `verify_wpf.py` → `verify_wpf_package.py` →
下载并校验已发布 rc.48 的 SHA-256 → 构建更高版本号的验收包并运行 `verify_hot_update.py` → 上传私有候选 artifact。rc.48 和更高版本号的验收包留在 CI 工作目录，候选 artifact 包含本次候选的完整包、增量包及验收回执。

Windows 作业检出完整提交历史，供固定旧版与当前版的回放对照。先在隔离桌面运行 WPF 源码交互验收，再运行耗时较长的全量回归和打包。作业预算为 55 分钟，覆盖全量回归、原生编译检查、两次便携包构建以及完整包、增量包、rc.48 的热升级、重启和回滚矩阵。达到作业时限而中断的场景保留为未通过；只有对应候选的热升级步骤成功且 `runtime/update-validation/receipt.json` 完整，才能作为该矩阵的通过证据。

### 更新系统联合候选（ARK-61）

合并后的程序更新说明、独立素材快照与游戏维护流程以同一候选提交验收。Windows CI 显式检出 PR 的 head；`ARKDPS_CANDIDATE_SHA` 同时用于包清单、热升级、素材读取夹具、维护矩阵及 artifact 名称，不能将旧票或另一提交的通过回执并入本次通过。

在上文包级与交互验收全部完成后运行：

```powershell
python tools/verify_update_system.py --base-directory runtime/ci-build --target-directory runtime/ci-update-target --hot-update runtime/update-validation/receipt.json --regression runtime/ci-regression --head $env:ARKDPS_CANDIDATE_SHA --output runtime/update-system/receipt.json
```

联合入口复用发行校验器，重新读取完整/增量 ZIP、逐文件摘要、说明旁路文件和校验文件，核对素材清单/构建回执版本、来源及许可文件。输出记录候选 SHA、正式候选与 `999.0.0` 测试目标的包摘要、说明来源、素材版本与来源、原回执摘要及未覆盖项。门禁同时核对完整/增量下载的资产顺序和实际字节数、共享层不匹配路径及目标摘要、rc.48 的离线和未读确认、所有成功场景的重启结果/版本和通知状态，以及中断后的旧版成功身份；仅有场景名称或通过标记不足以通过。窗口共享校验器验证安装前和安装后标题的真实源/目标区间，安装后允许产品已有的「本次更新 · 」前缀。持久通知的 `Snapshot.From`、`Snapshot.Target` 须匹配源/目标包；安装成功及重启两侧的 `LastSuccess` 与当前通知 `Release` 必须同时匹配目标版本和目标 ZIP 内原始 `metadata/release.json` 的 SHA-256，同版替换包或源包摘要不能充作目标身份。旧父来源固定为 rc.48，且 `CurrentVersionOnly` 必须为 false。即使窗口和重启回执彼此一致，错误区间或清单身份也会被拒绝。缺输入、不同候选、缺场景或摘要不符均失败，不留下先前成功的输出文件。

rc.48 只免除安装前新夹具窗口；新版仍须输出实际离线窗口观察，并保存为热升级回执的 `notes_windows.after`，核对渲染/可见标记、正文、状态、快照及 rc.48→目标版标题。失败和旧进程退出失败场景必须提供 `upgrade_history`：`LastSuccess` 保持源包版本及清单摘要，且仅保留该源包的单条未读本版通知，快照 From/Target 均为源版本；不能只凭 `rolled_back` 和只读标记判定没有虚报升级成功。这些校验同时用于包级入口及联合门禁。

成功通知的 `Snapshot.Sha256` 必须匹配目标 ZIP 内已校验说明文件的摘要；区间内的版本、完整正文（含合法的 null 缺口）、撤回标记及 `Published` 逐版对账该产物。已知发布日期来自已验证公开目录的 `published_at`，按 UTC 时刻比较并以 UTC 日期核对窗口标题；缺正文和撤回版同样不能漏日期、改日期或使用无时区时间。当前模拟 Release API 未提供目标版发布日期，因此目标版日期应为 null，不能用回执自报日期补齐；若可信目标元数据提供日期，也须对账。前后窗口都须实际呈现每版标题、正文或缺失占位及全部缺口，不能仅凭非空文本或彼此一致的快照通过。中断重启复用失败回退的源包身份与单条未读本版通知约束，不能增加目标成功通知或丢失原通知。

另外八个恢复、降级和重装场景必须提交实际结果及持久状态：损坏运行时恢复保留成功身份、安装身份及通知；手动降级仅将成功基线改为源包，保留通知并证明只读。同包重装、同版替换和较低合法目标须产生新的安装身份和未读通知，保留原通知，区间从实际恢复源版本开始；替换候选同时记录包与清单摘要。各自重启只能确认新增通知，不得重复创建、改变正文或重置其他通知。包级入口与联合门禁使用同一状态转换校验器；空结果、只读失败和未确认未读均不计入 21 场景通过。

说明缺口从已验证目标说明的 `missing` 与缺正文项推导，未知区间按实际来源版本裁剪；持久快照不得漏报、增添或改写缺口，相应窗口须显示「部分版本的更新说明暂不可用。」。窗口观察保存 `rendered_blocks`，由实际 FlowDocument 逐段读取，依次核对缺口、版本标题（含撤回与日期）及所属正文，再对账全文。只在全文找到标题和正文不能证明分组正确。

两个变体恢复场景的 `package_evidence` 使用相对热升级回执目录的路径，保留实际变体 ZIP、安装后的原始清单和说明副本；CI artifact 同时收集这些材料。门禁重读 ZIP、校验逐文件摘要，并将安装清单与 ZIP 原始清单逐字节比较，通知的说明摘要也必须匹配实际安装说明。联合 JSON 的 `recovery_packages` 记录这些相对路径、摘要和大小；正式测试目标的 ZIP 或说明摘要不能代替变体身份。

维护矩阵索引的 `candidates` 保存相对各报告目录的素材清单路径。下载复验从该路径读取完整随附快照，重新核对清单摘要和快照版本；原始报告及其中的 CI 绝对路径保持不变。专项回归将整份证据移到另一目录后复验，确保交付无需原运行器目录。

| 验收范围 | 实际证据与边界 |
| --- | --- |
| 完整/增量一致交付 | 两组包沿用 `verify-candidate`，说明、素材与全部载荷均按清单摘要核对。测试目标使用独立说明夹具，不进入公开历史。 |
| 新/旧父更新器、前后同区间 | 热升级 21 场景；新父通过产品更新通知的实际按钮事件打开说明窗口，等待说明请求及窗口渲染完成，保存窗口实际接收的区间/逐版快照、呈现正文、状态及截图（`process-*.preview.json/png`），与新版就绪后的离线窗口（`process-*.offline-notes.json/png`）和持久通知逐字段比较。门禁拒绝缺少窗口证据、正文或状态不一致的回执。公开 rc.48 无安装前新夹具接口；升级后的新版离线窗口仍须保存并核对可靠区间、正文及重启后的未读确认，不要求旧父提供新字段。 |
| 未读、裁剪、失败与回退 | 同一热升级回执记录离线正文、未读恢复/确认、重启、降级只读、同包重装、替换包和较低合法目标；失败、旧进程退出失败、坏摘要及中断保持各自结果。连续未读和目录裁剪另由 WPF 无窗口生命周期检查覆盖。 |
| 素材独立变化与共享层 | 七组真实无窗口更新器/读取器用例覆盖相同、名称、头像、关卡、坐标、缺失、损坏。其 ZIP 使用自有运行时替身，单独标注 scope，不冒充正式便携包；打包使用实际检出的候选 SHA。联合门禁以传入的候选身份独立核对完整和增量包的 `metadata/release.json`，再核对包内说明的目标 head/版本；外部回执标签或包内清单不能充作候选身份来源。重启读取与 PNG、包摘要随回执保留。 |
| 维护完成与发布分开 | 固定合成布局运行真实素材接口与检查子进程；纯资源更新完成，上游滞后保留旧素材且覆盖未证实，未知布局及必需检查退出 7 均阻断。四份报告、日志和候选快照摘要可复核。 |
| 展示、统计与归档 | `tests/test_game_assets.py` 与包级投影覆盖实时/历史、多玩家 owner、PNG/JSON、首领分类、数值和归档不变；素材 warning 不进入用户提示，既有运行故障提示仍保留。 |
| 隔离 Windows | 交互与真实便携包启动只在 Actions runner 上执行。本地仅运行专项回归、WPF 构建及无窗口读取器。 |
| 可审阅交付 | `windows-wpf-candidate-<head>` 保存联合 JSON 和原始证据。通过状态仅为 `PASS_OFFLINE_UPDATE_SYSTEM`，审阅为待审、发布为未发布；实际公开发行仍走既有草稿/发布回执。 |

维护矩阵中的布局和游戏资料为明确的合成输入，不证明真实游戏布局、最新上游资源、实机对局、性能、混合 DPI 或物理托盘交互已验收。日常专项测试不会自动生成完整联合通过回执；只有同候选的所有输入可用且联合入口成功时才可引用该结果。

### ArkPie 终局续接

相关 PR 会运行 [Windows native terminal handoff](../.github/workflows/windows-native-terminal-handoff.yml)。它用 PR 的夹具和 ARK-32 的固定恢复基线构建并测试自有进程。复核其他恢复候选时，在 Actions 手动运行该工作流并填写完整 `candidate_sha`。

执行器用 `gh pr checks <PR>` 找到 `terminal-handoff` 的运行链接，再用 `gh run download <RUN_ID> --name native-terminal-handoff` 取回夹具提交、恢复提交、DLL 哈希、JSON、标准错误和退出码。回填对应运行链接及实测结果。退出码 `0` 证明产品夹具通过。首个完成查询为 `995` 时取消已完成，为 `996` 时观察到了仍在途的旧 I/O。

同一回执也包含 `single`、`multiple`、`late-shared` 的独立 JSON、标准错误和退出码。对照四个时点时使用各例的 `terminal_ms`、`recovery_attempt_ms`、`old_io_completed_ms` 与 `first_next_sample_ms`，时间以该例的单调时钟起点计。

### ArkPie 恢复候选包

用 `gh workflow run windows.yml --ref <候选分支> -f arkpie_recovery_validation=true` 构建并验收同一便携 ZIP。Windows CI 从完整 ZIP 取出 ArkPie DLL 和构建清单，核对发行清单的源提交及包内 Python 观察器与候选源码的一致性，然后运行 `terminal-handoff`、`shutdown-receipts`、`queue-recovery`、`transport-recovery` 和 `replay-recovery`。

`replay-recovery` 在自有进程中触发普通回调异常、空值异常、不可格式化异常、部分追加后异常、有效原生数据的 VM 复制分配失败，以及业务吞掉同类分配异常，验证队列换代、真实 ACK 与丢弃下界、旧窗口失效、同进程新事件和两次断管续接。分配案例使用实际 512 MiB QuickJS 堆上限和有效采集字节，原生复制失败后才释放测试填充。另一个 `dispatch-entry-vm` 案例在 packed record 构造前真实耗尽 VM 堆，要求业务回调未进入、原生异常身份可验证，随后沿同一钩子换代并继续确认新事件。真实原生读取边界违规继续验证为致命故障。此夹具验证包内 DLL 的恢复路径，实机异常的具体触发条件仍需对应日志证据。

同一开关还运行原生引擎审计门禁，从固定摘要的离线缓存重新编译 QuickJS，执行 58 项受控回放、8 项采样发布、四组 QuickJS 属性及资源身份测试、四组生产 JS 百轮生命周期测试，以及配置分配回滚测试。58项包括原生provider异常身份与识别时堆快照、worker诊断节流/失败隔离/旧世代快照、请求转换异常的JS值释放、同记录继发错误及结构负例和首次reset失败诊断。结果在 `ci-native-engine-audit/` 中保留源码摘要、实际执行回执、日志和配置测试的 JUnit 结果，配置测试必须实际通过，跳过不算通过。包内队列套件另以真实 257 层调用和 17 个存活线程验证容量换代后的正常返回与继续收集；管道套件覆盖首次恢复选择回包丢失后的认证续接。

`windows-wpf-candidate-<sha>` 中的 `ci-recovery-validation/<suite>/results.json` 记录相同的包摘要、DLL 摘要、候选提交和各用例的退出码。回执对应隔离进程。实机验收保留候选目录，用同一游戏进程连续执行两局和长暂停，核对下一局首批事件、实时统计与战绩。

非调试运行也记录低频 `native_source_diagnostics`。同一来源按PID/出生时间和当前queue epoch识别；`vm_memory`、`retained_state`另保留实际测量时的sample ID与queue epoch，不能把旧缓存值当作换代后新测量。开放采集前可以获取一次完整堆基准。采集期间每 10 秒至多更新一次分配器用量和业务留存计数，遇到积压会推迟。此时 `vm_memory.available=false`、`allocator_only=true` 表示只测得分配器用量和限额，对象数等未测项省略。内存保护使用独立采样。新日志分段在头部后保留最近一份已验证诊断和恢复累计计数，较早片段轮转后仍能判断是否恢复过。

记录的 `utc` 是宿主发布诊断的时间，VM的实际采样时刻仍为 `sampled_at_qpc/qpc_frequency`。最近原生/管道失败摘要各自保留首次观测的epoch和UTC；重复发布不刷新原故障归属，换代后的checkpoint也不能把旧首因冒充新世代故障。

`runtime_failure.provider_failure` 保存有限转换操作、首个原生异常类型、ticket/lease nonce；真实内存或栈资源错误可带识别当时的 `malloc_size`，它不是分配峰值。实际ZIP内回放夹具同时核对健康期VM快照、provider真实OOM首因和finally释放填充前的堆占用，随后验证同钩子恢复与原ACK约束。完整大局的VM趋势、覆盖/战绩对账和受控断管仍需用户实机验收；收口条件见[恢复合同](arkpie-recovery-protocol-plan.md#完成判据)。

### 实机受控断管

`368a14b` 原始便携 ZIP 没有断管按钮，也没有随包的触发脚本。独立入口为 [trigger_native_pipe_disconnect.py](../tools/trigger_native_pipe_disconnect.py)；它不修改便携包、DLL、来源程序或恢复协议。可将 Python 脚本及[命令入口](../tools/trigger_native_pipe_disconnect.cmd)复制到已解压的 `ArkDPS-1.0.0-rc.56-win-x64` 文件夹旁；命令入口亦可接收已解压的 `ArkDPS` 根目录作为首个参数。

默认只检查目标；添加 `--disconnect` 才触发一次实际断管：

```powershell
& '<ArkDPS根目录>\python\python.exe' -I tools/trigger_native_pipe_disconnect.py --package-root '<ArkDPS根目录>' --disconnect
```

先正常采集并开启「调试模式」，在实际战斗产生事件时运行一次。保持游戏与 ArkDPS 都不重启，继续战斗15–30秒，不点击暂停、停止或手动重连。记录必须同时证明管道恢复成功及其后的真实新事件、ACK和同一来源；注入成功不等于恢复通过。准备阶段没有新事件时延后判断，不将其误报断流。

工具从新鲜来源诊断、已配置游戏路径、精确候选Python路径及已校验staged DLL确定目标，拒绝不唯一、身份变化或过期目标；不读取认证token。它只复制服务器管道句柄，在本地副本调用[DisconnectNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-disconnectnamedpipe)，随后仅释放自己的资源，不使用 `DUPLICATE_CLOSE_SOURCE`，也不发送stop。元数据查询限制在自己的有界子进程内，超时不试断其它管道。Windows会丢弃管道内未读字节，续读及真实ACK边界由产品原有恢复协议保证，不能宣称传输字节无损。

## 许可与分发边界

完整本地许可和上游来源见 `LICENSE` / `THIRD_PARTY.md`，非 MIT，包含非商业限制。
头像仍属鹰角；不能将其学术/交流来源说明解释为任意商业分发授权。候选随包保留 .NET、Python、Frida 与
typing_extensions、QuickJS、MinHook 和 nlohmann-json 的许可文本到 `licenses/`。Tcl/Tk 与 PyInstaller 文本随封存归档保留，不再进入分发。
ADB、MuMu、游戏客户端和 MAA 由各自的渠道提供。未签名程序可能被 SmartScreen 提示。不要指导用户关闭安全防护。
