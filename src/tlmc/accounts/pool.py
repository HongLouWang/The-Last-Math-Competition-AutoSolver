"""High-level AccountPool coordinating PostgreSQL accounts, RoutingSnapshotCache, Redis leases, and sandboxes."""

from __future__ import annotations

import inspect
import logging
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Engine, func, select

from tlmc.accounts.adapters import resolve_adapter
from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import (
    AccountLease,
    AccountRecord,
    AccountRole,
    AuthMethod,
    AuthRevokedError,
    ProviderKind,
    RuntimeProviderOverlay,
)
from tlmc.accounts.sandbox import SandboxManager
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.agents.base import FailureKind
from tlmc.agents.spec import CodingAgentId
from tlmc.config import SelectionPolicy, Settings
from tlmc.db.models import Account, AgentRun, QuotaSnapshot
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.redis_state import RedisState
from tlmc.routing.cache import ProfileSnapshot, ProviderSnapshot, RoutingSnapshot, RoutingSnapshotCache

log = logging.getLogger(__name__)


def _dump_readings(rs: list[QuotaReading]) -> dict[str, Any]:
    return {
        "readings": [
            {
                "provider": r.provider,
                "window": r.window,
                "remaining": r.remaining,
                "reset_at": r.reset_at.isoformat() if r.reset_at else None,
            }
            for r in rs
        ]
    }


def _load_readings(d: dict[str, Any]) -> list[QuotaReading]:
    return [
        QuotaReading(
            x["provider"],
            x["window"],
            x["remaining"],
            datetime.fromisoformat(x["reset_at"]) if x["reset_at"] else None,
        )
        for x in d["readings"]
    ]


def row_to_record(a: Account) -> AccountRecord:
    auth_method: AuthMethod = a.auth_method  # type: ignore[assignment]
    return AccountRecord(
        id=a.id,
        name=a.name,
        provider_id=a.provider_id,
        auth_method=auth_method,
        region=a.region,
        subject=a.subject,
        priority=a.priority,
        status=a.status,  # type: ignore[arg-type]
        status_reason=a.status_reason,
        cooldown_until=a.cooldown_until,
        consecutive_rate_limits=a.consecutive_rate_limits,
        max_concurrent=a.max_concurrent,
        weekly_min=a.weekly_min,
        five_hour_min=a.five_hour_min,
        daily_token_limit=a.daily_token_limit,
        weekly_token_limit=a.weekly_token_limit,
        daily_budget_usd=a.daily_budget_usd,
        weekly_budget_usd=a.weekly_budget_usd,
        daily_request_limit=a.daily_request_limit,
        encrypted_credentials=a.encrypted_credentials,
        credentials_sha256=a.credentials_sha256,
        credentials_version=a.credentials_version,
        token_expires_at=a.token_expires_at,
        last_refreshed_at=a.last_refreshed_at,
        last_quota_at=a.last_quota_at,
        last_used_at=a.last_used_at,
        metadata_json=dict(a.metadata_json or {}),
        created_at=a.created_at,
    )


def _account_adapter_meta(acct: AccountRecord) -> dict[str, Any]:
    meta = dict(acct.metadata_json or {})
    meta["auth_method"] = acct.auth_method
    if acct.region:
        meta.setdefault("region", acct.region)
    return meta


def _adapter_build_env(
    adapter: ProviderAdapter,
    home: Path | None,
    creds: dict[str, Any],
    base_env: dict[str, str],
    coding_agent: CodingAgentId | None,
) -> dict[str, str]:
    sig = inspect.signature(adapter.build_env)
    if "coding_agent" in sig.parameters:
        return adapter.build_env(home, creds, base_env, coding_agent=coding_agent)  # type: ignore[call-arg]
    return adapter.build_env(home, creds, base_env)


def _check_review_independence(
    independence: str,
    profile: ProfileSnapshot,
    *,
    last_prover_provider_id: str | None,
    last_prover_model: str | None,
) -> str | None:
    """Return an exclusion reason string if ``profile`` violates review independence, else ``None``."""
    if independence == "none":
        return None
    if independence == "distinct_provider":
        if last_prover_provider_id and profile.provider_id == last_prover_provider_id:
            return f"{profile.name}: excluded same provider {last_prover_provider_id}"
        return None
    if independence == "distinct_model":
        if last_prover_model and profile.model_id == last_prover_model:
            return f"{profile.name}: excluded same model {last_prover_model}"
        return None
    return None


class AccountPool:
    """Unified inference account pool backed by PostgreSQL routing tables and Redis leases."""

    def __init__(
        self,
        engine: Engine,
        settings_fn: Callable[[], Settings],
        redis_state: RedisState,
        keyring: MasterKeyRing | None,
        sandboxes_dir: Path,
        *,
        routing_cache: RoutingSnapshotCache | None = None,
        clock: Callable[[], datetime] = utcnow,
        adapter_resolver: Callable[[ProviderSnapshot], ProviderAdapter] | None = None,
    ):
        self.engine = engine
        self._settings_fn = settings_fn
        self.rs = redis_state
        self.keyring = keyring
        self._sandboxes_dir = sandboxes_dir
        self.routing_cache = routing_cache or RoutingSnapshotCache(engine, redis_state)
        self.leases = AccountLeaseStore(redis_state)
        self.sandboxes = SandboxManager(sandboxes_dir, keyring, self.leases) if keyring else None
        self._clock = clock
        self._adapter_resolver = adapter_resolver or resolve_adapter

    def _adapter_for(self, provider_snap: ProviderSnapshot) -> ProviderAdapter:
        return self._adapter_resolver(provider_snap)

    def _provider_snapshot(self, provider_id: str, snap: RoutingSnapshot | None = None) -> ProviderSnapshot:
        cur = snap or self.routing_cache.get()
        prov = cur.providers.get(provider_id)
        if prov is None:
            raise KeyError(f"unknown provider_id {provider_id!r}")
        return prov

    def has_agent_accounts(self) -> bool:
        if self.keyring is None:
            return False
        with session_scope(self.engine) as s:
            return s.scalar(select(Account.id).limit(1)) is not None

    def compatible_agents_for(
        self,
        acct: AccountRecord,
        provider_snap: ProviderSnapshot | None = None,
    ) -> list[str]:
        """Compute which CodingAgents may lease ``acct`` based on its provider & encrypted credentials."""
        if self.keyring is None:
            return []
        try:
            prov = provider_snap or self._provider_snapshot(acct.provider_id)
            adapter = self._adapter_for(prov)
            creds = self.keyring.decrypt_json(acct.id, acct.provider_id, acct.encrypted_credentials)
        except Exception:  # noqa: BLE001
            return []
        fn = getattr(adapter, "compatible_coding_agents", None)
        if callable(fn):
            return sorted(fn(creds, _account_adapter_meta(acct)))
        return []

    def _load_accounts(self, provider_ids: list[str] | None = None) -> list[AccountRecord]:
        now = self._clock()
        with session_scope(self.engine) as s:
            stmt = select(Account)
            if provider_ids is not None:
                stmt = stmt.where(Account.provider_id.in_(provider_ids))
            rows = list(s.scalars(stmt))
            out: list[AccountRecord] = []
            for r in rows:
                if r.status == "cooldown" and r.cooldown_until is not None and r.cooldown_until <= now:
                    r.status, r.cooldown_until, r.status_reason = "active", None, None
                out.append(row_to_record(r))
            return out

    def _hydrate_usage(self, account_id: uuid.UUID, now: datetime) -> tuple[int, int, int]:
        u = now.astimezone(UTC)
        day_start = datetime(u.year, u.month, u.day, tzinfo=UTC)
        week_start = day_start - timedelta(days=u.weekday())
        with session_scope(self.engine) as s:
            d_row = s.execute(
                select(
                    func.coalesce(
                        func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)),
                        0,
                    ),
                    func.count(AgentRun.id),
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= day_start)
            ).one()
            w_tok = s.scalar(
                select(
                    func.coalesce(
                        func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)),
                        0,
                    )
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= week_start)
            )
            return int(d_row[0] or 0), int(w_tok or 0), int(d_row[1] or 0)

    def hydrate_cost_usd(self, account_id: uuid.UUID, now: datetime) -> tuple[float, float]:
        """Compute ``(day_cost_usd, week_cost_usd)`` via indexed ``SUM(AgentRun.cost_usd)``."""
        u = now.astimezone(UTC)
        day_start = datetime(u.year, u.month, u.day, tzinfo=UTC)
        week_start = day_start - timedelta(days=u.weekday())
        with session_scope(self.engine) as s:
            day_cost = s.scalar(
                select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
                    AgentRun.account_id == account_id,
                    AgentRun.started_at >= day_start,
                )
            )
            week_cost = s.scalar(
                select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
                    AgentRun.account_id == account_id,
                    AgentRun.started_at >= week_start,
                )
            )
        return round(float(day_cost or 0.0), 6), round(float(week_cost or 0.0), 6)

    def get_quota_readings(
        self,
        acct: AccountRecord,
        force: bool = False,
        min_ttl_s: int | None = None,
        provider_snap: ProviderSnapshot | None = None,
    ) -> list[QuotaReading] | None:
        assert self.keyring is not None
        prov = provider_snap or self._provider_snapshot(acct.provider_id)
        if prov.kind == "metered_api":
            return []
        cache_key = f"quota:acct:{acct.id}"
        if not force:
            cached = self.rs.cache_get(cache_key)
            if cached is not None:
                return _load_readings(cached)
        adapter = self._adapter_for(prov)
        creds = self.keyring.decrypt_json(acct.id, acct.provider_id, acct.encrypted_credentials)
        home = None
        if acct.auth_method == "cli_oauth" and self.sandboxes is not None:
            home, creds, promoted = self.sandboxes.prepare(acct, adapter)
            if promoted is not None:
                self._persist_rotated_creds(acct.id, prov, promoted)
        try:
            readings = adapter.probe_quota(acct, home, creds)
        except AuthRevokedError as exc:
            self._mark_needs_reauth(acct.id, str(exc))
            return []
        except QuotaProbeError as exc:
            log.warning("quota probe failed for account %s (%s): %s", acct.name, acct.provider_id, exc)
            return None
        ttl = max(self._settings_fn().accounts.quota_cache_seconds, min_ttl_s or 0)
        self.rs.cache_set(cache_key, _dump_readings(readings), ttl)
        now = self._clock()
        with session_scope(self.engine) as s:
            row = s.get(Account, acct.id)
            if row is not None:
                row.last_quota_at = now
            s.add_all(
                QuotaSnapshot(
                    account_id=acct.id,
                    provider=r.provider,
                    window=r.window,
                    remaining_fraction=r.remaining,
                    reset_at=r.reset_at,
                )
                for r in readings
            )
        return readings

    def get_cached_or_snapshot_readings(
        self,
        account_id: uuid.UUID,
        max_age_s: int | None = None,
    ) -> list[QuotaReading] | None:
        """Return cached Redis readings or recent DB QuotaSnapshot readings without live probing."""
        cache_key = f"quota:acct:{account_id}"
        cached = self.rs.cache_get(cache_key)
        if cached is not None:
            return _load_readings(cached)
        eff_age = max_age_s or max(self._settings_fn().accounts.refresh_interval_seconds * 3, 900)
        cutoff = self._clock() - timedelta(seconds=eff_age)
        with session_scope(self.engine) as s:
            snaps = list(
                s.scalars(
                    select(QuotaSnapshot)
                    .where(QuotaSnapshot.account_id == account_id, QuotaSnapshot.taken_at >= cutoff)
                    .order_by(QuotaSnapshot.id.desc())
                )
            )
        if not snaps:
            return None
        seen: set[str] = set()
        latest: list[QuotaReading] = []
        for sn in snaps:
            if sn.window in seen:
                continue
            seen.add(sn.window)
            latest.append(QuotaReading(sn.provider, sn.window, sn.remaining_fraction, sn.reset_at))
        return latest or None

    def _persist_rotated_creds(
        self,
        account_id: uuid.UUID,
        provider_snap: ProviderSnapshot,
        creds: dict[str, Any],
    ) -> AccountRecord:
        assert self.keyring is not None
        adapter = self._adapter_for(provider_snap)
        env, sha = self.keyring.encrypt_json(account_id, provider_snap.id, creds)
        exp = adapter.infer_expiry(creds)
        subj = adapter.infer_subject(creds)
        with session_scope(self.engine) as s:
            row = s.get(Account, account_id)
            assert row is not None
            row.encrypted_credentials = env
            row.credentials_sha256 = sha
            row.credentials_version = (row.credentials_version or 1) + 1
            if exp is not None:
                row.token_expires_at = exp
            if subj and not row.subject:
                row.subject = subj
            s.flush()
            return row_to_record(row)

    def _mark_needs_reauth(self, account_id: uuid.UUID, reason: str) -> None:
        with session_scope(self.engine) as s:
            row = s.get(Account, account_id)
            if row is not None:
                row.status = "needs_reauth"
                row.status_reason = reason[:500]
                add_event(
                    s,
                    "account_needs_reauth",
                    {"account": row.name, "provider_id": row.provider_id, "reason": reason[:500]},
                )

    def _build_inputs(
        self,
        accts: list[AccountRecord],
        provider_snap: ProviderSnapshot,
        now: datetime,
    ) -> list[CandidateInput]:
        kind: ProviderKind = provider_snap.kind  # type: ignore[assignment]
        out: list[CandidateInput] = []
        for a in accts:
            if a.status in ("disabled", "needs_reauth"):
                out.append(CandidateInput(a, kind, [], 0, (0, 0, 0), compatible_agents=frozenset()))
                continue
            leases_cnt = self.leases.active_count(a.id, now.timestamp())
            usage = self.leases.get_usage(a.id, now, hydrate_fn=lambda aid=a.id: self._hydrate_usage(aid, now))
            if kind == "metered_api":
                cost_usage = self.hydrate_cost_usd(a.id, now)
                readings: list[QuotaReading] | None = []
            else:
                cost_usage = (0.0, 0.0)
                readings = self.get_quota_readings(a, provider_snap=provider_snap)
            compat = frozenset(self.compatible_agents_for(a, provider_snap=provider_snap))
            out.append(
                CandidateInput(
                    a,
                    kind,
                    readings,
                    leases_cnt,
                    usage,
                    compatible_agents=compat,
                    cost_usage=cost_usage,
                )
            )
        return out

    def acquire_agent(
        self,
        role: Literal["triage", "prover", "reviewer", "rework"],
        *,
        affinity_account_id: uuid.UUID | None = None,
        affinity_provider_id: str | None = None,
        affinity_coding_agent: str | None = None,
        affinity_session_id: str | None = None,
        pinned_profile_name: str | None = None,
        pinned_account_id: uuid.UUID | None = None,
        last_prover_provider_id: str | None = None,
        last_prover_model: str | None = None,
    ) -> tuple[AccountLease | None, str | None, datetime | None]:
        """Lease the best healthy inference account for ``role`` per §5.2."""
        assert self.keyring is not None and self.sandboxes is not None
        settings = self._settings_fn()
        now = self._clock()
        snap = self.routing_cache.get()
        role_route, profiles = snap.resolve_role(role)
        if not role_route.enabled:
            return None, f"role {role} is disabled", None

        if pinned_profile_name is not None:
            pinned_prof = snap.profiles.get(pinned_profile_name)
            if pinned_prof is None:
                return None, f"pinned profile {pinned_profile_name!r} not found", None
            profiles = [pinned_prof]

        if not profiles:
            return None, f"no profiles configured for role {role}", None

        eff_policy: SelectionPolicy = role_route.selection_policy  # type: ignore[assignment]
        all_reasons: list[str] = []
        resumes: list[datetime] = []

        for profile in profiles:
            provider_snap = snap.providers.get(profile.provider_id)
            if provider_snap is None or not provider_snap.enabled:
                all_reasons.append(f"{profile.name}: provider {profile.provider_id!r} is disabled or missing")
                continue

            if role == "reviewer":
                ind_reason = _check_review_independence(
                    settings.review.independence,
                    profile,
                    last_prover_provider_id=last_prover_provider_id,
                    last_prover_model=last_prover_model,
                )
                if ind_reason is not None:
                    all_reasons.append(ind_reason)
                    continue

            accts = self._load_accounts([profile.provider_id])
            if not accts:
                all_reasons.append(
                    f"no configured accounts for provider '{profile.provider_id}'; "
                    "run 'tlmc account login' or 'tlmc account import-ambient'"
                )
                continue

            affinity_matches_step = (
                affinity_account_id is not None
                and affinity_provider_id == profile.provider_id
                and affinity_coding_agent == profile.coding_agent
            )

            inputs = self._build_inputs(accts, provider_snap, now)
            ranked, reasons, resume_at = rank_candidates(
                inputs,
                default_weekly_min=role_route.weekly_min,
                default_five_hour_min=role_route.five_hour_min,
                policy=eff_policy,
                now=now,
                pinned_account_id=pinned_account_id,
                affinity_account_id=affinity_account_id if affinity_matches_step else None,
                coding_agent=profile.coding_agent,
                allowed_account_ids=profile.allowed_account_ids,
            )
            all_reasons.extend(reasons)
            if resume_at is not None:
                resumes.append(resume_at)

            coding_agent: CodingAgentId = profile.coding_agent  # type: ignore[assignment]
            provider_kind: ProviderKind = provider_snap.kind  # type: ignore[assignment]
            adapter = self._adapter_for(provider_snap)

            for cand in ranked:
                lid = self.leases.try_acquire(
                    cand.account.id,
                    cand.account.max_concurrent,
                    now.timestamp(),
                    stale_s=120,
                )
                if lid is None:
                    continue
                try:
                    home, creds, promoted = self.sandboxes.prepare(
                        cand.account,
                        adapter,
                        coding_agent=coding_agent,
                    )
                    acct_rec = (
                        self._persist_rotated_creds(cand.account.id, provider_snap, promoted)
                        if promoted
                        else cand.account
                    )
                    with session_scope(self.engine) as s:
                        row = s.get(Account, acct_rec.id)
                        if row is not None:
                            row.last_used_at = now
                    env_overrides = _adapter_build_env(
                        adapter,
                        home,
                        creds,
                        os.environ.copy(),
                        coding_agent=coding_agent,
                    )
                    overlay_fn = getattr(adapter, "build_runtime_overlay", None)
                    overlay: RuntimeProviderOverlay | None = (
                        overlay_fn(creds, _account_adapter_meta(acct_rec)) if callable(overlay_fn) else None
                    )
                    resume_session = (
                        affinity_session_id
                        if (affinity_matches_step and acct_rec.id == affinity_account_id and affinity_session_id)
                        else None
                    )
                    pricing = snap.model_pricing(profile.provider_id, profile.model_id)
                    return (
                        AccountLease(
                            lease_id=lid,
                            account=acct_rec,
                            provider_id=profile.provider_id,
                            provider_kind=provider_kind,
                            coding_agent=coding_agent,
                            agent_profile=profile.name,
                            model=profile.model_id,
                            thinking_effort=profile.thinking_effort,
                            sandbox_home=home,
                            env_overrides=env_overrides,
                            credentials=creds,
                            resume_session=resume_session,
                            model_pricing=pricing,
                            runtime_overlay=overlay,
                        ),
                        None,
                        None,
                    )
                except BaseException:
                    self.leases.release(cand.account.id, lid)
                    raise

        return (
            None,
            ("; ".join(all_reasons[:4]) or f"no active accounts for role {role}"),
            (min(resumes) if resumes else None),
        )

    def renew_lease(self, lease: AccountLease) -> bool:
        return self.leases.renew(lease.account.id, lease.lease_id, self._clock().timestamp())

    def release_agent(
        self,
        lease: AccountLease,
        failure: FailureKind | None = None,
        failure_code: str | None = None,
        reset_at: datetime | None = None,
        tokens_used: int = 0,
    ) -> None:
        now = self._clock()
        try:
            if self.sandboxes is not None:
                snap = self.routing_cache.get()
                provider_snap = snap.providers.get(lease.provider_id)
                if provider_snap is not None:
                    adapter = self._adapter_for(provider_snap)
                    synced = self.sandboxes.sync_back(
                        lease.account,
                        adapter,
                        coding_agent=lease.coding_agent,
                    )
                    if synced is not None:
                        _, _, new_creds = synced
                        self._persist_rotated_creds(lease.account.id, provider_snap, new_creds)
            self.leases.record_usage(lease.account.id, now, tokens=max(0, tokens_used), requests=1)
            settings = self._settings_fn()
            with session_scope(self.engine) as s:
                row = s.get(Account, lease.account.id)
                if row is None:
                    return
                if failure is None:
                    row.consecutive_rate_limits = 0
                elif failure == FailureKind.rate_limit:
                    k = (row.consecutive_rate_limits or 0) + 1
                    row.consecutive_rate_limits = k
                    cd_s = min(
                        settings.accounts.rate_limit_max_cooldown_seconds,
                        settings.accounts.rate_limit_cooldown_seconds * (2 ** (k - 1)),
                    )
                    until = now + timedelta(seconds=cd_s)
                    row.status = "cooldown"
                    row.cooldown_until = until
                    row.status_reason = f"rate_limit {failure_code or ''}".strip()
                    add_event(s, "account_cooldown", {"account": row.name, "seconds": cd_s, "code": failure_code})
                elif failure == FailureKind.quota:
                    self.rs.r.delete(f"tlmc:cache:quota:acct:{lease.account.id}")
                    until = reset_at or (now + timedelta(minutes=15))
                    row.status = "cooldown"
                    row.cooldown_until = until
                    row.status_reason = f"quota {failure_code or ''}".strip()
                    s.add(
                        QuotaSnapshot(
                            account_id=lease.account.id,
                            provider=lease.provider_id,
                            window="5h",
                            remaining_fraction=0.0,
                            reset_at=until,
                        )
                    )
        finally:
            self.leases.release(lease.account.id, lease.lease_id)

    def available_slots(
        self,
        role: AccountRole,
        *,
        last_prover_provider_id: str | None = None,
        last_prover_model: str | None = None,
    ) -> int:
        """Compute live free concurrency slots across ``role``'s resolved profile steps."""
        settings = self._settings_fn()
        now = self._clock()
        snap = self.routing_cache.get()
        role_route, profiles = snap.resolve_role(role)
        if not role_route.enabled or not profiles:
            return 0
        eff_policy: SelectionPolicy = role_route.selection_policy  # type: ignore[assignment]
        seen_ids: set[uuid.UUID] = set()
        total = 0

        for profile in profiles:
            provider_snap = snap.providers.get(profile.provider_id)
            if provider_snap is None or not provider_snap.enabled:
                continue
            if role == "reviewer":
                ind_reason = _check_review_independence(
                    settings.review.independence,
                    profile,
                    last_prover_provider_id=last_prover_provider_id,
                    last_prover_model=last_prover_model,
                )
                if ind_reason is not None:
                    continue
            accts = self._load_accounts([profile.provider_id])
            if not accts:
                continue
            inputs = self._build_inputs(accts, provider_snap, now)
            ranked, _, _ = rank_candidates(
                inputs,
                default_weekly_min=role_route.weekly_min,
                default_five_hour_min=role_route.five_hour_min,
                policy=eff_policy,
                now=now,
                coding_agent=profile.coding_agent,
                allowed_account_ids=profile.allowed_account_ids,
            )
            for c in ranked:
                if c.account.id not in seen_ids:
                    seen_ids.add(c.account.id)
                    total += max(0, c.account.max_concurrent - c.active_leases)
        return total
