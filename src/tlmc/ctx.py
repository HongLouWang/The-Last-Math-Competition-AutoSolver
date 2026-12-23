"""Read-only queries over archived agent context (`tlmc ctx`, spec §9.2)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import AgentRun, AgentStep, Artifact, Problem, Round, Submission, Task

HEADLINE_OPTS = "MaxFragments=2, MaxWords=25, MinWords=8, StartSel=<<, StopSel=>>"


@dataclass
class Hit:
    run_id: int
    step_idx: int
    kind: str
    agent: str
    role: str
    problem_id: str | None
    task_id: str | None
    round_n: int | None
    snippet: str


def search(s: Session, query: str, problem: str | None = None, task: str | None = None,
           agent: str | None = None, kind: str | None = None, limit: int = 20) -> list[Hit]:
    q = func.plainto_tsquery("simple", query)
    rank = func.ts_rank(AgentStep.tsv, q)
    inner = (select(AgentStep.id.label("sid"), rank.label("rank"))
             .join(AgentRun, AgentRun.id == AgentStep.agent_run_id)
             .outerjoin(Task, Task.id == AgentRun.task_id)
             .where(AgentStep.tsv.op("@@")(q)))
    if problem:
        inner = inner.where(Task.problem_id == problem)
    if task:
        inner = inner.where(AgentRun.task_id == uuid.UUID(task))
    if agent:
        inner = inner.where(AgentRun.agent == agent)
    if kind:
        inner = inner.where(AgentStep.kind == kind)
    top = inner.order_by(rank.desc(), AgentStep.id.desc()).limit(limit).subquery()
    rows = s.execute(
        select(AgentStep.agent_run_id, AgentStep.step_idx, AgentStep.kind, AgentRun.agent, AgentRun.role,
               Task.problem_id, AgentRun.task_id, AgentRun.round_n,
               func.ts_headline("simple", AgentStep.content, q, HEADLINE_OPTS))
        .join(top, top.c.sid == AgentStep.id)
        .join(AgentRun, AgentRun.id == AgentStep.agent_run_id)
        .outerjoin(Task, Task.id == AgentRun.task_id)
        .order_by(top.c.rank.desc(), AgentStep.id.desc())
    ).all()
    return [Hit(r[0], r[1], r[2], r[3], r[4], r[5], str(r[6]) if r[6] else None, r[7], r[8]) for r in rows]


def parse_range(spec: str | None) -> tuple[int | None, int | None]:
    if not spec:
        return None, None
    a, _, b = spec.partition("..")
    return (int(a) if a else None, int(b) if b else None)


def show(s: Session, run_id: int, start: int | None = None,
         end: int | None = None) -> tuple[AgentRun | None, list[AgentStep]]:
    q = select(AgentStep).where(AgentStep.agent_run_id == run_id)
    if start is not None:
        q = q.where(AgentStep.step_idx >= start)
    if end is not None:
        q = q.where(AgentStep.step_idx <= end)
    return s.get(AgentRun, run_id), list(s.scalars(q.order_by(AgentStep.step_idx)))


def _check_line(check: dict | None) -> str | None:
    if not check:
        return None
    if check.get("ok"):
        return "check: ok"
    failed = [i.get("name") for i in check.get("items", []) if not i.get("ok")]
    return f"check: failed ({', '.join(failed)})"


def _verdict_lines(v: dict | None) -> list[str]:
    if not v:
        return []
    lines = [f"review: pass={v.get('pass')} compiled={v.get('compiled')} "
             f"semantic_match={v.get('semantic_match')} format_ok={v.get('format_ok')}",
             f"summary: {v.get('summary', '')}"]
    for i in v.get("issues") or []:
        hint = f" (fix: {i['fix_hint']})" if i.get("fix_hint") else ""
        lines.append(f"  - [{i.get('severity')}] {i.get('location')}: {i.get('description')}{hint}")
    return lines


def history(s: Session, problem_id: str, *, redact_external: bool = False) -> str:
    p = s.get(Problem, problem_id)
    if p is None:
        return f"problem {problem_id} not found\n"
    out = [f"# History of conjecture {problem_id}", f"upstream: {p.upstream_status}  local: {p.local_status}"]
    if p.unprovable_category:
        if redact_external:
            out.append(f"unprovable: {p.unprovable_category}")
        else:
            out.append(f"unprovable: {p.unprovable_category}  report: {p.unprovable_report_path or '-'}")
    if p.triage_score is not None:
        out.append(f"triage: score={p.triage_score} notes={p.triage_notes}")
    tasks = s.scalars(select(Task).where(Task.problem_id == problem_id).order_by(Task.created_at)).all()
    if not tasks:
        out.append("\nNo previous tasks.")
    for t in tasks:
        out += ["", f"## Task {t.id} — {t.state} (outcome {t.outcome or '-'}, round {t.round}, "
                    f"created {t.created_at:%Y-%m-%d %H:%M}Z)"]
        if t.pause_reason:
            out.append(f"reason: {t.pause_reason}")
        runs = s.scalars(select(AgentRun).where(AgentRun.task_id == t.id).order_by(AgentRun.id)).all()
        for r in s.scalars(select(Round).where(Round.task_id == t.id).order_by(Round.n)):
            out.append(f"### Round {r.n} — {r.status}")
            line = _check_line(r.check_result)
            if line:
                out.append(line)
            out += _verdict_lines(r.review_verdict)
            if r.review_report_path and not redact_external:
                out.append(f"review report: {r.review_report_path}")
            labels = [f"#{x.id} {x.role}/{x.agent}" + (f" session {x.session_id}" if x.session_id else "")
                      for x in runs if x.round_n == r.n]
            if labels:
                out.append("agent runs: " + ", ".join(labels))
        if t.last_feedback:
            out += ["last feedback sent to the prover:", t.last_feedback[:2000]]
        sub = s.scalar(select(Submission).where(Submission.task_id == t.id))
        if sub is not None:
            if redact_external:
                out.append(f"submission: PR #{sub.pr_number} ({sub.pr_state})")
            else:
                out.append(f"submission: {sub.submission_dir} PR #{sub.pr_number} {sub.pr_url} ({sub.pr_state})")
    return "\n".join(out) + "\n"


def files(s: Session, task_id: str) -> list[Artifact]:
    return list(s.scalars(select(Artifact).where(Artifact.task_id == uuid.UUID(task_id))
                          .order_by(Artifact.agent_run_id, Artifact.path)))
