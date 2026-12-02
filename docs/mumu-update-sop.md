# 明日方舟客户端更新适配流程

MuMu 和 PC 的例行更新以构建指纹、采集布局证据和离线回归为验收依据。已验证的构建继续使用现有配置。新构建通过下面的检查后即可交付。实机对局用于按需验证运行期行为。

## 1. 识别实际构建

MuMu 从仓库根目录运行 `python tools/check_mumu_update.py`。工具查询鹰角官服 Android 下载入口，读取 APK 中的 ARM64 `libil2cpp.so` 和 `global-metadata.dat`，以两个 SHA-256 匹配 [Android 构建配置](../vendor/ark-source/tools/enemy_health/android_runtime_build.py)。

| 退出码 | 结果 | 后续步骤 |
| --- | --- | --- |
| 0 | `known_layout` | 现有配置适用，保存检查回执。 |
| 1 | `layout_review_needed` | 以两个指纹去重，启动构建对比。 |
| 2 | `download_error` | 记录下载或校验错误，稍后重试。 |

定时执行时，先用 `--release-only` 查看下载地址、APK 长度和服务端返回的标识，发生变化后再计算指纹。这个入口覆盖官服 Android，渠道服按各自的分发包取证。

PC 按渠道记录启动器更新后的安装文件。用 [PC 构建校验](../native_pc/probe_native_pc.py) 的 `verify_build` 核对 `Arknights.exe`、`GameAssembly.dll` 和 `global-metadata.dat` 的 SHA-256，可在游戏关闭时进行。三项都必须匹配同一构建。显示版本号用于记录测试覆盖，采集准入以文件指纹为准。

## 2. 核对布局变化

在隔离候选提交中更新构建配置，保留来源、文件摘要、可取得的运行库 Build ID 和每项布局的验证依据。逐项核对战局入口、固定时钟、累计伤疗、编队归属、敌情及观察者使用的字段和方法签名。MuMu 使用 [Android 布局生成入口](../vendor/ark-source/tools/enemy_health/update_from_unpack.py) 对比布局产物。PC 核对 [累计快照布局](../native_pc/pc_runtime_layout.py) 以及 ArkPie 和 Frida 的事件探针。磁盘产物无法确认的项目记录为待核对。

只有通过校验的功能才启用。累计快照校验通过后，观察者失败可以退回累计伤害和治疗。未知布局或身份校验失败时停止实时读取，历史战绩可继续使用。构建登记、条件回归和诊断应在同一候选中更新。

## 3. 运行离线回归并构建

同一候选需覆盖新版和保留支持的旧版布局，验证错误指纹与混搭文件会被拒绝。运行受影响的快照、事件、归档和回放回归，用受控用例核对变动的字段和边界。保存构建摘要、布局证据与测试结果。已知构建且配置无需变更时，保留检测回执即可。

用通过检查的采集提交构建完整包和增量包，验证文件哈希、嵌入式 Python 启动及包内清单，分发沿用 [Windows 发布流程](windows-release.md)。保留上一个完整包用于回退。

## 附录　按需实机核对

遇到静态产物无法确认的运行期行为、新增采集机制，或收到与离线证据冲突的用户报告时，针对缺口安排实机核对。台前手打和 MAA 固定关卡均为按需诊断。PC 的现有入口见 [官服 PC 实机手册](native-pc-player-test-guide.md)。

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

[MuMu 对账工具](../acceptance/verify_mumu_update.py) 要求时钟推进、事件序列连续、队伍有正伤害、同一局胜利并保存战绩。它按事件顺序重放原生的 Float32 分类累计，核对逐干员、逐类型快照。验收只覆盖实测战局和已观测的事件窗口。护盾、召唤、卫戍及其他机制仍按受影响的功能增加专项作业。

出现维护、登录失效、界面识别失败、关卡变化或对账失败时，保留证据并报出停在哪一步。固定作业可自动执行对局、取证和对账。

当前验收入口从已更新、已登录的测试实例开始。部署无人值守时，由专用实例的运维流程安装对应的官服 APK、启动游戏并处理登录。定时触发和测试实例配置均在执行环境中完成。
