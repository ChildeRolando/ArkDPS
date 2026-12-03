# ArkDPS 官服 PC 实机验收手册

**先开记录，再按卡片打。** 把采样想成每隔一小会儿抄一次游戏里的记分牌。它能记住当时的累计分，也能看出后来多了多少。两次抄表之间发生了几次命中、哪一次打破了盾，需要游戏另留一条逐次记录。下面把现在能采到的项目和需要额外数据的项目写清楚。

## ARK-40 本地服务与客户端启动预检

2026-12-03，以 ArkDPS `f1cbcf1af533bb34b37d753a7cb92efac02ddfba` 的准入检查核对国服 Windows x64 2.8.01。LocalArknights 固定 `7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62`，数据库使用便携 MySQL 8.0.46。本地派生 JAR 停用额外 HTTP 连接器和两个卫戍监听器，并对未预置的资源返回 404。派生差异和 SHA-256 由脚本为每轮生成。原包的两个 HTTP 连接器争用测试端口，启动日志还显示它尝试开启卫戍监听器。[LocalArknights 固定源码](https://github.com/loongling/LocalArknights/tree/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62) · [MySQL ZIP 安装方式](https://dev.mysql.com/doc/refman/8.0/en/windows-install-archive.html)

从仓库根目录执行。将固定上游源码 ZIP 保存为 `localarknights.zip`，与 `mysql-8.0.46-winx64.zip` 放到 `runtime/ark40-inputs`。启动脚本在解包前核对两份 SHA-256，且需要带 `javac.exe` 的 JDK 17 或更高版本。`$gameRoot` 指向获准读取的已安装客户端，`$java` 指向所选 JDK 的 `java.exe`。资源覆盖包需要约 3.55 GB 空间。[源码 ZIP](https://codeload.github.com/loongling/LocalArknights/zip/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62) · [MySQL ZIP](https://cdn.mysql.com/Downloads/MySQL-8.0/mysql-8.0.46-winx64.zip)

```powershell
python -B acceptance/local_runtime/probe_client.py --source $gameRoot --run-root runtime/ark40 --copy-overlay
$manifest = 'runtime/ark40/<本轮 client 目录>/Bundles-hot_update_list.json'
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs --run-root runtime/ark40 --resource-manifest $manifest
```

- 客户端预检重新校验测试副本的三个文件，为预置覆盖资源建立 SHA-256 清单，再用隐藏窗口测试桌面和挂起的 `CreateProcessW` 测试客户端创建。游戏线程在创建成功时保持挂起至清理，预检回执始终保留 `runtime_ready=false`。
- 服务脚本启动独立数据库和 Java 进程，按 PID 核对回环监听。它验证本地配置、账号注册、正确与错误密码登录、Windows 版本端点、清单字节与缺资源 404。每次生成新工作目录、数据库和合成账号，退出时仅清理该轮自有服务。复位使用同一条命令重新初始化，保留上一次回执；`*.private.*`、连接配置和原始服务器日志含测试凭据，分享时使用脱敏的 `service-receipt.json`、`client-receipt.json` 与派生差异。
- 实测热更新资源为 `26-11-27-15-08-30-14016618`，内置资源为 `26-11-22-02-54-32-24526330`。当前工作区空间小于内置资源的 25.76 GB，已复制三文件和热更新覆盖包。还需在有空间的受控目录准备完整基础资源和应用依赖。
- 隐藏窗口能在执行器桌面创建，前台输入桌面未切换。独立客户端副本的清单声明 `requireAdministrator`，`CreateProcessW` 返回 740，尚无游戏 PID。继续前需由监督者安排对指定测试副本的单次提权启动，并确认该构建可用的进程专属本地端点配置及状态隔离。当前服务端回环通路已实测，客户端连接、断网冷启动和正常 FinishGame 均未验收。运行回执见 ARK-40 附件。

### 启动前工作包

`acceptance/local_runtime/plan_client.py` 只读核对源客户端、已有测试副本和候选目标卷。`--include-files` 输出计划负载与副本缺件的逐文件清单。容量按文件逻辑字节计，在负载之外为运行和回滚保留 20 GiB。持久账号状态、下载缓存、日志和 PDB 不计入基础负载。安装元数据单独列出，只有确认来自同版干净发行输入才可复制。测试副本保持独立文件，避免指向现有安装的符号链接、联接和硬链接。

```powershell
python -B acceptance/local_runtime/plan_client.py --source $gameRoot --target $approvedRoot --include-files
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs --run-root runtime/ark40 --resource-manifest $manifest --http-port 31040 --hold-seconds 300
```

固定服务端首跳为 `http://127.0.0.1:31040/api/remote_config/1/prod/default/Windows/network_config`。真实 HTTP 响应已核对 `V080` 及 `gs`、`u8`、`hv`、`hu` 四项回环地址。`--hold-seconds` 给后续启动留出前台取证窗口。该窗口从服务检查成功后起算，最长 600 秒，结束时清理本轮自有服务。

启动前必须确认这个构建支持的、仅对测试进程生效的首跳选择方法，并独立验证游戏和所有实际联网子进程的出站约束。静态清单用 `FwpmGetAppIdFromFileName0` 核对原安装和已有测试副本的 WFP 应用 ID 不同。WFP 路径身份可用于限定出站防护。改变连接目标另需受支持的客户端入口或已获批的重定向设施。当前 `config.ini` 是不透明安装文件，随附 Webview 配置也未提供已证实的 2.8.01 首跳覆盖。外网约束须先使用自有探针验证回环放行和其他 IPv4、IPv6、DNS 出站拒绝，再绑定准备启动的可执行文件及子进程路径。遇到无法隔离的共享组件、无法验证的地址或缺失的覆盖配置，保持启动关闭。[WFP 应用路径](https://learn.microsoft.com/en-us/windows/win32/fwp/filtering-condition-identifiers-) · [Windows 连接重定向要求](https://learn.microsoft.com/en-us/windows-hardware/drivers/network/using-bind-or-connect-redirection)

工作包批准后，在已确认隔离状态的测试 Windows 用户上下文通过正常 UAC 启动原签名 `Arknights.exe`。工作目录是独立副本的 `game`。保留现有指纹门禁、身份签名与 manifest。Unity 的 `-logFile` 指向本轮目录，首跳参数须来自已验证的客户端配置。留存实际进程句柄、PID、UTC 出生时间、完整可执行路径、同轮子进程、Unity 日志、服务端回执与实际连接。结束时用原句柄和出生信息识别自有进程，先正常关闭，再由有权操作该副本的执行者处理仍存活的自有 PID。保留失败现场，移除本轮临时防护后才进入下一轮。共享服务和原安装由现有使用者管理。[Windows UAC 启动](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.management/start-process?view=powershell-5.1) · [Unity 日志参数](https://docs.unity3d.com/2021.3/Documentation/Manual/PlayerCommandLineArguments.html)

### ARK-50 进程专属首跳

2026-12-03，对 ARK-40 已有测试副本重跑 `verify_build`，三文件指纹匹配 `native_pc/probe_native_pc.py` 的 `PC_2801_FILES`。目标为国服 Windows x64 2.8.01，`GameAssembly.dll` SHA-256 为 `814b3bc4344cc46df5d1e0b5817acb41510f46d22e611c509688e9829e660c81`。保留 ARK-40 工作包记录的原 manifest、签名与完整三文件指纹。

| 候选或责任 | 当前证据 |
| --- | --- |
| 客户端构建配置与请求入口 | 固定构建的 IL2CPP 元数据中可见 `BuildNetworkConfigUrl`、`GetOverrideNetworkConfig`、`_FetchNetworkConfigFromGameConfig`、`_FetchNetworkConfigRoutine` 和 `UnityWebRequestAsyncOperation`。这些名称把排查范围缩到游戏配置与网络请求层。调用者、读取源、缓存优先级、首个请求所属进程及相对 SDK 启动的顺序仍待实机验证。随包 `config.ini`、Webview 配置和已记录的 Unity 启动参数中尚未找到经证实的版本专属入口。 |
| SDK 与子进程 | 元数据含 `_FetchRemoteConfigRoutine`、`_InitSDKWhenRemoteConfigReady`。LocalArknights `app/api.java` 为 `remote_config` 提供独立 SDK 响应，`network_config` 发布包括 `u8`、`gs`、`hv`、`hu` 的网络配置。`PlatformProcess.exe`、`QtWebEngineProcess.exe` 和 `CefView\CefViewWing.exe` 是 ARK-40 库存候选。各进程实际连接、启动顺序和是否必需均待记录。 |
| 现有 ArkFramework 插件 | 固定版本 `a2ae65f37282c9ba2d64b759ce918ecaa82be87d` 的 `framework_loader.cpp` 在目标存在后加载框架，再等待框架就绪信号。`framework.cpp` 在框架初始化后设置 `Ready`。两处时序均缺少首个联网请求之前完成的证据。BetterBattle 依然用于场景控制。 |
| 进程级代理或 WFP | 现有 WFP App ID 取证支持按映像路径区分候选，实际出站规则仍待验证。Windows 连接重定向也属于独立机制。以当前本地 HTTP 服务为目标时，代理路径还需要证明游戏和 SDK 采用同一个覆盖入口，以及协议与 TLS 校验符合预期。 |

[LocalArknights Windows 配置路由](https://github.com/loongling/LocalArknights/blob/7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62/src/main/java/com/hypergryph/arknights/app/api.java#L77) · [ArkFramework 加载时序](https://github.com/Mon4terTeam/ArkFramework/blob/a2ae65f37282c9ba2d64b759ce918ecaa82be87d/src/loader/framework_loader.cpp) · [ArkFramework 就绪信号](https://github.com/Mon4terTeam/ArkFramework/blob/a2ae65f37282c9ba2d64b759ce918ecaa82be87d/src/core/framework.cpp#L52)

原型采用协作式启动配置。启动器创建自有夹具，用私有标准输入通道把端口、有效期和进程身份传给该次出生的子进程。夹具先以 Windows 进程句柄核对 PID、出生 FILETIME、映像路径、映像和夹具 SHA-256，再发 V080 首跳请求。它校验四个核心地址只使用获准的 `127.0.0.1` HTTP 端口，并实际使用返回的 `hv` 请求 Windows 版本。夹具的传输只创建到该端口的 IPv4 TCP 连接，按失败退出，无外网回退。该策略的实证范围为自有进程的请求路径。操作系统过滤、实际游戏和 SDK 出站仍待验证。

```powershell
python -B -m pytest tests/test_local_runtime_first_hop.py tests/test_native_pc_probe.py tests/test_no_legacy_tk.py -q --basetemp runtime/ark50-fixture-tests
python -B acceptance/local_runtime/serve.py --java $java --inputs runtime/ark40-inputs --run-root runtime/ark50 --first-hop-fixture
```

测试目录保存逐场景 `receipt.json`。`--first-hop-fixture` 使用固定的 LocalArknights 派生 JAR 和自有数据库，由执行器在同一次前台运行中启动、验证及清理。`first-hop-fixture.json` 保存服务进程和夹具进程身份、两条带同一关联标识的服务访问记录、V080 核心配置、Windows 版本响应及客户端响应哈希。分享该回执和 `service-receipt.json` 即可复核，运行目录中的数据库和账号文件留本地。负例覆盖非本次出生、映像或构建错误、配置重放、未登记、过期、无监听、外部 IPv4/IPv6/域名、其他本地端口以及 HTTP 重定向。

真实客户端的下一项最小实验是在 ARK-40 的完整隔离副本上做一次只观察的冷启动取证。先用自有探针在拟用的系统级隔离下验证只放行回环端口，单独核对 IPv4、IPv6、外部 DNS 和必需子进程。重新校验最终 `game\Arknights.exe` 的三文件和签名，先启动 LocalArknights 与进程/DNS/TCP 取证，再用正常 UAC 启动签名 2.8.01。以 PID、出生、映像路径和父子关系对齐 Unity 日志、配置访问与首次网络尝试，记录首次尝试之前哪一层读入了网络配置及 SDK 何时启动。若找到在首跳前读入的专用配置，只绑定该副本，并在第二次独立出生中用服务日志验证同一 PID 的首跳、响应消费和 SDK 连接。有更早的网络请求、共享联网进程或缺失证据时，停止该轮并保留第一个失败边界。

复位时按持有的句柄和出生时间结束本轮测试进程，撤销本轮专用启动配置及临时出站规则，保留首次失败资料。当前证据等级为固定构建静态核验、自有夹具通过、真实客户端未验证。`runtime_ready=false`，ARK-39 的现场验收仍等待 ARK-40 的就绪证据。

## ArkDPS 本机 Frida 探针

当前源码已接入 ArkDPS 自己的 Windows x64 Frida 探针和启动管理。先以管理员权限启动 ArkDPS、选择官服 PC 并启用观察者，再正常启动游戏。等待观察者就绪后进入战斗。2026-11-22 已完成 CE-5 的逐次伤害、直接治疗、闪灵吸盾及技能窗口对账，普通 worker 已验证重连和清理。组件按游戏进程生命周期保留。[加载方式与实机覆盖](event-capture.md#arkdps-本机-frida-探针)

## ArkFramework 逐笔伤害与治疗

1. 在已提供 `ark.battle.events.v2` 的 ArkFramework 环境里，把 `ArkDPS.Collector.dll` 放入框架根目录的 `plugins`。在插件管理器加载 `ArkDPS Collector`。它依赖同一环境中的 `damage_meter.dll`。
2. 打开框架根目录的 `exports/ArkDPS/`，确认本次新建了 `events-*.jsonl`，首行是 `header`，且 `test_host` 为 `false`。出现这份文件说明采集器已打开事件服务。DLL 随宿主运行。
3. 进 **CE-5 演习**，带一名能稳定承伤的重装和一名单体医疗。把重装放在医疗范围内，等它受伤并被实际治疗几次，打到结算。记下重装与医疗名字，保留这一份 JSONL。此局用来确认逐笔伤害和非零治疗，协议中没有护盾吸收和技能起止事件。

从源码同时记录持续回复时，在仓库根目录运行下面的命令，把目录换为本机的 ArkFramework 根目录。在桌面连接设置启用「记录手动操作与持续回复」。采集器按原始回放的每笔实际回复保存，已有 CE-5 样本可以直接复核。

```powershell
python app.py --platform native_pc --arkframework-root 'E:\Desktop\ArkFramework\ArkFramework'
```

## 原生累计采样前的准备

- 保持官服游戏正常打开。所有下方命令都在**管理员 PowerShell** 里整条复制执行。每条命令会自动取一个不同的文件名。
- 看到 `recording` 再切回游戏。一个采样结束后再开下一个。能演习就演习，关闭代理指挥。
- 卡片说「停」时，切回 PowerShell 按 **Ctrl+C**。在结算页等的时间算现实秒数。最后一行有 `summary` 就行，`interrupted: true` 表示手动结束。静止补读时 `frame_progress_observed: false` 是预期。
- 打完只告诉我**关卡、演习还是普通、带的干员和技能、照做时有哪一步不同**。文件我直接读取。碰到 `failure`，发最后一行。关卡找不到或缺干员，跳过即可。
- **已有结果可以沿用。** CE-5 已验证伤害、闪灵非零治疗、1×/2×、暂停和胜利结算。1-7 已验证稀音小车的 8,109 物理伤害只归给稀音一次。以下项目补的是另外的证据。[可行性报告](native-pc-feasibility.md)

## 现在可以采

### A · 刚才那局还在时补读，2 秒

只有还停在稀音那局 1-7 才跑。保持暂停，等命令自己结束。它会补读客户端保留的手动动作和此刻的单位集合。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 2 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\summon-witness-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

### B · 放弃后同图重开，1-7 演习，两局共用这一条

已收到 `restart-20261121-125443.jsonl`。它记录了两局及第二局累计清零，命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\restart-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 第一局用任意干员打出几次伤害。打开暂停菜单，选**放弃行动**。
2. 返回关卡页等约 5 秒，再进同一个 1-7。
3. 第二局先空着走约 5 秒，再放干员打出几次伤害。暂停后停采样。

我要核对第一局已经结束、第二局从自己的时钟和累计开始，以及两局的伤害有没有串在一起。

### C · 两台小车、撤下再补，1-7 演习

已收到 `summon-20261121-123256.jsonl`。小车的伤害已经对上。那次记录没给每台小车记编号，下方命令用于补读两台车的编号和撤退记录。

补录 `scene-presence-20261121-151312.jsonl` 已验证两车同场、撤下一台和新车补位。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\scene-presence-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 稀音用上局熟悉的技能和站位。保持 1×。把两台摄影小车沿敌人经过的一条路分开放，守门干员放它们后面。
2. 看到两台小车都已经摆上且有输出后暂停，等约 3 秒。恢复，撤下一台，保持另一台在场。
3. 可部署时补一台到有敌人经过的位置。等补上的也攻击几次，再暂停 3 秒，停采样。

我要看到两个不同的单位编号，撤退后少一个，新车上场后多一个。统计只加共享的小车累计一次。

### D · 打到一半才打开采样，1-7 演习

第一次 `midbattle-20261121-130509.jsonl` 对上了接入时的伤害。补采 `midbattle-20261121-151919.jsonl` 已对上同一名干员接入后的新增伤害和近五秒速率。命令留作复查。

1. 先进入战斗。用一名干员打几次，确认已经有伤害。然后**暂停**。
2. 保持暂停，运行下面这条。等 `recording` 出现后再等约 3 秒。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 120 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\midbattle-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

3. 回游戏恢复 1×，让同一名干员再打几次，暂停，停采样。首份样本应已有伤害，之后只新增这段打出来的量。

### E · 正常的失败结算，1-7 演习

已收到 `defeat-20261121-130606.jsonl`。游戏给出了失败结果，回到关卡页后战斗也已结束。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\defeat-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 先放干员打出几次伤害，再撤走负责守门的干员。
2. 让敌人进蓝门直到出现**战斗失败**。在失败画面停 5 秒，回关卡页再等 5 秒，停采样。

我要对比游戏明确给出的失败结果与 B 的主动放弃。

### F · 本体撤退后再部署，1-7 演习

已收到 `operator-redeploy-20261121-130807.jsonl`。缄默德克萨斯每次上场都有新编号，伤害仍一直接在同一行。命令留作复查。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 300 --witnesses --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\operator-redeploy-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 带夜刀或一名能较快再部署的干员和守门干员。1× 下让被测干员单独打几次。
2. 撤掉被测干员，守门干员继续挡怪。等被测干员转好，让他重新上场打几次。
3. 然后暂停 3 秒，停采样。告诉我你用的是谁。

我要看同一角色离场时如何保留累计，再部署后有没有接着增加。这项帮我们核对「全周期 DPS」的分母，也就是该干员自己在场多久。

### G · 同一个敌人受击前后的当前 HP，1-7 演习

`enemy-hp-20261121-135345.jsonl` 已验证当前 HP 和暂停。命令留作复查。

在关卡页启动下面的命令，看到 `recording` 后进 **1-7 演习**。开 1×，用米格鲁一类普攻伤害较低的干员拦第一波敌人。让同一个敌人挨几下。看到它还活着时暂停等 3 秒，再继续打。结算回到关卡页后停采样。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 180 --enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\enemy-hp-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

我要核对同一个敌人的编号一直相同，并且在受击后的新一帧能读到较低的当前 HP。最大 HP、击杀原因和每次伤害的来源还需要其他证据。

### H · 本关引用哪个等级的敌人，1-7 演习

在关卡页用管理员 PowerShell 整条运行。看到 `recording` 后进 1-7 演习。等第一只敌人出现，再等约 5 秒，然后切回 PowerShell 按 **Ctrl+C**。采到开场即可。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 50 --enemies --stage-enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\stage-enemies-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

同一个敌人可能有多个配表等级。这里核对这关用了哪个等级、是否带覆盖，以及实际出现的敌人键。确认这些以后，才能决定哪些图鉴数据可用于对照本局。

`stage-enemies-20261121-143120.jsonl` 已通过 1-7 的关卡引用实测。命令留作复查。

### I · 演习标记、主动放弃和正常失败，1-7

在关卡页用管理员 PowerShell 整条运行下面命令。以下三步共用这一次采样。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 240 --game-flow --practice-selection --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\game-flow-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 看到 `recording` 后打开 **1-7 普通行动**的编队页。停约 3 秒，返回关卡页。
2. 打开 **1-7 演习**，也在编队页停约 3 秒。进战斗，放一名干员打几次，再用暂停菜单里的「放弃行动」回来。关卡页等约 3 秒。
3. 再进 **1-7 演习**，让敌人走进蓝门直到出现「战斗失败」。回到关卡页等约 3 秒，然后按 **Ctrl+C**。

我会对照两局进入结算时的场景和结果字段。这个探针把两者分别记下来，便于检查游戏能否区分主动放弃和普通失败。

`game-flow-20261121-145053.jsonl` 已验证普通和演习编队的两种选择、两次演习开战，以及主动放弃和自然失败的不同转换顺序。命令留作复查。

### J · 手动撤退和被敌人击倒，CE-5 演习

在关卡页用管理员 PowerShell 整条运行。看到 `recording` 再进 **CE-5 演习**，保持 1×。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 240 --presence-lifetime char_122_beagle --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\presence-lifetime-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 让**米格鲁**挡住一波敌人，亲手把她撤下。其他干员可以守门。
2. 米格鲁转好后，再把她放到敌人能打到的位置。这次不给她治疗，也不点撤退，等敌人把她击倒。
3. 击倒后继续 3 秒，暂停并按 **Ctrl+C**。告诉我是否完成了两种离场。

这次采样会记录同一名干员的两次在场编号、游戏报告的离场原因和原始时钟。就算画面上看到了离场，也需要样本里有对应时标，才能把它用在全周期速率里。

首轮取得了部署和手动撤退记录，原始时标校验未通过。修正后的 CE-5 补采读到了构建时标和 `HP_ZERO`，也确认这次击倒的死亡时标仍是 `0`。这组采样已读完。

### K · 1× 治疗和多个在场敌人，CE-5 演习

这项单独录。回关卡页，在管理员 PowerShell 整条运行。看到 `recording` 再进 **CE-5 演习**，保持 1×。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 180 --enemies --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\ce5-dense-heal-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

1. 放一名重装挡在敌人经过的路上。放**闪灵**给她治疗。先不放会快速清掉敌人的输出干员。
2. 看到闪灵连续治疗几次、场上有多名敌人后，暂停约 3 秒。
3. 恢复，再等闪灵治疗几次。按 **Ctrl+C** 停采样。

一份记录分别核对两件事。闪灵在 1× 时的近五秒治疗，以及多个敌人同时在场时，能否持续读到各自的编号和当前 HP。

K 实机记录已核对 1× 正治疗和同帧 9 个在场敌人的 HP，以上命令留作复查。

### L · 固定波次，复用正在打的 1-7 或 CE-5

在战斗中暂停，在管理员 PowerShell 整条运行。看到 `recording` 后恢复约 5 秒，再暂停。等命令自己结束。顺手记下界面显示的敌人总数，便于对照波次。

```powershell
& 'F:\Code\python\python.exe' 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\acceptance\record_native_pc_battle.py' --game-root 'D:\games\Hypergryph Launcher\games\Arknights' --seconds 15 --stage-spawns --output "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\2026-11-21-battle\stage-spawns-$(Get-Date -Format 'yyyyMMdd-HHmmss').jsonl"
```

CE-5 复测共 13 次读取，固定波次配置均为 42。命令留作复查。

## 等我发对应的采样命令再打

下面也都是真实要做的验收。现有命令还记不到所需的目标 HP、护盾消费或逐次结算。现在跑会留下整局总数，缺少要对账的那一笔。我准备好相应字段后会直接发完整命令。

| 要测什么 | 到时这样打 | 看什么才算拿到证据 |
| --- | --- | --- |
| 手动技能和自动技能 | 1-7 演习，用玫兰莎 S1 或一名手动攻击技能干员，先普攻，开一次技能，等结束后再普攻。自动技能另开一局测。 | 技能前、中、后都要有单独归属的伤害。接敌 DPS 还需要两段攻击之间有一段空档。 |
| 敌人 HP、有效伤害与过量 | 1-7 演习，让一个攻击者单独打一个敌人，留出至少一次没打死和一次低血量击杀。 | 同一敌人实例的命中前后 HP、该笔伤害的来源和结算量。这样才能算多打了多少。 |
| 减伤率 | 选熟悉的演习，分别让同一攻击者打普通和高防或高抗目标。我确认目标和技能后给站位。 | 同一笔攻击的公式前后值和对应目标。 |
| 数值盾实际吸收 | 能进入 OF-8 时用闪灵 S2、夜刀、煌 S2。让闪灵的盾先挡到攻击，再等到盾被打破。OF-2 可做另一次自然到期对照。 | 这面盾属于谁，敌人的哪一击扣了多少盾，盾有剩余时自然消失的数据保持单独。[已有站位](experiment-playbook.md#4-守门让实验活到目标事件) |
| 召唤护盾 | 能进入 OF-2 且有凯瑟琳装置时，部署装置保护一名挡在敌人前面的干员。 | 盾实际吸收量只加一次，归给凯瑟琳。 |
| 满血、持续回血和离场召唤治疗 | 有可编入队伍的赫默 S2 时，用同一架无人机轮流覆盖缺血和满血干员。单独做山 S2 自回血的对照。 | 逐次治疗、实际回复的 HP、召唤宿主是否离场，以及这几种数值各自的口径。 |
| 元素积累与爆条 | 有酒神 S1 且能进 OF-2 时，把元素积累集中到同一目标，等它爆条。 | 哪个来源施加了积累，爆条伤害最终归给谁。 |
| 敌情、首领筛选、复活和阶段变化 | H7-4 已解锁时，打到首领阶段转换并留到结算。 | 同一敌人身份、当前和最大 HP、阶段边界，首领输出应能从其他敌人中分开。 |
| 地图 NPC 和装置 | M8-6 已解锁时，让地图自带的单位先输出，再部署自己的干员。 | NPC、地图装置和队伍输出各自归属，不混进同一排行分母。 |
| 卫戍协议与肉鸽 | 模式开放并确认能进后再采。卫戍至少连续两小局，肉鸽挑能确认变形或次数盾的节点。 | 小局切换不串数据。同一个敌人的变形、次数盾和免疫按实际机制记录。 |

关卡和干员是否可用以你的游戏界面为准。后几项用到场景机制时，我会先核对实际地图，再把位置和动作写给你。[已验证的 MuMu 场景](capability-validation.md) · [补充场景](recovery-validation.md)

## ArkDPS 界面版

### 官服 PC 1-7 正式行动

该测试已完成。玩家选择正式行动，日志通过零开局、胜利和单次归档的核对，并复现旧版误报演习。以下旧包命令供复查原始结果。

先从托盘退出旧 ArkDPS。让游戏停在关卡页，把整条命令粘贴到管理员 PowerShell。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-f81f6e3\ArkDPS-win-x64-e8snteah\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-f81f6e3\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

等 ArkDPS 连上。进 **1-7**，点「开始行动」，正常打到胜利并回关卡页。打完告诉我一声。我核对这一局的「正式」标记、胜利和归档次数。

### CE-5 全周期 HPS 和治疗战绩 PNG

先从托盘退出旧 ArkDPS，游戏留在关卡页。把整条命令粘贴到管理员 PowerShell。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-38af2cd\ArkDPS-win-x64-_chimnij\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-38af2cd\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

1. 等 ArkDPS 连上，再进 **CE-5 演习**。部署重装挡敌，放闪灵治疗，等她至少治疗两次。
2. ArkDPS 实时面板选「治疗」，把「HPS 口径」选成「全周期」，看闪灵有没有正数。需要也可在同一面板点「打开到 HUD」对照数字。
3. 从游戏内放弃演习并回关卡页。打开 ArkDPS 历史，选择该局，把历史面板设成「治疗」，速率选「全周期」，点「完整排行 PNG」保存。回报实时 HPS 是否出现、PNG 是否保存成功，日志和战绩由我直接核对。

### PC 与 MuMu 双向切换

两端各打 CE-5 的实测已验证各局从零累计和各保存一次。以下步骤供复查 HUD。

在 MuMu 能正常进入游戏时，复用上面命令启动的 ArkDPS。PC 和 MuMu 各进 **1-7 演习**。每局放一个能打到敌人的干员，打几下即可。

1. 从 PC 战况面板点「打开到 HUD」。在 ArkDPS「连接设置」选 MuMu，检测并选择游戏所在的实例，应用。看主窗口和 HUD 是否等待新来源、随后只显示 MuMu 当前局。打开历史时，之前的 PC 战绩仍可查看。
2. 在「连接设置」选官服 PC，确认原游戏目录并应用。看主窗口和 HUD 是否回到 PC 当前局。重新定位期间若 HUD 保留旧数值，状态条会提示，实时恢复后收起。

### 既有重连和窗口短测

CE-5 固定波次 `42`、游戏重启后 1-7 从零开始和侧栏跟随均已实测。以下 `ba9d457` 命令留作复查。先从托盘退出旧 ArkDPS，在管理员 PowerShell 整条运行。游戏照常启动。

```powershell
& 'E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-ba9d457\ArkDPS-win-x64-ga0e5sr1\ArkDPS.Desktop.exe' --platform native_pc --native-game-root 'D:\games\Hypergryph Launcher\games\Arknights' --state-dir "E:\文档\ChatGPT\ArkDPS\arkdps-native-pc\runtime\native-pc\product-ba9d457\desktop-review-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
```

1. 在 ArkDPS 点「侧边吸附」，进 **CE-5 演习**，让战斗走约 10 秒。
2. 最小化游戏，再从任务栏恢复。看 ArkDPS 侧栏是否跟着收起和回来。
3. 从游戏内主动放弃，回到关卡页。告诉我侧栏的表现，演习标记和归档我直接查日志。

已有战绩时，可以在历史里选中它并点「完整排行 PNG」保存。HUD 可按上面的双向切换步骤复查。
