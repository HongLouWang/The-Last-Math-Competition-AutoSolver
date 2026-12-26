"""`tlmc` command line interface."""

from __future__ import annotations

import json
from datetime import datetime

import typer
from sqlalchemy import func, select

from tlmc.context import build_context
from tlmc.db.models import Problem, Task
from tlmc.db.repo import reset_problem
from tlmc.db.session import session_scope
from tlmc.pause import effective_pause
from tlmc.states import Pause

app = typer.Typer(no_args_is_help=True, help="TLMC AutoSolver")
db_app = typer.Typer(help="Database commands")
problem_app = typer.Typer(help="Problem commands")
task_app = typer.Typer(help="Task commands")
rework_app = typer.Typer(help="PR rework commands")
control_app = typer.Typer(help="Redis control channel tools")
app.add_typer(db_app, name="db")
app.add_typer(problem_app, name="problem")
app.add_typer(task_app, name="task")
app.add_typer(rework_app, name="rework")
app.add_typer(control_app, name="control")


@app.command("init")
def init_cmd(
    github_id: str | None = typer.Option(None, "--github-id", help="Your GitHub username"),
    fork_repo: str | None = typer.Option(None, "--fork-repo", help="Your fork (owner/repo)"),
    pg_url: str | None = typer.Option(None, "--pg-url", help="PostgreSQL connection URL for SK/sk.json"),
    redis_url: str | None = typer.Option(None, "--redis-url", help="Redis connection URL for SK/sk.json"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing config.json / SK/sk.json"),
) -> None:
    """Create safe default config.json, SK/sk.json (0600), and var/ skeleton."""
    from tlmc.doctor import init_workspace

    res = init_workspace(
        github_id=github_id,
        fork_repo=fork_repo,
        pg_url=pg_url,
        redis_url=redis_url,
        force=force,
    )
    typer.echo(f"config:  {res.config_path} ({'created' if res.config_created else 'kept existing'})")
    typer.echo(f"secrets: {res.secrets_path} ({'created (0600)' if res.secrets_created else 'kept existing'})")
    typer.echo(f"var dir: {res.var_path}")
    typer.echo("next steps: edit config.json & SK/sk.json, then run `tlmc doctor`, `tlmc db upgrade`, and `tlmc demo`")


@app.command("doctor")
def doctor_cmd(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
    offline: bool = typer.Option(False, "--offline", help="Skip network checks such as `gh auth status`"),
    require_toolchain: bool = typer.Option(
        False, "--require-toolchain", help="Treat missing Lean 4 or LaTeX binaries as failures"
    ),
) -> None:
    """Check Python, config, secrets, PostgreSQL, Redis, Lean, LaTeX, and agent CLIs."""
    import json

    from tlmc.doctor import format_doctor_report, has_failures, run_doctor

    rows = run_doctor(offline=offline, require_toolchain=require_toolchain)
    if as_json:
        typer.echo(json.dumps([r.to_dict() for r in rows], indent=2))
    else:
        typer.echo(format_doctor_report(rows))
    if has_failures(rows):
        raise typer.Exit(code=1)


@app.command("demo")
def demo_cmd(
    real_toolchain: bool = typer.Option(
        False, "--real-toolchain", help="Run real `lake build`, axiom check, and `latexmk -pdf` (no Mathlib download)"
    ),
    clean: bool = typer.Option(False, "--clean", help="Drop `tlmc_demo` schema and var/demo/ after completion"),
) -> None:
    """Run a self-contained 2-round demo with zero paid accounts or GitHub tokens."""
    from tlmc.demo import run_demo
    from tlmc.states import TaskState

    summary = run_demo(real_toolchain=real_toolchain, clean=clean)
    mode = "real Lean 4 + LaTeX toolchain" if summary.real_toolchain else "fast simulated build"
    typer.echo(f"demo completed ({mode})")
    typer.echo(f"  schema:    {summary.schema}{' (cleaned)' if clean else ''}")
    typer.echo(f"  task:      {summary.task_id}")
    typer.echo(f"  state:     {summary.final_state} (dry_run=True; nothing pushed)")
    typer.echo(f"  rounds:    {summary.rounds} ({' -> '.join(summary.round_statuses)})")
    if not clean:
        typer.echo(f"  workspace: {summary.workspace_path}")
        typer.echo(f"  sandbox:   {summary.review_sandbox_path}")
    if summary.final_state != TaskState.READY_TO_SUBMIT:
        raise typer.Exit(code=1)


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


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


@app.command("status")
def status(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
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
    eff_pause = effective_pause(settings.pause, c.redis_state.get_pause())
    if as_json:
        payload = {
            "effective_pause": str(eff_pause),
            "problems": {k: v for k, v in sorted(local)},
            "tasks": {k: v for k, v in sorted(tasks)},
            "running": [
                {
                    "id": str(tid),
                    "problem_id": pid,
                    "state": state,
                    "round": rnd,
                    "pause_reason": reason,
                    "alive": c.redis_state.is_alive(str(tid)),
                }
                for tid, pid, state, rnd, reason in running
            ],
        }
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(f"effective pause: {eff_pause}")
    typer.echo("problems: " + ", ".join(f"{k}={v}" for k, v in sorted(local)))
    typer.echo("tasks: " + ", ".join(f"{k}={v}" for k, v in sorted(tasks)))
    for tid, pid, state, rnd, reason in running:
        typer.echo(f"  {tid} problem={pid} state={state} round={rnd}" + (f" reason={reason}" if reason else ""))


@problem_app.command("show")
def problem_show(
    problem_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    c = build_context()
    with session_scope(c.engine) as s:
        p = s.get(Problem, problem_id)
        if p is None:
            raise typer.Exit(code=1)
        if as_json:
            payload = {
                "id": p.id,
                "upstream_status": p.upstream_status,
                "local_status": p.local_status,
                "unprovable_category": p.unprovable_category,
                "unprovable_report_path": p.unprovable_report_path,
                "triage_score": p.triage_score,
                "foreign_open_prs": list(p.foreign_open_prs or []),
                "statement_md": p.statement_md,
            }
            typer.echo(json.dumps(payload, indent=2))
            return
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
    """Show account quotas and healthy role capacity (or v1 GLM/Gemini quota in fallback mode)."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.wiring import build_account_pool, build_quota_gate, single_account_quota_provider

    ctx = build_context()
    pool = build_account_pool(ctx)
    if not pool.is_managed_mode():
        gate = build_quota_gate(ctx)
        for provider in ("glm", "gemini"):
            gate.invalidate(provider)
        for role in ("triage", "prover", "reviewer"):
            provider = single_account_quota_provider(getattr(ctx.settings, role).cli)
            st = gate.check(provider, role=role)
            w_min, h_min = ctx.settings.quota.thresholds_for(role)
            windows = ", ".join(f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at
                                else f"{r.window}={r.remaining:.0%}" for r in st.readings)
            typer.echo(f"{role} ({provider}, min 5h={h_min:.0%} weekly={w_min:.0%}): "
                       f"{'OK' if st.ok else 'BLOCKED'} {windows} {st.reason or ''}".rstrip())
        return

    now = utcnow()
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]
    for a in recs:
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        readings = pool.get_quota_readings(a, force=True) if a.status == "active" else []
        windows = ", ".join(
            f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at else f"{r.window}={r.remaining:.0%}"
            for r in (readings or [])
        ) or "-"
        typer.echo(
            f"[{a.provider}] {a.name} status={a.status} leases={active}/{a.max_concurrent} "
            f"roles={','.join(a.roles)} {windows} day_tokens={d_tok}/{a.daily_token_limit or 'inf'} "
            f"week_tokens={w_tok}/{a.weekly_token_limit or 'inf'}"
        )
    s = ctx.settings
    typer.echo(
        "role healthy slots: "
        f"triage={pool.available_slots('triage', s.triage.chain())} "
        f"prover={pool.available_slots('prover', s.prover.chain())} "
        f"reviewer={pool.available_slots('reviewer', s.reviewer.chain())} "
        f"sync={pool.available_slots('sync')} "
        f"submit={pool.available_slots('submit')}"
    )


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
def task_show(
    task_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    import uuid

    from tlmc.db.models import Event, Round

    c = build_context()
    try:
        tid = uuid.UUID(task_id)
    except ValueError:
        raise typer.Exit(code=1) from None
    with session_scope(c.engine) as s:
        t = s.get(Task, tid)
        if t is None:
            raise typer.Exit(code=1)
        rounds = list(s.scalars(select(Round).where(Round.task_id == t.id).order_by(Round.n)))
        events = list(s.scalars(select(Event).where(Event.task_id == t.id).order_by(Event.id)))
        if as_json:
            payload = {
                "id": str(t.id),
                "problem_id": t.problem_id,
                "state": t.state,
                "resume_stage": t.resume_stage,
                "round": t.round,
                "outcome": t.outcome,
                "alive": c.redis_state.is_alive(str(t.id)),
                "pid": t.pid,
                "crash_count": t.crash_count,
                "submit_approved": t.submit_approved,
                "zcode_session_id": t.zcode_session_id,
                "prover_provider": t.prover_provider,
                "prover_model": t.prover_model,
                "prover_session_id": t.prover_session_id,
                "workspace_path": t.workspace_path,
                "pause_reason": t.pause_reason,
                "resume_after": _iso(t.resume_after),
                "created_at": _iso(t.created_at),
                "updated_at": _iso(t.updated_at),
                "finished_at": _iso(t.finished_at),
                "rounds": [
                    {
                        "n": r.n,
                        "status": r.status,
                        "check_ok": (r.check_result or {}).get("ok"),
                        "check_result": r.check_result,
                        "review_verdict": r.review_verdict,
                        "review_report_path": r.review_report_path,
                        "started_at": _iso(r.started_at),
                        "finished_at": _iso(r.finished_at),
                    }
                    for r in rounds
                ],
                "events": [
                    {
                        "id": e.id,
                        "ts": _iso(e.ts),
                        "type": e.type,
                        "payload": e.payload,
                    }
                    for e in events
                ],
            }
            typer.echo(json.dumps(payload, indent=2))
            return
        typer.echo(f"task {t.id}\nproblem {t.problem_id}\nstate {t.state} (resume {t.resume_stage})\n"
                   f"round {t.round}\noutcome {t.outcome}\nzcode session {t.zcode_session_id}\n"
                   f"workspace {t.workspace_path}\npause {t.pause_reason} until {t.resume_after}")
        for r in rounds:
            typer.echo(f"  round {r.n}: {r.status} check_ok={(r.check_result or {}).get('ok')} "
                       f"review={r.review_report_path}")
        for e in events:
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
    tok_parts = []
    if run.input_tokens is not None or run.output_tokens is not None:
        tok_parts.append(f"tokens={run.input_tokens or 0}in/{run.output_tokens or 0}out")
    if run.cache_hit_tokens is not None or run.cache_miss_tokens is not None:
        tok_parts.append(f"cache={run.cache_hit_tokens or 0}hit/{run.cache_miss_tokens or 0}miss")
    tok_suffix = (" " + " ".join(tok_parts)) if tok_parts else ""
    typer.echo(f"run {run.id} {run.role}/{run.agent} session {run.session_id} task {run.task_id} "
               f"round {run.round_n} archive {run.archive_path}{tok_suffix}")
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
    from tlmc.task_ops import approve_submission

    c = build_context()
    try:
        res = approve_submission(c, Spawner(), uuid.UUID(task_id))
    except (LookupError, ValueError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if res == "dry_run":
        typer.echo("approval recorded; dry_run is true, so nothing will be pushed")
    elif res == "already_running":
        typer.echo("approval recorded; the task's worker is already running")
    else:
        typer.echo("approval recorded; worker started")


@app.command("triage-batch", hidden=True)
def triage_batch() -> None:
    """Run one triage batch (spawned by the scheduler)."""
    import os

    try:
        os.setpriority(os.PRIO_PROCESS, 0, 19)
    except (AttributeError, OSError):
        pass

    from tlmc.config import load_settings
    from tlmc.paths import var_dir
    from tlmc.triage import run_triage_batch
    from tlmc.wiring import (
        build_account_pool,
        build_quota_gate,
        runner_for_lease,
        runner_for_role,
        single_account_quota_provider,
    )

    c = build_context()
    owner = f"triage:{os.getpid()}"
    if not c.redis_state.acquire_lock("triage", owner, 5 * 3600):
        typer.echo("another triage batch is running")
        return
    try:
        s = load_settings()
        pool = build_account_pool(c)
        qprov = single_account_quota_provider(s.triage.cli)
        if not pool.has_agent_accounts() and not build_quota_gate(c).check(qprov, role="triage").ok:
            typer.echo(f"{qprov} quota below threshold; skipping triage")
            return
        runner = runner_for_role(s, "triage")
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
    run_scheduler(
        build_scheduler(ctx, build_spawner()),
        stop,
        heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("scheduler"),
    )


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

    run_loop(
        "resumer",
        tick,
        lambda: load_settings().resumer.interval_seconds,
        stop,
        heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("resumer"),
    )


@run_app.command("pr-tracker")
def run_pr_tracker_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.pr_tracker import poll_once
    from tlmc.wiring import build_account_pool

    ctx, stop = _service_setup()
    pool = build_account_pool(ctx)
    run_loop(
        "pr-tracker",
        lambda: poll_once(ctx.engine, ctx.gh, load_settings().upstream_repo, account_pool=pool),
        lambda: load_settings().pr_tracker.poll_minutes * 60,
        stop,
        heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("pr-tracker"),
    )


@run_app.command("pr-rework")
def run_pr_rework_cmd() -> None:
    from tlmc.rework.service import build_service, run_pr_rework
    from tlmc.services.runtime import build_spawner

    ctx, stop = _service_setup()
    run_pr_rework(
        build_service(ctx, build_spawner()),
        stop,
        heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("pr-rework"),
    )


@run_app.command("control")
def run_control_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.control import register_all
    from tlmc.control.server import ControlServer

    ctx, stop = _service_setup()
    ctx.settings_fn = load_settings
    raw_key = ctx.secrets.control_hmac_key.get_secret_value() if ctx.secrets and ctx.secrets.control_hmac_key else ""
    try:
        key = bytes.fromhex(raw_key.strip())
    except ValueError as exc:
        raise typer.BadParameter("control_hmac_key must be valid hex (>= 64 hex chars)") from exc
    if len(key) < 32:
        raise typer.BadParameter("control_hmac_key must be at least 32 bytes (64 hex chars)")
    register_all()
    ControlServer(ctx, key).run(stop)


@control_app.command("call")
def control_call(
    action: str,
    body: str = typer.Argument("{}", help="JSON object payload for the control action"),
    actor: str = typer.Option("cli", "--actor", help="Signed actor identity"),
    timeout: float = typer.Option(15.0, "--timeout", help="Reply timeout in seconds"),
) -> None:
    """Send a signed request to the running Redis control channel and print its JSON reply."""
    from tlmc.control.client import ControlCallError, ControlClient

    ctx = build_context()
    raw_key = ctx.secrets.control_hmac_key.get_secret_value() if ctx.secrets and ctx.secrets.control_hmac_key else ""
    try:
        key = bytes.fromhex(raw_key.strip())
    except ValueError as exc:
        typer.echo("invalid control_hmac_key in SK/sk.json")
        raise typer.Exit(code=1) from exc
    if len(key) < 32:
        typer.echo("control_hmac_key must be at least 32 bytes (64 hex chars)")
        raise typer.Exit(code=1)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("body must be a JSON object")
    except (json.JSONDecodeError, ValueError) as exc:
        typer.echo(f"invalid JSON body: {exc}")
        raise typer.Exit(code=1) from exc
    client = ControlClient(ctx.redis_state.r, key)
    try:
        data = client.call(action, payload, actor=actor, timeout_s=timeout)
    except ControlCallError as exc:
        typer.echo(json.dumps({"error": exc.code, "detail": exc.detail, "status": exc.status}, indent=2))
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


@rework_app.command("unlock")
def rework_unlock(
    problem_id: str,
    limit: int | None = typer.Option(None, "--limit", help="Explicit new max_submissions limit for this problem"),
) -> None:
    """Unlock a resubmit_exhausted problem for further rework attempts."""
    from tlmc.rework.repo import unlock

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        try:
            new_limit = unlock(s, problem_id, new_limit=limit)
        except ValueError as exc:
            typer.echo(str(exc))
            raise typer.Exit(code=1) from exc
    typer.echo(f"problem {problem_id} unlocked (limit={new_limit})")


@rework_app.command("status")
def rework_status(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Summarize tracked PR rejections by status."""
    from sqlalchemy import func

    from tlmc.db.models import Rejection

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        counts = dict(s.execute(select(Rejection.status, func.count()).group_by(Rejection.status)).all())
    if as_json:
        typer.echo(json.dumps({"rejections": counts}, indent=2))
        return
    if not counts:
        typer.echo("no rejections recorded")
        return
    typer.echo("rejections: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


@run_app.command("account-manager")
def run_account_manager_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.account_manager import AccountManagerService, run_account_manager
    from tlmc.wiring import build_account_pool, build_keyring

    ctx, stop = _service_setup()
    svc = AccountManagerService(
        build_account_pool(ctx),
        load_settings,
        keyring_factory=lambda: build_keyring(ctx),
    )
    run_account_manager(svc, stop)


@run_app.command("archiver")
def run_archiver_cmd() -> None:
    from tlmc.archiver.service import archiver_tick, backfill
    from tlmc.services.loop import run_loop
    from tlmc.services.runtime import archive_roots

    ctx, stop = _service_setup()
    roots = archive_roots()
    backfill(ctx.engine, ctx.redis_state)
    run_loop(
        "archiver",
        lambda: archiver_tick(ctx.engine, ctx.redis_state, roots),
        lambda: 0,
        stop,
        heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("archiver"),
    )


account_app = typer.Typer(help="Manage multi-provider accounts, tokens, and quotas")
app.add_typer(account_app, name="account")


def _ensure_ctx_with_keyring():
    from tlmc.accounts.crypto import ensure_master_key
    from tlmc.config import repo_root
    from tlmc.wiring import build_account_pool

    ensure_master_key(repo_root() / "SK" / "sk.json")
    ctx = build_context()
    pool = build_account_pool(ctx)
    assert pool.keyring is not None
    return ctx, pool


@account_app.command("login")
def account_login(
    provider: str = typer.Argument(..., help="zcode | agy | codex | github"),
    name: str = typer.Option(..., "--name", help="Unique account slug (e.g. codex-plus-1)"),
    roles: str | None = typer.Option(None, "--roles", help="Comma-separated roles: triage,prover,reviewer,sync,submit"),
    priority: int = typer.Option(100, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens"),
    daily_requests: int | None = typer.Option(None, "--daily-requests"),
    api_key_stdin: bool = typer.Option(False, "--api-key-stdin", help="Read open API key or GitHub PAT from stdin"),
    zai_api_key_stdin: bool = typer.Option(False, "--zai-api-key-stdin", help="Read optional ZAI_API_KEY from stdin"),
    github_id: str | None = typer.Option(None, "--github-id"),
    fork_repo: str | None = typer.Option(None, "--fork-repo"),
    base_url: str | None = typer.Option(None, "--base-url", help="Base URL for open API providers"),
    region: str | None = typer.Option(None, "--region", help="Region for zai/minimax (global|cn)"),
    wire_api: str | None = typer.Option(None, "--wire-api", help="Wire format for openai_compat (chat_completions|responses)"),
    models: str | None = typer.Option(None, "--models", help="Optional comma-separated allowed model IDs"),
) -> None:
    """Interactively authenticate an account inside an isolated 0700 sandbox and store encrypted credentials."""
    import shutil
    import sys
    import uuid

    from tlmc.accounts.models import ALL_PROVIDERS, ALL_ROLES, BundleAccountEntry
    from tlmc.accounts.onboarding import (
        default_concurrency_for,
        default_roles_for,
        run_interactive_login_in_sandbox,
        upsert_account_entry,
    )
    from tlmc.agents.spec import normalize_legacy_account_provider
    from tlmc.paths import accounts_dir

    provider = normalize_legacy_account_provider(provider)
    if provider not in ALL_PROVIDERS:
        typer.echo(f"unsupported provider {provider!r}; choose from {ALL_PROVIDERS}")
        raise typer.Exit(code=1)
    role_list = (
        [r.strip() for r in roles.split(",") if r.strip()]
        if roles
        else default_roles_for(provider, has_fork=bool(fork_repo))
    )
    if any(r not in ALL_ROLES for r in role_list):
        typer.echo(f"invalid roles {role_list}; allowed: {ALL_ROLES}")
        raise typer.Exit(code=1)

    model_list = [m.strip() for m in models.split(",") if m.strip()] if models else None
    api_key = sys.stdin.readline().strip() if api_key_stdin else (
        typer.prompt("GitHub PAT", hide_input=True)
        if provider == "github"
        else (
            typer.prompt(f"{provider} API Key", hide_input=True)
            if provider in ("openai_compat", "anthropic_compat", "gemini_api")
            else None
        )
    )
    zai_key = sys.stdin.readline().strip() if zai_api_key_stdin else None
    ctx, pool = _ensure_ctx_with_keyring()
    eff_gh_id = github_id or (ctx.settings.github_id if provider == "github" else None)

    staging = accounts_dir() / ".staging" / uuid.uuid4().hex
    try:
        creds, meta = run_interactive_login_in_sandbox(
            provider,
            staging,
            api_key=api_key,
            zai_api_key=zai_key,
            github_id=eff_gh_id,
            fork_repo=fork_repo,
            region=region,
            base_url=base_url,
            wire_api=wire_api,
            models=model_list,
        )
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    entry = BundleAccountEntry(
        name=name, provider=provider, subject=None, roles=role_list, priority=priority,
        max_concurrent=max_concurrent or default_concurrency_for(provider),
        weekly_min=weekly_min, five_hour_min=five_hour_min, daily_token_limit=daily_tokens,
        weekly_token_limit=weekly_tokens, daily_request_limit=daily_requests,
        metadata_json=meta, credentials=creds,
    )
    rec = upsert_account_entry(ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(), entry, overwrite=True)
    readings = pool.get_quota_readings(rec, force=True) or []
    win_summary = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "quota=pending"
    typer.echo(f"saved account {rec.name} ({rec.provider}) subject={rec.subject or '-'} roles={rec.roles} {win_summary}")


@account_app.command("import-ambient")
def account_import_ambient(
    prefix: str = typer.Option("ambient", "--prefix"),
    overwrite: bool = typer.Option(True, "--overwrite/--no-overwrite"),
) -> None:
    """Import existing container logins (~/.zcode, ~/.gemini, ~/.codex, SK/sk.json) into tlmc.accounts."""
    from pathlib import Path

    from tlmc.accounts.onboarding import discover_ambient_entries, upsert_account_entry
    from tlmc.config import repo_root
    from tlmc.paths import accounts_dir

    ctx, pool = _ensure_ctx_with_keyring()
    home = Path.home()
    entries = discover_ambient_entries(
        home, repo_root() / "SK" / "sk.json", ctx.settings.github_id, ctx.settings.fork_repo, prefix=prefix,
    )
    if not entries:
        typer.echo("no ambient credentials discovered")
        return
    z_db = home / ".zcode" / "cli" / "db" / "db.sqlite"
    for entry in entries:
        rec = upsert_account_entry(
            ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(),
            entry, overwrite=overwrite, ambient_zcode_db=z_db if entry.provider == "zai" else None,
        )
        readings = pool.get_quota_readings(rec, force=True) or []
        win_summary = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "quota=pending"
        typer.echo(f"imported {rec.name} ({rec.provider}) roles={rec.roles} {win_summary}")


def _resolve_bundle_secret(ctx, use_master_key: bool, passphrase_stdin: bool) -> str:
    import os
    import sys

    if use_master_key:
        sec = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip() or (
            ctx.secrets.account_master_key.get_secret_value() if (ctx.secrets and ctx.secrets.account_master_key) else ""
        )
        if not sec:
            raise typer.BadParameter("no account_master_key available for --use-master-key")
        return sec
    if passphrase_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    return typer.prompt("Bundle passphrase", hide_input=True)


@account_app.command("export-bundle")
def account_export_bundle(
    path: str,
    accounts: str | None = typer.Option(None, "--accounts", help="Optional comma-separated account names"),
    use_master_key: bool = typer.Option(False, "--use-master-key"),
    passphrase_stdin: bool = typer.Option(False, "--passphrase-stdin"),
) -> None:
    """Export encrypted account bundle (tlmc-acct-bundle-v1) with mode 0600."""
    import json
    from pathlib import Path

    from tlmc.accounts.crypto import encrypt_bundle
    from tlmc.accounts.models import BundleAccountEntry
    from tlmc.accounts.sandbox import atomic_write_0600
    from tlmc.db.models import Account

    ctx, pool = _ensure_ctx_with_keyring()
    secret = _resolve_bundle_secret(ctx, use_master_key, passphrase_stdin)
    wanted = {x.strip() for x in accounts.split(",") if x.strip()} if accounts else None
    entries: list[BundleAccountEntry] = []
    with session_scope(ctx.engine) as s:
        for row in s.scalars(select(Account).order_by(Account.name)):
            if wanted and row.name not in wanted:
                continue
            creds = pool.keyring.decrypt_json(row.id, row.provider, row.encrypted_credentials)
            entries.append(BundleAccountEntry(
                name=row.name, provider=row.provider, subject=row.subject, roles=list(row.roles or []),
                priority=row.priority, max_concurrent=row.max_concurrent, weekly_min=row.weekly_min,
                five_hour_min=row.five_hour_min, daily_token_limit=row.daily_token_limit,
                weekly_token_limit=row.weekly_token_limit, daily_request_limit=row.daily_request_limit,
                metadata_json=dict(row.metadata_json or {}), credentials=creds,
            ))
    blob = encrypt_bundle(entries, secret)
    atomic_write_0600(Path(path), json.dumps(blob, indent=2) + "\n")
    typer.echo(f"exported {len(entries)} account(s) to {path}")


@account_app.command("import-bundle")
def account_import_bundle(
    path: str,
    overwrite: bool = typer.Option(False, "--overwrite"),
    use_master_key: bool = typer.Option(False, "--use-master-key"),
    passphrase_stdin: bool = typer.Option(False, "--passphrase-stdin"),
) -> None:
    """Decrypt and import an encrypted account bundle (tlmc-acct-bundle-v1)."""
    import json
    from pathlib import Path

    from tlmc.accounts.crypto import decrypt_bundle
    from tlmc.accounts.onboarding import upsert_account_entry
    from tlmc.paths import accounts_dir

    ctx, pool = _ensure_ctx_with_keyring()
    secret = _resolve_bundle_secret(ctx, use_master_key, passphrase_stdin)
    blob = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = decrypt_bundle(blob, secret)
    for entry in entries:
        rec = upsert_account_entry(
            ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(), entry, overwrite=overwrite,
        )
        typer.echo(f"imported {rec.name} ({rec.provider}) roles={rec.roles}")


@account_app.command("list")
def account_list(
    provider: str | None = typer.Option(None, "--provider"),
    role: str | None = typer.Option(None, "--role"),
) -> None:
    """List managed accounts with status, active leases, remote quota, and local token usage."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.wiring import build_account_pool

    ctx = build_context()
    pool = build_account_pool(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        rows = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]
    if not rows:
        typer.echo("no managed accounts (running in v1 single-account fallback mode)")
        return
    for a in rows:
        if provider and a.provider != provider:
            continue
        if role and role not in a.roles:
            continue
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        readings = pool.get_quota_readings(a) if (pool.keyring and a.status == "active") else []
        q_str = " ".join(f"{r.window}={r.remaining:.0%}" for r in (readings or [])) or "-"
        exp_str = f"{a.token_expires_at:%Y-%m-%d %H:%M}Z" if a.token_expires_at else "-"
        typer.echo(
            f"{a.name:18s} {a.provider:7s} {a.status:12s} prio={a.priority:<3d} "
            f"leases={active}/{a.max_concurrent} roles={','.join(a.roles)} "
            f"quota=[{q_str}] day_tok={d_tok} week_tok={w_tok} exp={exp_str}"
        )


@account_app.command("show")
def account_show(name: str) -> None:
    """Show non-secret metadata, limits, sandbox path, and recent events for one account."""
    from tlmc.db.models import Account
    from tlmc.paths import accounts_dir

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        sbx = "-" if a.provider == "github" else str(accounts_dir() / a.provider / str(a.id) / "home")
        typer.echo(
            f"name: {a.name}\nid: {a.id}\nprovider: {a.provider}\nsubject: {a.subject or '-'}\n"
            f"status: {a.status} ({a.status_reason or '-'})\ncooldown_until: {a.cooldown_until}\n"
            f"roles: {a.roles}\npriority: {a.priority}\nmax_concurrent: {a.max_concurrent}\n"
            f"weekly_min: {a.weekly_min}  five_hour_min: {a.five_hour_min}\n"
            f"daily_token_limit: {a.daily_token_limit}  weekly_token_limit: {a.weekly_token_limit}  "
            f"daily_request_limit: {a.daily_request_limit}\n"
            f"credentials_version: {a.credentials_version}  sha256: {a.credentials_sha256[:16]}...\n"
            f"token_expires_at: {a.token_expires_at}  last_refreshed_at: {a.last_refreshed_at}\n"
            f"last_quota_at: {a.last_quota_at}  last_used_at: {a.last_used_at}\n"
            f"sandbox: {sbx}\nmetadata: {a.metadata_json}"
        )


@account_app.command("refresh")
def account_refresh(
    name: str | None = typer.Argument(None),
    all_accounts: bool = typer.Option(False, "--all"),
) -> None:
    """Force token refresh and remote quota probe for one or all accounts."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow

    if not name and not all_accounts:
        typer.echo("specify an account <name> or --all")
        raise typer.Exit(code=1)
    ctx, pool = _ensure_ctx_with_keyring()
    now = utcnow()
    with session_scope(ctx.engine) as s:
        stmt = select(Account) if all_accounts else select(Account).where(Account.name == name)
        recs = [row_to_record(r) for r in s.scalars(stmt)]
    if not recs:
        typer.echo("no matching accounts")
        raise typer.Exit(code=1)
    for rec in recs:
        adapter = pool.adapters[rec.provider]
        home = None
        if rec.provider != "github" and pool.sandboxes is not None:
            home, creds, promoted = pool.sandboxes.prepare(rec, adapter)
            if promoted is not None:
                rec = pool._persist_rotated_creds(rec.id, rec.provider, promoted)
                creds = promoted
        else:
            creds = pool.keyring.decrypt_json(rec.id, rec.provider, rec.encrypted_credentials)
        out = adapter.refresh_if_needed(rec, home, creds, now=now, force=True)
        if out.refreshed:
            rec = pool._persist_rotated_creds(rec.id, rec.provider, out.credentials)
        with session_scope(ctx.engine) as s:
            row = s.get(Account, rec.id)
            row.last_refreshed_at = now
            if out.token_expires_at is not None:
                row.token_expires_at = out.token_expires_at
        readings = pool.get_quota_readings(rec, force=True) or []
        q_str = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "unavailable"
        typer.echo(f"{rec.name}: refreshed={out.refreshed} {q_str}")


@account_app.command("enable")
def account_enable(name: str) -> None:
    """Re-enable a disabled/cooldown/needs_reauth account."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            raise typer.Exit(code=1)
        a.status, a.status_reason, a.cooldown_until, a.consecutive_rate_limits = "active", None, None, 0
    typer.echo(f"enabled {name}")


@account_app.command("disable")
def account_disable(name: str, reason: str = typer.Option("manual disable", "--reason")) -> None:
    """Disable an account so no new leases are issued to it."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            raise typer.Exit(code=1)
        a.status, a.status_reason = "disabled", reason
    typer.echo(f"disabled {name}")


@account_app.command("set-limits")
def account_set_limits(
    name: str,
    roles: str | None = typer.Option(None, "--roles"),
    priority: int | None = typer.Option(None, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min", help="Pass -1 to clear"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min", help="Pass -1 to clear"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens", help="Pass -1 to clear"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens", help="Pass -1 to clear"),
    daily_requests: int | None = typer.Option(None, "--daily-requests", help="Pass -1 to clear"),
    models: str | None = typer.Option(None, "--models", help="Comma-separated allowed models (empty string clears)"),
) -> None:
    """Update per-account roles, priority, concurrency cap, reserve floors, model allowlist, or local token budgets."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        if roles is not None:
            a.roles = [r.strip() for r in roles.split(",") if r.strip()]
        if priority is not None:
            a.priority = priority
        if max_concurrent is not None:
            a.max_concurrent = max_concurrent
        if weekly_min is not None:
            a.weekly_min = None if weekly_min < 0 else weekly_min
        if five_hour_min is not None:
            a.five_hour_min = None if five_hour_min < 0 else five_hour_min
        if daily_tokens is not None:
            a.daily_token_limit = None if daily_tokens < 0 else daily_tokens
        if weekly_tokens is not None:
            a.weekly_token_limit = None if weekly_tokens < 0 else weekly_tokens
        if daily_requests is not None:
            a.daily_request_limit = None if daily_requests < 0 else daily_requests
        if models is not None:
            meta = dict(a.metadata_json or {})
            parsed = [m.strip() for m in models.split(",") if m.strip()]
            if parsed:
                meta["models"] = list(dict.fromkeys(parsed))
            else:
                meta.pop("models", None)
            a.metadata_json = meta
    typer.echo(f"updated limits on {name}")


@account_app.command("remove")
def account_remove(
    name: str,
    purge_sandbox: bool = typer.Option(False, "--purge-sandbox"),
    force: bool = typer.Option(False, "--force"),
) -> None:
    """Remove an account from PostgreSQL (and optionally purge its 0700 sandbox)."""
    import shutil

    from tlmc.db.models import Account, AgentRun, QuotaSnapshot, Round, Submission
    from tlmc.paths import accounts_dir

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        pinned = s.scalar(select(func.count()).select_from(Task).where(
            Task.prover_account_id == a.id, Task.finished_at.is_(None)
        ))
        if pinned and not force:
            typer.echo(f"refusing to remove {name}: {pinned} unfinished task(s) are pinned to it (use --force or tlmc task rebind-account)")
            raise typer.Exit(code=1)
        for model, attr in ((Task, "prover_account_id"), (Round, "reviewer_account_id"),
                            (AgentRun, "account_id"), (QuotaSnapshot, "account_id"), (Submission, "account_id")):
            for row in s.scalars(select(model).where(getattr(model, attr) == a.id)):
                setattr(row, attr, None)
        aid, prov = a.id, a.provider
        s.delete(a)
    if purge_sandbox and prov != "github":
        shutil.rmtree(accounts_dir() / prov / str(aid), ignore_errors=True)
    typer.echo(f"removed account {name}")


@task_app.command("rebind-account")
def task_rebind_account(
    task_id: str,
    account: str | None = typer.Option(None, "--account", help="Target prover account name"),
    auto: bool = typer.Option(False, "--auto", help="Unpin so next resume picks any healthy prover account"),
) -> None:
    """Rebind a task to a different prover account (clears CLI session ID, preserves workspace files)."""
    import uuid

    from tlmc.task_ops import rebind_task_account

    if bool(account) == bool(auto):
        typer.echo("specify exactly one of --account <name> or --auto")
        raise typer.Exit(code=1)
    c = build_context()
    try:
        rebind_task_account(c, uuid.UUID(task_id), account=account, auto=auto)
    except (LookupError, ValueError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    typer.echo(f"task {task_id} rebound to {account or 'auto'}")


@task_app.command("sync-policy")
def task_sync_policy() -> None:
    """Clear pinned prover bindings on all unfinished, non-running tasks so they use the current model policy."""
    from tlmc.task_ops import sync_tasks_policy

    c = build_context()
    out = sync_tasks_policy(c)
    typer.echo(
        f"synced={out['synced']} already_auto={out['already_auto']} skipped_running={out['skipped_running']}"
    )


if __name__ == "__main__":
    app()
