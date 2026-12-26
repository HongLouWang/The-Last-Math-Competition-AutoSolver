"""Control RPC handlers for agent profiles, role routes, redacted bundle export/import, and routing revisions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.accounts.pool import AccountPool
from tlmc.agents.spec import CodingAgentId
from tlmc.config import load_settings
from tlmc.control.registry import ControlError, register
from tlmc.db.models import (
    Account,
    AgentProfile,
    ProfileAccount,
    Provider,
    RoleRoute,
    RoleRouteStep,
    RoutingRevision,
)
from tlmc.db.session import session_scope
from tlmc.routing.bundles import export_routing_bundle, import_routing_bundle
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.repo import InUseError, RoutingRepository, RoutingValidationError

_ROLE_ORDER: tuple[str, ...] = ("triage", "prover", "reviewer", "rework")


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyBody(_StrictBody):
    pass


class ProfileCreateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    coding_agent: CodingAgentId
    provider_id: str = Field(..., min_length=1, max_length=64)
    model_id: str = Field(..., min_length=1, max_length=256)
    thinking_effort: str | None = Field(None, max_length=32)
    description: str | None = Field(None, max_length=512)
    allowed_accounts: list[str] = Field(default_factory=list)


class ProfileUpdateBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)
    new_name: str | None = Field(None, min_length=1, max_length=64)
    coding_agent: CodingAgentId | None = None
    provider_id: str | None = Field(None, min_length=1, max_length=64)
    model_id: str | None = Field(None, min_length=1, max_length=256)
    thinking_effort: str | None = Field(None, max_length=32)
    description: str | None = Field(None, max_length=512)
    allowed_accounts: list[str] | None = None


class ProfileDeleteBody(_StrictBody):
    name: str = Field(..., min_length=1, max_length=64)


class RoleUpdateBody(_StrictBody):
    role: str = Field(..., min_length=1, max_length=32)
    enabled: bool | None = None
    follow_role: str | None = Field(None, max_length=32)
    steps: list[str] | None = None
    selection_policy: str | None = Field(None, max_length=32)
    weekly_min: float | None = Field(None, ge=0.0, le=1.0)
    five_hour_min: float | None = Field(None, ge=0.0, le=1.0)
    timeout_hours: float | None = Field(None, gt=0.0)
    extra_options: dict[str, Any] | None = None


class RoutingImportBody(_StrictBody):
    bundle: dict[str, Any]
    overwrite: bool = False


class RoutingRevisionsBody(_StrictBody):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _routing_cache(ctx: Any) -> RoutingSnapshotCache:
    cache = getattr(ctx, "routing_cache", None)
    if cache is not None:
        return cache
    return RoutingSnapshotCache(ctx.engine, getattr(ctx, "redis_state", None))


def _routing_repo(ctx: Any) -> RoutingRepository:
    return RoutingRepository(ctx.engine, _routing_cache(ctx))


def _settings_fn(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        return lambda: settings
    return load_settings


def _map_validation_error(exc: RoutingValidationError) -> ControlError:
    msg = str(exc)
    low = msg.lower()
    if "does not exist" in low or "missing profile" in low:
        return ControlError(404, "not_found", msg)
    if "already exists" in low:
        return ControlError(409, "already_exists", msg)
    return ControlError(422, "invalid", msg)


def _serialize_profiles(ctx: Any) -> list[dict[str, Any]]:
    with session_scope(ctx.engine) as s:
        provider_kinds: dict[str, str] = {
            pid: kind for pid, kind in s.execute(select(Provider.id, Provider.kind))
        }
        acct_names_by_prof: dict[str, list[str]] = {}
        for pname, aname in s.execute(
            select(ProfileAccount.profile_name, Account.name)
            .join(Account, Account.id == ProfileAccount.account_id)
            .order_by(ProfileAccount.profile_name, Account.name)
        ):
            acct_names_by_prof.setdefault(pname, []).append(aname)

        roles_by_prof: dict[str, list[str]] = {}
        for pname, rname in s.execute(
            select(RoleRouteStep.profile_name, RoleRouteStep.role).order_by(
                RoleRouteStep.profile_name, RoleRouteStep.role
            )
        ):
            lst = roles_by_prof.setdefault(pname, [])
            if rname not in lst:
                lst.append(rname)

        return [
            {
                "name": p.name,
                "coding_agent": p.coding_agent,
                "provider_id": p.provider_id,
                "provider_kind": provider_kinds.get(p.provider_id, "metered_api"),
                "model_id": p.model_id,
                "thinking_effort": p.thinking_effort,
                "description": p.description,
                "allowed_accounts": acct_names_by_prof.get(p.name, []),
                "referenced_by_roles": roles_by_prof.get(p.name, []),
            }
            for p in s.scalars(select(AgentProfile).order_by(AgentProfile.name))
        ]


def _serialize_profile_by_name(ctx: Any, name: str) -> dict[str, Any]:
    for item in _serialize_profiles(ctx):
        if item["name"] == name:
            return item
    raise ControlError(404, "not_found", f"profile {name!r} does not exist")


def _compute_role_slots(ctx: Any, role: str) -> int:
    try:
        pool = AccountPool(
            engine=ctx.engine,
            settings_fn=_settings_fn(ctx),
            redis_state=ctx.redis_state,
            keyring=None,
            sandboxes_dir=None,
            routing_cache=_routing_cache(ctx),
        )
        return int(pool.available_slots(role))  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001
        return 0


def _serialize_roles(ctx: Any) -> list[dict[str, Any]]:
    cache = _routing_cache(ctx)
    snap = cache.get(force=True)
    order_index = {name: idx for idx, name in enumerate(_ROLE_ORDER)}

    with session_scope(ctx.engine) as s:
        routes = list(s.scalars(select(RoleRoute)))
        steps_by_role: dict[str, list[str]] = {}
        for st in s.scalars(select(RoleRouteStep).order_by(RoleRouteStep.role, RoleRouteStep.step_idx)):
            steps_by_role.setdefault(st.role, []).append(st.profile_name)

        routes.sort(key=lambda r: (order_index.get(r.role, 99), r.role))
        items: list[dict[str, Any]] = []
        for r in routes:
            raw_steps = steps_by_role.get(r.role, [])
            try:
                eff_route, _ = snap.resolve_role(r.role)
                effective_steps = list(eff_route.steps)
            except (KeyError, ValueError):
                effective_steps = list(raw_steps)
            items.append(
                {
                    "role": r.role,
                    "enabled": bool(r.enabled),
                    "follow_role": r.follow_role,
                    "steps": raw_steps,
                    "effective_steps": effective_steps,
                    "selection_policy": r.selection_policy,
                    "weekly_min": float(r.weekly_min),
                    "five_hour_min": float(r.five_hour_min),
                    "timeout_hours": float(r.timeout_hours),
                    "extra_options": dict(r.extra_options or {}),
                    "available_slots": _compute_role_slots(ctx, r.role),
                }
            )
    return items


def _serialize_role_by_name(ctx: Any, role: str) -> dict[str, Any]:
    for item in _serialize_roles(ctx):
        if item["role"] == role:
            return item
    raise ControlError(404, "not_found", f"role route {role!r} does not exist")


@register("profiles.list", "read", EmptyBody)
def profiles_list(ctx: Any, body: EmptyBody, actor: str) -> dict[str, Any]:
    _ = body, actor
    return {"items": _serialize_profiles(ctx)}


@register("profiles.create", "write", ProfileCreateBody)
def profiles_create(ctx: Any, body: ProfileCreateBody, actor: str) -> dict[str, Any]:
    cleaned = body.name.strip()
    with session_scope(ctx.engine) as s:
        if s.get(AgentProfile, cleaned) is not None:
            raise ControlError(409, "already_exists", f"profile {cleaned!r} already exists")
    repo = _routing_repo(ctx)
    try:
        prof = repo.upsert_profile(
            cleaned,
            body.coding_agent,
            body.provider_id,
            body.model_id,
            thinking_effort=body.thinking_effort,
            allowed_account_names=body.allowed_accounts,
            description=body.description,
            actor=actor,
        )
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"profile": _serialize_profile_by_name(ctx, prof.name)}


@register("profiles.update", "write", ProfileUpdateBody)
def profiles_update(ctx: Any, body: ProfileUpdateBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        existing = s.get(AgentProfile, body.name)
        if existing is None:
            raise ControlError(404, "not_found", f"profile {body.name!r} does not exist")
        cur_agent: CodingAgentId = existing.coding_agent  # type: ignore[assignment]
        cur_provider_id = existing.provider_id
        cur_model_id = existing.model_id
        cur_effort = existing.thinking_effort
        cur_desc = existing.description

    fset = body.model_fields_set
    coding_agent: CodingAgentId = body.coding_agent if ("coding_agent" in fset and body.coding_agent is not None) else cur_agent
    provider_id = body.provider_id if ("provider_id" in fset and body.provider_id is not None) else cur_provider_id
    model_id = body.model_id if ("model_id" in fset and body.model_id is not None) else cur_model_id
    thinking_effort = body.thinking_effort if "thinking_effort" in fset else cur_effort
    description = body.description if "description" in fset else cur_desc
    allowed_accounts = body.allowed_accounts if "allowed_accounts" in fset else None
    new_name = body.new_name if ("new_name" in fset and body.new_name is not None) else None

    repo = _routing_repo(ctx)
    try:
        prof = repo.upsert_profile(
            body.name,
            coding_agent,
            provider_id,
            model_id,
            thinking_effort=thinking_effort,
            allowed_account_names=allowed_accounts,
            new_name=new_name,
            description=description,
            actor=actor,
        )
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"profile": _serialize_profile_by_name(ctx, prof.name)}


@register("profiles.delete", "write", ProfileDeleteBody)
def profiles_delete(ctx: Any, body: ProfileDeleteBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    try:
        repo.delete_profile(body.name, actor=actor)
    except InUseError as exc:
        raise ControlError(409, "in_use", str(exc)) from exc
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"deleted": body.name}


@register("roles.list", "read", EmptyBody)
def roles_list(ctx: Any, body: EmptyBody, actor: str) -> dict[str, Any]:
    _ = body, actor
    return {"items": _serialize_roles(ctx)}


@register("roles.update", "write", RoleUpdateBody)
def roles_update(ctx: Any, body: RoleUpdateBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    kwargs: dict[str, Any] = {"actor": actor}
    for field_name in (
        "enabled",
        "follow_role",
        "steps",
        "selection_policy",
        "weekly_min",
        "five_hour_min",
        "timeout_hours",
        "extra_options",
    ):
        if field_name in body.model_fields_set:
            kwargs[field_name] = getattr(body, field_name)
    try:
        repo.update_role_route(body.role, **kwargs)
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"role": _serialize_role_by_name(ctx, body.role)}


@register("routing.export", "read", EmptyBody)
def routing_export(ctx: Any, body: EmptyBody, actor: str) -> dict[str, Any]:
    _ = body, actor
    bundle = export_routing_bundle(ctx.engine, include_encrypted_secrets=False)
    return {"bundle": bundle}


@register("routing.import", "write", RoutingImportBody)
def routing_import(ctx: Any, body: RoutingImportBody, actor: str) -> dict[str, Any]:
    if not isinstance(body.bundle, dict):
        raise ControlError(422, "invalid", "bundle must be a JSON object")
    if (
        "accounts" in body.bundle
        or "github_accounts" in body.bundle
        or body.bundle.get("includes_encrypted_secrets") is True
    ):
        raise ControlError(
            422,
            "secrets_disallowed_over_rpc",
            "routing bundles containing accounts or github_accounts cannot be imported over control RPC; use the local CLI",
        )
    try:
        summary = import_routing_bundle(
            ctx.engine,
            _routing_cache(ctx),
            body.bundle,
            overwrite=body.overwrite,
            allow_secrets=False,
            actor=actor,
        )
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"summary": summary}


@register("routing.revisions", "read", RoutingRevisionsBody)
def routing_revisions(ctx: Any, body: RoutingRevisionsBody, actor: str) -> dict[str, Any]:
    _ = actor
    with session_scope(ctx.engine) as s:
        total = int(s.scalar(select(func.count()).select_from(RoutingRevision)) or 0)
        rows = list(
            s.scalars(
                select(RoutingRevision)
                .order_by(RoutingRevision.id.desc())
                .limit(body.limit)
                .offset(body.offset)
            )
        )
        items = [
            {
                "id": r.id,
                "ts": _iso(r.ts),
                "actor": r.actor,
                "action": r.action,
                "reason": r.reason,
                "diff": dict(r.diff or {}),
            }
            for r in rows
        ]
    return {"total": total, "items": items}
