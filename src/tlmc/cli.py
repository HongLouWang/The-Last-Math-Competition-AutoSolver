"""`tlmc` command line interface."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import typer
from sqlalchemy import delete, func, select

from tlmc.context import build_context
from tlmc.db.models import (
    Account,
    AgentProfile,
    AgentRun,
    GitHubAccount,
    Problem,
    ProfileAccount,
    Provider,
    ProviderModel,
    QuotaSnapshot,
    RoleRoute,
    RoleRouteStep,
    Round,
    Submission,
    Task,
)
from tlmc.db.repo import reset_problem
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.states import Pause

app = typer.Typer(no_args_is_help=True, help="TLMC AutoSolver")
db_app = typer.Typer(help="Database commands")
problem_app = typer.Typer(help="Problem commands")
task_app = typer.Typer(help="Task commands")
rework_app = typer.Typer(help="PR rework commands")
control_app = typer.Typer(help="Redis control channel tools")
ctx_app = typer.Typer(help="Read-only queries over archived agent context")
run_app = typer.Typer(help="Long-running services (supervisord entry points)")
provider_app = typer.Typer(help="Manage AI providers, model catalogs, and 6-rate pricing")
account_app = typer.Typer(help="Manage inference accounts, credentials, and quotas")
profile_app = typer.Typer(help="Manage reusable Coding Agent + Provider + Model profiles")
role_app = typer.Typer(help="Manage role routing chains (triage, prover, reviewer, rework)")
github_app = typer.Typer(help="Manage dedicated GitHub accounts for sync and PR submission")
routing_app = typer.Typer(help="Export and import unified routing topologies")

app.add_typer(db_app, name="db")
app.add_typer(problem_app, name="problem")
app.add_typer(task_app, name="task")
app.add_typer(rework_app, name="rework")
app.add_typer(control_app, name="control")
app.add_typer(ctx_app, name="ctx")
app.add_typer(run_app, name="run")
app.add_typer(provider_app, name="provider")
app.add_typer(account_app, name="account")
app.add_typer(profile_app, name="profile")
app.add_typer(role_app, name="role")
app.add_typer(github_app, name="github")
app.add_typer(routing_app, name="routing")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _echo_json(payload: Any) -> None:
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _ensure_ctx_with_keyring():
    from tlmc.accounts.crypto import ensure_master_key
    from tlmc.config import secrets_path
    from tlmc.wiring import build_account_pool, build_github_pool, build_routing_cache

    ensure_master_key(secrets_path())
    ctx = build_context()
    cache = build_routing_cache(ctx)
    pool = build_account_pool(ctx)
    gh_pool = build_github_pool(ctx)
    return ctx, pool, gh_pool, cache


def _routing_repo(ctx):
    from tlmc.routing.repo import RoutingRepository
    from tlmc.wiring import build_routing_cache

    cache = build_routing_cache(ctx)
    return RoutingRepository(ctx.engine, cache), cache


def _parse_headers(raw_headers: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw_headers or []:
        if "=" not in item:
            raise typer.BadParameter(f"invalid --header {item!r}; expected KEY=VALUE")
        k, v = item.split("=", 1)
        k = k.strip()
        if not k:
            raise typer.BadParameter(f"empty header name in {item!r}")
        out[k] = v.strip()
    return out


def _serialize_model(m: ProviderModel) -> dict[str, Any]:
    return {
        "provider_id": m.provider_id,
        "model_id": m.model_id,
        "display_name": m.display_name,
        "input_per_1m_usd": m.input_per_1m_usd,
        "output_per_1m_usd": m.output_per_1m_usd,
        "cache_hit_per_1m_usd": m.cache_hit_per_1m_usd,
        "cache_miss_per_1m_usd": m.cache_miss_per_1m_usd,
        "cache_write_30m_per_1m_usd": m.cache_write_30m_per_1m_usd,
        "cache_write_12h_per_1m_usd": m.cache_write_12h_per_1m_usd,
        "source": m.source,
    }


def _serialize_provider(session, p: Provider) -> dict[str, Any]:
    models = list(
        session.scalars(
            select(ProviderModel)
            .where(ProviderModel.provider_id == p.id)
            .order_by(ProviderModel.model_id)
        )
    )
    accts_count = int(
        session.scalar(select(func.count()).select_from(Account).where(Account.provider_id == p.id)) or 0
    )
    profs_count = int(
        session.scalar(select(func.count()).select_from(AgentProfile).where(AgentProfile.provider_id == p.id)) or 0
    )
    return {
        "id": p.id,
        "display_name": p.display_name,
        "kind": p.kind,
        "is_builtin": bool(p.is_builtin),
        "protocol": p.protocol,
        "base_url": p.base_url,
        "custom_headers": dict(p.custom_headers or {}),
        "enabled": bool(p.enabled),
        "accounts_count": accts_count,
        "profiles_count": profs_count,
        "models": [_serialize_model(m) for m in models],
    }


def _serialize_account(a: Account, *, provider_kind: str | None = None) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "name": a.name,
        "provider_id": a.provider_id,
        "provider_kind": provider_kind,
        "auth_method": a.auth_method,
        "region": a.region,
        "subject": a.subject,
        "priority": a.priority,
        "status": a.status,
        "status_reason": a.status_reason,
        "cooldown_until": _iso(a.cooldown_until),
        "max_concurrent": a.max_concurrent,
        "weekly_min": a.weekly_min,
        "five_hour_min": a.five_hour_min,
        "daily_token_limit": a.daily_token_limit,
        "weekly_token_limit": a.weekly_token_limit,
        "daily_budget_usd": a.daily_budget_usd,
        "weekly_budget_usd": a.weekly_budget_usd,
        "daily_request_limit": a.daily_request_limit,
        "credentials_version": a.credentials_version,
        "token_expires_at": _iso(a.token_expires_at),
        "last_refreshed_at": _iso(a.last_refreshed_at),
        "last_quota_at": _iso(a.last_quota_at),
        "last_used_at": _iso(a.last_used_at),
    }


def _serialize_profile(session, prof: AgentProfile) -> dict[str, Any]:
    prov = session.get(Provider, prof.provider_id)
    allowed = list(
        session.scalars(
            select(Account.name)
            .join(ProfileAccount, ProfileAccount.account_id == Account.id)
            .where(ProfileAccount.profile_name == prof.name)
            .order_by(Account.name)
        )
    )
    roles = list(
        session.scalars(
            select(RoleRouteStep.role)
            .where(RoleRouteStep.profile_name == prof.name)
            .distinct()
            .order_by(RoleRouteStep.role)
        )
    )
    return {
        "name": prof.name,
        "coding_agent": prof.coding_agent,
        "provider_id": prof.provider_id,
        "provider_kind": prov.kind if prov is not None else None,
        "model_id": prof.model_id,
        "thinking_effort": prof.thinking_effort,
        "description": prof.description,
        "allowed_accounts": allowed,
        "referenced_by_roles": roles,
    }


def _serialize_role(session, r: RoleRoute) -> dict[str, Any]:
    steps = list(
        session.scalars(
            select(RoleRouteStep.profile_name)
            .where(RoleRouteStep.role == r.role)
            .order_by(RoleRouteStep.step_idx)
        )
    )
    return {
        "role": r.role,
        "enabled": bool(r.enabled),
        "follow_role": r.follow_role,
        "steps": steps,
        "selection_policy": r.selection_policy,
        "weekly_min": float(r.weekly_min),
        "five_hour_min": float(r.five_hour_min),
        "timeout_hours": float(r.timeout_hours),
        "extra_options": dict(r.extra_options or {}),
    }


def _serialize_github_account(g: GitHubAccount) -> dict[str, Any]:
    return {
        "id": str(g.id),
        "name": g.name,
        "github_id": g.github_id,
        "fork_repo": g.fork_repo,
        "can_sync": bool(g.can_sync),
        "can_submit": bool(g.can_submit),
        "priority": g.priority,
        "max_concurrent": g.max_concurrent,
        "min_remaining_ratio": float(g.min_remaining_ratio),
        "status": g.status,
        "status_reason": g.status_reason,
        "cooldown_until": _iso(g.cooldown_until),
        "rate_limit_remaining": g.rate_limit_remaining,
        "rate_limit_limit": g.rate_limit_limit,
        "rate_limit_reset_at": _iso(g.rate_limit_reset_at),
        "last_checked_at": _iso(g.last_checked_at),
        "last_used_at": _iso(g.last_used_at),
    }


# ---------------------------------------------------------------------------
# Bootstrap, diagnostics, demo, DB
# ---------------------------------------------------------------------------


@app.command("init")
def init_cmd(
    github_id: str | None = typer.Option(None, "--github-id", help="(Deprecated) Use `tlmc github add` after init"),
    fork_repo: str | None = typer.Option(None, "--fork-repo", help="(Deprecated) Use `tlmc github add` after init"),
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
    if github_id or fork_repo:
        typer.echo(
            "note: GitHub accounts are now managed in PostgreSQL; run "
            "`tlmc db upgrade` followed by `tlmc github add <name> --github-id <user> --fork <owner/repo> --token-stdin`."
        )
    typer.echo(
        "next steps: edit config.json & SK/sk.json, then run `tlmc doctor`, `tlmc db upgrade`, and `tlmc demo`"
    )


@app.command("doctor")
def doctor_cmd(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
    offline: bool = typer.Option(False, "--offline", help="Skip network checks such as `gh auth status`"),
    require_toolchain: bool = typer.Option(
        False, "--require-toolchain", help="Treat missing Lean 4 or LaTeX binaries as failures"
    ),
) -> None:
    """Check Python, config, secrets, PostgreSQL, Redis, Lean, LaTeX, and agent CLIs."""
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
    """Apply Alembic migrations, seed built-in routing providers/defaults, and migrate legacy config.json if needed."""
    from alembic import command
    from alembic.config import Config

    from tlmc.config import load_secrets, repo_root, settings_path
    from tlmc.db.session import make_engine
    from tlmc.routing.legacy_migrator import migrate_legacy_config_if_needed
    from tlmc.routing.presets import seed_builtin_routing

    command.upgrade(Config(str(repo_root() / "alembic.ini")), "head")
    secrets = load_secrets()
    eng = make_engine(secrets.pg_url.get_secret_value())
    try:
        with session_scope(eng) as s:
            seed_builtin_routing(s)
        migrated = migrate_legacy_config_if_needed(eng, settings_path())
    finally:
        eng.dispose()
    msg = "database upgraded and built-in routing seeded"
    if migrated:
        msg += " (migrated legacy config.json -> PostgreSQL)"
    typer.echo(msg)


# ---------------------------------------------------------------------------
# Sync, status, pause, quota, problems, tasks, ctx, submit, triage, services
# ---------------------------------------------------------------------------


@app.command("sync")
def sync() -> None:
    """Sync the upstream problem set into PostgreSQL."""
    from tlmc.sync.run import run_sync
    from tlmc.wiring import build_github_pool

    c = build_context()
    res = run_sync(c.engine, c.settings, c.mirror, c.gh, github_pool=build_github_pool(c))
    typer.echo(
        f"upstream {res.upstream_sha[:12]}: new={res.counts.new} newly_solved={res.counts.newly_solved} "
        f"statement_changed={res.counts.statement_changed} foreign_pr={res.counts.foreign_pr}"
    )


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
            .where(Task.finished_at.is_(None))
            .order_by(Task.created_at)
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


def _parse_cli_dt(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise typer.BadParameter(f"not an ISO-8601 datetime: {raw!r}") from exc


@app.command("stats")
def stats_cmd(
    range_: str = typer.Option("all", "--range", help="all | 24h | 7d | 30d (ignored when --since is set)"),
    since: str | None = typer.Option(None, "--since", help="ISO-8601 start; implies a custom range"),
    until: str | None = typer.Option(None, "--until", help="ISO-8601 end (exclusive) for a custom range"),
    tz: str = typer.Option("UTC", "--tz", help="IANA time zone for daily buckets"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show problem outcome and AI usage statistics."""
    from tlmc.stats import StatsParamError, StatsParams, compute_stats
    from tlmc.stats_render import render_stats

    params = StatsParams(
        range="custom" if since else range_,
        since=_parse_cli_dt(since),
        until=_parse_cli_dt(until),
        tz=tz,
    )
    c = build_context()
    try:
        with session_scope(c.engine) as s:
            payload = compute_stats(s, params)
    except StatsParamError as exc:
        typer.echo(f"error: {exc.code}: {exc.detail}", err=True)
        raise typer.Exit(2) from exc
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    render_stats(payload)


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
        typer.echo(
            f"id: {p.id}\nupstream: {p.upstream_status}\nlocal: {p.local_status}\n"
            f"unprovable: {p.unprovable_category or '-'}\nreport: {p.unprovable_report_path or '-'}\n"
            f"triage_score: {p.triage_score}\nforeign_open_prs: {p.foreign_open_prs}\n\n{p.statement_md}"
        )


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
def quota(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
    force_probe: bool = typer.Option(False, "--force", help="Force remote quota probes instead of cached values"),
) -> None:
    """Show inference account quotas, local token/USD usage, role capacity, and GitHub pool status."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.wiring import build_account_pool, build_github_pool

    ctx = build_context()
    pool = build_account_pool(ctx)
    gh_pool = build_github_pool(ctx)
    now = utcnow()

    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]

    acct_rows: list[dict[str, Any]] = []
    for a in recs:
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        d_usd, w_usd = pool.hydrate_cost_usd(a.id, now)
        readings = (
            pool.get_quota_readings(a, force=force_probe)
            if (pool.keyring is not None and a.status == "active")
            else []
        )
        acct_rows.append(
            {
                "name": a.name,
                "provider_id": a.provider_id,
                "auth_method": a.auth_method,
                "status": a.status,
                "active_leases": active,
                "max_concurrent": a.max_concurrent,
                "day_tokens": d_tok,
                "daily_token_limit": a.daily_token_limit,
                "week_tokens": w_tok,
                "weekly_token_limit": a.weekly_token_limit,
                "day_cost_usd": round(d_usd, 4),
                "daily_budget_usd": a.daily_budget_usd,
                "week_cost_usd": round(w_usd, 4),
                "weekly_budget_usd": a.weekly_budget_usd,
                "readings": [
                    {
                        "window": r.window,
                        "remaining": r.remaining,
                        "reset_at": _iso(r.reset_at),
                    }
                    for r in (readings or [])
                ],
            }
        )

    role_slots: dict[str, int] = {}
    for role in ("triage", "prover", "reviewer", "rework"):
        try:
            role_slots[role] = pool.available_slots(role)
        except Exception:  # noqa: BLE001
            role_slots[role] = 0

    gh_accounts = gh_pool.list_accounts()
    gh_summary = {
        "total": len(gh_accounts),
        "sync_ready": sum(1 for g in gh_accounts if g.can_sync and g.status == "active"),
        "submit_ready": sum(1 for g in gh_accounts if g.can_submit and g.fork_repo and g.status == "active"),
    }

    if as_json:
        _echo_json({"accounts": acct_rows, "role_slots": role_slots, "github": gh_summary})
        return

    if not acct_rows:
        typer.echo("no inference accounts configured (use `tlmc account login` or `tlmc account add`)")
    for row in acct_rows:
        windows = ", ".join(
            f"{r['window']}={r['remaining']:.0%}" + (f" (reset {r['reset_at']})" if r["reset_at"] else "")
            for r in row["readings"]
        ) or "-"
        typer.echo(
            f"[{row['provider_id']}] {row['name']} ({row['auth_method']}) status={row['status']} "
            f"leases={row['active_leases']}/{row['max_concurrent']} {windows} "
            f"day_tok={row['day_tokens']}/{row['daily_token_limit'] or 'inf'} "
            f"day_usd=${row['day_cost_usd']:.4f}/{row['daily_budget_usd'] or 'inf'}"
        )
    typer.echo(
        "role healthy slots: "
        + " ".join(f"{r}={role_slots[r]}" for r in ("triage", "prover", "reviewer", "rework"))
        + f" | github sync={gh_summary['sync_ready']} submit={gh_summary['submit_ready']}"
    )


@app.command("worker", hidden=True)
def worker(task_id: str) -> None:
    """Run the worker for one task (spawned by the scheduler/resumer)."""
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
    from tlmc.db.models import Event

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
            aff_acct = getattr(t, "affinity_account_id", None)
            pin_acct = getattr(t, "pinned_account_id", None)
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
                "zcode_session_id": getattr(t, "zcode_session_id", None),
                "prover_provider": getattr(t, "prover_provider", None),
                "prover_model": getattr(t, "prover_model", None),
                "prover_session_id": getattr(t, "prover_session_id", None),
                "affinity_profile_name": getattr(t, "affinity_profile_name", None),
                "affinity_account_id": str(aff_acct) if aff_acct is not None else None,
                "pinned_profile_name": getattr(t, "pinned_profile_name", None),
                "pinned_account_id": str(pin_acct) if pin_acct is not None else None,
                "last_prover_provider_id": getattr(t, "last_prover_provider_id", None),
                "last_prover_model_id": getattr(t, "last_prover_model_id", None),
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
        typer.echo(
            f"task {t.id}\nproblem {t.problem_id}\nstate {t.state} (resume {t.resume_stage})\n"
            f"round {t.round}\noutcome {t.outcome}\n"
            f"affinity profile={getattr(t, 'affinity_profile_name', None)} account={getattr(t, 'affinity_account_id', None)}\n"
            f"pinned profile={getattr(t, 'pinned_profile_name', None)} account={getattr(t, 'pinned_account_id', None)}\n"
            f"workspace {t.workspace_path}\npause {t.pause_reason} until {t.resume_after}"
        )
        for r in rounds:
            typer.echo(
                f"  round {r.n}: {r.status} check_ok={(r.check_result or {}).get('ok')} "
                f"review={r.review_report_path}"
            )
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


@task_app.command("pin")
def task_pin(
    task_id: str,
    profile: str = typer.Option(..., "--profile", help="Target AgentProfile name"),
    account: str | None = typer.Option(None, "--account", help="Optional target Account name"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Pin an unfinished, non-running task to a specific profile (and optional account) for debugging."""
    from tlmc.task_ops import TaskRunningError, pin_task

    c = build_context()
    try:
        res = pin_task(c, uuid.UUID(task_id), profile, account)
    except (LookupError, ValueError, TaskRunningError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json(res)
        return
    typer.echo(
        f"pinned task {res['task_id']} to profile={res['pinned_profile_name']}"
        + (f" account={res['pinned_account_name']}" if res["pinned_account_name"] else "")
    )


@task_app.command("unpin")
def task_unpin(
    task_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Clear operator debug pin on an unfinished, non-running task."""
    from tlmc.task_ops import TaskRunningError, unpin_task

    c = build_context()
    try:
        res = unpin_task(c, uuid.UUID(task_id))
    except (LookupError, ValueError, TaskRunningError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json(res)
        return
    typer.echo(f"unpinned task {res['task_id']}")


@ctx_app.command("search")
def ctx_search(
    query: str,
    problem: str | None = typer.Option(None, "--problem", help="11-digit problem id"),
    task: str | None = typer.Option(None, "--task", help="task uuid"),
    agent: str | None = typer.Option(None, "--agent", help="coding agent name"),
    kind: str | None = typer.Option(None, "--kind", help="thinking | text | tool_call | tool_result"),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Full-text search over all archived agent steps."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        hits = ctx.search(s, query, problem=problem, task=task, agent=agent, kind=kind, limit=limit)
    for h in hits:
        typer.echo(
            f"run {h.run_id} step {h.step_idx} [{h.kind}] {h.agent}/{h.role} problem {h.problem_id} "
            f"task {h.task_id} round {h.round_n}\n    {h.snippet}"
        )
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
    if getattr(run, "cache_write_30m_tokens", None) or getattr(run, "cache_write_12h_tokens", None):
        tok_parts.append(
            f"cache_write={run.cache_write_30m_tokens or 0}w30m/{run.cache_write_12h_tokens or 0}w12h"
        )
    if getattr(run, "cost_usd", None) is not None:
        tok_parts.append(f"cost=${run.cost_usd:.4f}")
    tok_suffix = (" " + " ".join(tok_parts)) if tok_parts else ""
    typer.echo(
        f"run {run.id} {run.role}/{run.agent} session {run.session_id} task {run.task_id} "
        f"round {run.round_n} archive {run.archive_path}{tok_suffix}"
    )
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
    from tlmc.wiring import build_account_pool, runner_for_lease

    c = build_context()
    owner = f"triage:{os.getpid()}"
    if not c.redis_state.acquire_lock("triage", owner, 5 * 3600):
        typer.echo("another triage batch is running")
        return
    try:
        s = load_settings()
        pool = build_account_pool(c)
        n = run_triage_batch(
            c.engine,
            s,
            c.redis_state,
            var_dir() / "triage",
            account_pool=pool,
            runner_factory=lambda lease, **kw: runner_for_lease(load_settings(), lease, **kw),
        )
        typer.echo(f"triaged {n} problems")
    finally:
        c.redis_state.release_lock("triage", owner)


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
    from tlmc.wiring import build_github_pool

    ctx, stop = _service_setup()
    gh_pool = build_github_pool(ctx)
    run_loop(
        "pr-tracker",
        lambda: poll_once(ctx.engine, ctx.gh, load_settings().upstream_repo, github_pool=gh_pool),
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


# ---------------------------------------------------------------------------
# tlmc provider ...
# ---------------------------------------------------------------------------


@provider_app.command("list")
def provider_list(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List built-in subscription and custom metered API providers."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        rows = list(s.scalars(select(Provider).order_by(Provider.is_builtin.desc(), Provider.id)))
        items = [_serialize_provider(s, p) for p in rows]
    if as_json:
        _echo_json({"items": items})
        return
    for p in items:
        typer.echo(
            f"{p['id']:20s} {p['kind']:12s} {p['protocol']:18s} "
            f"enabled={p['enabled']} models={len(p['models'])} accounts={p['accounts_count']} "
            f"base_url={p['base_url'] or '-'}"
        )


@provider_app.command("show")
def provider_show(
    provider_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show details and models for one provider."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        p = s.get(Provider, provider_id)
        if p is None:
            typer.echo(f"provider {provider_id!r} not found")
            raise typer.Exit(code=1)
        data = _serialize_provider(s, p)
    if as_json:
        _echo_json({"provider": data})
        return
    typer.echo(
        f"id: {data['id']}\ndisplay_name: {data['display_name']}\nkind: {data['kind']}\n"
        f"protocol: {data['protocol']}\nbase_url: {data['base_url'] or '-'}\n"
        f"enabled: {data['enabled']}\ncustom_headers: {data['custom_headers']}\n"
        f"accounts: {data['accounts_count']}  profiles: {data['profiles_count']}"
    )
    for m in data["models"]:
        typer.echo(
            f"  model {m['model_id']} in={m['input_per_1m_usd']} out={m['output_per_1m_usd']} "
            f"hit={m['cache_hit_per_1m_usd']} miss={m['cache_miss_per_1m_usd']} "
            f"w30m={m['cache_write_30m_per_1m_usd']} w12h={m['cache_write_12h_per_1m_usd']}"
        )


@provider_app.command("add")
def provider_add(
    provider_id: str | None = typer.Argument(None, help="Provider slug (defaults to --preset id when omitted)"),
    preset: str | None = typer.Option(None, "--preset", help="Preset name (e.g. deepseek, openrouter, openai)"),
    display_name: str | None = typer.Option(None, "--display-name"),
    protocol: str | None = typer.Option(None, "--protocol", help="openai_chat | openai_responses | anthropic_messages | gemini"),
    base_url: str | None = typer.Option(None, "--base-url"),
    header: list[str] | None = typer.Option(None, "--header", help="Custom header KEY=VALUE (repeatable)"),
    enabled: bool = typer.Option(True, "--enabled/--disabled"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Create a custom metered API provider (optionally seeded from a built-in preset)."""
    from tlmc.routing.presets import METERED_PROVIDER_PRESETS
    from tlmc.routing.repo import RoutingValidationError

    preset_obj: dict[str, Any] | None = None
    if preset is not None:
        presets_by_id = {p["id"]: p for p in METERED_PROVIDER_PRESETS}
        preset_obj = presets_by_id.get(preset.strip())
        if preset_obj is None:
            typer.echo(f"unknown preset {preset!r}; choose from {sorted(presets_by_id)}")
            raise typer.Exit(code=1)

    pid = (provider_id or (preset_obj["id"] if preset_obj else "")).strip()
    if not pid:
        typer.echo("specify <id> or --preset <preset_id>")
        raise typer.Exit(code=1)

    eff_display = display_name or (preset_obj["display_name"] if preset_obj else pid)
    eff_protocol = protocol or (preset_obj["protocol"] if preset_obj else "")
    eff_base_url = base_url if base_url is not None else (preset_obj["base_url"] if preset_obj else None)
    eff_headers = dict(preset_obj.get("custom_headers") or {}) if preset_obj else {}
    eff_headers.update(_parse_headers(header))

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    try:
        repo.create_provider(
            pid,
            eff_display,
            eff_protocol,
            eff_base_url,
            custom_headers=eff_headers,
            enabled=enabled,
            actor="cli",
        )
        if preset_obj:
            for mdata in preset_obj.get("models") or ():
                repo.upsert_model(
                    pid,
                    mdata["model_id"],
                    display_name=mdata.get("display_name"),
                    input_per_1m_usd=mdata.get("input_per_1m_usd"),
                    output_per_1m_usd=mdata.get("output_per_1m_usd"),
                    cache_hit_per_1m_usd=mdata.get("cache_hit_per_1m_usd"),
                    cache_miss_per_1m_usd=mdata.get("cache_miss_per_1m_usd"),
                    cache_write_30m_per_1m_usd=mdata.get("cache_write_30m_per_1m_usd"),
                    cache_write_12h_per_1m_usd=mdata.get("cache_write_12h_per_1m_usd"),
                    source="preset",
                    actor="cli",
                )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        p = s.get(Provider, pid)
        assert p is not None
        data = _serialize_provider(s, p)
    if as_json:
        _echo_json({"provider": data})
        return
    typer.echo(f"created provider {data['id']} ({data['protocol']}) with {len(data['models'])} model(s)")


@provider_app.command("edit")
def provider_edit(
    provider_id: str,
    display_name: str | None = typer.Option(None, "--display-name"),
    protocol: str | None = typer.Option(None, "--protocol"),
    base_url: str | None = typer.Option(None, "--base-url"),
    header: list[str] | None = typer.Option(None, "--header", help="Replace custom headers with KEY=VALUE pairs"),
    clear_headers: bool = typer.Option(False, "--clear-headers"),
    enabled: bool | None = typer.Option(None, "--enabled/--disabled"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Update a provider's display name, protocol, base URL, custom headers, or enabled flag."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    kwargs: dict[str, Any] = {"actor": "cli"}
    if display_name is not None:
        kwargs["display_name"] = display_name
    if protocol is not None:
        kwargs["protocol"] = protocol
    if base_url is not None:
        kwargs["base_url"] = base_url
    if clear_headers:
        kwargs["custom_headers"] = {}
    elif header is not None:
        kwargs["custom_headers"] = _parse_headers(header)
    if enabled is not None:
        kwargs["enabled"] = enabled

    try:
        repo.update_provider(provider_id, **kwargs)
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        p = s.get(Provider, provider_id)
        assert p is not None
        data = _serialize_provider(s, p)
    if as_json:
        _echo_json({"provider": data})
        return
    typer.echo(f"updated provider {data['id']}")


@provider_app.command("remove")
def provider_remove(
    provider_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Delete an unreferenced custom metered API provider."""
    from tlmc.routing.repo import InUseError, RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    try:
        repo.delete_provider(provider_id, actor="cli")
    except (InUseError, RoutingValidationError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json({"removed": provider_id})
        return
    typer.echo(f"removed provider {provider_id}")


@provider_app.command("models")
def provider_models(
    provider_id: str,
    discover: bool = typer.Option(False, "--discover", help="Probe upstream /models endpoint"),
    account: str | None = typer.Option(None, "--account", help="Use API key from this managed account"),
    api_key: str | None = typer.Option(None, "--api-key", help="Explicit API key for --discover"),
    save: bool = typer.Option(True, "--save/--no-save", help="Persist discovered models into provider_models"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List models registered under a provider, or discover them from upstream /models."""
    from tlmc.accounts.connection_test import discover_provider_models
    from tlmc.wiring import build_keyring

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        p = s.get(Provider, provider_id)
        if p is None:
            typer.echo(f"provider {provider_id!r} not found")
            raise typer.Exit(code=1)
        p_protocol, p_base_url, p_headers = p.protocol, p.base_url, dict(p.custom_headers or {})

    discovered: list[str] = []
    added_count = 0
    if discover:
        eff_key = (api_key or "").strip()
        if not eff_key:
            keyring = build_keyring(ctx)
            if keyring is not None:
                with session_scope(ctx.engine) as s:
                    stmt = select(Account).where(Account.provider_id == provider_id)
                    if account:
                        stmt = stmt.where(Account.name == account)
                    acct_row = s.scalar(stmt.order_by(Account.priority, Account.name))
                    if acct_row is not None:
                        creds = keyring.decrypt_json(acct_row.id, acct_row.provider_id, acct_row.encrypted_credentials)
                        eff_key = str(creds.get("api_key") or "").strip()
        if not eff_key:
            typer.echo("an --api-key or active account with an API key is required for --discover")
            raise typer.Exit(code=1)
        try:
            discovered = discover_provider_models(p_protocol, p_base_url or "", eff_key, custom_headers=p_headers)
        except Exception as exc:  # noqa: BLE001
            typer.echo(f"discovery failed: {exc}")
            raise typer.Exit(code=1) from exc
        if save and discovered:
            repo, _ = _routing_repo(ctx)
            with session_scope(ctx.engine) as s:
                existing_ids = {
                    m.model_id
                    for m in s.scalars(select(ProviderModel).where(ProviderModel.provider_id == provider_id))
                }
            for mid in discovered:
                if mid not in existing_ids:
                    repo.upsert_model(provider_id, mid, source="discovered", actor="cli")
                    added_count += 1

    with session_scope(ctx.engine) as s:
        models = [
            _serialize_model(m)
            for m in s.scalars(
                select(ProviderModel)
                .where(ProviderModel.provider_id == provider_id)
                .order_by(ProviderModel.model_id)
            )
        ]

    if as_json:
        payload: dict[str, Any] = {"provider_id": provider_id, "models": models}
        if discover:
            payload["discovered"] = discovered
            payload["added_count"] = added_count
        _echo_json(payload)
        return
    if discover:
        typer.echo(f"discovered {len(discovered)} model(s), added {added_count}")
    for m in models:
        typer.echo(
            f"{m['model_id']:36s} source={m['source']:12s} in={m['input_per_1m_usd']} out={m['output_per_1m_usd']} "
            f"hit={m['cache_hit_per_1m_usd']} miss={m['cache_miss_per_1m_usd']} "
            f"w30m={m['cache_write_30m_per_1m_usd']} w12h={m['cache_write_12h_per_1m_usd']}"
        )


@provider_app.command("set-model")
def provider_set_model(
    provider_id: str,
    model_id: str,
    display_name: str | None = typer.Option(None, "--display-name"),
    input_price: float | None = typer.Option(None, "--input-price", help="USD / 1M input tokens"),
    output_price: float | None = typer.Option(None, "--output-price", help="USD / 1M output tokens"),
    cache_hit_price: float | None = typer.Option(None, "--cache-hit-price", help="USD / 1M cache-hit tokens"),
    cache_miss_price: float | None = typer.Option(None, "--cache-miss-price", help="USD / 1M cache-miss tokens"),
    cache_write_30m_price: float | None = typer.Option(
        None, "--cache-write-30m-price", help="USD / 1M 30m cache-write tokens"
    ),
    cache_write_12h_price: float | None = typer.Option(
        None, "--cache-write-12h-price", help="USD / 1M 12h cache-write tokens"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Create or update a model and its 6-rate pricing under a provider (explicit 0.0 preserved)."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    try:
        repo.upsert_model(
            provider_id,
            model_id,
            display_name=display_name,
            input_per_1m_usd=input_price,
            output_per_1m_usd=output_price,
            cache_hit_per_1m_usd=cache_hit_price,
            cache_miss_per_1m_usd=cache_miss_price,
            cache_write_30m_per_1m_usd=cache_write_30m_price,
            cache_write_12h_per_1m_usd=cache_write_12h_price,
            source="manual",
            actor="cli",
        )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        row = s.get(ProviderModel, (provider_id, model_id))
        assert row is not None
        data = _serialize_model(row)
    if as_json:
        _echo_json({"model": data})
        return
    typer.echo(f"saved model {provider_id}/{model_id}")


@provider_app.command("remove-model")
def provider_remove_model(
    provider_id: str,
    model_id: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Remove an unreferenced model from a provider catalog."""
    from tlmc.routing.repo import InUseError, RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    try:
        repo.delete_model(provider_id, model_id, actor="cli")
    except (InUseError, RoutingValidationError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json({"removed": {"provider_id": provider_id, "model_id": model_id}})
        return
    typer.echo(f"removed model {provider_id}/{model_id}")


# ---------------------------------------------------------------------------
# tlmc account ...
# ---------------------------------------------------------------------------


@account_app.command("list")
def account_list(
    provider: str | None = typer.Option(None, "--provider", help="Filter by provider_id"),
    status_filter: str | None = typer.Option(None, "--status", help="Filter by status"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List inference accounts with provider, auth method, status, leases, and usage."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.wiring import build_account_pool

    ctx = build_context()
    pool = build_account_pool(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        provs = {p.id: p.kind for p in s.scalars(select(Provider))}
        rows = list(s.scalars(select(Account).order_by(Account.priority, Account.name)))
        items: list[dict[str, Any]] = []
        for row in rows:
            if provider and row.provider_id != provider:
                continue
            if status_filter and row.status != status_filter:
                continue
            rec = row_to_record(row)
            active = pool.leases.active_count(rec.id, now.timestamp())
            d_tok, w_tok, _ = pool.leases.get_usage(rec.id, now)
            d_usd, w_usd = pool.hydrate_cost_usd(rec.id, now)
            item = _serialize_account(row, provider_kind=provs.get(row.provider_id))
            item.update(
                {
                    "active_leases": active,
                    "day_tokens": d_tok,
                    "week_tokens": w_tok,
                    "day_cost_usd": round(d_usd, 4),
                    "week_cost_usd": round(w_usd, 4),
                }
            )
            items.append(item)

    if as_json:
        _echo_json({"items": items})
        return
    if not items:
        typer.echo("no inference accounts configured")
        return
    for a in items:
        typer.echo(
            f"{a['name']:18s} {a['provider_id']:14s} {a['auth_method']:15s} {a['status']:12s} "
            f"prio={a['priority']:<3d} leases={a['active_leases']}/{a['max_concurrent']} "
            f"day_tok={a['day_tokens']} day_usd=${a['day_cost_usd']:.4f}"
        )


@account_app.command("show")
def account_show(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show non-secret metadata, limits, and sandbox path for one inference account."""
    from tlmc.paths import accounts_dir

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        prov = s.get(Provider, a.provider_id)
        data = _serialize_account(a, provider_kind=prov.kind if prov else None)
        sbx = str(accounts_dir() / a.provider_id / str(a.id) / "home") if a.auth_method == "cli_oauth" else "-"
        data["sandbox"] = sbx
    if as_json:
        _echo_json({"account": data})
        return
    typer.echo(
        f"name: {data['name']}\nid: {data['id']}\nprovider: {data['provider_id']} ({data['provider_kind']})\n"
        f"auth_method: {data['auth_method']}  region: {data['region'] or '-'}\n"
        f"subject: {data['subject'] or '-'}\nstatus: {data['status']} ({data['status_reason'] or '-'})\n"
        f"priority: {data['priority']}  max_concurrent: {data['max_concurrent']}\n"
        f"weekly_min: {data['weekly_min']}  five_hour_min: {data['five_hour_min']}\n"
        f"daily_token_limit: {data['daily_token_limit']}  weekly_token_limit: {data['weekly_token_limit']}\n"
        f"daily_budget_usd: {data['daily_budget_usd']}  weekly_budget_usd: {data['weekly_budget_usd']}\n"
        f"daily_request_limit: {data['daily_request_limit']}\n"
        f"token_expires_at: {data['token_expires_at']}  sandbox: {data['sandbox']}"
    )


@account_app.command("login")
def account_login(
    provider_id: str = typer.Argument(..., help="agy | claude_sub | codex_sub | zai_sub | minimax_sub"),
    name: str = typer.Option(..., "--name", help="Unique account slug"),
    region: str | None = typer.Option(None, "--region", help="Region for zai_sub / minimax_sub (global|cn)"),
    priority: int = typer.Option(100, "--priority"),
    max_concurrent: int = typer.Option(2, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens"),
    daily_budget_usd: float | None = typer.Option(None, "--daily-budget-usd"),
    weekly_budget_usd: float | None = typer.Option(None, "--weekly-budget-usd"),
    daily_requests: int | None = typer.Option(None, "--daily-requests"),
    monitor_api_key_stdin: bool = typer.Option(False, "--monitor-api-key-stdin", help="Read optional monitor API key from stdin"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Interactively authenticate a subscription CLI account inside an isolated 0700 sandbox."""
    import shutil

    from tlmc.accounts.models import BundleAccountEntry
    from tlmc.accounts.onboarding import run_interactive_login_in_sandbox, upsert_account_entry
    from tlmc.agents.spec import normalize_legacy_account_provider
    from tlmc.paths import accounts_dir

    prov = normalize_legacy_account_provider(provider_id)
    mkey = sys.stdin.readline().strip() if monitor_api_key_stdin else None
    ctx, pool, _gh_pool, cache = _ensure_ctx_with_keyring()
    assert pool.keyring is not None

    staging = accounts_dir() / ".staging" / uuid.uuid4().hex
    try:
        auth_method, creds, meta = run_interactive_login_in_sandbox(
            prov,
            staging,
            monitor_api_key=mkey,
            region=region,
        )
    except Exception as exc:  # noqa: BLE001
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    entry = BundleAccountEntry(
        name=name,
        provider_id=prov,
        auth_method=auth_method,
        region=region,
        subject=None,
        priority=priority,
        max_concurrent=max_concurrent,
        weekly_min=weekly_min,
        five_hour_min=five_hour_min,
        daily_token_limit=daily_tokens,
        weekly_token_limit=weekly_tokens,
        daily_budget_usd=daily_budget_usd,
        weekly_budget_usd=weekly_budget_usd,
        daily_request_limit=daily_requests,
        metadata_json=meta,
        credentials=creds,
    )
    rec = upsert_account_entry(
        ctx.engine, ctx.redis_state, pool.keyring, accounts_dir(), entry, overwrite=True, routing_cache=cache
    )
    with session_scope(ctx.engine) as s:
        row = s.get(Account, rec.id)
        assert row is not None
        p = s.get(Provider, row.provider_id)
        data = _serialize_account(row, provider_kind=p.kind if p else None)
    if as_json:
        _echo_json({"account": data})
        return
    typer.echo(f"saved account {rec.name} ({rec.provider_id}, {rec.auth_method}) subject={rec.subject or '-'}")


@account_app.command("add")
def account_add(
    name: str,
    provider: str = typer.Option(..., "--provider", help="Provider ID (e.g. deepseek, zai_sub, claude_sub)"),
    api_key: str | None = typer.Option(None, "--api-key", help="API key for metered_api provider"),
    api_key_stdin: bool = typer.Option(False, "--api-key-stdin", help="Read API key from stdin"),
    coding_plan_key: str | None = typer.Option(None, "--coding-plan-key", help="Coding Plan key for zai_sub / minimax_sub"),
    coding_plan_key_stdin: bool = typer.Option(False, "--coding-plan-key-stdin", help="Read Coding Plan key from stdin"),
    oauth_token: str | None = typer.Option(None, "--oauth-token", help="Subscription setup-token for claude_sub"),
    monitor_api_key: str | None = typer.Option(None, "--monitor-api-key", help="Optional quota monitor key"),
    region: str | None = typer.Option(None, "--region", help="Region for zai_sub / minimax_sub (global|cn)"),
    priority: int = typer.Option(100, "--priority"),
    max_concurrent: int = typer.Option(2, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens"),
    daily_budget_usd: float | None = typer.Option(None, "--daily-budget-usd"),
    weekly_budget_usd: float | None = typer.Option(None, "--weekly-budget-usd"),
    daily_requests: int | None = typer.Option(None, "--daily-requests"),
    overwrite: bool = typer.Option(False, "--overwrite"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Non-interactively add an inference account (API key, Coding Plan key, or Claude setup-token)."""
    from tlmc.accounts.models import BundleAccountEntry
    from tlmc.accounts.onboarding import build_direct_credentials, upsert_account_entry
    from tlmc.agents.spec import normalize_legacy_account_provider
    from tlmc.paths import accounts_dir

    prov = normalize_legacy_account_provider(provider)
    eff_key = api_key
    if api_key_stdin:
        eff_key = sys.stdin.readline().strip()
    eff_cp_key = coding_plan_key
    if coding_plan_key_stdin:
        eff_cp_key = sys.stdin.readline().strip()

    key_for_builder = eff_cp_key or eff_key
    explicit_method = "coding_plan_key" if eff_cp_key else None
    try:
        auth_method, creds, meta = build_direct_credentials(
            prov,
            auth_method=explicit_method,
            api_key=key_for_builder,
            oauth_token=oauth_token,
            region=region,
        )
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    if monitor_api_key and monitor_api_key.strip():
        creds["monitor_api_key"] = monitor_api_key.strip()
        meta["has_monitor_api_key"] = True

    ctx, pool, _gh_pool, cache = _ensure_ctx_with_keyring()
    assert pool.keyring is not None
    entry = BundleAccountEntry(
        name=name,
        provider_id=prov,
        auth_method=auth_method,
        region=region or meta.get("region"),
        subject=None,
        priority=priority,
        max_concurrent=max_concurrent,
        weekly_min=weekly_min,
        five_hour_min=five_hour_min,
        daily_token_limit=daily_tokens,
        weekly_token_limit=weekly_tokens,
        daily_budget_usd=daily_budget_usd,
        weekly_budget_usd=weekly_budget_usd,
        daily_request_limit=daily_requests,
        metadata_json=meta,
        credentials=creds,
    )
    try:
        rec = upsert_account_entry(
            ctx.engine, ctx.redis_state, pool.keyring, accounts_dir(), entry, overwrite=overwrite, routing_cache=cache
        )
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        row = s.get(Account, rec.id)
        assert row is not None
        p = s.get(Provider, row.provider_id)
        data = _serialize_account(row, provider_kind=p.kind if p else None)
    if as_json:
        _echo_json({"account": data})
        return
    typer.echo(f"added account {data['name']} ({data['provider_id']}, {data['auth_method']})")


@account_app.command("edit")
def account_edit(
    name: str,
    priority: int | None = typer.Option(None, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min", help="Pass -1 to clear"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min", help="Pass -1 to clear"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens", help="Pass -1 to clear"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens", help="Pass -1 to clear"),
    daily_budget_usd: float | None = typer.Option(None, "--daily-budget-usd", help="Pass -1 to clear"),
    weekly_budget_usd: float | None = typer.Option(None, "--weekly-budget-usd", help="Pass -1 to clear"),
    daily_requests: int | None = typer.Option(None, "--daily-requests", help="Pass -1 to clear"),
    region: str | None = typer.Option(None, "--region"),
    api_key: str | None = typer.Option(None, "--api-key", help="Rotate API key"),
    coding_plan_key: str | None = typer.Option(None, "--coding-plan-key", help="Rotate Coding Plan key"),
    monitor_api_key: str | None = typer.Option(None, "--monitor-api-key", help="Rotate monitor API key"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Update limits, budgets, region, or rotated secret keys on an inference account."""
    ctx, pool, _gh_pool, cache = _ensure_ctx_with_keyring()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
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
        if daily_budget_usd is not None:
            a.daily_budget_usd = None if daily_budget_usd < 0 else daily_budget_usd
        if weekly_budget_usd is not None:
            a.weekly_budget_usd = None if weekly_budget_usd < 0 else weekly_budget_usd
        if daily_requests is not None:
            a.daily_request_limit = None if daily_requests < 0 else daily_requests
        if region is not None:
            a.region = region

        new_secret_key = coding_plan_key or api_key
        if (new_secret_key or monitor_api_key) and pool.keyring is not None:
            creds = pool.keyring.decrypt_json(a.id, a.provider_id, a.encrypted_credentials)
            if new_secret_key:
                creds["api_key"] = new_secret_key.strip()
                if a.provider_id == "zai_sub":
                    creds["monitor_api_key"] = new_secret_key.strip()
            if monitor_api_key:
                creds["monitor_api_key"] = monitor_api_key.strip()
                meta = dict(a.metadata_json or {})
                meta["has_monitor_api_key"] = True
                a.metadata_json = meta
            env, sha = pool.keyring.encrypt_json(a.id, a.provider_id, creds)
            a.encrypted_credentials = env
            a.credentials_sha256 = sha
            a.credentials_version = (a.credentials_version or 0) + 1
        s.flush()
        p = s.get(Provider, a.provider_id)
        data = _serialize_account(a, provider_kind=p.kind if p else None)
    cache.bump()
    if as_json:
        _echo_json({"account": data})
        return
    typer.echo(f"updated account {name}")


@account_app.command("test")
def account_test(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Test live connectivity for an API-key or Coding-Plan-key inference account."""
    from tlmc.accounts.connection_test import probe_api_connection

    ctx, pool, _gh_pool, _cache = _ensure_ctx_with_keyring()
    assert pool.keyring is not None
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        prov = s.get(Provider, a.provider_id)
        if prov is None:
            typer.echo(f"provider {a.provider_id!r} not found")
            raise typer.Exit(code=1)
        creds = pool.keyring.decrypt_json(a.id, a.provider_id, a.encrypted_credentials)
        api_key = str(creds.get("api_key") or "").strip()
        models = list(
            s.scalars(
                select(ProviderModel.model_id)
                .where(ProviderModel.provider_id == prov.id)
                .order_by(ProviderModel.model_id)
            )
        )
        probe_prov = "zai" if prov.id == "zai_sub" else ("minimax" if prov.id == "minimax_sub" else prov.id)
        probe_proto = prov.protocol if prov.kind == "metered_api" else None
        res = probe_api_connection(
            probe_prov,
            api_key,
            protocol=probe_proto,
            base_url=prov.base_url,
            custom_headers=dict(prov.custom_headers or {}),
            region=a.region,
            models=models[:1] if models else None,
        )
    if as_json:
        _echo_json(res)
    else:
        typer.echo(f"{name}: {'OK' if res['ok'] else 'FAIL'} — {res['message']}")
    if not res.get("ok"):
        raise typer.Exit(code=1)


@account_app.command("refresh")
def account_refresh(
    name: str | None = typer.Argument(None),
    all_accounts: bool = typer.Option(False, "--all"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Force token refresh and remote quota probe for one or all inference accounts."""
    from tlmc.accounts.pool import row_to_record

    if not name and not all_accounts:
        typer.echo("specify an account <name> or --all")
        raise typer.Exit(code=1)
    ctx, pool, _gh_pool, _cache = _ensure_ctx_with_keyring()
    assert pool.keyring is not None
    now = utcnow()
    with session_scope(ctx.engine) as s:
        stmt = select(Account) if all_accounts else select(Account).where(Account.name == name)
        recs = [row_to_record(r) for r in s.scalars(stmt)]
    if not recs:
        typer.echo("no matching accounts")
        raise typer.Exit(code=1)

    results: list[dict[str, Any]] = []
    for rec in recs:
        psnap = pool._provider_snapshot(rec.provider_id)
        adapter = pool._adapter_for(psnap)
        home = None
        if rec.auth_method == "cli_oauth" and pool.sandboxes is not None:
            home, creds, promoted = pool.sandboxes.prepare(rec, adapter)
            if promoted is not None:
                rec = pool._persist_rotated_creds(rec.id, rec.provider_id, promoted)
                creds = promoted
        else:
            creds = pool.keyring.decrypt_json(rec.id, rec.provider_id, rec.encrypted_credentials)
        out = adapter.refresh_if_needed(rec, home, creds, now=now, force=True)
        if out.refreshed:
            rec = pool._persist_rotated_creds(rec.id, rec.provider_id, out.credentials)
        with session_scope(ctx.engine) as s:
            row = s.get(Account, rec.id)
            if row is not None:
                row.last_refreshed_at = now
                if out.token_expires_at is not None:
                    row.token_expires_at = out.token_expires_at
        readings = pool.get_quota_readings(rec, force=True) or []
        results.append(
            {
                "name": rec.name,
                "provider_id": rec.provider_id,
                "refreshed": out.refreshed,
                "readings": [{"window": r.window, "remaining": r.remaining, "reset_at": _iso(r.reset_at)} for r in readings],
            }
        )
    if as_json:
        _echo_json({"items": results})
        return
    for item in results:
        q_str = ", ".join(f"{r['window']}={r['remaining']:.0%}" for r in item["readings"]) or "unavailable"
        typer.echo(f"{item['name']}: refreshed={item['refreshed']} {q_str}")


@account_app.command("enable")
def account_enable(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Re-enable a disabled/cooldown/needs_reauth inference account."""
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        a.status, a.status_reason, a.cooldown_until, a.consecutive_rate_limits = "active", None, None, 0
    build_routing_cache(ctx).bump()
    if as_json:
        _echo_json({"name": name, "status": "active"})
        return
    typer.echo(f"enabled {name}")


@account_app.command("disable")
def account_disable(
    name: str,
    reason: str = typer.Option("manual disable", "--reason"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Disable an inference account so no new leases are issued to it."""
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        a.status, a.status_reason = "disabled", reason
    build_routing_cache(ctx).bump()
    if as_json:
        _echo_json({"name": name, "status": "disabled", "reason": reason})
        return
    typer.echo(f"disabled {name}")


@account_app.command("remove")
def account_remove(
    name: str,
    purge_sandbox: bool = typer.Option(False, "--purge-sandbox"),
    force: bool = typer.Option(False, "--force"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Remove an inference account from PostgreSQL (and optionally purge its 0700 sandbox)."""
    import shutil

    from tlmc.paths import accounts_dir
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        pinned = s.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.pinned_account_id == a.id, Task.finished_at.is_(None))
        )
        if pinned and not force:
            typer.echo(
                f"refusing to remove {name}: {pinned} unfinished task(s) are pinned to it "
                "(use --force or `tlmc task unpin`)"
            )
            raise typer.Exit(code=1)
        s.execute(delete(ProfileAccount).where(ProfileAccount.account_id == a.id))
        for model, attr in (
            (Task, "affinity_account_id"),
            (Task, "pinned_account_id"),
            (Round, "reviewer_account_id"),
            (AgentRun, "account_id"),
            (QuotaSnapshot, "account_id"),
        ):
            for row in s.scalars(select(model).where(getattr(model, attr) == a.id)):
                setattr(row, attr, None)
        aid, prov, auth_method = a.id, a.provider_id, a.auth_method
        s.delete(a)
    build_routing_cache(ctx).bump()
    if purge_sandbox and auth_method == "cli_oauth":
        shutil.rmtree(accounts_dir() / prov / str(aid), ignore_errors=True)
    if as_json:
        _echo_json({"removed": name})
        return
    typer.echo(f"removed account {name}")


@account_app.command("import-ambient")
def account_import_ambient(
    prefix: str = typer.Option("ambient", "--prefix"),
    overwrite: bool = typer.Option(True, "--overwrite/--no-overwrite"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Import existing local CLI logins (~/.zcode, ~/.gemini, ~/.codex, ~/.claude, ~/.minimax, SK/sk.json)."""
    from tlmc.accounts.onboarding import discover_ambient_entries, upsert_account_entry
    from tlmc.config import secrets_path
    from tlmc.paths import accounts_dir

    ctx, pool, gh_pool, cache = _ensure_ctx_with_keyring()
    assert pool.keyring is not None
    home = Path.home()
    inf_entries, gh_entries = discover_ambient_entries(home, secrets_path(), prefix=prefix)
    z_db = home / ".zcode" / "cli" / "db" / "db.sqlite"

    imported_accounts: list[dict[str, Any]] = []
    for entry in inf_entries:
        rec = upsert_account_entry(
            ctx.engine,
            ctx.redis_state,
            pool.keyring,
            accounts_dir(),
            entry,
            overwrite=overwrite,
            ambient_zcode_db=z_db if entry.provider_id == "zai_sub" else None,
            routing_cache=cache,
        )
        imported_accounts.append({"name": rec.name, "provider_id": rec.provider_id, "auth_method": rec.auth_method})

    imported_github: list[dict[str, Any]] = []
    for gentry in gh_entries:
        if not gentry.get("github_id"):
            continue
        rec = gh_pool.upsert_account(
            name=gentry["name"],
            github_id=gentry["github_id"],
            fork_repo=gentry.get("fork_repo"),
            token=gentry["token"],
            can_sync=bool(gentry.get("can_sync", True)),
            can_submit=bool(gentry.get("can_submit", False)),
            overwrite=overwrite,
        )
        imported_github.append({"name": rec.name, "github_id": rec.github_id})

    if as_json:
        _echo_json({"accounts": imported_accounts, "github_accounts": imported_github})
        return
    if not imported_accounts and not imported_github:
        typer.echo("no ambient credentials discovered")
        return
    for item in imported_accounts:
        typer.echo(f"imported account {item['name']} ({item['provider_id']}, {item['auth_method']})")
    for item in imported_github:
        typer.echo(f"imported github account {item['name']} ({item['github_id']})")


# ---------------------------------------------------------------------------
# tlmc profile ...
# ---------------------------------------------------------------------------


@profile_app.command("list")
def profile_list(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List reusable agent profiles."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        items = [_serialize_profile(s, p) for p in s.scalars(select(AgentProfile).order_by(AgentProfile.name))]
    if as_json:
        _echo_json({"items": items})
        return
    for p in items:
        typer.echo(
            f"{p['name']:22s} agent={p['coding_agent']:10s} provider={p['provider_id']:14s} "
            f"model={p['model_id']:24s} effort={p['thinking_effort'] or '-'} roles={','.join(p['referenced_by_roles']) or '-'}"
        )


@profile_app.command("show")
def profile_show(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show one agent profile."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        prof = s.get(AgentProfile, name)
        if prof is None:
            typer.echo(f"profile {name!r} not found")
            raise typer.Exit(code=1)
        data = _serialize_profile(s, prof)
    if as_json:
        _echo_json({"profile": data})
        return
    typer.echo(
        f"name: {data['name']}\ncoding_agent: {data['coding_agent']}\nprovider: {data['provider_id']}\n"
        f"model: {data['model_id']}\nthinking_effort: {data['thinking_effort'] or '-'}\n"
        f"description: {data['description'] or '-'}\nallowed_accounts: {data['allowed_accounts']}\n"
        f"referenced_by_roles: {data['referenced_by_roles']}"
    )


@profile_app.command("add")
def profile_add(
    name: str,
    agent: str = typer.Option(..., "--agent", help="zcode | opencode | mcode | agy | claudecode | codex"),
    provider: str = typer.Option(..., "--provider", help="Provider ID"),
    model: str = typer.Option(..., "--model", help="Model ID"),
    effort: str | None = typer.Option(None, "--effort", help="Native thinking effort"),
    description: str | None = typer.Option(None, "--description"),
    accounts: str | None = typer.Option(None, "--accounts", help="Optional comma-separated allowed account names"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Create a reusable agent profile."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    acct_list = [a.strip() for a in accounts.split(",") if a.strip()] if accounts is not None else None
    try:
        repo.upsert_profile(
            name,
            agent,  # type: ignore[arg-type]
            provider,
            model,
            thinking_effort=effort,
            allowed_account_names=acct_list,
            description=description,
            actor="cli",
        )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        prof = s.get(AgentProfile, name)
        assert prof is not None
        data = _serialize_profile(s, prof)
    if as_json:
        _echo_json({"profile": data})
        return
    typer.echo(f"saved profile {data['name']} ({data['coding_agent']} -> {data['provider_id']}/{data['model_id']})")


@profile_app.command("edit")
def profile_edit(
    name: str,
    agent: str | None = typer.Option(None, "--agent"),
    provider: str | None = typer.Option(None, "--provider"),
    model: str | None = typer.Option(None, "--model"),
    effort: str | None = typer.Option(None, "--effort"),
    clear_effort: bool = typer.Option(False, "--clear-effort"),
    description: str | None = typer.Option(None, "--description"),
    accounts: str | None = typer.Option(None, "--accounts", help="Comma-separated allowed account names (empty clears)"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Update an existing agent profile."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        existing = s.get(AgentProfile, name)
        if existing is None:
            typer.echo(f"profile {name!r} not found")
            raise typer.Exit(code=1)
        cur_agent = agent or existing.coding_agent
        cur_provider = provider or existing.provider_id
        cur_model = model or existing.model_id
        cur_effort = None if clear_effort else (effort if effort is not None else existing.thinking_effort)
        cur_desc = description if description is not None else existing.description

    acct_list = [a.strip() for a in accounts.split(",") if a.strip()] if accounts is not None else None
    repo, _ = _routing_repo(ctx)
    try:
        repo.upsert_profile(
            name,
            cur_agent,  # type: ignore[arg-type]
            cur_provider,
            cur_model,
            thinking_effort=cur_effort,
            allowed_account_names=acct_list,
            description=cur_desc,
            actor="cli",
        )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        prof = s.get(AgentProfile, name)
        assert prof is not None
        data = _serialize_profile(s, prof)
    if as_json:
        _echo_json({"profile": data})
        return
    typer.echo(f"updated profile {data['name']}")


@profile_app.command("rename")
def profile_rename(
    old_name: str,
    new_name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Rename an agent profile, cascading references in role routes and task pins."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        existing = s.get(AgentProfile, old_name)
        if existing is None:
            typer.echo(f"profile {old_name!r} not found")
            raise typer.Exit(code=1)
        cur_agent = existing.coding_agent
        cur_provider = existing.provider_id
        cur_model = existing.model_id
        cur_effort = existing.thinking_effort
        cur_desc = existing.description

    repo, _ = _routing_repo(ctx)
    try:
        repo.upsert_profile(
            old_name,
            cur_agent,  # type: ignore[arg-type]
            cur_provider,
            cur_model,
            thinking_effort=cur_effort,
            new_name=new_name,
            description=cur_desc,
            actor="cli",
        )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        prof = s.get(AgentProfile, new_name)
        assert prof is not None
        data = _serialize_profile(s, prof)
    if as_json:
        _echo_json({"profile": data})
        return
    typer.echo(f"renamed profile {old_name} -> {new_name}")


@profile_app.command("remove")
def profile_remove(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Delete an unreferenced agent profile."""
    from tlmc.routing.repo import InUseError, RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    try:
        repo.delete_profile(name, actor="cli")
    except (InUseError, RoutingValidationError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json({"removed": name})
        return
    typer.echo(f"removed profile {name}")


# ---------------------------------------------------------------------------
# tlmc role ...
# ---------------------------------------------------------------------------


@role_app.command("list")
def role_list(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List role routing configurations (triage, prover, reviewer, rework)."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        items = [_serialize_role(s, r) for r in s.scalars(select(RoleRoute).order_by(RoleRoute.role))]
    if as_json:
        _echo_json({"items": items})
        return
    for r in items:
        chain = f"follow:{r['follow_role']}" if r["follow_role"] else " -> ".join(r["steps"])
        typer.echo(
            f"{r['role']:10s} enabled={str(r['enabled']):5s} policy={r['selection_policy']:23s} "
            f"min=({r['weekly_min']:.0%}/{r['five_hour_min']:.0%}) timeout={r['timeout_hours']}h  {chain}"
        )


@role_app.command("show")
def role_show(
    role: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show routing configuration for one role."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        r = s.get(RoleRoute, role)
        if r is None:
            typer.echo(f"role {role!r} not found")
            raise typer.Exit(code=1)
        data = _serialize_role(s, r)
    if as_json:
        _echo_json({"role": data})
        return
    typer.echo(
        f"role: {data['role']}\nenabled: {data['enabled']}\nfollow_role: {data['follow_role'] or '-'}\n"
        f"steps: {data['steps']}\nselection_policy: {data['selection_policy']}\n"
        f"weekly_min: {data['weekly_min']}  five_hour_min: {data['five_hour_min']}\n"
        f"timeout_hours: {data['timeout_hours']}\nextra_options: {data['extra_options']}"
    )


@role_app.command("set")
def role_set(
    role: str,
    primary: str | None = typer.Option(None, "--primary", help="Primary profile name"),
    fallbacks: str | None = typer.Option(None, "--fallbacks", help="Comma-separated fallback profile names"),
    steps: str | None = typer.Option(None, "--steps", help="Explicit comma-separated ordered profile steps"),
    follow: str | None = typer.Option(None, "--follow", help="Inherit steps/policy from another role"),
    clear_follow: bool = typer.Option(False, "--clear-follow", help="Clear follow_role inheritance"),
    policy: str | None = typer.Option(None, "--policy", help="earliest_reset_balanced | most_headroom | priority_drain"),
    weekly_min: float | None = typer.Option(None, "--weekly-min"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min"),
    timeout_hours: float | None = typer.Option(None, "--timeout-hours"),
    enabled: bool | None = typer.Option(None, "--enabled/--disabled"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Update a role's profile chain, follow_role, selection policy, reserve floors, or timeout."""
    from tlmc.routing.repo import RoutingValidationError

    ctx = build_context()
    repo, _ = _routing_repo(ctx)
    kwargs: dict[str, Any] = {"actor": "cli"}

    if steps is not None:
        kwargs["steps"] = [x.strip() for x in steps.split(",") if x.strip()]
        if follow is None:
            kwargs["follow_role"] = None
    elif primary is not None or fallbacks is not None:
        step_list: list[str] = []
        if primary is not None and primary.strip():
            step_list.append(primary.strip())
        elif fallbacks is not None:
            with session_scope(ctx.engine) as s:
                cur = list(
                    s.scalars(
                        select(RoleRouteStep.profile_name)
                        .where(RoleRouteStep.role == role)
                        .order_by(RoleRouteStep.step_idx)
                    )
                )
                if cur:
                    step_list.append(cur[0])
        if fallbacks is not None:
            step_list.extend(x.strip() for x in fallbacks.split(",") if x.strip())
        kwargs["steps"] = step_list
        if follow is None:
            kwargs["follow_role"] = None

    if clear_follow:
        kwargs["follow_role"] = None
    elif follow is not None:
        kwargs["follow_role"] = follow.strip() or None
    if policy is not None:
        kwargs["selection_policy"] = policy
    if weekly_min is not None:
        kwargs["weekly_min"] = weekly_min
    if five_hour_min is not None:
        kwargs["five_hour_min"] = five_hour_min
    if timeout_hours is not None:
        kwargs["timeout_hours"] = timeout_hours
    if enabled is not None:
        kwargs["enabled"] = enabled

    try:
        repo.update_role_route(role, **kwargs)
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        r = s.get(RoleRoute, role)
        assert r is not None
        data = _serialize_role(s, r)
    if as_json:
        _echo_json({"role": data})
        return
    typer.echo(f"updated role {data['role']} -> steps={data['steps']} follow={data['follow_role'] or '-'}")


# ---------------------------------------------------------------------------
# tlmc github ...
# ---------------------------------------------------------------------------


@github_app.command("list")
def github_list(
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """List dedicated GitHub accounts used for upstream sync and PR submission."""
    ctx = build_context()
    with session_scope(ctx.engine) as s:
        items = [
            _serialize_github_account(g)
            for g in s.scalars(select(GitHubAccount).order_by(GitHubAccount.priority, GitHubAccount.name))
        ]
    if as_json:
        _echo_json({"items": items})
        return
    if not items:
        typer.echo("no github accounts configured")
        return
    for g in items:
        typer.echo(
            f"{g['name']:18s} {g['github_id']:18s} {g['status']:10s} "
            f"sync={g['can_sync']} submit={g['can_submit']} fork={g['fork_repo'] or '-'}"
        )


@github_app.command("add")
def github_add(
    name: str,
    github_id: str = typer.Option(..., "--github-id", help="GitHub username"),
    fork: str | None = typer.Option(None, "--fork", help="Fork repo (owner/repo)"),
    token: str | None = typer.Option(None, "--token", help="GitHub PAT"),
    token_stdin: bool = typer.Option(False, "--token-stdin", help="Read GitHub PAT from stdin"),
    can_sync: bool = typer.Option(True, "--sync/--no-sync"),
    can_submit: bool = typer.Option(False, "--submit/--no-submit"),
    priority: int = typer.Option(100, "--priority"),
    max_concurrent: int = typer.Option(8, "--max-concurrent"),
    min_remaining: float = typer.Option(0.05, "--min-remaining"),
    overwrite: bool = typer.Option(False, "--overwrite"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Add a GitHub account to the dedicated `tlmc.github_accounts` pool."""
    eff_token = sys.stdin.readline().strip() if token_stdin else token
    if not eff_token:
        eff_token = typer.prompt("GitHub PAT", hide_input=True)

    ctx, _pool, gh_pool, _cache = _ensure_ctx_with_keyring()
    try:
        rec = gh_pool.upsert_account(
            name=name,
            github_id=github_id,
            fork_repo=fork,
            token=eff_token,
            can_sync=can_sync,
            can_submit=can_submit,
            priority=priority,
            max_concurrent=max_concurrent,
            min_remaining_ratio=min_remaining,
            overwrite=overwrite,
        )
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        row = s.get(GitHubAccount, rec.id)
        assert row is not None
        data = _serialize_github_account(row)
    if as_json:
        _echo_json({"github_account": data})
        return
    typer.echo(f"saved github account {data['name']} ({data['github_id']})")


@github_app.command("edit")
def github_edit(
    name: str,
    github_id: str | None = typer.Option(None, "--github-id"),
    fork: str | None = typer.Option(None, "--fork"),
    token: str | None = typer.Option(None, "--token"),
    token_stdin: bool = typer.Option(False, "--token-stdin"),
    can_sync: bool | None = typer.Option(None, "--sync/--no-sync"),
    can_submit: bool | None = typer.Option(None, "--submit/--no-submit"),
    priority: int | None = typer.Option(None, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    min_remaining: float | None = typer.Option(None, "--min-remaining"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Edit an existing GitHub account."""
    ctx, _pool, gh_pool, _cache = _ensure_ctx_with_keyring()
    existing = gh_pool.get_account(name)
    if existing is None:
        typer.echo(f"github account {name!r} not found")
        raise typer.Exit(code=1)
    eff_token = sys.stdin.readline().strip() if token_stdin else token
    try:
        rec = gh_pool.upsert_account(
            name=name,
            github_id=github_id if github_id is not None else existing.github_id,
            fork_repo=fork if fork is not None else existing.fork_repo,
            token=eff_token,
            can_sync=can_sync if can_sync is not None else existing.can_sync,
            can_submit=can_submit if can_submit is not None else existing.can_submit,
            priority=priority if priority is not None else existing.priority,
            max_concurrent=max_concurrent if max_concurrent is not None else existing.max_concurrent,
            min_remaining_ratio=min_remaining if min_remaining is not None else existing.min_remaining_ratio,
            overwrite=True,
        )
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc

    with session_scope(ctx.engine) as s:
        row = s.get(GitHubAccount, rec.id)
        assert row is not None
        data = _serialize_github_account(row)
    if as_json:
        _echo_json({"github_account": data})
        return
    typer.echo(f"updated github account {data['name']}")


@github_app.command("test")
def github_test(
    name: str | None = typer.Argument(None, help="Stored GitHub account name (or pass --token)"),
    token: str | None = typer.Option(None, "--token", help="Ad-hoc GitHub PAT to test"),
    github_id: str | None = typer.Option(None, "--github-id"),
    fork: str | None = typer.Option(None, "--fork"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Verify a stored or ad-hoc GitHub PAT via /user, /rate_limit, and optional fork access."""
    ctx, _pool, gh_pool, _cache = _ensure_ctx_with_keyring()
    eff_token = token
    eff_gid = github_id
    eff_fork = fork
    if name:
        acct = gh_pool.get_account(name)
        if acct is None:
            typer.echo(f"github account {name!r} not found")
            raise typer.Exit(code=1)
        if not eff_token:
            eff_token = gh_pool._decrypt_token(acct)
        eff_gid = eff_gid or acct.github_id
        eff_fork = eff_fork or acct.fork_repo
    if not eff_token:
        typer.echo("specify a stored <name> or --token")
        raise typer.Exit(code=1)
    res = gh_pool.test_token(eff_token, github_id=eff_gid, fork_repo=eff_fork)
    if as_json:
        _echo_json(res)
    else:
        if res.get("ok"):
            typer.echo(
                f"OK login={res.get('login')} rate_limit={res.get('rate_limit_remaining')}/{res.get('rate_limit_limit')} "
                f"fork_accessible={res.get('fork_accessible')}"
            )
        else:
            typer.echo(f"FAIL: {res.get('error')}")
    if not res.get("ok"):
        raise typer.Exit(code=1)


@github_app.command("enable")
def github_enable(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Re-enable a GitHub account."""
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        g = s.scalar(select(GitHubAccount).where(GitHubAccount.name == name))
        if g is None:
            typer.echo(f"github account {name!r} not found")
            raise typer.Exit(code=1)
        g.status, g.status_reason, g.cooldown_until = "active", None, None
    build_routing_cache(ctx).bump()
    if as_json:
        _echo_json({"name": name, "status": "active"})
        return
    typer.echo(f"enabled github account {name}")


@github_app.command("disable")
def github_disable(
    name: str,
    reason: str = typer.Option("manual disable", "--reason"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Disable a GitHub account."""
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        g = s.scalar(select(GitHubAccount).where(GitHubAccount.name == name))
        if g is None:
            typer.echo(f"github account {name!r} not found")
            raise typer.Exit(code=1)
        g.status, g.status_reason = "disabled", reason
    build_routing_cache(ctx).bump()
    if as_json:
        _echo_json({"name": name, "status": "disabled", "reason": reason})
        return
    typer.echo(f"disabled github account {name}")


@github_app.command("remove")
def github_remove(
    name: str,
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Remove a GitHub account from PostgreSQL."""
    from tlmc.wiring import build_routing_cache

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        g = s.scalar(select(GitHubAccount).where(GitHubAccount.name == name))
        if g is None:
            typer.echo(f"github account {name!r} not found")
            raise typer.Exit(code=1)
        for sub in s.scalars(select(Submission).where(Submission.github_account_id == g.id)):
            sub.github_account_id = None
        s.delete(g)
    build_routing_cache(ctx).bump()
    if as_json:
        _echo_json({"removed": name})
        return
    typer.echo(f"removed github account {name}")


# ---------------------------------------------------------------------------
# tlmc routing ...
# ---------------------------------------------------------------------------


@routing_app.command("export")
def routing_export(
    output: Path | None = typer.Option(None, "-o", "--output", help="Write JSON bundle to file instead of stdout"),
    with_encrypted_secrets: bool = typer.Option(
        False,
        "--with-encrypted-secrets",
        help="Include AES-256-GCM encrypted accounts and github_accounts (file written with mode 0600)",
    ),
) -> None:
    """Export unified routing topology (redacted by default, or with encrypted secrets on CLI)."""
    from tlmc.accounts.sandbox import atomic_write_0600
    from tlmc.routing.bundles import export_routing_bundle

    ctx = build_context()
    bundle = export_routing_bundle(ctx.engine, include_encrypted_secrets=with_encrypted_secrets)
    rendered = json.dumps(bundle, indent=2, ensure_ascii=False) + "\n"
    if output is not None:
        if with_encrypted_secrets:
            atomic_write_0600(output, rendered)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered, encoding="utf-8")
        typer.echo(f"exported routing bundle to {output}")
    else:
        typer.echo(rendered, nl=False)


@routing_app.command("import")
def routing_import(
    input_file: Path = typer.Option(..., "-i", "--input", help="Path to routing bundle JSON file"),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite existing rows on conflict"),
    allow_secrets: bool = typer.Option(
        True,
        "--allow-secrets/--no-allow-secrets",
        help="Allow importing encrypted accounts/github_accounts if present in bundle",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Import a v2 routing bundle into PostgreSQL."""
    from tlmc.routing.bundles import import_routing_bundle
    from tlmc.routing.repo import RoutingValidationError
    from tlmc.wiring import build_routing_cache

    if not input_file.is_file():
        typer.echo(f"file not found: {input_file}")
        raise typer.Exit(code=1)
    try:
        payload = json.loads(input_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        typer.echo(f"invalid JSON in {input_file}: {exc}")
        raise typer.Exit(code=1) from exc

    ctx = build_context()
    cache = build_routing_cache(ctx)
    try:
        summary = import_routing_bundle(
            ctx.engine,
            cache,
            payload,
            overwrite=overwrite,
            allow_secrets=allow_secrets,
            actor="cli",
        )
    except RoutingValidationError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    if as_json:
        _echo_json({"summary": summary})
        return
    typer.echo("imported routing bundle: " + ", ".join(f"{k}={v}" for k, v in summary.items()))


if __name__ == "__main__":
    app()
