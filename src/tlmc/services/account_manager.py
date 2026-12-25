"""Background proactive token refresh and quota pre-warming service."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select

from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.models import AuthRevokedError
from tlmc.accounts.pool import AccountPool, row_to_record
from tlmc.accounts.sandbox import SandboxManager
from tlmc.config import Settings
from tlmc.db.models import Account
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.paths import accounts_dir
from tlmc.services.loop import run_loop

log = logging.getLogger(__name__)
LOCK_TTL_S = 600


@dataclass
class AccountManagerReport:
    cooled_recovered: int = 0
    refreshed: int = 0
    probed: int = 0
    needs_reauth: int = 0
    errors: int = 0


class AccountManagerService:
    def __init__(
        self,
        pool: AccountPool,
        settings_fn: Callable[[], Settings],
        clock: Callable[[], datetime] = utcnow,
        keyring_factory: Callable[[], MasterKeyRing | None] | None = None,
    ):
        self.pool = pool
        self._settings_fn = settings_fn
        self._clock = clock
        self._keyring_factory = keyring_factory

    def tick(self) -> AccountManagerReport:
        rep = AccountManagerReport()
        if self.pool.keyring is None and self._keyring_factory is not None:
            kr = self._keyring_factory()
            if kr is not None:
                self.pool.keyring = kr
                sbx_dir = getattr(self.pool, "_sandboxes_dir", None) or accounts_dir()
                self.pool.sandboxes = SandboxManager(sbx_dir, kr, self.pool.leases)
        if self.pool.keyring is None:
            return rep
        now = self._clock()
        cfg = self._settings_fn().accounts

        # 1. Recover expired cooldowns
        with session_scope(self.pool.engine) as s:
            rows = list(s.scalars(select(Account).where(Account.status.in_(("active", "cooldown")))))
            records = []
            for r in rows:
                if r.status == "cooldown" and r.cooldown_until is not None and r.cooldown_until <= now:
                    r.status, r.cooldown_until, r.status_reason = "active", None, None
                    rep.cooled_recovered += 1
                records.append(row_to_record(r))

        # 2. Refresh expiring tokens and sync rotated sandbox credentials
        for rec in records:
            adapter = self.pool.adapters.get(rec.provider)
            if adapter is None:
                continue
            try:
                home = None
                if rec.provider != "github" and self.pool.sandboxes is not None:
                    synced = self.pool.sandboxes.sync_back(rec, adapter)
                    if synced is not None:
                        _, _, disk_creds = synced
                        rec = self.pool._persist_rotated_creds(rec.id, rec.provider, disk_creds)
                    home, creds, promoted = self.pool.sandboxes.prepare(rec, adapter)
                    if promoted is not None:
                        rec = self.pool._persist_rotated_creds(rec.id, rec.provider, promoted)
                        creds = promoted
                else:
                    creds = self.pool.keyring.decrypt_json(rec.id, rec.provider, rec.encrypted_credentials)

                stale_refresh = (
                    rec.last_refreshed_at is None
                    or (now - rec.last_refreshed_at) >= timedelta(hours=6)
                )
                expiring = (
                    rec.token_expires_at is not None
                    and rec.token_expires_at <= now + timedelta(seconds=cfg.refresh_lead_seconds)
                )
                if expiring or stale_refresh:
                    refreshed_now = False
                    with self.pool.leases.cred_lock(rec.id):
                        outcome = adapter.refresh_if_needed(
                            rec, home, creds, now=now, lead_s=cfg.refresh_lead_seconds, force=expiring
                        )
                        if outcome.refreshed:
                            rec = self.pool._persist_rotated_creds(rec.id, rec.provider, outcome.credentials)
                            refreshed_now = True
                            rep.refreshed += 1
                        with session_scope(self.pool.engine) as s:
                            row = s.get(Account, rec.id)
                            if row is not None:
                                row.last_refreshed_at = now
                                if outcome.token_expires_at is not None:
                                    row.token_expires_at = outcome.token_expires_at
                                    if rec.provider == "github" and outcome.token_expires_at <= now + timedelta(days=7):
                                        add_event(s, "account_expiring_soon", {
                                            "account": row.name,
                                            "provider": row.provider,
                                            "expires_at": outcome.token_expires_at.isoformat(),
                                        })
                                if outcome.subject and not row.subject:
                                    row.subject = outcome.subject
                    if refreshed_now and home is not None and self.pool.sandboxes is not None:
                        self.pool.sandboxes.prepare(rec, adapter)
            except AuthRevokedError as exc:
                self.pool._mark_needs_reauth(rec.id, str(exc))
                rep.needs_reauth += 1
                continue
            except Exception as exc:  # noqa: BLE001
                log.warning("account refresh error on %s: %s", rec.name, exc)
                rep.errors += 1
                continue

            # 3. Pre-warm remote quota snapshots for active accounts
            if rec.status == "active":
                readings = self.pool.get_quota_readings(
                    rec,
                    force=True,
                    min_ttl_s=cfg.refresh_interval_seconds + 60,
                )
                if readings:
                    rep.probed += 1
                elif readings == []:
                    rep.needs_reauth += 1
        return rep


def run_account_manager(svc: AccountManagerService, stop: threading.Event) -> None:
    rs = svc.pool.rs
    owner = f"{socket.gethostname()}:{os.getpid()}"

    def tick() -> None:
        if not rs.acquire_lock("account_manager", owner, LOCK_TTL_S):
            log.info("account_manager lock is held by another instance")
            return
        rep = svc.tick()
        log.info("account_manager tick: %s", rep)

    try:
        run_loop(
            "account-manager",
            tick,
            lambda: svc._settings_fn().accounts.refresh_interval_seconds,
            stop,
            heartbeat_fn=lambda: rs.service_heartbeat("account-manager"),
        )
    finally:
        rs.release_lock("account_manager", owner)
