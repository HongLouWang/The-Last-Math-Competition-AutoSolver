---
title: "Deterministic Verification Gate"
outline: deep
---

# Deterministic Verification Gate

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/checker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py)
- [`src/tlmc/lean_template.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py)

</details>

The **Deterministic Verification Gate** is a critical automated stage in the `tlmc` pipeline that validates the technical integrity of a submission before it is passed to an independent AI reviewer. Its primary purpose is to ensure that the candidate proof or disproof meets all formal requirements—such as successful compilation and absence of forbidden Lean axioms—thereby preventing the waste of expensive human or AI reviewer quotas on broken or non-compliant submissions.

The gate acts as a "hard" filter between the Prover stage and the Reviewer stage. If a submission fails any deterministic check, the task is immediately sent back to the Prover for a new round with specific feedback, bypassing the isolated review sandbox entirely.

Sources: [README.md:32-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L32-L45), [README.zh-CN.md:20-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L20-L35), [src/tlmc/worker.py:485-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L485-L492)

## Architecture and Workflow

The verification gate is integrated into the `Worker` state machine. Once the Prover completes its work and generates a `result.json`, the Worker transitions to the `CHECKING` state.

### Verification Flow

The following diagram illustrates the logic flow when a task enters the deterministic checker:

```mermaid
graph TD
    A["Task: Prover Finished"] --> B["1. forbidden_tokens"]
    B --> C["2. lake_build (Redis sem:lake)"]
    C --> D["3. axioms (#print axioms)"]
    D --> E["4. latex (latexmk -pdf)"]
    E --> F["5. layout (files & 20MB/60MB caps)"]
    F --> G["6. scripts (optional scripts/verify)"]
    G --> H{"All 6 CheckItems ok?"}
    H -- No --> I["Send Aggregated Feedback -> PROVING (Round N+1)"]
    H -- Yes --> J["Move to REVIEWING"]
```

Sources: [src/tlmc/worker.py:485-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L485-L492), [src/tlmc/demo.py:186-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L186-L200), [README.md:40-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L48)

## Key Validation Components

The gate performs several distinct checks to ensure the submission is "review-ready."

### 1. Forbidden Token Scanning
The checker scans the Lean source code for forbidden keywords and tactics that would trivialize a proof or bypass the kernel's logic. Prohibited tokens include:
- `sorry` and `admit` (incomplete proofs)
- `native_decide` (unverified computation)
- `axiom` (unauthorized assumptions)
- `unsafe`, `implemented_by`, `extern`, `opaque` (non-constructive or external code)

Sources: [templates/AGENTS.task.md:16-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L16-L20), [templates/AGENTS.review.md:12-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L12-L16), [src/tlmc/demo.py:189-191](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L189-L191)

### 2. Lean Toolchain Verification
The system executes `lake build` within the `submission/lean` directory. It verifies:
- **Compilation:** The project must build without errors.
- **Axiom Validation:** It runs `#print axioms` on the main theorem. Only `propext`, `Classical.choice`, and `Quot.sound` are permitted.

Sources: [templates/AGENTS.review.md:11-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L11-L16), [src/tlmc/demo.py:196-198](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L196-L198)

### 3. LaTeX Compilation (`latex`)
The gate compiles the mathematical report deterministically (author/prose quality is audited later by the AI Reviewer):
- **Compilation:** `report.tex` must compile cleanly via `latexmk -pdf -interaction=nonstopmode -halt-on-error report.tex` (followed by `latexmk -c` cleanup).
- **Presence:** The resulting `submission/report.pdf` must exist.

Sources: [templates/AGENTS.review.md:19-21](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L19-L21), [src/tlmc/workspace.py:85-89](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L85-L89), [src/tlmc/demo.py:195-199](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L195-L199)

### 4. Layout & Size Caps (`layout`) and Verification Script (`scripts`)
- **`layout` (`check_layout`):** Verifies presence of `report.tex`, `report.pdf`, `README.md`, `lean/lean-toolchain`, `lean/Main.lean`, and `lean/lakefile.toml` (or `lakefile.lean`), and enforces size limits of `<= 20 MB` per file and `<= 60 MB` total (excluding `.lake`).
- **`scripts`:** If `submission/scripts/verify` exists and is executable, runs it (`timeout_s=1800`) and requires exit code `0`.

Sources: [templates/AGENTS.task.md:13-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L13-L25), [src/tlmc/demo.py:199-201](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L199-L201)

## Data Structures

The verification results are encapsulated in a `CheckResult` object, which is then persisted in the database to provide feedback to the Prover.

| Field | Type | Description |
| :--- | :--- | :--- |
| `ok` | boolean | Overall status; true only if all items pass. |
| `items` | List[CheckItem] | Individual check results (e.g., `lake_build`, `axioms`). |
| `feedback` | string | Aggregated error messages for the Prover. |

Sources: [src/tlmc/demo.py:187-202](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L187-L202), [src/tlmc/worker.py:487-489](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L487-L489)

## Integration with Worker State Machine

The `Worker._check` method manages the transition logic. If `result.ok` is false, the worker calls `_send_back`, which increments the round counter and provides the `result.feedback()` to the Prover's next prompt.

```python
def _check(self, task: Task) -> None:
    ws = Path(task.workspace_path)
    result = self.deps.checker(ws, read_result(ws).main_theorem)
    with session_scope(self.deps.engine) as s:
        self._round(s, task).check_result = result.to_dict()
    if result.ok:
        self._move(S.REVIEWING)
    else:
        self._send_back(task, "check", result.feedback())
```

Sources: [src/tlmc/worker.py:485-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L485-L492)

## Summary

The Deterministic Verification Gate serves as the project's primary defense against low-quality or non-compliant AI outputs. By enforcing strict Lean compilation rules, axiom whitelisting, and LaTeX formatting before any review occurs, it ensures that the "Isolated Reviewer" only evaluates submissions that are technically sound and mathematically formal.

---

## Related Chapters

- [Worker State Machine](./03-worker-state-machine.md)
