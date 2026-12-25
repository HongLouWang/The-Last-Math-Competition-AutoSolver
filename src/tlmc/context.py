"""Builds the shared runtime objects used by the CLI and services."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import redis
from sqlalchemy import Engine

from tlmc.config import Secrets, Settings, load_secrets, load_settings
from tlmc.db.session import make_engine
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


def build_context() -> AppContext:
    settings = load_settings()
    secrets = load_secrets()
    token = secrets.github_token.get_secret_value() if secrets.github_token else None
    return AppContext(
        settings=settings,
        secrets=secrets,
        engine=make_engine(secrets.pg_url.get_secret_value()),
        redis_state=RedisState(redis.Redis.from_url(secrets.redis_url.get_secret_value(), socket_timeout=30, socket_connect_timeout=10, health_check_interval=30)),
        gh=GhClient(token),
        mirror=GitMirror(mirror_dir(), settings.fork_repo, settings.upstream_repo, token),
    )
