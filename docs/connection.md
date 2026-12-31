# 连接配置与 MuMu 自动检测

实现于 `connection.py`，供 GUI（后续桌面壳工单）与采集器共同使用。

## 目标与边界

- 首版只自动选择已认证的 MuMu 实例；其他安卓设备会列出但不会自动连接，可在连接设置中手动指定。
- 检测可通过 `adb connect` 登记 MuMu 管理工具报告的本机实例，用 `adb devices -l`、`getprop` 等命令验证设备。不重启模拟器、不执行 `adb kill-server`、不修改现有端口转发。
- ADB 连接和采集兼容性分别报告。连接检查读取 Android 包的显示版本。采集器使用包内 ARM64 `libil2cpp.so` 和 `global-metadata.dat` 的 SHA-256 选取已验证的布局，读取任何战局数值前核对游戏进程身份。
- 显示版本改变、两份构建文件保持一致时，继续使用原布局。任一文件发生变化且尚未登记时，提示更新采集适配，并暂停实时采集。历史战绩仍可离线查看。

## MuMu 重新连接与逐次统计

启动 MuMu 实例后仍须单独启动明日方舟。ArkDPS 等待可验证的游戏进程和就绪场景，模拟器已启动或 ADB 已连接都不能证明游戏已启动。当前源码的逐次统计需要[ARM64 异步采集组件](mumu-arm64-worker.md)和同版 C8 写端。缺少组件或构建不一致会报告错误，旧事件档案仍按原协议读取。

同源重扫先复核设备、游戏版本、进程身份和现有会话，全部一致才沿用原观察者。战斗中如果只有 Frida 会话断开，ArkDPS 会保留累计连接，核对游戏和原事件服务，并在本局自动重新挂载。首次断开立即尝试，尚未取得有效样本就反复断开时，间隔五秒再试。无需点击重新连接。恢复时从游戏读取当前累计，逐次统计从新基线开始。重挂期间界面可能短暂停留在上次有效数据。

退出 ArkDPS 时会停止逐次采集、卸载脚本并断开会话。MuMu 中的底层代理可能仍由原事件服务持有。请保留这个服务。重新打开 ArkDPS 后会自动核对归属并复用原代理，无需退出游戏。重连时的伤害和治疗累计作为新段起点，断开期间的逐击明细无法补录。

如果另一个采集器还在关闭，或暂时无法核实服务归属，界面显示等待原因并自动重试。等待时冻结上次数据。原服务已经退出且进程中仍有孤立代理时，新服务无法接管原代理，ArkDPS 会阻止重复加载。

已有健康连接时，手动重新定位会先核对原实例与进程，继续使用同一观察器。暂时无法核实进程身份的采样会被拒收。核验恢复后继续采集，确实换了游戏进程时重新连接。

## 配置

`ConnectionConfigStore` 默认读写 `runtime/connection.json`（不提交）：

```json
{
  "version": 1,
  "adb_path": "C:\\Program Files\\Netease\\MuMu Player 12\\nx_main\\adb.exe",
  "serial": null,
  "auto_detect": true,
  "event_queue_memory_mib": 1024
}
```

写入采用同目录临时文件 + `os.replace` 原子替换；损坏文件返回默认配置并给出警告，不静默覆盖原文件。`serial` 非空时优先使用手动指定实例，否则按 `adb_path` 自动检测。

`event_queue_memory_mib` 保存 PC Frida 与 ArkPie 实时采集的事件队列预算，接受 512–2048 MiB 的整数，缺省为 1024 MiB。保存的值在下次游戏启动时生效。`--event-queue-memory-mib` 只覆盖本次运行的计划值，主动保存预算后会清除此覆盖。详见[事件队列预算](event-queue-memory.md#配置与实际生效)。

手动 TCP 地址尚未在 adb 注册且探测报告设备不存在时，执行一次有超时的 `adb connect`，再重新检查连接和版本；USB 序列及已注册的离线设备不会因此重连。

## PC 事件后端

在「连接设置」选择「明日方舟 PC 版」。安装路径为空时会自动检测，找到多个启动器时请从列表中选择。也可以点「选择文件夹」，选择启动器目录、游戏目录或中间任意一级目录。确认识别结果，勾选「记录每次伤害和治疗」，再点「应用设置并重连」。
PC 平台包含官服与 B 服；两个事件后端均以 `native_pc/probe_native_pc.py` 的 `KNOWN_BUILDS` 为客户端指纹来源，
逐套匹配可执行文件、GameAssembly 与元数据文件。未登记或混用文件的客户端继续拒绝采集。
Windows x64 2.8.01 的官服和 B 服按各自的三个文件指纹校验，使用已核对的同一套战局、对象字段和事件布局。此前登记的官服和 B 服构建继续使用对应的旧版布局。
「PC 连接方式」可选 Frida 或 ArkPie；若遇“检测到环境存在异常”报错，选择「ArkPie」。
看到「监听已就绪」后正常启动或重启游戏，进入大厅等待「已连接」。

配置中的 `platform: "native_pc"`、`native_game_root` 和 `native_pc_event_backend` 分别保存平台、游戏目录与后端选择，
`native_pc_event_backend` 为 `frida` 或 `native`。标准便携包内置两种后端，应用内更新沿用连接设置。
Frida 与 ArkPie 通过各自的监听器接入[同一原生采集核心](native-capture-worker.md#两种-pc-接入方式)。历史实机记录见[PC ArkPie 事件后端](native-pc-native-hooks.md)。

## 自动检测

1. 按“显式配置 → 环境变量 → Windows 注册表记录的 MuMu 安装目录 → 常见 MuMu 安装路径 → PATH”解析 `adb.exe`。注册表中的安装目录可以位于任意盘符。
2. 解析 `adb devices -l`，保留 offline / unauthorized / no permissions 等不可访问状态。用 MuMu 管理工具的 `info -v all` 获取正在运行的实例。仅对设备列表中尚未登记的本机 ADB 地址尝试连接，再重新枚举。
3. 对可访问设备读取型号与 `android_id`；MuMu 常同时暴露 `127.0.0.1:16384` 与 `emulator-5554`，相同 `android_id` 合并为一个实例，优先选择回环端口。缺失或占位标识（如 `null`）不参与合并；回退硬件序列，两者均缺失时保留独立候选。
4. MuMu 认证依据包括管理工具确认的地址、`127.0.0.1:16384+32n` 序列、MuMu 安装目录下的 adb 与模拟器序列，或设备属性含 mumu/netease。仍须成功读取设备身份后才会自动选择。
5. 结果状态：`ready_unique`（唯一实例自动选中）、`needs_selection`（多实例，等待玩家选择）、`no_instance`、`no_certified_instance`、`adb_missing`、`adb_inaccessible`、`error`。

## 诊断契约

`ConnectionDiagnostics.as_dict()` 提供可直接序列化的状态，GUI 可据此显示：

| 字段 | 含义 |
| --- | --- |
| `status` | 检测阶段结果 |
| `adb_path` / `selected_serial` | 当前解析出的 adb 与实例 |
| `devices` / `instances` | 原始设备与去重后的实例（含不可访问原因） |
| `connection_ok` | adb 可达且游戏进程可验证 |
| `version_status` | `compatible` / `incompatible` / `not_installed` / `unknown` |
| `version_expected` / `version_actual` | 命中构建的验证版本与安装包显示版本 |
| `message` / `error` | 面向用户的诊断文本 |

采集器在 `connect()` 核对构建后设置同一结构。包或指纹暂时无法读取时报告 `unknown`，读取到未登记的指纹时报告 `incompatible`。加载中的游戏会继续等待，安装包与运行中的采集库均通过核对后才读取战局。确认未适配的构建后会暂停自动重试。更新 ArkDPS 后可点击「应用设置并重连」。

采集器实际通道通过 `ForwardRegistry` 使用 `adb forward --no-rebind`，占用端口时报告冲突；重连前核对登记，关闭采集器时仅释放仍与登记值一致的映射，查询失败时保留登记以便重试。adb 不提供映射所有权令牌或原子条件删除，因此外部程序若在检查与删除之间替换同一端口，或替换为完全相同的映射，无法由此接口辨认。

## 验证

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest tests/test_connection.py -q --assert=plain
```

单元测试覆盖零个/唯一/多个/不可访问实例、别名去重、手动覆盖、版本不匹配、配置持久化、危险 adb 命令拒绝，以及只删除自有转发。

历史实测使用 MuMu 12 和 Android 2.7.91。`detect_instances()` 返回 `ready_unique`，两个别名合并为一个实例并自动选择 `127.0.0.1:16384`。多开实例选择由测试替身覆盖。
