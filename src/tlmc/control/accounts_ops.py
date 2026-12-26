"""Non-secret inference multi-account governance and onboarding handlers for the Redis control channel."""

from __future__ import annotations

import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select

from tlmc.accounts.adapters import resolve_adapter
from tlmc.accounts.connection_test import probe_api_connection
from tlmc.accounts.crypto import MasterKeyRing, ensure_master_key
from tlmc.accounts.login_sessions import (
    LoginSessionManager,
    LoginSessionNotFoundError,
    LoginSessionStateError,
    TooManyLoginSessionsError,
)
from tlmc.accounts.models import (
    AccountRecord,
    AuthMethod,
    AuthRevokedError,
    BundleAccountEntry,
)
from tlmc.accounts.onboarding import (
    build_direct_credentials,
    discover_ambient_entries,
    extract_sandbox_login_credentials,
    upsert_account_entry,
)
from tlmc.accounts.pool import AccountPool, row_to_record
from tlmc.accounts.sandbox import SandboxManager
from tlmc.config import load_secrets, load_settings, secrets_path
from tlmc.control.registry import ControlError, register
from tlmc.db.models import (
    Account,
    AgentRun,
    Event,
    ProfileAccount,
    Provider,
    QuotaSnapshot,
    Round,
    Task,
)
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.github_pool import GitHubAccountPool
from tlmc.paths import accounts_dir
from tlmc.quota.base import QuotaReading
from tlmc.routing.cache import ProviderSnapshot, RoutingSnapshotCache
from tlmc.wiring import build_keyring

_SAFE_META_KEYS: tuple[str, ...] = (
    "has_monitor_api_key",
    "has_zai_api_key",
    "region",
    "base_url_override",
    "ambient_home",
)
_ACCOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_RESERVED_ACCOUNT_NAMES = frozenset({"import-ambient", "refresh-all", "login", "test-connection"})
_LOGIN_SUPPORTED_PROVIDERS = frozenset({"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"})
_LOGIN_MGR_LOCK = threading.Lock()


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyAccountsBody(_StrictBody):
    pass


class AccountsListBody(_StrictBody):
    provider_id: str | None = None
    status: str | None = None


class AccountGetBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    snapshots_limit: int = Field(48, ge=1, le=200)


class AccountNameBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)


class AccountDisableBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    reason: str = Field("manual disable", max_length=500)


class AccountCreateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    provider_id: str = Field(..., min_length=1, max_length=64)
    auth_method: AuthMethod | None = None
    api_key: str | None = Field(None, max_length=4096)
    coding_plan_key: str | None = Field(None, max_length=4096)
    monitor_api_key: str | None = Field(None, max_length=4096)
    oauth_token: str | None = Field(None, max_length=4096)
    region: Literal["cn", "global"] | None = None
    priority: int = Field(100, ge=0)
    max_concurrent: int = Field(2, ge=1)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_budget_usd: float | None = Field(None, ge=0.0)
    weekly_budget_usd: float | None = Field(None, ge=0.0)
    daily_request_limit: int | None = Field(None, ge=0)
    overwrite: bool = False


class AccountUpdateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    priority: int | None = Field(None, ge=0)
    max_concurrent: int | None = Field(None, ge=1)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_budget_usd: float | None = Field(None, ge=0.0)
    weekly_budget_usd: float | None = Field(None, ge=0.0)
    daily_request_limit: int | None = Field(None, ge=0)
    region: Literal["cn", "global"] | None = None
    api_key: str | None = Field(None, max_length=4096)
    coding_plan_key: str | None = Field(None, max_length=4096)
    monitor_api_key: str | None = Field(None, max_length=4096)


class AccountTestConnectionBody(_StrictBody):
    name: str | None = Field(None, min_length=1, max_length=64)
    provider_id: str | None = Field(None, min_length=1, max_length=64)
    api_key: str | None = Field(None, min_length=1, max_length=4096)
    coding_plan_key: str | None = Field(None, min_length=1, max_length=4096)
    region: Literal["cn", "global"] | None = None


class AccountRemoveBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    force: bool = False
    purge_sandbox: bool = False


class AccountsImportAmbientBody(_StrictBody):
    prefix: str = Field("ambient", min_length=1, max_length=32)
    overwrite: bool = True


class AccountLoginStartBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    provider_id: str = Field(..., min_length=1, max_length=64)
    priority: int = Field(100, ge=0)
    max_concurrent: int = Field(2, ge=1)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_request_limit: int | None = Field(None, ge=0)
    overwrite: bool = True
    monitor_api_key: str | None = Field(None, max_length=4096)
    region: Literal["cn", "global"] | None = None
    target: str | None = Field(None, max_length=64)


class AccountLoginSessionBody(_StrictBody):
    session_id: str = Field(..., min_length=8, max_length=64)


class AccountLoginInputBody(_StrictBody):
    session_id: str = Field(..., min_length=8, max_length=64)
    text: str = Field(..., min_length=1, max_length=4096)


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


def _validate_account_name(name: str) -> None:
    if not _ACCOUNT_NAME_RE.match(name) or name in _RESERVED_ACCOUNT_NAMES:
        raise ControlError(422, "invalid_body", f"invalid account name: {name!r}")


def _settings_fn(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        return lambda: settings
    return load_settings


def _routing_cache(ctx: Any) -> RoutingSnapshotCache:
    cache = getattr(ctx, "routing_cache", None)
    if cache is not None:
        return cache
    return RoutingSnapshotCache(ctx.engine, getattr(ctx, "redis_state", None))


def _sandboxes_dir(ctx: Any) -> Path:
    return Path(getattr(ctx, "sandboxes_dir", None) or accounts_dir())


def _pool_for(ctx: Any) -> AccountPool:
    return AccountPool(
        engine=ctx.engine,
        settings_fn=_settings_fn(ctx),
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        sandboxes_dir=_sandboxes_dir(ctx),
        routing_cache=_routing_cache(ctx),
    )


def _ensure_pool_with_keyring(ctx: Any) -> AccountPool:
    sk_path = Path(getattr(ctx, "secrets_path", None) or secrets_path())
    key_spec = ensure_master_key(sk_path)
    if getattr(ctx, "secrets", None) is not None:
        try:
            ctx.secrets = load_secrets(sk_path)
        except Exception:  # noqa: BLE001
            pass
    pool = _pool_for(ctx)
    if pool.keyring is None:
        ring = MasterKeyRing.from_sources(None, key_spec, None)
        pool.keyring = ring
        pool.sandboxes = SandboxManager(_sandboxes_dir(ctx), ring, pool.leases)
    return pool


def _login_manager_for(ctx: Any) -> LoginSessionManager:
    with _LOGIN_MGR_LOCK:
        mgr = getattr(ctx, "login_sessions", None)
        if mgr is None:
            mgr = LoginSessionManager(_sandboxes_dir(ctx) / ".staging")
            try:
                ctx.login_sessions = mgr
            except Exception:  # noqa: BLE001
                pass
        return mgr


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
    a: Account | AccountRecord,
    pool: AccountPool,
    now: datetime,
    *,
    provider_snap: ProviderSnapshot | None = None,
    readings: list[QuotaReading] | None = None,
) -> dict[str, Any]:
    active = pool.leases.active_count(a.id, now.timestamp())
    d_tok, w_tok, d_req = pool.leases.get_usage(
        a.id,
        now,
        hydrate_fn=lambda aid=a.id: pool._hydrate_usage(aid, now),
    )
    rec = row_to_record(a) if isinstance(a, Account) else a
    if provider_snap is None:
        provider_snap = pool.routing_cache.get().providers.get(rec.provider_id)
    provider_kind = provider_snap.kind if provider_snap is not None else "metered_api"
    compat = pool.compatible_agents_for(rec, provider_snap=provider_snap)
    day_cost_usd, week_cost_usd = pool.hydrate_cost_usd(rec.id, now)
    return {
        "id": str(rec.id),
        "name": rec.name,
        "provider_id": rec.provider_id,
        "provider_kind": provider_kind,
        "auth_method": rec.auth_method,
        "region": rec.region,
        "compatible_agents": compat,
        "subject": rec.subject,
        "priority": rec.priority,
        "status": rec.status,
        "status_reason": rec.status_reason,
        "cooldown_until": _iso(rec.cooldown_until),
        "consecutive_rate_limits": rec.consecutive_rate_limits,
        "max_concurrent": rec.max_concurrent,
        "active_leases": active,
        "weekly_min": rec.weekly_min,
        "five_hour_min": rec.five_hour_min,
        "daily_token_limit": rec.daily_token_limit,
        "weekly_token_limit": rec.weekly_token_limit,
        "daily_budget_usd": rec.daily_budget_usd,
        "weekly_budget_usd": rec.weekly_budget_usd,
        "daily_request_limit": rec.daily_request_limit,
        "day_cost_usd": day_cost_usd,
        "week_cost_usd": week_cost_usd,
        "day_tokens": d_tok,
        "week_tokens": w_tok,
        "day_requests": d_req,
        "token_expires_at": _iso(rec.token_expires_at),
        "last_refreshed_at": _iso(rec.last_refreshed_at),
        "last_quota_at": _iso(rec.last_quota_at),
        "last_used_at": _iso(rec.last_used_at),
        "created_at": _iso(rec.created_at),
        "metadata": _safe_metadata(rec.metadata_json),
        "readings": [] if provider_kind == "metered_api" else _serialize_readings(readings),
    }


def _probe_readings_safe(
    pool: AccountPool,
    rec: AccountRecord,
    provider_snap: ProviderSnapshot | None = None,
) -> list[QuotaReading]:
    if pool.keyring is None or rec.status != "active":
        return []
    try:
        return pool.get_quota_readings(rec, force=False, provider_snap=provider_snap) or []
    except Exception:  # noqa: BLE001 - isolate probe failures per account
        return []


def _resolve_read_readings(
    pool: AccountPool,
    rec: AccountRecord,
    provider_snap: ProviderSnapshot | None = None,
) -> list[QuotaReading]:
    if provider_snap is not None and provider_snap.kind == "metered_api":
        return []
    if rec.status in ("active", "cooldown"):
        cached = pool.get_cached_or_snapshot_readings(rec.id)
        if cached is not None:
            return cached
    if rec.status == "active" and pool.keyring is not None:
        return _probe_readings_safe(pool, rec, provider_snap=provider_snap)
    return []


@register("accounts.list", "read", AccountsListBody)
def handle_accounts_list(ctx: Any, body: AccountsListBody, _actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    snap = pool.routing_cache.get()
    with session_scope(ctx.engine) as s:
        stmt = select(Account).order_by(Account.priority, Account.name)
        if body.provider_id:
            stmt = stmt.where(Account.provider_id == body.provider_id)
        if body.status:
            stmt = stmt.where(Account.status == body.status)
        recs = [row_to_record(a) for a in s.scalars(stmt)]

    items: list[dict[str, Any]] = []
    for rec in recs:
        prov_snap = snap.providers.get(rec.provider_id)
        readings = _resolve_read_readings(pool, rec, provider_snap=prov_snap)
        items.append(_serialize_account(rec, pool, now, provider_snap=prov_snap, readings=readings))
    return {"mode": "managed", "accounts": items}


@register("accounts.get", "read", AccountGetBody)
def handle_accounts_get(ctx: Any, body: AccountGetBody, _actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    snap = pool.routing_cache.get()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name))
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        rec = row_to_record(a)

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
                select(Task.id).where(Task.pinned_account_id == a.id, Task.finished_at.is_(None))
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

    prov_snap = snap.providers.get(rec.provider_id)
    readings = _resolve_read_readings(pool, rec, provider_snap=prov_snap)
    acct_out = _serialize_account(rec, pool, now, provider_snap=prov_snap, readings=readings)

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
        rec = row_to_record(a)
    _routing_cache(ctx).bump()
    return {"account": _serialize_account(rec, pool, now)}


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
        rec = row_to_record(a)
    _routing_cache(ctx).bump()
    return {"account": _serialize_account(rec, pool, now)}


def _refresh_one_record(
    pool: AccountPool,
    rec: AccountRecord,
    provider_snap: ProviderSnapshot,
    now: datetime,
) -> tuple[bool, list[QuotaReading]]:
    adapter = resolve_adapter(provider_snap)
    assert pool.keyring is not None

    home = None
    if rec.auth_method == "cli_oauth" and pool.sandboxes is not None:
        home, creds, promoted = pool.sandboxes.prepare(rec, adapter)
        if promoted is not None:
            rec = pool._persist_rotated_creds(rec.id, provider_snap, promoted)
            creds = promoted
    else:
        creds = pool.keyring.decrypt_json(rec.id, rec.provider_id, rec.encrypted_credentials)

    try:
        out = adapter.refresh_if_needed(rec, home, creds, now=now, force=True)
    except AuthRevokedError as exc:
        pool._mark_needs_reauth(rec.id, str(exc))
        raise ControlError(409, "auth_revoked", str(exc)) from exc

    if out.refreshed:
        rec = pool._persist_rotated_creds(rec.id, provider_snap, out.credentials)

    with session_scope(pool.engine) as s:
        row = s.get(Account, rec.id)
        if row is not None:
            row.last_refreshed_at = now
            if out.token_expires_at is not None:
                row.token_expires_at = out.token_expires_at
            if out.subject and not row.subject:
                row.subject = out.subject

    readings = pool.get_quota_readings(rec, force=True, provider_snap=provider_snap) or []
    return bool(out.refreshed), readings


@register("accounts.refresh", "write", AccountNameBody)
def handle_accounts_refresh(ctx: Any, body: AccountNameBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    if pool.keyring is None:
        raise ControlError(409, "no_keyring", "account master keyring is not configured")

    now = utcnow()
    snap = pool.routing_cache.get()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name))
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        rec = row_to_record(a)

    prov_snap = snap.providers.get(rec.provider_id)
    if prov_snap is None:
        raise ControlError(400, "unsupported_provider", f"unknown provider {rec.provider_id!r}")

    refreshed, readings = _refresh_one_record(pool, rec, prov_snap, now)
    if refreshed:
        _routing_cache(ctx).bump()
    with session_scope(ctx.engine) as s:
        add_event(s, "ctl_accounts_refresh", {"actor": actor, "account": rec.name, "refreshed": refreshed})
        row = s.get(Account, rec.id)
        if row is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        acct_out = _serialize_account(row, pool, now, provider_snap=prov_snap, readings=readings)

    return {
        "account": acct_out,
        "refreshed": refreshed,
        "readings": acct_out["readings"],
    }


@register("accounts.refresh_all", "write", EmptyAccountsBody)
def handle_accounts_refresh_all(ctx: Any, _body: EmptyAccountsBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    if pool.keyring is None:
        raise ControlError(409, "no_keyring", "account master keyring is not configured")

    now = utcnow()
    snap = pool.routing_cache.get()
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]

    refreshed_cnt = 0
    errors: list[dict[str, str]] = []
    readings_by_id: dict[uuid.UUID, list[QuotaReading]] = {}

    for rec in recs:
        if rec.status == "disabled":
            continue
        prov_snap = snap.providers.get(rec.provider_id)
        if prov_snap is None:
            errors.append({"name": rec.name, "error": f"unknown provider {rec.provider_id!r}"})
            continue
        try:
            was_refreshed, readings = _refresh_one_record(pool, rec, prov_snap, now)
            if was_refreshed:
                refreshed_cnt += 1
            readings_by_id[rec.id] = readings
        except ControlError as exc:
            errors.append({"name": rec.name, "error": exc.detail})
        except Exception as exc:  # noqa: BLE001 - isolate per-account refresh failure
            errors.append({"name": rec.name, "error": str(exc) or type(exc).__name__})

    if refreshed_cnt > 0:
        _routing_cache(ctx).bump()

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_accounts_refresh_all",
            {"actor": actor, "refreshed_count": refreshed_cnt, "errors_count": len(errors)},
        )
        updated_recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]

    accounts_out = [
        _serialize_account(
            rec,
            pool,
            now,
            provider_snap=snap.providers.get(rec.provider_id),
            readings=readings_by_id.get(
                rec.id,
                _resolve_read_readings(pool, rec, provider_snap=snap.providers.get(rec.provider_id)),
            ),
        )
        for rec in updated_recs
    ]
    return {
        "accounts": accounts_out,
        "refreshed_count": refreshed_cnt,
        "errors": errors,
    }


@register("accounts.import_ambient", "write", AccountsImportAmbientBody)
def handle_accounts_import_ambient(ctx: Any, body: AccountsImportAmbientBody, actor: str) -> dict[str, Any]:
    pool = _ensure_pool_with_keyring(ctx)
    assert pool.keyring is not None
    cache = _routing_cache(ctx)

    home_dir = Path(getattr(ctx, "ambient_home", None) or Path.home())
    sk_path = Path(getattr(ctx, "secrets_path", None) or secrets_path())
    inference_entries, github_entries = discover_ambient_entries(
        home_dir,
        sk_path,
        prefix=body.prefix,
    )

    z_db = home_dir / ".zcode" / "cli" / "db" / "db.sqlite"
    imported: list[dict[str, Any]] = []
    now = utcnow()
    snap = cache.get()
    for entry in inference_entries:
        if not body.overwrite:
            with session_scope(ctx.engine) as s:
                if s.scalar(select(Account.id).where(Account.name == entry.name)) is not None:
                    continue
        rec = upsert_account_entry(
            ctx.engine,
            ctx.redis_state,
            pool.keyring,
            _sandboxes_dir(ctx),
            entry,
            overwrite=body.overwrite,
            ambient_zcode_db=z_db if entry.provider_id == "zai_sub" else None,
            routing_cache=cache,
        )
        prov_snap = snap.providers.get(rec.provider_id)
        readings = _probe_readings_safe(pool, rec, provider_snap=prov_snap)
        imported.append(_serialize_account(rec, pool, now, provider_snap=prov_snap, readings=readings))

    gh_pool = GitHubAccountPool(
        engine=ctx.engine,
        redis_state=ctx.redis_state,
        keyring=pool.keyring,
        routing_cache=cache,
    )
    github_imported: list[dict[str, Any]] = []
    for gh_entry in github_entries:
        if not body.overwrite and gh_pool.get_account(gh_entry["name"]) is not None:
            continue
        gh_id = (gh_entry.get("github_id") or "").strip() or gh_entry["name"]
        gh_rec = gh_pool.upsert_account(
            name=gh_entry["name"],
            github_id=gh_id,
            fork_repo=gh_entry.get("fork_repo"),
            token=gh_entry["token"],
            can_sync=bool(gh_entry.get("can_sync", True)),
            can_submit=bool(gh_entry.get("can_submit", False)),
            priority=int(gh_entry.get("priority", 100)),
            max_concurrent=int(gh_entry.get("max_concurrent", 8)),
            overwrite=body.overwrite,
        )
        github_imported.append(
            {
                "id": str(gh_rec.id),
                "name": gh_rec.name,
                "github_id": gh_rec.github_id,
                "fork_repo": gh_rec.fork_repo,
                "can_sync": gh_rec.can_sync,
                "can_submit": gh_rec.can_submit,
                "status": gh_rec.status,
            }
        )

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_accounts_import_ambient",
            {
                "actor": actor,
                "prefix": body.prefix,
                "overwrite": body.overwrite,
                "count": len(imported),
                "accounts": [item["name"] for item in imported],
                "github_count": len(github_imported),
                "github_accounts": [item["name"] for item in github_imported],
            },
        )

    return {
        "mode": "managed",
        "imported": imported,
        "count": len(imported),
        "github_imported": github_imported,
        "github_count": len(github_imported),
    }


def _persist_account_from_entry(
    ctx: Any,
    pool: AccountPool,
    entry: BundleAccountEntry,
    *,
    overwrite: bool,
    actor: str,
    event_type: str,
) -> dict[str, Any]:
    assert pool.keyring is not None
    cache = _routing_cache(ctx)
    rec = upsert_account_entry(
        ctx.engine,
        ctx.redis_state,
        pool.keyring,
        _sandboxes_dir(ctx),
        entry,
        overwrite=overwrite,
        routing_cache=cache,
    )
    prov_snap = cache.get().providers.get(rec.provider_id)
    readings = _probe_readings_safe(pool, rec, provider_snap=prov_snap)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        add_event(
            s,
            event_type,
            {
                "actor": actor,
                "account": rec.name,
                "provider_id": rec.provider_id,
                "auth_method": rec.auth_method,
            },
        )
        row = s.get(Account, rec.id)
        target = row_to_record(row) if row is not None else rec
    return _serialize_account(target, pool, now, provider_snap=prov_snap, readings=readings)


@register("accounts.test_connection", "write", AccountTestConnectionBody)
def handle_accounts_test_connection(ctx: Any, body: AccountTestConnectionBody, _actor: str) -> dict[str, Any]:
    fields_set = body.model_fields_set
    provided_key = (body.coding_plan_key or body.api_key or "").strip()

    if body.name:
        with session_scope(ctx.engine) as s:
            a = s.scalar(select(Account).where(Account.name == body.name))
            if a is None:
                raise ControlError(404, "not_found", f"account {body.name} not found")
            acct_id = a.id
            acct_provider_id = a.provider_id
            acct_enc = a.encrypted_credentials
            acct_region = a.region
            prov = s.get(Provider, body.provider_id or acct_provider_id)
        if prov is None:
            raise ControlError(404, "not_found", f"provider {body.provider_id or acct_provider_id!r} not found")
        provider_id = prov.id
        protocol = prov.protocol
        base_url = prov.base_url
        custom_headers = dict(prov.custom_headers or {})
        region = body.region if "region" in fields_set else acct_region

        api_key = provided_key
        if not api_key:
            pool = _ensure_pool_with_keyring(ctx)
            assert pool.keyring is not None
            creds = pool.keyring.decrypt_json(acct_id, acct_provider_id, acct_enc)
            api_key = str(creds.get("api_key") or creds.get("coding_plan_key") or creds.get("monitor_api_key") or "").strip()
            if not api_key:
                raise ControlError(422, "invalid_body", f"account {body.name} does not have a stored API key")
    else:
        if not body.provider_id:
            raise ControlError(422, "invalid_body", "provider_id is required when name is not provided")
        if not provided_key:
            raise ControlError(422, "invalid_body", "api_key or coding_plan_key is required when name is not provided")
        with session_scope(ctx.engine) as s:
            prov = s.get(Provider, body.provider_id)
        if prov is None:
            raise ControlError(404, "not_found", f"provider {body.provider_id!r} not found")
        provider_id = prov.id
        protocol = prov.protocol
        base_url = prov.base_url
        custom_headers = dict(prov.custom_headers or {})
        region = body.region
        api_key = provided_key

    if provider_id in ("agy", "claude_sub", "codex_sub"):
        raise ControlError(422, "invalid_body", f"provider {provider_id!r} does not support API key connection testing")

    probe_provider = "zai" if provider_id == "zai_sub" else ("minimax" if provider_id == "minimax_sub" else provider_id)
    probe_protocol = None if provider_id in ("zai_sub", "minimax_sub") and protocol == "cli_native" else protocol

    return probe_api_connection(
        probe_provider,
        api_key,
        protocol=probe_protocol,
        base_url=base_url,
        custom_headers=custom_headers,
        region=region,
    )


@register("accounts.create", "write", AccountCreateBody)
def handle_accounts_create(ctx: Any, body: AccountCreateBody, actor: str) -> dict[str, Any]:
    _validate_account_name(body.name)
    provider_id = body.provider_id.strip()
    if provider_id == "github":
        raise ControlError(422, "invalid_body", "GitHub accounts are managed via github.create, not accounts.create")

    with session_scope(ctx.engine) as s:
        prov = s.get(Provider, provider_id)
        if prov is None:
            raise ControlError(404, "not_found", f"provider {provider_id!r} does not exist")
        exists = s.scalar(select(Account.id).where(Account.name == body.name)) is not None
    if exists and not body.overwrite:
        raise ControlError(409, "already_exists", f"account {body.name} already exists")

    raw_key = body.coding_plan_key if body.coding_plan_key is not None else body.api_key
    try:
        auth_method, creds, meta = build_direct_credentials(
            provider_id,
            auth_method=body.auth_method,
            api_key=raw_key,
            oauth_token=body.oauth_token,
            region=body.region,
        )
    except ValueError as exc:
        raise ControlError(422, "invalid_body", str(exc)) from exc

    if body.monitor_api_key and body.monitor_api_key.strip():
        mkey = body.monitor_api_key.strip()
        creds["monitor_api_key"] = mkey
        creds["zai_api_key"] = mkey
        meta["has_monitor_api_key"] = True

    pool = _ensure_pool_with_keyring(ctx)
    entry = BundleAccountEntry(
        name=body.name,
        provider_id=provider_id,
        auth_method=auth_method,
        region=body.region or meta.get("region"),
        subject=None,
        priority=body.priority,
        max_concurrent=body.max_concurrent,
        weekly_min=body.weekly_min,
        five_hour_min=body.five_hour_min,
        daily_token_limit=body.daily_token_limit or None,
        weekly_token_limit=body.weekly_token_limit or None,
        daily_budget_usd=float(body.daily_budget_usd) if (body.daily_budget_usd is not None and body.daily_budget_usd > 0) else None,
        weekly_budget_usd=float(body.weekly_budget_usd) if (body.weekly_budget_usd is not None and body.weekly_budget_usd > 0) else None,
        daily_request_limit=body.daily_request_limit or None,
        metadata_json=meta,
        credentials=creds,
    )
    acct_out = _persist_account_from_entry(
        ctx,
        pool,
        entry,
        overwrite=body.overwrite,
        actor=actor,
        event_type="ctl_accounts_create",
    )
    return {"account": acct_out}


@register("accounts.update", "write", AccountUpdateBody)
def handle_accounts_update(ctx: Any, body: AccountUpdateBody, actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
    fields_set = body.model_fields_set - {"name"}

    if "priority" in fields_set and body.priority is None:
        raise ControlError(422, "invalid_body", "priority cannot be null")
    if "max_concurrent" in fields_set and body.max_concurrent is None:
        raise ControlError(422, "invalid_body", "max_concurrent cannot be null")

    key_rotation = bool(fields_set & {"api_key", "coding_plan_key", "monitor_api_key"})
    if key_rotation:
        pool = _ensure_pool_with_keyring(ctx)
        assert pool.keyring is not None

    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")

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
            "daily_budget_usd",
            "weekly_budget_usd",
        ):
            if nullable_field in fields_set:
                val = getattr(body, nullable_field)
                if nullable_field in (
                    "daily_token_limit",
                    "weekly_token_limit",
                    "daily_request_limit",
                    "daily_budget_usd",
                    "weekly_budget_usd",
                ) and (val is not None and val == 0):
                    val = None
                setattr(a, nullable_field, val)

        meta = dict(a.metadata_json or {})
        meta_changed = False
        if "region" in fields_set:
            a.region = body.region
            if body.region:
                meta["region"] = body.region
            else:
                meta.pop("region", None)
            meta_changed = True

        if key_rotation:
            assert pool.keyring is not None
            try:
                creds = pool.keyring.decrypt_json(a.id, a.provider_id, a.encrypted_credentials)
            except Exception:  # noqa: BLE001
                creds = {}
            new_key = (body.coding_plan_key if "coding_plan_key" in fields_set else body.api_key)
            if new_key is not None and new_key.strip():
                cleaned = new_key.strip()
                creds["api_key"] = cleaned
                if a.provider_id == "zai_sub":
                    creds["monitor_api_key"] = cleaned
                    meta["has_monitor_api_key"] = True
                    meta_changed = True
            if "monitor_api_key" in fields_set:
                if body.monitor_api_key and body.monitor_api_key.strip():
                    mkey = body.monitor_api_key.strip()
                    creds["monitor_api_key"] = mkey
                    creds["zai_api_key"] = mkey
                    meta["has_monitor_api_key"] = True
                else:
                    creds.pop("monitor_api_key", None)
                    creds.pop("zai_api_key", None)
                    meta["has_monitor_api_key"] = False
                meta_changed = True
            if "region" in fields_set and body.region:
                creds["region"] = body.region
            env, sha = pool.keyring.encrypt_json(a.id, a.provider_id, creds)
            a.encrypted_credentials = env
            a.credentials_sha256 = sha
            a.credentials_version = (a.credentials_version or 1) + 1

        if meta_changed:
            a.metadata_json = meta

        add_event(
            s,
            "ctl_accounts_update",
            {"actor": actor, "account": a.name, "fields": sorted(fields_set)},
        )
        s.flush()
        rec = row_to_record(a)

    _routing_cache(ctx).bump()
    return {"account": _serialize_account(rec, pool, now)}


@register("accounts.login.start", "write", AccountLoginStartBody)
def handle_accounts_login_start(ctx: Any, body: AccountLoginStartBody, actor: str) -> dict[str, Any]:
    _validate_account_name(body.name)
    provider_id = body.provider_id.strip()
    if provider_id not in _LOGIN_SUPPORTED_PROVIDERS:
        raise ControlError(
            422,
            "invalid_body",
            f"{provider_id!r} accounts must use direct creation (accounts.create)",
        )

    with session_scope(ctx.engine) as s:
        if s.get(Provider, provider_id) is None:
            raise ControlError(404, "not_found", f"provider {provider_id!r} does not exist")
        exists = s.scalar(select(Account.id).where(Account.name == body.name)) is not None
    if exists and not body.overwrite:
        raise ControlError(409, "already_exists", f"account {body.name} already exists")

    pool = _ensure_pool_with_keyring(ctx)
    mgr = _login_manager_for(ctx)

    def _on_complete(staging_home: Path) -> dict[str, Any]:
        creds, meta = extract_sandbox_login_credentials(
            provider_id,
            staging_home,
            monitor_api_key=body.monitor_api_key,
        )
        entry = BundleAccountEntry(
            name=body.name,
            provider_id=provider_id,
            auth_method="cli_oauth",
            region=body.region,
            subject=None,
            priority=body.priority,
            max_concurrent=body.max_concurrent,
            weekly_min=body.weekly_min,
            five_hour_min=body.five_hour_min,
            daily_token_limit=body.daily_token_limit or None,
            weekly_token_limit=body.weekly_token_limit or None,
            daily_request_limit=body.daily_request_limit or None,
            metadata_json=meta,
            credentials=creds,
        )
        return _persist_account_from_entry(
            ctx,
            pool,
            entry,
            overwrite=body.overwrite,
            actor=actor,
            event_type="ctl_accounts_login_complete",
        )

    try:
        sess_info = mgr.start(
            provider=provider_id,
            account_name=body.name,
            on_complete=_on_complete,
            region=body.region,
            target=body.target,
        )
    except FileNotFoundError as exc:
        raise ControlError(409, "cli_unavailable", str(exc)) from exc
    except TooManyLoginSessionsError as exc:
        raise ControlError(429, "too_many_sessions", str(exc)) from exc

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_accounts_login_start",
            {"actor": actor, "account": body.name, "provider_id": provider_id, "session_id": sess_info["session_id"]},
        )
    return sess_info


@register("accounts.login.status", "read", AccountLoginSessionBody)
def handle_accounts_login_status(ctx: Any, body: AccountLoginSessionBody, _actor: str) -> dict[str, Any]:
    mgr = _login_manager_for(ctx)
    try:
        return mgr.get_status(body.session_id)
    except LoginSessionNotFoundError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc


@register("accounts.login.input", "write", AccountLoginInputBody)
def handle_accounts_login_input(ctx: Any, body: AccountLoginInputBody, actor: str) -> dict[str, Any]:
    mgr = _login_manager_for(ctx)
    try:
        res = mgr.send_input(body.session_id, body.text)
    except LoginSessionNotFoundError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc
    except LoginSessionStateError as exc:
        raise ControlError(409, "session_not_running", str(exc)) from exc

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_accounts_login_input",
            {"actor": actor, "session_id": body.session_id, "account": res.get("account_name")},
        )
    return res


@register("accounts.login.cancel", "write", AccountLoginSessionBody)
def handle_accounts_login_cancel(ctx: Any, body: AccountLoginSessionBody, actor: str) -> dict[str, Any]:
    mgr = _login_manager_for(ctx)
    try:
        res = mgr.cancel(body.session_id)
    except LoginSessionNotFoundError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_accounts_login_cancel",
            {"actor": actor, "session_id": body.session_id, "account": res.get("account_name")},
        )
    return res


@register("accounts.remove", "write", AccountRemoveBody)
def handle_accounts_remove(ctx: Any, body: AccountRemoveBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == body.name).with_for_update())
        if a is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")

        profile_refs = list(
            s.scalars(select(ProfileAccount.profile_name).where(ProfileAccount.account_id == a.id))
        )
        pinned_tasks = (
            s.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.pinned_account_id == a.id, Task.finished_at.is_(None))
            )
            or 0
        )
        if (profile_refs or pinned_tasks) and not body.force:
            reasons: list[str] = []
            if profile_refs:
                reasons.append(f"pinned in profile(s): {', '.join(sorted(profile_refs))}")
            if pinned_tasks:
                reasons.append(f"pinned on {pinned_tasks} unfinished task(s)")
            raise ControlError(
                409,
                "in_use",
                f"refusing to remove {body.name}: {'; '.join(reasons)}",
            )

        if profile_refs:
            s.execute(delete(ProfileAccount).where(ProfileAccount.account_id == a.id))

        for model, attr in (
            (Task, "affinity_account_id"),
            (Task, "pinned_account_id"),
            (Round, "reviewer_account_id"),
            (AgentRun, "account_id"),
            (QuotaSnapshot, "account_id"),
        ):
            for row in s.scalars(select(model).where(getattr(model, attr) == a.id)):
                setattr(row, attr, None)

        aid, prov_id = a.id, a.provider_id
        s.delete(a)
        add_event(
            s,
            "ctl_accounts_remove",
            {
                "actor": actor,
                "account": body.name,
                "force": body.force,
                "purge_sandbox": body.purge_sandbox,
                "profile_refs": sorted(profile_refs),
                "pinned_tasks": int(pinned_tasks),
            },
        )

    _routing_cache(ctx).bump()

    purged = False
    if body.purge_sandbox:
        sbx_dir = _sandboxes_dir(ctx) / prov_id / str(aid)
        if sbx_dir.exists():
            shutil.rmtree(sbx_dir, ignore_errors=True)
            purged = not sbx_dir.exists()

    return {"removed": body.name, "sandbox_purged": purged}
