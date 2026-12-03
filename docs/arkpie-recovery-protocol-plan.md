# ArkPie 同进程恢复合同

本合同由 ARK-30 建立，将两份 Neon 草案收敛为 ARK-31 至 ARK-35 的实施与验收输入。发布对照是 rc.53 `961ab24`，恢复行为以本地 `codex/arkpie-source-recovery` 的 `805939a` 为准，前一版设计见同分支 `6ecfd0c`。ARK-31 给出兼容决策，新增运行行为按各子票的矩阵取证。

## 恢复边界与所有权

| 边界 | 权威证据与状态变化 |
| --- | --- |
| 单次请求 | Python 关联当前管道上的 `id` 与待处理操作，DLL 返回同一编号的完整响应。已启用恢复合同的连接收到可关联的类型化请求拒绝后，后续请求仍可复用健康管道。 |
| 管道 | DLL 在任何时刻只允许一个认证连接执行消费或控制操作。断管、残帧、超时和关联失败会撤销旧管道的请求资格，旧 I/O 资源由原所有者持有至实际完成。健康空闲及暂停可继续等待。 |
| 原生队列 | 原生回调与后台 worker 维护采集事实，`ArkdpsEventStore` 拥有规范化事件、交付与真实 ACK，发布日志持有窗口凭证。容量故障可通过回执换队列世代，已丢弃水位与真实 ACK 分别记录。 |
| 采集端 | 按已校验的进程实例（PID、出生时间及构建）和原生来源持有。可证明的原生致命故障或已授权的显式停用才进入停钩流程。进程退出以独立的实例证据确认。 |
| ArkDPS worker | 持有原来源凭据、游标寿命、原战局与作用域、已入账前缀及精确待确认 ACK。续接以这些已验证的证据为起点。worker 退出后的接管需要独立的所有权与持久化设计。 |

恢复前须验证进程实例和来源凭据、当前队列世代及原游标寿命。宿主分别保留最后已证实的真实 ACK `ack_lower` 和最后实际入账位置 `ack_upper`。当前世代的丢弃下界 `F` 来自双方验证并绑定到该来源和世代的重置回执，初始世代使用原有基线。丢弃下界不一致时拒绝同世代续接。

DLL 先校验原始范围 `ack_lower <= actual_ack <= ack_upper`，其中 `actual_ack` 是 DLL 可证明的最后真实 ACK。随后双方按同一 `F` 换算有效位置。DLL 校验 `max(ack_lower, F) <= max(actual_ack, F) <= max(ack_upper, F) <= max(delivered, F)`，其中 `delivered` 是 DLL 可证明的已交付前缀。当前世代尚无交付时，有效交付上界为 `F`。有效位置只用于续接校验和读起点，真实 ACK、实际入账和丢弃范围各按原证据记录。

例如，回执将已入账至 100 的来源切到 E+1，并证明丢弃区间 101–120。若宿主在首个新页入账前又断管，原始 ACK 范围仍是 `[100, 100]`，有效范围是 `[120, 120]`。通过校验后沿用 E+1 游标，从 `after=120` 续读。101–120 保留为已证缺口，旧世代待确认 ACK 已失效。同世代断管时只保留当前世代仍有效的精确待确认 ACK。

唯一的跨世代例外是已发出旧世代重置且结果未知时，用紧邻的旧世代找回同一份回执。允许为找回回执建立连接，回执通过来源、旧世代、新世代和丢弃下界校验后才切换游标。旧窗口和旧 ACK 在整个过程都无权进入新世代。若恢复预算耗尽，记录传输不可用及最后可信前缀。无直接证据的尾部保持未知，后续只有可对账的丢弃范围或其他缺失证据才形成已知覆盖缺口。

## ARK-31 双端错误、兼容与重放

### 字段与连接所有权

| 边界 | Python | DLL |
| --- | --- | --- |
| 载荷与身份 | 加载前校验 DLL 与构建清单、源码摘要及适用的分发清单。绑定进程实例、构建和原来源凭据，连管后核对服务端进程。 | 按原进程和来源校验凭据。在请求可执行前绑定认证管道、当前队列世代及其唯一消费和控制所有权。 |
| 请求与响应 | 请求保留 `id`、`operation` 和操作参数。按当前管道及唯一在途请求关联响应，校验完整帧后再处理 `result` 或 `error`。 | 每条物理管道独立校验严格递增的 `id`，合法回复回显该编号。请求号只用于管道内关联，重连时重新编号。 |
| 初始化与能力 | 首次连接使用现有 `initialize` 参数。核对 `result` 中的 `provider`、`protocol: 1`、`ready` 和 x64。验证 `transport_resume_version: 1`、`transport_resume_select_version: 1` 和 `queue_epoch` 后，在该管发送 `select_transport_resume`。 | `initialize` / `hello` 在 `result` 内报告能力和当前世代。首次连接按兼容决策确认客户端选择，已启用的来源通过认证 `resume` 接管。 |
| 续接与换代 | 绑定同一来源、原游标寿命、`queue_epoch`、`ack_lower`、`ack_upper` 和已验证的丢弃下界。接管后才开始业务操作。 | 校验真实 ACK、交付上界和丢弃下界。唯一跨代查询是用原故障 `generation` 找回相邻世代的原重置回执。 |

DLL 在操作提交和交付水位更新时都须确认管道仍持有当前所有权。接管前先撤销旧管道的业务资格，已撤权的 I/O 完成只用于回收旧资源。旧操作若在撤权前已生效，按原操作规则核实结果。Python 同时解绑旧管道和旧请求，屏蔽相同 `id` 的迟到回复。实际 I/O 取消和交接由 ARK-32 验证。

### 错误作用域

下表的管道保活与续接规则适用于已启用恢复的连接。旧一次性连接按兼容决策处理。

| 分类与信号 | DLL 职责 | Python 职责 |
| --- | --- | --- |
| 请求拒绝或窗口忙，`result.native_request_error` 或 `result.retry` | 在已协商恢复合同的连接上返回可关联的有限错误码或重试原因。有效连接和队列世代继续服务。 | 仅按该操作的授权规则处理拒绝或重试。交付、入账和 ACK 水位原地保留。 |
| 队列容量耗尽，`native_queue_recovery_required` | 公开故障世代和可证明的容量原因，核验 `queue_reset` 的 `generation`，返回绑定原来源、旧世代、新世代和丢弃下界的 `native_queue_reset` 回执。 | 保存已入账前缀，验证回执后换代并对账覆盖。容量以外的失败沿原处置路径。 |
| 回放上下文异常，`native_queue_recovery_required` 且故障码为 11 | 回调准备阶段的真实 VM 分配失败，或桥接完成清理并证明无结构错误、无跨边界状态修改的回调异常，关闭队列准入并要求换代。保留首因和回放子步骤。回放结构、原生访问及图发布损坏优先保持致命。 | 沿已认证的队列换代核对丢弃范围。已入账前缀与真实 ACK 保留，当前缺口归档后从独立新边界续采。重置失败保留原首因并进入致命路径。 |
| 传输故障，断管、残帧、超时或信封失配 | 撤销旧连接的操作权限，保留健康来源及其队列。接管须重新认证。 | 撤销旧管道的消费权限，按操作处置未知结果。重连预算耗尽记为传输不可用，保留最后可信前缀。观察器的 `FAILED` 只证明观察侧失败。 |
| 原生采集致命，匹配来源的原生故障证据 | 锁存首因、停止准入并禁用相关钩子，独立报告排空事实。现有 `error` 可附经筛选的 `runtime_failure`。 | 只凭经认证、可关联且证明致命的证据认定。普通顶层 `error` 沿所在协议的错误路径处理。首因补证和快照准入见 ARK-33。 |
| 显式停用，`stop` 意图及停止回执 | 仅接受已认证的停止意图，执行一次，保存已确认的短期回执。 | 分别记录停用意图、实际禁用与排空。成功排空须核验 `native_quiet: true`、`active: 0`。回执丢失按原意图补证。 |
| 进程退出 | 原进程的采集端、队列与诊断寿命结束。 | 由可靠进程句柄和实例身份确认。相同 PID 的新进程重新校验，旧游标作废。 |

### 操作重放资格

| 操作 | 连接丢失后允许的行为 | 拒绝条件 |
| --- | --- | --- |
| `read` / `terminal_read` | 同源同世代，使用同一仍有效的发布凭证，从已验证连续前缀重读原范围。 | 凭证过期、跨作用域或世代、跳过前缀、越过请求上界。 |
| `ack` | 仅重发原待确认的确切 `sequence`，绑定同一来源、游标寿命及队列世代。Python 以实际入账为上界，DLL 以当前世代实际交付为上界。 | 迟到回复、失效待办、重置后落在已丢弃范围内的旧确认、超过实际入账或交付的确认。 |
| `mark` / `fresh` | 持原请求已验证的 `sample_request`，续等原作用域内同模式世代的有效采样事务。 | 请求身份缺失、已被取代、租约失效、原作用域结束或更换，或模式世代变化。 |
| `mark` / `confirm` | 持原请求已验证的 `sample_request`、宿主确认事务的原 opening 及当时提交的 `publication_token`。DLL 须验证原受理记录仍绑定该 token，采样事务仍在有效期内。续等已受理请求以该绑定为凭，即使 opening 凭证已从保留日志淘汰。 | 新的或复制的 opening、token 与受理记录不符、租约或确认事务失效、原作用域结束或更换，或模式世代变化。新发起的确认须有仍可验证的原 opening 凭证。 |
| `mark` / `terminal` | 持原终局请求已验证的 `sample_request`，在原 battle/scope 的终局待办仍有效且模式世代一致时续等。完成时独立核验属于该终局的原生 fence。 | 原终局待办失效、采样租约过期、跨局或变更模式、fence 归属无法验证。未证实的原局尾部保留未知。 |
| `capture_control` | 先按已协商能力用 `capture_status` 核对已应用修订及暂停目标。已应用且目标一致时只确认结果。原修订仍有效且原意图仍挂起时，只允许提交同一修订和目标。 | 修订已被替代、同修订目标不同、当前状态不可验证或作用域已变化。 |
| `configure_mode` | 核对同一作用域的已验证 `mode_epoch` 和 `desired_mode`。能证明原目标已应用时只确认结果。缺少可验证状态时保留未知，重新评估当前作用域的控制意图。 | 以 `configure_mode` 本身探测旧请求结果，或让迟到的旧模式回复改变当前作用域。 |
| `queue_reset` | 绑定同一来源、同一次容量故障及故障世代，补取原回执或完成仍挂起的原重置。 | 旧两代、快进世代、回执串用、结构错误或未知原因。 |
| `stop` | 只有原显式停用已获授权时可走原认证路径核实或完成同一次意图。已停止时补取同一回执。 | 自动续接、诊断查询和终局超时均无权发起停止。 |

三种 `mark` 均须先完成同源同世代续接，并保有原游标寿命。宿主从已关联响应验证 `native_sample_request`，续等时原样作为 `sample_request` 提交。DLL 须核对原请求身份、采样种类、作用域、模式世代和有效采样租约。仅 `confirm` 携带 opening 凭证。若首次回复丢失且无法验证原请求身份，即使仍持有 confirm 的 opening，原操作结果仍为未知。证据失效时清除原待办，后续采样须按各自模式重新获得授权。新的结果须通过自身的发布和作用域校验，才可用于业务。

单次 ACK 保留现有的 `sequence` 形状。Python 在验证重置回执和切换游标的同一状态转换中失效旧窗口和旧 ACK，再从已验证下界恢复读取。DLL 将 ACK 准入绑定当前消费连接与当前世代的交付区间，换代期间只保留重置回执所需的控制权限。DLL 只接纳新世代丢弃下界之上、已完整交付的确认。此路径依赖新世代有效交付区间与已丢弃区间可区分，须用 ARK-34 的跨代负例验证。若相同 `sequence` 仍可能通过两个世代的准入，先用端到端的负例锁定，再评审单项能力下的操作参数 `expected_queue_epoch`。

### 兼容决策与验收

**保留 Protocol 1 和现有信封，续接以单项能力显式启用。** rc.53 的 Python 对响应顶层使用字段白名单，旧 DLL 对 `initialize` 的请求形状也有严格校验。新增选择操作沿用 `id`、`operation` 和 `result` / `error`。队列世代以及操作凭证仍在各自边界校验。若隔离验证证明现有模型及单项能力无法表达必要边界，再评估 Protocol v2。

生产配对先通过现有载荷准入，再协商线上能力。发布按成对载荷交付，失败时回滚整对。混搭验证使用固定配对并记录两端提交与 DLL 摘要。候选首连的规则如下。

1. DLL 在 `initialize` 的 `result` 内公告 `transport_resume_version: 1`、`transport_resume_select_version: 1` 和 `queue_epoch`。首连默认使用旧一次性合同。若首个业务请求先于选择到达，整条管道沿用该合同，DLL 拒绝之后的选择。读超限时返回关联的顶层 `error`，关闭会话并进入旧清理路径。
2. 候选 Python 验证两项版本均为整数 1，以及进程实例、来源和当前世代后，在首个业务请求前于同一认证管道发送 `select_transport_resume`，参数为 `transport_resume_version: 1` 和公告中的 `queue_epoch`。DLL 核验该管道仍持有所有权、尚未处理业务请求，且版本和世代有效，再以同一 `id` 在 `result` 回显版本与世代。DLL 在成功响应完整写出后才启用该管道的恢复合同，并为该来源记录续接资格。Python 在校验完整回复、请求号、版本和世代后才启用恢复并发送业务请求。此选择只启用恢复 v1。主动分页和只读诊断分别协商。
3. `transport_resume_version` 缺失或为未知正整数时，只有已验证的旧路径配对可直接选用一次性合同。已识别的 v1 缺少受支持的选择能力或有效世代时，终止握手。能力值畸形、公告互相矛盾或来源校验失败也须终止。选择请求无效时，DLL 返回顶层 `error` 并关闭未启用的会话。若选择被拒、超时、回执丢失或校验失败，Python 关闭该管并记录握手失败，不在该管发送业务请求，不重放选择或凭未确认的选择发起 `resume`。任何停用或排空结论仍需各自的证据。
4. 已确认选择的来源重连时，认证 `resume` 须核验来源的续接资格，并通过现有世代、ACK 和游标校验，才在新管恢复业务资格。新管不继承旧管道的操作权限。DLL 在 `resume` 的 `result` 继续回报两项能力版本，Python 校验版本和续接回复后才使用新管。若公告缺失、变化或变为畸形，拒绝续接并按恢复预算记账，耗尽只记传输不可用。

| Python / DLL | 隔离操作与通过标准 |
| --- | --- |
| rc.53 / rc.53 | 记录旧一次性管道基线及原清理路径，供同场景对照。 |
| 恢复或候选 Python / rc.53 DLL | 先用原 `initialize` 形状。已验证的配对在能力缺失时沿用原一次性连接及读、确认和停止契约。观察断管后无 `resume`。载荷校验失败应在加载前拒绝。 |
| rc.53 Python / 候选 DLL | 载荷准入后，旧客户端用旧信封启动、读取、确认和停止。首次能力公告留在 `result` 内，未选择时沿用旧一次性合同。 |
| 恢复 Python / 恢复 DLL | 对照 `805939a` 的已知 `transport_resume_version: 1`、同源续接和丢失回执路径，拒绝旧游标。 |
| rc.53 Python / 恢复 DLL | 仅在固定配对验证首读拒绝及断管均走 rc.53 兼容路径后准入。此前只作隔离对照。 |
| 候选 Python / 恢复 DLL | 旧恢复版仅公告 v1 时，候选 Python 终止握手，不发选择请求或首读。验证缺少选择字段不会被解释为可回退到一次性合同。 |
| 恢复 Python / 候选 DLL | 固定配对准入拒绝。旧恢复客户端可能凭单向公告使用 v1，无法确认候选 DLL 已启用。兼容期回滚使用匹配的恢复版。 |
| 候选 Python / 候选 DLL | 首连逐项覆盖恢复版本缺失、未知正整数、字符串、布尔值、零、v1 缺世代及合法 v1。对选择版本覆盖缺失、未知正整数、畸形值及有效整数 1。断言仅两项版本均为整数 1 且世代有效才可发出选择。已启用 v1 后改变公告，断言续接失败，预算耗尽只记传输不可用。 |
| 同一首读超限夹具，旧客户端或省略选择 | 旧客户端兼容路径和候选 DLL 的省略选择负例均返回关联的顶层 `error`，关闭会话并进入旧清理路径。拒绝的页面不交付。 |
| 同一首读超限夹具，选择已确认 | 两端完成同管选择后，首读收到关联的 `result.native_request_error`，错误码为 `response_too_large`。使用原发布凭证在同一管缩页成功，拒绝期间水位保持不变。 |
| 同一首读超限夹具，选择明确失败或选择回执丢失 | 用错版本、错世代验证 DLL 返回顶层 `error` 并关闭会话。另在 DLL 完整写出确认后吞掉或篡改回执，覆盖选择超时和请求号错配。首读预置于夹具，候选 Python 在确认失败时不发首读、不续接，交付与 ACK 都不前移。单独在有效旧路径业务请求后发选择，验证 DLL 拒绝启用。 |
| 请求或响应 `id` 错、旧回复与新请求使用相同 `id` | 分别检查 DLL 拒绝执行、Python 不接纳响应，以及迟到完成仍只属于旧管道。新管当前有效请求可正常关联。 |
| 错凭据、错来源、同 PID 更换出生时间、过期 `queue_epoch` 或无效游标寿命 | 拒绝接管或对应的单次操作。用同源同世代的有效游标作正例。日志记录拒绝阶段，保持原游标与采集端。 |
| ACK 超过 Python 实际入账但在 DLL 交付内，或直接报出超过 DLL 交付的水位 | 前者在 Python 拒绝发送，后者在 DLL 拒绝提交。另测 `ack_lower > ack_upper`、真实 ACK 位于范围外和重置后旧 `sequence`，水位均保持原值。 |
| 请求拒绝、容量重置、重连耗尽、已证致命、主动停止、原进程退出 | 分别取证后续同管读、回执换代、最后可信前缀、认证首因、排空回执及进程句柄。对照无对应证据的情况，禁止推进水位、推断停钩或重复发出控制命令。 |
| 三种 `mark` 在收到有效带身份的重试回复后断管 | 续接后用原 `sample_request` 续等，断言未新建事务。`fresh`、`terminal` 请求无 opening token。`confirm` 仍持原受理 token，并覆盖 opening 已从保留日志淘汰。`terminal` 只接受原局有效 fence。逐项对照已被取代的身份、采样种类错配、租约失效、模式或作用域变化、confirm token 不符和终局 fence 不匹配，断言拒绝沿用原待办。 |
| 三种 `mark` 的首次响应在原生受理后丢失，宿主未取得可验证的请求身份 | 原结果保持未知，宿主不猜测身份、不无证重发。`confirm` 仍有 opening 的对照也不能据此续等。若允许后续采样，记录其独立授权与结果。原终局未证实尾部保持未知。 |

本次源码对照为 rc.53 的 [Python 解析与载荷准入](../native_pc/native_hook_source.py) 和 [DLL 管道服务](../native_pc/native_event_runtime/server.cpp)。旧 DLL 的顶层 `error` 会结束一次性会话并进入其原清理路径。恢复版行为沿用 ARK-30 的历史证据。混搭、交接、跨代 ACK 等矩阵行须在对应固定版本或实现候选上逐项取证。

## ARK-32 终局 0.5 秒与旧管道交接

采样调用方按终局 `mark` 的 0.5 秒 I/O 预算返回结果或未知状态，常规请求默认 5 秒。对端候读/写及取消后完成是各自的计时阶段。以同一单调时钟记录终局发出、返回、实际完成、首次恢复尝试和次局首次通过业务校验的样本。夹具先固定容差和恢复上限，再运行。已入账前缀保持可核对，未知尾部留在原局。

先测单实例，将失联连接取消和退役从终局调用返回移开，验证它能否在恢复上限内再次接入。如果真实 Windows 管道仍被旧 I/O 阻塞，再对比多实例，但新实例只有在 DLL 原子撤销旧消费资格后才可获权。取消仅请求完成。原资源所有者须在收到 I/O 实际完成后才释放或复用 `OVERLAPPED`、缓冲区及关联事件。持续挂起则保留资源、限制积压并报告传输不可用。恢复路径禁止同步等待失联对端读取完毕。[CancelIoEx](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-cancelioex) · [FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers)

| 隔离注入 | 通过标准 |
| --- | --- |
| 真实 Windows 管道写阻塞或旧句柄滞留，且确实观测到取消请求后 I/O 仍挂起 | 终局按独立预算返回，资源保留到实际完成。单实例与多实例各记录等待、恢复和首样本耗时。健康采集端存活且只有一个消费所有者。 |
| 安排旧 I/O 正常迟到或以取消完成，在交接屏障两侧发操作 | 迟到完成可回收原资源，无权交付旧页面或推进 ACK。旧管道的读、ACK、模式控制均无权影响新连接，原尾部未知。 |
| 原夹具主动断管、16 秒健康暂停、连续小局 | 主动断管只作为已知对照。健康暂停可继续，下一局使用同来源同世代并取得有效首样本。 |

### ARK-32 隔离复现结果

在 Windows build 26200、Python 3.10.10 上，将[出站管道夹具](../tests/native_pipe_handoff_owned.py)复制到准确基线 `805939a93ffd4785060ee0df305ac764eb49fe09` 的 `tests/`。以下运行的夹具 SHA-256 为 `4d49d633d84d9d55eb7ffc1925dfd724d78c79c0a5dba70326278cbca997dd48`。从基线根目录逐次运行 `python -B tests/native_pipe_handoff_owned.py <case>`。夹具预设 500 ms 终局预算、150 ms 计时容差及终局返回后 2 秒的恢复上限。表中时间以每例的起点计，记录的是观察到完成的时间。

| 场景 | 终局返回（ms） | 首次恢复尝试（ms） | 观察到旧 I/O 完成（ms） | 次局首个有效夹具样本（ms） |
| --- | ---: | ---: | ---: | ---: |
| `single`，1 MiB 出站写入，旧客户端停止读 | 510.494 | 510.543，首次打开返回 231 | 510.647，取消完成 995 | 510.774，同名重新接入 |
| `late`，异名双管，旧读正常迟到 | 515.279 | 515.305 | 515.505，正常完成 | 515.491 |
| `pause`，原连接空闲 16 秒 | 无 | 无 | 无在途旧 I/O | 16002.264，仍用原连接 |
| `multiple` 和 `late-shared`，同名第二实例 | 到达夹具终局超时 | 第二次 `CreateNamedPipe` 返回 5 | 无交接计时 | 无 |

单实例请求取消前的真实非阻塞查询为 996。请求取消后首查为 995，另重复八次，首查均为 995。`delayed-cancel` 用受控 Windows 调用驱动基线的实际 `NativePipe._io` 与 `close()`。模拟时钟显示 500 ms 后请求取消，I/O 包装层在 1500 ms 返回，首次关闭在 2500 ms 返回且保留缓冲区、`OVERLAPPED`、事件与管道句柄，完成通知后按事件、管道顺序释放。基线的六个定向 pytest 文件合计 178 项通过。

夹具将原局前缀序号 1 和 ACK 1 保留在账本。撤销旧凭证后，次局序号 2 在同一自有进程、同一夹具来源和世代验证入账，随后 ACK 2。异名对照让旧回复复用同一请求号并在新样本后实际完成，夹具拒绝旧回复和旧 ACK，原局尾部仍为未知。双向客户端 `CreateFile` 以及同名第二实例在 Multica 运行器返回 Windows error 5。已用普通与 `LOCAL` 名称、创建者专用 DACL 及最小客户端写权限复核。

Roland 在独立 Windows x64 PowerShell（build 26200、Python 3.10.10 x64）从 `f89c33e` 复跑。同名 `multiple` 在约 502.3 ms 得到次局夹具样本，旧写随后以 995 完成。`late-shared` 在约 510.6 ms 得到次局夹具样本，迟到回复与旧 ACK 均被拒。独立双向预检还验证了两条同名 Win32 双向实例同时在线且分别可读写。

托管 Windows build 20348、Python 3.10.10 x64 从夹具提交 `49b15e6` 运行同一出站夹具。三例退出码均为 0，stderr 为空。四个时点沿用上表口径，原始 JSON 位于 `native-terminal-handoff` 回执。 [托管回执](https://github.com/ChildeRolando/ArkDPS/actions/runs/46825519936)

| 场景 | 终局返回（ms） | 首次恢复尝试（ms） | 观察到旧 I/O 完成（ms） | 次局首个有效夹具样本（ms） |
| --- | ---: | ---: | ---: | ---: |
| `single`，单实例旧写阻塞 | 488.861 | 488.896，首次打开返回 231 | 489.040，取消完成 995 | 489.211 |
| `multiple`，同名双实例旧写阻塞 | 501.122 | 501.156，首次打开成功 | 501.432，取消完成 995 | 501.381 |
| `late-shared`，同名双实例旧读迟到 | 504.226 | 504.260 | 504.514，正常完成 | 504.494 |

本轮单实例在确认退役后 0.171 ms 交付首样本。双实例的首样本分别早于旧 I/O 完成 0.051 ms 和 0.020 ms，验证了退役与交付可重叠。`late-shared` 验证了复用请求号的旧回复和旧 ACK 均被夹具账本拒绝。数值为单次观察，用于比较交接顺序。

目标 DLL 从恢复基线 `805939a93ffd4785060ee0df305ac764eb49fe09` 构建，SHA-256 为 `7189753562af88e65d83376d3c447bf9f65d01f01bcfc727f420aa495547ea68`。[产品路径夹具](../tests/native_terminal_handoff_owned.py)复用该基线的自有子进程。它在真实终局读提交后让自有回调跨过截止时间，记录 `CancelIoEx` 返回后的首个非阻塞完成查询。996 证明查询时仍在途，995 证明查询时取消已完成。续接后验证原 ACK 2 保留，未交付 ACK 3 被拒，同一子进程的下一次回调产生序号 3，读出后才 ACK 3。

夹具通过 `NativeHookEventProbe.read_terminal_tail` 发起终局读取，并用产品探针恢复连接。宿主负例在交接前保留旧战局的起始区间，并注入一条缺少已入账依据的旧作用域待确认 ACK 3。新连接交付次局序号 3 后，旧读经 `NativeHookEventProbe.read_round_start_range` 因区间已入账被拒，旧 ACK 经 `BattleRuntime.settle_event_ack` 因战局已变更被拒。此时 DLL 已可接受 ACK 3。夹具核对两个连接的请求号均未变化、宿主和 DLL 的 ACK 仍为 2、原终局仍为未知，随后由当前所有者提交并核验 ACK 3。回执的 `stale_host_dispatch` 记录两项准入结果及请求号。

同一托管运行的产品夹具 `49b15e6` 配对恢复基线 `805939a`。DLL SHA-256 为 `e746d4a24a43e8dc0be4a12691f63a43f34634342d841a31e263ce26f13021af`，退出码为 0，stderr 为空。终局 489.476 ms 返回未知，489.740 ms 发起恢复，489.369 ms 观察到旧客户端 I/O 完成，首查为 995。960.206 ms 同一子进程交付次局序号 3。这次历史回执验证了旧 `NativePipe` 的直接请求准入，以及原前缀 1–2、世代 1 和 ACK 2 的保留。当前探针读出后确认 ACK 3。 [产品回执](https://github.com/ChildeRolando/ArkDPS/actions/runs/46825519936)

在独立 Windows 会话中，先将 `$baseline` 指向准确恢复基线工作树，将 `$dll` 指向其 `runtime/native-pc/native-event-runtime/ArkDPS.NativeEvents.dll`。从本 PR 工作树根目录运行以下命令，回填 JSON 与退出码。

```powershell
python -B tests/native_terminal_handoff_owned.py --baseline $baseline --binary $dll
```

Roland 于 2026-12-02 在独立 Windows x64 PowerShell 运行 `46f1ec6` 的产品夹具，配对恢复基线 `805939a` 和上述 DLL。退出码为 0，stderr 为空。终局在 500.528 ms 返回未知，500.667 ms 首次尝试恢复，926.639 ms 在同一采集进程交付序号 3 并随后 ACK 3。原前缀 1–2、队列世代 1 和 ACK 2 保留。提前 ACK 3 被拒，钩子在切换期间持续在线，显式停止后已静默。取消返回为 500.466 ms，500.485 ms 首查返回 995，提供了真实取消完成证据。

<details>
<summary>独立 Windows 会话的原始 JSON 回执</summary>

```json
{
  "dll_sha256": "7189753562af88e65d83376d3c447bf9f65d01f01bcfc727f420aa495547ea68",
  "process": {
    "pid": 32596,
    "created": 134406636265607460
  },
  "previous_prefix": [
    1,
    2
  ],
  "terminal_return_ms": 500.528,
  "terminal_outcome": "unknown",
  "first_recovery_attempt_ms": 500.667,
  "resume": {
    "acknowledged": 2,
    "delivered": 2,
    "queue_epoch": 1,
    "sequence_floor": 0,
    "transport_resume_version": 1
  },
  "first_valid_next_sample_ms": 926.639,
  "next_event": {
    "phase": "next",
    "sequence": 3
  },
  "next_ack": 3,
  "status": "pass",
  "old_client_io": [
    {
      "cancel_return_ms": 500.466,
      "cancel_error": 0,
      "completion_observed_ms": 500.485,
      "completion_status": 995,
      "completed_bytes": 0,
      "first_completion_query": 995
    }
  ]
}
```

</details>

### ARK-32 实测取消后的在途窗口

在 Windows build 26200 上，[Win32 竞态夹具](../tests/native_pipe_cancel_race_owned.cpp)令真实 1 MiB 管道读写先挂起，再并发启动对端传输和取消。夹具在 `CancelIoEx` 返回后直接用 `GetOverlappedResult(..., FALSE)` 查询同一个 `OVERLAPPED`。返回 996 时等待该操作的事件，再查询最终状态。操作、缓冲区、事件和句柄保持存活至完成。以下为同一可执行文件的连续三次运行，每次数 4,096 次服务端写和 4,096 次客户端读。

| 运行 | 服务端旧写在取消成功后首查 996 | 客户端旧读在取消成功后首查 996 |
| --- | ---: | ---: |
| 1 | 23 | 0 |
| 2 | 29 | 0 |
| 3 | 28 | 3 |
| 合计 | 80 / 12,288 | 3 / 12,288 |

第一次运行的旧写 trial 98 与第三次运行的旧读 trial 1900 均记录 `cancel=0 first_query=996 final=0 bytes=1048576`。这两笔操作在取消调用成功后仍在途，随后完成了正常传输。另外观测到 6 次取消返回 1168 后首查 996，表中的成功取消计数只计 `cancel=0`。台账同时保留产品场景的 995，以及这些受控对端竞态产生的真实 996。

```powershell
g++ -std=c++17 -O2 -Wall -Wextra -Werror -static -o ark32_pipe_cancel_probe.exe tests/native_pipe_cancel_race_owned.cpp
.\ark32_pipe_cancel_probe.exe
```

本次夹具源文件 SHA-256 为 `4d5ec9dae0c8642c18c3a08f5159d4f1a0a31a45d5247584f74bab2973b3a05b`，实测二进制 SHA-256 为 `67cd3375a011cd57fbd49e94f7823da507c37beb1421094c92a532a7ea4164e5`。三次退出码均为 0，计数随线程调度变化。

### ARK-32 清理与交接方案

下一实现候选先保留单实例。终局截止后立即解绑旧请求并回报未知。原连接的退役工作由独立 I/O 所有者处理，持有具体操作及其缓冲区、事件和句柄，发起取消后在恢复预算内查询完成状态。只有确认完成后才断开和重用该实例。应用状态或取消返回值均不能作为释放依据。超预算时保留退役所有权，限制退役对象积压，并报告传输不可用。任一步均不调用 `FlushFileBuffers` 等待对端读完。

若真实测试证实单实例退役无法满足恢复预算，再评估同名多实例。DLL 必须先原子撤销旧实例的业务资格，再按已验证的来源、世代和游标授予新实例消费权。共享状态发布与 ACK 推进均检查当前实例资格。旧完成只能回收原资源。续等终局需满足 ARK-31 的原请求授权。此实验以 Protocol 1 的恢复合同为约束，交接身份计划由两端各自的连接对象承载。独立 Windows 会话已覆盖同名多实例夹具与带 DLL 的单实例同源续接。真实在途窗口支持把 I/O 退役与终局截止分开处理，实施候选再验证产品路径的恢复上限。

## ARK-35 双上限分页与交付

**交付保留同管二分缩页，暂缓主动分页实现。** `805939a` 的自有进程基线已覆盖连续拒绝后在原管小读。主动分页按下列 Protocol 1 单项能力进入独立评审。有代表性的采集负载反复触发上限，且固定输入对照显示编码开销或尾延迟改善时，再决定是否实施。

### 基线复核

Windows x64 用真实 DLL 和自有进程复跑 `transport-recovery`。在同一条已认证的管道，依次触发超大读 `(0,12]` 的 `response_too_large`、`ACK 12` 越界和 `(7,8]` 跳读的 `request_rejected`。三个拒绝后仍在原管用原发布凭证读取 `(0,2]`，逐条得到 1、2 并成功 ACK 2。夹具随后验证暂停 16 秒后的钩子恢复，同源接管回执仍为世代 1、`delivered = acknowledged = 2`，原凭证继续读取事件 3 并 ACK 3。基线的发布层构造回复后可以更新内部 `readThrough`，管道层仍以实际写完的 `wire_delivered` 硬限制 ACK 和跳读。此夹具直接驱动请求，宿主二分路径另由 `test_native_transport_recovery.py` 的 `read` 和 `terminal_read` 回归覆盖。

夹具与 DLL 源码提交均为 `805939a93ffd4785060ee0df305ac764eb49fe09`。夹具 SHA-256 为 `466d012f48c6c8ca8b67efd8a3c785595e92d44ea9497a9c16d32f6751641bec`，DLL SHA-256 为 `3e05e14ce69ef8d917e87fba9235a22ad827778e9640ce9b3a0cf275bf62385a`，构建与 `transport-recovery` 场景退出码均为 0。两端提交、哈希及断言回执收录于 `windows-native-validation-transport-recovery` 工件。[托管 Windows 运行](https://github.com/ChildeRolando/ArkDPS/actions/runs/46910813152)

### 候选能力与配对

| 配对或选择结果 | 约定 |
| --- | --- |
| 分页候选 Python / 分页候选 DLL | 仅在当前认证管道已确认 ARK-31 恢复能力后，且首个业务操作前选择分页。DLL 在 `initialize` / `resume` 的 `result` 公告 `read_paging_version: 1`、`read_paging_max_frame_bytes` 和 `read_paging_max_events`。Python 核验公告，按两端能力取各上限较小值，发送 `select_read_paging` 携带版本、两个选定上限及 `queue_epoch`。DLL 校验当前所有权与世代，完整写出回显选择的关联回复后启用。Python 核验回显后才接收分页形状。接管新管时重新选择并核验原版本与预算，旧管选择无权作用于新管。 |
| 至少一端不支持分页 | 载荷与恢复配对先沿用 ARK-31。公告缺失、为不支持的整数版本，或 Python 未发分页选择时，双方沿已确认的类型化拒绝路径，用原凭证二分缩页。一次性旧配对沿用旧信封、顶层 `error` 和原清理路径，无同管缩页。历史 `805939a` 双端只作为固定配对基线。 |
| 拒绝、丢失或无效的选择回执 | 公告版本类型或 v1 预算畸形、选择被拒、超时、关联失败或回显失配时结束该管业务资格。恢复同一分页读时，新管须能重选原版本和原选定预算，失败时结束本次恢复尝试。耗尽预算按传输不可用处理，保留已验证前缀。状态不确定时无权在该管发送旧形状的业务请求。 |

同管队列换代保留已确认的分页格式和预算。DLL 完成换代并废止旧世代的读和 ACK 资格。Python 校验回执后废止旧窗口、分页游标和待确认 ACK，再以新世代的有效发布开始读取。

v1 候选的默认值也是公告硬上限，每帧 **8,388,608 字节**（8 MiB）、每页 **1,024 条事件**。选定值须为整数，帧预算可降至 65,536 字节，事件预算可降至 1 条。分页预算适用于成功的 `read` / `terminal_read` 响应。有限大小的关联错误须能在最小帧预算内发送。字节预算以实际写出的最终 UTF-8 帧为准，包含 `id` / `result` 信封、分页字段、发布证据、战局或终局字段、`hp_context`、JSON 转义及末尾 LF。基线 8 MiB 硬上限度量 LF 前的 JSON；候选默认预算含 LF，两条限制同时满足。事件数按 `events` 数组长度计，上下文只计入字节预算。

### 请求、续读和确认

- 原请求固定 `publication_token`、来源、队列世代、作用域和 `through` 上界。每次请求沿用 `after < sequence <= through`，校验保留下界、发布上界及可续读前缀。DLL 从 `after` 开始按两项预算选择最长可编码的连续前缀，发送前复核最终帧。选择过程应限制候选投影大小，避免先构建整份超限结果。包括终局字段和 `has_more` 在内的元数据可能随页尾变化，比较长度时以该页尾对应的完整形状为准。
- 成功响应的 `after` 回显请求起点，响应 `through` 是本页实际末序号。未达到请求 `through` 时返回 `has_more: true`，并将 `next_after` 设为本页 `through`。下一请求仅推进 `after`。尾页返回 `has_more: false` 和 `next_after: null`。合法空范围 `after == through` 返回空尾页。只有原合同中明确、验证通过的空 `baseline` 操作能建立起始基线，空页本身不产生事件或 ACK。
- `terminal_read` 请求上界须匹配原发布的终局 fence，每个续请求仍做同一 fence 和原局归属校验。中间页以普通事件页形状返回，保留发布和作用域证据。仅达到终局上界的尾页附原 `terminal_only`、`terminal_read_version` 和 `terminal_boundary`。宿主用原区间起点和尾页证明复核拼接结果后才结算。终局元数据使必需尾页超限时保留终局未知状态。
- 没有可编码的推进页，或必需的空范围信封超限时，返回可关联的 `result.native_request_error`，代码使用 `response_too_large`。记录适用的预算和原请求范围。若单条事件及其逐条上下文已证明无法送达，回执须携带受阻序号，覆盖缺口只登记该序号。无后续证据的尾部保持未知。仅空信封或必需终局元数据超限记录为对应证明无法交付。保留较早的已入账前缀，禁止跳过未交付事件确认更高水位。
- 试编码无交付副作用。DLL 只有在当前所有者完整写出合法连续帧后，才以实际页尾推进对 ACK 生效的交付上界。拒绝、部分写和失去所有权的完成均不推进该水位。DLL 完整写出后客户端仍可能丢页，此时 DLL 交付上界可以领先。Python 关联当前管道和唯一待处理请求，核验凭证、世代、作用域、页界、续读形状、逐条序号和上下文。丢页、迟到、校验失败或入账失败均不产生该页 ACK。续读游标只用于读取。重连使用已验证的前缀和有效发布，业务成功入账才提交准确的 ACK，失败批次未入账部分须重读。

### 成本与验证门槛

二分缩页保留现有配对和入账流程。能装入硬上限的请求只需一次往返。超限时 DLL 先编码大回复才发拒绝，宿主再把区间拆分，同一上下文可能多次编码。以基线夹具的 12 条各带 768 KiB 载荷、无大附带上下文为例，客户端二分预计走 1 次超限及 2 次成功读取（6 + 6），主动分页预计走 2 次成功读取（10 + 2）。这是按预算推算的往返数，成功发送的事件载荷均为 9 MiB。实际总发送字节还取决于拒绝帧、分页元数据和重复上下文；页数降低时也可能受选页编码成本抵消。

主动分页增加一次每管选择往返，并需验证分页与恢复的组合配对、终局尾页组装以及完整写出后的确认准入。小事件很多时，条数上限可使原本一次完成的读取增加往返。后续用相同发布、事件和上下文分别跑两种方式，包括可一次装入、均匀大事件、大小不均、终局和单条无法交付。记录每次选择及 read 请求数、拒绝数、有效事件数、DLL 编码总耗时（含试编码和被拒编码）、峰值临时缓冲、双向实际帧字节和首个有效页及尾页耗时。用同一输入重复比较并保留测量分布，同时满足终局预算、连续性与 ACK 负例，再评审启用。

| 候选隔离验证 | 通过标准 |
| --- | --- |
| 分别让条数和最终字节限制先命中，加入多字节文本、转义、跨页上下文，测试刚好等于预算及多一个字节 | 同一凭证下记录满页和尾页的实写字节、事件数及游标。拼接后事件与上下文和单次读取对照一致，逐条连续、无重复、无越界。 |
| 空范围、显式空基线、单条或仅元数据超限、请求跨保留边界或发布上界 | 空页结束且无事件 ACK。只在合法基线操作建立读起点。超限或越界无跳读，拒绝后可在原管小读仍保留且无须跨过受阻序号的范围。无法交付区间以直接证据为准。 |
| 终局多页、空终局尾页或终局必需上下文超限，加入错 fence、跨局和凭证失效对照 | 中间页无终局授权，尾页与原局的发布和 fence 完全匹配。上下文超限、失配或失效保持未证尾部，宿主不结算或确认该范围。 |
| 四种分页支持配对，附旧一次性对照；注入错误回显、丢失选择及接管后能力变化 | 只有两端在当前管确认相同 v1 预算后才使用分页形状。恢复配对未选择时仍可同管缩页，旧配对按原路径处理，选择失配不发业务请求。 |
| 部分写、写完但客户端丢页、撤权后迟到、关联正确但页验证或入账失败 | 分别记录 DLL 交付、宿主入账及真实 ACK。校验可见 ACK 上界与新管归属。只有重读后被接纳并入账的连续前缀获得 ACK。 |

候选通过独立协议评审后，先为具备相应能力的 Python / DLL 配对登记 Windows 实管道用例，再使用固定的夹具提交及 DLL 源码提交取回原始帧、水位和退出码。现有 `transport-recovery` 套件只验证基线，分页边界、混搭和丢页用例列为候选验收。

## ARK-34 连续容量重置与覆盖对账

原始采集队列容量满与规范化保留容量满分别取证。每次重置断言同一进程和来源存活，故障及新世代可证，原始丢弃下界与真实 ACK 独立可查。旧发布窗口、待确认 ACK 和控制待办随世代切换失效。已入账历史保留，恢复从验证过的新基线开始。若同一卫戍仍能用原生进程、battle/scope 和时间边界独立验证，重置后的新事件可进入同一业务作用域的下一覆盖片段。

| 隔离注入 | 通过标准 |
| --- | --- |
| 同一自有进程从 E 到 E+1 再到 E+2，分别制造原始队列满与规范化保留容量满，并互换顺序做对照 | 对每次故障记录具体原因、世代、丢弃下界、真实 ACK、实际钩子状态。两次各推进一代，保留同一健康来源。 |
| 吞掉一次已执行的重置回复，补取并重复读取。向 E+2 提交 E 和 E+1 的旧窗口与 ACK，再注入结构错误 | 只凭匹配的一份回执切段，重复读取不执行新重置。跨代读/ACK 均被拒，结构错误与未知 `replay_gap` 无权重置。 |
| E+1 已验证重置回执、首个新页入账前再次断管 | 以真实 ACK 和入账均为 100、丢弃下界为 120 的夹具，断言从 `after=120` 续读，101–120 仍是覆盖缺口，续接无伪造 ACK 或再次换代。对照回执下界不匹配、真实 ACK 超出原始范围但不超过下界，以及有效上界超过可证交付，逐项断言拒绝。 |
| 在同一卫戍范围内接受重置后首批新事件，再加入一批归属未证实或已跨局的事件 | live、回放和历史逐段对比来源、作用域、已入账序号、缺口及统计。已入账记录恰好一次，真实缺口可追溯，无跨局归属或伪造 ACK。 |

## ARK-33 致命首因、诊断与停用

### 单独评审的只读诊断候选

基线 `805939a` 只在终止业务连接时尝试发送带 `runtime_failure` 的顶层错误。本次写出失败或宿主丢失回复后，原生首因无法经基线协议补取。基线 `stop` 的持证路径仍可执行已获授权的停用。成功回执保留 15 秒，重复读取已缓存的回执不应再次调用原生停止。

候选沿用 ARK-31 的 Protocol 1 和请求信封。DLL 在初始化结果内公告 `fatal_diagnostics_version: 1`。候选 Python 按 ARK-31 校验配对及来源后，在认证业务连接上于首个业务请求前发送 `select_fatal_diagnostics`，提交能力版本 1。选择结果包含同一版本、该来源在本次初始化中分配的 `source_instance`、进程实例 `process_instance` 及独立的 256 位随机凭证 `diagnostic_token`。DLL 完整写出关联的选择回复后才激活凭证，Python 校验版本、回复 ID、来源及进程出生时间后才使用。凭证随原来源跨业务管道续接，续接不重新签发或延长凭证寿命。缺少公告按固定配对走既有路径。能力值有误、选择未确认或丢失确认时，Python 不发只读查询。

只有已锁存致命状态的原来源可在只读连接上响应 `fatal_diagnostics`。请求携带版本 1、原 `diagnostic_token`、`source_instance` 和 `process_instance`，响应须关联该连接的请求 ID。Python 同时核验管道服务端 PID 与原进程句柄身份。凭证只授权此操作，连接处理一条请求后结束。只读连接没有业务连接、游标、ACK、队列重置、模式控制或停止权限，业务连接也不接受诊断凭证。用错凭证、错来源、错进程实例、未锁存或已过期时均返回同一个有限拒绝码 `fatal_diagnostics_unavailable`。端点已关闭也按诊断不可用处理。任何拒绝都不得改变连接所有权或采集状态。

只读窗口从锁存首因起按原生单调时钟保留 15 秒，边界包含起点、排除到期时刻。读取次数、断管或清理结果更新均不延长窗口，原进程退出立即结束其寿命。锁存首因并关闭准入时即发布诊断快照，首个业务错误回复开始写入前，匹配的只读连接已可查询。回执只含版本、来源及进程实例、经过现有有限诊断过滤器的首因、准入关闭状态、钩子禁用结果和排空结果。首因保持不变。禁用及排空状态初始为未知，取得证据后更新，清理失败单独记录。禁止回显凭证、原始异常、内存地址和路径。

诊断连接须能独立接受、处理并回复查询。诊断和物理禁用都不得等待旧业务写入、取消完成或句柄退役，诊断也不得阻塞物理禁用或原所有者的清理。旧 I/O 所有者继续持有其句柄、`OVERLAPPED` 和缓冲区，直至确认 I/O 实际完成。

已确认只读能力的 Python 宿主在首次发现业务回复超时或丢失时立即另开只读连接。连接和查询共用独立的有界预算，无需等旧业务 I/O 退役或业务重连完成。宿主的业务回复等待须给诊断尝试留出时间，不能等满可能占用整段窗口的旧写入预算才启动查询。补证不可用时继续按已有证据判断，首因、禁用及排空各自保留未证明的状态。

### 证据与所有权

| 状态 | 证据和宿主动作 |
| --- | --- |
| 传输不可用 | 管道失败或重连预算耗尽。保留最后可信入账和 ACK，停钩和排空记录为未知。若独立快照源通过准入，可以继续累计快照，事件尾部保留未知。 |
| 原生致命 | 校验已认证、可关联的首次错误或只读回执中的致命证据。首因、关闭准入、物理禁用和排空各自记账。只有原生确认禁用成功才能报告已禁用。回调数为零但发布前缀损坏时，保留排空失败及未知尾部。 |
| 显式停用 | 记录已授权的同一次意图。发出请求、关闭准入或还原指令字节均不足以确认排空。只在匹配来源的回执同时有 `native_quiet: true`、整数 `active: 0` 且无错误时确认排空。复取成功回执须保持相同内容。 |
| 原进程退出 | 用打开的原进程句柄验证实例身份及终止信号。退出终结该实例的内存、回调和诊断寿命，不能补发原生排空回执。同 PID 不同出生时间须重新准入。 |

排空未证实时保留清理所有权、原进程句柄和回调代码。已证排空或已证原进程退出后才能交还会话所有权。基线 DLL 已 pin，交还会话不导致卸载。等待回调由现有运行时所有者执行，`DllMain` 无同步排空等待。

累计快照的准入条件是兼容且仍连通的独立采集器、相同且仍存活的进程实例，以及已有的快照作用域和数据准入检查。致命回执或停止意图本身不授予快照权限。主动停用不自动重启事件采集，已退出实例不能继续取其快照。任何降级都保留已入账前缀，不确认未验证的事件尾部。

### 隔离验收与实机门槛

| 隔离输入 | 必须留存的证据 |
| --- | --- |
| 自有进程触发可证明的发布或回放结构致命，分别交付和吞掉首个错误回复 | 对照相同故障的有限首因，记录原生拒绝新准入和钩子指令字节实际恢复。在另一路径触发清理失败，检查首因稳定、禁用与排空结果相互独立，已入账及 ACK 均不前移。候选另测首个错误整帧写失败。 |
| 自有进程触发同一结构致命，受控保持首个业务错误写入挂起，等待宿主的业务回复超时 | 记录首因锁存、写入挂起及完成、宿主超时及发起独立查询、完整诊断回执及指令恢复时刻。用原生 I/O 完成状态证明，旧写入在宿主取得同一首因和观察到指令恢复时仍未完成，两项均发生在原生 15 秒窗口内。保持原进程存活，到期时及之后用刚才成功的凭证复取，须拒绝或端点已关闭。核对旧 I/O 资源仅在实际完成后释放，诊断查询不授予业务所有权，已入账和 ACK 不前移。 |
| 首个错误丢失后重复只读，错凭证、错来源、错出生时间、到期前后各一次 | 记录版本、关联 ID、单调时钟和固定到期边界。越权请求覆盖 `stop`、`resume`、`read`、`ack` 和 `queue_reset`，验证无业务副作用。另测查询前源健康及能力未选择。 |
| 原回调已进入并阻塞，获授权停用时吞掉成功首回执 | 观察禁用后原调用仍在途、仍能从原代码返回，排空前不释放所有权。比较两次恢复读取的完整回执和实际停用次数。补做排空超过预算的负例，已恢复指令字节时仍不得确认排空或重发停止。 |
| 健康源仅断管、认证致命、主动停用、原进程已退出 | 在四个独立夹具中核对状态与审计记录。独立快照同时覆盖可继续和失配拒绝，检查事件尾部不 ACK。退出对照使用原句柄，另测同 PID 错出生时间及退出无法证明时仍保留所有权。 |

正式实机验收前须补齐候选 Python 与 DLL 匹配配对的上述隔离结果，记录两端提交、DLL 和夹具摘要、脱敏请求回执、回调进入与返回以及所有权释放时刻。随后固定实机候选、游戏版本和采集器版本，核验同实例快照连续、事件缺口归属及回放与历史的一致性，并核验游戏正常退出后新版进程重新准入。故障注入和丢包负例留在自有进程。实机验收另行安排。

### ARK-33 基线复跑

使用独立的 `805939a` 检出。引擎夹具链接该版本的真实引擎、回调汇编和 MinHook，只调用自有函数。三项通过。致命回放故障的首因是版本 1、阶段 6、原因 3，后续停用恢复了指令字节且排空失败，首因稳定。正常停用时指令先恢复，在途调用返回 124 后回执确认排空且执行一次。排空超时时已恢复指令，调用仍在途，稍后仍返回 124。夹具源文件 SHA-256 为 `4181374a8167aebf4c60714f47dcbf7fb2ecdcc5d8a6974d7576e1d152c8e065`，二进制 SHA-256 为 `d92b5e62413b2ae08c6f40ca34b60ccdf9c8ec4b7e3a02314c19190a36a64c38`。

宿主定向回归 297 项通过，覆盖独立快照准入、未确认退出时保留所有权、确认退出与真实排空回执两条释放路径。其中进程和管道响应由宿主夹具模拟。既有引擎首因夹具 `native_runtime_failure_detail_owned.py` 另有 8 项通过。

本机在打开实 DLL 的双向命名管道时收到 Windows 错误 5。首轮托管 Windows 作业打开了管道，`fatal` 和 `fatal-dropped` 均退出 0，`stop` 因慢调用钩子缺少完整捕获合同而在初始化阶段退出 1。 [首轮托管结果](https://github.com/ChildeRolando/ArkDPS/actions/runs/46827215848)

修正慢调用夹具后，托管 Windows x64 的 `shutdown-receipts` 三项均退出 0。夹具提交 `c954f7199aab0458305206ccb8207b15c3e46d28`，DLL 源码提交 `805939a93ffd4785060ee0df305ac764eb49fe09`。Windows 检出的夹具文件使用 CRLF 行尾，SHA-256 为 `605bc52925678ec947991dc794d305c8d29cca9dca49ed73f0cc019359648b90`。DLL SHA-256 为 `601098766a2fff8d3c29bd7d740c648e3a330c06e8a058c9610b9993aeec846a`。 [复跑原始工件](https://github.com/ChildeRolando/ArkDPS/actions/runs/46909612994)

| 实 DLL 场景 | 托管证据 |
| --- | --- |
| `fatal` | 首个错误送达宿主，回执首因为版本 1、阶段 6、原因 3。确认实际停钩，排空未获确认。 |
| `fatal-dropped` | 夹具在线路边界观察到相同首因，随后在宿主解码前丢弃完整回复。宿主没有首因，进程仍存活且钩子已禁用，排空未获确认。 |
| `stop` | 停止请求前原生计数有 4 个在途调用。从启动慢调用到观察到恢复指令约 31 ms。4 个调用都正常返回，回执记录 4 对进出回调、一次原生停止、`native_quiet: true` 和 `active: 0`。宿主解码前丢弃首个完整回执，随后两次重新连接均取回相同内容。 |

以上为恢复基线隔离证据。单项只读诊断是待独立评审的合同，权限、到期边界、整帧写失败及首个错误写入持续挂起仍需实现候选取证。以下命令适用于可开启双向命名管道的 Windows x64 环境。变量分别指向基线检出、带相邻构建清单的基线 DLL、已验证的离线依赖缓存。引擎夹具要求 `g++` 来自 MinGW-w64，输出目录须尚不存在。

```powershell
python -B tests/native_shutdown_engine_owned.py --baseline $baseline --dependencies $dependencies --output $output
foreach ($scenario in @('fatal', 'fatal-dropped', 'stop')) {
    python -B tests/native_shutdown_receipts_owned.py --baseline $baseline --binary $dll $scenario
    if ($LASTEXITCODE -ne 0) { throw "Owned scenario failed: $scenario" }
}
```

## 验收台账

| 状态 | 当前证据与门槛 |
| --- | --- |
| 已有隔离通过 | `805939a` 的定向回归和既有最终 DLL 隔离报告覆盖超大回复拒绝与后续小页、16 秒暂停、主动关管后同源续接、单次规范化保留容量重置及丢失回执、显式停用丢回执。另有首个原生发布失败可见的负例回执。rc.53 第 12 回合只记录原生发布失败，首因未保存。 |
| ARK-30 复核 | 恢复树的 `test_native_transport_recovery.py`、`test_native_queue_recovery_lifecycle.py`、`test_native_same_source_rescan.py` 共 49 项通过。两项现有 DLL 隔离脚本本轮均在打开命名管道时遇到 Windows error 5，本轮隔离复跑无结果。 |
| ARK-32 隔离通过 | 真实出站管道覆盖单实例旧写阻塞、迟到和 16 秒暂停。独立 Windows 会话通过同名交接夹具、双向实例预检、ArkPie DLL 同源次局续接及真实取消完成（995）。Win32 竞态夹具在服务端写和客户端读上观测到取消成功后仍在途（996）。受控完成覆盖基线额外等待与资源保留。 |
| ARK-35 基线复跑通过 | 自有进程真实 DLL 完成连续三次拒绝、同管同凭证小读及 ACK、16 秒暂停和同源接管。见 [ARK-35 基线复核](#基线复核)。主动分页矩阵待候选实现。 |
| 候选新增通过 | 待子票实际执行后填写。每行记录候选提交、DLL 与夹具哈希、配对版本、受控故障及负例、真实请求/响应和断言。涉及时间时记录阶段耗时，涉及覆盖时关联 live、回放和历史。 |
| 实机未验证 | 隔离新增用例通过后，另行确认候选版本、游戏版本、实机安排及负责人员。至少覆盖终局续接、连续小局和长暂停，记录首因、缺口、恢复耗时和次局首个有效样本。 |

ARK-32 用此合同验证 I/O 交接，ARK-34 用既有回执和候选验证跨代边界。ARK-35 和 ARK-33 的新增行为采用各自所需的单项能力，沿用 ARK-31 的兼容矩阵。故障注入使用自有进程和固定输入。

既有所有权见 [桌面运行时](desktop-runtime.md#进程与所有权)、[原生采集 worker](native-capture-worker.md)。恢复源码入口为 [Python 观察器](../native_pc/native_hook_source.py)、[管道服务端](../native_pc/native_event_runtime/server.cpp)、[原生引擎](../native_pc/native_event_runtime/engine.cpp) 与 [采集会话](../collection_session.py)。恢复提交内的隔离脚本为 `tests/native_transport_recovery_owned.py` 及 `tests/native_queue_recovery_owned.py`，宿主回归入口为 `tests/test_native_queue_recovery_lifecycle.py`。

输入材料为 Neon《目标架构与重构蓝图》与《双端协议与状态机细化规格》。两份材料的 SHA-256 记录在原规划提交 `6ecfd0c`。

## ARK-37 全失败路径作用域复核（2026-12-03）

本表审阅以 `839b4a1` 为基线的本轮修复树，覆盖 Python 观察器与启动管理器、会话退役、服务端请求及外层异常、JS 发布和回放、原生队列及回调入口。最终提交、DLL 摘要和原生隔离结果以对应 Windows CI 回执为准。**宿主 `FAILED`、原生关闭准入、物理停钩、回调排空是不同事实**，不能从其中一项推定其余各项。

| 层与触发条件 | 最小故障范围及恢复动作 | 真正终止边界与验证入口 |
| --- | --- | --- |
| Python：未知构建、错误进程出生身份、未完成 VM 初始化或初始握手/能力失配 | 未完成来源准入，禁止发布 `READY`。可恢复的已选源首控制请求先走同源管道恢复；其余准入失败执行有证据的清理。 | `INCOMPATIBLE` 或启动阶段 `FAILED` 表示观察器未准入，不等于钩子已排空。[启动与清理回归](../tests/test_native_pc_native_hooks.py)、[启动重连回归](../tests/test_native_transport_recovery.py)。 |
| Python：初始化回复尚未验证即丢失，或恢复能力未选择/旧配对 | 没有可认证的恢复合同，不凭存活 PID 创建新事件源。选择意图已发且回执未知时，只可用原 token 认证 `resume`，逐项核验版本、epoch、floor 和 ACK 范围。 | 验证通过后才确立 endpoint；拒绝/失配保留 stop-only 清理权限，不伪造 `READY`。[lost-selection 正负例](../tests/test_native_transport_recovery.py)。旧一次性协议仍按原生命周期结束。 |
| Python：已配对管道超时、断开、超限帧、解码/关联失败，包含终局 `0.5s` | 毒化具体管道，保留来源、旧游标、未确认尾部及 I/O 资源，按预算认证同源新管。预算耗尽仅返回 `ObserverReadRetry`。 | 不转来源 `FAILED`，不因终局截止停钩；旧 I/O 以实际完成而非 `CancelIoEx` 返回释放。[传输回归](../tests/test_native_transport_recovery.py)、[旧 I/O 夹具](../tests/native_pipe_cancel_race_owned.cpp)。 |
| Python：完整 `NativeRequestRejected`、发布 token 失效、单次采样被拒 | 拒绝本次操作或废止本次 sample request，保持健康管道。超大读在同凭证连续范围内缩页。 | ACK 完整拒绝仅使该逻辑游标不可继续确认；禁止跳读、跳 ACK，不能据此停健康来源。[拒绝与分页回归](../tests/test_native_transport_recovery.py)。 |
| Python：epoch、reset receipt、页界、发布证书或绑定证据失配 | 拒绝当前覆盖窗口/帧，缺口保持未知，重读或重新取得合法证据。 | 不给失配批次 ACK，不把绑定失败写为原生停钩证据。[队列换代回归](../tests/test_native_queue_recovery_lifecycle.py)、[传输回归](../tests/test_native_transport_recovery.py)。 |
| Python：可选诊断开关、observer 日志 sink、已消费配置文件删除失败 | 诊断普通异常只取消该次诊断；配置文件记录本地 cleanup error 并在释放时重试。只包诊断调用，不包 collector、入账和 ACK。 | 不撤销成功 `READY`，不退役健康来源；资源/取消信号仍沿既有规则可见。`archive_ready` 批次证据写入仍是严格门禁。[会话](../tests/test_collection_session.py)、[诊断/配置清理](../tests/test_native_pc_native_hooks.py)、[历史批次](../tests/test_battle_history.py)。 |
| 启动管理器：查询 API `5/299` 或存活/出生信息暂不可核验 | `WAITING_PROCESS/process_query_pending`，保留原 lease、prepared 及凭据；`wait_ready` 继续原总预算。 | 仅从保存的原 `READY`，在同 PID/birth/路径重新验证且原观察者仍健康后恢复；死亡、出生变化、已失败/已关闭来源不复活。未 adopt wrapper 可释放；未领取准备的 TTL 真过期仍释放并禁止同出生实例重注入。[管理器正负例](../tests/test_native_pc_native_hook_runtime.py)。 |
| Python：运行期未被上述窄作用域处理的原异常 | `_raw_request` 保留首次请求、管道与 cursor lifetime 关联后标宿主 `FAILED`；资源/生命周期异常继续抛出。 | 只有匹配且可归属的失败证据允许独立快照降级；累计快照仍须独立准入。`FAILED` 不宣称原生已停止。[首因](../tests/test_native_pipe_failure_origins.py)、[快照与所有权](../tests/test_native_pc_observer_session.py)。 |
| server：已认证、已选择恢复的 `SafeError` | 有关联 ID 时返回 `result.native_request_error`；无可用 ID 时只退役连接。 | 不触发来源停止。初始化/旧未选协议按原准入边界处理；未认证连接没有事件或 ACK 权限。[真实管道拒绝/续接](../tests/native_transport_recovery_owned.py)。 |
| server：请求内 `std::exception` | 初始化失败、显式 stop 或独立健康查询确认 producer failed 才走终止分支；其余已选健康来源为关联拒绝或连接重建。健康查询本身失败不证明 producer failed。 | `resume` 认证或健康查询未知时不能授予游标；未知结果不增加 wire delivery。[真实管道](../tests/native_transport_recovery_owned.py)、[故障与停用回执](../tests/native_shutdown_receipts_owned.py)。 |
| server：请求未知异常、读帧/分配异常逃出 `serve`、编码/写回复失败 | 已选择恢复、未 stop 且 producer 无致命证据时退役本连接并重建；完整写完才推进 `wire_delivered`。 | 合法 select 意图在构造回复前启用原 token 的认证续接资格；Python 仍须验证 resume 回执才使用。部分写、迟到或丢回复不授予额外 ACK。[选择丢回复](../tests/test_native_transport_recovery.py)、[真实传输/取消](../tests/native_transport_recovery_owned.py)。 |
| server：监听器故障或空闲/暂停 | 健康已选来源重建监听器并有界退避；15 秒正常空闲不能终止来源。 | 未准入来源超时、原 producer 已致命，或显式停止回执保留窗口到期，才结束对应服务器生命周期。[传输长暂停](../tests/native_transport_recovery_owned.py)。 |
| JS 发布：optional projection 无法克隆、非有限/循环数据、单份 metadata 超预算 | 返回 `native_publication_projection_unavailable`；保留 canonical store 和最后合法 mark。可重新构造普通投影。 | journal `failure` 保持空，marks/latest、serial/rawClosed、发布及读/ACK 水位均不前移。[发布 journal](../tests/native_pc_publication_journal_fixture.js)、[发布诊断](../tests/native_publication_failure_diagnostic_fixture.js)。 |
| JS 发布：copy、marks 数组扩容或 receipt 分配失败 | 全部克隆、数组及回复准备完毕后才交换引用提交；失败保留完整旧状态，同 leave record 可以重试。 | 不允许先淘汰旧 mark 再因分配失败留下半提交。Node 注入覆盖 copy/slice/push；真实 VM 内存限制另由采样引擎夹具验证。[journal](../tests/native_pc_publication_journal_fixture.js)、[采样引擎](../tests/owned_sampling_checkpoint_test.cpp)。 |
| JS 发布：非 canonical 事件、序号/票据回退、错误终局 fence 或真实存储前缀损坏 | 保持完整性硬失败；canonical+最小证书总容量失败，在具备原生容量恢复合同的配对上进入 queue recovery，旧无合同夹具保留 hard failure。 | 不把伪造来源/票据/终局证据降为普通投影重试。正常 publish 从不等同 read 或 ACK。[journal 硬负例](../tests/native_pc_publication_journal_fixture.js)、[发布容量](../tests/native_publication_failure_diagnostic_fixture.js)。 |
| JS/native 回放：普通记录处理异常、provider 转换/分配异常及被业务 catch 吞掉的 VM 失败 | 只有当前原生 lease/ticket、完整性和无不安全副作用证据共同成立，才签发记录失败并进入 `replay_exception=11`。关闭队列写入，等在途写者退出后换代。 | 记录 VM 失败独立于 `invalid_plan`，不可被后续成功读覆盖；无 pending VM 异常、失配 lease/provider、错误 mode/root/checkpoint 等仍是结构失败。[桥接](../tests/native_pc_replay_dispatch_fixture.js)、[真实引擎](../tests/owned_bounded_replay_test.cpp)、[真实 DLL](../tests/native_replay_recovery_owned.py)。 |
| 回放诊断：失败已获原生证明，随后异常文字/异常对象构造出现 C++ `bad_alloc` | 在分配之前保存 `replay_failure_proven` 的 POD 事实；进入/准备新记录、采样绑定或成功 reset 前清除，不能从旧错误借用证明。跨 JS 的 native exception pointer 保留原始异常类型。 | 只有已有证明、无 `replay_unsafe`、无 terminal fault 且存在 reset 合同时仍归 `11`；无证明的 `bad_alloc` 不自动降级。格式化失败不能推翻已证明的记录作用域。[真实原生分配注入](../tests/owned_bounded_replay_test.cpp)的 `callback-diagnostic-allocation` / `callback-exception-allocation`，同时保留 `bare-exception` 和结构性负例。 |
| QuickJS 2025-09-13：内建属性首次惰性构造遇到 OOM | 未补丁版本的 `JS_AutoInitProperty` 在检查异常前已经释放 realm 并把属性改为 `undefined`。自有进程中已实际复现：第一次采样 OOM 正确返回重试，随后 `WeakSet.prototype.delete` 已非函数，下一次 sampling authority 消费反而变为 hard `9`。 | [本地补丁](../native_pc/native_event_runtime/quickjs-2025-09-13-autoinit-retry.json)仅为 `JS_AUTOINIT_ID_PROP` 保留失败 descriptor/realm；未发布对象失败即释放，三种 list initializer 均检查 pending exception，防止提交部分构造的 C 函数。MODULE_NS 等其他 lazy 类型不变。未补丁负例与补丁后的真实 VM 同实例恢复对照均已验证，入口为[采样引擎](../tests/owned_sampling_checkpoint_test.cpp)的 `--journal-resource`。不以产品预热绕过此故障。 |
| 图/模式发布：草稿构造失败、尚未发布的候选被拒、旧图退役时分配失败 | 候选先准备后提交，失败保留旧图/epoch；原生只接受精确同 ticket/configuration 的提交或拒绝证明。退役待办保留重试。模式提交后核验预分配的整数 receipt，不再进行字符串转换。 | 原生图已提交但 JS 未确认、提交证明失配、越权 live read 等不具备安全重试证明，仍终止。mode receipt 结构/epoch 真失配仍硬失败。[模式事务](../tests/native_pc_capture_mode_fixture.js)、[图提交证明](../tests/owned_bounded_replay_test.cpp)、[采样模式提交](../tests/owned_sampling_checkpoint_test.cpp)。 |
| engine：采样请求/回复准备、journal 调用或 receipt 解码的可证明资源不足 | 在无不安全回调、无 terminal fault 且阶段可证明尚未越过原生提交的情况下重试当前采样事务；不重建来源。所有 token 字符串等分配在提交前完成，最后只交换已准备的值。 | 裸 `JS_EXCEPTION` 没有相应 VM/lease 证据，或采样证书真失配，不能借用资源重试路径。所有早退都结束 `replay_active` 和 sampling record 所有权。[真实 VM 资源与 receipt 负例](../tests/owned_sampling_checkpoint_test.cpp)。 |
| native：`threads_full=2`、`depth_full=3`、`queue_full=4`、`retention_full=10`、`capture_budget=12`、`entry_unavailable=13` | 仅队列范围恢复；`12` 区分合法读数/字节/投影预算耗尽与结构性 bounds。已准入 leave 使用原在途线程的 lane，不以额外 OS 查询失败误判身份。 | reset 须等待写者安静；线程槽容量另清退安静 owner、推进 generation/tag，不能复用仍有旧 spill 数据的槽。[预算/owner](../tests/native_capture_budget_test.cpp)、[真实连续换代及活线程/深度容量](../tests/native_queue_recovery_owned.py)。 |
| native：`thread_identity=1`、`invalid_stack=5`、`replay_structure=6`、`invalid_record=7`、`live_replay_access=8`、`publication_failure=9`、`owner_tag_exhausted=14` | 不可证明安全续用的来源完整性故障，锁存 terminal failure、关闭准入并按原停用路径处理。 | 首个可恢复原因不能遮盖后来 terminal fault；未知异常也不能获得队列重置权限。`14` 防止 owner tag 回绕别名。[预算终局优先级](../tests/native_capture_budget_test.cpp)、[回放负例](../tests/owned_bounded_replay_test.cpp)、[真实 live-read 终局](../tests/native_replay_recovery_owned.py)。 |
| 队列恢复操作：写者尚在途、重置已执行但回复丢失、旧 reducer 无法关闭 | 写者未安静时继续 retry；匹配前一代的重复请求仅返回既有 reset receipt。丢弃 floor 与真实 ACK 独立。 | reset 自身返回无效 floor、旧 reducer 或 lane owner 无法安全关闭时不虚构成功换代，保留完整性硬失败。错代/错 floor 不能授权读或 ACK。[reset 丢回复](../tests/test_native_transport_recovery.py)、[真实连续 reset](../tests/native_queue_recovery_owned.py)。 |
| 显式 stop、真实退出及清理失败 | stop 先尝试原管恢复，再使用限于停止的原 token 补取真实回执；真实旧进程退出可独立终结钩子寿命。失败保留句柄、loader 和清理所有权。 | 仅匹配来源且 `native_quiet:true`、整数 `active:0`、无错误的回执证明排空；或持有原实例的句柄证明已退出。止于 `stop_attempted`、取消请求成功或代码字节恢复均不够。[宿主停止](../tests/test_native_pc_native_hooks.py)、[真实停用](../tests/native_shutdown_receipts_owned.py)。 |

本轮已执行的宿主、Node 发布及相关所有权组合回归为 **551 passed**；其中 Node 的分配错误是受控模拟，不作为真实 QuickJS OOM 或游戏行为证据。表中的原生 C++、真实 DLL/管道新场景须由同一候选提交的共享 Windows CI 留存结果；单列测试入口不代表本轮已经运行通过。

QuickJS 本地补丁只接受固定源档的原始 `quickjs.c` 摘要 `f1c17b0c9bda1e7e7a3436f3b426085962d361294c5ada2a21b719ac39287170`，C 源码与头文件各自核对原始摘要，每个替换片段均须唯一匹配。DLL 构建和引擎 CI 复用同一应用函数；补丁文件纳入运行时源码及构建清单摘要，不能把未补丁缓存对象与已补丁候选混用。该根因已在本轮自有进程首次 OOM 对照中确证，仍不等于已经证明用户旧实机回合的唯一原因。

本地未补丁负例位于 `runtime/ark37-native-failure-audit/final-sampling-8-pass/sampling--journal-resource.log`，受控诊断副本为 `runtime/ark37-native-failure-audit/sampling-resource-debug/run4.log`：首调用返回异常且 pending 存在，异常值为 VM OOM 的 `null`；第二调用在 authority `consume` 报 `not a function`，journal serial、rawClosed、samplingSerial、发布、读及 ACK 水位均仍为零。这些是同一自有运行时的失败链记录，不能单独作为实机归因。

补丁后本地验证已通过 31 项真实引擎回放、8 项采样发布。三类惰性属性各扫描 `0..4096` 字节余量，共 12,291 个预算点，779 次真实 OOM 均在恢复内存后从同一属性重试成功，包含函数自身的 name/length 和对象子属性完整性；同一夹具换回未补丁对象文件，在首次 OOM 后即失败。回执分别保留于 `runtime/ark37-native-failure-audit/patched-bounded-31/`、`patched-sampling-8/` 和 `runtime/ark37-quickjs-ci-gate-check/quickjs-lazy/`。共享 Windows 门禁还会从同一提交重编并保存这些专项结果，以及精确候选 ZIP 内 DLL 的五套恢复验证。

本轮能证明上述过度升级路径存在，并能用固定输入和故障注入验证其作用域。用户实机第八回合中断的旧回执尚不足以唯一确定具体首因；不能把修复了 VM 转换、发布分配或图事务路径等同于已经证明该回合由其中某一条触发。实机候选仍须在游戏和 ArkDPS 都不重启的条件下验证恢复后继续收事件，同时保留真实缺口、原 ACK 及首因诊断。


## ccc69be 第八回合复验与回放外壳资源边界（2026-12-03）

用户再次报告第八回合中断。新候选的真实日志确认 `ccc69be`，原生进程出生身份持续相同。北京时间 09:58:12.507908，`BObject.OnRecycle` 的进入记录 `ticket=250619` 在 JS 分发期间失败，回执为 `stage=6/cause=3/replay_step=4`，没有 `first_fault`、`vm_failure` 或原始 `native_failure_code`，稍后查询追加的 `terminal_failure_code=6` 来自通用异常升级，不能反推此前已有具体结构损坏。完整管道回复为 289 字节；此前只有 14 条待归约记录，压力 `failure_code=0`。最后成功样本包含事件 `8199..8202`，紧随 ACK 成功；ACK 数值本身未直接写入该 timing 日志。固定行前缀及来源核验见本地 `runtime/ark37-round8-ccc69be/report.md`。原始正在增长的文件未改动。

冻结的 ccc69be 引擎与真实 QuickJS 可以分别用分发入口内存不足和栈耗尽复现完全相同的诊断指纹，且业务回调均未进入。它们证明回放外壳资源失败仍被过度升级，不能唯一确定现场属于哪种资源异常。待修的空隙包括 packed record/Begin、入口参数以及成功 End 后的结果构造；只包住业务 callback 无法覆盖这些位置。

固定版本 VM 为每个上下文准备两枚不可扩展的真实 Error 对象，message/stack 为只读属性。真正 OOM 或栈溢出由原生实现抛出这些对象；普通 Error 文案、裸 null 或其他上下文的对象不授予资源恢复权限。错误对象及必需消息本身构造失败时保留已有的资源身份；可选 backtrace 的失败不改变先前普通 Error 的类别。注册失败不部分提交，标记随上下文 GC 标记并在释放时回收。

原生回放核对当前 ticket、nonce、plan、role、mode、配置和完整性后，才把确切 VM 资源异常归入队列恢复。未完成图提交、unsafe、结构首因、错误 lease 和 terminal fault 仍优先。JS 原生结构守卫在分配 Error 前记录有限首因，Begin 的候选状态全部准备完成后才发布，受控批次清理先撤销 state 引用再执行可能分配的容器操作。

资源恢复先关闭队列写入并等待安静，原生视图与接收者退休后，只有重置调用局部 armed 的原生权限，才允许清理对应失败 ticket/nonce 的桥接上下文。清理或 reducer 重置再次遇到确切资源异常时，保留旧世代、关闭写入及原真实 ACK，后续同代重试；合法 floor 回执后才提交原生换代。错误 ticket、nonce、结构或 unsafe 状态不获得清理权限。

`vm_exception_kind` 仅保留 `1`（原生 OOM 对象）或 `2`（原生栈溢出对象）。配套 `vm_memory_bytes` 是原生识别该对象时的 QuickJS malloc_size；异常传播的 finally 可能已释放临时对象，它不是失败瞬间峰值，也不代表栈用量。它们作诊断记录，宿主不据此自行授予 ACK 或重置资格。真实引擎正负例由 `owned_bounded_replay_test.cpp` 执行；精确包内 DLL 另验证 `dispatch-entry-vm`，要求真实构造失败、业务回调未进入、同钩恢复与真实 ACK 延续。最终结果以同一候选的共享 Windows 回执及后续实机复验为准。


### 组合故障优先级的负例

复核新增恢复分支时，真实引擎负例另证实旧容量故障可能遮盖后来的未完成图提交或未认证 JS 异常：`queue_full=4` 先被锁存，通用 catch 据此提前返回，原先的 unsafe/commit 证据可能在 reset 中被清掉。真实 `js_mark_replay_structural` 原本已独立锁存 terminal，不属于该遗漏；存在缺口的是尚未锁存 terminal 的 unsafe、未确认提交，以及 single/batch 外壳的未认证异常。

队列恢复资格现在同时要求完整性状态干净；已经观察到的 native header/topology 破坏、无证书且无确切资源身份的 single/batch 异常，须先锁存终局，旧容量标记不能覆盖。正常 native strong rejection 或已确认图提交仍在同一 worker 调用内清除 unsafe/commit，因此不受影响。对照记录在 `runtime/ark37-round8-ccc69be/combined-before-50/resource-soft-dirty.log`，补齐后的 52 项引擎结果在 `priority-final-52/receipt.json`，包含 pending batch 与 batch 起始的 null+旧容量负例。该组合缺口由本轮对照证实，不能据此归因用户旧实机回合。

## ARK-37 跨回合缓存、VM 诊断与收口

`db1aa28` 的完整大局补充了同进程恢复的实机正证据：第15回合两次回放失败后队列世代1→2→3，同一PID及出生时间内继续读到95和338条新事件，随后ACK成功。已分配事件序号缺口为45和404，尚未生成事件的raw损失量未知。现场只有 `vm_failure`，不能唯一确定资源种类；原始日志前段已经轮转。60个归档片段另有49个终局水位未知，不能把未彻底掉线视为整局统计完整。固定日志、归档摘要和复现保存在 `runtime/ark37-rounds-db1aa28/`。

此次修复沿既有所有权收口两类可选业务缓存。护盾缓存的寿命必须包含结算作用域，不能只用可重复的frame与对象地址；旧公式批次的owner引用必须随已确认的作用域/时钟退休，不能永久保留已消失线程。删除owner引用不修改在途receiver持有的批次对象。同一作用域、同帧的合法累加和延迟消费仍须成立；跨线程或新旧作用域不得借用旧证据。它们不拥有canonical事件、交付或ACK，清理不允许停源、制造新事件或伪造确认，也不能依赖完整玩家归属才能执行。

正常期VM诊断在单消费者worker中低频采样并缓存，最多每10秒一次；禁止在游戏钩子里遍历VM或为诊断强制GC。曲线区分VM malloc/存活对象分项、native队列准备存储和累计吞吐；同时记录配置、角色、receiver与业务缓存保留量、采样成本及实际采样时的队列世代。后续mark携带旧快照时保留其原sample身份和世代，不能把旧值冒充当前世代新测量。

provider转换失败在业务catch可能消费异常之前锁存有限原生身份和转换操作，取出pending异常后原样放回；未知保留为未知，错误文案不授予资源资格。诊断只提供首因，不改变原恢复授权。诊断函数、sink或序列化失败须局限在诊断作用域，不替换原异常、不推进消费/ACK或令健康来源FAILED。

日志在非调试运行也保留低频曲线、来源实例及恢复累计结果。管道恢复、队列换代、普通窗口等待分别计数；未完成重置的排空重试不能计作一次新故障。新分段保留最近已验证的有限诊断与累计摘要，使前段轮转后仍能判断来源是否换代、是否发生过恢复。

### 完成判据

恢复重构的技术验收以同一个明确提交及精确ZIP内DLL为单位，至少满足以下各项：

1. 共享Windows的兼容/错误作用域、超大回复与分页、长暂停、终局0.5秒与旧I/O、连续队列换代、停用回执、同源断管续接及完整性硬负例全部通过。新增缓存的实际业务回调正负例、VM首因及诊断失败隔离必须实际执行，不能用跳过代替。
2. 实机建立新候选基线后，游戏与ArkDPS均保持运行，受控断管后重新取得真实新事件；来源、真实ACK与覆盖可以对账。队列必须丢弃时如实标记缺口，不把免重启恢复等同于无损恢复。
3. 完整大局及下一局首样本持续采集，正常负载的VM/缓存存活量经过可比较回合进入平台，未出现未经解释的持续增长、重复恢复风暴或整源误失败。实时、回放、战绩的伤害与覆盖标记一致；正常结束不再留下未经说明的终局水位缺口。
4. 已知残留修复有反例与修复后证据；若现场再次失败，首因、作用域和恢复结果可判定。历史旧日志不能唯一归因时明确保留限制，不能仅以这次未掉线宣称所有历史首因均已确证。

上述项目通过并经用户实机验收后，可以收口本轮“健康事件源同进程恢复”重构。单次大局未掉线只覆盖其中一部分。源码合并、正式发布是后续交付步骤；worker退出后的跨应用接管、游戏进程退出或真正不可续用的钩子完整性损坏，不属于健康来源续接承诺。

2026-12-04 收口复核：精确 `368a14b` 候选的共享Windows回归通过；昨日18:16验收已确认卫戍R15结束后同源继续服务下一大局R1/R2及ACK，并有自然内存回收；今日两次真实断管均在原游戏/worker/源与队列世代内恢复，新事件及ACK成功，本场1–2178连续并正常终局、归档与实际保存一致。本轮健康事件源同进程恢复的技术验收据此收口，不重复要求卫戍跨局测试。原卫戍归档中的部分窗口、归属和终局证明未知及未做全大局逐事件重算，按已记录的证据限制保留；它们不得被追改成完整，也不在缺少恢复故障因果证据时自动变成此恢复票的新硬门槛。验收及范围纠正证据位于 `runtime/ark37-controlled-live-acceptance-20261204/acceptance-report.md`，代码审阅、合并和发布另行完成。

### 第十三回合复验：弱映射持有链与恢复失败首因

2026-12-03 的 `b1d368c` 实机复验失败。同一 `36552:134407566264505393` 实例的保留日志确认队列世代 1→9，共八次恢复成功；第九次 `Entity.ApplyModifier` 进入记录 `3278536` 的原生 bytes_copy 转换明确遇到 OOM，识别时 malloc 为 536,870,771 字节，距 512 MiB 上限仅 141 字节。随后 queue_reset 收到完整的 446 字节服务端终局错误，源进入快照回退。没有管道重连记录；terminal6 不能单独证明物理钩子损坏。八次已知丢弃区间合计 988 个已分配事件序号，不包含尚未生成事件的原生记录损失。

固定证据在 `runtime/ark37-round13-b1d368c/`，包含字节前缀 SHA-256 清单、132 份唯一正常期 VM 样本和历史快照。公式、护盾及图配置计数已能回落，但 VM 对象和 shape 仍增长。故障前最后周期样本是缓存测量，不能替代 provider 识别时内存；九次回放错误只有五次明确保存 OOM 身份，其余资源类型保持未知。

自有进程中的固定 QuickJS 对照确证了另一条持有链：`nativeInactiveRecords` 的值反向引用其弱键 record。该版本 QuickJS 会强标记 WeakMap 的值；只把容器换成弱映射，不能释放被其值重新持有的键。真实生产 Begin/End、冷绑定与非战斗排除入口每轮创建 1,000 条已结束记录，每轮强制 GC；旧实现第 1→16 轮 malloc 从 1,722,566 增至 23,770,935 字节，7,257→112,259 个对象，证明增长不是单纯等待 GC。去掉无用的反向 record 引用后，同工作量保持 266,750 字节、259 个对象的平台。当前记录仍由私有映射和独立 mode/lease 对象校验；同值复制、跨记录或过期对象不能取得非战斗排除权限。此修复不依靠提高 VM 上限或周期性强制 GC。

正式[QuickJS 生命周期回归](../tests/build_native_inactive_retention.py)使用相同固定补丁对象文件，每组先预热 3,000 条，再执行 100 轮、每轮 1,000 条并 GC。冷非战斗路径 malloc 503,646→503,648、对象 521→521；温路径 502,612→502,614、521→521；prepared HP 503,367→503,367、530→530；采样发布 1,027,962→1,032,058、1,807→1,807。隔离副本恢复旧反向引用，首个测量轮即因 GC 后持续增长非零退出。门禁要求四组真实计数、完整工作量和增长负对照，源码、测试及二进制摘要均绑定；数据读取与原生证明发行由自有替身提供，不冒充游戏取证或 native 证书验收。原生租约、结构及 ACK 的硬负例由真实引擎及精确 DLL 套件另行执行。

同一条原生回放内，已证明的转换失败可能先被业务 catch 吞下，后续处理再产生另一个错误。旧 `reportEventRecordFailure` 只认可相同错误对象，继发错误因而写入持久 fatal，使本应执行的队列 reset 被 reducer 拒绝。现在仅在当前原生 lease/ticket/role 所有权匹配且完整性状态干净、实际转换失败标志仍有效时，将继发错误留在该记录的既有恢复范围，原始错误不被替换。未证明、跨记录、失活、错误 owner、待确认图提交和结构故障不能借用此权限。此组合已经在旧桥接副本及真实引擎中做失败/成功对照，不代表旧现场 reset 首因已被唯一确定。

队列恢复诊断另保留 `runtime_failure.reset_failure={version:1,stage,reason,exception_kind}`：stage 1 为桥接资源清理，2 为 reducer 重置；reason 1 为 JS 异常，2 为无效回执；exception_kind 0/1/2 分别为未知、原生 OOM、原生栈溢出。它只补充第一次恢复错误，不替换原回放首因，不授予重试、读或 ACK 权限。没有原回放首因的容量恢复错误使用 stage 11、record=null，不能伪装成旧回放阶段。旧现场没有这份恢复内部诊断，因此不能把后续可复现的组合错误倒推为该现场唯一的 reset 首因。
