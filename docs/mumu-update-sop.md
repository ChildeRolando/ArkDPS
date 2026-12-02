# MuMu 客户端更新适配流程

例行验证在专用 MuMu 实例和测试账号执行。每次更新由官方 APK 入口发现。固定关卡由 MAA 执行，ArkDPS 的采集记录决定验收结果。

## 1. 检测官方构建

从仓库根目录运行 `python tools/check_mumu_update.py`。工具查询鹰角官服 Android 下载入口，读取 APK 中的 ARM64 `libil2cpp.so` 和 `global-metadata.dat`，以两个 SHA-256 匹配 [ArkDPS 的构建配置](../vendor/ark-source/tools/enemy_health/android_runtime_build.py)。

| 退出码 | 结果 | 后续步骤 |
| --- | --- | --- |
| 0 | `known_layout` | 现有配置适用，保存检查回执。 |
| 1 | `layout_review_needed` | 以两个指纹去重，启动构建对比。 |
| 2 | `download_error` | 记录下载或校验错误，稍后重试。 |

定时执行时，先用 `--release-only` 查看下载地址、APK 长度和服务端返回的标识。发现变化后再计算指纹。版本号来自客户端显示信息，负责说明测试覆盖；采集准入以构建指纹为准。脚本目前覆盖官服 Android，渠道服需为各自的分发包取证。

## 2. 核对布局变化

在隔离候选提交中更新构建配置。保留下载来源、两个文件的 SHA-256、运行库 Build ID 和每项偏移的验证依据。先对比战局入口、固定时钟、累计伤疗、编队归属、敌情及观察者使用的字段和方法签名。用 [字段生成入口](../vendor/ark-source/tools/enemy_health/update_from_unpack.py) 对比可用的布局产物。遇到磁盘产物无法确认的字段，在测试实例上用现有只读通道核对。

只有通过校验的功能才启用。累计快照校验通过后，观察者失败可以退回累计伤害和治疗。未知布局或身份校验失败时停止实时读取，历史战绩可继续使用。构建登记、条件回归和诊断应在同一候选中更新。

## 3. 用固定作业验证实战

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

出现维护、登录失效、界面识别失败、关卡变化或对账失败时，保留证据并报出停在哪一步。测试账号需要一次性配置，候选数据变更需要审阅。日常发现更新、重复打同一关、取证和对账可由同一个执行流程完成。

当前验收入口从已更新、已登录的测试实例开始。部署无人值守时，由专用实例的运维流程安装对应的官服 APK、启动游戏并处理登录。定时触发和测试实例配置均在执行环境中完成。

## 4. 构建与交付

用已验收的采集提交构建完整包和增量包，验证文件哈希、嵌入式 Python 启动及包内清单。分发沿用 [Windows 发布流程](windows-release.md)。保留上一个完整包，供应用内回退。官方 APK 的变化本身不会触发发布。
