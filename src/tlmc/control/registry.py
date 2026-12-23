"""Action registry and error types for the Redis control channel."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel


class ControlError(Exception):
    """Domain error whose status, code and detail are safe to return to the caller."""

    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Action:
    name: str
    kind: Literal["read", "write"]
    model: type[BaseModel]
    handler: Callable[[Any, Any, str], dict[str, Any]]


ACTIONS: dict[str, Action] = {}


def register(
    name: str,
    kind: Literal["read", "write"],
    model: type[BaseModel],
) -> Callable[[Callable[[Any, Any, str], dict[str, Any]]], Callable[[Any, Any, str], dict[str, Any]]]:
    def _decorator(fn: Callable[[Any, Any, str], dict[str, Any]]) -> Callable[[Any, Any, str], dict[str, Any]]:
        ACTIONS[name] = Action(name=name, kind=kind, model=model, handler=fn)
        return fn

    return _decorator
