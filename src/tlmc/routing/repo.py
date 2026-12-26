"""Transactional CRUD repository for providers, models, profiles, and role routes."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from tlmc.accounts.adapters.open_api import normalize_openai_compat_base_url
from tlmc.agents.spec import CodingAgentId, validate_profile_compatibility
from tlmc.db.models import (
    Account,
    AgentProfile,
    ProfileAccount,
    Provider,
    ProviderModel,
    RoleRoute,
    RoleRouteStep,
    RoutingRevision,
    Task,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.routing.cache import RoutingSnapshotCache

_UNSET: Any = object()

_PROVIDER_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

METERED_PROTOCOLS: tuple[str, ...] = ("openai_chat", "openai_responses", "anthropic_messages", "gemini")
SELECTION_POLICIES: tuple[str, ...] = ("earliest_reset_balanced", "most_headroom", "priority_drain")
VALID_ROLES: tuple[str, ...] = ("triage", "prover", "reviewer", "rework")


class InUseError(ValueError):
    """Raised when deleting an entity that is actively referenced by another routing object."""


class RoutingValidationError(ValueError):
    """Raised when a routing mutation fails domain validation."""


def _validate_price(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RoutingValidationError(f"{name} must be a non-negative number or null")
    fval = float(value)
    if fval < 0.0:
        raise RoutingValidationError(f"{name} must be >= 0.0 (got {fval})")
    return fval


def _normalize_base_url(protocol: str, raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        return None
    if protocol in ("openai_chat", "openai_responses"):
        return normalize_openai_compat_base_url(cleaned)
    return cleaned


def _clean_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    if not headers:
        return {}
    if not isinstance(headers, dict):
        raise RoutingValidationError("custom_headers must be an object mapping header names to strings")
    return {str(k).strip(): str(v) for k, v in headers.items() if str(k).strip()}


def build_redacted_routing_snapshot(session: Session) -> dict[str, Any]:
    """Serialize non-secret routing topology for audit revisions and redacted exports."""
    providers = [
        {
            "id": p.id,
            "display_name": p.display_name,
            "kind": p.kind,
            "is_builtin": bool(p.is_builtin),
            "protocol": p.protocol,
            "base_url": p.base_url,
            "custom_headers": dict(p.custom_headers or {}),
            "enabled": bool(p.enabled),
        }
        for p in session.scalars(select(Provider).order_by(Provider.id))
    ]
    provider_models = [
        {
            "provider_id": m.provider_id,
            "model_id": m.model_id,
            "display_name": m.display_name,
            "input_per_1m_usd": m.input_per_1m_usd,
            "output_per_1m_usd": m.output_per_1m_usd,
            "cache_hit_per_1m_usd": m.cache_hit_per_1m_usd,
            "cache_miss_per_1m_usd": m.cache_miss_per_1m_usd,
            "cache_write_30m_per_1m_usd": m.cache_write_30m_per_1m_usd,
            "cache_write_12h_per_1m_usd": m.cache_write_12h_per_1m_usd,
            "source": m.source,
        }
        for m in session.scalars(select(ProviderModel).order_by(ProviderModel.provider_id, ProviderModel.model_id))
    ]

    acct_names_by_profile: dict[str, list[str]] = {}
    for pname, aname in session.execute(
        select(ProfileAccount.profile_name, Account.name)
        .join(Account, Account.id == ProfileAccount.account_id)
        .order_by(ProfileAccount.profile_name, Account.name)
    ):
        acct_names_by_profile.setdefault(pname, []).append(aname)

    profiles = [
        {
            "name": prof.name,
            "coding_agent": prof.coding_agent,
            "provider_id": prof.provider_id,
            "model_id": prof.model_id,
            "thinking_effort": prof.thinking_effort,
            "description": prof.description,
            "allowed_account_names": acct_names_by_profile.get(prof.name, []),
        }
        for prof in session.scalars(select(AgentProfile).order_by(AgentProfile.name))
    ]

    steps_by_role: dict[str, list[str]] = {}
    for step in session.scalars(select(RoleRouteStep).order_by(RoleRouteStep.role, RoleRouteStep.step_idx)):
        steps_by_role.setdefault(step.role, []).append(step.profile_name)

    role_routes = [
        {
            "role": r.role,
            "enabled": bool(r.enabled),
            "follow_role": r.follow_role,
            "selection_policy": r.selection_policy,
            "weekly_min": float(r.weekly_min),
            "five_hour_min": float(r.five_hour_min),
            "timeout_hours": float(r.timeout_hours),
            "extra_options": dict(r.extra_options or {}),
            "steps": steps_by_role.get(r.role, []),
        }
        for r in session.scalars(select(RoleRoute).order_by(RoleRoute.role))
    ]

    return {
        "providers": providers,
        "provider_models": provider_models,
        "profiles": profiles,
        "role_routes": role_routes,
    }


def record_routing_revision(
    session: Session,
    *,
    actor: str,
    action: str,
    diff: dict[str, Any],
    reason: str | None = None,
) -> RoutingRevision:
    """Persist an audit revision containing the diff and a redacted routing snapshot."""
    rev = RoutingRevision(
        ts=utcnow(),
        actor=actor,
        action=action,
        reason=reason,
        diff=diff,
        snapshot=build_redacted_routing_snapshot(session),
    )
    session.add(rev)
    session.flush()
    return rev


class RoutingRepository:
    """Transactional CRUD over providers, models, profiles, and role routes."""

    def __init__(self, engine: Engine, cache: RoutingSnapshotCache):
        self._engine = engine
        self._cache = cache

    # ------------------------------------------------------------------ providers

    def create_provider(
        self,
        provider_id: str,
        display_name: str,
        protocol: str,
        base_url: str | None,
        *,
        custom_headers: dict[str, str] | None = None,
        enabled: bool = True,
        actor: str = "system",
        reason: str | None = None,
    ) -> Provider:
        pid = provider_id.strip()
        if not _PROVIDER_ID_RE.match(pid):
            raise RoutingValidationError(
                f"invalid provider_id {provider_id!r}; must match {_PROVIDER_ID_RE.pattern}"
            )
        dname = display_name.strip()
        if not dname:
            raise RoutingValidationError("display_name must not be empty")
        if protocol not in METERED_PROTOCOLS:
            raise RoutingValidationError(
                f"unsupported metered_api protocol {protocol!r}; expected one of {METERED_PROTOCOLS}"
            )
        norm_url = _normalize_base_url(protocol, base_url)
        if not norm_url:
            raise RoutingValidationError("base_url is required for metered_api providers")
        headers = _clean_headers(custom_headers)

        with session_scope(self._engine) as s:
            if s.get(Provider, pid) is not None:
                raise RoutingValidationError(f"provider {pid!r} already exists")
            prov = Provider(
                id=pid,
                display_name=dname,
                kind="metered_api",
                is_builtin=False,
                protocol=protocol,
                base_url=norm_url,
                custom_headers=headers,
                enabled=bool(enabled),
            )
            s.add(prov)
            s.flush()
            record_routing_revision(
                s,
                actor=actor,
                action="provider.create",
                reason=reason,
                diff={
                    "provider_id": pid,
                    "display_name": dname,
                    "protocol": protocol,
                    "base_url": norm_url,
                    "custom_headers": headers,
                    "enabled": bool(enabled),
                },
            )
        self._cache.bump()
        return prov

    def update_provider(
        self,
        provider_id: str,
        *,
        display_name: str = _UNSET,
        protocol: str = _UNSET,
        base_url: str | None = _UNSET,
        custom_headers: dict[str, str] | None = _UNSET,
        enabled: bool = _UNSET,
        actor: str = "system",
        reason: str | None = None,
    ) -> Provider:
        with session_scope(self._engine) as s:
            prov = s.get(Provider, provider_id)
            if prov is None:
                raise RoutingValidationError(f"provider {provider_id!r} does not exist")

            diff: dict[str, Any] = {"provider_id": provider_id}
            if prov.is_builtin:
                if protocol is not _UNSET and protocol != prov.protocol:
                    raise RoutingValidationError(f"cannot change protocol of built-in provider {provider_id!r}")
                if base_url is not _UNSET and base_url != prov.base_url:
                    raise RoutingValidationError(f"cannot change base_url of built-in provider {provider_id!r}")

            if display_name is not _UNSET:
                dname = display_name.strip()
                if not dname:
                    raise RoutingValidationError("display_name must not be empty")
                prov.display_name = dname
                diff["display_name"] = dname

            effective_protocol = prov.protocol
            if protocol is not _UNSET and not prov.is_builtin:
                if protocol not in METERED_PROTOCOLS:
                    raise RoutingValidationError(
                        f"unsupported metered_api protocol {protocol!r}; expected one of {METERED_PROTOCOLS}"
                    )
                prov.protocol = protocol
                effective_protocol = protocol
                diff["protocol"] = protocol

            if base_url is not _UNSET and not prov.is_builtin:
                norm_url = _normalize_base_url(effective_protocol, base_url)
                if not norm_url:
                    raise RoutingValidationError("base_url is required for metered_api providers")
                prov.base_url = norm_url
                diff["base_url"] = norm_url

            if custom_headers is not _UNSET:
                headers = _clean_headers(custom_headers)
                prov.custom_headers = headers
                diff["custom_headers"] = headers

            if enabled is not _UNSET:
                prov.enabled = bool(enabled)
                diff["enabled"] = bool(enabled)

            prov.updated_at = utcnow()
            s.flush()
            record_routing_revision(s, actor=actor, action="provider.update", reason=reason, diff=diff)
        self._cache.bump()
        return prov

    def delete_provider(self, provider_id: str, *, actor: str = "system", reason: str | None = None) -> None:
        with session_scope(self._engine) as s:
            prov = s.get(Provider, provider_id)
            if prov is None:
                raise RoutingValidationError(f"provider {provider_id!r} does not exist")
            if prov.is_builtin:
                raise RoutingValidationError(f"cannot delete built-in provider {provider_id!r}")

            acct_names = list(
                s.scalars(select(Account.name).where(Account.provider_id == provider_id).order_by(Account.name))
            )
            profile_names = list(
                s.scalars(
                    select(AgentProfile.name)
                    .where(AgentProfile.provider_id == provider_id)
                    .order_by(AgentProfile.name)
                )
            )
            if acct_names or profile_names:
                parts: list[str] = []
                if acct_names:
                    parts.append(f"accounts={acct_names}")
                if profile_names:
                    parts.append(f"profiles={profile_names}")
                raise InUseError(f"provider {provider_id!r} is still referenced by {', '.join(parts)}")

            s.delete(prov)
            s.flush()
            record_routing_revision(
                s,
                actor=actor,
                action="provider.delete",
                reason=reason,
                diff={"provider_id": provider_id},
            )
        self._cache.bump()

    # ------------------------------------------------------------------ models

    def upsert_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        display_name: str | None = None,
        input_per_1m_usd: float | None = None,
        output_per_1m_usd: float | None = None,
        cache_hit_per_1m_usd: float | None = None,
        cache_miss_per_1m_usd: float | None = None,
        cache_write_30m_per_1m_usd: float | None = None,
        cache_write_12h_per_1m_usd: float | None = None,
        source: str = "manual",
        actor: str = "system",
        reason: str | None = None,
    ) -> ProviderModel:
        mid = model_id.strip()
        if not mid:
            raise RoutingValidationError("model_id must not be empty")

        p_in = _validate_price("input_per_1m_usd", input_per_1m_usd)
        p_out = _validate_price("output_per_1m_usd", output_per_1m_usd)
        p_hit = _validate_price("cache_hit_per_1m_usd", cache_hit_per_1m_usd)
        p_miss = _validate_price("cache_miss_per_1m_usd", cache_miss_per_1m_usd)
        p_w30m = _validate_price("cache_write_30m_per_1m_usd", cache_write_30m_per_1m_usd)
        p_w12h = _validate_price("cache_write_12h_per_1m_usd", cache_write_12h_per_1m_usd)

        with session_scope(self._engine) as s:
            if s.get(Provider, provider_id) is None:
                raise RoutingValidationError(f"provider {provider_id!r} does not exist")

            row = s.get(ProviderModel, (provider_id, mid))
            if row is None:
                row = ProviderModel(
                    provider_id=provider_id,
                    model_id=mid,
                    display_name=display_name,
                    input_per_1m_usd=p_in,
                    output_per_1m_usd=p_out,
                    cache_hit_per_1m_usd=p_hit,
                    cache_miss_per_1m_usd=p_miss,
                    cache_write_30m_per_1m_usd=p_w30m,
                    cache_write_12h_per_1m_usd=p_w12h,
                    source=source,
                )
                s.add(row)
            else:
                row.display_name = display_name
                row.input_per_1m_usd = p_in
                row.output_per_1m_usd = p_out
                row.cache_hit_per_1m_usd = p_hit
                row.cache_miss_per_1m_usd = p_miss
                row.cache_write_30m_per_1m_usd = p_w30m
                row.cache_write_12h_per_1m_usd = p_w12h
                row.source = source
                row.updated_at = utcnow()
            s.flush()
            record_routing_revision(
                s,
                actor=actor,
                action="provider_model.upsert",
                reason=reason,
                diff={
                    "provider_id": provider_id,
                    "model_id": mid,
                    "display_name": display_name,
                    "input_per_1m_usd": p_in,
                    "output_per_1m_usd": p_out,
                    "cache_hit_per_1m_usd": p_hit,
                    "cache_miss_per_1m_usd": p_miss,
                    "cache_write_30m_per_1m_usd": p_w30m,
                    "cache_write_12h_per_1m_usd": p_w12h,
                    "source": source,
                },
            )
        self._cache.bump()
        return row

    def delete_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        actor: str = "system",
        reason: str | None = None,
    ) -> None:
        with session_scope(self._engine) as s:
            row = s.get(ProviderModel, (provider_id, model_id))
            if row is None:
                raise RoutingValidationError(f"model {(provider_id, model_id)!r} does not exist")

            referencing = list(
                s.scalars(
                    select(AgentProfile.name)
                    .where(AgentProfile.provider_id == provider_id, AgentProfile.model_id == model_id)
                    .order_by(AgentProfile.name)
                )
            )
            if referencing:
                raise InUseError(
                    f"model {provider_id}/{model_id} is still referenced by profiles={referencing}"
                )

            s.delete(row)
            s.flush()
            record_routing_revision(
                s,
                actor=actor,
                action="provider_model.delete",
                reason=reason,
                diff={"provider_id": provider_id, "model_id": model_id},
            )
        self._cache.bump()

    # ------------------------------------------------------------------ profiles

    def upsert_profile(
        self,
        name: str,
        coding_agent: CodingAgentId,
        provider_id: str,
        model_id: str,
        thinking_effort: str | None = None,
        allowed_account_names: Iterable[str] | None = None,
        *,
        new_name: str | None = None,
        description: str | None = None,
        actor: str = "system",
        reason: str | None = None,
    ) -> AgentProfile:
        cleaned_name = name.strip()
        if not _PROFILE_NAME_RE.match(cleaned_name):
            raise RoutingValidationError(
                f"invalid profile name {name!r}; must match {_PROFILE_NAME_RE.pattern}"
            )
        target_name = new_name.strip() if new_name is not None else cleaned_name
        if not _PROFILE_NAME_RE.match(target_name):
            raise RoutingValidationError(
                f"invalid target profile name {new_name!r}; must match {_PROFILE_NAME_RE.pattern}"
            )
        cleaned_model = model_id.strip()

        with session_scope(self._engine) as s:
            prov = s.get(Provider, provider_id)
            if prov is None:
                raise RoutingValidationError(f"provider {provider_id!r} does not exist")

            err = validate_profile_compatibility(
                coding_agent=coding_agent,
                provider_id=provider_id,
                provider_kind=prov.kind,
                model_id=cleaned_model,
                thinking_effort=thinking_effort,
            )
            if err is not None:
                raise RoutingValidationError(err)

            # Auto-upsert (provider_id, model_id) into provider_models if missing.
            if s.get(ProviderModel, (provider_id, cleaned_model)) is None:
                s.add(
                    ProviderModel(
                        provider_id=provider_id,
                        model_id=cleaned_model,
                        source="auto_profile",
                    )
                )
                s.flush()

            existing = s.get(AgentProfile, cleaned_name)
            if target_name != cleaned_name:
                if existing is None:
                    raise RoutingValidationError(f"cannot rename missing profile {cleaned_name!r}")
                if s.get(AgentProfile, target_name) is not None:
                    raise RoutingValidationError(f"target profile name {target_name!r} already exists")
                # Perform rename via SQL UPDATE so ON UPDATE CASCADE updates role_route_steps and profile_accounts.
                pinned_task_ids = list(
                    s.scalars(select(Task.id).where(Task.pinned_profile_name == cleaned_name))
                )
                if pinned_task_ids:
                    s.execute(
                        update(Task)
                        .where(Task.id.in_(pinned_task_ids))
                        .values(pinned_profile_name=None)
                    )
                s.execute(
                    update(AgentProfile)
                    .where(AgentProfile.name == cleaned_name)
                    .values(
                        name=target_name,
                        coding_agent=coding_agent,
                        provider_id=provider_id,
                        model_id=cleaned_model,
                        thinking_effort=thinking_effort,
                        description=description,
                        updated_at=utcnow(),
                    )
                )
                if pinned_task_ids:
                    s.execute(
                        update(Task)
                        .where(Task.id.in_(pinned_task_ids))
                        .values(pinned_profile_name=target_name)
                    )
                s.expire_all()
                prof = s.get(AgentProfile, target_name)
                assert prof is not None
            elif existing is None:
                prof = AgentProfile(
                    name=cleaned_name,
                    coding_agent=coding_agent,
                    provider_id=provider_id,
                    model_id=cleaned_model,
                    thinking_effort=thinking_effort,
                    description=description,
                )
                s.add(prof)
                s.flush()
            else:
                existing.coding_agent = coding_agent
                existing.provider_id = provider_id
                existing.model_id = cleaned_model
                existing.thinking_effort = thinking_effort
                existing.description = description
                existing.updated_at = utcnow()
                prof = existing
                s.flush()

            if allowed_account_names is not None:
                clean_acct_names = [a.strip() for a in allowed_account_names if a and a.strip()]
                unique_acct_names = list(dict.fromkeys(clean_acct_names))
                s.execute(delete(ProfileAccount).where(ProfileAccount.profile_name == target_name))
                if unique_acct_names:
                    accts = {
                        a.name: a
                        for a in s.scalars(select(Account).where(Account.name.in_(unique_acct_names)))
                    }
                    missing = [an for an in unique_acct_names if an not in accts]
                    if missing:
                        raise RoutingValidationError(f"unknown accounts for profile {target_name!r}: {missing}")
                    wrong_provider = [
                        an for an in unique_acct_names if accts[an].provider_id != provider_id
                    ]
                    if wrong_provider:
                        raise RoutingValidationError(
                            f"accounts {wrong_provider} do not belong to provider {provider_id!r}"
                        )
                    for an in unique_acct_names:
                        s.add(ProfileAccount(profile_name=target_name, account_id=accts[an].id))
                s.flush()

            record_routing_revision(
                s,
                actor=actor,
                action="profile.rename" if target_name != cleaned_name else "profile.upsert",
                reason=reason,
                diff={
                    "name": cleaned_name,
                    "new_name": target_name if target_name != cleaned_name else None,
                    "coding_agent": coding_agent,
                    "provider_id": provider_id,
                    "model_id": cleaned_model,
                    "thinking_effort": thinking_effort,
                    "allowed_account_names": list(allowed_account_names) if allowed_account_names is not None else None,
                },
            )
        self._cache.bump()
        return prof

    def delete_profile(self, name: str, *, actor: str = "system", reason: str | None = None) -> None:
        with session_scope(self._engine) as s:
            prof = s.get(AgentProfile, name)
            if prof is None:
                raise RoutingValidationError(f"profile {name!r} does not exist")

            referencing_roles = list(
                s.scalars(
                    select(RoleRouteStep.role)
                    .where(RoleRouteStep.profile_name == name)
                    .distinct()
                    .order_by(RoleRouteStep.role)
                )
            )
            if referencing_roles:
                raise InUseError(f"profile {name!r} is still referenced by roles={referencing_roles}")

            s.delete(prof)
            s.flush()
            record_routing_revision(
                s,
                actor=actor,
                action="profile.delete",
                reason=reason,
                diff={"name": name},
            )
        self._cache.bump()

    # ------------------------------------------------------------------ role routes

    def update_role_route(
        self,
        role: str,
        *,
        enabled: bool = _UNSET,
        follow_role: str | None = _UNSET,
        steps: list[str] | tuple[str, ...] = _UNSET,
        selection_policy: str = _UNSET,
        weekly_min: float = _UNSET,
        five_hour_min: float = _UNSET,
        timeout_hours: float = _UNSET,
        extra_options: dict[str, Any] = _UNSET,
        actor: str = "system",
        reason: str | None = None,
    ) -> RoleRoute:
        if role not in VALID_ROLES:
            raise RoutingValidationError(f"invalid role {role!r}; expected one of {VALID_ROLES}")

        with session_scope(self._engine) as s:
            route = s.get(RoleRoute, role)
            if route is None:
                raise RoutingValidationError(f"role route {role!r} does not exist")

            all_routes = {r.role: r for r in s.scalars(select(RoleRoute))}
            eff_follow = route.follow_role if follow_role is _UNSET else follow_role

            if eff_follow is not None:
                if eff_follow not in all_routes:
                    raise RoutingValidationError(f"follow_role target {eff_follow!r} does not exist")
                # Check for cycles in follow_role graph
                seen = {role}
                cur: str | None = eff_follow
                while cur is not None:
                    if cur in seen:
                        raise RoutingValidationError(
                            f"follow_role cycle detected: setting {role!r} -> {eff_follow!r}"
                        )
                    seen.add(cur)
                    cur = all_routes[cur].follow_role

            if selection_policy is not _UNSET:
                if selection_policy not in SELECTION_POLICIES:
                    raise RoutingValidationError(
                        f"unsupported selection_policy {selection_policy!r}; expected one of {SELECTION_POLICIES}"
                    )
                route.selection_policy = selection_policy

            if weekly_min is not _UNSET:
                wmin = float(weekly_min)
                if not (0.0 <= wmin <= 1.0):
                    raise RoutingValidationError(f"weekly_min must be within [0, 1] (got {wmin})")
                route.weekly_min = wmin

            if five_hour_min is not _UNSET:
                fmin = float(five_hour_min)
                if not (0.0 <= fmin <= 1.0):
                    raise RoutingValidationError(f"five_hour_min must be within [0, 1] (got {fmin})")
                route.five_hour_min = fmin

            if timeout_hours is not _UNSET:
                th = float(timeout_hours)
                if th <= 0.0:
                    raise RoutingValidationError(f"timeout_hours must be > 0 (got {th})")
                route.timeout_hours = th

            if enabled is not _UNSET:
                if role in ("prover", "reviewer") and not enabled:
                    raise RoutingValidationError(f"role {role!r} cannot be disabled")
                route.enabled = bool(enabled)

            if extra_options is not _UNSET:
                if not isinstance(extra_options, dict):
                    raise RoutingValidationError("extra_options must be a JSON object")
                route.extra_options = dict(extra_options)

            if steps is not _UNSET:
                clean_steps = [st.strip() for st in steps if st and st.strip()]
                for prof_name in clean_steps:
                    if s.get(AgentProfile, prof_name) is None:
                        raise RoutingValidationError(f"unknown profile {prof_name!r} in steps for role {role!r}")
                effective_steps = clean_steps
            else:
                effective_steps = list(
                    s.scalars(
                        select(RoleRouteStep.profile_name)
                        .where(RoleRouteStep.role == role)
                        .order_by(RoleRouteStep.step_idx)
                    )
                )

            if eff_follow is None and not effective_steps:
                raise RoutingValidationError(
                    f"role {role!r} requires at least one profile step when follow_role is null"
                )

            route.follow_role = eff_follow
            route.updated_at = utcnow()
            s.flush()

            if steps is not _UNSET:
                s.execute(delete(RoleRouteStep).where(RoleRouteStep.role == role))
                for idx, prof_name in enumerate(effective_steps):
                    s.add(RoleRouteStep(role=role, step_idx=idx, profile_name=prof_name))
                s.flush()

            record_routing_revision(
                s,
                actor=actor,
                action="role_route.update",
                reason=reason,
                diff={
                    "role": role,
                    "enabled": route.enabled,
                    "follow_role": route.follow_role,
                    "steps": effective_steps,
                    "selection_policy": route.selection_policy,
                    "weekly_min": route.weekly_min,
                    "five_hour_min": route.five_hour_min,
                    "timeout_hours": route.timeout_hours,
                },
            )
        self._cache.bump()
        return route
