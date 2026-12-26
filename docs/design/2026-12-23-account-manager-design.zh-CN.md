# TLMC AutoSolver — 多账号与配额管理器设计规范

[English](./2026-12-23-account-manager-design.md)

> **已取代（Superseded）：** 本规范已被
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md)
> 取代（4 层 PostgreSQL AI 路由、6 费率模型定价、软会话亲和性，以及独立的 `tlmc.github_accounts` 表）。

- **日期：** 2026-12-23
- **状态：** 已取代（历史参考）
- **依赖于：** `docs/design/2026-12-22-tlmc-autosolver-design.md`
- **范围：** 位于 `tlmc` 内部的进程内 + 后台托管 **Account Manager（账号管理器）** 子系统，
  用于跨 **ZCode（GLM / Z.ai）**、**Antigravity（`agy` / Gemini）**、**Codex（OpenAI ChatGPT 与 API Key）**
  以及 **GitHub（`gh` / `git`）** 管理多账号凭据、OAuth / refresh-token 生命周期、按账号隔离的
  CLI 运行时沙箱，以及多维度配额 / 并发 / 限流治理，并包含 `CodexRunner` 与上下文归档的完整流水线集成。

---

## 1. 目标与非目标

### 目标

1. **覆盖四个提供商的一等公民多账号管理：** 通过统一的 `ProviderAdapter` 接口支持 ZCode（`zcode`）、
   Antigravity（`agy`）、Codex（`codex`）与 GitHub（`github`），并可扩展至未来的 CLI（例如 Claude Code）。
2. **基于 `CodexRunner` 的完整流水线灵活性：** 新增 `CodexRunner` 及将 Codex 对话记录/rollout 归档至
   `agent_steps` 的能力，使 `triage`、`prover`、`reviewer` 均可配置 `zcode`、`agy` 或 `codex` 任一作为主 CLI
   及有序回退链，同时强制执行可配置的 Prover/Reviewer 提供商独立性（默认 `review.require_distinct_provider = true`）。
3. **GitHub 读写分离：** 将多个 GitHub Token 池化用于高频只读操作（`sync`、`pr-tracker`），同时将 PR 创建与分支推送
   （`submit`）绑定到指定的提交账号（`github_id` + `fork_repo`）。
4. **加密存储 + 持久化 `0700` 运行时沙箱：** 将账号元数据与 AES-256-GCM 加密凭据存入 PostgreSQL（`tlmc.accounts`），
   在 `var/accounts/<provider>/<account_id>/home/` 下按账号物化 `0700` 运行时主目录，并在按账号 Redis 锁保护下将轮换后的
   `refresh_token` / `access_token` 双向同步回 PostgreSQL。
5. **主动令牌刷新与健康守护进程：** 在 `supervisord` 下运行轻量级 `tlmc run account-manager` 服务，提前刷新即将过期的
   OAuth 令牌（保持空闲回退账号处于预热状态）、预热各账号配额快照、清除已过期的冷却状态，并在不干扰健康账号的前提下隔离
   已被吊销的账号（`needs_reauth`）。
6. **多维度配额与并发治理：**
   - 远端窗口保底阈值（`5h` 与 `weekly`，或 GitHub `1h` API core/GraphQL），支持按账号覆盖保留阈值
     （用于保护人工日常使用），覆盖层级为账号 > 角色 > 全局默认；
   - 按账号 `max_concurrent`，通过与 worker 心跳绑定的原子 Redis Lua 租约强制执行；
   - 针对 `429` / `1302` / `1313` 的按账号指数退避冷却（取代全局并发减半，使单个被限流账号绝不拖累其他健康账号）；
   - 本地每日/每周 Token 及每日请求硬上限（支持 API-key / 按量计费账号及严格本地预算）；
   - 账号级角色白名单（`triage`、`prover`、`reviewer`、`sync`、`submit`）。
7. **三种可选负载均衡策略：** 实现全部三种选择策略——`earliest_reset_balanced`（默认）、`most_headroom` 与
   `priority_drain`——支持全局及按角色配置。
8. **严格的 Prover 会话亲和性：** 在 `PROVING` 第 1 轮动态分配一个健康账号，随后将该 `Task` 固定到所选账号，
   供所有后续 `--resume` 轮次以及崩溃/配额恢复使用（`PAUSED_QUOTA` 等待所绑定账号的配额重置，同时 `Scheduler`
   继续在其余健康账号上调度其他任务）。
9. **开箱即用的接入与零破坏遗留回退：** 支持交互式无头沙箱登录（`tlmc account login`）、一键导入现有容器登录态
   （`tlmc account import-ambient`）、跨机器加密凭据包导出/导入（`tlmc account export-bundle` / `import-bundle`），
   以及在 `tlmc.accounts` 为空时自动回退到 v1 单账号行为。

### 非目标

- 不引入 Web UI 或外部 RPC 代理进程（所有跨进程协调严格留在 PostgreSQL + Redis 内，与 `tlmc` v1 保持一致）。
- 不对正在进行中的多轮 `PROVING` 会话执行自动跨账号迁移（仅针对账号永久吊销的场景提供运维手动重绑命令
  `tlmc task rebind-account`）。
- 绝不调用 Z.ai 的 `POST /api/v1/coding-plan/reset/status` 接口（会消耗付费重置额度）。

---

## 2. 决策日志

| 主题 | 决策 |
|---|---|
| 子系统位置 | 内置于 `tlmc`（`src/tlmc/accounts/`）+ `supervisord` 服务 `tlmc run account-manager`。 |
| 初始提供商 | `zcode`（GLM / Z.ai）、`agy`（Antigravity / Gemini）、`codex`（OpenAI ChatGPT OAuth 与 API Key）、`github`（PAT / OAuth token）。 |
| 流水线角色路由 | `triage`、`prover`、`reviewer` 均支持 `zcode` \| `agy` \| `codex` + 有序 `fallbacks`；新增 `CodexRunner` + Codex 归档器。GitHub 拆分为 `"sync"`（读池）与 `"submit"`（fork + PR 身份）。 |
| Reviewer 独立性 | `review.require_distinct_provider = true`（默认）：任务的 reviewer 不能使用与 `task.prover_provider` 相同的提供商；可在 `config.json` 中配置。 |
| Prover 会话亲和性 | **严格粘性会话（Strict sticky session）：** 第 1 轮动态选择；第 2..N 轮及恢复均通过 `--resume` 固定到 `task.prover_account_id`。无状态阶段（`triage`、`reviewer`、`sync`）每次运行动态租用。 |
| 凭据存储与隔离 | PostgreSQL 存储元数据 + AES-256-GCM 加密凭据（`SK/sk.json:account_master_key` 或 `TLMC_ACCOUNT_MASTER_KEY`）；运行时在 `var/accounts/<provider>/<account_id>/home/` 物化持久化 `0700` 沙箱，并在令牌轮换后于运行结束时同步回写。 |
| 配额与限制维度 | 远端 `5h`/`weekly` 保底阈值（账号 > 角色 > 全局）+ 按账号 `max_concurrent` + 按账号 `429`/`1302`/`1313` 指数退避冷却 + 本地每日/每周 Token 与每日请求上限 + 按账号角色白名单。 |
| 选择策略 | 全部三种均已实现并可选：`earliest_reset_balanced`（默认）、`most_headroom`、`priority_drain`。 |
| 接入与兼容性 | `tlmc account login`、`import-ambient`、`export-bundle` / `import-bundle`；当 `tlmc.accounts` 表为空时透明回退至 v1 单账号模式。 |

---

## 3. 架构

```mermaid
flowchart LR
  subgraph Container["容器 (supervisord)"]
    AM["account-manager\n(主动刷新 + 配额预热)"]
    S[scheduler] -->|分离启动| W[worker 进程]
    R[resumer]
    P[pr-tracker]
    A[archiver]
  end

  subgraph Pool["tlmc.accounts (进程内库)"]
    SEL["AccountPool\n(6 层过滤 + 3 种策略 + Lua 租约)"]
    SBX["SandboxManager\n(AES-256-GCM <-> 0700 home)"]
    ADP["Adapters: zcode | agy | codex | github"]
  end

  S & R & W & P --> SEL
  AM --> ADP & SBX
  W --> SBX
  SBX -->|ZCODE_DATA_BASE_DIR / ZCODE_HOME| ZC["zcode CLI (按账号 home)"]
  SBX -->|HOME + --no-server| AG["agy CLI (按账号 home)"]
  SBX -->|CODEX_HOME| CX["codex exec (按账号 home)"]
  SEL -->|内存态 GH_TOKEN| GH["GhClient / GitMirror"]
  AM & SEL & SBX & A --> PG[(PostgreSQL schema tlmc)]
  AM & SEL & SBX --> RD[(Redis tlmc:*)]
```

### 进程职责

| 进程 | 入口 | 与 Account Manager 的交互 |
|---|---|---|
| `account-manager` | `tlmc run account-manager` | 单实例（`tlmc:lock:account_manager`）。每隔 `accounts.refresh_interval_seconds`（默认 300 s）：刷新在 `refresh_lead_seconds`（900 s）内即将过期的令牌，探测远端配额并写入 `quota_snapshots` 与 Redis 缓存，清除已过期的 `cooldown_until`，并将被永久拒绝的凭据标记为 `needs_reauth`。 |
| `scheduler` | `tlmc run scheduler` | 检查 `AccountPool.has_available(role="prover")` / `has_available(role="triage")`；计算受 `settings.max_parallel` 与可用 prover 账号槽位双重约束的有效调度容量；使用 `"sync"` 角色 GitHub 账号租约执行 `sync`。 |
| `worker` | `tlmc worker <task_id>` | 在 `PROVING`（第 1 轮后粘性绑定）、`REVIEWING`（动态选择、不同提供商）及 `READY_TO_SUBMIT`（`"submit"` GitHub 账号）期间获取/续期账号租约；在启动 CLI 前物化沙箱；在 CLI 退出后回写轮换凭据并在 `AgentRun` 上记录 `account_id` 与 Token 用量。 |
| `resumer` | `tlmc run resumer` | 针对 `PAUSED_QUOTA` 任务：当 `resume_stage == PROVING` 时检查所绑定的 `prover_account_id`；当 `resume_stage == REVIEWING` 时检查任意符合条件的异源提供商 reviewer 账号。 |
| `pr-tracker` | `tlmc run pr-tracker` | 每个轮询周期租用压力最低的 `"sync"` GitHub 账号以查询上游 PR 状态。 |
| `archiver` | `tlmc run archiver` | 解析 `AgentRun.account_id` 对应的沙箱路径（`zcode`、`agy` 或 `codex`），以便将 `var/accounts/<provider>/<account_id>/home/` 中的对话记录、SQLite 消息与 rollout 文件与 v1 一致地归档并建立索引。 |

---

## 4. 数据模型与加密

### 4.1 PostgreSQL 表结构变更（Alembic 迁移版本 `0002_account_manager.py`）

所有表均位于 schema `tlmc` 下。由于 `0001_initial.py` 调用了 `Base.metadata.create_all()`，
`0002_account_manager.py` 在每次 `op.create_table` 和 `op.add_column` 前均使用 SQLAlchemy `inspect(bind)` 保护检查
（`has_table` / 现有列名），以确保 `alembic upgrade head` 在已有的 `0001` 生产库和全新测试库上均能成功执行。

#### 新增表：`tlmc.accounts`

| 列名 | 类型 | 可空 | 默认值 | 含义 |
|---|---|---|---|---|
| `id` | `UUID` | PK | `uuid4` | 稳定的内部账号标识符（同时用作沙箱目录名）。 |
| `name` | `String(64)` | 否，Unique | — | 便于运维识别的短名称（`glm-pro-1`、`gemini-main`、`codex-plus-2`、`gh-main`）。 |
| `provider` | `String(16)` | 否，Indexed | — | `"zcode"` \| `"agy"` \| `"codex"` \| `"github"`。 |
| `subject` | `String(128)` | 是 | `None` | 探测到的身份信息：邮箱、OpenAI `account_id`、Z.ai 用户 ID 或 GitHub 登录名。 |
| `roles` | `JsonB` | 否 | `[]` | 允许的角色列表，为 `["triage", "prover", "reviewer", "sync", "submit"]` 的子集。 |
| `priority` | `Integer` | 否 | `100` | 数值越小优先级越高（`priority_drain` 的主排序依据，其他策略的平局决胜字段）。 |
| `status` | `String(24)` | 否，Indexed | `"active"` | `"active"` \| `"cooldown"` \| `"needs_reauth"` \| `"disabled"`。 |
| `status_reason` | `Text` | 是 | `None` | 最近一次状态变更或错误的人类可读原因。 |
| `cooldown_until` | `DateTime(tz)` | 是 | `None` | 在此 UTC 时间戳之前跳过该账号。 |
| `consecutive_rate_limits` | `Integer` | 否 | `0` | 按账号限流退避的指数计数器；单次正常完成后重置为 `0`。 |
| `max_concurrent` | `Integer` | 否 | `2` | 该账号允许的最大并发活跃租约数（`github` 默认为 `8`）。 |
| `weekly_min` | `Float` | 是 | `None` | 可选的按账号周窗口保留保底阈值 ∈ `[0, 1]`（覆盖角色与全局阈值）。 |
| `five_hour_min` | `Float` | 是 | `None` | 可选的按账号 5 小时（或 GitHub 1h）保留保底阈值 ∈ `[0, 1]`。 |
| `daily_token_limit` | `BigInteger` | 是 | `None` | 可选的 UTC 自然日 `input_tokens + output_tokens` 上限。 |
| `weekly_token_limit` | `BigInteger` | 是 | `None` | 可选的 ISO 周 `input_tokens + output_tokens` 上限。 |
| `daily_request_limit` | `Integer` | 是 | `None` | 可选的 UTC 自然日 CLI 调用 / API 批次数量上限。 |
| `encrypted_credentials` | `Text` | 否 | — | AES-256-GCM 密文信封 `v1:<key_id>:<nonce_b64>:<ciphertext_b64>`。 |
| `credentials_sha256` | `String(64)` | 否 | — | 规范化明文 JSON 的 SHA-256（用于区分无变化与已轮换凭据）。 |
| `credentials_version` | `Integer` | 否 | `1` | 每次更新凭据时单调递增。 |
| `token_expires_at` | `DateTime(tz)` | 是 | `None` | Access-token 或 PAT 的过期时间戳（驱动主动刷新）。 |
| `last_refreshed_at` | `DateTime(tz)` | 是 | `None` | 最近一次成功刷新或校验令牌的时间戳。 |
| `last_quota_at` | `DateTime(tz)` | 是 | `None` | 最近一次成功探测远端配额的时间戳。 |
| `last_used_at` | `DateTime(tz)` | 是 | `None` | 最近一次获取租约的时间戳。 |
| `metadata_json` | `JsonB` | 否 | `{}` | 非机密提供商元数据（如 `{"github_id": "your-github-id", "fork_repo": "your-github-id/The-Last-Math-Competition"}`、`{"auth_mode": "chatgpt"}`、`{"has_zai_api_key": true}`）。 |
| `created_at` | `DateTime(tz)` | 否 | `now()` | 记录创建时间戳。 |
| `updated_at` | `DateTime(tz)` | 否 | `now()` | 自动更新时间戳。 |

#### 既有表新增列

| 表名 | 新增列 | 用途 |
|---|---|---|
| `tasks` | `prover_account_id UUID NULL REFERENCES tlmc.accounts(id)`、`prover_provider VARCHAR(16) NULL`、`prover_model VARCHAR(64) NULL`、`prover_session_id VARCHAR(64) NULL` | 存储粘性绑定的 Prover 账号、提供商、模型及 CLI 会话/线程 ID。当 `prover_provider == "zcode"` 时同步维护 `zcode_session_id` 以保持向后兼容。 |
| `rounds` | `reviewer_account_id UUID NULL REFERENCES tlmc.accounts(id)`、`reviewer_provider VARCHAR(16) NULL`、`reviewer_model VARCHAR(64) NULL`、`reviewer_session_id VARCHAR(64) NULL` | 记录每轮由哪个 reviewer 账号/提供商/模型评审（当 `reviewer_provider == "agy"` 时仍填充 `gemini_conversation_id`）。 |
| `agent_runs` | `account_id UUID NULL REFERENCES tlmc.accounts(id)`（带索引） | 将每次运行关联到对应账号，用于本地 Token/请求账本查询与按账号沙箱归档。 |
| `quota_snapshots` | `account_id UUID NULL REFERENCES tlmc.accounts(id)`（带索引） | 按账号记录历史配额时间序列（`window` 支持 `"5h"`、`"weekly"`、`"1h_core"`、`"1h_graphql"`）。 |
| `submissions` | `account_id UUID NULL REFERENCES tlmc.accounts(id)` | 记录由哪个 `"submit"` GitHub 账号推送分支并创建 PR。 |

### 4.2 凭据加密（`src/tlmc/accounts/crypto.py`）

- **依赖：** 在 `pyproject.toml` 中新增 `cryptography>=43.0` 并在 `requirements.txt` 中锁定版本。
- **主密钥解析顺序：**
  1. 环境变量 `TLMC_ACCOUNT_MASTER_KEY`（URL-safe base64 编码的 32 字节密钥，或 `kid:b64key`）；
  2. `SK/sk.json` 中的 `"account_master_key"`（当前活跃密钥）及可选的 `"account_master_keys": {"k1": "...", "k2": "..."}` 密钥环（支持零停机密钥轮换）。
  3. 执行 `tlmc account login` / `import-*` 时，若上述两者均未配置且 `SK/sk.json` 存在，则通过 `os.urandom(32)` 生成 32 字节密钥，以原子方式（`0600`）写入 `SK/sk.json` 的 `"account_master_key"`，并记录密钥 ID（`default`）。
- **信封格式：** `v1:<key_id>:<nonce_b64>:<ciphertext_b64>`
  - 加密算法：`AESGCM(key_bytes)`，每次写入均使用全新的 12 字节 `os.urandom(12)` nonce。
  - 附加认证数据（AAD）：`f"{account_id}:{provider}".encode("utf-8")`，防止跨行或跨提供商密文替换。
- **跨机器加密凭据包（`tlmc-acct-bundle-v1`）：**
  - JSON 封装格式 `{"format": "tlmc-acct-bundle-v1", "kdf": "pbkdf2-sha256", "iterations": 600000, "salt": "<b64>", "nonce": "<b64>", "ciphertext": "<b64>"}`，使用用户提供的口令加密（通过 `--passphrase-stdin` 或交互式隐藏输入提示；若指定 `--use-master-key` 则回退使用 `account_master_key`）。

---

## 5. 持久化隔离沙箱与双向同步

### 5.1 目录布局

每个 Coding Agent 账号在 `var/accounts/` 下拥有一个持久化的 `0700` 沙箱根目录：

```
var/accounts/<provider>/<account_id>/
  sandbox_meta.json                      # 0600: {"credentials_version": 4, "files_sha256": {...}}
  home/                                  # 0700
    # provider == "zcode"
    .zcode/
      v2/
        credentials.json                 # 0600
        provider_config.json             # 0600
      cli/
        config.json                      # 0600
        db/db.sqlite                     # per-account ZCode session DB (supports --resume)
        log/                             # per-account zcode-YYYY-MM-DD.jsonl
        rollout/                         # per-account model-io-sess_*.jsonl
      skills -> /root/.zcode/skills      # read-only symlink if ambient skills dir exists (prover/triage)

    # provider == "agy"
    .gemini/
      antigravity-cli/
        antigravity-oauth-token-unified  # 0600
        settings.json                    # 0600
        brain/                           # per-account conversation transcripts
        conversations/                   # per-account conversation DBs

    # provider == "codex"
    .codex/
      auth.json                          # 0600
      config.toml                        # 0600 (minimal trusted/headless defaults)
      sessions/                          # per-account Codex session rollouts (supports exec resume)
      log/
```

`github` 账号在磁盘上**没有**沙箱文件；令牌仅在单次 `GhClient` 或 `GitMirror` 调用期间于内存中解密使用。

### 5.2 双向同步协议（`SandboxManager`）

为在 `account-manager` 后台刷新与长时运行的 CLI worker 并发工作时安全处理 OAuth **Refresh Token 轮换**：

1. **运行前物化（`prepare_sandbox(account_id)`）：**
   - 获取 Redis 锁 `tlmc:lock:acct-cred:<account_id>`（TTL 30 s，带 50 ms 抖动重试，最长等待 10 s）。
   - 从 PostgreSQL 读取 `Account` 记录。对比 `account.credentials_version` 与 `sandbox_meta.json.credentials_version`（并校验文件是否存在）。
   - 若沙箱缺失或版本落后于 `account.credentials_version`：
     - 首先检查已有沙箱凭据文件的 SHA-256 是否与 `sandbox_meta.json.files_sha256` *不同*（意味着之前崩溃的 worker 已在磁盘上轮换了令牌但尚未回写）。若不同，则解析并校验磁盘上较新的令牌并将其合并/提升到库中；否则解密 `account.encrypted_credentials` 并以原子方式写入文件（`tempfile` + `os.chmod(0o600)` + `os.replace`），再更新 `sandbox_meta.json`。
   - 释放 `tlmc:lock:acct-cred:<account_id>`。
2. **运行后回写（`sync_from_sandbox(account_id)`）：**
   - 在任意 CLI 调用（`zcode`、`agy`、`codex`）退出后立即计算 `home/` 中受监控凭据文件的 SHA-256。
   - 若与 `sandbox_meta.json.files_sha256` 一致，立即返回（零数据库写入）。
   - 若发生变化：获取 `tlmc:lock:acct-cred:<account_id>`，通过提供商适配器解析更新后的凭据文件，使用新 AES-GCM nonce 重新加密，递增 `credentials_version`，更新 PostgreSQL 中的 `token_expires_at` / `credentials_sha256`，更新 `sandbox_meta.json`，随后释放锁。

---

## 6. 提供商适配器与 `CodexRunner`

```python
class ProviderAdapter(Protocol):
    provider: ProviderId  # "zcode" | "agy" | "codex" | "github"

    def materialize(self, sandbox_home: Path, creds: dict) -> dict[str, str]: ...
    def extract_from_sandbox(self, sandbox_home: Path, prior_creds: dict) -> dict | None: ...
    def refresh_if_needed(self, account: Account, sandbox_home: Path, creds: dict, force: bool = False) -> RefreshOutcome: ...
    def probe_quota(self, account: Account, sandbox_home: Path, creds: dict) -> list[QuotaReading]: ...
    def build_env(self, sandbox_home: Path, creds: dict, base_env: dict[str, str]) -> dict[str, str]: ...
```

### 6.1 ZCode（`zcode` / GLM Coding Plan）

- **明文凭据结构：**
  ```json
  {
    "credentials_json": { "...": "encrypted entries from .zcode/v2/credentials.json" },
    "provider_config_json": { "...": "from .zcode/v2/provider_config.json" },
    "cli_config_json": { "...": "optional .zcode/cli/config.json" },
    "zai_api_key": "optional Z.ai API key / monitor token for quota API"
  }
  ```
- **运行时环境：** `ZCODE_DATA_BASE_DIR=<sandbox>/home`、`ZCODE_HOME=<sandbox>/home/.zcode`，
  并从宿主环境保留 `ZCODE_CREDENTIAL_SECRET_FILE`（默认 `/run/secrets/zcode_credential_secret` 或宿主机密钥路径），
  以便 ZCode 的加密桥能够解密其凭据条目。
- **刷新与健康校验：** 检查 JWT 的 `exp` 声明（若存在未加密元数据），并通过 `GET <glm_base_url>/api/monitor/usage/quota/limit`
  （当存在 `zai_api_key` 时）或轻量级 `zcode doctor --json` 检查进行校验。HTTP `401`/`403` 会将账号置为 `needs_reauth`。
  **绝不**调用 `POST /api/v1/coding-plan/reset/status`。
- **配额探测：** 调用 `GET <glm_base_url>/api/monitor/usage/quota/limit`（`5h` `unit=3` 与 `weekly` `unit=6`，
  `CREDIT_LIMIT` / `TOKENS_LIMIT`），失败时回退到解析 `<sandbox>/home/.zcode/cli/log/zcode-*.jsonl` 的 `latest_quota_block`。
  若账号未配置 `zai_api_key`，远端探测依赖该账号隔离的 ZCode 失败日志加上本地 Token/请求上限。

### 6.2 Antigravity（`agy` / Gemini）

- **明文凭据结构：**
  ```json
  {
    "oauth_unified": {
      "token": {
        "access_token": "...",
        "token_type": "Bearer",
        "refresh_token": "...",
        "expiry": "2026-12-23T05:00:00Z"
      },
      "auth_method": "...",
      "unified": true,
      "id_token_email": "user@example.com"
    },
    "settings_json": {}
  }
  ```
- **运行时环境与隔离：** `HOME=<sandbox>/home`。在托管账号模式下，`AgyRunner.build_command` 始终传递 `--no-server`，
  使 `agy` 运行嵌入式服务进程，而不会附着到由其他账号持有的共享守护进程。按角色差异化参数：
  - 当 `req.role == "reviewer"`：附加 `--json-schema <review.schema.json>`，且若 `isolated_project == true` 则附加 `--project tlmc-review`。
  - 当 `req.role in ("prover", "triage")`：省略 `--json-schema` 与 `--project tlmc-review`，以便 `agy` 写入工作区文件
    （`result.json`、Lean/LaTeX 或 `triage.json`），并在恢复多轮 prover 会话时传递 `--resume <req.resume_session>`。
- **刷新与配额探测：** 由于 Google OAuth 客户端凭据直接编译在 `agy` 中，执行 `HOME=<sandbox>/home agy usage --json`
  会同时刷新 `antigravity-oauth-token-unified` 中即将过期的 `access_token`，并返回 `"Gemini Models"` 的 `5h` 与 `weekly`
  `remaining_fraction` + `reset_time` 桶数据。`agy usage --json` 完成后，`SandboxManager.sync_from_sandbox` 会持久化任何已刷新的令牌，
  并根据 `token.expiry` 更新 `token_expires_at`。若 `agy usage` 失败且 `HOME=<sandbox>/home agy login --status` 返回非零退出码，
  则将该账号标记为 `needs_reauth`。

### 6.3 Codex（`codex` / OpenAI）与 `CodexRunner`

- **明文凭据结构：**
  ```json
  {
    "auth_json": {
      "auth_mode": "chatgpt",
      "OPENAI_API_KEY": null,
      "tokens": {
        "id_token": "...",
        "access_token": "...",
        "refresh_token": "...",
        "oauth_provenance": {
          "issuer": "https://auth.openai.com",
          "client_id": "app_EMoamEEZ73f0CkXaXp7hrann"
        },
        "login_owner_id": "...",
        "account_id": "..."
      },
      "last_refresh": "2026-12-23T00:00:00Z"
    }
  }
  ```
  （对于 API-key 账号：`"auth_mode": "apikey"`、`"OPENAI_API_KEY": "sk-..."`、`"tokens": null`。）
- **运行时环境：** `CODEX_HOME=<sandbox>/home/.codex`（仅在 `apikey` 模式下注入 `OPENAI_API_KEY`）。
- **主动 OAuth 刷新（`auth_mode == "chatgpt"`）：**
  - 从 `access_token` 的 JWT payload 解析 `exp`（对 `exp` 声明执行未验签的 base64url 解码，失败时回退为 `last_refresh + 50m`）。
  - 当距离过期不超过 `refresh_lead_seconds`（15 分钟）或 `force=True` 时，向 `<issuer>/oauth/token`
    （`https://auth.openai.com/oauth/token`）发起 `POST`，请求体（JSON/form）为：
    `{"grant_type": "refresh_token", "client_id": "<client_id>", "refresh_token": "<refresh_token>"}`。
  - 更新 `access_token`、轮换后的 `refresh_token`（若返回）、`id_token`（若返回）以及 `last_refresh = utcnow().isoformat()`，
    写入 `<sandbox>/home/.codex/auth.json` 并加密存入 PostgreSQL。遇到 HTTP `400`/`401`
    （`invalid_grant` / `refresh_token_expired`）时置为 `needs_reauth`。
- **配额探测：**
  - `auth_mode == "chatgpt"`：携带 `Authorization: Bearer <access_token>` 及（若存在 `account_id`）
    `ChatGPT-Account-Id: <account_id>` 请求头调用 `GET https://chatgpt.com/backend-api/wham/usage`。
    - 解析 `rate_limit.primary_window` → `window="5h"` 与 `rate_limit.secondary_window` → `window="weekly"`：
      `remaining = max(0.0, min(1.0, 1.0 - float(win["used_percent"]) / 100.0))`，
      `reset_at = datetime.fromtimestamp(win["reset_at"], UTC)`（或 `now + timedelta(seconds=win["reset_after_seconds"])`）。
  - `auth_mode == "apikey"`：不存在订阅制的 5h/weekly 窗口；返回合成的 `1.0` 远端窗口
    （或当配置了本地 `daily_token_limit` / `weekly_token_limit` 时返回本地剩余比例），由本地预算上限与 429 冷却来治理该账号。
- **`CodexRunner`（`src/tlmc/agents/codex.py`）：**
  - 全新调用（`req.resume_session is None`）：
    ```
    codex exec --cd <req.cwd> --dangerously-bypass-approvals-and-sandbox \
      --skip-git-repo-check --json -o <log_dir>/codex-last-message.txt \
      [-m <cfg.model>] [-c model_reasoning_effort="<cfg.effort>"] \
      [--output-schema <schema_path>] <req.prompt>
    ```
    （当 `req.role == "reviewer"` 时附加 `--output-schema templates/review.schema.json`。）
  - 恢复调用（`req.resume_session is not None`；进程 `cwd` 设为 `req.cwd`，因为 `codex exec resume` 继承工作目录而非在 `resume` 后接受 `--cd`）：
    ```
    codex exec resume --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
      --json -o <log_dir>/codex-last-message.txt \
      [-m <cfg.model>] [-c model_reasoning_effort="<cfg.effort>"] \
      <req.resume_session> <req.prompt>
    ```
  - 从 JSONL 标准输出（`codex-<role>-<stamp>.out`）解析输出与事件：
    - `session_id`：提取自 `{"type": "thread.started", "thread_id": "..."}`（或回退为 `req.resume_session`）。
    - `input_tokens` / `output_tokens`：汇总所有 `{"type": "turn.completed", "usage": ...}` 事件。
    - `output_text`：读取 `<log_dir>/codex-last-message.txt` 的内容（回退为 JSONL 中最后一条 `agent_message` 项）。
    - 失败分类：`usage_limit_reached` / `quota_exceeded` / `insufficient_quota` → `FailureKind.quota`
      （`reset_at` 通过 `/wham/usage` 探测或从错误载荷中解析）；`rate_limit_exceeded` / HTTP `429` → `FailureKind.rate_limit`；
      超时 / 中断 / 非零退出码的映射方式与 `ZCodeRunner` 和 `AgyRunner` 完全一致。
- **归档器与 PR 披露更新：**
  - `src/tlmc/archiver/sources.py`、`steps.py` 与 `service.py`：将 `<log_dir>/codex-*.out` 及 `<sandbox>/home/.codex/sessions/`
    下匹配的 rollout 文件归档到 `var/archive/<problem>/<task>/round-<n>/codex/run-<id>/`，并将 JSONL 条目解析为 `AgentStep` 行
    （`reasoning` → `"thinking"`、`agent_message` → `"text"`、`command_execution` / `mcp_tool_call` / `file_change` →
    `"tool_call"` + `"tool_result"`）。
  - `tlmc ctx search --agent` 支持 `zcode | agy | codex`。
  - `templates/pr_body.md`：将硬编码的 `(via the ZCode CLI)` 与 `(via the Antigravity CLI)` 替换为 `{prover_cli_label}` 和
    `{reviewer_cli_label}`，其值取自任务实际的 `prover_provider`/`prover_model` 与通过评审轮次的 `reviewer_provider`/`reviewer_model`。

### 6.4 GitHub（`github`）

- **明文凭据结构：**
  ```json
  {
    "token": "github_pat_...",
    "github_id": "your-github-id",
    "fork_repo": "your-github-id/The-Last-Math-Competition"
  }
  ```
- **配额与过期时间探测：**
  - 使用 `Authorization: Bearer <token>`、`Accept: application/vnd.github+json`、`X-GitHub-Api-Version: 2022-11-28`
    调用 `GET https://api.github.com/rate_limit`。
  - 生成两条采用专属 GitHub 1 小时窗口标识的 `QuotaReading` 记录：
    - `window="1h_core"`：`resources.core.remaining / resources.core.limit`，`reset_at` 取自 `resources.core.reset` Unix 时间戳（UTC）；
    - `window="1h_graphql"`：`resources.graphql.remaining / resources.graphql.limit`，`reset_at` 取自 `resources.graphql.reset` Unix 时间戳（UTC）。
    两个窗口均优先与 `account.five_hour_min` 比较，未设置时使用 `settings.accounts.github_min_remaining`（默认 `0.05`，即 5000 次额度中至少剩余 250 次）。
  - 将响应头 `github-authentication-token-expiration`（如 `2027-01-15 00:00:00 UTC`）解析写入 `account.token_expires_at`；
    剩余不足 `< 7 days` 时发出 `account_expiring_soon` 事件；遇到 HTTP `401` 时标记为 `needs_reauth`。
- **读写池集成：**
  - `"sync"` 角色：`run_sync`（`GhClient.list_open_prs`、`GitMirror.fetch_upstream`）与 `pr_tracker`（`GhClient.pr_view`）
    从剩余空间最大的 `"sync"` GitHub 账号获取短期租约。`run_sync` 中的 `repo_sync` 会同步所有活跃 `"submit"` 账号的 `fork_repo`。
  - `"submit"` 角色：`PrSubmitter.submit` 租用一个活跃 `"submit"` GitHub 账号，使用其 `github_id`、`fork_repo` 与 `token`
    将 `submission-<problem_id>` 推送至该 fork 并调用 `gh pr create --head <github_id>:submission-<problem_id>`，随后记录 `Submission.account_id`。

---

## 7. 配额治理、并发租约与选择策略

### 7.1 Redis 键（位于 DB 5，`tlmc:` 前缀）

| 键名 | 类型 | TTL | 用途 |
|---|---|---|---|
| `tlmc:acct:leases:<account_id>` | ZSET（`lease_id -> unix_ts`） | 无（按 score 清理过期条目） | 单个账号的活跃并发租约集合（带 30 s 心跳的 worker 使用 `stale_s = 120`；一次性同步调用使用 `stale_s = 300`）。 |
| `tlmc:cache:quota:acct:<account_id>` | String（JSON） | `quota.cache_seconds`（60 s） | 单个账号缓存的 `QuotaReading` 列表。 |
| `tlmc:acct:usage:<account_id>:day:<YYYY-MM-DD>` | Hash（`tokens`、`requests`） | 48 h | UTC 自然日 Token 与请求上限的快速原子计数器（缓存未命中时由 PG `agent_runs` 回填）。 |
| `tlmc:acct:usage:<account_id>:week:<YYYY-Www>` | Hash（`tokens`、`requests`） | 10 d | ISO 周 Token 上限的快速原子计数器（缓存未命中时由 PG `agent_runs` 回填）。 |
| `tlmc:lock:acct-cred:<account_id>` | String（`owner`） | 30 s | 沙箱凭据物化 / 刷新 / 回写的互斥锁。 |
| `tlmc:lock:account_manager` | String（`owner`） | 600 s | `tlmc run account-manager` 的单实例锁。 |

### 7.2 原子 Redis Lua 租约生命周期

- **获取（`_ACQUIRE_ACCT_LEASE`）：**
  ```lua
  redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
  if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
    redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
    return 1
  end
  return 0
  ```
  （`ARGV = [now_ts, stale_s, max_concurrent, lease_id]`。）
- **续期：** 当 worker 持有租约时，其 30 s 心跳线程通过 `ZADD XX` 将 `lease_id` 的 score 更新为 `now_ts`。
- **释放：** CLI / GitHub 调用结束后，立即在 `finally:` 块中执行 `ZREM KEYS[1] lease_id`。

### 7.3 六层准入过滤

给定 `(role, candidate_providers, pinned_account_id=None, exclude_provider=None, now=utcnow())`：

1. **状态与角色：** 要求 `account.status in ("active", "cooldown")`（若为 `"cooldown"` 且 `account.cooldown_until <= now`，则恢复为 `"active"`），
   `role in account.roles`，且（若指定了固定账号）`account.id == pinned_account_id`。
2. **Reviewer 独立性：** 若设置了 `exclude_provider`（即 `role == "reviewer"` 且 `settings.review.require_distinct_provider` 为 true），
   拒绝 `account.provider == exclude_provider` 的账号。
3. **冷却门禁：** 若 `account.cooldown_until is not None and account.cooldown_until > now`，则拒绝。
4. **本地预算账本：** 查询/回填 `account.id` 当日与本 ISO 周的 `(tokens, requests)`；若任一非空的 `daily_token_limit`、
   `weekly_token_limit` 或 `daily_request_limit` 已达到或超出（`used >= limit`），则拒绝。
5. **远端配额保底：** 获取缓存或最新探测的 `probe_quota(account)`：
   - 对于 Coding Agent（`zcode`、`agy`、`codex`），要求具备 `{"5h", "weekly"}` 窗口，按生效保底阈值评估：
     `w_min = account.weekly_min if account.weekly_min is not None else settings.quota.thresholds_for(role)[0]`，
     `h_min = account.five_hour_min if account.five_hour_min is not None else settings.quota.thresholds_for(role)[1]`。
   - 对于 GitHub（`github`），要求具备 `"1h_core"` 窗口（若存在 `"1h_graphql"` 也一并检查），按如下阈值评估：
     `gh_min = account.five_hour_min if account.five_hour_min is not None else settings.accounts.github_min_remaining`。
   - 计算 `headroom = min(r.remaining - floor_for(r.window) for r in readings)`。
   - 若任一必需窗口缺失或不达标（`headroom < 0`），则拒绝。注：与 v1 `QuotaGate` 一致，瞬时网络探测错误（非鉴权错误）
     会记录警告并假定 `headroom = 0.5`（`unknown -> allow`），以免监控接口短暂故障阻断执行。
6. **并发槽位：** 按排序后的候选顺序依次尝试 Lua `_ACQUIRE_ACCT_LEASE`（对照 `account.max_concurrent`）；第一个返回 `1` 的候选胜出。

### 7.4 三种可配置选择策略

系统按角色的有序提供商链（`[primary, *fallbacks]`）逐级评估候选者——在每个提供商层级内，
符合条件的账号按照配置的 `selection_policy`（`role_cfg.selection_policy or settings.accounts.selection_policy`）排序：

设：
- $H_a = \min_{w \in \{5\text{h}, \text{wk}\}} (\text{remaining}_{a,w} - \text{floor}_{a,w}) \ge 0$
  （若同时设置了本地 Token 预算，则将 $H_a$ 上界限制为 $\min(H_a, 1 - \text{used\_tokens}/\text{token\_limit})$）；
- $L_a \in [0, \text{max\_concurrent}_a - 1]$ 为当前活跃租约数（`ZCARD`）；
- $\Delta t_a$ 为所有 $\text{remaining}_{a,w} < 0.99$ 的窗口中距离最早重置的小时数（若无已知 `reset_at` 则 $\Delta t_a = \infty$）。

1. **`earliest_reset_balanced`（默认）：**
   优先消耗即将重置的配额以免浪费过期窗口，同时在并发槽位间均衡负载：
   $$\text{urgency}_a = \begin{cases} 1 + \dfrac{6}{\max(\Delta t_a, 0.25)} & \text{if } \Delta t_a \le 24\text{ h} \\ 1.0 & \text{otherwise} \end{cases}$$
   $$\text{score}_a = \frac{(H_a + 0.02) \cdot \text{urgency}_a}{L_a + 1}$$
   按 `(score_a, -account.priority, account.id)` 降序排列。

2. **`most_headroom`：**
   最大化每个并发 worker 可用的剩余配额空间：
   $$\text{score}_a = \frac{H_a}{L_a + 1}$$
   按 `(score_a, -account.priority, account.id)` 降序排列。

3. **`priority_drain`：**
   严格按照运维指定的优先级顺序消耗账号，直到当前账号触及 `max_concurrent` 或配额保底后再溢出到下一个账号：
   按 `(account.priority, account.created_at, account.id)` 升序排列。

### 7.5 按账号限流退避与配额耗尽处理

- **`FailureKind.rate_limit`（`429`、GLM `1302` / `1313`）：**
  - 递增 `account.consecutive_rate_limits`（$k \ge 1$）。
  - 计算 `cooldown_s = min(settings.accounts.rate_limit_max_cooldown_seconds, settings.accounts.rate_limit_cooldown_seconds * (2 ** (k - 1)))`（默认 `300 s` → `600 s` → `1200 s` → 最大 `3600 s`）。
  - 持久化 `account.status = "cooldown"`、`account.cooldown_until = now + cooldown_s`、`account.status_reason = f"rate_limit {code}"`，并写入 `account_cooldown` 事件。
  - 在托管账号模式下**不要**将全局 `tlmc:concurrency:effective` 减半（全局自适应并发仅适用于空表遗留单账号回退模式）。
- **`FailureKind.quota`（GLM `1308`/`1310`、Gemini `RESOURCE_EXHAUSTED`、Codex `usage_limit_reached`）：**
  - 使 `tlmc:cache:quota:acct:<account_id>` 失效，设置 `account.cooldown_until = res.reset_at or now + 15m`，并为该账号写入一条 `0.0` 的 `QuotaSnapshot`。
- **正常运行完成（`res.ok`）：**
  - 将 `account.consecutive_rate_limits` 重置为 `0`；通过 `HINCRBY` 递增 Redis 日/周 Token 与请求计数器。

---

## 8. 流水线集成

### 8.1 空表遗留回退

`AccountPool.is_managed_mode()` 检查 `SELECT EXISTS(SELECT 1 FROM tlmc.accounts)` 是否为真。
当为 `False` 时：
- `QuotaGate`、`ZCodeRunner`、`AgyRunner`、`GhClient`、`GitMirror`、`Scheduler`、`Worker` 与 `Resumer`
  完全执行 v1 单账号代码路径（`SK/sk.json` + 宿主 `~/.zcode` 与 `~/.gemini`），确保所有既有单元测试与未迁移部署无需修改即可继续工作。

### 8.2 粘性 Prover（`PROVING`）

- **第 1 轮（`task.prover_account_id is None`）：**
  - `Worker._prove` 调用 `AccountPool.acquire(role="prover", specs=settings.prover_chain())`。
  - 若无可用账号可租用：将任务转入 `PAUSED_QUOTA`（`resume_stage=PROVING`、`resume_after = earliest_pool_resume_after`）。
  - 租用成功后：在启动 CLI 之前持久化 `task.prover_account_id = lease.account.id`、`task.prover_provider = lease.spec.cli`、
    `task.prover_model = lease.spec.model`。
  - 物化沙箱，按 `lease.spec` 构造 runner（`ZCodeRunner`、`AgyRunner` 或 `CodexRunner`），在 `Worker._background` 持续续期
    `lease` 的状态下执行，运行后同步沙箱回写，记录 `AgentRun(account_id=lease.account.id, ...)`，持久化
    `task.prover_session_id = res.session_id`（若 `cli == "zcode"` 同时写入 `task.zcode_session_id = res.session_id`），最后释放租约。
- **第 2 轮及后续恢复（`task.prover_account_id is not None`）：**
  - `Worker._prove` 调用 `AccountPool.acquire(role="prover", pinned_account_id=task.prover_account_id)`。
  - 若所绑定账号处于冷却、超配额、达到 `max_concurrent` 或 `needs_reauth` 状态：将任务转入 `PAUSED_QUOTA`
    （`resume_stage=PROVING`、`pause_reason=f"pinned account {acct.name}: {reason}"`、`resume_after=acct_resume_after`）。
  - 绝不自动切换至其他账号；`--resume <task.prover_session_id>` 始终在创建该会话的原沙箱中执行。

### 8.3 无状态 Reviewer（`REVIEWING`）与 Triage（`triage-batch`）

- **`Worker._review`：**
  - 调用 `AccountPool.acquire(role="reviewer", specs=settings.reviewer_chain(), exclude_provider=task.prover_provider if settings.review.require_distinct_provider else None)`。
  - 若无符合条件的 reviewer 账号可用，则进入 `PAUSED_QUOTA`（`resume_stage=REVIEWING`、`resume_after=earliest_reviewer_resume_after`）。
  - 若所租用的 reviewer 因 `FailureKind.rate_limit` 或 `FailureKind.quota` 失败，则将该账号置入冷却；若此时存在*另一个*健康的 reviewer 账号，
    则立即进行**一次重试**（创建干净的评审沙箱）；否则进入 `PAUSED_QUOTA`。
  - 在 `Round` 上记录 `reviewer_account_id`、`reviewer_provider`、`reviewer_model`、`reviewer_session_id`。
- **`triage-batch`：**
  - 从 `settings.triage_chain()` 中动态租用一个 `"triage"` 账号，在其沙箱中运行批次，记录 `AgentRun.account_id`，回写凭据并释放租约。

### 8.4 `Scheduler` 与 `Resumer` 变更

- **`Scheduler.tick`：**
  - 当 `AccountPool.available_slots(role="prover") > 0` 时通过 prover 门禁；当 `AccountPool.available_slots(role="triage") > 0` 时通过 triage 门禁。
  - `available_slots(role)` 汇总该角色下所有当前可准入账号的 `max(0, acct.max_concurrent - active_leases)`。
  - 新任务派发数量受 `min(global_remaining_capacity, AccountPool.available_slots(role="prover"))` 约束。
- **`Resumer.tick`：**
  - 对于 `resume_stage == PROVING` 的 `PAUSED_QUOTA` 任务：
    - 若设置了 `task.prover_account_id`，则**仅**检查该绑定账号的准入状态；若受阻，则将 `task.resume_after` 更新为该账号的下一次重置/冷却结束时间，不启动 worker。
    - 若 `task.prover_account_id` 为 `None`，则检查 `AccountPool.available_slots(role="prover") > 0`。
  - 对于 `resume_stage == REVIEWING`：检查 `AccountPool.available_slots(role="reviewer", exclude_provider=...) > 0`。

---

## 9. 后台守护进程：`tlmc run account-manager`

在 `deploy/supervisord.conf` 的 `[group:tlmc]` 下新增：
`programs=account-manager,scheduler,resumer,pr-tracker,archiver`。

### 轮询循环（`src/tlmc/services/account_manager.py`）

在持有 `tlmc:lock:account_manager`（TTL `600 s`）的前提下，每隔 `settings.accounts.refresh_interval_seconds`（默认 `300 s`）运行一次：

1. **冷却恢复：** 查询所有 `status == "cooldown"` 且 `cooldown_until <= now` 的账号；将其重置为 `status = "active"`、`cooldown_until = None`、`status_reason = None`。
2. **凭据刷新与同步：** 对每个 `status in ("active", "cooldown")` 的账号：
   - 获取 `tlmc:lock:acct-cred:<account.id>`。
   - 同步 worker 在磁盘上轮换出的任何较新令牌（`sync_from_sandbox`）。
   - 若 `token_expires_at is not None and token_expires_at <= now + timedelta(seconds=refresh_lead_seconds)`
     （或对于 OAuth 账号，`last_refreshed_at` 已超过 `6 hours`）：调用 `adapter.refresh_if_needed(...)`。
   - 若已刷新，则重新加密并递增 `credentials_version`，将更新后的文件物化到沙箱，设置 `last_refreshed_at = now`。
   - 若刷新发生永久性失败（`AuthRevokedError`：HTTP `401` / `invalid_grant`），则置为 `status = "needs_reauth"`、
     `status_reason = str(err)[:500]`，并向 `tlmc.events` 写入一条 `account_needs_reauth` 记录。
3. **配额预热：** 对每个 `"active"` 账号调用 `adapter.probe_quota(...)`，更新 `tlmc:cache:quota:acct:<account.id>`
   （空闲时 TTL 为 `max(cache_seconds, refresh_interval_seconds)`，运行后即失效），并插入 `QuotaSnapshot(account_id=account.id, ...)`。

---

## 10. 配置结构（`config.json`）

所有新增键均带有默认值，因此既有的 `config.json` 文件无需修改即可通过校验：

```json
{
  "triage": {
    "enabled": true,
    "batch_size": 10,
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
    "selection_policy": null,
    "fallbacks": []
  },
  "prover": {
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
    "effort": null,
    "timeout_hours": 48,
    "session_db_per_task": false,
    "selection_policy": null,
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "reviewer": {
    "cli": "agy",
    "model": "gemini-4-carbon-high",
    "effort": null,
    "timeout_hours": 6,
    "isolated_project": true,
    "selection_policy": null,
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "require_distinct_provider": true
  },
  "accounts": {
    "selection_policy": "earliest_reset_balanced",
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600,
    "github_min_remaining": 0.05
  }
}
```

---

## 11. CLI 命令面（`tlmc account`、`tlmc quota`、`tlmc task`）

| 命令 | 行为 |
|---|---|
| `tlmc account login <zcode\|agy\|codex\|github> --name <slug> [--roles r1,r2] [--priority N] [--max-concurrent N] [--weekly-min F] [--five-hour-min F] [--daily-tokens N] [--weekly-tokens N] [--daily-requests N] [--api-key-stdin] [--zai-api-key-stdin] [--github-id ID] [--fork-repo OWNER/REPO]` | 创建临时/持久化 `0700` 沙箱，执行交互式无头登录（`zcode login zai --no-browser`、`agy login --no-browser`、`codex login --device-auth` 或 `--with-api-key`，或从提示/stdin 读取 GitHub PAT），提取并加密凭据存入 `tlmc.accounts`，探测初始配额并打印摘要。未指定 `--roles` 时的默认角色：`zcode`→`triage,prover`；`agy`→`reviewer`；`codex`→`triage,prover,reviewer`；`github`→`sync`（若提供 `--fork-repo` / `--submit` 则为 `sync,submit`）。 |
| `tlmc account import-ambient [--prefix ambient]` | 扫描现有的 `/root/.zcode`（`~/.zcode`）、`/root/.gemini`（`~/.gemini`）、`/root/.codex`（`~/.codex`）及 `SK/sk.json`（`ZAI_API_KEY`、`github_token`），幂等导入所有发现的凭据到 `tlmc.accounts`（将会话库/鉴权文件复制到各账号的 `0700` 沙箱，不修改 `/root/.*`），并执行首次配额探测。 |
| `tlmc account export-bundle <path> [--accounts name1,name2] [--use-master-key]` | 将所选（或全部）账号的元数据与凭据导出为加密的 `tlmc-acct-bundle-v1` 文件（`0600`）。除非指定 `--use-master-key`，否则提示输入口令（或通过 `--passphrase-stdin` 读取）。 |
| `tlmc account import-bundle <path> [--overwrite] [--use-master-key]` | 解密 `tlmc-acct-bundle-v1` 凭据包，使用目标主机的主密钥重新加密并 upsert 账号，同时物化其 `0700` 沙箱。 |
| `tlmc account list [--provider P] [--role R]` | 表格总览：名称、提供商、subject、状态、角色、优先级、`leases/max_concurrent`、`5h` 与 `weekly` 剩余及重置时间、本地 Token 用量、令牌过期时间。 |
| `tlmc account show <name>` | 展示单个账号的详细信息（限额、冷却状态、最近刷新/探测时间戳、近期事件、沙箱路径；**绝不**打印机密令牌）。 |
| `tlmc account refresh [<name> \| --all]` | 立即为单个或全部账号执行令牌刷新与配额探测。 |
| `tlmc account enable <name>` / `disable <name> [--reason TEXT]` | 启用账号（校验通过后清除冷却/`needs_reauth`）或禁用账号（阻止新租约）。 |
| `tlmc account set-limits <name> [--roles ...] [--priority N] [--max-concurrent N] [--weekly-min F] [--five-hour-min F] [--daily-tokens N] [--weekly-tokens N] [--daily-requests N]` | 热更新按账号的限额、保留阈值、角色或优先级（传入 `-1` 或 `none` 以清除可选上限）。 |
| `tlmc account remove <name> [--purge-sandbox]` | 删除未使用的账号（若有活跃任务绑定该账号则拒绝，除非指定 `--force`），并可选清理其 `var/accounts/` 目录。 |
| `tlmc task rebind-account <task_id> [--account <name> \| --auto]` | 当绑定的 Prover 账号被永久禁用/封禁时的运维逃生通道：清除 `prover_session_id`（保留工作区 Lean/LaTeX 文件与 `last_feedback`），并将任务绑定到 `<name>`（或 `None` 以便下次恢复时动态选择）。 |
| `tlmc quota` | 在托管模式下：打印按账号的配额、活跃租约、冷却/过期状态、本地 Token 预算，以及按角色的汇总（`triage`、`prover`、`reviewer`、`sync`、`submit` 的健康可用总槽位）。当 `tlmc.accounts` 为空时回退至 v1 输出。 |

---

## 12. 仓库目录新增布局

```
migrations/versions/
  0002_account_manager.py
src/tlmc/
  accounts/
    __init__.py
    crypto.py          # MasterKeyRing, AES-256-GCM envelope, PBKDF2 bundle cipher
    models.py          # DTOs: AccountSpec, Lease, RefreshOutcome, AccountHealth, BundlePayload
    sandbox.py         # SandboxManager: 0700 materialization, SHA-256 rotation detection, Redis lock
    leases.py          # Redis Lua atomic concurrency lease + daily/weekly token/request counters
    selector.py        # 6-layer admission filter + 3 selection policies
    pool.py            # High-level AccountPool facade used by Worker, Scheduler, Resumer, GhClient
    onboarding.py      # Interactive headless login, import-ambient, bundle export/import
    adapters/
      __init__.py
      base.py          # ProviderAdapter protocol
      zcode.py         # ZCode sandbox, GLM quota + per-sandbox log fallback
      agy.py           # Agy sandbox, --no-server env, agy usage refresh + probe
      codex.py         # Codex sandbox, OAuth token refresh, /wham/usage probe
      github.py        # GitHub in-memory token, /rate_limit + token expiry header probe
  agents/
    codex.py           # CodexRunner (codex exec / resume, --json, --output-schema)
  archiver/
    codex.py           # Codex JSONL & rollout session export + AgentStep parser
  services/
    account_manager.py # Background proactive refresh & quota pre-warm service
```

---

## 13. 错误处理汇总

| 故障场景 | 处理方式 |
|---|---|
| OAuth `refresh_token` 过期/被吊销（`400 invalid_grant`、`401`） | 账号标记为 `needs_reauth`，记录 `account_needs_reauth` 事件；账号池立即将无状态任务与新任务路由到其余健康账号；绑定到该账号的任务暂停在 `PAUSED_QUOTA`，直到通过 `tlmc account login` 重新认证或运维执行 `tlmc task rebind-account`。 |
| 单个账号触发 `429` / GLM `1302` / `1313` | 仅该账号进入指数退避 `cooldown`（`5m`..`60m`）；全局并发不受影响；无状态阶段在另一个健康账号上重试一次。 |
| 单个账号触及 `5h` / `weekly` 配额保底或本地 Token 上限 | 被第 4 层 / 第 5 层过滤；绑定的 Prover 任务暂停至 `reset_at`（或本地 Token 上限对应的下一个 UTC 自然日 / ISO 周边界）；其他账号继续服务新任务与活跃任务。 |
| CLI 运行中途轮换 `refresh_token` 且与 `account-manager` 周期并发 | 通过 `tlmc:lock:acct-cred:<id>` 串行化；`prepare_sandbox` 与 `sync_from_sandbox` 在覆盖前比对磁盘文件 SHA-256 与 `sandbox_meta.json`，保证磁盘上已轮换的令牌被提升到 PG 而不会被覆盖。 |
| Worker 在持有账号并发租约期间崩溃 | Worker 30 s 心跳停止续期 `tlmc:acct:leases:<id>`；Lua `ZREMRANGEBYSCORE` 在 `120 s` 后清理过期条目，自动回收槽位。 |
| Reviewer 回退链中仅剩与 `task.prover_provider` 相同的提供商 | 当 `review.require_distinct_provider` 为 `true` 时，第 2 层拒绝同提供商账号，任务在 `PAUSED_QUOTA`（`resume_stage=REVIEWING`）中等待，绝不破坏评审独立性。 |
| 远端配额接口暂时不可达（DNS / `5xx` 超时） | 记录警告；第 5 层允许放行（`unknown -> allow`），防止监控波动卡死 worker；实际配额耗尽将由 CLI runner 捕获。 |
| `decrypt` 时主密钥缺失或不匹配 | 快速失败并抛出明确的 `CredentialDecryptionError`（指明缺失的 `key_id`）；绝不清空沙箱或数据库密文。 |

---

## 14. 测试策略

1. **加密与凭据包（`tests/test_accounts_crypto.py`）：** AES-256-GCM 加解密往返、AAD 篡改拒绝
   （互换 `account_id` 或 `provider`）、多密钥轮换密钥环、PBKDF2 加密凭据包导出/导入及错误口令失败测试。
2. **沙箱与轮换同步（`tests/test_accounts_sandbox.py`）：** `0700`/`0600` 权限断言、全新物化、
   通过 SHA-256 检测 CLI 侧 `refresh_token` 轮换并提升至 PG 同时递增 `credentials_version`、
   崩溃未回写场景下在下次 `prepare_sandbox` 时的恢复、Redis 凭据锁竞争测试。
3. **适配器与 `CodexRunner`（`tests/test_adapters_*.py`、`tests/test_agent_codex.py`、`tests/test_archiver_codex.py`）：**
   - ZCode 沙箱环境变量 + 按账号 GLM 配额与隔离日志回退；
   - Agy `HOME` + `--no-server` 参数 + `agy usage --json` 令牌刷新回写 + `needs_reauth` 检测；
   - Codex OIDC `/oauth/token` 刷新轮换、`/backend-api/wham/usage` 解析器、`apikey` 模式、
     `CodexRunner` 全新/恢复/reviewer-schema 命令构建与 JSONL 解析，以及 Codex 归档器的 `AgentStep` 提取；
   - GitHub `/rate_limit` + `github-authentication-token-expiration` 响应头解析、`"sync"` 与 `"submit"` 池路由。
4. **租约、准入与 3 种选择策略（`tests/test_accounts_selector.py`）：** 基于 `fakeredis[lua]` 验证原子租约上限与过期租约清理；
   按账号保留阈值覆盖；本地日/周 Token 与请求预算强制执行；`require_distinct_provider` 过滤；
   `earliest_reset_balanced`、`most_headroom` 与 `priority_drain` 的确定性排序验证。
5. **流水线、守护进程与 CLI（`tests/test_accounts_pipeline.py`、`tests/test_accounts_cli.py`）：**
   - 跨多轮驳回的粘性 Prover，以及绑定账号进入 `PAUSED_QUOTA` 时第二个任务在另一账号上继续推进；
   - Reviewer 遇限流立即故障转移至第二个 reviewer 账号；
   - `account-manager` 守护进程单次循环（主动刷新、冷却过期恢复、`needs_reauth` 隔离）；
   - `import-ambient`、`export-bundle` / `import-bundle`、`set-limits`、`task rebind-account`、
     `tlmc quota` 多账号输出，以及空表 v1 回退在完整既有测试集上的回归验证。
6. **数据库迁移（`tests/test_db_schema.py`）：** 在已有数据的 `0001` 表结构与空库上分别验证 Alembic `0001 -> 0002` 升级。

---

## 15. 需求可追溯矩阵

| # | 需求 | 对应章节 |
|---|---|---|
| 1 | 在 `tlmc` 内统一管理 ZCode、Antigravity（`agy`）、Codex 与 GitHub 的所有已登录账号 | §1, §3, §4.1, §6.1–§6.4, §11 |
| 2 | 安全的 refresh-token 存储、主动刷新、轮换回写以及按账号 CLI 隔离 | §4.2, §5.1–§5.2, §6.1–§6.3, §9 |
| 3 | Codex 的完整流水线集成（`CodexRunner`、归档、回退链）+ 异源提供商评审独立性 | §2, §6.3, §7.3, §8.3, §10 |
| 4 | GitHub 只读 API 池（`sync` / `pr-tracker`）与 PR 提交身份（`submit`）分离 | §2, §6.4, §8.3 |
| 5 | 粘性 Prover 会话亲和性（`--resume` 固定到第 1 轮账号） | §2, §4.1, §8.2, §8.4 |
| 6 | 多维度配额限制：远端 5h/weekly 保底 + 按账号保留阈值 + 按账号 `max_concurrent` + 按账号 429/1302 冷却 + 本地 Token/请求上限 + 角色白名单 | §4.1, §7.1–§7.5 |
| 7 | 全部三种账号选择策略（`earliest_reset_balanced`、`most_headroom`、`priority_drain`）均可配置 | §7.4, §10 |
| 8 | 交互式无头登录、环境导入、跨机器凭据包导出/导入，以及空表遗留兼容性 | §4.2, §8.1, §11 |
