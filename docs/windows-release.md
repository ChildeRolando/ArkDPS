# Windows WPF 便携包构建与发布验收

产品 UI 只有 WPF（`desktop/ArkDPS.Desktop`）。Tk 面板已封存，其构建、自检与 ARK-14 发布记录整体归档在
[`docs/archive/legacy-tk/windows-release-ark14.md`](archive/legacy-tk/windows-release-ark14.md)，不再产出、不得运行，
也不得作为当前候选的验收证据。决定与日期见 [ADR 0005](adr/0005-seal-legacy-tk.md)。

## 状态与权威来源

Windows x64 便携包的已发布版本和各版说明见 [GitHub Releases](https://github.com/ChildeRolando/ArkDPS/releases)。

便携包的清单位于 `metadata/release.json`。清单记录发行版本、源提交 `head`、载荷文件的逐文件 SHA-256、协议和运行时版本。启用应用内更新的标准包还包含 `update_protocol: 1`。复核时记录源提交、ZIP 摘要、命令、原始日志和截图。

## 下载与更新

适配环境、解压与启动步骤见 [README](../README.md#下载与启动)。可用 `Get-FileHash <zip> -Algorithm SHA256` 对比随包发布的 `.zip.sha256` 文件。验证未发布的候选时，从对应提交的 CI 运行下载 `windows-wpf-candidate-<sha>`。

支持应用内更新的标准便携版启动后会在后台检查并下载新版，设置页也提供「检查更新」。下载完成后，用户可点击「重启并更新」确认切换。下载优先使用 GitHub Release 的增量 ZIP（`ArkDPS-<版本>-win-x64-update.zip`）：只含 WPF 应用层与 worker 载荷，Python 运行时、Frida 组件、游戏头像图集与 .NET 运行时从本机已安装版本的对应文件复用（逐文件 SHA-256 校验后才复用，最终仍按包内清单校验完整目录）。增量包失败时自动回退下载完整 ZIP。发行页同时发布两种资产；先卸载全部旧版本或增量清单不可复用时走完整包。先按 GitHub API 提供的 SHA-256 校验 ZIP，再按包内清单校验解包后的文件。稳定版只接收稳定版本，预发行版可接收更新的预发行版或稳定版。手动下载入口仍指向对应的 GitHub Release。

### 观察者

标准便携包内置 PC ArkPie 组件，以及 [Frida 17.26.1](https://github.com/frida/frida/releases/tag/17.26.1) 的 Windows 客户端、PC Gadget 与供 MuMu 12 x86_64 Android 使用的设备端服务。观察者默认开启。MuMu 在选定实例、客户端构建通过校验且游戏完成初始化后，自动准备并启动包内服务；已有可用服务时复用。PC 需要先启动 ArkDPS，再正常启动游戏，在设置页确认自动就绪。首次准备使用本地包内文件，无需联网或手动下载。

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

构建器先验证「HEAD 精确 + 工作区干净」，构建并核验 ArkPie DLL。WPF 发布为根目录下的单文件应用，使用 `collector/dotnet` 中随所选 SDK 分发的同补丁版本 .NET 运行时。应用启动器只搜索该相对路径，发行清单记录运行时版本与文件摘要。根目录布局兼容 rc.48 的更新器。构建器还会解包固定 SHA-256 的
CPython 3.12.10 embeddable 运行时、下载并核验固定的 Frida 17.26.1 wheel、PC Gadget 与 Android x86_64 服务端，核验生成 EXE 的管理员 manifest，然后按 `BACKEND` 白名单复制
worker 源码与资源。`BACKEND` 不含任何 Tk 模块，构建结束前还会断言包内 manifest 不存在
`tkinter` / Tcl / Tk 文件，并用包内 Python 执行 `import desktop_bridge` 且断言 `"tkinter" not in sys.modules`。
标准事件包同时产出增量 ZIP（`-update.zip`，仅 WPF 应用层、worker 载荷与完整清单）。分层更新校验要求 `metadata/release.json` 中的 `update_executable` 为 `"ArkDPS.Desktop.exe"`，且 `update_shared_paths` 为非空数组。数组列出从已安装版本复用的路径（Python 运行时、Frida 组件、头像图集、.NET 运行时与设备端服务许可），每项都必须是清单文件列表中的有效共享层路径。

已发布的便携包使用 `ArkDPS-<版本>-win-x64.zip` 命名，RC 在 GitHub 标为预发行。复现某个发布包时，切到该版本的构建提交，再按该提交的构建器参数与清单格式操作。构建器可用 `--version` 指定包版本。

`requirements-test.txt` 单独固定 pytest 与 Pillow（Python 包名 `PIL`）：后者仅用于测试中独立解码 PNG，
不是产品运行时依赖。`requirements-windows.txt` 只保留事件客户端 pin。

### PC ArkPie 事件后端

标准 Windows x64 包同时包含 Frida 与 ArkPie 事件后端。ArkPie 后端使用 `ArkDPS.NativeEvents.dll` 执行共用探针，
设置页可直接选择「ArkPie」。若遇“检测到环境存在异常”报错，选择此选项，应用设置后按提示重启游戏。
后端选择与游戏目录保存在既有连接配置中，更新继续沿用设置和战绩。

构建标准包时会自动构建 ArkPie DLL。也可显式提供已构建的组件：

```powershell
python native_pc/native_event_runtime/build.py
python tools/package_windows.py --native-hook-dll runtime/native-pc/native-event-runtime/ArkDPS.NativeEvents.dll --output runtime/packages
```

DLL 的相邻 `.build.json`、构建清单声明的全部运行时源码及 QuickJS、MinHook、nlohmann-json 三份许可均随包分发。
`metadata/release.json` 的 `native_pc_native_hooks` 记录 provider、协议、路径、摘要及受支持的客户端构建。

发行类型、ABI/载荷支持与实机验收是不同事实。新构建默认 `performance_verified=false`、`autochess_handoff_verified=false`，标准包不会因这两项未验收而拒绝加载；加载仍严格验证字面布尔、组件/构建支持及实际载荷摘要。启动测试包仍必须为 experimental 且两项均为 false。旧发布清单中的 true 可读取，但不替本次候选或当前运行提供实机性能、稳定性或卫戍交接背书；启动成功也不改写验收事实。
组件在加载前核对发布清单、构建清单和实际文件；客户端构建匹配后才启用观察。
停止观察会撤下 Hook，DLL 保留映射至游戏正常退出。

2026-11-24 的用户实机反馈只适用于当时对应构建，包含卫戍实际输出和流畅度反馈；后续源码或载荷候选需要各自的实机证据。
具体构建、历史对账与实测范围见[PC ArkPie 事件后端](native-pc-native-hooks.md)。
构建检查继续核对载荷摘要、包内 Python 和 worker 握手；交互式 WPF 检查由隔离 CI 执行。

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

### 托管 Windows 原生夹具

ArkDPS 工作区可按需触发 [Windows 工作流](../.github/workflows/windows.yml)，以固定的夹具提交和 DLL 源码提交在独立 Windows x64 runner 上取证。调用方使用已有的 GitHub Actions 写权限。此入口适用于自有测试进程、命名管道和 DLL 夹具。

```powershell
gh workflow run windows.yml --repo ChildeRolando/ArkDPS --ref codex/windows-native-validation -f native_suite=shutdown-receipts -f fixture_sha=<完整提交> -f candidate_sha=<完整提交>
gh run download <RUN_ID> --repo ChildeRolando/ArkDPS --name windows-native-validation-shutdown-receipts
```

使用触发返回的运行链接取回回执。`results.json` 记录两端实际提交、夹具和 DLL 的 SHA-256、构建退出码及每个场景的退出码和日志文件名。每个场景的 stdout、stderr 和 DLL 构建清单随回执上传。一次失败仍保留已生成的回执。

共享分支当前提供上述入口。工作流进入主分支后可改用 `--ref main`。PR #84 现有的 ARK-33 夹具固定用 `805939a93ffd4785060ee0df305ac764eb49fe09` 构建 DLL。该配对用于基线取证，新的只读诊断能力随对应实现候选验收。

| 套件 | 适用范围 |
| --- | --- |
| `terminal-handoff` | ARK-32 终局返回、续接和次局 ACK。回执单独记录取消首查，`995` 为已完成，`996` 为仍在途。 |
| `shutdown-receipts` | ARK-33 的致命首因、首回复丢失和主动停用回执，三个场景独立执行。 |
| `queue-recovery` | 队列重置的现有基线。`fixture_sha` 与 `candidate_sha` 相同，ARK-34 的连续溢出需扩展对应夹具。 |
| `transport-recovery` | 超限、同管缩页、暂停和断管恢复的现有基线。两个提交相同，ARK-35 的主动分页验收需扩展对应夹具。 |

新增夹具时，在 [套件清单](../tools/ci_windows_native_validation.py) 登记脚本和场景，并在工作流添加对应选项。将运行链接、精确配对及实际结论回填原工单。

## 许可与分发边界

完整本地许可和上游来源见 `LICENSE` / `THIRD_PARTY.md`，非 MIT，包含非商业限制。
头像仍属鹰角；不能将其学术/交流来源说明解释为任意商业分发授权。候选随包保留 .NET、Python、Frida 与
typing_extensions、QuickJS、MinHook 和 nlohmann-json 的许可文本到 `licenses/`。Tcl/Tk 与 PyInstaller 文本随封存归档保留，不再进入分发。
ADB、MuMu、游戏客户端和 MAA 由各自的渠道提供。未签名程序可能被 SmartScreen 提示。不要指导用户关闭安全防护。
