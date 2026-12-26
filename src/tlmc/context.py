"""Builds the shared runtime objects used by the CLI and services."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import redis
from sqlalchemy import Engine, select

from tlmc.config import Secrets, Settings, load_secrets, load_settings
from tlmc.db.models import GitHubAccount
from tlmc.db.session import make_engine, session_scope
from tlmc.gh import GhClient
from tlmc.git_mirror import GitMirror
from tlmc.paths import mirror_dir
from tlmc.redis_state import RedisState


@dataclass
class AppContext:
    settings: Settings
    secrets: Secrets | None
    engine: Engine
    redis_state: RedisState
    gh: GhClient | None
    mirror: GitMirror | None
    settings_fn: Callable[[], Settings] | None = None


def _default_fork_repo(engine: Engine) -> str:
    """Return the highest-priority active GitHub submit account's fork_repo, or '' if none."""
    try:
        with session_scope(engine) as s:
            row = s.scalar(
                select(GitHubAccount)
                .where(
                    GitHubAccount.can_submit.is_(True),
                    GitHubAccount.fork_repo.is_not(None),
                    GitHubAccount.status != "disabled",
                )
                .order_by(GitHubAccount.priority, GitHubAccount.name)
                .limit(1)
            )
            return str(row.fork_repo or "").strip() if row is not None else ""
    except Exception:  # noqa: BLE001 - DB may not be migrated yet during `tlmc db upgrade`
        return ""


def build_context() -> AppContext:
    settings = load_settings()
    secrets = load_secrets()
    token = secrets.github_token.get_secret_value() if secrets.github_token else None
    engine = make_engine(secrets.pg_url.get_secret_value())
    fork_repo = _default_fork_repo(engine)
    return AppContext(
        settings=settings,
        secrets=secrets,
        engine=engine,
        redis_state=RedisState(redis.Redis.from_url(secrets.redis_url.get_secret_value(), socket_timeout=30, socket_connect_timeout=10, health_check_interval=30)),
        gh=GhClient(token),
        mirror=GitMirror(mirror_dir(), fork_repo, settings.upstream_repo, token),
    )
