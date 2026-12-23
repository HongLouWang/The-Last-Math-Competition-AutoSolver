# TLMC Account Manager 使用手册（操作备忘 / Memory）

本文档记录 `tlmc` 多账号与额度管理系统（Account Manager）的日常使用方法、配置方式与排障命令。

> **安全提醒**：主密钥位于 `SK/sk.json` 的 `account_master_key`（或环境变量 `TLMC_ACCOUNT_MASTER_KEY`），账号隔离沙箱位于 `var/accounts/<provider>/<account_id>/home/`（权限 `0700`）。**不要提交、打印或分享 `SK/sk.json`、沙箱文件或未加密 token。**

---

## 1. 快速上手（从单账号平滑升级到多账号池）

在 `tlmc.accounts` 表为空时，系统自动运行在 **v1 单账号兼容模式**；只要导入或登录了至少 1 个账号，系统会自动切换为 **多账号池模式**（无需重启正在运行的 worker）。

### 1.1 一键导入容器当前已有登录态

在容器内（`/The-Last-Math-Competition-AutoResolver`）执行：

```bash
.venv/bin/tlmc account import-ambient
```

该命令会自动完成：
1. 若 `SK/sk.json` 还没有 `account_master_key`，自动生成 256-bit 随机主密钥并原子写入 `SK/sk.json`（权限 `0600`）。
2. 自动扫描并导入容器内已有的登录态：
   - `/root/.zcode/v2/` + `SK/sk.json` 的 `ZAI_API_KEY` → `ambient-zcode`（默认角色：`triage,prover`）
   - `/root/.gemini/antigravity-cli/` → `ambient-agy`（默认角色：`reviewer`）
   - `/root/.codex/auth.json` → `ambient-codex`（默认角色：`triage,prover,reviewer`）
   - `SK/sk.json` 的 `github_token` → `ambient-github`（默认角色：`sync,submit`）
3. 将凭据以 AES-256-GCM 加密写入 PostgreSQL `tlmc.accounts`，并在 `var/accounts/` 下初始化 `0700` 隔离沙箱（ZCode 会保留已有 `db.sqlite` 以兼容在途会话）。

### 1.2 在隔离沙箱中交互式登录新账号（支持无头 SSH）

每个新账号都在独立的 `0700` 临时沙箱中登录，不会覆盖 `/root/.zcode`、`/root/.gemini` 或 `/root/.codex`：

```bash
# ZCode（Z.ai OAuth 无头登录；可选通过 stdin 传入 ZAI_API_KEY 以启用远端额度接口）
.venv/bin/tlmc account login zcode --name zcode-2 --roles triage,prover --priority 20
# 如需同时提供 ZAI_API_KEY：
printf '%s\n' "$ZAI_API_KEY" | .venv/bin/tlmc account login zcode --name zcode-2 --zai-api-key-stdin

# Antigravity（Google OAuth 无头登录）
.venv/bin/tlmc account login agy --name agy-2 --roles reviewer --priority 20

# Codex（默认走 --device-auth 无头设备码登录）
.venv/bin/tlmc account login codex --name codex-plus-1 --roles triage,prover,reviewer --priority 10
# 或通过 OpenAI API Key 登录：
printf '%s\n' "$OPENAI_API_KEY" | .venv/bin/tlmc account login codex --name codex-api-1 --api-key-stdin

# GitHub（用于 sync 或多 fork submit；未传 --fork-repo 时默认只分配 sync 角色）
.venv/bin/tlmc account login github --name gh-sync-2 --github-id <你的ID> --roles sync
.venv/bin/tlmc account login github --name gh-submit-2 --github-id <你的ID> --fork-repo <owner/repo> --roles sync,submit
```

常用登录参数：
- `--roles`：逗号分隔，可选 `triage,prover,reviewer,sync,submit`
- `--priority`：优先级数字，**越小越优先**（默认 `100`）
- `--max-concurrent`：单账号最大并发任务数（Agent 默认 `2`，GitHub 默认 `8`）
- `--weekly-min` / `--five-hour-min`：单账号覆盖全局的周/5h 剩余额度底线（如 `0.05` 表示 5%）
- `--daily-tokens` / `--weekly-tokens` / `--daily-requests`：本地日/周 token 或请求数上限

---

## 2. 日常查看与运维命令

```bash
# 查看所有托管账号的状态、当前租约、远端剩余额度、本地日/周 token 用量与过期时间
.venv/bin/tlmc account list
.venv/bin/tlmc account list --provider codex --role prover

# 查看单个账号详细信息（不含明文密钥）
.venv/bin/tlmc account show codex-plus-1

# 查看所有账号的实时额度 + 每个角色（triage/prover/reviewer/sync/submit）的可用健康槽位总数
.venv/bin/tlmc quota

# 强制刷新单个或全部账号的 OAuth token 与远端额度快照
.venv/bin/tlmc account refresh codex-plus-1
.venv/bin/tlmc account refresh --all

# 动态调整账号限额、优先级、并发或角色（传 -1 可清除对应限额覆盖）
.venv/bin/tlmc account set-limits codex-plus-1 --priority 10 --max-concurrent 3 --daily-tokens 20000000
.venv/bin/tlmc account set-limits codex-plus-1 --daily-tokens -1

# 手动启用 / 禁用账号（禁用后不再分配新任务，不影响已在运行的任务）
.venv/bin/tlmc account disable zcode-2 --reason "临时维护"
.venv/bin/tlmc account enable zcode-2

# 删除账号（若有未完成任务绑定该账号，默认拒绝；可先 rebind 或加 --force；加 --purge-sandbox 同时清理沙箱）
.venv/bin/tlmc account remove zcode-2 --purge-sandbox
```

---

## 3. 任务粘性绑定与手动换号（`rebind-account`）

- **Prover 严格粘性**：一个任务一旦绑定到某个 Prover 账号（`tasks.prover_account_id`），在后续轮次和 `PAUSED_QUOTA` 恢复时都会固定使用该账号以复用 CLI 会话上下文；当该账号进入冷却时，该任务等待冷却恢复，同时其他健康账号可继续并行处理新问题。
- **Reviewer 强制异源**：默认 `review.require_distinct_provider = true`，同一任务的 Reviewer 会自动排除 Prover 所用的 Provider（例如 Codex 写的证明不会由 Codex 审核，自动路由到 Agy/ZCode）；如果 Reviewer 遇到 429/额度耗尽，会自动立即故障转移到下一个健康 Reviewer 账号。
- **手动给卡住的任务换号**（清空原 CLI session ID，保留 `var/runs/` 里的所有 Lean 代码和报告文件）：

```bash
# 绑定到指定账号
.venv/bin/tlmc task rebind-account <task_id> --account codex-plus-1

# 解除绑定，下次恢复时自动选择任意健康 Prover 账号
.venv/bin/tlmc task rebind-account <task_id> --auto
```

---

## 4. 跨机器加密迁移（`export-bundle` / `import-bundle`）

适用于在本机完成浏览器 OAuth 登录后，加密打包传到无头服务器导入：

```bash
# 导出为 PBKDF2 + AES-256-GCM 加密的 0600 文件（交互输入口令，或加 --use-master-key / --passphrase-stdin）
.venv/bin/tlmc account export-bundle /tmp/accounts.tlmc-bundle
.venv/bin/tlmc account export-bundle /tmp/codex.tlmc-bundle --accounts codex-plus-1,agy-2

# 在目标机器导入（同名账号默认跳过/报错，加 --overwrite 覆盖）
.venv/bin/tlmc account import-bundle /tmp/accounts.tlmc-bundle --overwrite
```

---

## 5. `config.json` 多 Provider 与调度策略配置

在 `config.json` 中可配置每个角色的主选 CLI、按顺序降级的 `fallbacks` 链，以及选号策略（`selection_policy`）：

- `priority_then_headroom`（默认）：优先按账号 `priority` 升序，再按剩余额度余量降序。
- `most_headroom`：优先选远端剩余额度最充裕的账号（均衡消耗）。
- `least_loaded`：优先选当前活跃并发租约最少的账号。

示例片段：

```json
{
  "prover": {
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
    "selection_policy": "priority_then_headroom",
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "reviewer": {
    "cli": "agy",
    "model": "gemini-4-carbon-high",
    "selection_policy": "most_headroom",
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
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "quota_cache_seconds": 120,
    "lease_ttl_seconds": 180,
    "rate_limit_cooldown_seconds": 600
  }
}
```

---

## 6. 后台服务与常见排障

- **后台守护进程**：`tlmc:account-manager` 由 `deploy/supervisord.conf` 托管，每 5 分钟自动：
  1. 恢复已到期的 `cooldown` 账号；
  2. 提前刷新即将过期的 OAuth/refresh token（并回写沙箱内 CLI 自行轮换的新 refresh token）；
  3. 预热各账号远端额度快照写入 `tlmc.quota_snapshots`；
  4. 遇到 `invalid_grant` / 401 撤销时自动标记 `needs_reauth` 隔离该账号。
- **查看服务状态与日志**：
  ```bash
  supervisorctl -c deploy/supervisord.conf status
  tail -n 50 var/logs/account-manager.log
  ```
- **账号变成 `needs_reauth` 怎么办**：重新执行一次同名 `tlmc account login <provider> --name <原名称>` 即可覆盖更新凭据并自动恢复为 `active`。
- **绝对禁止**：永远不要调用 Z.ai 的 `POST /api/v1/coding-plan/reset/status`（会消耗重置次数）。
