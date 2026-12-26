# 威胁模型与安全边界

[English](./threat-model.md)

`tlmc` 编排的自主 AI Agent 会读取不可信的上游文本、编写 Lean 4 与 LaTeX 代码并执行构建工具。请在容器隔离与最小权限环境下运行。

---

## 1. 威胁面与缓解措施

| 威胁面 | 风险 | 内置缓解措施 | 运维建议 |
|---|---|---|---|
| **上游猜想与 PR 元数据** | 猜想陈述、`README.md` 或外部 PR 标题/评论中潜藏提示词注入 | 确定性校验（`lake build`、`#print axioms`、禁用词扫描）无法被提示词绕过；默认 `dry_run: true` 与 `submit.mode: "manual"` 阻止无人值守推送 | 始终在 Docker 容器内运行（不要直接在主力开发机上运行） |
| **Agent Shell 与 `scripts/verify` 执行** | Prover 编写的 Lean 构建文件或可执行的 `submission/scripts/verify` 可能执行任意本地命令 | 每个托管账号使用独立的 `0700` Home 沙箱；Reviewer 运行在无密钥的独立沙箱中；`config.json` 中的 `isolation` 启用操作系统级文件系统沙箱（`bwrap` / `sandbox-exec`）、环境变量密钥剥离与选择性 URL 黑名单代理 | 运行不可信证明时限制容器出站网络；切勿挂载宿主机 SSH 私钥或无关云厂商凭据 |
| **筛选/求解阶段的仓库与上游泄露** | Agent 读取本地 `The-Last-Math-Competition-AutoSolver` 文件、`var/mirror` 或从 GitHub 拉取上游题解/PR | 可配置的 `isolation`（`enabled`、`triage`、`resolve`、`filesystem`、`network`、`block_configured_repos`、`blocked_urls`、`extra_blocked_paths`）阻断项目路径访问、预先渲染 `problem/HISTORY.md`，并强制执行 URL/CLI 黑名单 | 保持 `isolation.enabled: true`，在添加 Fork 或自定义镜像时检查 `isolation.blocked_urls` |
| **评审自我确认偏差** | 若 Reviewer 与 Prover 共享记忆或同系列模型，可能对存在缺陷的证明草率放行 | 评审沙箱剥离 Prover 会话记录、`result.json` 与 `tlmc ctx`；`review.independence: "distinct_provider"` 强制使用不同提供商（或使用 `"distinct_model"` 适配聚合网关） | 保持 `review.mode: "layered_with_prior"` 或 `"layered_fresh"`（避免使用 `"gemini_only"`），并保持 `review.independence: "distinct_provider"` |
| **凭据泄露** | 数据库 URL、GitHub PAT 或 OAuth 刷新令牌通过 Git、日志或 Docker 镜像层泄露 | `SecretStr` 脱敏、`.gitignore` 与 `.dockerignore` 屏蔽 `SK/*` 与 `config.json`、数据库 AES-256-GCM 加密、`0600` 密钥文件、CI Gitleaks 扫描 | PostgreSQL/Redis 仅绑定 `127.0.0.1` 或内部 Docker 网络；一旦怀疑泄露立即轮换令牌 |
| **上游 PR 垃圾提交** | 自动化配置失误导致向上游竞赛仓库高频刷 PR | 默认 `dry_run: true`、默认 `submit.mode: "manual"`、`submit.recheck_upstream: true`、`submit.max_prs_per_hour` 限流、`templates/pr_body.md` 显式声明 AI 参与 | 保持 `submit.mode: "manual"`，在执行 `tlmc submit <task_id>` 前人工复核 `report.pdf` 与 `Main.lean` |

---

## 2. 容器与网络加固清单

1. 绝不要在公网主机上将 PostgreSQL（`5432`）或 Redis（`6379`）暴露到 `0.0.0.0`。
2. 保持 `SK/sk.json` 文件权限为 `0600`（`tlmc doctor` 会自动检查）。
3. 尽可能由编排器直接注入环境变量（`TLMC_PG_URL`、`TLMC_REDIS_URL`、`TLMC_GITHUB_TOKEN`），减少落盘明文凭据文件。
4. 在 `tlmc doctor` 通过且已复核 `config.json`（`dry_run`、`max_parallel`、`submit.mode`）之前，不要启用 `var/autostart`。

---

## 3. Redis 控制通道与 PR 返工安全边界

- **无求解器 HTTP 端口**：Dashboard 的所有读写请求均通过 Redis Streams（`tlmc:ctl:req` / `tlmc:ctl:rep:*`）传输，并经过 HMAC-SHA256 签名（`control_hmac_key`）、时钟偏差校验（±60 秒）与一次性 Nonce 防重放校验。
- **写操作至多执行一次**：`tlmc run control` 在执行写操作前先确认消息条目；若进程崩溃遗留未完成条目，统一返回 `503 interrupted` 且绝不重放。
- **受保护配置键**：修改 `isolation.*`、`upstream_repo`、`lean.*`、`accounts.refresh_*`、`accounts.rate_limit_*`、`control.*` 必须显式传入 `confirm: true` 与非空 `reason`；`SK/sk.json` 与加密凭据密文绝不会通过控制通道暴露或修改（Web/RPC 侧 `routing.export` 始终强制脱敏）。
- **PR 反馈摄入隔离**：不可信的上游 PR 评论与 CI 日志由 `pr-rework` 汇总写入 `problem/REWORK.md`；任何重新提交之前仍强制执行确定性 Lean/公理校验与独立评审沙箱。
