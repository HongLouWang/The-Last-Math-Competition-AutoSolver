# Triage batch — The Last Math Competition

Each file in `problems/` is one conjecture (`<id>.md`). Do **not** try to solve them; spend a
few minutes per problem to estimate how promising it is to attempt a complete, machine-checked
proof or disproof (Lean 4 + Mathlib) now.

For every problem estimate:

- `well_defined` (bool): the statement is precise enough to formalize faithfully.
- `likely_false` (bool): you suspect a counterexample exists.
- `small_counterexample_hint` (string): a concrete candidate counterexample or search idea, or `""`.
- `est_difficulty`: one of `"easy"`, `"medium"`, `"hard"`, `"very_hard"`.
- `score` (number in [0, 1]): high means well-defined, likely quick to settle, and formalizable
  with existing Mathlib.

Quick computations (for example a small Python search) are allowed. Write the answers to
`triage.json` in this directory as a JSON array with exactly one object per problem:

```json
[{"id": "00000000001", "well_defined": true, "likely_false": false,
  "small_counterexample_hint": "", "est_difficulty": "hard", "score": 0.2}]
```
