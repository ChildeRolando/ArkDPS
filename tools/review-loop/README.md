# Multica Review Loop

把这个目录放进任意 Git 仓库。需要 Node.js 22+、Git 和已登录的 Multica CLI；不需要安装 npm 包。审核要求来自同一张 Multica 工单，审查对象是 Git 远端的分支和基线。编码结束 → 独立审核 → 可修复阻断退回同票编码 → 独立复审。Reviewer 只写结果，中台消费结果并交接。真实外部阻塞保留证据与解除条件，不切到另一个模型。

## 配置与启动

1. 在仓库根目录将 `tools/review-loop/config.example.json` 复制为同目录的 `review.local.json`。填入仓库名、Multica 工作区与项目 UUID、Reviewer 与编码执行器 UUID。也可填 `project_ids` 扩展项目范围。CLI 不在 PATH 时填 `multica_path`；需要指定登录环境时填 `profile`。相对路径以配置文件目录为准；每个实例使用独立 `state_dir`，不复用其他工作区的队列或结果。
2. 执行下列只读预检，确认它回读了正确的 workspace、project、agent 和 Git 基线。模板默认停用；预检不会创建队列、更新工单或启动 Agent。
3. 将 [角色交接说明](agent-roles.md) 接到本工作区的编码执行器和 Reviewer 指令，填实际入口、配置路径。Agent 需要能读取评审工作树、配置及自己的结果目录。审核工作树使用独立 detached checkout；编码和修复继续在原作者目录进行。
4. 准备好后将 `review.enabled` 改为 `true`。用现有调度器周期执行同一条 `reconcile` 命令（例如每分钟一次）；也可手动执行验证。入口可重跑，未知派发结果不会盲目重发。没有登记候选时不会启动 Agent。

```powershell
node tools/review-loop/review-queue.mjs check tools/review-loop/review.local.json
node tools/review-loop/review-queue.mjs reconcile tools/review-loop/review.local.json
```

启用后的 Git 模式：

- 编码执行器正常推送分支，把业务票置为 `in_review`（`--no-start`），并调用 `register-git <config> <工单编号或 UUID> refs/heads/<分支>`。只在此时明确关联分支；分支名和 PR 文字都不是工单归属证明。
- `context <config> <工单>` 返回当前阶段、审核工作树、完整 base/head SHA、结果路径及上一轮发现。`status <config> <工单>` 回读已登记候选的状态和结果；`PASSED` 表示这个已登记候选通过，不表示已合并或已关票。主分支、候选或工单验收要求变化后，须登记新候选。
- 已停止在 `NEEDS_ATTENTION` 的返修仍可通过 `context` 只读取得原交接；读取不会改变状态、重派任务或授予验收通过。
- `retry <config> <工单>` 只用于能证明旧运行结束的失败评审，或确定尚未派发的准备失败。对未知派发结果，先检查 Multica 运行记录；不要删除队列状态来重发。停止调度并设置 `review.enabled: false` 即可停用，证据仍留在原目录。

可用 `review.engine: "multi"` 和 `review.mode: "priority"` 设 Reviewer 池。`review.reviewers` 按优先顺序列出 `{ "key": "local", "agent_id": "<UUID>", "max_concurrency": 1 }`；每轮由首个有空位的 Reviewer 裁决，仍在 Multica 运行。单 Reviewer 配置用 `reviewer_id` 即可。工具不需要知道 Agent 使用哪个模型。

## BLOCKED 的修复与恢复

Reviewer 可为 `BLOCKED` 附加 `blockage: { kind, category, evidence, action }`，字段规则见[角色交接说明](agent-roles.md)。只有明确交给 fixer 的 `fixture`、`ci` 或 `environment` 问题，且具备具体证据和下一步，才进入现有 `REPAIR_READY` 交接。中台保留原 verdict、失败检查和 limitations；修复交接不代表接受候选。明确的外部阻塞会将业务票置为 `blocked`（`--no-start`）。旧结果没有分类时继续停留 `NEEDS_ATTENTION`，不根据 summary 关键词猜测。多个必需 Reviewer 中任一真实外部阻塞或未分类阻塞，都会阻止自动修复推进。

维护者可为已停止的旧 `BLOCKED` 提交显式修复请求：

```text
node <入口> request-repair <配置> <工单或PR编号> <请求JSON路径>
```

请求 JSON 包含完整 `head_sha`、`base_sha`、原结果文件的 `result_sha256`、可修复的 `blockage` 和说明授权与证据的 `reason`。命令核对当前候选、基线、原结果摘要及全部实际运行的终态，独立保存请求审计；不会改写原评审文件，也不能覆盖已经明确记录的外部阻塞。候选变化或存在在途、未知运行时拒绝请求。

审计同时绑定源评审的轮次和结果路径。同一源评审重复提交保持幂等；同 HEAD 后续轮次即使结果字节及请求完全相同，也生成独立审计并保留原记录。上一轮的修复完成证据不能回放到新轮次。

修复产生新提交时，继续推送原分支并正常登记。仅修复环境或重新取得 CI 证据、HEAD 未变时，编码执行器提交修复完成证据：

```text
node <入口> complete-repair <配置> <工单或PR编号> <证据JSON路径>
```

证据 JSON 包含完整 `head_sha`、`base_sha`、本次 fixer 的 `run_id`、`summary`、非空且实际通过的 `checks`（`PASS`、`exit_code: 0`），以及非空的 `evidence` 字符串数组。命令绑定当前修复派发与候选；可在本次 fixer 运行结束前提交，调度器等该运行实际 `completed` 且没有其他在途或未知运行后，才建立新一轮独立复审。无需空提交，不重复消费上一轮的结果；新的证据仍由 Reviewer 验证，不能替代 PASS。

## 可选：保留 GitHub 的原有自动交付

使用 GitHub PR 作为候选时，设 `review.candidate_source: "github"`，`repository` 填 GitHub 的 `owner/name`，Git 的 `origin` 指向同一仓库，`gh` 登录后可访问它。建议设 `review.issue_prefixes` 为本工作区的工单前缀列表（如 `["DEMO"]`）。

自动发现先用 PR 标题里唯一的工单编号。标题里没有匹配编号时，才用正文里唯一的编号。有多个可能的归属时，使用 `register <config> <PR> <工单>` 明确登记。Multica 内外的编码执行器都可提交非草稿 PR，将工单置为 `in_review` 时使用 `--no-start`，由调度器准备候选并派发 Reviewer。

需要自动交付时再显式加入 `"delivery": { "enabled": true, "merge_method": "squash" }`。此时中台发布评审和检查，按 GitHub 的保护规则合并，读回已合并后关闭关联业务票。只给 PR 合并就能满足全部结束条件的项目开启自动关票；仍要部署或实机验收的项目用审核模式。不开自动交付时没有 GitHub 写操作。两种候选来源各有自己的本地队列；切换来源时应先结束在途任务，不导入其他实例的历史。

项目要求 CI 时，在 `delivery` 显式配置 `"required_checks": ["windows"]`（实际 check-run 名称）。即使分支没有 GitHub 必需检查保护，中台也会在每次合并前读取完整候选 SHA 的最新分页 check-runs：每个指定名称必须存在，所有同名检查都须 `completed/success`。缺失、排队、运行中、失败、取消、跳过和未知结论均停在 `WAITING_CHECKS`，正常轮询不耗尽 IO 重试预算；查询失败或数据不完整不能当作通过。CI 成功后复用已有独立验收继续交付，不重启评审。原验收、CI 观察和实际合并分别记录。

启用上述本地 CI 门禁后，先取消并读回已有的服务端 auto-merge，再发布验收状态；之后只在检查成功且候选身份复核通过时请求普通合并，不向 GitHub 留下等待中的 auto-merge。GitHub 自身保护规则仍生效，不使用 `--admin`。未配置 `required_checks` 的工作区继续采用原 GitHub 保护规则；本地门禁仅承诺所配置 check-run，不把 Reviewer 的 PASS 或自己的绿色状态替代 CI。它不能控制其他操作者的合并，也不能把读取检查与 GitHub 合并变成原子操作；有强制原子门禁需求时仍需仓库分支保护。

本工具从已运行的 Review Loop `2099c95c58cdd46b8d28bd68ddab622a9fe286ca` 提取同票审核队列、Reviewer 池与可选 GitHub 交付。它是独立部署入口；已有实例继续用其原来固定的版本和配置。仓库产品验收标准仍归产品文档和工单所有。

测试：`node --test "tools/review-loop/*.test.mjs"`。测试用本地 Git 远端和模拟 Multica，覆盖同票修复、候选变化与可选 GitHub 交付，不消费真实 Agent 配额。
