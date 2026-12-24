"""System daemon heartbeats, Redis watermarks, and sync_runs control queries."""

from __future__ import annotations

import http.client
import os
import socket
import xmlrpc.client
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.config import load_settings
from tlmc.control.registry import register
from tlmc.db.models import SyncRun
from tlmc.db.session import session_scope

DAEMONS: tuple[tuple[str, str | None], ...] = (
    ("account-manager", "account_manager"),
    ("scheduler", "scheduler"),
    ("resumer", None),
    ("pr-tracker", None),
    ("pr-rework", "pr-rework"),
    ("control", "ctl:lock"),
    ("archiver", None),
)


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyBody(_StrictBody):
    pass


class SyncRunsListBody(_StrictBody):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 1.5):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


class _UnixTransport(xmlrpc.client.Transport):
    def __init__(self, socket_path: str):
        super().__init__()
        self.socket_path = socket_path

    def make_connection(self, host: Any) -> _UnixHTTPConnection:
        return _UnixHTTPConnection(self.socket_path)


def _probe_supervisor(sock_path: str = "/tmp/tlmc-supervisor.sock") -> tuple[bool, dict[str, dict[str, Any]]]:
    """Probe supervisord over its Unix XML-RPC socket, degrading gracefully if absent or unreachable."""
    if not os.path.exists(sock_path):
        return False, {}
    try:
        proxy = xmlrpc.client.ServerProxy("http://localhost/RPC2", transport=_UnixTransport(sock_path))
        infos = proxy.supervisor.getAllProcessInfo()
        out = {
            str(item.get("name")): {
                "statename": item.get("statename"),
                "pid": item.get("pid"),
                "description": item.get("description"),
            }
            for item in infos
            if isinstance(item, dict) and item.get("name")
        }
        return True, out
    except Exception:  # noqa: BLE001 - graceful fallback when supervisor sock is unreachable
        return False, {}


def _iso(val: Any) -> Any:
    return val.isoformat() if isinstance(val, datetime) else val


def _settings_for(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    try:
        return load_settings()
    except FileNotFoundError:
        return ctx.settings


@register("system.health", "read", EmptyBody)
def handle_system_health(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    """Return liveness status for all 7 daemons and current Redis watermarks."""
    settings = _settings_for(ctx)
    names = [name for name, _ in DAEMONS]
    hbs = ctx.redis_state.read_service_heartbeats(names)
    sup_ok, sup_info = _probe_supervisor()

    daemons: list[dict[str, Any]] = []
    for name, lock_name in DAEMONS:
        hb = hbs[name]
        sup = sup_info.get(name)
        daemons.append(
            {
                "name": name,
                "alive": bool(hb["alive"]) or (sup is not None and sup.get("statename") == "RUNNING"),
                "heartbeat_ts": hb["ts"],
                "age_seconds": hb["age_seconds"],
                "pid": hb["pid"] or (sup.get("pid") if sup else None),
                "host": hb["host"],
                "lock_held": ctx.redis_state.lock_held(lock_name) if lock_name else None,
                "supervisor_state": sup.get("statename") if sup else None,
            }
        )

    redis_watermarks = ctx.redis_state.watermarks(
        settings.max_parallel, settings.lean.build_semaphore, settings.submit.max_prs_per_hour
    )
    return {
        "supervisor_available": sup_ok,
        "daemons": daemons,
        "redis": redis_watermarks,
    }


@register("sync_runs.list", "read", SyncRunsListBody)
def handle_sync_runs_list(ctx: Any, body: SyncRunsListBody, _actor: str) -> dict[str, Any]:
    """List upstream sync runs in reverse chronological order."""
    with session_scope(ctx.engine) as s:
        total = s.scalar(select(func.count()).select_from(SyncRun)) or 0
        rows = list(s.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(body.limit).offset(body.offset)))
        items = [
            {
                "id": r.id,
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
                "upstream_sha": r.upstream_sha,
                "new_problems": r.new_problems,
                "newly_solved": r.newly_solved,
                "statement_changed": r.statement_changed,
                "foreign_pr_problems": r.foreign_pr_problems,
                "error": r.error,
            }
            for r in rows
        ]
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}
