"""Dual-mode routing bundle export/import (redacted topology JSON & encrypted full bundle)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, delete, select

from tlmc.db.models import (
    Account,
    AgentProfile,
    GitHubAccount,
    ProfileAccount,
    Provider,
    ProviderModel,
    RoleRoute,
    RoleRouteStep,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.repo import (
    RoutingValidationError,
    build_redacted_routing_snapshot,
    record_routing_revision,
)

BUNDLE_VERSION = 2


def _iso_or_none(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def export_routing_bundle(
    engine: Engine,
    *,
    include_encrypted_secrets: bool = False,
) -> dict[str, Any]:
    """Export unified routing topology (and optionally AES-GCM encrypted accounts/github_accounts)."""
    with session_scope(engine) as s:
        snap = build_redacted_routing_snapshot(s)
        bundle: dict[str, Any] = {
            "version": BUNDLE_VERSION,
            "exported_at": utcnow().isoformat(),
            "includes_encrypted_secrets": bool(include_encrypted_secrets),
            "providers": snap["providers"],
            "provider_models": snap["provider_models"],
            "profiles": snap["profiles"],
            "role_routes": snap["role_routes"],
        }
        if include_encrypted_secrets:
            bundle["accounts"] = [
                {
                    "id": str(a.id),
                    "name": a.name,
                    "provider_id": a.provider_id,
                    "auth_method": a.auth_method,
                    "region": a.region,
                    "subject": a.subject,
                    "priority": a.priority,
                    "status": a.status,
                    "status_reason": a.status_reason,
                    "max_concurrent": a.max_concurrent,
                    "weekly_min": a.weekly_min,
                    "five_hour_min": a.five_hour_min,
                    "daily_token_limit": a.daily_token_limit,
                    "weekly_token_limit": a.weekly_token_limit,
                    "daily_budget_usd": a.daily_budget_usd,
                    "weekly_budget_usd": a.weekly_budget_usd,
                    "daily_request_limit": a.daily_request_limit,
                    "encrypted_credentials": a.encrypted_credentials,
                    "credentials_sha256": a.credentials_sha256,
                    "credentials_version": a.credentials_version,
                    "token_expires_at": _iso_or_none(a.token_expires_at),
                    "metadata_json": dict(a.metadata_json or {}),
                }
                for a in s.scalars(select(Account).order_by(Account.name))
            ]
            bundle["github_accounts"] = [
                {
                    "id": str(g.id),
                    "name": g.name,
                    "github_id": g.github_id,
                    "fork_repo": g.fork_repo,
                    "can_sync": bool(g.can_sync),
                    "can_submit": bool(g.can_submit),
                    "priority": g.priority,
                    "max_concurrent": g.max_concurrent,
                    "min_remaining_ratio": float(g.min_remaining_ratio),
                    "status": g.status,
                    "status_reason": g.status_reason,
                    "encrypted_token": g.encrypted_token,
                    "token_sha256": g.token_sha256,
                    "credentials_version": g.credentials_version,
                }
                for g in s.scalars(select(GitHubAccount).order_by(GitHubAccount.name))
            ]
    return bundle


def import_routing_bundle(
    engine: Engine,
    cache: RoutingSnapshotCache,
    payload: dict[str, Any],
    *,
    overwrite: bool = False,
    allow_secrets: bool = False,
    actor: str = "cli",
) -> dict[str, int]:
    """Import a v2 routing bundle into PostgreSQL and bump ``tlmc:routing:gen``."""
    if not isinstance(payload, dict):
        raise RoutingValidationError("routing bundle payload must be a JSON object")
    if payload.get("version") != BUNDLE_VERSION:
        raise RoutingValidationError(
            f"unsupported routing bundle version {payload.get('version')!r}; expected {BUNDLE_VERSION}"
        )

    counts = {
        "providers": 0,
        "provider_models": 0,
        "profiles": 0,
        "role_routes": 0,
        "accounts": 0,
        "github_accounts": 0,
    }

    with session_scope(engine) as s:
        # 1. Providers
        for pdata in payload.get("providers") or []:
            pid = str(pdata["id"]).strip()
            existing = s.get(Provider, pid)
            if existing is None:
                s.add(
                    Provider(
                        id=pid,
                        display_name=str(pdata["display_name"]),
                        kind=str(pdata["kind"]),
                        is_builtin=bool(pdata.get("is_builtin", False)),
                        protocol=str(pdata["protocol"]),
                        base_url=pdata.get("base_url"),
                        custom_headers=dict(pdata.get("custom_headers") or {}),
                        enabled=bool(pdata.get("enabled", True)),
                    )
                )
                counts["providers"] += 1
            elif overwrite:
                existing.display_name = str(pdata["display_name"])
                if not existing.is_builtin:
                    existing.protocol = str(pdata["protocol"])
                    existing.base_url = pdata.get("base_url")
                existing.custom_headers = dict(pdata.get("custom_headers") or {})
                existing.enabled = bool(pdata.get("enabled", True))
                existing.updated_at = utcnow()
                counts["providers"] += 1
        s.flush()

        # 2. Provider models (strictly preserving explicit 0.0 vs None)
        for mdata in payload.get("provider_models") or []:
            key = (str(mdata["provider_id"]), str(mdata["model_id"]))
            existing_m = s.get(ProviderModel, key)
            if existing_m is None:
                s.add(
                    ProviderModel(
                        provider_id=key[0],
                        model_id=key[1],
                        display_name=mdata.get("display_name"),
                        input_per_1m_usd=mdata.get("input_per_1m_usd"),
                        output_per_1m_usd=mdata.get("output_per_1m_usd"),
                        cache_hit_per_1m_usd=mdata.get("cache_hit_per_1m_usd"),
                        cache_miss_per_1m_usd=mdata.get("cache_miss_per_1m_usd"),
                        cache_write_30m_per_1m_usd=mdata.get("cache_write_30m_per_1m_usd"),
                        cache_write_12h_per_1m_usd=mdata.get("cache_write_12h_per_1m_usd"),
                        source=str(mdata.get("source") or "manual"),
                    )
                )
                counts["provider_models"] += 1
            elif overwrite:
                existing_m.display_name = mdata.get("display_name")
                existing_m.input_per_1m_usd = mdata.get("input_per_1m_usd")
                existing_m.output_per_1m_usd = mdata.get("output_per_1m_usd")
                existing_m.cache_hit_per_1m_usd = mdata.get("cache_hit_per_1m_usd")
                existing_m.cache_miss_per_1m_usd = mdata.get("cache_miss_per_1m_usd")
                existing_m.cache_write_30m_per_1m_usd = mdata.get("cache_write_30m_per_1m_usd")
                existing_m.cache_write_12h_per_1m_usd = mdata.get("cache_write_12h_per_1m_usd")
                existing_m.source = str(mdata.get("source") or existing_m.source)
                existing_m.updated_at = utcnow()
                counts["provider_models"] += 1
        s.flush()

        # 3. Optional encrypted accounts & github_accounts (CLI-only when allow_secrets=True)
        if allow_secrets:
            for adata in payload.get("accounts") or []:
                aname = str(adata["name"])
                existing_a = s.scalar(select(Account).where(Account.name == aname))
                if existing_a is None:
                    aid = uuid.UUID(str(adata["id"])) if adata.get("id") else uuid.uuid4()
                    s.add(
                        Account(
                            id=aid,
                            name=aname,
                            provider_id=str(adata["provider_id"]),
                            auth_method=str(adata["auth_method"]),
                            region=adata.get("region"),
                            subject=adata.get("subject"),
                            priority=int(adata.get("priority", 100)),
                            status=str(adata.get("status", "active")),
                            status_reason=adata.get("status_reason"),
                            max_concurrent=int(adata.get("max_concurrent", 2)),
                            weekly_min=adata.get("weekly_min"),
                            five_hour_min=adata.get("five_hour_min"),
                            daily_token_limit=adata.get("daily_token_limit"),
                            weekly_token_limit=adata.get("weekly_token_limit"),
                            daily_budget_usd=adata.get("daily_budget_usd"),
                            weekly_budget_usd=adata.get("weekly_budget_usd"),
                            daily_request_limit=adata.get("daily_request_limit"),
                            encrypted_credentials=str(adata["encrypted_credentials"]),
                            credentials_sha256=str(adata["credentials_sha256"]),
                            credentials_version=int(adata.get("credentials_version", 1)),
                            token_expires_at=_parse_iso(adata.get("token_expires_at")),
                            metadata_json=dict(adata.get("metadata_json") or {}),
                        )
                    )
                    counts["accounts"] += 1
                elif overwrite:
                    existing_a.provider_id = str(adata["provider_id"])
                    existing_a.auth_method = str(adata["auth_method"])
                    existing_a.region = adata.get("region")
                    existing_a.subject = adata.get("subject")
                    existing_a.priority = int(adata.get("priority", existing_a.priority))
                    existing_a.status = str(adata.get("status", existing_a.status))
                    existing_a.status_reason = adata.get("status_reason")
                    existing_a.max_concurrent = int(adata.get("max_concurrent", existing_a.max_concurrent))
                    existing_a.weekly_min = adata.get("weekly_min")
                    existing_a.five_hour_min = adata.get("five_hour_min")
                    existing_a.daily_token_limit = adata.get("daily_token_limit")
                    existing_a.weekly_token_limit = adata.get("weekly_token_limit")
                    existing_a.daily_budget_usd = adata.get("daily_budget_usd")
                    existing_a.weekly_budget_usd = adata.get("weekly_budget_usd")
                    existing_a.daily_request_limit = adata.get("daily_request_limit")
                    existing_a.encrypted_credentials = str(adata["encrypted_credentials"])
                    existing_a.credentials_sha256 = str(adata["credentials_sha256"])
                    existing_a.credentials_version = int(adata.get("credentials_version", existing_a.credentials_version))
                    existing_a.token_expires_at = _parse_iso(adata.get("token_expires_at"))
                    existing_a.metadata_json = dict(adata.get("metadata_json") or {})
                    existing_a.updated_at = utcnow()
                    counts["accounts"] += 1

            for gdata in payload.get("github_accounts") or []:
                gname = str(gdata["name"])
                existing_g = s.scalar(select(GitHubAccount).where(GitHubAccount.name == gname))
                if existing_g is None:
                    gid = uuid.UUID(str(gdata["id"])) if gdata.get("id") else uuid.uuid4()
                    s.add(
                        GitHubAccount(
                            id=gid,
                            name=gname,
                            github_id=str(gdata["github_id"]),
                            fork_repo=gdata.get("fork_repo"),
                            can_sync=bool(gdata.get("can_sync", True)),
                            can_submit=bool(gdata.get("can_submit", False)),
                            priority=int(gdata.get("priority", 100)),
                            max_concurrent=int(gdata.get("max_concurrent", 8)),
                            min_remaining_ratio=float(gdata.get("min_remaining_ratio", 0.05)),
                            status=str(gdata.get("status", "active")),
                            status_reason=gdata.get("status_reason"),
                            encrypted_token=str(gdata["encrypted_token"]),
                            token_sha256=str(gdata["token_sha256"]),
                            credentials_version=int(gdata.get("credentials_version", 1)),
                        )
                    )
                    counts["github_accounts"] += 1
                elif overwrite:
                    existing_g.github_id = str(gdata["github_id"])
                    existing_g.fork_repo = gdata.get("fork_repo")
                    existing_g.can_sync = bool(gdata.get("can_sync", existing_g.can_sync))
                    existing_g.can_submit = bool(gdata.get("can_submit", existing_g.can_submit))
                    existing_g.priority = int(gdata.get("priority", existing_g.priority))
                    existing_g.max_concurrent = int(gdata.get("max_concurrent", existing_g.max_concurrent))
                    existing_g.min_remaining_ratio = float(
                        gdata.get("min_remaining_ratio", existing_g.min_remaining_ratio)
                    )
                    existing_g.status = str(gdata.get("status", existing_g.status))
                    existing_g.status_reason = gdata.get("status_reason")
                    existing_g.encrypted_token = str(gdata["encrypted_token"])
                    existing_g.token_sha256 = str(gdata["token_sha256"])
                    existing_g.credentials_version = int(
                        gdata.get("credentials_version", existing_g.credentials_version)
                    )
                    existing_g.updated_at = utcnow()
                    counts["github_accounts"] += 1
            s.flush()

        # 4. Profiles
        for prof_data in payload.get("profiles") or []:
            pname = str(prof_data["name"])
            pid = str(prof_data["provider_id"])
            mid = str(prof_data["model_id"])
            if s.get(ProviderModel, (pid, mid)) is None:
                s.add(ProviderModel(provider_id=pid, model_id=mid, source="auto_profile"))
                s.flush()

            existing_p = s.get(AgentProfile, pname)
            if existing_p is None:
                s.add(
                    AgentProfile(
                        name=pname,
                        coding_agent=str(prof_data["coding_agent"]),
                        provider_id=pid,
                        model_id=mid,
                        thinking_effort=prof_data.get("thinking_effort"),
                        description=prof_data.get("description"),
                    )
                )
                counts["profiles"] += 1
                sync_accounts = True
            elif overwrite:
                existing_p.coding_agent = str(prof_data["coding_agent"])
                existing_p.provider_id = pid
                existing_p.model_id = mid
                existing_p.thinking_effort = prof_data.get("thinking_effort")
                existing_p.description = prof_data.get("description")
                existing_p.updated_at = utcnow()
                counts["profiles"] += 1
                sync_accounts = True
            else:
                sync_accounts = False
            s.flush()

            if sync_accounts and "allowed_account_names" in prof_data:
                s.execute(delete(ProfileAccount).where(ProfileAccount.profile_name == pname))
                names = [str(n) for n in (prof_data.get("allowed_account_names") or []) if n]
                if names:
                    for acct in s.scalars(
                        select(Account).where(Account.name.in_(names), Account.provider_id == pid)
                    ):
                        s.add(ProfileAccount(profile_name=pname, account_id=acct.id))
                s.flush()

        # 5. Role routes (two-pass to handle follow_role FK cleanly)
        raw_routes = payload.get("role_routes") or []
        updated_roles: set[str] = set()
        for rdata in raw_routes:
            rname = str(rdata["role"])
            existing_r = s.get(RoleRoute, rname)
            if existing_r is None:
                s.add(
                    RoleRoute(
                        role=rname,
                        enabled=bool(rdata.get("enabled", True)),
                        follow_role=None,
                        selection_policy=str(rdata.get("selection_policy", "earliest_reset_balanced")),
                        weekly_min=float(rdata.get("weekly_min", 0.05)),
                        five_hour_min=float(rdata.get("five_hour_min", 0.10)),
                        timeout_hours=float(rdata.get("timeout_hours", 1.0)),
                        extra_options=dict(rdata.get("extra_options") or {}),
                    )
                )
                updated_roles.add(rname)
                counts["role_routes"] += 1
            elif overwrite:
                existing_r.enabled = bool(rdata.get("enabled", existing_r.enabled))
                existing_r.selection_policy = str(rdata.get("selection_policy", existing_r.selection_policy))
                existing_r.weekly_min = float(rdata.get("weekly_min", existing_r.weekly_min))
                existing_r.five_hour_min = float(rdata.get("five_hour_min", existing_r.five_hour_min))
                existing_r.timeout_hours = float(rdata.get("timeout_hours", existing_r.timeout_hours))
                existing_r.extra_options = dict(rdata.get("extra_options") or {})
                existing_r.updated_at = utcnow()
                updated_roles.add(rname)
                counts["role_routes"] += 1
        s.flush()

        for rdata in raw_routes:
            rname = str(rdata["role"])
            if rname not in updated_roles:
                continue
            route = s.get(RoleRoute, rname)
            assert route is not None
            route.follow_role = rdata.get("follow_role")
            s.execute(delete(RoleRouteStep).where(RoleRouteStep.role == rname))
            for idx, prof_name in enumerate(rdata.get("steps") or []):
                if s.get(AgentProfile, str(prof_name)) is not None:
                    s.add(RoleRouteStep(role=rname, step_idx=idx, profile_name=str(prof_name)))
        s.flush()

        record_routing_revision(
            s,
            actor=actor,
            action="routing.import_bundle",
            diff={"overwrite": overwrite, "allow_secrets": allow_secrets, "counts": counts},
        )

    cache.bump()
    return counts
