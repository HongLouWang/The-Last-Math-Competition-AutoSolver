"""Prompts sent to the prover and the reviewer. Detailed rules live in the AGENTS.md templates."""


def prover_initial_prompt(problem_id: str, max_rounds: int, *, isolated: bool = False) -> str:
    history_step = (
        "First read `problem/HISTORY.md` (if present) to learn from earlier attempts. "
        if isolated
        else f"First run `tlmc ctx history {problem_id}` to learn from earlier attempts. "
    )
    return (
        f"Read AGENTS.md in the current directory and follow it exactly. Your task is conjecture {problem_id} "
        f"(problem/ORIGINAL.md). {history_step}"
        "Decide whether the conjecture is true or false, then produce the Lean 4 project, report.tex and README.md "
        "in submission/, and finally write result.json as specified. Prefer an explicit counterexample when the "
        f"statement is false. This is round 1 of {max_rounds}. Work autonomously; nobody will answer questions."
    )


def prover_feedback_prompt(round_n: int, max_rounds: int, feedback: str) -> str:
    return (
        f"Your previous submission was rejected. This is round {round_n} of {max_rounds}. "
        "Fix every issue below (or change direction if the reviewer shows the verdict is wrong), keep AGENTS.md "
        "requirements, and rewrite result.json when done.\n\n--- FEEDBACK ---\n" + feedback
    )


def prover_resume_prompt(round_n: int) -> str:
    return (
        f"You were interrupted (quota, pause or crash) during round {round_n}. Inspect the current state of "
        "submission/ and continue where you stopped. Follow AGENTS.md and write result.json when done."
    )


def prover_rework_prompt(max_rounds: int, context: str) -> str:
    return (
        "A previous submission for this conjecture was rejected upstream. Read problem/REWORK.md for the reviewer's "
        "reasons and start from the previous files already placed in submission/. Fix every issue (or change "
        f"direction if the rejection shows the verdict is wrong). This is round 1 of {max_rounds}. Follow AGENTS.md "
        "and write result.json when done.\n\n--- REJECTION ---\n" + context
    )


def review_prompt(problem_id: str, has_prior: bool) -> str:
    prior = (" PRIOR_REVIEW.json contains your previous verdict; check each listed issue, but review everything "
             "again.") if has_prior else ""
    return (
        f"Read AGENTS.md in the current directory and perform an independent review of the submission for "
        f"conjecture {problem_id}. Build the Lean project, check axioms, compile the report, and verify that the "
        f"main theorem states exactly the conjecture or its negation.{prior} Return only the JSON verdict."
    )
