# 来源与修改记录

上游：Tim23333/Arknights_timer

URL: https://github.com/Tim23333/Arknights_timer

固定提交：5734c30bf54780056ff758505380322c0cf519fe

许可：Tim23333 Non-Commercial Software License Version 1.0，完整文本保存在本目录及 vendor/ark-source/LICENSE。本地衍生代码按该许可分发；没有另行宣称 MIT 授权。

保留：tools/enemy_health、tools/deploy_tracker 中采集相关 Python 模块，tools/game_data.py、tools/runtime_log.py 等支持文件，android_arm64 偏移、干员名称表、上游数据 manifest。数据只包含本工具需要的子集，不能用来运行上游完整应用或证明 manifest 全量文件齐备。

上游源码修改：vendor/ark-source/tools/enemy_health/memcore.py 将设备端服务目录改为 /data/local/tmp/ark_dps，推送前创建目录；监听只绑定 127.0.0.1；服务版本变化时只停止本工具端口的 nc，不停止其他端口的服务。

ARK-6 退出修复使同文件的进程查询要求设备侧 `pidof` 状态标记，拒绝将 ADB 故障的空输出当成已确认无游戏进程；查询失败继续抛错。

设备端二进制：从随附 tools/enemy_health/memsrv.c 用 Zig 0.14.1 在本机重新编译，目标 aarch64-linux-musl，静态链接、-O2。命令：

```
python -m ziglang cc -target aarch64-linux-musl -static -O2 -o memsrv memsrv.c
```

新增：collector.py 的伤害专用守卫事务、身份/版本校验和关闭清理；metrics.py 的游戏时间 DPS；app.py 的独立置顶窗口与本地导出；tests、启动脚本和文档。

本原型不代表原作者认可或提供维护支持。

## GUI 干员头像

联合候选验收沿用下述来源与权利声明，不引入新素材来源。`tools/verify_update_system.py` 将包内素材清单的来源锁、素材版本、逐文件摘要和构建回执与同一候选提交关联；维护矩阵的自有图像及合成布局另标 scope，不作为游戏资料授权、最新覆盖或实机验证的证据。完整/增量包保留原许可文件，公开发行继续由维护者审阅。

`assets/portraits/normal.png` 和 `muted.png` 包含 468 个干员的基础头像。应用名称目录补充了卫戍干员「暴躁铁皮」，构建图集时也使用该目录。
来源为 [yuanyan3060/ArknightsGameResource](https://github.com/yuanyan3060/ArknightsGameResource/tree/62fe51e6cd7faa5c1698e05f8cf63ed61cf6a7ac/avatar)，
固定提交 `62fe51e6cd7faa5c1698e05f8cf63ed61cf6a7ac`。该仓库声明静态资源版权属于
Arknights / 上海鹰角网络科技有限公司，仅用于学习与交流；游戏素材不重新声明为本项目自有素材。
本项目未使用其程序代码。保留原权利归属，不代表游戏厂商认可本工具。

`assets/updated_portraits/` 另收录莫菲丝、初旬、罗兰和阿米娅的近卫、医疗形态。
这五张头像取自[同一素材库的固定提交](https://github.com/yuanyan3060/ArknightsGameResource/tree/37fea2c1be8dc6a6d0fbcccd2bc955e8f2871fa4/avatar)，沿用上述权利声明。
干员名称与默认头像对应关系取自[国服数据表](https://github.com/Kengxxiao/ArknightsGameData/tree/9aeb1e8b025ba6719a299dd915161b92a989af3e/zh_CN/gamedata/excel)中的
`character_table.json`、`char_patch_table.json` 和 `skin_table.json`。两种转职形态的显示名附加职业，头像采用对应的默认形态。

既有 `assets/portraits/manifest.json` 记录原始 PNG 的 SHA-256、源提交、图集坐标及图集摘要。
重建由 [素材更新入口](docs/mumu-update-sop.md#生成展示素材候选)统一处理。工具用 Pillow 将锁定的基础头像缩为 48×48，
生成原色与灰度图集。WPF 离线读取素材快照的图集。
替换部分头像时，保留条目所用的旧图集仍沿用其来源；过滤后的索引另以内容摘要命名，
原索引的路径及输入摘要保留在来源记录中，新头像单独绑定本轮锁定输入。派生索引不改变素材版权或许可。

## GUI 敌人图鉴

`assets/enemy_portraits/normal.png` 和 `muted.png` 包含同一固定提交
`62fe51e6cd7faa5c1698e05f8cf63ed61cf6a7ac` 的 1855 个敌人图鉴头像，来源为
[yuanyan3060/ArknightsGameResource](https://github.com/yuanyan3060/ArknightsGameResource/tree/62fe51e6cd7faa5c1698e05f8cf63ed61cf6a7ac/enemy)；
`assets/enemy_portraits/manifest.json` 记录每个 `enemy_*` 原始 PNG 的 SHA-256、图集坐标与摘要。
`vendor/ark-source/game_data/catalogs/enemy_names.json` 与 `enemy_handbook.json` 来自同一份
`gamedata/excel/enemy_handbook_table.json`。素材更新入口只提取名称、图鉴编号和描述。
公开版及没有记录分类版本的历史仍使用既有图鉴的 `enemyLevel`。
私有 C8 新采集的首领筛选另用[国服敌人图鉴固定版本](https://github.com/Kengxxiao/ArknightsGameData/blob/9aeb1e8b025ba6719a299dd915161b92a989af3e/zh_CN/gamedata/excel/enemy_handbook_table.json)，
原件 SHA-256 为 `fac8ac3c16498f599bec979ec781e556c3879972d8cb0ee53c03586f56dfe625`。
用 `python tools/build_enemy_ranks.py INPUT --sha256 SHA256` 抽取完整的 ID 和等级映射。
派生数据保存在 `vendor/arknights-game-data/enemy-ranks/`，文件名为内容摘要。
后续版本保留旧快照，现有战绩和回放继续使用原分类。
素材版权归 Arknights / 上海鹰角网络科技有限公司，仅用于学习与交流，不重新声明为本项目自有素材。

干员、召唤物和装置名称可从 [Kengxxiao/ArknightsGameData 的国服角色表](https://github.com/Kengxxiao/ArknightsGameData/blob/6f63c14e27b847ef74b53b00fe51fc322b3cd7ff/zh_CN/gamedata/excel/character_table.json)按原生 ID 提取。
装置头像来自素材库固定提交的 [avatar 目录](https://github.com/yuanyan3060/ArknightsGameResource/tree/62fe51e6cd7faa5c1698e05f8cf63ed61cf6a7ac/avatar)。候选清单将图集节点追溯到独立锁定的源图摘要，缺少对应头像时使用名称徽标。
上述固定角色表未提供地图 NPC。维护者可提交有版本、摘要和权利归属的 NPC 展示表及头像，或沿用素材回退规则。

ARK-6 生命周期接入补入同一固定提交 `5734c30bf54780056ff758505380322c0cf519fe` 的 `tools/stage_global_state/memory.py`，保留其有界精确只读实现；包入口精简为该子集的说明，不导入未随附的 Timeline 应用。`tools/enemy_health/battle_lifecycle.py` 的读取结果增加已读取的原生 `state` 字段，供产品区分初始化、运行和结束，并增加经过对象类型及字符串槽稳定性校验的可选 `LevelData.levelId` 元信息；其余单例与场景读守卫保留。未验证的胜负、演习和退出原因不推断。新增产品观察代次、队列交接及视图契约位于仓库根目录 `battle_lifecycle.py`，没有复制上游完整应用。

## 关卡名称目录（ARK-26）

既有 `vendor/ark-source/game_data/catalogs/stage_names.json` 数据来自 [Kengxxiao/ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData)
固定提交 `6f63c14e27b847ef74b53b00fe51fc322b3cd7ff` 的 `zh_CN/gamedata/excel/stage_table.json`、`roguelike_topic_table.json` 与 `zone_table.json`。
更新入口在解析前逐文件核验锁定的 SHA-256，并在候选中保留来源版本、输入摘要和权利归属。上游数据来自游戏客户端解包，
版权归 Hypergryph / 上海鹰角网络科技有限公司，仅用于学习与交流。本项目未使用其程序代码，也不代表游戏厂商认可。
运行时通过 `assets/game-assets.json` 核对关卡目录、单位名称和图集版本。

完整包始终携带一份经素材模块校验的目标快照、图集及本来源声明；可选维护候选保留其锁定来源、输入摘要、权利归属和已审核修订依据。包内 `collector/game-assets-build.json` 记录实际采用的素材版本、覆盖与旧快照/最小空库回退；发行清单覆盖所选素材和许可文件的摘要。素材候选不会覆盖首领分类等统计来源，旧/部分素材的构建成功也不表示素材已最新。增量只有在安装文件逐项匹配目标摘要时复用图集，否则回退完整包；不会把旧头像的来源声明当作新素材的授权或覆盖证明。

本轮来源确认旧人工修订时，两份依据均保留在该字段的来源引用中。当前格式快照内有实际展示值的字段必须有有效来源引用，即使该字段未列入预期覆盖清单；当轮格式来源须通过与更新输入相同的提供者、路径、版本、摘要和权利声明校验，且状态明确为已验证。缺少可用状态不会将当轮来源转为旧来源；既有聚合来源及已审核修订按其原格式保留溯源，不能替代当轮来源锁，缺字段的候选按坏候选回退。

沿用旧聚合来源时，原始路径的输入 SHA-256 随快照保留在 `inputs` 中；仅当同路径文件仍在快照且摘要已验证时，才可使用文件表补足。摘要缺失、无效或与同路径成员冲突均拒绝候选，不以新的序列化目录摘要冒充原始输入摘要。

当前格式的修订展示值由更新接口写入目录并绑定审核来源，不能在打包时以额外 `unit_overrides` 替换名称并沿用旧值的来源或合成依据。旧格式已审核修订保留兼容；经接口转换后与新资料一同交付。构建维护回执也从已验证的预期 ID 补足缺项，未收录关卡继续按可读短码显示，不将缺项解释为来源授权或覆盖证明。

关卡冲突告警须保留锁定来源、问题及与最终映射一致的实际回退。五类单位的名称、头像及分类冲突也按类别/ID 与覆盖表对账，并校验字段来源和实际旧名称/原生 ID、旧头像/占位回退，目标清单外的冲突同样保留维护告警。覆盖表漏报告警、告警来源无效或虚报回退的候选不随包交付；旧快照或最小空库回退写入构建回执，不把保留的旧素材标为本轮来源已核实。

单位冲突证据按类别、ID、字段和冲突代码记录，未产生最终值的冲突也保留；同一 ID 的另一字段告警不能代替缺项。分类冲突中未采用且不可用的头像引用，仅可与同字段来源失败及实际回退回执一起保留，用于说明被拒提案；不作为已采用素材的来源或授权证明。所选名称、头像及已核实的新关卡仍各自绑定有效来源，局部降级不会丢弃其余已核实资料。

本轮核实由素材更新接口按最终字段记录，并绑定目标身份、展示值摘要和所选来源；旧来源可追溯不等于旧别名在本轮得到确认。当前格式须携带逐类别覆盖，即使预期 ID 全部未知也保留冲突集合；缺失或退回旧格式的覆盖声明不能隐藏冲突告警。打包拒绝核实状态、绑定证据或覆盖结构不符的候选，实际回退记录不进入用户提示。


## 孤星界面字体

[Barlow Semi Condensed](https://github.com/google/fonts/tree/3218ae2acc5bce7ccd97c477965b5b4094241fb0/ofl/barlowsemicondensed)
与 [IBM Plex Mono](https://github.com/google/fonts/tree/2e5fa2e951237b6ae65f705693d12ca76a7f78c8/ofl/ibmplexmono)
随 WPF 客户端分发，各含 Regular、SemiBold、Bold 三个未修改字重。两者均采用 SIL Open Font License 1.1，
原许可与版权声明保存在 `Assets/Fonts`，并随 Windows 便携包发布。

## Windows 桌面运行时分发（ARK-19）

`tools/package_windows.py` 从官方 Python.org HTTPS 地址取得 CPython 3.12.10 embeddable x64，并使用固定 SHA-256 核验。原始 `python/LICENSE.txt` 保留在分发目录。自包含 .NET 10 / WPF 产物随包分发，保留 .NET `LICENSE.txt` 与 `ThirdPartyNotices.txt` 于 `licenses/`。标准便携包保留 PyPI `frida==17.26.1` wheel 的 `dist-info/licenses/COPYING` 及元数据，同时带有 [Frida 17.26.1 官方 Android x86_64 服务端](https://github.com/frida/frida/releases/tag/17.26.1)及对应 [frida-core 许可文本](https://github.com/frida/frida-core/blob/17.26.1/COPYING)。上游许可为 wxWindows Library Licence 3.1。`--without-events` 生成无 Frida 的累计快照版。ADB 由模拟器提供。

## PC 和 MuMu 原生事件运行时

`native_pc/native_event_runtime/build.py` 使用 [QuickJS 2025-09-13](https://bellard.org/quickjs/)（MIT）、
[MinHook 1.3.4](https://github.com/TsudaKageyu/minhook/releases/tag/v1.3.4)（BSD 许可，含 HDE 声明）和
[nlohmann/json 3.11.3](https://github.com/nlohmann/json/tree/v3.11.3)（MIT）。构建期下载源档，固定 SHA-256 核验；
原许可文本与来源摘要随 `ArkDPS.NativeEvents.dll`、构建清单、运行时源码与补丁一同进入标准便携包。加载前核对各文件与发布清单的摘要。

[Android ARM64 构建](mumu/native/build.py)复用同一份 QuickJS、补丁和 nlohmann/json 源文件。Android 组件使用 NDK r25c（25.2.9519653）静态链接 C++ 运行库。原始 NDK 许可声明以 `licenses/Android-NDK-NOTICE.txt` 随事件包分发。构建清单和发布清单均记录其 SHA-256。MinHook 仅用于 PC ArkPie 入口。

QuickJS 带有本地[资源恢复补丁](native_pc/native_event_runtime/quickjs-2025-09-13-autoinit-retry.json)：内建属性构造失败时保留可重试状态，未发布的部分值在失败时释放；每个上下文预分配内存与栈耗尽异常，原生端按对象身份识别，避免错误构造再次耗尽内存后失去原始故障类别。补丁同时约束 C 源码与头文件的固定版本、原始摘要及唯一替换片段，摘要随构建清单记录；上游许可原文保留不变。[故障范围与验证记录](docs/arkpie-recovery-protocol-plan.md#ark-37-全失败路径作用域复核2026-12-03)。

## 已封存的 ARK-14 旧 Tk 候选运行时

旧 PyInstaller + Tk 候选（CPython 3.10.10、Tcl/Tk 8.6、frida 客户端、typing_extensions、PyInstaller bootloader）
已于 ARK-27 封存，构建工具、`release.json` 与 Tcl 许可原文归档在 `archive/legacy-tk/`，不再随任何产物分发。
来源与历史许可说明保留在归档目录与 git 历史中；当前分发只包含 WPF 自包含运行时、CPython 3.12.10、
可选 Frida 17.26.1 客户端及 .NET 许可，见上节。完整 Windows 包还包含官方 Windows x64 Gadget 17.26.1，压缩包与 DLL 的摘要在 `tools/frida_gadget_asset.py` 固定，发布清单记录来源。`vendor/frida/COPYING` 保留该固定版本的 wxWindows Library Licence 3.1 原文，随组件分发。`--without-events` 排除 Gadget。

Tcl 8.6.12 原文（归档）取自 https://github.com/tcltk/tcl/blob/core-8-6-12/license.terms ，
本地原始文本 SHA-256 `c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16`。
Windows ZIP 不包含 MuMu、ADB、游戏客户端、MAA、Pillow 或 pytest。上述链接仅为来源说明，不表示厂商背书。
