---
title: "GitHub 凭据与 PR 追踪"
outline: deep
---

# GitHub 凭据与 PR 追踪

<details>
<summary>关联源码文件</summary>

- [`src/features/github/GitHubPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx)
- [`src/utils/githubLinks.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.ts)
- [`src/components/domain/PrDetailSheet.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx)

</details>

GitHub 凭据管理与 PR 追踪系统是 TLMC AutoSolver Dashboard 的核心模块之一，负责处理与上游仓库的同步、Fork 仓库的提交以及拉取请求（Pull Request）的全生命周期监控。该系统实现了 GitHub 个人访问令牌（PAT）与 AI 推理账号的解耦，确保了凭据管理的独立性与安全性。

Sources: [README.zh-CN.md:58-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L58-L63), [src/i18n/messages/zh.ts:896-898](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L896-L898)

## 1. GitHub 凭据管理架构

系统通过凭据池管理多个 GitHub 账号，每个账号可独立配置不同的权限用途。这种设计允许系统在执行上游同步（Sync）和提交 PR（Submit）时灵活调度不同的凭据。

### 1.1 账号配置项
每个 GitHub 账号在系统中包含以下关键字段：

| 字段名称 | 描述 | 约束 |
| :--- | :--- | :--- |
| 账号名称 | 内部识别用的友好名称 | 必填 |
| GitHub 用户名 | 对应的 GitHub 账号 ID | 必填 |
| 个人访问令牌 (PAT) | 用于 API 调用的加密存储令牌 | 必填（编辑时可留空以保留原值） |
| Fork 仓库 | 格式为 `owner/repo` | 启用 `can_submit` 时必填 |
| 权限用途 | 包含 `can_sync` (同步) 和 `can_submit` (提交 PR) | 勾选启用 |
| 优先级与并发 | 控制该账号在凭据池中的调度权重 | 优先级、最大并发数 |
| 速率限额 | 监控 API 剩余比例 (0–1) | 最低剩余比例限制 |

Sources: [src/i18n/messages/zh.ts:922-945](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L922-L945), [src/i18n/messages/zh.ts:907-915](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L907-L915)

### 1.2 凭据验证流程
系统提供连通性测试功能，确保 PAT 的有效性及权限配置正确。

```mermaid
graph TD
    A["用户输入/编辑账号"] --> B{"是否启用 can_submit?"}
    B -- 是 --> C[检查 Fork 仓库是否填写]
    B -- 否 --> D[测试 PAT 连通性]
    C -- 已填写 --> D
    C -- 未填写 --> E["报错: 必须填写 Fork 仓库"]
    D --> F{API 返回状态}
    F -- 成功 --> G["显示状态: 正常"]
    F -- 失败 --> H["显示状态: 需重认证/错误"]
```
Sources: [src/i18n/messages/zh.ts:938-941](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L938-L941), [src/i18n/messages/zh.ts:1107-1110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1107-L1110)

## 2. PR 追踪与生命周期

系统实时追踪所有由 AutoSolver 创建的拉取请求，并将其与本地的题目（Problem）和尝试（Attempt）关联。

### 2.1 PR 状态流转
PR 的状态由上游 GitHub 状态与本地处理逻辑共同决定：

*   **open (开启)**: PR 已提交且正在等待审核。
*   **merged (已合并)**: 提交已被上游接受。
*   **closed (已关闭)**: PR 被关闭且未合并。
*   **superseded (已取代)**: 该尝试已被后续更高版本的提交取代。

Sources: [src/i18n/messages/zh.ts:1078-1085](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1078-L1085), [src/features/prs/PullRequestsPage.tsx:18](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/prs/PullRequestsPage.tsx#L18)

### 2.2 驳回诊断与重做 (Rework)
当 PR 被驳回或 GitHub 评审提出修改要求时，系统会记录诊断信息：

*   **AI 驳回诊断**: 包含驳回类别（如 `lean_error`）、摘要及改进清单。
*   **GitHub 评审**: 同步 GitHub 上的 `CHANGES_REQUESTED`、`APPROVED` 或 `COMMENTED` 状态。
*   **解锁重做**: 管理员可以手动提高重做上限，允许系统发起新的尝试。

Sources: [src/i18n/messages/zh.ts:365-375](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L365-L375), [src/i18n/messages/zh.ts:1117-1120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1117-L1120), [src/components/domain/PrDetailSheet.tsx:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx#L1-L10)

## 3. 证明产物链接生成逻辑

为了方便开发者快速查阅 GitHub 上的源代码和报告，系统内置了 `buildGithubProofLinks` 工具函数，根据提交元数据动态生成直达链接。

### 3.1 链接构建流程
系统会根据 `fork_repo`、`branch`、`commit_sha` 以及 `submission_dir` 等参数进行路径归一化。

```mermaid
sequenceDiagram
    participant UI as PrDetailSheet
    participant Util as githubLinks.ts
    participant GH as GitHub.com

    UI->>+Util: buildGithubProofLinks(params)
    Note over Util: 1. 规范化 Repo Slug (去除 .git/URL 前缀)
    Note over Util: 2. 确定 Ref (优先使用 Commit SHA, 其次 Branch)
    Note over Util: 3. 提取子目录 (识别 solutions/ 或 submissions/)
    Util-->>UI: 返回 GithubProofLinks 对象
    UI->>GH: 跳转至 Main.lean / report.pdf
```
Sources: [src/utils/githubLinks.ts:49-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.ts#L49-L65), [src/components/domain/PrDetailSheet.tsx:44-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx#L44-L58)

### 3.2 路径归一化规则
*   **Repo Slug**: 自动剥离 `https://github.com/` 前缀及 `.git` 后缀。
*   **Submission Directory**: 自动识别路径中的 `solutions/` 或 `submissions/` 标记。如果路径以 `var/` 开头且未找到标记，则回退到基于 `problem_id` 的默认路径。

Sources: [src/utils/githubLinks.ts:24-47](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.ts#L24-L47), [src/utils/githubLinks.test.ts:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.test.ts#L45-L60)

## 4. 运维与安全控制

GitHub 相关的敏感配置受到系统保护，修改时需要审计确认。

*   **上游仓库保护**: `upstream_repo` 被视为受保护路径前缀，修改需解锁并填写变更原因。
*   **演练模式 (Dry Run)**: 开启后，审批通过的提交不会在 GitHub 上创建真实 PR，仅作流程模拟。
*   **提交审批模式**: 可配置为手动审批或自动提交，并限制每小时最大 PR 数以规避风控。

Sources: [src/i18n/messages/zh.ts:410-430](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L410-L430), [src/i18n/messages/zh.ts:488-495](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L488-L495), [README.zh-CN.md:65-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L65-L75)

## 5. 总结

GitHub 凭据与 PR 追踪模块通过解耦的凭据池、自动化的路径映射以及详尽的状态同步，为 TLMC 项目提供了稳定的自动化提交基础设施。它不仅支持多账号负载均衡，还通过集成 AI 驳回诊断与 GitHub 评审评论，实现了从解题到合并的闭环管理。

Sources: [README.zh-CN.md:58-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L58-L79), [src/i18n/messages/zh.ts:360-380](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L360-L380)

---

## 相关章节

- [题目与任务监控](./05-problem-task-management.md)
