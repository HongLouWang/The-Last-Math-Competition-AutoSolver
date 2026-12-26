"""Control RPC handlers for routing capabilities, providers, model catalog, and 6-rate pricing."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.accounts.connection_test import discover_provider_models
from tlmc.agents.spec import agent_capabilities_payload
from tlmc.control.registry import ControlError, register
from tlmc.db.models import Account, AgentProfile, Provider, ProviderModel
from tlmc.db.session import session_scope
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import BUILTIN_SUBSCRIPTION_PROVIDERS, METERED_PROVIDER_PRESETS
from tlmc.routing.repo import (
    InUseError,
    RoutingRepository,
    RoutingValidationError,
    record_routing_revision,
)
from tlmc.wiring import build_keyring


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyBody(_StrictBody):
    pass


class ProvidersListBody(_StrictBody):
    kind: str | None = None
    enabled_only: bool = False


class ProviderModelInput(_StrictBody):
    model_id: str = Field(..., min_length=1, max_length=256)
    display_name: str | None = Field(None, max_length=256)
    input_per_1m_usd: float | None = Field(None, ge=0.0)
    output_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_hit_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_miss_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_write_30m_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_write_12h_per_1m_usd: float | None = Field(None, ge=0.0)
    source: str = Field("manual", max_length=32)


class ProviderCreateBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=128)
    protocol: str = Field(..., min_length=1, max_length=32)
    base_url: str = Field(..., min_length=1, max_length=512)
    custom_headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    models: list[ProviderModelInput] = Field(default_factory=list)


class ProviderUpdateBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=64)
    display_name: str | None = Field(None, max_length=128)
    protocol: str | None = Field(None, max_length=32)
    base_url: str | None = Field(None, max_length=512)
    custom_headers: dict[str, str] | None = None
    enabled: bool | None = None


class ProviderDeleteBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=64)


class ProviderDiscoverModelsBody(_StrictBody):
    provider_id: str = Field(..., min_length=1, max_length=64)
    account_name: str | None = Field(None, max_length=64)
    api_key: str | None = Field(None, max_length=4096)
    save: bool = True


class ProviderUpsertModelBody(_StrictBody):
    provider_id: str = Field(..., min_length=1, max_length=64)
    model_id: str = Field(..., min_length=1, max_length=256)
    display_name: str | None = Field(None, max_length=256)
    input_per_1m_usd: float | None = Field(None, ge=0.0)
    output_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_hit_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_miss_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_write_30m_per_1m_usd: float | None = Field(None, ge=0.0)
    cache_write_12h_per_1m_usd: float | None = Field(None, ge=0.0)
    source: str = Field("manual", max_length=32)


class ProviderDeleteModelBody(_StrictBody):
    provider_id: str = Field(..., min_length=1, max_length=64)
    model_id: str = Field(..., min_length=1, max_length=256)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _routing_cache(ctx: Any) -> RoutingSnapshotCache:
    cache = getattr(ctx, "routing_cache", None)
    if cache is not None:
        return cache
    return RoutingSnapshotCache(ctx.engine, getattr(ctx, "redis_state", None))


def _routing_repo(ctx: Any) -> RoutingRepository:
    return RoutingRepository(ctx.engine, _routing_cache(ctx))


def _serialize_model(row: ProviderModel) -> dict[str, Any]:
    return {
        "provider_id": row.provider_id,
        "model_id": row.model_id,
        "display_name": row.display_name,
        "input_per_1m_usd": row.input_per_1m_usd,
        "output_per_1m_usd": row.output_per_1m_usd,
        "cache_hit_per_1m_usd": row.cache_hit_per_1m_usd,
        "cache_miss_per_1m_usd": row.cache_miss_per_1m_usd,
        "cache_write_30m_per_1m_usd": row.cache_write_30m_per_1m_usd,
        "cache_write_12h_per_1m_usd": row.cache_write_12h_per_1m_usd,
        "source": row.source,
    }


def _serialize_provider_by_id(ctx: Any, provider_id: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        prov = s.get(Provider, provider_id)
        if prov is None:
            raise ControlError(404, "not_found", f"provider {provider_id!r} does not exist")
        models = list(
            s.scalars(
                select(ProviderModel)
                .where(ProviderModel.provider_id == provider_id)
                .order_by(ProviderModel.model_id)
            )
        )
        accounts_count = (
            s.scalar(select(func.count()).select_from(Account).where(Account.provider_id == provider_id)) or 0
        )
        profiles_count = (
            s.scalar(select(func.count()).select_from(AgentProfile).where(AgentProfile.provider_id == provider_id))
            or 0
        )
        return {
            "id": prov.id,
            "display_name": prov.display_name,
            "kind": prov.kind,
            "is_builtin": bool(prov.is_builtin),
            "protocol": prov.protocol,
            "base_url": prov.base_url,
            "custom_headers": dict(prov.custom_headers or {}),
            "enabled": bool(prov.enabled),
            "created_at": _iso(prov.created_at),
            "updated_at": _iso(prov.updated_at),
            "models": [_serialize_model(m) for m in models],
            "accounts_count": int(accounts_count),
            "profiles_count": int(profiles_count),
        }


def _map_validation_error(exc: RoutingValidationError) -> ControlError:
    msg = str(exc)
    low = msg.lower()
    if "does not exist" in low:
        return ControlError(404, "not_found", msg)
    if "already exists" in low:
        return ControlError(409, "already_exists", msg)
    if "cannot delete built-in" in low:
        return ControlError(409, "in_use", msg)
    return ControlError(422, "invalid", msg)


@register("routing.capabilities", "read", EmptyBody)
def routing_capabilities(ctx: Any, body: EmptyBody, actor: str) -> dict[str, Any]:
    _ = ctx, body, actor
    caps = agent_capabilities_payload()
    caps["builtin_providers"] = [dict(p) for p in BUILTIN_SUBSCRIPTION_PROVIDERS]
    caps["metered_presets"] = [
        {
            "preset_id": p["id"],
            **p,
            "models": [dict(m) for m in p.get("models", ())],
        }
        for p in METERED_PROVIDER_PRESETS
    ]
    return caps


@register("providers.list", "read", ProvidersListBody)
def providers_list(ctx: Any, body: ProvidersListBody, actor: str) -> dict[str, Any]:
    _ = actor
    with session_scope(ctx.engine) as s:
        stmt = select(Provider).order_by(Provider.is_builtin.desc(), Provider.id)
        if body.kind:
            stmt = stmt.where(Provider.kind == body.kind)
        if body.enabled_only:
            stmt = stmt.where(Provider.enabled.is_(True))
        provs = list(s.scalars(stmt))

        models_by_pid: dict[str, list[dict[str, Any]]] = {}
        for m in s.scalars(select(ProviderModel).order_by(ProviderModel.provider_id, ProviderModel.model_id)):
            models_by_pid.setdefault(m.provider_id, []).append(_serialize_model(m))

        acct_counts: dict[str, int] = {
            pid: int(cnt)
            for pid, cnt in s.execute(select(Account.provider_id, func.count()).group_by(Account.provider_id))
        }
        prof_counts: dict[str, int] = {
            pid: int(cnt)
            for pid, cnt in s.execute(
                select(AgentProfile.provider_id, func.count()).group_by(AgentProfile.provider_id)
            )
        }

        items = [
            {
                "id": p.id,
                "display_name": p.display_name,
                "kind": p.kind,
                "is_builtin": bool(p.is_builtin),
                "protocol": p.protocol,
                "base_url": p.base_url,
                "custom_headers": dict(p.custom_headers or {}),
                "enabled": bool(p.enabled),
                "created_at": _iso(p.created_at),
                "updated_at": _iso(p.updated_at),
                "models": models_by_pid.get(p.id, []),
                "accounts_count": acct_counts.get(p.id, 0),
                "profiles_count": prof_counts.get(p.id, 0),
            }
            for p in provs
        ]
    return {"items": items}


@register("providers.create", "write", ProviderCreateBody)
def providers_create(ctx: Any, body: ProviderCreateBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    try:
        prov = repo.create_provider(
            body.id,
            body.display_name,
            body.protocol,
            body.base_url,
            custom_headers=body.custom_headers,
            enabled=body.enabled,
            actor=actor,
        )
        for m in body.models:
            repo.upsert_model(
                prov.id,
                m.model_id,
                display_name=m.display_name,
                input_per_1m_usd=m.input_per_1m_usd,
                output_per_1m_usd=m.output_per_1m_usd,
                cache_hit_per_1m_usd=m.cache_hit_per_1m_usd,
                cache_miss_per_1m_usd=m.cache_miss_per_1m_usd,
                cache_write_30m_per_1m_usd=m.cache_write_30m_per_1m_usd,
                cache_write_12h_per_1m_usd=m.cache_write_12h_per_1m_usd,
                source=m.source,
                actor=actor,
            )
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"provider": _serialize_provider_by_id(ctx, prov.id)}


@register("providers.update", "write", ProviderUpdateBody)
def providers_update(ctx: Any, body: ProviderUpdateBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    kwargs: dict[str, Any] = {"actor": actor}
    for field_name in ("display_name", "protocol", "base_url", "custom_headers", "enabled"):
        if field_name in body.model_fields_set:
            kwargs[field_name] = getattr(body, field_name)
    try:
        repo.update_provider(body.id, **kwargs)
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"provider": _serialize_provider_by_id(ctx, body.id)}


@register("providers.delete", "write", ProviderDeleteBody)
def providers_delete(ctx: Any, body: ProviderDeleteBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    try:
        repo.delete_provider(body.id, actor=actor)
    except InUseError as exc:
        raise ControlError(409, "in_use", str(exc)) from exc
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"deleted": body.id}


def _resolve_discovery_api_key(ctx: Any, provider_id: str, body: ProviderDiscoverModelsBody) -> str:
    if body.api_key and body.api_key.strip():
        return body.api_key.strip()

    keyring = build_keyring(ctx)
    if keyring is None:
        raise ControlError(
            422,
            "missing_api_key",
            "api_key is required when no account master key is configured to decrypt saved accounts",
        )

    with session_scope(ctx.engine) as s:
        if body.account_name:
            acct = s.scalar(select(Account).where(Account.name == body.account_name))
            if acct is None:
                raise ControlError(404, "not_found", f"account {body.account_name!r} does not exist")
            if acct.provider_id != provider_id:
                raise ControlError(
                    422,
                    "invalid",
                    f"account {body.account_name!r} belongs to provider {acct.provider_id!r}, not {provider_id!r}",
                )
            candidates = [acct]
        else:
            candidates = list(
                s.scalars(
                    select(Account)
                    .where(Account.provider_id == provider_id, Account.status == "active")
                    .order_by(Account.priority, Account.name)
                )
            )
        for acct in candidates:
            try:
                creds = keyring.decrypt_json(acct.encrypted_credentials, aad=acct.provider_id)
            except Exception:  # noqa: BLE001
                continue
            key = (creds.get("api_key") or creds.get("coding_plan_key") or "").strip()
            if key:
                return key

    raise ControlError(
        422,
        "missing_api_key",
        f"no usable API key found for provider {provider_id!r}; pass api_key or account_name",
    )


@register("providers.discover_models", "write", ProviderDiscoverModelsBody)
def providers_discover_models(ctx: Any, body: ProviderDiscoverModelsBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        prov = s.get(Provider, body.provider_id)
        if prov is None:
            raise ControlError(404, "not_found", f"provider {body.provider_id!r} does not exist")
        protocol = prov.protocol
        base_url = prov.base_url
        custom_headers = dict(prov.custom_headers or {})

    if not base_url:
        raise ControlError(422, "invalid", f"provider {body.provider_id!r} has no base_url for model discovery")

    api_key = _resolve_discovery_api_key(ctx, body.provider_id, body)
    try:
        discovered = discover_provider_models(protocol, base_url, api_key, custom_headers=custom_headers)
    except ValueError as exc:
        raise ControlError(422, "invalid", str(exc)) from exc
    except RuntimeError as exc:
        raise ControlError(502, "upstream_error", str(exc)) from exc

    added_count = 0
    if body.save and discovered:
        with session_scope(ctx.engine) as s:
            existing_ids = set(
                s.scalars(select(ProviderModel.model_id).where(ProviderModel.provider_id == body.provider_id))
            )
            added_ids: list[str] = []
            for mid in discovered:
                if mid not in existing_ids:
                    s.add(
                        ProviderModel(
                            provider_id=body.provider_id,
                            model_id=mid,
                            source="discovered",
                        )
                    )
                    existing_ids.add(mid)
                    added_ids.append(mid)
            added_count = len(added_ids)
            if added_count > 0:
                s.flush()
                record_routing_revision(
                    s,
                    actor=actor,
                    action="provider.discover_models",
                    diff={"provider_id": body.provider_id, "added_models": added_ids},
                )
        if added_count > 0:
            _routing_cache(ctx).bump()

    with session_scope(ctx.engine) as s:
        models = [
            _serialize_model(m)
            for m in s.scalars(
                select(ProviderModel)
                .where(ProviderModel.provider_id == body.provider_id)
                .order_by(ProviderModel.model_id)
            )
        ]

    return {
        "discovered": discovered,
        "added_count": added_count,
        "models": models,
    }


@register("providers.upsert_model", "write", ProviderUpsertModelBody)
def providers_upsert_model(ctx: Any, body: ProviderUpsertModelBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    try:
        row = repo.upsert_model(
            body.provider_id,
            body.model_id,
            display_name=body.display_name,
            input_per_1m_usd=body.input_per_1m_usd,
            output_per_1m_usd=body.output_per_1m_usd,
            cache_hit_per_1m_usd=body.cache_hit_per_1m_usd,
            cache_miss_per_1m_usd=body.cache_miss_per_1m_usd,
            cache_write_30m_per_1m_usd=body.cache_write_30m_per_1m_usd,
            cache_write_12h_per_1m_usd=body.cache_write_12h_per_1m_usd,
            source=body.source,
            actor=actor,
        )
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"model": _serialize_model(row)}


@register("providers.delete_model", "write", ProviderDeleteModelBody)
def providers_delete_model(ctx: Any, body: ProviderDeleteModelBody, actor: str) -> dict[str, Any]:
    repo = _routing_repo(ctx)
    try:
        repo.delete_model(body.provider_id, body.model_id, actor=actor)
    except InUseError as exc:
        raise ControlError(409, "in_use", str(exc)) from exc
    except RoutingValidationError as exc:
        raise _map_validation_error(exc) from exc
    return {"deleted": {"provider_id": body.provider_id, "model_id": body.model_id}}
