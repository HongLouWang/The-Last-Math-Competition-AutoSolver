"""Dedicated GitHub credential pool (`tlmc.github_accounts`) control RPC handlers."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from tlmc.accounts.crypto import MasterKeyRing, ensure_master_key
from tlmc.config import load_secrets, load_settings, secrets_path
from tlmc.control.registry import ControlError, register
from tlmc.db.models import GitHubAccount, Submission
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.github_pool import GitHubAccountPool, GitHubAccountRecord
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.wiring import build_keyring

_GH_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_RESERVED_GH_NAMES = frozenset({"test"})


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyGitHubBody(_StrictBody):
    pass


class GitHubCreateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    github_id: str = Field(..., min_length=1, max_length=128)
    fork_repo: str | None = Field(None, max_length=200)
    token: str = Field(..., min_length=1, max_length=4096)
    can_sync: bool = True
    can_submit: bool = False
    priority: int = Field(100, ge=0)
    max_concurrent: int = Field(8, ge=1)
    min_remaining_ratio: float = Field(0.05, ge=0.0, le=1.0)
    overwrite: bool = False


class GitHubUpdateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    github_id: str | None = Field(None, min_length=1, max_length=128)
    fork_repo: str | None = Field(None, max_length=200)
    token: str | None = Field(None, min_length=1, max_length=4096)
    can_sync: bool | None = None
    can_submit: bool | None = None
    priority: int | None = Field(None, ge=0)
    max_concurrent: int | None = Field(None, ge=1)
    min_remaining_ratio: float | None = Field(None, ge=0.0, le=1.0)


class GitHubNameBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)


class GitHubDisableBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    reason: str = Field("manual disable", max_length=500)


class GitHubTestBody(_StrictBody):
    name: str | None = Field(None, min_length=1, max_length=64)
    token: str | None = Field(None, min_length=1, max_length=4096)
    github_id: str | None = Field(None, max_length=128)
    fork_repo: str | None = Field(None, max_length=200)


class GitHubRemoveBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    force: bool = False


def _iso(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    return val


def _validate_name(name: str) -> None:
    if not _GH_NAME_RE.match(name) or name in _RESERVED_GH_NAMES:
        raise ControlError(422, "invalid_body", f"invalid github account name: {name!r}")


def _settings_for(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    try:
        return load_settings()
    except FileNotFoundError:
        return ctx.settings


def _routing_cache(ctx: Any) -> RoutingSnapshotCache:
    cache = getattr(ctx, "routing_cache", None)
    if cache is not None:
        return cache
    return RoutingSnapshotCache(ctx.engine, getattr(ctx, "redis_state", None))


def _github_pool(ctx: Any, *, ensure_key: bool = False) -> GitHubAccountPool:
    ring = build_keyring(ctx)
    if ring is None and ensure_key:
        sk_path = Path(getattr(ctx, "secrets_path", None) or secrets_path())
        key_spec = ensure_master_key(sk_path)
        if getattr(ctx, "secrets", None) is not None:
            try:
                ctx.secrets = load_secrets(sk_path)
            except Exception:  # noqa: BLE001
                pass
        ring = MasterKeyRing.from_sources(None, key_spec, None)
    return GitHubAccountPool(
        engine=ctx.engine,
        redis_state=ctx.redis_state,
        keyring=ring,
        routing_cache=_routing_cache(ctx),
    )


def _serialize_github(
    acct: GitHubAccount | GitHubAccountRecord,
    pool: GitHubAccountPool,
    now: datetime,
) -> dict[str, Any]:
    active = pool.leases.active_count(acct.id, now.timestamp(), stale_s=300)
    return {
        "id": str(acct.id),
        "name": acct.name,
        "github_id": acct.github_id,
        "fork_repo": acct.fork_repo,
        "can_sync": bool(acct.can_sync),
        "can_submit": bool(acct.can_submit),
        "priority": acct.priority,
        "max_concurrent": acct.max_concurrent,
        "active_leases": active,
        "min_remaining_ratio": float(acct.min_remaining_ratio),
        "status": acct.status,
        "status_reason": acct.status_reason,
        "cooldown_until": _iso(acct.cooldown_until),
        "rate_limit_remaining": acct.rate_limit_remaining,
        "rate_limit_limit": acct.rate_limit_limit,
        "rate_limit_reset_at": _iso(acct.rate_limit_reset_at),
        "last_checked_at": _iso(acct.last_checked_at),
        "last_used_at": _iso(acct.last_used_at),
        "created_at": _iso(acct.created_at),
    }


@register("github.list", "read", EmptyGitHubBody)
def handle_github_list(ctx: Any, _body: EmptyGitHubBody, _actor: str) -> dict[str, Any]:
    settings = _settings_for(ctx)
    pool = _github_pool(ctx)
    now = utcnow()
    accts = pool.list_accounts()
    return {
        "upstream_repo": settings.upstream_repo,
        "items": [_serialize_github(a, pool, now) for a in accts],
    }


@register("github.create", "write", GitHubCreateBody)
def handle_github_create(ctx: Any, body: GitHubCreateBody, actor: str) -> dict[str, Any]:
    _validate_name(body.name)
    pool = _github_pool(ctx, ensure_key=True)
    if not body.overwrite and pool.get_account(body.name) is not None:
        raise ControlError(409, "already_exists", f"github account {body.name!r} already exists")
    try:
        rec = pool.upsert_account(
            name=body.name,
            github_id=body.github_id,
            fork_repo=body.fork_repo,
            token=body.token,
            can_sync=body.can_sync,
            can_submit=body.can_submit,
            priority=body.priority,
            max_concurrent=body.max_concurrent,
            min_remaining_ratio=body.min_remaining_ratio,
            overwrite=body.overwrite,
        )
    except ValueError as exc:
        raise ControlError(422, "invalid_body", str(exc)) from exc

    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_github_create",
            {
                "actor": actor,
                "account": rec.name,
                "github_id": rec.github_id,
                "can_sync": rec.can_sync,
                "can_submit": rec.can_submit,
            },
        )
    return {"github_account": _serialize_github(rec, pool, utcnow())}


@register("github.update", "write", GitHubUpdateBody)
def handle_github_update(ctx: Any, body: GitHubUpdateBody, actor: str) -> dict[str, Any]:
    fields_set = body.model_fields_set - {"name"}
    needs_key = "token" in fields_set and body.token is not None
    pool = _github_pool(ctx, ensure_key=needs_key)
    now = utcnow()

    with session_scope(ctx.engine) as s:
        row = s.scalar(select(GitHubAccount).where(GitHubAccount.name == body.name).with_for_update())
        if row is None:
            raise ControlError(404, "not_found", f"github account {body.name!r} not found")

        new_github_id = body.github_id.strip() if ("github_id" in fields_set and body.github_id is not None) else row.github_id
        new_fork = ((body.fork_repo or "").strip() or None) if "fork_repo" in fields_set else row.fork_repo
        new_can_sync = bool(body.can_sync) if ("can_sync" in fields_set and body.can_sync is not None) else bool(row.can_sync)
        new_can_submit = bool(body.can_submit) if ("can_submit" in fields_set and body.can_submit is not None) else bool(row.can_submit)

        if new_can_submit and not new_fork:
            raise ControlError(422, "invalid_body", "fork_repo is required when can_submit is true")

        row.github_id = new_github_id
        row.fork_repo = new_fork
        row.can_sync = new_can_sync
        row.can_submit = new_can_submit
        if "priority" in fields_set and body.priority is not None:
            row.priority = body.priority
        if "max_concurrent" in fields_set and body.max_concurrent is not None:
            row.max_concurrent = body.max_concurrent
        if "min_remaining_ratio" in fields_set and body.min_remaining_ratio is not None:
            row.min_remaining_ratio = float(body.min_remaining_ratio)

        if needs_key and body.token and body.token.strip():
            assert pool.keyring is not None
            env, sha = pool.keyring.encrypt_json(row.id, "github", {"token": body.token.strip()})
            row.encrypted_token = env
            row.token_sha256 = sha
            row.credentials_version = (row.credentials_version or 1) + 1
            row.status = "active"
            row.status_reason = None
            row.cooldown_until = None

        add_event(
            s,
            "ctl_github_update",
            {"actor": actor, "account": row.name, "fields": sorted(fields_set)},
        )
        s.flush()
        out = _serialize_github(row, pool, now)

    _routing_cache(ctx).bump()
    return {"github_account": out}


@register("github.enable", "write", GitHubNameBody)
def handle_github_enable(ctx: Any, body: GitHubNameBody, actor: str) -> dict[str, Any]:
    pool = _github_pool(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        row = s.scalar(select(GitHubAccount).where(GitHubAccount.name == body.name).with_for_update())
        if row is None:
            raise ControlError(404, "not_found", f"github account {body.name!r} not found")
        row.status = "active"
        row.status_reason = None
        row.cooldown_until = None
        add_event(s, "ctl_github_enable", {"actor": actor, "account": row.name})
        s.flush()
        out = _serialize_github(row, pool, now)
    _routing_cache(ctx).bump()
    return {"github_account": out}


@register("github.disable", "write", GitHubDisableBody)
def handle_github_disable(ctx: Any, body: GitHubDisableBody, actor: str) -> dict[str, Any]:
    pool = _github_pool(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        row = s.scalar(select(GitHubAccount).where(GitHubAccount.name == body.name).with_for_update())
        if row is None:
            raise ControlError(404, "not_found", f"github account {body.name!r} not found")
        row.status = "disabled"
        row.status_reason = body.reason
        add_event(s, "ctl_github_disable", {"actor": actor, "account": row.name, "reason": body.reason})
        s.flush()
        out = _serialize_github(row, pool, now)
    _routing_cache(ctx).bump()
    return {"github_account": out}


@register("github.test", "write", GitHubTestBody)
def handle_github_test(ctx: Any, body: GitHubTestBody, _actor: str) -> dict[str, Any]:
    fields_set = body.model_fields_set
    pool = _github_pool(ctx, ensure_key=bool(body.name and not body.token))
    acct_id: uuid.UUID | None = None

    if body.name:
        rec = pool.get_account(body.name)
        if rec is None:
            raise ControlError(404, "not_found", f"github account {body.name!r} not found")
        acct_id = rec.id
        token = (body.token or "").strip()
        if not token:
            if pool.keyring is None:
                raise ControlError(409, "no_keyring", "account master keyring is not configured")
            token = pool._decrypt_token(rec)
        github_id = body.github_id if "github_id" in fields_set else rec.github_id
        fork_repo = body.fork_repo if "fork_repo" in fields_set else rec.fork_repo
    else:
        token = (body.token or "").strip()
        if not token:
            raise ControlError(422, "invalid_body", "token is required when name is not provided")
        github_id = body.github_id
        fork_repo = body.fork_repo

    result = pool.test_token(token, github_id=github_id, fork_repo=fork_repo)
    if acct_id is not None and result.get("ok"):
        now = utcnow()
        with session_scope(ctx.engine) as s:
            row = s.get(GitHubAccount, acct_id)
            if row is not None:
                if result.get("rate_limit_remaining") is not None:
                    row.rate_limit_remaining = int(result["rate_limit_remaining"])
                if result.get("rate_limit_limit") is not None:
                    row.rate_limit_limit = int(result["rate_limit_limit"])
                if result.get("rate_limit_reset_at"):
                    try:
                        row.rate_limit_reset_at = datetime.fromisoformat(result["rate_limit_reset_at"])
                    except ValueError:
                        pass
                row.last_checked_at = now
    return result


@register("github.remove", "write", GitHubRemoveBody)
def handle_github_remove(ctx: Any, body: GitHubRemoveBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        row = s.scalar(select(GitHubAccount).where(GitHubAccount.name == body.name).with_for_update())
        if row is None:
            raise ControlError(404, "not_found", f"github account {body.name!r} not found")
        for sub in s.scalars(select(Submission).where(Submission.github_account_id == row.id)):
            sub.github_account_id = None
        s.delete(row)
        add_event(
            s,
            "ctl_github_remove",
            {"actor": actor, "account": body.name, "force": body.force},
        )
    _routing_cache(ctx).bump()
    return {"removed": body.name}
