"""Agent runner protocol shared by ZCode, agy and the fake runner."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from tlmc.isolation import IsolationSpec


class FailureKind(StrEnum):
    quota = "quota"
    rate_limit = "rate_limit"
    timeout = "timeout"
    interrupted = "interrupted"
    crash = "crash"


@dataclass
class AgentRequest:
    role: str
    prompt: str
    cwd: Path
    timeout_s: float
    resume_session: str | None = None
    cancel: threading.Event | None = None
    log_dir: Path | None = None
    env_overrides: dict[str, str] | None = None
    isolation: IsolationSpec | None = None


@dataclass
class AgentResult:
    agent: str
    command: list[str]
    exit_code: int
    session_id: str | None
    failure: FailureKind | None
    failure_code: str | None
    reset_at: datetime | None
    output_text: str
    started_at: datetime
    ended_at: datetime
    input_tokens: int | None = None
    output_tokens: int | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None


class AgentRunner(Protocol):
    name: str

    def run(self, req: AgentRequest) -> AgentResult: ...
