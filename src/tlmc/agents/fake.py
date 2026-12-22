"""Scripted agent runner for tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.db.session import utcnow


def ok_result(agent: str, session_id: str = "sess_fake", text: str = "") -> AgentResult:
    now = utcnow()
    return AgentResult(agent, [agent], 0, session_id, None, None, None, text, now, now)


def fail_result(agent: str, kind: FailureKind, code: str | None = None,
                reset_at: datetime | None = None, session_id: str | None = "sess_fake") -> AgentResult:
    now = utcnow()
    return AgentResult(agent, [agent], 1, session_id, kind, code, reset_at, "", now, now)


class FakeAgentRunner:
    def __init__(self, name: str, steps: list[Callable[[AgentRequest], AgentResult]]):
        self.name = name
        self._steps = list(steps)
        self.requests: list[AgentRequest] = []

    def run(self, req: AgentRequest) -> AgentResult:
        self.requests.append(req)
        if not self._steps:
            raise AssertionError(f"{self.name}: unexpected extra run for role {req.role}")
        return self._steps.pop(0)(req)
