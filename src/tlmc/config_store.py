"""Whitelisted, schema-validated, atomically persisted config.json editor with revision history."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine

from tlmc.agents.spec import agent_capabilities_payload
from tlmc.config import Settings, settings_path
from tlmc.db.models import ConfigRevision
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope

EDITABLE: tuple[str, ...] = (
    "max_parallel",
    "adaptive_concurrency",
    "pause",
    "dry_run",
    "agent_profiles",
    "agent_profiles.",
    "triage.",
    "prover.",
    "reviewer.",
    "review.",
    "quota.weekly_min",
    "quota.five_hour_min",
    "quota.triage.",
    "quota.prover.",
    "quota.reviewer.",
    "quota.cache_seconds",
    "submit.",
    "pr_tracker.",
    "resumer.",
    "rework.",
)

PROTECTED: tuple[str, ...] = (
    "isolation.",
    "github_id",
    "fork_repo",
    "upstream_repo",
    "lean.",
    "quota.glm_",
    "accounts.",
    "control.",
)


class ConfigError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _match(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or (p.endswith(".") and path.startswith(p)) for p in prefixes)


def _set(data: dict[str, Any], dotted: str, value: Any) -> Any:
    cur: Any = data
    *head, last = dotted.split(".")
    for k in head:
        nxt = cur.setdefault(k, {})
        if not isinstance(nxt, dict):
            raise ConfigError("invalid", f"{k} is not an object")
        cur = nxt
    old = cur.get(last)
    cur[last] = value
    return old


def schema() -> dict[str, Any]:
    return {
        "editable": list(EDITABLE),
        "protected": list(PROTECTED),
        "settings_schema": Settings.model_json_schema(),
        "agent_capabilities": agent_capabilities_payload(),
    }


def read(path: Path | None = None) -> dict[str, Any]:
    p = settings_path(path)
    return Settings.model_validate(json.loads(p.read_text(encoding="utf-8"))).model_dump(mode="json")


def apply_patch(
    engine: Engine | None,
    patch: dict[str, Any],
    actor: str,
    confirm: bool = False,
    reason: str = "",
    path: Path | None = None,
) -> dict[str, Any]:
    if not isinstance(patch, dict) or not patch:
        raise ConfigError("invalid", "patch must be a non-empty object")
    for key in patch:
        if _match(key, PROTECTED):
            if not (confirm and reason.strip()):
                raise ConfigError("confirm_required", f"{key} requires confirm=true and a reason")
        elif not _match(key, EDITABLE):
            raise ConfigError("not_editable", f"{key} is not editable")

    p = settings_path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    changed: dict[str, list[Any]] = {}
    for k, v in patch.items():
        old = _set(data, k, v)
        changed[k] = [old, v]

    try:
        Settings.model_validate(data)
    except ValidationError as exc:
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ConfigError("invalid", msg) from exc

    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)

    rev: int | None = None
    if engine is not None:
        with session_scope(engine) as s:
            row = ConfigRevision(actor=actor, diff=changed, snapshot=data)
            s.add(row)
            s.flush()
            rev = row.id
            add_event(s, "ctl_config_patch", {"actor": actor, "keys": sorted(patch), "reason": reason})
    return {"revision": rev, "changed": changed}
