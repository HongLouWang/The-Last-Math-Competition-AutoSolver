"""Reviewer verdict schema and parsing (templates/review.schema.json)."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S)


class ReviewIssue(BaseModel):
    severity: Literal["blocker", "major", "minor"]
    location: str
    description: str
    fix_hint: str = ""


class ReviewVerdict(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    compiled: bool
    semantic_match: bool
    format_ok: bool
    issues: list[ReviewIssue] = []
    summary: str = ""

    @property
    def accepted(self) -> bool:
        serious = any(i.severity in ("blocker", "major") for i in self.issues)
        return self.passed and self.compiled and self.semantic_match and self.format_ok and not serious


def parse_verdict(text: str) -> ReviewVerdict:
    candidate = text.strip()
    m = FENCE_RE.search(candidate)
    if m:
        candidate = m.group(1)
    try:
        return ReviewVerdict.model_validate(json.loads(candidate))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid review verdict: {exc}") from exc
