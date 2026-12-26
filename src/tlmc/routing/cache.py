"""In-memory routing snapshot and Redis generation-stamped cache."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, select

from tlmc.agents.base import ModelPricing
from tlmc.db.models import (
    Account,
    AgentProfile,
    ProfileAccount,
    Provider,
    ProviderModel,
    RoleRoute,
    RoleRouteStep,
)
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState

ROUTING_GEN_SUFFIX = "routing:gen"


@dataclass(frozen=True)
class ProviderSnapshot:
    id: str
    display_name: str
    kind: str
    is_builtin: bool
    protocol: str
    base_url: str | None
    custom_headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True


@dataclass(frozen=True)
class ProviderModelSnapshot:
    provider_id: str
    model_id: str
    display_name: str | None
    input_per_1m_usd: float | None = None
    output_per_1m_usd: float | None = None
    cache_hit_per_1m_usd: float | None = None
    cache_miss_per_1m_usd: float | None = None
    cache_write_30m_per_1m_usd: float | None = None
    cache_write_12h_per_1m_usd: float | None = None
    source: str = "manual"

    def to_pricing(self) -> ModelPricing:
        return ModelPricing(
            input_per_1m_usd=self.input_per_1m_usd,
            output_per_1m_usd=self.output_per_1m_usd,
            cache_hit_per_1m_usd=self.cache_hit_per_1m_usd,
            cache_miss_per_1m_usd=self.cache_miss_per_1m_usd,
            cache_write_30m_per_1m_usd=self.cache_write_30m_per_1m_usd,
            cache_write_12h_per_1m_usd=self.cache_write_12h_per_1m_usd,
        )


@dataclass(frozen=True)
class ProfileSnapshot:
    name: str
    coding_agent: str
    provider_id: str
    model_id: str
    thinking_effort: str | None = None
    description: str | None = None
    allowed_account_ids: tuple[uuid.UUID, ...] = ()
    allowed_account_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleRouteSnapshot:
    role: str
    enabled: bool
    follow_role: str | None
    selection_policy: str
    weekly_min: float
    five_hour_min: float
    timeout_hours: float
    extra_options: dict[str, Any] = field(default_factory=dict)
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoutingSnapshot:
    generation: int
    providers: dict[str, ProviderSnapshot]
    models_by_provider: dict[str, dict[str, ProviderModelSnapshot]]
    profiles: dict[str, ProfileSnapshot]
    role_routes: dict[str, RoleRouteSnapshot]

    def resolve_role(self, role: str) -> tuple[RoleRouteSnapshot, list[ProfileSnapshot]]:
        """Resolve a role route, following ``follow_role`` inheritance if configured.

        When ``follow_role`` is set, the returned :class:`RoleRouteSnapshot` keeps the
        requested role's ``role``, ``enabled``, ``follow_role``, ``timeout_hours``, and
        ``extra_options``, while inheriting ``steps``, ``selection_policy``,
        ``weekly_min``, and ``five_hour_min`` from the target role.
        """
        if role not in self.role_routes:
            raise KeyError(f"unknown role route: {role!r}")
        base = self.role_routes[role]
        target = base
        seen = {role}
        while target.follow_role:
            nxt = target.follow_role
            if nxt in seen:
                raise ValueError(f"cyclic follow_role detected starting at {role!r}")
            if nxt not in self.role_routes:
                raise KeyError(f"follow_role target {nxt!r} for role {role!r} does not exist")
            seen.add(nxt)
            target = self.role_routes[nxt]

        if target.role != base.role:
            effective = RoleRouteSnapshot(
                role=base.role,
                enabled=base.enabled,
                follow_role=base.follow_role,
                selection_policy=target.selection_policy,
                weekly_min=target.weekly_min,
                five_hour_min=target.five_hour_min,
                timeout_hours=base.timeout_hours,
                extra_options=dict(base.extra_options),
                steps=target.steps,
            )
        else:
            effective = base

        chain = [self.profiles[name] for name in effective.steps if name in self.profiles]
        return effective, chain

    def chain_for_role(self, role: str) -> list[ProfileSnapshot]:
        """Return the resolved ordered list of profiles for ``role``."""
        _route, chain = self.resolve_role(role)
        return chain

    def model_pricing(self, provider_id: str, model_id: str) -> ModelPricing | None:
        """Return :class:`ModelPricing` for ``(provider_id, model_id)``, or ``None`` if absent."""
        model = self.models_by_provider.get(provider_id, {}).get(model_id)
        return model.to_pricing() if model is not None else None


class RoutingSnapshotCache:
    """Thread-safe in-memory routing snapshot backed by Redis ``tlmc:routing:gen``."""

    def __init__(
        self,
        engine: Engine,
        redis_state: RedisState | None = None,
        ttl_s: float = 5.0,
    ):
        self._engine = engine
        self._rs = redis_state
        self._ttl_s = max(0.0, float(ttl_s))
        self._lock = threading.Lock()
        self._cached: RoutingSnapshot | None = None
        self._loaded_at: float = 0.0
        self._local_gen: int = 0

    @property
    def gen_key(self) -> str:
        prefix = self._rs.p if self._rs is not None else "tlmc:"
        return f"{prefix}{ROUTING_GEN_SUFFIX}"

    def current_generation(self) -> int:
        if self._rs is None:
            return self._local_gen
        raw = self._rs.r.get(self.gen_key)
        if raw is None:
            return 0
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    def bump(self) -> int:
        """Increment ``tlmc:routing:gen`` and invalidate the local cached snapshot."""
        with self._lock:
            if self._rs is not None:
                gen = int(self._rs.r.incr(self.gen_key))
            else:
                self._local_gen += 1
                gen = self._local_gen
            self._cached = None
            self._loaded_at = 0.0
            return gen

    def invalidate(self) -> None:
        with self._lock:
            self._cached = None
            self._loaded_at = 0.0

    def get(self, *, force: bool = False) -> RoutingSnapshot:
        gen = self.current_generation()
        now = time.monotonic()
        with self._lock:
            if (
                not force
                and self._cached is not None
                and self._cached.generation == gen
                and (now - self._loaded_at) < self._ttl_s
            ):
                return self._cached
            snap = self._load_snapshot(gen)
            self._cached = snap
            self._loaded_at = time.monotonic()
            return snap

    def _load_snapshot(self, generation: int) -> RoutingSnapshot:
        with session_scope(self._engine) as s:
            providers: dict[str, ProviderSnapshot] = {}
            for row in s.scalars(select(Provider).order_by(Provider.id)):
                headers = row.custom_headers if isinstance(row.custom_headers, dict) else {}
                providers[row.id] = ProviderSnapshot(
                    id=row.id,
                    display_name=row.display_name,
                    kind=row.kind,
                    is_builtin=bool(row.is_builtin),
                    protocol=row.protocol,
                    base_url=row.base_url,
                    custom_headers={str(k): str(v) for k, v in headers.items() if k},
                    enabled=bool(row.enabled),
                )

            models_by_provider: dict[str, dict[str, ProviderModelSnapshot]] = {pid: {} for pid in providers}
            for mrow in s.scalars(select(ProviderModel).order_by(ProviderModel.provider_id, ProviderModel.model_id)):
                models_by_provider.setdefault(mrow.provider_id, {})[mrow.model_id] = ProviderModelSnapshot(
                    provider_id=mrow.provider_id,
                    model_id=mrow.model_id,
                    display_name=mrow.display_name,
                    input_per_1m_usd=mrow.input_per_1m_usd,
                    output_per_1m_usd=mrow.output_per_1m_usd,
                    cache_hit_per_1m_usd=mrow.cache_hit_per_1m_usd,
                    cache_miss_per_1m_usd=mrow.cache_miss_per_1m_usd,
                    cache_write_30m_per_1m_usd=mrow.cache_write_30m_per_1m_usd,
                    cache_write_12h_per_1m_usd=mrow.cache_write_12h_per_1m_usd,
                    source=mrow.source,
                )

            acct_links: dict[str, list[tuple[uuid.UUID, str]]] = {}
            stmt = (
                select(ProfileAccount.profile_name, Account.id, Account.name)
                .join(Account, Account.id == ProfileAccount.account_id)
                .order_by(ProfileAccount.profile_name, Account.name)
            )
            for prof_name, acct_id, acct_name in s.execute(stmt):
                acct_links.setdefault(prof_name, []).append((acct_id, acct_name))

            profiles: dict[str, ProfileSnapshot] = {}
            for prow in s.scalars(select(AgentProfile).order_by(AgentProfile.name)):
                linked = acct_links.get(prow.name, [])
                profiles[prow.name] = ProfileSnapshot(
                    name=prow.name,
                    coding_agent=prow.coding_agent,
                    provider_id=prow.provider_id,
                    model_id=prow.model_id,
                    thinking_effort=prow.thinking_effort,
                    description=prow.description,
                    allowed_account_ids=tuple(aid for aid, _ in linked),
                    allowed_account_names=tuple(aname for _, aname in linked),
                )

            steps_by_role: dict[str, list[str]] = {}
            for srow in s.scalars(select(RoleRouteStep).order_by(RoleRouteStep.role, RoleRouteStep.step_idx)):
                steps_by_role.setdefault(srow.role, []).append(srow.profile_name)

            role_routes: dict[str, RoleRouteSnapshot] = {}
            for rrow in s.scalars(select(RoleRoute).order_by(RoleRoute.role)):
                opts = rrow.extra_options if isinstance(rrow.extra_options, dict) else {}
                role_routes[rrow.role] = RoleRouteSnapshot(
                    role=rrow.role,
                    enabled=bool(rrow.enabled),
                    follow_role=rrow.follow_role,
                    selection_policy=rrow.selection_policy,
                    weekly_min=float(rrow.weekly_min),
                    five_hour_min=float(rrow.five_hour_min),
                    timeout_hours=float(rrow.timeout_hours),
                    extra_options=dict(opts),
                    steps=tuple(steps_by_role.get(rrow.role, ())),
                )

        return RoutingSnapshot(
            generation=generation,
            providers=providers,
            models_by_provider=models_by_provider,
            profiles=profiles,
            role_routes=role_routes,
        )
