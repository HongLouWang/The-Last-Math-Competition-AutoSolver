# Dashboard 控制面与 PR 重做服务 — 设计文档

[English](./2026-12-23-dashboard-control-and-pr-rework-design.md)

> **注：** 本文定义的 Redis Streams 控制通道协议（`tlmc:ctl:*`）与 PR 重做服务仍是系统基石；
> AI 路由 RPC、`config.json` 配置键及 Dashboard UI 视图已在
> [2026-12-25-dashboard-v2-fullstack-completion-design.md](./2026-12-25-dashboard-v2-fullstack-completion-design.md)
> 与 [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md)
> 中进一步扩展。

状态：已讨论批准（2026-12-23）；**修订版 2**：求解器不暴露任何 HTTP 服务器，Dashboard 通过 Redis 控制通道与其通信（参见 §2 与 §10）。尚未编写代码。

## 1. 目标

1. 让 Dashboard Server（Django）与 Dashboard Frontend（React）能够观测并操作 AutoSolver：
   编辑求解器配置、监控任务状态、查看每道题目的详情（状态 + 分诊结果）、查看每个 Pull Request。
2. 所有前端访问均由单一访问密钥（access key）门控，首次访问时校验并由浏览器记住。
3. 新增 `pr-rework` 服务，用于追踪 PR、检测驳回、收集驳回原因、重做证明并重新提交，并支持可配置的按题目提交次数上限。

非目标（v1）：强制终止正在运行的 worker、强制状态跃迁、多用户账号/角色体系、编辑机密凭据。

## 2. 架构

```
Frontend (different origin) --CORS + Bearer--> Dashboard Server (Django)
                                                   | Redis Streams RPC (HMAC-signed, tlmc:ctl:*)
                                                   v
                                       AutoSolver `tlmc run control` (no HTTP)
                                                   |
                      PostgreSQL (schema tlmc) / Redis / config.json / services
                      pr-tracker --> pr-rework (new supervisord process)
```

- **控制通道**（§10）：求解器新增一个进程 `tlmc run control`，作为不监听任何网络端口的 Redis Streams 消费者。
  来自 Dashboard 的所有读写请求均为带签名的 JSON 消息；该进程使用既有代码路径（暂停、`problem reset`、提交审批、配置存储）
  执行白名单内的*动作（actions）*（语义与原 REST 路由一致）。Dashboard 绝不直接访问 PostgreSQL 或 `config.json`，也不需要 `pg_url`。
- **Pull Request 仅由求解器处理。** 轮询、驳回检测、原因收集、重做与重新提交全部在 `pr-tracker`/`pr-rework` 内运行；
  Dashboard 仅展示 PR 数据并发起白名单内的操作（解锁、设置上限、审批、配置编辑）。
- **Dashboard Server** 作为鉴权、审计与 Redis-RPC 客户端层。其自身维护一份 SQLite，用于存储会话、限流计数器与审计日志。
  既有的 PG/Redis 探针保留为健康检查（PG 探针可选）。
- **Frontend** 提供：登录、总览、题目、任务、Pull Request、配置、重做设置等页面。

## 3. 控制动作（v1）

每个动作名称与原 REST 路由一一对应（`GET /problems` → `problems.list`，`PUT /config` → `config.patch`，…）；传输协议参见 §10。

读操作：`GET /status`、`/quota`、`/problems`（筛选条件：local_status、upstream_status、triage 区间、文本搜索）、
`/problems/{id}`（题面、分诊评分与理由、任务列表、提交记录）、`/tasks`、`/tasks/{id}`（状态、轮次、评审结论）、
`/prs`、`/prs/{id}`（状态、评论、评审意见、驳回记录、重提历史）、`/events`（游标分页）、`/config`、`/config/schema`、`/rework/settings`。

写操作：`PUT /config`（经校验的局部更新）、`POST /pause {none|drain|stop}`、`POST /tasks/{id}/resume`、
`POST /problems/{id}/reset`、`POST /submissions/{task}/approve`、`POST /problems/{id}/rework/unlock`、
`PUT /problems/{id}/rework/limit`。

### 配置编辑
- 带 JSON-schema 校验的可编辑键白名单：`max_parallel`、`adaptive_concurrency`、`pause`、`triage.*`、
  prover/reviewer 的模型与推理字段、`review.*`、`quota.*_min`、`submit.mode`、`submit.max_prs_per_hour`、
  `pr_tracker.*`、`resumer.*`、`rework.*`。
- 只读或需二次确认（显式传入 `confirm: true` 及原因）：`dry_run`、`isolation.*`、路径类配置以及任何机密项。
  机密文件（`SK/sk.json`）绝不对外暴露。
- 每次写入均为原子操作（临时文件 + rename），记录版本至 `config_revisions` 表，并写入审计日志。
  各服务已通过 `settings_fn` 获取配置，因此变更无需重启即可热加载；校验失败会直接拒绝写入。

## 4. 访问密钥与会话

- 密钥的**哈希值**（argon2/scrypt）存储在 Dashboard 的 `SK/sk.json` 中；绝不存储明文。
- 首次访问：前端展示密钥输入框 → `POST /auth/login {key}` → 服务端返回不透明的随机 session token。
  前端将其存入 **localStorage**，并在每次请求中携带 `Authorization: Bearer <token>`。
  （由于跨域部署下 Cookie 较为不便，故选用 localStorage。）无有效令牌时前端仅显示密钥输入界面。
- 会话 TTL 为 30 天（滑动续期）。`POST /auth/logout` 吊销会话。服务端仅存储令牌哈希。
- 登录限流：每 IP 每分钟 5 次尝试，超出后执行指数退避；所有失败尝试均记入审计日志。
- 密钥轮换：`manage.py rotate_key` 写入新哈希并吊销所有既有会话。
- CORS 仅放行 `cors_allowed_origins`（`SK/sk.json` 或环境变量）中列出的源。除 `/healthz` 与 `/auth/login` 外，
  所有接口均需携带有效令牌。响应中绝不包含原始异常堆栈、主机名或凭据。

## 5. pr-rework 服务

新增进程 `tlmc run pr-rework`，单实例运行（Redis 锁），配置在 `pr-tracker` 旁。
该服务扩展而非替代既有的 `pr-tracker`/hook 流程。

### 5.1 驳回检测（`rework.detect`）
- `closed`（默认）：PR 状态为 CLOSED 且未合并。
- `changes_requested`：PR 处于开启状态且最新评审状态为 CHANGES_REQUESTED（或维护者评论要求修改）。
- `both`：同时检测以上两种情况。

### 5.2 原因收集
拉取 PR 评论、评审记录、行内代码评审评论以及失败的 CI 检查日志；将原始文本存入新增的 `rejections` 表。
由一个低成本 AI 步骤总结为 `{category, summary, action_items[]}`，同时保留原始文本。
若未发现可执行的修改意见 → 标记为 `reason_unknown`：不触发自动重做，在 Dashboard 中呈现给人工处理。

### 5.3 重做任务
- 创建一个新任务（新增一条 `Submission` 记录；`submissions.task_id` 保持唯一，一道题可对应多次提交），
  并携带重做上下文：前序 PR URL、驳回摘要 + 原始文本、前序 Lean 文件与报告。
  除附加的 prompt 输入外，完整复用既有的 Prover → 确定性检查 → Reviewer 流水线。
- 若该题目已有正在运行的重做任务，或题目状态为 `solved_upstream`/`merged`，则跳过。
- 提交审批：默认遵循 `submit.mode`，可通过 `rework.mode`（`auto` | `manual`）覆盖。

### 5.4 重新提交（`rework.resubmit_strategy`）
- `new_pr`（默认）：新建分支并创建关联旧 PR 的新 PR。
- `update_or_new`：若旧 PR 仍开启 → 推送到同一分支；若已关闭 → 新建分支与新 PR。
- `reopen`：推送到旧分支并尝试重新打开原 PR。
每次尝试计为一次提交。

### 5.5 次数上限
- `rework.max_submissions_per_problem` 默认为 **10**（含首次提交），可在 Dashboard 中全局编辑。
- 单题覆盖字段为 `problems.rework_max_submissions`（可空 → 使用全局值）。
- 达到上限后将题目标记为 `resubmit_exhausted`（新增 `LocalStatus` 枚举值）：不再执行自动重做，
  直到执行 `rework/unlock` 或调高上限。
- 既有的 `submit.max_prs_per_hour` 与账号配额检查同样适用于重做提交。

### 5.6 新增配置项
```json
"rework": { "enabled": true, "mode": "manual", "detect": "closed",
            "resubmit_strategy": "new_pr", "max_submissions_per_problem": 10, "poll_minutes": 10 }
```
`dry_run` 默认仍保持为 true。

## 6. 数据模型变更（Alembic）
- `problems.rework_max_submissions int null`；新增 `LocalStatus.resubmit_exhausted`。
- `rejections(id, submission_id, problem_id, detected_at, kind, raw jsonb, category, summary, action_items jsonb, status)`。
- `submissions.rework_of_submission_id`（可空外键）、`submissions.attempt_no`。
- `config_revisions(id, ts, actor, diff jsonb)`（求解器侧），以及 Dashboard SQLite 中的审计/会话表。

## 7. 错误处理与安全性
- GitHub/AI 调用失败：执行有界重试，随后记录事件；原因收集按 PR 事件保持幂等。
- 每次写操作均写入审计日志（session id、时间、请求内容、结果）。
- 求解器不存在任何 HTTP 端口。Redis 不得暴露给不可信网络；Dashboard 使用专用 Redis ACL 用户，权限仅限于 RPC 所需的 `tlmc:ctl:*` 命令。
- 保留安全默认值：`dry_run: true`、`submit.mode: "manual"`、`rework.mode: "manual"`。

## 8. 测试
- 单元测试：配置校验/白名单、鉴权（登录、限流、密钥轮换、过期）、驳回检测、上限逻辑、状态机跃迁。
- 集成测试（mock `gh`）：关闭的 PR → 驳回记录 → 重做任务 → 新 PR；上限耗尽路径；未知原因路径。
- 前端测试：使用 vitest 覆盖登录门禁及各页面的数据状态。
- 既有 `pytest` 测试套件必须全部保持通过。

## 9. 实施阶段（每阶段对应独立实施计划）
1. 求解器：Alembic 迁移 + `rework` 配置项 + 带版本记录的配置存储。
2. 求解器：Redis 控制通道（`tlmc run control`：协议、读动作、随后写动作）。
3. 求解器：`pr-rework` 服务（检测 → 原因收集 → 重做任务 → 重新提交）及 supervisord 配置条目。
4. Dashboard Server：鉴权/会话/限流/审计 + 以 `/api/v1/*` 向前端暴露的 Redis RPC 客户端。
5. Frontend：登录门禁、监控页面、配置与重做设置页面。
6. 文档：更新 `docs/operations.md`、`docs/threat-model.md` 与部署示例。

## 10. Redis 控制通道协议

键定义（前缀 `tlmc:ctl:`）：
- `tlmc:ctl:req` — 请求流，使用 `XADD ... MAXLEN ~ 10000`；消费者组为 `control`。
- `tlmc:ctl:rep:<id>` — 仅存放一条响应的列表，执行 `RPUSH` 后设置 `EXPIRE 60`。
- `tlmc:ctl:nonce:<nonce>` — `SET NX EX 120`，用于防重放攻击。
- `tlmc:ctl:lock` — `tlmc run control` 的单实例锁。

请求字段：`v=1`、`id`（uuid4）、`action`、`ts`（Unix 毫秒时间戳）、`nonce`、`actor`（如 `session-12`）、`body`（JSON 字符串）、
`sig` = hex HMAC-SHA256(key, `"\n".join([v, id, action, ts, nonce, actor, body])`)。
响应 JSON：`{id, status, data | error:{code, detail}, ts, sig}`，其中 `sig` 对 `id\nstatus\nts\n<canonical json of data|error>` 签名；
`status` 复用 HTTP 风格状态码（200、400、404、409、422、429、500、503、客户端侧 504）。Dashboard 通过 `BLPOP` 等待响应
（读操作 10 s，写操作 30 s → 超时返回 504 `timeout`）并校验响应签名。

控制进程行为：
- 校验签名（常量时间比较）、`|now − ts| ≤ 60 s`、未使用过的 nonce、已知 action 以及 `body` 的 schema。
  校验失败返回 400/401 类错误（`bad_signature`、`stale`、`replay`、`unknown_action`）并记录日志；无效消息会被 ack。
- 单实例运行（Redis 锁）。主线程读取消费者组，**串行执行写操作**，并将**读操作**派发给只读线程池（默认 4 线程）。
  写操作在执行*之前*即先 ack（最多一次语义，at-most-once）：进程崩溃重启时，若发现启动前遗留的 pending 条目，
  直接回复 `503 interrupted` 并 ack，绝不重放，从而确保任何写操作不会重复执行。
- 响应体积超过 1 MiB 时返回 `413 too_large`（客户端必须分页；列表动作的 `limit` 上限为 200）。
- 共享密钥：`control_hmac_key`（≥ 32 随机字节，十六进制）配置于双方的 `SK/sk.json`（或环境变量 `TLMC_CONTROL_HMAC_KEY`）。
  推荐的 Dashboard Redis ACL：`user tlmc_dashboard on >pw ~tlmc:ctl:* -@all +xadd +blpop +ping`。
- 配置项：`control: {read_workers: 4, max_reply_bytes: 1048576, stream_maxlen: 10000, clock_skew_seconds: 60}`
  （受保护键：编辑时需提供 confirm + reason）。
- 所有动作均遵守 §3 的校验与审计规则（在 `events` 表写入带签名 `actor` 的 `ctl_<action>` 记录）。
