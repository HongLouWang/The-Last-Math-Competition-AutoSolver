"""Queries shared by the scheduler and the resumer."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.redis_state import RedisState
from tlmc.states import Pause
from tlmc.states import TaskState as S

ACTIVE_STATES = (S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING)


def concurrency_limit(settings: Settings, rs: RedisState, now: float) -> int:
    if not settings.adaptive_concurrency:
        return settings.max_parallel
    return rs.maybe_recover(settings.max_parallel, now)


def count_active(s: Session) -> int:
    return s.scalar(select(func.count()).select_from(Task).where(Task.state.in_(ACTIVE_STATES))) or 0


def resumable_tasks(s: Session, settings: Settings, pause: Pause, now: datetime) -> list[Task]:
    """Tasks the resumer may restart now (they take priority over new problems)."""
    if pause == Pause.stop:
        return []
    conds = [
        and_(Task.state == S.CRASHED, Task.crash_count <= settings.resumer.max_crash_retries),
        and_(Task.state == S.PAUSED_QUOTA, or_(Task.resume_after.is_(None), Task.resume_after <= now)),
    ]
    if pause == Pause.none:
        conds.append(Task.state == S.PAUSED_MANUAL)
    return list(s.scalars(select(Task).where(or_(*conds)).order_by(Task.updated_at)))
