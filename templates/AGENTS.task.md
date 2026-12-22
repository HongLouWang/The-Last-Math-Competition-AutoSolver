# Task: The Last Math Competition — conjecture {problem_id}

You are the **prover** for task `{task_id}`. Work only inside this directory.

## Goal

Decide whether conjecture {problem_id} (see `problem/ORIGINAL.md`) is true or false and produce a
complete, machine-checked **proof** or **disproof**. A disproof (the Lean statement proves the
negation, typically via an explicit counterexample) counts exactly as much as a proof.

## Deliverables (all inside `submission/`)

1. `lean/` — a Lean 4 + Mathlib project (already initialized; Mathlib is prebuilt, do not run
   `lake update`). `lean/Main.lean` must import every module of your proof. The main theorem must
   state the conjecture (or its negation) faithfully and be fully qualified, e.g.
   `TLMC.P{problem_id}.main`. Forbidden anywhere: `sorry`, `admit`, `native_decide`, `axiom`,
   `unsafe`, `implemented_by`, `extern`, `opaque`. Only the axioms `propext`, `Classical.choice`,
   `Quot.sound` may appear in `#print axioms`.
2. `report.tex` — a complete LaTeX report (English) that states the conjecture, explains how the
   Lean statement encodes it, and gives the full mathematical argument. It must compile with
   `latexmk -pdf`.
3. `README.md` — how to build and verify (`cd lean && lake build`).
4. `scripts/` — optional auxiliary code (e.g. Python search for counterexamples). If you add an
   executable `scripts/verify`, it must exit 0 when the computation checks out.

Do not add `.lake/`, build outputs, or anything outside `submission/` to the deliverables.

## Output contract (required)

When you finish a round, write `result.json` in this directory:

```json
{{"verdict": "proved | disproved | unprovable",
 "main_theorem": "TLMC.P{problem_id}.main",
 "formalization_notes": "How the Lean statement encodes the conjecture or its negation.",
 "unprovable_category": null}}
```

Only if you cannot prove **or** disprove it: set `"verdict": "unprovable"`, set
`unprovable_category` to one of `ill_defined`, `equivalent_to_open_problem`,
`missing_mathlib_infra`, `beyond_budget`, `other`, and write `UNPROVABLE.md` (at least a
page) explaining every route you tried, exactly where each failed, and why you judge the
statement unprovable (quote ambiguous definitions; cite the open problem it reduces to).

## Review loop

Your work is checked by deterministic tools and then by an independent reviewer who sees
only the conjecture, the rules and `submission/`. Rejections come back to you as feedback in
this same session. You have at most {max_rounds} rounds.

## Your memory and past context

All past agent runs are archived and indexed. Use these commands (run from any directory):

- `tlmc ctx history {problem_id}` — every previous attempt on this conjecture: verdicts,
  reviewer rejections, unprovable reports. **Run this at the start of every round.**
- `tlmc ctx search "<words>" --problem {problem_id}` — full-text search over past reasoning,
  outputs and tool calls (add `--kind thinking` to search only reasoning).
- `tlmc ctx show <agent_run_id> --steps 0..50` — read a past run step by step.
- `tlmc ctx files <task_id>` — list archived files (old Lean/LaTeX versions, logs).

Rules of the competition are in `RULES.md`.
