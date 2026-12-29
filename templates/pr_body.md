## Summary

{kind_title} of conjecture `{problem_id}` from The Last Math Competition.

- Verdict: **{verdict}**
- Main theorem (Lean 4): `{main_theorem}`
- Submission directory: `{submission_dir}`

## How to verify

```bash
cd {submission_dir}/lean
lake exe cache get   # optional: download prebuilt Mathlib
lake build
```

Output of `#print axioms {main_theorem}`:

```
{axioms}
```

The LaTeX report is `{submission_dir}/report.tex` (compiled: `report.pdf`).

## Disclosure

This submission was produced autonomously by **TLMC-AutoSolver** (deployed by @{github_id}).
The Lean proof and the report were written by {prover_model} (via the {prover_cli_label}) and
independently reviewed by {reviewer_model} (via the {reviewer_cli_label}) over {rounds} round(s).
Deterministic checks (`lake build`, forbidden-token scan, axiom audit, `latexmk`) passed before
submission.
