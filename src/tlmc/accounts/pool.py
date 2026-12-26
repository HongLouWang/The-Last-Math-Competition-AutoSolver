"""High-level AccountPool coordinating PostgreSQL accounts, Redis leases, sandboxes, and adapters."""

from __future__ import annotations

import inspect
import logging
import os
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Engine, func, select

from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import (
    AGENT_PROVIDERS,
    AccountLease,
    AccountRecord,
    AccountRole,
    AuthRevokedError,
    RuntimeProviderOverlay,
)
from tlmc.accounts.sandbox import SandboxManager
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.agents.base import FailureKind
from tlmc.agents.spec import (
    CodingAgentId,
    ResolvedAgentSpec,
    normalize_legacy_account_provider,
)
from tlmc.config import RoleAgentSpec, SelectionPolicy, Settings
from tlmc.db.models import Account, AgentRun, QuotaSnapshot
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.gate import _dump, _load
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)


def row_to_record(a: Account) -> AccountRecord:
    return AccountRecord(
        id=a.id,
        name=a.name,
        provider=normalize_legacy_account_provider(a.provider),  # type: ignore[arg-type]
        subject=a.subject,
        roles=list(a.roles or []),
        priority=a.priority,
        status=a.status,
        status_reason=a.status_reason,
        cooldown_until=a.cooldown_until,
        consecutive_rate_limits=a.consecutive_rate_limits,
        max_concurrent=a.max_concurrent,
        weekly_min=a.weekly_min,
        five_hour_min=a.five_hour_min,
        daily_token_limit=a.daily_token_limit,
        weekly_token_limit=a.weekly_token_limit,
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


def _normalize_spec(sp: ResolvedAgentSpec | RoleAgentSpec) -> ResolvedAgentSpec:
    if isinstance(sp, ResolvedAgentSpec):
        return sp
    return sp.to_resolved()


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


class AccountPool:
    def __init__(
        self,
        engine: Engine,
        settings_fn: Callable[[], Settings],
        redis_state: RedisState,
        keyring: MasterKeyRing | None,
        adapters: dict[str, ProviderAdapter],
        sandboxes_dir: Path,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.engine = engine
        self._settings_fn = settings_fn
        self.rs = redis_state
        self.keyring = keyring
        self.adapters = adapters
        self._sandboxes_dir = sandboxes_dir
        self.leases = AccountLeaseStore(redis_state)
        self.sandboxes = SandboxManager(sandboxes_dir, keyring, self.leases) if keyring else None
        self._clock = clock

    def is_managed_mode(self) -> bool:
        if self.keyring is None:
            return False
        with session_scope(self.engine) as s:
            return s.scalar(select(Account.id).limit(1)) is not None

    def has_agent_accounts(self) -> bool:
        if self.keyring is None:
            return False
        with session_scope(self.engine) as s:
            return s.scalar(select(Account.id).where(Account.provider.in_(AGENT_PROVIDERS)).limit(1)) is not None

    def has_github_accounts(self, role: str | None = None) -> bool:
        if self.keyring is None:
            return False
        accts = self._load_accounts(["github"])
        if role is None:
            return bool(accts)
        return any(role in a.roles and a.status not in ("disabled", "needs_reauth") for a in accts)

    def active_github_submit_targets(self) -> list[tuple[str, str]]:
        if self.keyring is None:
            return []
        targets: list[tuple[str, str]] = []
        seen: set[str] = set()
        for acct in self._load_accounts(["github"]):
            if "submit" not in acct.roles or acct.status in ("disabled", "needs_reauth"):
                continue
            creds = self.keyring.decrypt_json(acct.id, "github", acct.encrypted_credentials)
            fork = str(creds.get("fork_repo") or "").strip()
            tok = str(creds.get("token") or "").strip()
            if fork and tok and fork not in seen:
                seen.add(fork)
                targets.append((fork, tok))
        return targets

    def compatible_agents_for(self, acct: AccountRecord) -> list[str]:
        """Compute which CodingAgents may lease `acct` based on its provider & encrypted credentials."""
        adapter = self.adapters.get(acct.provider)
        if adapter is None or self.keyring is None or acct.provider == "github":
            return []
        try:
            creds = self.keyring.decrypt_json(acct.id, acct.provider, acct.encrypted_credentials)
        except Exception:  # noqa: BLE001
            return []
        fn = getattr(adapter, "compatible_coding_agents", None)
        if callable(fn):
            return sorted(fn(creds, acct.metadata_json))
        return []

    def _load_accounts(self, providers: list[str] | None = None) -> list[AccountRecord]:
        now = self._clock()
        with session_scope(self.engine) as s:
            stmt = select(Account)
            if providers is not None:
                stmt = stmt.where(Account.provider.in_(providers))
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
                    func.coalesce(func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)), 0),
                    func.count(AgentRun.id),
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= day_start)
            ).one()
            w_tok = s.scalar(
                select(
                    func.coalesce(func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)), 0)
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= week_start)
            )
            return int(d_row[0] or 0), int(w_tok or 0), int(d_row[1] or 0)

    def hydrate_cost_usd(self, acct: AccountRecord, now: datetime) -> tuple[float, float]:
        """Compute (day_cost_usd, week_cost_usd) from AgentRun token usage and account pricing."""
        if not acct.has_nonzero_pricing():
            return 0.0, 0.0
        u = now.astimezone(UTC)
        day_start = datetime(u.year, u.month, u.day, tzinfo=UTC)
        week_start = day_start - timedelta(days=u.weekday())
        day_cost = 0.0
        week_cost = 0.0
        with session_scope(self.engine) as s:
            rows = s.execute(
                select(
                    AgentRun.started_at,
                    AgentRun.input_tokens,
                    AgentRun.output_tokens,
                    AgentRun.cache_hit_tokens,
                    AgentRun.cache_miss_tokens,
                ).where(AgentRun.account_id == acct.id, AgentRun.started_at >= week_start)
            ).all()
            for started_at, t_in, t_out, t_hit, t_miss in rows:
                c = acct.compute_cost_usd(t_in, t_out, t_hit, t_miss)
                week_cost += c
                if started_at is not None:
                    ts = started_at.replace(tzinfo=UTC) if started_at.tzinfo is None else started_at.astimezone(UTC)
                    if ts >= day_start:
                        day_cost += c
        return round(day_cost, 6), round(week_cost, 6)

    def get_quota_readings(
        self,
        acct: AccountRecord,
        force: bool = False,
        min_ttl_s: int | None = None,
    ) -> list[QuotaReading] | None:
        assert self.keyring is not None
        cache_key = f"quota:acct:{acct.id}"
        if not force:
            cached = self.rs.cache_get(cache_key)
            if cached is not None:
                return _load(cached)
        adapter = self.adapters[acct.provider]
        creds = self.keyring.decrypt_json(acct.id, acct.provider, acct.encrypted_credentials)
        home = None
        if acct.provider != "github" and self.sandboxes is not None:
            home, creds, promoted = self.sandboxes.prepare(acct, adapter)
            if promoted is not None:
                self._persist_rotated_creds(acct.id, acct.provider, promoted)
        try:
            readings = adapter.probe_quota(acct, home, creds)
        except AuthRevokedError as exc:
            self._mark_needs_reauth(acct.id, str(exc))
            return []
        except QuotaProbeError as exc:
            log.warning("quota probe failed for account %s (%s): %s", acct.name, acct.provider, exc)
            return None
        ttl = max(self._settings_fn().quota.cache_seconds, min_ttl_s or 0)
        self.rs.cache_set(cache_key, _dump(readings), ttl)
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
            return _load(cached)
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

    def _persist_rotated_creds(self, account_id: uuid.UUID, provider: str, creds: dict) -> AccountRecord:
        assert self.keyring is not None
        adapter = self.adapters[provider]
        env, sha = self.keyring.encrypt_json(account_id, provider, creds)
        exp = adapter.infer_expiry(creds)
        subj = adapter.infer_subject(creds)
        with session_scope(self.engine) as s:
            row = s.get(Account, account_id)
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
                    {"account": row.name, "provider": row.provider, "reason": reason[:500]},
                )

    def _build_inputs(self, accts: list[AccountRecord], now: datetime) -> list[CandidateInput]:
        out: list[CandidateInput] = []
        for a in accts:
            if a.status in ("disabled", "needs_reauth"):
                out.append(CandidateInput(a, [], 0, (0, 0, 0), compatible_agents=frozenset()))
                continue
            leases_cnt = self.leases.active_count(a.id, now.timestamp())
            usage = self.leases.get_usage(a.id, now, hydrate_fn=lambda aid=a.id: self._hydrate_usage(aid, now))
            cost_usage = self.hydrate_cost_usd(a, now) if a.is_api_key_account() else (0.0, 0.0)
            readings = [] if a.is_api_key_account() else self.get_quota_readings(a)
            compat = frozenset(self.compatible_agents_for(a)) if a.provider != "github" else None
            out.append(CandidateInput(a, readings, leases_cnt, usage, compatible_agents=compat, cost_usage=cost_usage))
        return out

    def acquire_agent(
        self,
        role: Literal["triage", "prover", "reviewer"],
        specs: Sequence[ResolvedAgentSpec | RoleAgentSpec],
        pinned_account_id: uuid.UUID | None = None,
        pinned_coding_agent: CodingAgentId | None = None,
        pinned_model: str | None = None,
        pinned_thinking_effort: str | None = None,
        pinned_profile: str | None = None,
        exclude_provider: str | None = None,
        policy: SelectionPolicy | None = None,
    ) -> tuple[AccountLease | None, str | None, datetime | None]:
        assert self.keyring is not None and self.sandboxes is not None
        settings = self._settings_fn()
        now = self._clock()
        eff_policy = policy or settings.accounts.selection_policy
        w_min, h_min = settings.quota.thresholds_for(role)
        resolved_specs = [_normalize_spec(sp) for sp in specs]
        all_reasons: list[str] = []
        resumes: list[datetime] = []

        if pinned_account_id is not None:
            accts = [a for a in self._load_accounts() if a.id == pinned_account_id]
            if not accts:
                return None, f"pinned account {pinned_account_id} not found", None
            acct0 = accts[0]
            matched = next(
                (
                    sp
                    for sp in resolved_specs
                    if sp.account_provider == acct0.provider
                    and (pinned_coding_agent is None or sp.coding_agent == pinned_coding_agent)
                ),
                None,
            )
            if matched is None:
                fallback_cli: CodingAgentId = pinned_coding_agent or (
                    "agy"
                    if acct0.provider == "agy"
                    else "codex"
                    if acct0.provider == "codex_sub"
                    else "claudecode"
                    if acct0.provider == "claude_sub"
                    else "mcode"
                    if acct0.provider == "minimax"
                    else "zcode"
                )
                matched = ResolvedAgentSpec(
                    profile_name=pinned_profile,
                    coding_agent=fallback_cli,
                    account_provider=acct0.provider,  # type: ignore[arg-type]
                    model=pinned_model or "",
                    thinking_effort=pinned_thinking_effort,
                )
            elif pinned_model or pinned_coding_agent or pinned_profile or pinned_thinking_effort is not None:
                matched = ResolvedAgentSpec(
                    profile_name=pinned_profile or matched.profile_name,
                    coding_agent=pinned_coding_agent or matched.coding_agent,
                    account_provider=acct0.provider,  # type: ignore[arg-type]
                    model=pinned_model or matched.model,
                    thinking_effort=pinned_thinking_effort if pinned_thinking_effort is not None else matched.thinking_effort,
                    disable_thinking_effort=matched.disable_thinking_effort,
                    accounts=matched.accounts,
                )
            steps = [(matched, accts)]
        else:
            steps = [(sp, self._load_accounts([sp.account_provider])) for sp in resolved_specs]

        for spec, accts in steps:
            inputs = self._build_inputs(accts, now)
            ranked, reasons, resume_at = rank_candidates(
                inputs,
                role=role,
                default_weekly_min=w_min,
                default_five_hour_min=h_min,
                github_min=settings.accounts.github_min_remaining,
                policy=eff_policy,
                now=now,
                pinned_account_id=pinned_account_id,
                exclude_provider=exclude_provider,
                coding_agent=spec.coding_agent,
                model=spec.model or None,
                allowed_accounts=spec.accounts,
            )
            all_reasons.extend(reasons)
            if resume_at is not None:
                resumes.append(resume_at)
            for cand in ranked:
                lid = self.leases.try_acquire(cand.account.id, cand.account.max_concurrent, now.timestamp(), stale_s=120)
                if lid is None:
                    continue
                adapter = self.adapters[cand.account.provider]
                try:
                    home, creds, promoted = self.sandboxes.prepare(cand.account, adapter, coding_agent=spec.coding_agent)
                    acct_rec = (
                        self._persist_rotated_creds(cand.account.id, cand.account.provider, promoted)
                        if promoted
                        else cand.account
                    )
                    with session_scope(self.engine) as s:
                        row = s.get(Account, acct_rec.id)
                        if row is not None:
                            row.last_used_at = now
                    env_overrides = _adapter_build_env(
                        adapter, home, creds, os.environ.copy(), coding_agent=spec.coding_agent
                    )
                    overlay_fn = getattr(adapter, "build_runtime_overlay", None)
                    overlay: RuntimeProviderOverlay | None = (
                        overlay_fn(creds, acct_rec.metadata_json) if callable(overlay_fn) else None
                    )
                    return (
                        AccountLease(
                            lease_id=lid,
                            account=acct_rec,
                            provider=acct_rec.provider,
                            coding_agent=spec.coding_agent,
                            agent_profile=spec.profile_name,
                            model=spec.model or None,
                            reasoning_level=spec.thinking_effort,
                            effort=spec.thinking_effort,
                            thinking_effort=spec.thinking_effort,
                            sandbox_home=home,
                            env_overrides=env_overrides,
                            credentials=creds,
                            runtime_overlay=overlay,
                        ),
                        None,
                        None,
                    )
                except BaseException:
                    self.leases.release(cand.account.id, lid)
                    raise
        return None, ("; ".join(all_reasons[:4]) or f"no active accounts for role {role}"), (min(resumes) if resumes else None)

    def acquire_github(
        self,
        role: Literal["sync", "submit"],
    ) -> tuple[AccountLease | None, str | None, datetime | None]:
        assert self.keyring is not None
        settings = self._settings_fn()
        now = self._clock()
        inputs = self._build_inputs(self._load_accounts(["github"]), now)
        ranked, reasons, resume_at = rank_candidates(
            inputs,
            role=role,
            default_weekly_min=0.0,
            default_five_hour_min=0.0,
            github_min=settings.accounts.github_min_remaining,
            policy="most_headroom",
            now=now,
        )
        for cand in ranked:
            lid = self.leases.try_acquire(cand.account.id, cand.account.max_concurrent, now.timestamp(), stale_s=300)
            if lid is None:
                continue
            creds = self.keyring.decrypt_json(cand.account.id, "github", cand.account.encrypted_credentials)
            env_overrides = self.adapters["github"].build_env(None, creds, os.environ.copy())
            return (
                AccountLease(
                    lease_id=lid,
                    account=cand.account,
                    provider="github",
                    model=None,
                    reasoning_level=None,
                    effort=None,
                    sandbox_home=None,
                    env_overrides=env_overrides,
                    credentials=creds,
                ),
                None,
                None,
            )
        return None, ("; ".join(reasons[:4]) or f"no github accounts for role {role}"), resume_at

    def renew_lease(self, lease: AccountLease) -> bool:
        return self.leases.renew(lease.account.id, lease.lease_id, self._clock().timestamp())

    def release_github(self, lease: AccountLease) -> None:
        self.leases.release(lease.account.id, lease.lease_id)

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
            if self.sandboxes is not None and lease.provider != "github":
                synced = self.sandboxes.sync_back(
                    lease.account,
                    self.adapters[lease.provider],
                    coding_agent=lease.coding_agent,
                )
                if synced is not None:
                    _, _, new_creds = synced
                    self._persist_rotated_creds(lease.account.id, lease.provider, new_creds)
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
                            provider=lease.provider,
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
        specs: Sequence[ResolvedAgentSpec | RoleAgentSpec] | None = None,
        exclude_provider: str | None = None,
    ) -> int:
        settings = self._settings_fn()
        now = self._clock()
        w_min, h_min = (
            settings.quota.thresholds_for(role)
            if role in ("triage", "prover", "reviewer")
            else (0.0, 0.0)
        )
        if not specs:
            providers = ["github"] if role in ("sync", "submit") else None
            inputs = self._build_inputs(self._load_accounts(providers), now)
            ranked, _, _ = rank_candidates(
                inputs,
                role=role,
                default_weekly_min=w_min,
                default_five_hour_min=h_min,
                github_min=settings.accounts.github_min_remaining,
                policy=settings.accounts.selection_policy,
                now=now,
                exclude_provider=exclude_provider,
            )
            return sum(max(0, c.account.max_concurrent - c.active_leases) for c in ranked)

        seen_ids: set[uuid.UUID] = set()
        total = 0
        for raw_sp in specs:
            sp = _normalize_spec(raw_sp)
            inputs = self._build_inputs(self._load_accounts([sp.account_provider]), now)
            ranked, _, _ = rank_candidates(
                inputs,
                role=role,
                default_weekly_min=w_min,
                default_five_hour_min=h_min,
                github_min=settings.accounts.github_min_remaining,
                policy=settings.accounts.selection_policy,
                now=now,
                exclude_provider=exclude_provider,
                coding_agent=sp.coding_agent,
                model=sp.model or None,
                allowed_accounts=sp.accounts,
            )
            for c in ranked:
                if c.account.id not in seen_ids:
                    seen_ids.add(c.account.id)
                    total += max(0, c.account.max_concurrent - c.active_leases)
        return total

    def check_pinned(
        self,
        account_id: uuid.UUID,
        role: Literal["triage", "prover", "reviewer"],
        *,
        coding_agent: CodingAgentId | None = None,
        model: str | None = None,
    ) -> tuple[bool, str | None, datetime | None]:
        settings = self._settings_fn()
        now = self._clock()
        accts = [a for a in self._load_accounts() if a.id == account_id]
        if not accts:
            return False, f"pinned account {account_id} missing", None
        inputs = self._build_inputs(accts, now)
        w_min, h_min = settings.quota.thresholds_for(role)
        ranked, reasons, resume_at = rank_candidates(
            inputs,
            role=role,
            default_weekly_min=w_min,
            default_five_hour_min=h_min,
            github_min=settings.accounts.github_min_remaining,
            policy=settings.accounts.selection_policy,
            now=now,
            pinned_account_id=account_id,
            coding_agent=coding_agent,
            model=model,
        )
        if ranked:
            return True, None, None
        return False, ("; ".join(reasons) or "pinned account unavailable"), resume_at
