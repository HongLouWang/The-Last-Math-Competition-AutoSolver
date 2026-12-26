# 解耦 CodingAgent 与 Account 及原生思考力度（Thinking Effort）—— 设计规范

[English](./2026-12-26-decouple-coding-agent-and-account-design.md)

> **已被取代：** 本过渡性规范已被
> [2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md)
> 取代（后者将 `agent_profiles` 与角色路由从 `config.json` 迁入 PostgreSQL，并拆分了 `tlmc.providers` 与 `tlmc.github_accounts`）。

- **日期：** 2026-12-26
- **状态：** 已被取代（历史参考）
- **范围：** 全栈覆盖 `The-Last-Math-Competition-AutoSolver`、`The-Last-Math-Competition-AutoSolver-Dashboard-Server`、`The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` 以及 `The-Last-Math-Competition-AutoSolver-Terminal`。

---

## 1. 目标与不变量

1. **将 `CodingAgent`（CLI 执行框架）与 `Account`（上游提供方凭证）解耦：**
   - **6 个 CodingAgent：** `zcode`、`opencode`、`mcode`、`agy`、`claudecode`、`codex`。
   - **9 个 AccountProvider：**
     - **专有纯订阅制（严格 1:1 锁定）：**
       - `agy` -> 仅限 `agy` CLI（Google OAuth `agy login --no-browser`）。
       - `claude_sub` -> 仅限 `claudecode` CLI（`claude auth login` OAuth 或 `claude setup-token` 的 `CLAUDE_CODE_OAUTH_TOKEN`；严禁使用 `ANTHROPIC_API_KEY` 与第三方网关，并在子进程环境变量中予以剥离）。
       - `codex_sub` -> 仅限 `codex` CLI（`codex login --device-auth` ChatGPT OAuth；严禁使用 `OPENAI_API_KEY` / `--with-api-key`，并在子进程环境变量中予以剥离）。
     - **官方套餐提供方（按凭证类型跨 CLI 共享）：**
       - `zai`（Z.ai / BigModel GLM）：纯 OAuth（`zcode login`）仅支持 `zcode`；API Key 模式（`api_key` + `region: global|cn` 或 `base_url`）可在 `zcode`、`opencode`、`mcode` 之间共享。
       - `minimax`（MiniMax）：纯 OAuth（`mcode login`）仅支持 `mcode`；API Key 模式（`api_key` + `region: global|cn` 或 `base_url`）可在 `mcode`、`zcode`、`opencode` 之间共享。
     - **开放协议 API 提供方（可在 `zcode`、`opencode`、`mcode` 间 100% 共享）：**
       - `openai_compat`（`base_url`、`api_key`、`wire_api: chat_completions|responses`、可选 `models` 白名单）。
       - `anthropic_compat`（`base_url`、`api_key`、可选 `models` 白名单）。
       - `gemini_api`（`api_key`、可选 `base_url`、可选 `models` 白名单）。
     - **Git 托管：** `github`（`sync`、`submit`）。
2. **在 `config.json` 中命名 `agent_profiles`：**
   - 多个角色（`triage`、`prover`、`reviewer`）及回退条目可引用使用**同一个** `CodingAgent` 但具有不同 `model`、`account_provider`、`thinking_effort` 以及可选 `accounts` 白名单的不同配置档（profile）。
   - 向后兼容：角色上原有的内联字段 `cli`、`model`、`reasoning_level`、`effort` 仍被接受，并自动解析为 `ResolvedAgentSpec`。
3. **统一的 `thinking_effort`，带严格的各 CLI 原生枚举与禁用保护：**
   - `agy`：`none | low | medium | high | xhigh | max`
   - `claudecode`：`low | medium | high | xhigh | max`
   - `codex`：`none | minimal | low | medium | high | xhigh`
   - `zcode`：`none | minimal | low | medium | high | xhigh | max | ultra_high`
   - `mcode`：`off | minimal | low | medium | high | xhigh | max`
   - `opencode`：`none | minimal | low | medium | high | xhigh | max`
   - `disable_thinking_effort: bool` 显式将 `thinking_effort` 锁定为 `null`（且以 `-(none|low|medium|high|xhigh|max)` 结尾的 `agy` 模型在 `thinking_effort` 非空时会自动被拒绝，并在 Web UI / TUI 中锁定）。
4. **无竞态的按次调用 `0600` 覆盖层与零密钥泄漏：**
   - 持久化沙箱按 `(provider, account_id, coding_agent)` 隔离（对现有会话透明复用旧版单层路径 `var/accounts/<legacy>/<id>/home/`）。
   - 每次运行的模型、`thinking_effort` 与开放 API 凭证会物化为 `log_dir` 中的临时 `0600` 文件（`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`、`mcode --config`、`opencode` 的 `XDG_CONFIG_HOME`），并在归档前的 `finally:` 中删除，绝不通过 `argv` 传递。
5. **审查器独立性（`review.require_distinct_provider`）：**
   - 基于底层的 **AccountProvider**（`account.provider`）进行判定，从而允许 Prover 与 Reviewer 在使用不同模型提供方时共享同一个开放 CodingAgent CLI（例如 `zcode` 或 `opencode`）。
6. **平滑的 Alembic `0005` 迁移与旧版 AES-GCM AAD 兼容：**
   - 将 `provider` 列扩展为 `VARCHAR(32)`，`model` 列扩展为 `VARCHAR(128)`。
   - 在 `tasks`、`rounds` 与 `agent_runs` 表新增 `agent_profile`、`coding_agent`、`thinking_effort`、`account_provider`、`model` 审计列。
   - 迁移旧版 `accounts.provider`（`zcode->zai`、`mcode->minimax`、`codex->codex_sub`、`claudecode->claude_sub`），禁用旧版 `codex`/`claudecode` 的 `apikey` 记录，并在 `MasterKeyRing.decrypt_json` 中增加旧版 provider 的 AAD 兜底解密逻辑。
