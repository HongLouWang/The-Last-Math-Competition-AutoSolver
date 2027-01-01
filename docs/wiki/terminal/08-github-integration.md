---
title: "GitHub Integration & Proofs"
outline: deep
---

# GitHub Integration & Proofs

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/ui/views/github.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/github.py)
- [`src/tlmc_terminal/utils/github_links.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py)

</details>

The GitHub Integration & Proofs system in `tlmc-terminal` provides a robust mechanism for linking local task execution and submission data to remote GitHub artifacts. It manages GitHub Personal Access Tokens (PATs), facilitates fork repository management, and dynamically generates deep links to Lean source files, LaTeX reports, and PDF artifacts hosted on GitHub. This integration ensures that users can seamlessly transition from the terminal interface to the verifiable "proof" artifacts required by the competition.

## Architecture and Data Flow

The system is divided into a backend utility layer for URL generation and a frontend UI layer for account management and link display. The core logic resides in `github_links.py`, which normalizes repository slugs and directory paths to construct valid GitHub URLs.

### URL Generation Logic

The system uses a normalization process to handle various input formats for repositories (URLs, slugs, or SSH paths) and submission directories.

```mermaid
graph TD
    A[Input Data] --> B{Normalize Repo}
    A --> C{Normalize SubDir}
    B --> D[Repo Slug]
    C --> E[Relative Path]
    D --> F[Build Base URL]
    E --> F
    F --> G[GithubProofLinks Object]
    G --> H[Main.lean Link]
    G --> I[Report.pdf Link]
    G --> J[Commit Link]
```

Sources: [src/tlmc_terminal/utils/github_links.py:43-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L43-L90), [tests/test_i18n_and_utils.py:44-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L44-L94)

### Sequence: Generating Proof Links in UI

When a user views a Task or PR, the UI components trigger the link generation flow to populate action buttons.

```mermaid
sequenceDiagram
    participant UI as TaskDetail / PrDetail
    participant Util as github_links.py
    participant App as TlmcTerminalApp

    UI->>+Util: build_github_proof_links(fork, upstream, branch, dir, pid)
    Util->>Util: _normalize_repo()
    Util->>Util: _normalize_sub_dir()
    Util-->>UI: GithubProofLinks | None

    alt Links Exist
        UI->>UI: Mount Buttons (Main.lean, report.pdf)
        UI->>App: open_url(selected_link)
    else No Links
        UI->>UI: Hide Proof Section
    end
```

Sources: [src/tlmc_terminal/ui/views/task_detail.py:248-273](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L248-L273), [src/tlmc_terminal/ui/drawers/pr_detail.py:120-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/drawers/pr_detail.py#L120-L147)

## GitHub Account Management

The `GitHubView` and `GitHubAccountModal` provide the interface for managing a pool of GitHub identities. This pool is used for synchronization and submission tasks.

### Key Components

| Component | Description | Source |
| :--- | :--- | :--- |
| `GitHubView` | A dedicated screen (hotkey `g`) for managing PATs and viewing the upstream repository. | [src/tlmc_terminal/ui/views/github.py:1-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/github.py#L1-L54) |
| `GitHubAccountModal` | A modal dialog for adding/editing accounts, including PAT validation and permission toggles. | [src/tlmc_terminal/ui/modals/github_modal.py:63-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/modals/github_modal.py#L63-L84) |
| `_normalize_repo` | Function to strip URLs and `.git` suffixes to extract `owner/repo` slugs. | [src/tlmc_terminal/utils/github_links.py:24-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L24-L35) |

### Account Configuration Fields

| Field | Type | Description |
| :--- | :--- | :--- |
| `Name` | String | Local identifier for the account. |
| `GitHub ID` | String | The GitHub username. |
| `Fork Repo` | String | The user's fork of the competition repository. |
| `PAT` | String | Personal Access Token (stored securely). |
| `Can Sync` | Boolean | Whether this account can be used to sync upstream changes. |
| `Can Submit` | Boolean | Whether this account is authorized to submit PRs. |

Sources: [src/tlmc_terminal/ui/modals/github_modal.py:141-169](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/modals/github_modal.py#L141-L169), [src/tlmc_terminal/ui/views/github.py:47-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/github.py#L47-L81)

## Proof Link Construction

The `GithubProofLinks` dataclass encapsulates the generated URLs. The system specifically targets three primary artifacts for every submission.

### Artifact Mapping

The base URL is constructed as: `https://github.com/{repo}/blob/{ref}/{sub_dir}`.

| Artifact | Relative Path from Base |
| :--- | :--- |
| **Lean Source** | `/lean/Main.lean` |
| **LaTeX Source** | `/report.tex` |
| **PDF Report** | `/report.pdf` |

Sources: [src/tlmc_terminal/utils/github_links.py:77-91](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L77-L91), [src/tlmc_terminal/utils/github_links.py:12-21](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L12-L21)

### Directory Normalization Logic

The `_normalize_sub_dir` function ensures that local paths (which might include `var/runs/` or absolute paths) are converted to the standard GitHub repository structure. It looks for markers like `solutions/` or `submissions/` to determine the root of the artifact tree. If no directory is provided, it defaults to `submissions/{problem_id}`.

Sources: [src/tlmc_terminal/utils/github_links.py:43-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L43-L60)

## Integration in Task and PR Views

The proof links are integrated into the `TaskDetail` view and the `PrDetailDrawer`.

*   **Task Detail:** Links appear as "pill buttons" in the submission row. If a `commit_sha` is available, a direct "Commit" link is also provided.
*   **PR Detail:** Links are generated using the fork repository configuration and the specific branch/commit data associated with the PR.

Sources: [src/tlmc_terminal/ui/views/task_detail.py:230-254](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L254), [src/tlmc_terminal/ui/drawers/pr_detail.py:228-251](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/drawers/pr_detail.py#L228-L251)

## Summary

The GitHub Integration & Proofs module acts as the bridge between the local solver environment and the remote GitHub-based verification system. By automating the normalization of repository paths and the construction of deep links, it ensures that every task and submission in the `tlmc-terminal` is directly traceable to its corresponding proof artifacts on GitHub.

---

## Related Chapters

- [Problem & Task Management](./06-problem-task-management.md)
