"""Non-secret multi-account governance and onboarding handlers for the Redis control channel."""

from __future__ import annotations

import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.accounts.connection_test import probe_api_connection
from tlmc.accounts.crypto import MasterKeyRing, ensure_master_key
from tlmc.accounts.login_sessions import (
    LoginSessionManager,
    LoginSessionNotFoundError,
    LoginSessionStateError,
    TooManyLoginSessionsError,
)
from tlmc.accounts.models import (
    ALL_PROVIDERS,
    AccountRecord,
    AccountRole,
    AuthRevokedError,
    BundleAccountEntry,
    ProviderId,
)
from tlmc.accounts.onboarding import (
    build_direct_credentials,
    default_concurrency_for,
    default_roles_for,
    discover_ambient_entries,
    extract_sandbox_login_credentials,
    upsert_account_entry,
)
from tlmc.accounts.pool import AccountPool, row_to_record
from tlmc.accounts.sandbox import SandboxManager
from tlmc.config import load_secrets, load_settings, secrets_path
from tlmc.control.registry import ControlError, register
from tlmc.db.models import Account, AgentRun, Event, QuotaSnapshot, Round, Submission, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.paths import accounts_dir
from tlmc.quota.base import QuotaReading
from tlmc.wiring import build_account_pool

_SAFE_META_KEYS: tuple[str, ...] = (
    "github_id",
    "fork_repo",
    "auth_mode",
    "has_zai_api_key",
    "base_url",
    "region",
    "wire_api",
    "models",
    "pricing",
    "daily_budget_usd",
    "weekly_budget_usd",
)
_ACCOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_RESERVED_ACCOUNT_NAMES = frozenset({"import-ambient", "refresh-all", "login", "test-connection"})
_LOGIN_MGR_LOCK = threading.Lock()


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyAccountsBody(_StrictBody):
    pass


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


class PricingBody(_StrictBody):
    input_per_1m_usd: float | None = Field(None, ge=0.0)
    output_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_hit_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_miss_per_1m_usd: float | None = Field(None, ge=0.0)

    def to_clean_dict(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for k in ("input_per_1m_usd", "output_per_1m_usd", "cache_hit_per_1m_usd", "cache_miss_per_1m_usd"):
            v = getattr(self, k)
            if v is not None:
                out[k] = float(v)
        # All-zero pricing means unmetered / no budget limit.
        if not any(val > 0 for val in out.values()):
            return {}
        return out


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
    models: list[str] | None = None
    base_url: str | None = Field(None, max_length=512)
    region: Literal["cn", "global"] | None = None
    wire_api: Literal["chat_completions", "responses"] | None = None
    pricing: PricingBody | None = None
    daily_budget_usd: float | None = Field(None, ge=0.0)
    weekly_budget_usd: float | None = Field(None, ge=0.0)


class AccountRemoveBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    force: bool = False
    purge_sandbox: bool = False


class AccountsImportAmbientBody(_StrictBody):
    prefix: str = Field("ambient", min_length=1, max_length=32)
    overwrite: bool = True


class AccountCreateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    provider: ProviderId
    roles: list[AccountRole] | None = None
    priority: int = Field(100, ge=0)
    max_concurrent: int | None = Field(None, ge=1)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_request_limit: int | None = Field(None, ge=0)
    overwrite: bool = False
    api_key: str | None = Field(None, max_length=4096)
    oauth_token: str | None = Field(None, max_length=4096)
    api_key_env: str | None = Field(None, max_length=64)
    github_id: str | None = Field(None, max_length=128)
    fork_repo: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=512)
    region: Literal["cn", "global"] | None = None
    wire_api: Literal["chat_completions", "responses"] | None = None
    models: list[str] | None = None
    pricing: PricingBody | None = None
    daily_budget_usd: float | None = Field(None, ge=0.0)
    weekly_budget_usd: float | None = Field(None, ge=0.0)


class AccountTestConnectionBody(_StrictBody):
    name: str | None = Field(None, min_length=1, max_length=64)
    provider: ProviderId | None = None
    api_key: str | None = Field(None, min_length=1, max_length=4096)
    base_url: str | None = Field(None, max_length=512)
    region: Literal["cn", "global"] | None = None
    wire_api: Literal["chat_completions", "responses"] | None = None
    models: list[str] | None = None


class AccountLoginStartBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    provider: ProviderId
    roles: list[AccountRole] | None = None
    priority: int = Field(100, ge=0)
    max_concurrent: int | None = Field(None, ge=1)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    daily_token_limit: int | None = Field(None, ge=0)
    weekly_token_limit: int | None = Field(None, ge=0)
    daily_request_limit: int | None = Field(None, ge=0)
    overwrite: bool = True
    zai_api_key: str | None = Field(None, max_length=4096)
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


def _ensure_pool_with_keyring(ctx: Any) -> AccountPool:
    sk_path = getattr(ctx, "secrets_path", None) or secrets_path()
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
        pool.sandboxes = SandboxManager(accounts_dir(), ring, pool.leases)
    return pool


def _login_manager_for(ctx: Any) -> LoginSessionManager:
    with _LOGIN_MGR_LOCK:
        mgr = getattr(ctx, "login_sessions", None)
        if mgr is None:
            mgr = LoginSessionManager(accounts_dir() / ".staging")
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
    readings: list[QuotaReading] | None = None,
) -> dict[str, Any]:
    active = pool.leases.active_count(a.id, now.timestamp())
    d_tok, w_tok, d_req = pool.leases.get_usage(
        a.id,
        now,
        hydrate_fn=lambda aid=a.id: pool._hydrate_usage(aid, now),
    )
    rec = row_to_record(a) if isinstance(a, Account) else a
    compat = pool.compatible_agents_for(rec)
    is_api_key = rec.is_api_key_account()
    day_cost_usd, week_cost_usd = pool.hydrate_cost_usd(rec, now) if is_api_key else (0.0, 0.0)
    return {
        "id": str(a.id),
        "name": a.name,
        "provider": rec.provider,
        "is_api_key": is_api_key,
        "compatible_agents": compat,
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
        "pricing": rec.pricing(),
        "daily_budget_usd": rec.daily_budget_usd(),
        "weekly_budget_usd": rec.weekly_budget_usd(),
        "day_cost_usd": day_cost_usd,
        "week_cost_usd": week_cost_usd,
        "day_tokens": d_tok,
        "week_tokens": w_tok,
        "day_requests": d_req,
        "token_expires_at": _iso(a.token_expires_at),
        "last_refreshed_at": _iso(a.last_refreshed_at),
        "last_quota_at": _iso(a.last_quota_at),
        "last_used_at": _iso(a.last_used_at),
        "created_at": _iso(a.created_at),
        "metadata": _safe_metadata(a.metadata_json),
        "readings": [] if is_api_key else _serialize_readings(readings),
    }


def _probe_readings_safe(pool: AccountPool, rec: AccountRecord) -> list[QuotaReading]:
    if pool.keyring is None or rec.status != "active":
        return []
    try:
        return pool.get_quota_readings(rec, force=False) or []
    except Exception:  # noqa: BLE001 - isolate probe failures per account
        return []


def _resolve_read_readings(pool: AccountPool, rec: AccountRecord) -> list[QuotaReading]:
    if rec.status in ("active", "cooldown"):
        cached = pool.get_cached_or_snapshot_readings(rec.id)
        if cached is not None:
            return cached
    if rec.status == "active" and pool.keyring is not None:
        return _probe_readings_safe(pool, rec)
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
            row_to_record(a)
            for a in rows
            if (not body.provider or a.provider == body.provider)
            and (not body.role or body.role in (a.roles or []))
            and (not body.status or a.status == body.status)
        ]

    items: list[dict[str, Any]] = []
    for rec in filtered:
        readings = _resolve_read_readings(pool, rec)
        items.append(_serialize_account(rec, pool, now, readings=readings))
    return {"mode": "managed", "accounts": items}


@register("accounts.get", "read", AccountGetBody)
def handle_accounts_get(ctx: Any, body: AccountGetBody, _actor: str) -> dict[str, Any]:
    pool = _pool_for(ctx)
    now = utcnow()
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

    readings = _resolve_read_readings(pool, rec)
    acct_out = _serialize_account(rec, pool, now, readings=readings)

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


def _refresh_one_record(pool: AccountPool, rec: AccountRecord, now: datetime) -> tuple[bool, list[QuotaReading]]:
    adapter = pool.adapters.get(rec.provider)
    if adapter is None:
        raise ControlError(400, "unsupported_provider", f"unsupported provider {rec.provider}")
    assert pool.keyring is not None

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

    with session_scope(pool.engine) as s:
        row = s.get(Account, rec.id)
        if row is not None:
            row.last_refreshed_at = now
            if out.token_expires_at is not None:
                row.token_expires_at = out.token_expires_at
            if out.subject and not row.subject:
                row.subject = out.subject

    readings = pool.get_quota_readings(rec, force=True) or []
    return bool(out.refreshed), readings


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

    refreshed, readings = _refresh_one_record(pool, rec, now)
    with session_scope(ctx.engine) as s:
        add_event(s, "ctl_accounts_refresh", {"actor": actor, "account": rec.name, "refreshed": refreshed})
        row = s.get(Account, rec.id)
        if row is None:
            raise ControlError(404, "not_found", f"account {body.name} not found")
        acct_out = _serialize_account(row, pool, now, readings=readings)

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
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]

    refreshed_cnt = 0
    errors: list[dict[str, str]] = []
    readings_by_id: dict[uuid.UUID, list[QuotaReading]] = {}

    for rec in recs:
        if rec.status == "disabled":
            continue
        try:
            was_refreshed, readings = _refresh_one_record(pool, rec, now)
            if was_refreshed:
                refreshed_cnt += 1
            readings_by_id[rec.id] = readings
        except ControlError as exc:
            errors.append({"name": rec.name, "error": exc.detail})
        except Exception as exc:  # noqa: BLE001 - isolate per-account refresh failure
            errors.append({"name": rec.name, "error": str(exc) or type(exc).__name__})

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
            readings=readings_by_id.get(rec.id, _resolve_read_readings(pool, rec)),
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
    settings = _settings_for(ctx)
    pool = _ensure_pool_with_keyring(ctx)
    assert pool.keyring is not None

    home_dir = Path(getattr(ctx, "ambient_home", None) or Path.home())
    sk_path = Path(getattr(ctx, "secrets_path", None) or secrets_path())
    entries = discover_ambient_entries(
        home_dir,
        sk_path,
        settings.github_id,
        settings.fork_repo,
        prefix=body.prefix,
    )

    z_db = home_dir / ".zcode" / "cli" / "db" / "db.sqlite"
    imported: list[dict[str, Any]] = []
    now = utcnow()
    for entry in entries:
        if not body.overwrite:
            with session_scope(ctx.engine) as s:
                if s.scalar(select(Account.id).where(Account.name == entry.name)) is not None:
                    continue
        rec = upsert_account_entry(
            ctx.engine,
            ctx.redis_state,
            pool.keyring,
            pool.adapters,
            accounts_dir(),
            entry,
            overwrite=body.overwrite,
            ambient_zcode_db=z_db if entry.provider == "zai" else None,
        )
        readings = _probe_readings_safe(pool, rec)
        imported.append(_serialize_account(rec, pool, now, readings=readings))

    with session_scope(ctx.engine) as s:
        has_any = s.scalar(select(Account.id).limit(1)) is not None
        add_event(
            s,
            "ctl_accounts_import_ambient",
            {
                "actor": actor,
                "prefix": body.prefix,
                "overwrite": body.overwrite,
                "count": len(imported),
                "accounts": [item["name"] for item in imported],
            },
        )

    return {
        "mode": "managed" if has_any else "single_account",
        "imported": imported,
        "count": len(imported),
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
    rec = upsert_account_entry(
        ctx.engine,
        ctx.redis_state,
        pool.keyring,
        pool.adapters,
        accounts_dir(),
        entry,
        overwrite=overwrite,
    )
    readings = _probe_readings_safe(pool, rec)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        add_event(
            s,
            event_type,
            {
                "actor": actor,
                "account": rec.name,
                "provider": rec.provider,
                "roles": list(rec.roles),
            },
        )
        row = s.get(Account, rec.id)
        target = row_to_record(row) if row is not None else rec
    return _serialize_account(target, pool, now, readings=readings)


@register("accounts.test_connection", "write", AccountTestConnectionBody)
def handle_accounts_test_connection(ctx: Any, body: AccountTestConnectionBody, _actor: str) -> dict[str, Any]:
    _TESTABLE_PROVIDERS = ("openai_compat", "anthropic_compat", "gemini_api", "zai", "minimax")
    fields_set = body.model_fields_set

    if body.name:
        with session_scope(ctx.engine) as s:
            a = s.scalar(select(Account).where(Account.name == body.name))
            if a is None:
                raise ControlError(404, "not_found", f"account {body.name} not found")
            acct_id = a.id
            acct_provider = a.provider
            acct_enc = a.encrypted_credentials
            meta = dict(a.metadata_json or {})

        provider = body.provider or acct_provider
        if provider not in _TESTABLE_PROVIDERS:
            raise ControlError(422, "invalid_body", f"provider {provider!r} does not support API key connection testing")

        api_key = (body.api_key or "").strip()
        if not api_key:
            pool = _ensure_pool_with_keyring(ctx)
            creds = pool.keyring.decrypt_json(acct_id, acct_provider, acct_enc)
            api_key = str(creds.get("api_key") or creds.get("zai_api_key") or "").strip()
            if not api_key:
                raise ControlError(422, "invalid_body", f"account {body.name} does not have a stored API key")

        base_url = body.base_url if "base_url" in fields_set else meta.get("base_url")
        wire_api = body.wire_api if "wire_api" in fields_set else meta.get("wire_api")
        region = body.region if "region" in fields_set else meta.get("region")
        models = body.models if "models" in fields_set else meta.get("models")
    else:
        if not body.provider:
            raise ControlError(422, "invalid_body", "provider is required when name is not provided")
        if not body.api_key:
            raise ControlError(422, "invalid_body", "api_key is required when name is not provided")
        provider = body.provider
        if provider not in _TESTABLE_PROVIDERS:
            raise ControlError(422, "invalid_body", f"provider {provider!r} does not support API key connection testing")
        api_key = body.api_key
        base_url = body.base_url
        wire_api = body.wire_api
        region = body.region
        models = body.models

    return probe_api_connection(
        provider,
        api_key,
        base_url=base_url,
        wire_api=wire_api,
        region=region,
        models=models,
    )


@register("accounts.create", "write", AccountCreateBody)
def handle_accounts_create(ctx: Any, body: AccountCreateBody, actor: str) -> dict[str, Any]:
    _validate_account_name(body.name)
    if body.provider not in ALL_PROVIDERS:
        raise ControlError(422, "invalid_body", f"unsupported provider {body.provider!r}")

    with session_scope(ctx.engine) as s:
        exists = s.scalar(select(Account.id).where(Account.name == body.name)) is not None
    if exists and not body.overwrite:
        raise ControlError(409, "already_exists", f"account {body.name} already exists")

    settings = _settings_for(ctx)
    eff_gh_id = body.github_id or (settings.github_id if body.provider == "github" else None)
    eff_fork = body.fork_repo if body.fork_repo is not None else (settings.fork_repo if body.provider == "github" else None)

    try:
        creds, meta = build_direct_credentials(
            body.provider,
            api_key=body.api_key,
            oauth_token=body.oauth_token,
            api_key_env=body.api_key_env,
            github_id=eff_gh_id,
            fork_repo=eff_fork,
            base_url=body.base_url,
            region=body.region,
            wire_api=body.wire_api,
            models=body.models,
        )
    except ValueError as exc:
        raise ControlError(422, "invalid_body", str(exc)) from exc

    if body.pricing is not None:
        clean_pricing = body.pricing.to_clean_dict()
        if clean_pricing:
            meta["pricing"] = clean_pricing
    if body.daily_budget_usd is not None and body.daily_budget_usd > 0:
        meta["daily_budget_usd"] = float(body.daily_budget_usd)
    if body.weekly_budget_usd is not None and body.weekly_budget_usd > 0:
        meta["weekly_budget_usd"] = float(body.weekly_budget_usd)

    roles = list(body.roles) if body.roles is not None else default_roles_for(body.provider, has_fork=bool(eff_fork))
    pool = _ensure_pool_with_keyring(ctx)
    entry = BundleAccountEntry(
        name=body.name,
        provider=body.provider,
        subject=None,
        roles=roles,
        priority=body.priority,
        max_concurrent=body.max_concurrent or default_concurrency_for(body.provider),
        weekly_min=body.weekly_min,
        five_hour_min=body.five_hour_min,
        daily_token_limit=body.daily_token_limit,
        weekly_token_limit=body.weekly_token_limit,
        daily_request_limit=body.daily_request_limit,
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


@register("accounts.login.start", "write", AccountLoginStartBody)
def handle_accounts_login_start(ctx: Any, body: AccountLoginStartBody, actor: str) -> dict[str, Any]:
    _validate_account_name(body.name)
    if body.provider in ("github", "openai_compat", "anthropic_compat", "gemini_api"):
        raise ControlError(422, "invalid_body", f"{body.provider} accounts must use direct creation (accounts.create)")

    with session_scope(ctx.engine) as s:
        exists = s.scalar(select(Account.id).where(Account.name == body.name)) is not None
    if exists and not body.overwrite:
        raise ControlError(409, "already_exists", f"account {body.name} already exists")

    pool = _ensure_pool_with_keyring(ctx)
    mgr = _login_manager_for(ctx)
    roles = list(body.roles) if body.roles is not None else default_roles_for(body.provider)

    def _on_complete(staging_home: Path) -> dict[str, Any]:
        creds, meta = extract_sandbox_login_credentials(
            body.provider,
            staging_home,
            zai_api_key=body.zai_api_key,
        )
        entry = BundleAccountEntry(
            name=body.name,
            provider=body.provider,
            subject=None,
            roles=roles,
            priority=body.priority,
            max_concurrent=body.max_concurrent or default_concurrency_for(body.provider),
            weekly_min=body.weekly_min,
            five_hour_min=body.five_hour_min,
            daily_token_limit=body.daily_token_limit,
            weekly_token_limit=body.weekly_token_limit,
            daily_request_limit=body.daily_request_limit,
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
            provider=body.provider,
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
            {"actor": actor, "account": body.name, "provider": body.provider, "session_id": sess_info["session_id"]},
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
                val = getattr(body, nullable_field)
                if nullable_field in ("daily_token_limit", "weekly_token_limit", "daily_request_limit") and val == 0:
                    val = None
                setattr(a, nullable_field, val)

        meta = dict(a.metadata_json or {})
        meta_changed = False
        if "models" in fields_set:
            clean_models = [str(m).strip() for m in (body.models or []) if isinstance(m, str) and m.strip()]
            if clean_models:
                meta["models"] = list(dict.fromkeys(clean_models))
            else:
                meta.pop("models", None)
            meta_changed = True
        if "base_url" in fields_set:
            if a.provider == "openai_compat":
                from tlmc.accounts.adapters.open_api import normalize_openai_compat_base_url

                bu = normalize_openai_compat_base_url(body.base_url) or ""
            else:
                bu = (body.base_url or "").strip().rstrip("/")
            if bu:
                meta["base_url"] = bu
            else:
                meta.pop("base_url", None)
            meta_changed = True
        if "region" in fields_set:
            if body.region:
                meta["region"] = body.region
            else:
                meta.pop("region", None)
            meta_changed = True
        if "wire_api" in fields_set:
            if body.wire_api:
                meta["wire_api"] = body.wire_api
            else:
                meta.pop("wire_api", None)
            meta_changed = True
        if "pricing" in fields_set:
            clean_pricing = body.pricing.to_clean_dict() if body.pricing is not None else {}
            if clean_pricing:
                meta["pricing"] = clean_pricing
            else:
                meta.pop("pricing", None)
            meta_changed = True
        if "daily_budget_usd" in fields_set:
            if body.daily_budget_usd is not None and body.daily_budget_usd > 0:
                meta["daily_budget_usd"] = float(body.daily_budget_usd)
            else:
                meta.pop("daily_budget_usd", None)
            meta_changed = True
        if "weekly_budget_usd" in fields_set:
            if body.weekly_budget_usd is not None and body.weekly_budget_usd > 0:
                meta["weekly_budget_usd"] = float(body.weekly_budget_usd)
            else:
                meta.pop("weekly_budget_usd", None)
            meta_changed = True
        if meta_changed:
            a.metadata_json = meta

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
