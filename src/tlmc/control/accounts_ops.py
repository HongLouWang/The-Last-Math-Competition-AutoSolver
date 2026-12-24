"""Non-secret multi-account governance handlers for the Redis control channel."""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.accounts.models import AccountRole, AuthRevokedError
from tlmc.accounts.pool import AccountPool, row_to_record
from tlmc.config import load_settings
from tlmc.control.registry import ControlError, register
from tlmc.db.models import Account, AgentRun, Event, QuotaSnapshot, Round, Submission, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.paths import accounts_dir
from tlmc.quota.base import QuotaReading
from tlmc.wiring import build_account_pool

_SAFE_META_KEYS: tuple[str, ...] = ("github_id", "fork_repo", "auth_mode", "has_zai_api_key")


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccountsListBody(_StrictBody):
    provider: str | None = None
    role: str | None = None
    status: str | None = None


class AccountGetBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    snapshots_limit: int = Field(48, ge=1, le=200)


class AccountNameBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)


class AccountDisableBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    reason: str = Field("manual disable", max_length=500)


class AccountSetLimitsBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    roles: list[AccountRole] | None = None
    priority: int | None = Field(None, ge=0)
    max_concurrent: int | None = Field(None, ge=0)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_request_limit: int | None = Field(None, ge=0)


class AccountRemoveBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    force: bool = False
    purge_sandbox: bool = False


def _iso(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    return val


def _safe_metadata(meta: dict[str, Any] | None) -> dict[str, Any]:
    if not meta:
        return {}
    return {k: meta[k] for k in _SAFE_META_KEYS if k in meta}


def _settings_for(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    try:
        return load_settings()
    except FileNotFoundError:
        return ctx.settings


def _pool_for(ctx: Any) -> AccountPool:
    if not hasattr(ctx, "secrets"):
        ctx = type("_CtxProxy", (), {
            "engine": ctx.engine,
            "settings": ctx.settings,
            "redis_state": ctx.redis_state,
            "secrets": None,
            "settings_fn": getattr(ctx, "settings_fn", None),
        })()
    pool = build_account_pool(ctx)
    if getattr(ctx, "settings_fn", None) is not None and pool._settings_fn is load_settings:
        pool._settings_fn = ctx.settings_fn
    return pool


def _serialize_readings(readings: list[QuotaReading] | None) -> list[dict[str, Any]]:
    return [
        {
            "provider": r.provider,
            "window": r.window,
            "remaining": r.remaining,
            "reset_at": _iso(r.reset_at),
        }
        for r in (readings or [])
    ]


def _serialize_account(
    a: Account,
    pool: AccountPool,
    now: datetime,
    *,
    readings: list[QuotaReading] | None = None,
) -> dict[str, Any]:
    active = pool.leases.active_count(a.id, now.timestamp())
    d_tok, w_tok, d_req = pool.leases.get_usage(
        a.id,
        now,
        hydrate_fn=lambda aid=a.id: pool._hydrate_usage(aid, now),
    )
    return {
        "id": str(a.id),
        "name": a.name,
        "provider": a.provider,
        "subject": a.subject,
        "roles": list(a.roles or []),
        "priority": a.priority,
        "status": a.status,
        "status_reason": a.status_reason,
        "cooldown_until": _iso(a.cooldown_until),
        "consecutive_rate_limits": a.consecutive_rate_limits,
        "max_concurrent": a.max_concurrent,
        "active_leases": active,
        "weekly_min": a.weekly_min,
        "five_hour_min": a.five_hour_min,
        "daily_token_limit": a.daily_token_limit,
        "weekly_token_limit": a.weekly_token_limit,
        "daily_request_limit": a.daily_request_limit,
        "day_tokens": d_tok,
        "week_tokens": w_tok,
        "day_requests": d_req,
        "token_expires_at": _iso(a.token_expires_at),
        "last_refreshed_at": _iso(a.last_refreshed_at),
        "last_quota_at": _iso(a.last_quota_at),
        "last_used_at": _iso(a.last_used_at),
        "created_at": _iso(a.created_at),
        "metadata": _safe_metadata(a.metadata_json),
        "readings": _serialize_readings(readings),
    }


def _probe_readings_safe(pool: AccountPool, a: Account) -> list[QuotaReading]:
    if pool.keyring is None or a.status != "active":
        return []
    rec = row_to_record(a)
    try:
        return pool.get_quota_readings(rec, force=False) or []
    except Exception:  # noqa: BLE001 - isolate probe failures per account
        return []


@register("accounts.list", "read", AccountsListBody)
def handle_accounts_list(ctx: Any, body: AccountsListBody, _actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        rows = list(s.scalars(select(Account).order_by(Account.priority, Account.name)))
        if not rows:
            return {"mode": "single_account", "accounts": []}

        filtered = [
            a
            for a in rows
            if (not body.provider or a.provider == body.provider)
            and (not body.role or body.role in (a.roles or []))
            and (not body.status or a.status == body.status)
        ]
        # Snapshot scalar attributes while session is open; probe readings cleanly.
        items: list[dict[str, Any]] = []
        for a in filtered:
            readings = _probe_readings_safe(pool, a)
            items.append(_serialize_account(a, pool, now, readings=readings))
    return {"mode": "managed", "accounts": items}


@register("accounts.get", "read", AccountGetBody)
def handle_accounts_get(ctx: Any, body: AccountGetBody, _actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name))
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")

        snaps = list(
            s.scalars(
                select(QuotaSnapshot)
                .where(QuotaSnapshot.account_id == a.id)
                .order_by(QuotaSnapshot.id.desc())
                .limit(body.snapshots_limit)
            )
        )
        pinned_task_ids = list(
            s.scalars(
                select(Task.id).where(Task.prover_account_id == a.id, Task.finished_at.is_(None))
            )
        )
        pinned_set = set(pinned_task_ids)
        recent_candidates = list(s.scalars(select(Event).order_by(Event.id.desc()).limit(500)))
        recent_events = [
            {
                "id": e.id,
                "task_id": _iso(e.task_id),
                "problem_id": e.problem_id,
                "type": e.type,
                "payload": e.payload,
                "ts": _iso(e.ts),
            }
            for e in recent_candidates
            if (e.payload or {}).get("account") == a.name
            or (e.task_id is not None and e.task_id in pinned_set)
        ][:50]

        snapshots_out = [
            {
                "id": sn.id,
                "provider": sn.provider,
                "window": sn.window,
                "remaining_fraction": sn.remaining_fraction,
                "reset_at": _iso(sn.reset_at),
                "taken_at": _iso(sn.taken_at),
            }
            for sn in snaps
        ]
        readings = _probe_readings_safe(pool, a)
        acct_out = _serialize_account(a, pool, now, readings=readings)

    return {
        "account": acct_out,
        "snapshots": snapshots_out,
        "pinned_tasks": len(pinned_task_ids),
        "recent_events": recent_events,
    }


@register("accounts.enable", "write", AccountNameBody)
def handle_accounts_enable(ctx: Any, body: AccountNameBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        a.status = "active"
        a.status_reason = None
        a.cooldown_until = None
        a.consecutive_rate_limits = 0
        add_event(s, "ctl_accounts_enable", {"actor": actor, "account": a.name})
        s.flush()
        acct_out = _serialize_account(a, pool, now)
    return {"account": acct_out}


@register("accounts.disable", "write", AccountDisableBody)
def handle_accounts_disable(ctx: Any, body: AccountDisableBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        a.status = "disabled"
        a.status_reason = body.reason
        add_event(s, "ctl_accounts_disable", {"actor": actor, "account": a.name, "reason": body.reason})
        s.flush()
        acct_out = _serialize_account(a, pool, now)
    return {"account": acct_out}


@register("accounts.refresh", "write", AccountNameBody)
def handle_accounts_refresh(ctx: Any, body: AccountNameBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    if pool.keyring is None:
        raise ControlError(409, "no_keyring", "account master keyring is not configured")

    now = utcnow()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name))
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        rec = row_to_record(a)

    adapter = pool.adapters.get(rec.provider)
    if adapter is None:
        raise ControlError(400, "unsupported_provider", f"unsupported provider {rec.provider}")

    home = None
    if rec.provider != "github" and pool.sandboxes is not None:
        home, creds, promoted = pool.sandboxes.prepare(rec, adapter)
        if promoted is not None:
            rec = pool._persist_rotated_creds(rec.id, rec.provider, promoted)
            creds = promoted
    else:
        creds = pool.keyring.decrypt_json(rec.id, rec.provider, rec.encrypted_credentials)

    try:
        out = adapter.refresh_if_needed(rec, home, creds, now=now, force=True)
    except AuthRevokedError as exc:
        pool._mark_needs_reauth(rec.id, str(exc))
        raise ControlError(409, "auth_revoked", str(exc)) from exc

    if out.refreshed:
        rec = pool._persist_rotated_creds(rec.id, rec.provider, out.credentials)

    with session_scope(ctx.engine) as s:
        row = s.get(Account, rec.id)
        if row is not None:
            row.last_refreshed_at = now
            if out.token_expires_at is not None:
                row.token_expires_at = out.token_expires_at
        add_event(s, "ctl_accounts_refresh", {"actor": actor, "account": rec.name, "refreshed": bool(out.refreshed)})

    readings = pool.get_quota_readings(rec, force=True) or []
    with session_scope(ctx.engine) as s:
        row = s.get(Account, rec.id)
        if row is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        acct_out = _serialize_account(row, pool, now, readings=readings)

    return {
        "account": acct_out,
        "refreshed": bool(out.refreshed),
        "readings": acct_out["readings"],
    }


@register("accounts.set_limits", "write", AccountSetLimitsBody)
def handle_accounts_set_limits(ctx: Any, body: AccountSetLimitsBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    fields_set = body.model_fields_set - {"name"}

    if "roles" in fields_set:
        if body.roles is None:
            raise ControlError(422, "invalid_body", "roles cannot be null")
    if "priority" in fields_set and body.priority is None:
        raise ControlError(422, "invalid_body", "priority cannot be null")
    if "max_concurrent" in fields_set and body.max_concurrent is None:
        raise ControlError(422, "invalid_body", "max_concurrent cannot be null")

    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")

        if "roles" in fields_set and body.roles is not None:
            a.roles = list(body.roles)
        if "priority" in fields_set and body.priority is not None:
            a.priority = body.priority
        if "max_concurrent" in fields_set and body.max_concurrent is not None:
            a.max_concurrent = body.max_concurrent

        for nullable_field in (
            "weekly_min",
            "five_hour_min",
            "daily_token_limit",
            "weekly_token_limit",
            "daily_request_limit",
        ):
            if nullable_field in fields_set:
                setattr(a, nullable_field, getattr(body, nullable_field))

        add_event(
            s,
            "ctl_accounts_set_limits",
            {"actor": actor, "account": a.name, "fields": sorted(fields_set)},
        )
        s.flush()
        acct_out = _serialize_account(a, pool, now)
    return {"account": acct_out}


@register("accounts.remove", "write", AccountRemoveBody)
def handle_accounts_remove(ctx: Any, body: AccountRemoveBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")

        pinned = (
            s.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.prover_account_id == a.id, Task.finished_at.is_(None))
            )
            or 0
        )
        if pinned and not body.force:
            raise ControlError(
                409,
                "pinned_tasks",
                f"refusing to remove {body.name}: {pinned} unfinished task(s) are pinned to it",
            )

        for model, attr in (
            (Task, "prover_account_id"),
            (Round, "reviewer_account_id"),
            (AgentRun, "account_id"),
            (QuotaSnapshot, "account_id"),
            (Submission, "account_id"),
        ):
            for row in s.scalars(select(model).where(getattr(model, attr) == a.id)):
                setattr(row, attr, None)

        aid, prov = a.id, a.provider
        s.delete(a)
        add_event(
            s,
            "ctl_accounts_remove",
            {
                "actor": actor,
                "account": body.name,
                "force": body.force,
                "purge_sandbox": body.purge_sandbox,
                "pinned_tasks": int(pinned),
            },
        )

    purged = False
    if body.purge_sandbox and prov != "github":
        sbx_dir = accounts_dir() / prov / str(aid)
        if sbx_dir.exists():
            shutil.rmtree(sbx_dir, ignore_errors=True)
            purged = not sbx_dir.exists()

    return {"removed": body.name, "sandbox_purged": purged}
