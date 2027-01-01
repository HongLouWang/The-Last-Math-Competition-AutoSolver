---
title: "Security Boundaries & Threat Model"
outline: deep
---

# Security Boundaries & Threat Model

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/isolation.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py)
- [`core/src/tlmc/accounts/crypto.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/crypto.py)

</details>

The TLMC AutoSolver architecture is designed around a multi-layered security model to protect against prompt injection, unauthorized access, and accidental leakage of sensitive credentials. The system enforces strict isolation between the **Prover** (the agent writing the proof) and the **Reviewer** (the agent auditing the proof) to ensure the integrity of the mathematical verification process.

## 1. Multi-Layered Isolation Architecture

The system implements security boundaries at the filesystem, network, and identity levels. These boundaries prevent agents from accessing host secrets or interfering with other tasks.

### 1.1 Filesystem Isolation
Each task is confined to a specific workspace directory. The `create_task_workspace` function initializes a directory structure that explicitly separates the problem statement, the agent's scratchpad, and the final submission artifacts.

```mermaid
graph TD
    Root["var/runs/"]
    ProblemID[Problem ID]
    TaskID[Task ID]
    Sub["submission/"]
    Lean["lean/"]
    Scripts["scripts/"]
    Logs[".tlmc/logs/"]

    Root --> ProblemID
    ProblemID --> TaskID
    TaskID --> Sub
    TaskID --> Logs
    Sub --> Lean
    Sub --> Scripts
    Sub --> Report[report.tex]
```

Sources: [core/src/tlmc/workspace.py:100-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L110), [core/templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25)

### 1.2 Prover vs. Reviewer Sandbox
A critical security boundary exists between the Prover and the Reviewer. The Reviewer operates in an independent sandbox where all Prover-specific metadata (session transcripts, `result.json`, and internal context) is stripped. This prevents "collusion" or the Reviewer being influenced by the Prover's internal logic.

| Boundary Type | Prover Environment | Reviewer Environment |
| :--- | :--- | :--- |
| **Data Access** | Original statement, Rules, History | Original statement, Rules, `submission/` only |
| **Metadata** | Full session memory, `tlmc ctx` | Redacted (No transcripts, no `result.json`) |
| **Model Provider** | Configurable (e.g., `ds-1`) | Defaults to `distinct_provider` |

Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [core/templates/AGENTS.review.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L10)

## 2. Credential Management & Secret Protection

The system follows a strict policy of never committing secrets to version control. Credentials for AI providers and GitHub are managed through encrypted storage and environment variables.

### 2.1 Encryption and Storage
- **Database Encryption:** Credentials stored in PostgreSQL (inference and GitHub accounts) are encrypted using **AES-256-GCM**.
- **Local Secrets:** Infrastructure secrets live in `SK/sk.json` with `0600` permissions (owner read/write only) and are explicitly git-ignored.
- **Precedence:** Environment variables (e.g., `TLMC_PG_URL`, `TLMC_ACCOUNT_MASTER_KEY`) always take precedence over configuration files.

Sources: [core/README.md:96-158](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L96-L158), [core/AGENTS.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L25)

### 2.2 Dashboard Access Control
The Web Frontend and Terminal TUI implement an "Access Key Gate." On the first visit, all views are blocked until a successful authentication occurs via `POST /api/auth/login`.

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant B as Backend
    participant K as OS Keyring

    U->>+F: Access Dashboard
    F->>F: Check localStorage(tlmc.session)
    alt No Session
        F-->>U: Show Access Key Gate
        U->>F: Enter Key
        F->>+B: POST /api/auth/login
        B-->>F: Opaque Session Token
        deactivate F
        F->>F: Store in localStorage
    end
    F->>+B: GET /api/v1/* (Bearer Token)
    B-->>F: Authorized Data
    opt Terminal TUI
        F->>K: Store in macOS Keychain/WinVault
    end
```

Sources: [dashboard-frontend/README.md:51-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L51-L77), [terminal/README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## 3. Deterministic Safety Gates

Before any AI-generated content is submitted or even reviewed by an expensive AI reviewer, it must pass a series of deterministic checks. This "Safety Lock" prevents the usage of forbidden Lean commands or LaTeX errors from reaching the submission stage.

### 3.1 Forbidden Lean Axioms
The system runs `#print axioms` on the main theorem. Only the following are permitted:
- `propext`
- `Classical.choice`
- `Quot.sound`

**Forbidden keywords** that trigger immediate local rejection:
`sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`.

Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [core/templates/AGENTS.review.md:12-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L12-L20)

### 3.2 Submission Manual Gate
Even after passing AI review, a task enters the `READY_TO_SUBMIT` state. It requires a manual operator command (`tlmc submit <task_id>`) to actually push the PR upstream. This acts as the final human-in-the-loop safety boundary.

Sources: [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179), [core/src/tlmc/workspace.py:38-96](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L38-L96)

## 4. MCP and API Security

The Dashboard Server exposes a Model Context Protocol (MCP) server that allows AI agents to interact with the system.

- **Audit Logging:** Every write operation performed via MCP is recorded in an `AuditLog`.
- **Secret Redaction:** The server never echoes plaintext secrets in read/tool outputs and recursively redacts sensitive write-tool input fields before recording `AuditLog` entries.
- **Tool Validation:** 77 tools are exposed with strict JSON Schema validation to prevent malformed requests from compromising the backend.

Sources: [dashboard-server/README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103), [dashboard-frontend/README.md:71-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L88)

## 5. Summary of Threat Mitigations

| Threat | Mitigation Strategy |
| :--- | :--- |
| **Prompt Injection** | Deterministic axiom checks; isolated reviewer sandbox; manual submission gate. |
| **Credential Theft** | AES-256-GCM encryption; OS Keyring integration; `0600` file permissions. |
| **Resource Exhaustion** | 6-rate USD pricing editor; quota floors; budget limits per account. |
| **Data Leakage** | Recursive secret redaction in logs; `var/` directory isolation. |

Sources: [core/README.md:49-117](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L117), [dashboard-frontend/README.md:71-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L88), [core/AGENTS.md:1-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L46)

---

## Related Chapters

- [Infrastructure & Docker Deployment](./12-infrastructure-deployment.md)
