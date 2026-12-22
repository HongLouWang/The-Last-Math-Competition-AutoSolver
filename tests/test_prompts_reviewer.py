import json

import pytest

from tlmc.prompts import prover_feedback_prompt, prover_initial_prompt, prover_resume_prompt, review_prompt
from tlmc.reviewer import parse_verdict

GOOD = {"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"}


def test_prompts_mention_contract_and_rounds():
    p = prover_initial_prompt("00000000001", 30)
    assert "AGENTS.md" in p and "result.json" in p and "30" in p
    f = prover_feedback_prompt(3, 30, "[review]\n{...}")
    assert "round 3 of 30" in f and "[review]" in f
    assert "result.json" in prover_resume_prompt(2)
    assert "PRIOR_REVIEW.json" in review_prompt("00000000001", True)
    assert "PRIOR_REVIEW.json" not in review_prompt("00000000001", False)


def test_parse_verdict_accept_and_reject():
    assert parse_verdict(json.dumps(GOOD)).accepted
    bad = dict(GOOD, issues=[{"severity": "major", "location": "Main.lean", "description": "weak", "fix_hint": "x"}])
    assert not parse_verdict(json.dumps(bad)).accepted
    minor = dict(GOOD, issues=[{"severity": "minor", "location": "report", "description": "typo", "fix_hint": ""}])
    assert parse_verdict("```json\n" + json.dumps(minor) + "\n```").accepted
    assert not parse_verdict(json.dumps(dict(GOOD, semantic_match=False))).accepted
    with pytest.raises(ValueError):
        parse_verdict("not json")
