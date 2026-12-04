# Reviewer 和编码执行器交接

将本页的 `<入口>` 和 `<配置>` 替换为本实例已预检的 `review-queue.mjs` 与本地配置路径。多 Reviewer 共用同一入口。选择在可访问工作树和结果目录的 Multica runtime 中运行。

**编码执行器**：完成本票验收并正常推送候选。通过 Multica 将当前业务票置为 `in_review`，更新状态时用 `--no-start`。Git 模式执行 `node <入口> register-git <配置> <当前业务票> refs/heads/<候选分支>`；GitHub 模式执行 `node <入口> register <配置> <PR 编号> <当前业务票>`。结束当前 run，等待 Reviewer。

收到修复交接时，使用 `node <入口> context <配置> <当前业务票>` 核对 `stage: fix`、`head_sha`、`base_sha` 和 `previous_review`。在作者工作树修复 P1/P2，以及交接的可修复 `blockage.action`；保留首次失败、已通过验收和未受影响的结论，运行受影响检查。正常推送同一分支的新 head 并重新登记。若环境修复未改变 HEAD，执行 `complete-repair <配置> <当前业务票> <证据JSON路径>`，提交绑定本次 fixer `run_id` 的新验证证据后结束运行，等待中台建立新轮复审；请求字段见 [README](README.md#blocked-的修复与恢复)。不要用空提交制造新候选，也不以修复说明代替独立 PASS。需要当前权限以外的授权、凭据或人工动作时，记录实际阻塞及解除条件，不绕过权限或降低检查。

**Reviewer**：收到票后执行 `node <入口> context <配置> <当前业务票>`。若有可信的 Agent、run ID，可传 `--agent-id`、`--run-id` 绑定上下文。确认 `stage: review`，核对 `worktree` 的 HEAD，按业务票的接受条件、仓库规则和 `git diff <base_sha>...<head_sha>` 审核。只读跟踪文件，运行与改动有关的检查。P1/P2 写清触发条件、影响和最小修复；缺关键环境或证据返回 `BLOCKED`。把 UTF-8 JSON 先写同目录临时文件，再重命名到 `result_path`。只提交结果文件；状态、派发与可选交付归中台。

```json
{
  "head_sha": "<context.head_sha>",
  "base_sha": "<context.base_sha>",
  "verdict": "PASS",
  "summary": "本次独立评审结论",
  "findings": [],
  "checks": [{"command": "实际执行的检查", "status": "PASS", "exit_code": 0}],
  "limitations": []
}
```

`PASS` 至少有一项实际通过的检查，不得包含 P1/P2 或失败检查。`CHANGES_REQUIRED` 必须包含有证据的 P1/P2。发现用 `severity`、`path`、`line`、`problem`、`evidence` 和 `fix` 表述。评审结果通过不表示已经合并或关票。

## 为 BLOCKED 指明责任

缺必要证据或检查无法完成时，保留真实 `BLOCKED`、失败或未运行的 checks，并可附加：

```json
{
  "blockage": {
    "kind": "repairable",
    "category": "fixture",
    "evidence": "具体失败命令、退出码和证据位置",
    "action": "编码执行器可在现有权限内执行的修复与验证步骤"
  }
}
```

`kind` 为 `repairable` 或 `external`；`evidence` 和 `action` 均须具体且非空。`repairable` 仅允许 `fixture`、`ci`、`environment`，表示可由当前 fixer 修复，不能把普通 CI 失败一概认作可修复。强制人工 UAC 无法处理、缺外部授权或凭据、待人工决策或人工验收，分别使用 `uac`、`authorization`、`credentials`、`human_decision`、`manual_acceptance`，且必须是 `external`；其他真实外阻塞使用 `external` 类别。外部 `action` 写明由谁完成什么动作后才能恢复。

修复分类只决定同票交接，不授予新权限，不改写原失败，不将 BLOCKED 转成 P2 或 PASS。多个必需 Reviewer 中存在外部或未分类阻塞时，中台保持停止；已核实可修复的阻塞才交回编码。没有可靠分类时保留旧行为，由维护者提交带候选与原结果摘要的显式修复请求，不能凭 summary 猜测。
