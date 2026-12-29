"""Read-only statistics aggregation (docs/design/2026-12-29-statistics-page-design.md).

Small projections are fetched with SQLAlchemy and aggregated in Python so the module runs
identically on PostgreSQL and on SQLite in unit tests.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import Event, Problem, Rejection, Round, Submission, Task
from tlmc.states import COMPLETED_STATES, UnprovableCategory

RANGES = ("all", "24h", "7d", "30d", "custom")
_RANGE_DELTAS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
FAILED_STATES = frozenset({"FAILED_BUDGET", "FAILED_CRASH", "ABORTED"})
OUTCOME_CLASSES = ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")
UNKNOWN = "unknown"
UNPROVABLE_KEYS = (*(c.value for c in UnprovableCategory), UNKNOWN)
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_hit_tokens",
    "cache_miss_tokens",
    "cache_write_30m_tokens",
    "cache_write_12h_tokens",
)
DIMENSIONS = {
    "model": "model",
    "coding_agent": "agent",
    "role": "role",
    "provider": "provider_id",
    "account": "account_name_snapshot",
    "agent_profile": "agent_profile",
}
_TRIAGE_EVENTS = ("triage_batch", "triage_failed", "triage_unparseable")


class StatsParamError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class StatsParams:
    range: str = "all"
    since: datetime | None = None
    until: datetime | None = None
    tz: str = "UTC"


@dataclass(frozen=True)
class Window:
    range: str
    since: datetime | None
    until: datetime | None
    tz: ZoneInfo


def _aware(dt: datetime | None) -> datetime | None:
    """Normalize to an aware UTC datetime; SQLite returns naive datetimes that are already UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    aware = _aware(dt)
    return aware.isoformat().replace("+00:00", "Z") if aware else None


def _rate(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


def _avg(total: float, n: int, digits: int = 2) -> float | None:
    return round(total / n, digits) if n else None


def resolve_window(params: StatsParams, now: datetime) -> Window:
    if params.range not in RANGES:
        raise StatsParamError("invalid_range", f"unknown range {params.range!r}")
    try:
        tz = ZoneInfo(params.tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise StatsParamError("invalid_tz", f"unknown time zone {params.tz!r}") from exc
    now = _aware(now)
    if params.range == "all":
        return Window("all", None, None, tz)
    if params.range == "custom":
        since = _aware(params.since)
        until = _aware(params.until) or now
        if since is None:
            raise StatsParamError("invalid_range", "range=custom requires since")
        if since >= until:
            raise StatsParamError("invalid_range", "since must be earlier than until")
        return Window("custom", since, until, tz)
    return Window(params.range, now - _RANGE_DELTAS[params.range], now, tz)


# ----------------------------------------------------------------------------- outcomes
def _classify(state: str, outcome: str | None) -> str:
    if outcome in ("proved", "disproved", "unprovable"):
        return outcome
    return "no_conclusion" if state in FAILED_STATES else "in_progress"


def _empty_classes() -> dict[str, Any]:
    out: dict[str, Any] = dict.fromkeys(OUTCOME_CLASSES, 0)
    out["unprovable_by_category"] = dict.fromkeys(UNPROVABLE_KEYS, 0)
    return out


def _bump(bucket: dict[str, Any], cls: str, category: str | None) -> None:
    bucket[cls] += 1
    if cls == "unprovable":
        cats = bucket["unprovable_by_category"]
        cats[category if category in cats else UNKNOWN] += 1


def _triage(session: Session, problems: list[Any]) -> dict[str, Any]:
    scored = missing = untriaged = 0
    bins = [0] * 10
    for p in problems:
        if p.triage_score is None:
            untriaged += 1
            continue
        if isinstance(p.triage_notes, dict) and p.triage_notes.get("missing") is True:
            missing += 1
            continue
        scored += 1
        score = min(max(float(p.triage_score), 0.0), 1.0)
        # 10 equal-width bins over [0, 1]; the last bin is closed so 1.0 lands in it.
        bins[min(int(round(score * 10, 9)), 9)] += 1
    counts = dict(
        session.execute(
            select(Event.type, func.count()).where(Event.type.in_(_TRIAGE_EVENTS)).group_by(Event.type)
        ).all()
    )
    return {
        "scored": scored,
        "missing": missing,
        "untriaged": untriaged,
        "batches": counts.get("triage_batch", 0),
        "failed_batches": counts.get("triage_failed", 0) + counts.get("triage_unparseable", 0),
        "histogram": [{"lo": round(i / 10, 1), "hi": round((i + 1) / 10, 1), "count": bins[i]} for i in range(10)],
    }


def _review(session: Session, tasks: list[Any]) -> dict[str, Any]:
    reviewed = accepted = 0
    reviewed_tasks: set[Any] = set()
    accepted_tasks: set[Any] = set()
    for task_id, status, verdict in session.execute(select(Round.task_id, Round.status, Round.review_verdict)):
        if verdict is None:
            continue
        reviewed += 1
        reviewed_tasks.add(task_id)
        if status == "accepted":
            accepted += 1
            accepted_tasks.add(task_id)
    round_of = {t.id: t.round for t in tasks}
    to_accept = [round_of[t] for t in accepted_tasks if t in round_of]
    finished = [t.round for t in tasks if t.state in COMPLETED_STATES]
    return {
        "reviewed_rounds": reviewed,
        "accepted_rounds": accepted,
        "round_pass_rate": _rate(accepted, reviewed),
        "reviewed_tasks": len(reviewed_tasks),
        "accepted_tasks": len(accepted_tasks),
        "task_pass_rate": _rate(len(accepted_tasks), len(reviewed_tasks)),
        "avg_rounds_to_accept": _avg(sum(to_accept), len(to_accept)),
        "avg_rounds_all": _avg(sum(finished), len(finished)),
    }


def _prs(session: Session) -> dict[str, Any]:
    subs = session.execute(select(Submission.problem_id, Submission.pr_state, Submission.attempt_no)).all()
    return {
        "submitted": len(subs),
        "open": sum(1 for s in subs if s.pr_state == "open"),
        "merged": sum(1 for s in subs if s.pr_state == "merged"),
        "closed": sum(1 for s in subs if s.pr_state == "closed"),
        "rework_submissions": sum(1 for s in subs if (s.attempt_no or 1) > 1),
        "rejections": session.scalar(select(func.count()).select_from(Rejection)) or 0,
        "problems_merged": len({s.problem_id for s in subs if s.pr_state == "merged"}),
    }


def _success(tasks: list[Any]) -> dict[str, list[dict[str, Any]]]:
    def table(attr: str) -> list[dict[str, Any]]:
        acc: dict[str, dict[str, int]] = defaultdict(
            lambda: {"tasks": 0, "proved": 0, "disproved": 0, "unprovable": 0, "no_conclusion": 0}
        )
        for t in tasks:
            if t.outcome is None and t.state not in FAILED_STATES:
                continue
            row = acc[getattr(t, attr) or UNKNOWN]
            row["tasks"] += 1
            row[_classify(t.state, t.outcome)] += 1
        rows = [
            {"key": k, **v, "success_rate": _rate(v["proved"] + v["disproved"], v["tasks"])} for k, v in acc.items()
        ]
        return sorted(rows, key=lambda r: (-r["tasks"], r["key"]))

    return {"by_model": table("last_prover_model"), "by_agent": table("last_prover_coding_agent")}


def compute_outcomes(session: Session) -> dict[str, Any]:
    problems = session.execute(
        select(Problem.id, Problem.unprovable_category, Problem.triage_score, Problem.triage_notes)
    ).all()
    category = {p.id: p.unprovable_category for p in problems}
    tasks = session.execute(
        select(
            Task.id,
            Task.problem_id,
            Task.state,
            Task.outcome,
            Task.round,
            Task.created_at,
            Task.last_prover_model,
            Task.last_prover_coding_agent,
        )
    ).all()
    # Latest task per problem: created_at DESC, id DESC.
    latest: dict[str, Any] = {}
    for t in tasks:
        cur = latest.get(t.problem_id)
        if cur is None or (_aware(t.created_at), str(t.id)) > (_aware(cur.created_at), str(cur.id)):
            latest[t.problem_id] = t
    by_problem = _empty_classes()
    by_task = _empty_classes()
    for t in latest.values():
        _bump(by_problem, _classify(t.state, t.outcome), category.get(t.problem_id))
    for t in tasks:
        _bump(by_task, _classify(t.state, t.outcome), category.get(t.problem_id))
    return {
        "problems_total": len(problems),
        "problems_attempted": len(latest),
        "problems_never_attempted": len(problems) - len(latest),
        "by_problem": by_problem,
        "by_task": by_task,
        "triage": _triage(session, problems),
        "review": _review(session, tasks),
        "prs": _prs(session),
        "success": _success(tasks),
    }
