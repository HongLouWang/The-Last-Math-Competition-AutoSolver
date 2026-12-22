"""`tlmc` command line interface."""

from __future__ import annotations

import typer
from sqlalchemy import func, select

from tlmc.context import build_context
from tlmc.db.models import Problem, Task
from tlmc.db.repo import reset_problem
from tlmc.db.session import session_scope
from tlmc.pause import effective_pause
from tlmc.states import Pause

app = typer.Typer(no_args_is_help=True, help="TLMC AutoResolver")
db_app = typer.Typer(help="Database commands")
problem_app = typer.Typer(help="Problem commands")
task_app = typer.Typer(help="Task commands")
app.add_typer(db_app, name="db")
app.add_typer(problem_app, name="problem")
app.add_typer(task_app, name="task")


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply Alembic migrations."""
    from alembic import command
    from alembic.config import Config

    from tlmc.config import repo_root

    command.upgrade(Config(str(repo_root() / "alembic.ini")), "head")
    typer.echo("database upgraded")


@app.command("sync")
def sync() -> None:
    """Sync the upstream problem set into PostgreSQL."""
    from tlmc.sync.run import run_sync
    from tlmc.wiring import build_account_pool

    c = build_context()
    res = run_sync(c.engine, c.settings, c.mirror, c.gh, account_pool=build_account_pool(c))
    typer.echo(f"upstream {res.upstream_sha[:12]}: new={res.counts.new} newly_solved={res.counts.newly_solved} "
               f"statement_changed={res.counts.statement_changed} foreign_pr={res.counts.foreign_pr}")


@app.command("status")
def status() -> None:
    """Show problem/task counts and the effective pause."""
    c = build_context()
    settings = c.settings
    with session_scope(c.engine) as s:
        local = s.execute(select(Problem.local_status, func.count()).group_by(Problem.local_status)).all()
        tasks = s.execute(select(Task.state, func.count()).group_by(Task.state)).all()
        running = s.execute(
            select(Task.id, Task.problem_id, Task.state, Task.round, Task.pause_reason)
            .where(Task.finished_at.is_(None)).order_by(Task.created_at)
        ).all()
    typer.echo(f"effective pause: {effective_pause(settings.pause, c.redis_state.get_pause())}")
    typer.echo("problems: " + ", ".join(f"{k}={v}" for k, v in sorted(local)))
    typer.echo("tasks: " + ", ".join(f"{k}={v}" for k, v in sorted(tasks)))
    for tid, pid, state, rnd, reason in running:
        typer.echo(f"  {tid} problem={pid} state={state} round={rnd}" + (f" reason={reason}" if reason else ""))


@problem_app.command("show")
def problem_show(problem_id: str) -> None:
    c = build_context()
    with session_scope(c.engine) as s:
        p = s.get(Problem, problem_id)
        if p is None:
            raise typer.Exit(code=1)
        typer.echo(f"id: {p.id}\nupstream: {p.upstream_status}\nlocal: {p.local_status}\n"
                   f"unprovable: {p.unprovable_category or '-'}\nreport: {p.unprovable_report_path or '-'}\n"
                   f"triage_score: {p.triage_score}\nforeign_open_prs: {p.foreign_open_prs}\n\n{p.statement_md}")


@problem_app.command("reset")
def problem_reset(problem_id: str) -> None:
    """Make an unprovable/closed problem selectable again."""
    c = build_context()
    with session_scope(c.engine) as s:
        reset_problem(s, problem_id)
    typer.echo(f"problem {problem_id} reset")


@app.command("pause")
def pause(level: Pause) -> None:
    """Set the Redis pause flag (none | drain | stop)."""
    build_context().redis_state.set_pause(level)
    typer.echo(f"redis pause set to {level}")


@app.command("quota")
def quota() -> None:
    """Show GLM and Gemini quota against the configured thresholds."""
    from tlmc.wiring import build_quota_gate

    ctx = build_context()
    gate = build_quota_gate(ctx)
    for provider in ("glm", "gemini"):
        gate.invalidate(provider)
    for role, provider in (("triage", "glm"), ("prover", "glm"), ("reviewer", "gemini")):
        st = gate.check(provider, role=role)
        w_min, h_min = ctx.settings.quota.thresholds_for(role)
        windows = ", ".join(f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at
                            else f"{r.window}={r.remaining:.0%}" for r in st.readings)
        typer.echo(f"{role} ({provider}, min 5h={h_min:.0%} weekly={w_min:.0%}): "
                   f"{'OK' if st.ok else 'BLOCKED'} {windows} {st.reason or ''}".rstrip())


@app.command("worker", hidden=True)
def worker(task_id: str) -> None:
    """Run the worker for one task (spawned by the scheduler/resumer)."""
    import uuid

    from tlmc.services.submit_wiring import maybe_submitter
    from tlmc.wiring import build_worker_deps
    from tlmc.worker import Worker

    ctx = build_context()
    final = Worker(uuid.UUID(task_id), build_worker_deps(ctx, maybe_submitter(ctx))).run()
    typer.echo(f"task {task_id} -> {final}")


@task_app.command("show")
def task_show(task_id: str) -> None:
    import uuid

    from tlmc.db.models import Event, Round

    c = build_context()
    with session_scope(c.engine) as s:
        t = s.get(Task, uuid.UUID(task_id))
        if t is None:
            raise typer.Exit(code=1)
        typer.echo(f"task {t.id}\nproblem {t.problem_id}\nstate {t.state} (resume {t.resume_stage})\n"
                   f"round {t.round}\noutcome {t.outcome}\nzcode session {t.zcode_session_id}\n"
                   f"workspace {t.workspace_path}\npause {t.pause_reason} until {t.resume_after}")
        for r in s.scalars(select(Round).where(Round.task_id == t.id).order_by(Round.n)):
            typer.echo(f"  round {r.n}: {r.status} check_ok={(r.check_result or {}).get('ok')} "
                       f"review={r.review_report_path}")
        for e in s.scalars(select(Event).where(Event.task_id == t.id).order_by(Event.id)):
            typer.echo(f"  {e.ts:%Y-%m-%d %H:%M:%S} {e.type} {e.payload}")


@task_app.command("start")
def task_start(problem_id: str) -> None:
    """Create a task for one problem and run it in the foreground (smoke testing)."""
    from tlmc.db.repo import create_task

    with session_scope(build_context().engine) as s:
        tid = create_task(s, problem_id).id
    typer.echo(f"created task {tid}")
    worker(str(tid))

ctx_app = typer.Typer(help="Read-only queries over archived agent context")
app.add_typer(ctx_app, name="ctx")


@ctx_app.command("search")
def ctx_search(
    query: str,
    problem: str | None = typer.Option(None, "--problem", help="11-digit problem id"),
    task: str | None = typer.Option(None, "--task", help="task uuid"),
    agent: str | None = typer.Option(None, "--agent", help="zcode | agy | codex"),
    kind: str | None = typer.Option(None, "--kind", help="thinking | text | tool_call | tool_result"),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Full-text search over all archived agent steps."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        hits = ctx.search(s, query, problem=problem, task=task, agent=agent, kind=kind, limit=limit)
    for h in hits:
        typer.echo(f"run {h.run_id} step {h.step_idx} [{h.kind}] {h.agent}/{h.role} problem {h.problem_id} "
                   f"task {h.task_id} round {h.round_n}\n    {h.snippet}")
    if not hits:
        typer.echo("no matches")


@ctx_app.command("show")
def ctx_show(run_id: int, steps: str | None = typer.Option(None, "--steps", help="range a..b")) -> None:
    """Print the steps of one agent run."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        run, rows = ctx.show(s, run_id, *ctx.parse_range(steps))
    if run is None:
        typer.echo(f"agent run {run_id} not found")
        raise typer.Exit(code=1)
    typer.echo(f"run {run.id} {run.role}/{run.agent} session {run.session_id} task {run.task_id} "
               f"round {run.round_n} archive {run.archive_path}")
    for st in rows:
        typer.echo(f"--- step {st.step_idx} [{st.kind}] {st.ts or ''}\n{st.content}")


@ctx_app.command("history")
def ctx_history(problem_id: str) -> None:
    """All previous attempts on one problem."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        typer.echo(ctx.history(s, problem_id))


@ctx_app.command("files")
def ctx_files(task_id: str) -> None:
    """List archived files of one task."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        rows = ctx.files(s, task_id)
    for a in rows:
        typer.echo(f"run {a.agent_run_id} [{a.kind}] {a.bytes} B {a.path}")
    if not rows:
        typer.echo("no archived files")


@app.command("submit")
def submit(task_id: str) -> None:
    """Approve a READY_TO_SUBMIT task for submission (submit.mode = manual) and start its worker."""
    import uuid

    from tlmc.services.procs import Spawner
    from tlmc.states import TaskState

    c = build_context()
    with session_scope(c.engine) as s:
        t = s.get(Task, uuid.UUID(task_id))
        if t is None:
            typer.echo(f"task {task_id} not found")
            raise typer.Exit(code=1)
        if t.state != TaskState.READY_TO_SUBMIT:
            typer.echo(f"task {task_id} is {t.state}, not READY_TO_SUBMIT")
            raise typer.Exit(code=1)
        t.submit_approved, t.resume_after = True, None
    if c.settings.dry_run:
        typer.echo("approval recorded; dry_run is true, so nothing will be pushed")
        return
    if c.redis_state.is_alive(task_id):
        typer.echo("approval recorded; the task's worker is already running")
        return
    pid = Spawner().spawn_worker(task_id)
    typer.echo(f"approval recorded; worker started (pid {pid})")


@app.command("triage-batch", hidden=True)
def triage_batch() -> None:
    """Run one triage batch (spawned by the scheduler)."""
    import os

    from tlmc.agents.zcode import ZCodeRunner
    from tlmc.config import load_settings
    from tlmc.paths import var_dir
    from tlmc.triage import run_triage_batch
    from tlmc.wiring import build_account_pool, build_quota_gate, runner_for_lease

    c = build_context()
    owner = f"triage:{os.getpid()}"
    if not c.redis_state.acquire_lock("triage", owner, 5 * 3600):
        typer.echo("another triage batch is running")
        return
    try:
        pool = build_account_pool(c)
        if not pool.has_agent_accounts() and not build_quota_gate(c).check("glm", role="triage").ok:
            typer.echo("GLM quota below threshold; skipping triage")
            return
        s = load_settings()
        runner = ZCodeRunner(s.prover, reasoning_level=s.triage.reasoning_level)
        n = run_triage_batch(
            c.engine, runner, s, c.redis_state, var_dir() / "triage",
            account_pool=pool, runner_factory=lambda lease: runner_for_lease(load_settings(), lease),
        )
        typer.echo(f"triaged {n} problems")
    finally:
        c.redis_state.release_lock("triage", owner)


run_app = typer.Typer(help="Long-running services (supervisord entry points)")
app.add_typer(run_app, name="run")


def _service_setup():
    import logging
    import threading

    from tlmc.services.loop import install_stop_handlers

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop = threading.Event()
    install_stop_handlers(stop)
    return build_context(), stop


@run_app.command("scheduler")
def run_scheduler_cmd() -> None:
    from tlmc.services.runtime import build_scheduler, build_spawner
    from tlmc.services.scheduler import run_scheduler

    ctx, stop = _service_setup()
    run_scheduler(build_scheduler(ctx, build_spawner()), stop)


@run_app.command("resumer")
def run_resumer_cmd() -> None:
    import logging

    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.runtime import build_resumer, build_spawner

    ctx, stop = _service_setup()
    spawner = build_spawner()
    resumer = build_resumer(ctx, spawner)
    log = logging.getLogger("tlmc.resumer")

    def tick() -> None:
        rep = resumer.tick()
        spawner.reap()
        if any(rep.values()):
            log.info("resumer tick: %s", rep)

    run_loop("resumer", tick, lambda: load_settings().resumer.interval_seconds, stop)


@run_app.command("pr-tracker")
def run_pr_tracker_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.pr_tracker import poll_once
    from tlmc.wiring import build_account_pool

    ctx, stop = _service_setup()
    pool = build_account_pool(ctx)
    run_loop("pr-tracker", lambda: poll_once(ctx.engine, ctx.gh, load_settings().upstream_repo, account_pool=pool),
             lambda: load_settings().pr_tracker.poll_minutes * 60, stop)


@run_app.command("account-manager")
def run_account_manager_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.account_manager import AccountManagerService, run_account_manager
    from tlmc.wiring import build_account_pool

    ctx, stop = _service_setup()
    svc = AccountManagerService(build_account_pool(ctx), load_settings)
    run_account_manager(svc, stop)


@run_app.command("archiver")
def run_archiver_cmd() -> None:
    from tlmc.archiver.service import archiver_tick, backfill
    from tlmc.services.loop import run_loop
    from tlmc.services.runtime import archive_roots

    ctx, stop = _service_setup()
    roots = archive_roots()
    backfill(ctx.engine, ctx.redis_state)
    run_loop("archiver", lambda: archiver_tick(ctx.engine, ctx.redis_state, roots), lambda: 0, stop)


if __name__ == "__main__":
    app()
