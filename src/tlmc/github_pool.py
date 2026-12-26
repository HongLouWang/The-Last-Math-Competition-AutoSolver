"""Dedicated GitHub credential pool (`tlmc.github_accounts`) for upstream sync and PR submission."""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from sqlalchemy import Engine, select

from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountStatus
from tlmc.db.models import GitHubAccount
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.routing.cache import ROUTING_GEN_SUFFIX, RoutingSnapshotCache

log = logging.getLogger(__name__)

GitHubCapability = Literal["sync", "submit"]


@dataclass(frozen=True)
class GitHubAccountRecord:
    """In-memory snapshot of a ``tlmc.github_accounts`` row."""

    id: uuid.UUID
    name: str
    github_id: str
    fork_repo: str | None
    can_sync: bool
    can_submit: bool
    priority: int
    max_concurrent: int
    min_remaining_ratio: float
    status: AccountStatus
    status_reason: str | None
    cooldown_until: datetime | None
    rate_limit_remaining: int | None
    rate_limit_limit: int | None
    rate_limit_reset_at: datetime | None
    encrypted_token: str
    token_sha256: str
    credentials_version: int
    last_checked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime | None = None


@dataclass
class GitHubLease:
    """Active lease on a GitHub account for sync or submit operations."""

    lease_id: str
    account: GitHubAccountRecord
    token: str
    github_id: str
    fork_repo: str | None
    env_overrides: dict[str, str]


def _row_to_github_record(row: GitHubAccount) -> GitHubAccountRecord:
    return GitHubAccountRecord(
        id=row.id,
        name=row.name,
        github_id=row.github_id,
        fork_repo=row.fork_repo,
        can_sync=bool(row.can_sync),
        can_submit=bool(row.can_submit),
        priority=row.priority,
        max_concurrent=row.max_concurrent,
        min_remaining_ratio=float(row.min_remaining_ratio),
        status=row.status,  # type: ignore[arg-type]
        status_reason=row.status_reason,
        cooldown_until=row.cooldown_until,
        rate_limit_remaining=row.rate_limit_remaining,
        rate_limit_limit=row.rate_limit_limit,
        rate_limit_reset_at=row.rate_limit_reset_at,
        encrypted_token=row.encrypted_token,
        token_sha256=row.token_sha256,
        credentials_version=row.credentials_version,
        last_checked_at=row.last_checked_at,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
    )


class GitHubAccountPool:
    """Manages ``tlmc.github_accounts`` encryption, Redis leases, rate-limit tracking, and token tests."""

    def __init__(
        self,
        engine: Engine,
        redis_state: RedisState,
        keyring: MasterKeyRing | None,
        routing_cache: RoutingSnapshotCache | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.engine = engine
        self.rs = redis_state
        self.keyring = keyring
        self.routing_cache = routing_cache
        self.leases = AccountLeaseStore(redis_state)
        self._clock = clock

    def _bump_gen(self) -> None:
        if self.routing_cache is not None:
            self.routing_cache.bump()
        else:
            self.rs.r.incr(f"{self.rs.p}{ROUTING_GEN_SUFFIX}")

    def _decrypt_token(self, acct: GitHubAccountRecord) -> str:
        assert self.keyring is not None
        payload = self.keyring.decrypt_json(acct.id, "github", acct.encrypted_token)
        return str(payload.get("token") or "").strip()

    def upsert_account(
        self,
        *,
        name: str,
        github_id: str,
        fork_repo: str | None = None,
        token: str | None = None,
        can_sync: bool = True,
        can_submit: bool = False,
        priority: int = 100,
        max_concurrent: int = 8,
        min_remaining_ratio: float = 0.05,
        overwrite: bool = True,
    ) -> GitHubAccountRecord:
        """Create or update a GitHub account entry with AES-256-GCM encrypted PAT."""
        assert self.keyring is not None
        clean_name = name.strip()
        clean_gid = github_id.strip()
        clean_fork = (fork_repo or "").strip() or None
        if not clean_name:
            raise ValueError("github account name must not be empty")
        if not clean_gid:
            raise ValueError("github_id must not be empty")
        if can_submit and not clean_fork:
            raise ValueError("fork_repo is required when can_submit is true")

        with session_scope(self.engine) as s:
            existing = s.scalar(select(GitHubAccount).where(GitHubAccount.name == clean_name))
            if existing is not None and not overwrite:
                raise ValueError(f"github account {clean_name!r} already exists")
            if existing is None and not (token and token.strip()):
                raise ValueError("token is required when creating a new github account")

            row = existing or GitHubAccount(
                id=uuid.uuid4(),
                name=clean_name,
                github_id=clean_gid,
                encrypted_token="",
                token_sha256="",
            )
            if existing is None:
                s.add(row)
                s.flush()

            row.github_id = clean_gid
            row.fork_repo = clean_fork
            row.can_sync = bool(can_sync)
            row.can_submit = bool(can_submit)
            row.priority = int(priority)
            row.max_concurrent = max(1, int(max_concurrent))
            row.min_remaining_ratio = max(0.0, min(1.0, float(min_remaining_ratio)))
            if token and token.strip():
                env, sha = self.keyring.encrypt_json(row.id, "github", {"token": token.strip()})
                row.encrypted_token = env
                row.token_sha256 = sha
                row.credentials_version = (row.credentials_version or 0) + 1
                row.status = "active"
                row.status_reason = None
                row.cooldown_until = None
            s.flush()
            rec = _row_to_github_record(row)

        self._bump_gen()
        return rec

    def list_accounts(self) -> list[GitHubAccountRecord]:
        now = self._clock()
        with session_scope(self.engine) as s:
            rows = list(s.scalars(select(GitHubAccount).order_by(GitHubAccount.priority, GitHubAccount.name)))
            out: list[GitHubAccountRecord] = []
            for r in rows:
                if r.status == "cooldown" and r.cooldown_until is not None and r.cooldown_until <= now:
                    r.status, r.cooldown_until, r.status_reason = "active", None, None
                out.append(_row_to_github_record(r))
            return out

    def get_account(self, name: str) -> GitHubAccountRecord | None:
        with session_scope(self.engine) as s:
            row = s.scalar(select(GitHubAccount).where(GitHubAccount.name == name))
            return _row_to_github_record(row) if row is not None else None

    def has_accounts(self, capability: GitHubCapability | None = None) -> bool:
        if self.keyring is None:
            return False
        accts = self.list_accounts()
        if capability is None:
            return bool(accts)
        for a in accts:
            if a.status in ("disabled", "needs_reauth"):
                continue
            if capability == "sync" and a.can_sync:
                return True
            if capability == "submit" and a.can_submit and a.fork_repo:
                return True
        return False

    def acquire(
        self,
        capability: GitHubCapability,
    ) -> tuple[GitHubLease | None, str | None, datetime | None]:
        """Lease a healthy GitHub account with the requested capability (``sync`` or ``submit``)."""
        if self.keyring is None:
            return None, "account keyring not configured", None
        now = self._clock()
        accts = self.list_accounts()
        candidates: list[tuple[float, int, int, GitHubAccountRecord]] = []
        reasons: list[str] = []
        resumes: list[datetime] = []

        for acct in accts:
            if capability == "sync" and not acct.can_sync:
                continue
            if capability == "submit" and (not acct.can_submit or not acct.fork_repo):
                continue
            if acct.status in ("disabled", "needs_reauth"):
                reasons.append(f"{acct.name}: {acct.status}")
                continue
            if acct.cooldown_until is not None and acct.cooldown_until > now:
                reasons.append(f"{acct.name}: cooldown until {acct.cooldown_until.isoformat()}")
                resumes.append(acct.cooldown_until)
                continue

            headroom = 1.0
            if (
                acct.rate_limit_remaining is not None
                and acct.rate_limit_limit is not None
                and acct.rate_limit_limit > 0
                and (acct.rate_limit_reset_at is None or acct.rate_limit_reset_at > now)
            ):
                ratio = max(0.0, min(1.0, acct.rate_limit_remaining / float(acct.rate_limit_limit)))
                if ratio < acct.min_remaining_ratio:
                    reasons.append(f"{acct.name}: github rate limit remaining {ratio:.1%}")
                    if acct.rate_limit_reset_at is not None:
                        resumes.append(acct.rate_limit_reset_at)
                    continue
                headroom = ratio - acct.min_remaining_ratio

            active = self.leases.active_count(acct.id, now.timestamp(), stale_s=300)
            if active >= acct.max_concurrent:
                reasons.append(f"{acct.name}: at max_concurrent ({acct.max_concurrent})")
                continue

            score = headroom / (active + 1)
            candidates.append((score, acct.priority, active, acct))

        candidates.sort(key=lambda item: (-item[0], item[1], item[3].name))

        for _score, _prio, _active, acct in candidates:
            lid = self.leases.try_acquire(acct.id, acct.max_concurrent, now.timestamp(), stale_s=300)
            if lid is None:
                continue
            try:
                token = self._decrypt_token(acct)
                if not token:
                    self.leases.release(acct.id, lid)
                    reasons.append(f"{acct.name}: missing token")
                    continue
                with session_scope(self.engine) as s:
                    row = s.get(GitHubAccount, acct.id)
                    if row is not None:
                        row.last_used_at = now
                env_overrides = dict(os.environ)
                env_overrides["GH_TOKEN"] = token
                return (
                    GitHubLease(
                        lease_id=lid,
                        account=acct,
                        token=token,
                        github_id=acct.github_id,
                        fork_repo=acct.fork_repo,
                        env_overrides=env_overrides,
                    ),
                    None,
                    None,
                )
            except BaseException:
                self.leases.release(acct.id, lid)
                raise

        return (
            None,
            ("; ".join(reasons[:4]) or f"no github accounts available for {capability}"),
            (min(resumes) if resumes else None),
        )

    def release(
        self,
        lease: GitHubLease,
        *,
        rate_limit_remaining: int | None = None,
        rate_limit_limit: int | None = None,
        rate_limit_reset_at: datetime | None = None,
        cooldown_until: datetime | None = None,
        status_reason: str | None = None,
    ) -> None:
        """Release a GitHub lease and optionally record updated rate-limit or cooldown state."""
        try:
            if any(
                v is not None
                for v in (rate_limit_remaining, rate_limit_limit, rate_limit_reset_at, cooldown_until, status_reason)
            ):
                now = self._clock()
                with session_scope(self.engine) as s:
                    row = s.get(GitHubAccount, lease.account.id)
                    if row is not None:
                        if rate_limit_remaining is not None:
                            row.rate_limit_remaining = rate_limit_remaining
                        if rate_limit_limit is not None:
                            row.rate_limit_limit = rate_limit_limit
                        if rate_limit_reset_at is not None:
                            row.rate_limit_reset_at = rate_limit_reset_at
                        if cooldown_until is not None:
                            row.status = "cooldown"
                            row.cooldown_until = cooldown_until
                        if status_reason is not None:
                            row.status_reason = status_reason[:500]
                        row.last_checked_at = now
        finally:
            self.leases.release(lease.account.id, lease.lease_id)

    def active_submit_targets(self) -> list[tuple[str, str, str, uuid.UUID, str]]:
        """Return ``[(github_id, fork_repo, token, account_id, account_name), ...]`` for active submit accounts."""
        if self.keyring is None:
            return []
        targets: list[tuple[str, str, str, uuid.UUID, str]] = []
        seen_forks: set[str] = set()
        for acct in self.list_accounts():
            if not acct.can_submit or not acct.fork_repo or acct.status in ("disabled", "needs_reauth"):
                continue
            token = self._decrypt_token(acct)
            if not token or acct.fork_repo in seen_forks:
                continue
            seen_forks.add(acct.fork_repo)
            targets.append((acct.github_id, acct.fork_repo, token, acct.id, acct.name))
        return targets

    def test_token(
        self,
        token: str,
        github_id: str | None = None,
        fork_repo: str | None = None,
        *,
        api_base_url: str = "https://api.github.com",
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        """Verify a GitHub token via REST ``/user``, ``/rate_limit``, and optional fork ``/repos/{fork}``."""
        clean_tok = token.strip()
        if not clean_tok:
            return {"ok": False, "error": "token is empty"}

        base = api_base_url.rstrip("/")
        headers = {
            "Authorization": f"Bearer {clean_tok}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        owned_client = client is None
        http = client or httpx.Client(timeout=20)
        try:
            user_resp = http.get(f"{base}/user", headers=headers)
            if user_resp.status_code == 401:
                return {"ok": False, "error": "GitHub token rejected with HTTP 401"}
            user_resp.raise_for_status()
            login = str((user_resp.json() or {}).get("login") or "").strip()

            rl_resp = http.get(f"{base}/rate_limit", headers=headers)
            rl_resp.raise_for_status()
            core = ((rl_resp.json() or {}).get("resources") or {}).get("core") or {}
            rl_rem = core.get("remaining")
            rl_lim = core.get("limit")
            rl_reset = (
                datetime.fromtimestamp(float(core["reset"]), UTC).isoformat()
                if core.get("reset")
                else None
            )

            fork_accessible: bool | None = None
            if fork_repo and fork_repo.strip():
                repo_resp = http.get(f"{base}/repos/{fork_repo.strip().strip('/')}", headers=headers)
                if repo_resp.status_code == 200:
                    perms = (repo_resp.json() or {}).get("permissions") or {}
                    fork_accessible = bool(perms.get("push", True))
                else:
                    fork_accessible = False

            gid_matches = (
                login.lower() == github_id.strip().lower()
                if (github_id and github_id.strip() and login)
                else None
            )
            return {
                "ok": True,
                "login": login or None,
                "github_id_matches": gid_matches,
                "rate_limit_remaining": int(rl_rem) if rl_rem is not None else None,
                "rate_limit_limit": int(rl_lim) if rl_lim is not None else None,
                "rate_limit_reset_at": rl_reset,
                "fork_accessible": fork_accessible,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        finally:
            if owned_client:
                http.close()
