"""Opens a PR for a task that passed review (spec §6.7)."""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, select

from tlmc.config import Settings
from tlmc.db.models import Problem, Round, Submission, Task
from tlmc.db.repo import add_event, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.git_mirror import GitError, mirror_lock
from tlmc.github_pool import GitHubAccountPool
from tlmc.paths import templates_dir
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, UpstreamStatus
from tlmc.states import TaskState as S
from tlmc.workspace import read_result

log = logging.getLogger(__name__)
COPY_IGNORE = shutil.ignore_patterns(
    ".lake",
    "result.json",
    "*.aux",
    "*.log",
    "*.fls",
    "*.fdb_latexmk",
    "*.out",
    "*.toc",
    "*.synctex.gz",
    "__pycache__",
)
RETRY_LATER = timedelta(minutes=15)
RATE_RETRY_LATER = timedelta(minutes=10)
ATTEMPTS = 3

CLI_LABELS: dict[str, str] = {
    "zcode": "ZCode CLI",
    "opencode": "OpenCode CLI",
    "mcode": "MiniMax MCode CLI",
    "agy": "Antigravity CLI",
    "claudecode": "Claude Code CLI",
    "codex": "Codex CLI",
}


def render_pr_body(**values: str) -> str:
    defaults = {
        "github_id": "unknown",
        "prover_cli_label": "ZCode CLI",
        "reviewer_cli_label": "Antigravity CLI",
    }
    merged = {**defaults, **values}
    text = (templates_dir() / "pr_body.md").read_text(encoding="utf-8")
    for key, value in merged.items():
        text = text.replace("{" + key + "}", value)
    return text


def axioms_from_check(check_result: dict | None) -> str:
    for item in (check_result or {}).get("items", []):
        if item.get("name") == "axioms":
            return item.get("detail", "")
    return "not recorded"


def copy_submission(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=COPY_IGNORE)


class PrSubmitter:
    def __init__(
        self,
        engine: Engine,
        settings_fn: Callable[[], Settings],
        redis_state: RedisState,
        mirror,
        gh,
        sync_fn: Callable[[], object] | None,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
        retry_delay_s: float = 30.0,
        github_pool: GitHubAccountPool | None = None,
    ):
        self.engine = engine
        self._settings_fn = settings_fn
        self.redis_state = redis_state
        self.mirror = mirror
        self.gh = gh
        self._sync_fn = sync_fn
        self._clock = clock
        self._sleep = sleep
        self._delay = retry_delay_s
        self.github_pool = github_pool

    def _retry(self, what: str, fn: Callable[[], object]):
        for attempt in range(ATTEMPTS):
            try:
                return fn()
            except (GitError, GhError) as exc:
                log.warning("%s failed (attempt %d/%d): %s", what, attempt + 1, ATTEMPTS, exc)
                if attempt == ATTEMPTS - 1:
                    raise
                self._sleep(self._delay * (2**attempt))
        raise AssertionError("unreachable")

    def _defer(self, task_id: uuid.UUID, event: str, payload: dict, delay: timedelta) -> S:
        with session_scope(self.engine) as s:
            t = s.get(Task, task_id)
            t.resume_after = self._clock() + delay
            add_event(s, event, payload, task_id=task_id, problem_id=t.problem_id)
        return S.READY_TO_SUBMIT

    def _abort_if_unavailable(self, task_id: uuid.UUID, problem_id: str) -> S | None:
        with session_scope(self.engine) as s:
            p = s.get(Problem, problem_id)
            if p.upstream_status != UpstreamStatus.open:
                transition(s, task_id, S.ABORTED, pause_reason="solved upstream before submission")
                p.local_status = LocalStatus.solved_upstream
                return S.ABORTED
            if p.foreign_open_prs:
                transition(
                    s,
                    task_id,
                    S.ABORTED,
                    pause_reason=f"foreign open PR before submission: {p.foreign_open_prs[0].get('url')}",
                )
                p.local_status = LocalStatus.available
                return S.ABORTED
        return None

    def _own_open_pr(self, gh_client, upstream_repo: str, github_id: str, branch: str) -> dict | None:
        prs = self._retry("list PRs", lambda: gh_client.list_open_prs(upstream_repo))
        for pr in prs:
            login = ((pr.get("author") or {}).get("login") or "").lower()
            if pr.get("headRefName") == branch and login == github_id.lower():
                return pr
        return None

    def submit(self, task_id: uuid.UUID) -> S:
        from tlmc.gh import GhClient
        from tlmc.git_mirror import GitMirror

        settings = self._settings_fn()
        with session_scope(self.engine) as s:
            task = s.get(Task, task_id)
            if task.state != S.READY_TO_SUBMIT:
                return S(task.state)
            problem_id, outcome, ws, rounds = task.problem_id, task.outcome, Path(task.workspace_path), task.round
            p_cli = task.last_prover_coding_agent or task.last_prover_provider_id or "zcode"
            p_model = task.last_prover_model or "unknown"
            last = s.scalar(select(Round).where(Round.task_id == task_id).order_by(Round.n.desc()).limit(1))
            check = last.check_result if last is not None else None
            r_cli = (
                (last.reviewer_coding_agent or last.reviewer_provider)
                if last is not None
                else None
            ) or "agy"
            r_model = (last.reviewer_model if last is not None and last.reviewer_model else "unknown")
            prev_info: dict | None = None
            if task.rework_of_submission_id is not None:
                prev = s.get(Submission, task.rework_of_submission_id)
                if prev is not None:
                    prev_info = {
                        "id": prev.id,
                        "branch": prev.branch,
                        "pr_number": prev.pr_number,
                        "pr_url": prev.pr_url,
                        "pr_state": prev.pr_state,
                        "attempt_no": prev.attempt_no,
                    }
        if settings.submit.recheck_upstream and self._sync_fn is not None:
            try:
                self._sync_fn()
            except Exception as exc:  # noqa: BLE001 - any sync failure defers the submission
                return self._defer(task_id, "submit_recheck_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        aborted = self._abort_if_unavailable(task_id, problem_id)
        if aborted is not None:
            return aborted
        if not self.redis_state.pr_rate_allow(settings.submit.max_prs_per_hour, self._clock().timestamp()):
            return self._defer(
                task_id,
                "pr_rate_limited",
                {"max_per_hour": settings.submit.max_prs_per_hour},
                RATE_RETRY_LATER,
            )

        lease = None
        active_gh = self.gh
        active_mirror = self.mirror
        gid = str(getattr(settings, "github_id", "") or "")
        fork = str(getattr(settings, "fork_repo", "") or getattr(self.mirror, "fork_repo", "") or "")
        if self.github_pool is not None:
            lease, block_reason, _ = self.github_pool.acquire("submit")
            if lease is None:
                return self._defer(task_id, "submit_github_unavailable", {"reason": block_reason}, RATE_RETRY_LATER)
            tok = lease.token
            gid = lease.github_id or gid
            fork = lease.fork_repo or fork
            active_gh = GhClient(tok)
            active_mirror = GitMirror(
                self.mirror.path,
                fork,
                self.mirror.upstream_repo,
                tok,
                runner=getattr(self.mirror, "_run", None),
                url_for=getattr(self.mirror, "_url_for", None),
            )
        elif not gid or not fork:
            return self._defer(
                task_id,
                "submit_github_unavailable",
                {"reason": "no GitHub submit account configured"},
                RATE_RETRY_LATER,
            )

        strategy = settings.rework.resubmit_strategy
        attempt = (prev_info["attempt_no"] + 1) if prev_info else 1
        if prev_info and strategy == "new_pr":
            branch = f"submission-{problem_id}-r{attempt}"
        elif prev_info and (
            (strategy == "update_or_new" and prev_info["pr_state"] == "open") or strategy == "reopen"
        ):
            branch = prev_info["branch"]
        elif prev_info:
            branch = f"submission-{problem_id}-r{attempt}"
        else:
            branch = f"submission-{problem_id}"
        rel = f"solutions/{problem_id}/{gid}_submission_{self._clock():%Y%m%d%H%M%S}"
        kind = "proof" if outcome == "proved" else "disproof"
        main_theorem = read_result(ws).main_theorem or ""
        try:
            with mirror_lock(active_mirror.path):
                self._retry("fetch upstream", lambda: (active_mirror.ensure(), active_mirror.fetch_upstream()))
                active_mirror.start_branch(branch)
                copy_submission(ws / "submission", active_mirror.path / rel)
                sha = active_mirror.commit_all(
                    f"Add submission for conjecture {problem_id} ({kind})",
                    f"{gid} <{gid}@users.noreply.github.com>",
                )
                push_fn = (
                    (lambda: active_mirror.push(branch, fork_repo=fork))
                    if fork != getattr(active_mirror, "fork_repo", fork)
                    else (lambda: active_mirror.push(branch))
                )
                self._retry("push", push_fn)
            if prev_info and strategy == "reopen" and prev_info["pr_state"] == "closed" and prev_info["pr_number"]:
                self._retry("reopen PR", lambda: active_gh.pr_reopen(settings.upstream_repo, prev_info["pr_number"]))
                number, url = int(prev_info["pr_number"]), str(prev_info["pr_url"] or "")
            else:
                existing = self._own_open_pr(active_gh, settings.upstream_repo, gid, branch)
                if existing is not None:
                    number, url = int(existing["number"]), existing.get("url") or ""
                else:
                    body = render_pr_body(
                        kind_title=kind.capitalize(),
                        problem_id=problem_id,
                        verdict=outcome or "",
                        main_theorem=main_theorem,
                        submission_dir=rel,
                        axioms=axioms_from_check(check),
                        github_id=gid,
                        prover_model=p_model,
                        reviewer_model=r_model,
                        prover_cli_label=CLI_LABELS.get(p_cli, p_cli),
                        reviewer_cli_label=CLI_LABELS.get(r_cli, r_cli),
                        rounds=str(rounds),
                    )
                    if prev_info and prev_info["pr_number"]:
                        body = body.rstrip() + f"\n\nSupersedes #{prev_info['pr_number']}.\n"
                    number, url = self._retry(
                        "create PR",
                        lambda: active_gh.pr_create(
                            settings.upstream_repo,
                            f"{gid}:{branch}",
                            "main",
                            f"{kind.capitalize()} of conjecture {problem_id}",
                            body,
                        ),
                    )
        except (GitError, GhError) as exc:
            return self._defer(task_id, "submit_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        finally:
            if lease is not None and self.github_pool is not None:
                self.github_pool.release(lease)

        if prev_info and prev_info["pr_number"] and number != prev_info["pr_number"] and prev_info["pr_state"] == "open":
            try:
                active_gh.pr_close(settings.upstream_repo, prev_info["pr_number"], f"Superseded by #{number}")
            except GhError as exc:
                log.warning("failed to close superseded PR #%s: %s", prev_info["pr_number"], exc)

        with session_scope(self.engine) as s:
            if prev_info is not None:
                old_sub = s.get(Submission, prev_info["id"])
                if old_sub is not None:
                    old_sub.pr_state = "superseded"
            s.add(
                Submission(
                    task_id=task_id,
                    problem_id=problem_id,
                    github_account_id=lease.account.id if lease else None,
                    github_account_name_snapshot=lease.account.name if lease else None,
                    branch=branch,
                    submission_dir=rel,
                    commit_sha=sha,
                    pr_number=number,
                    pr_url=url,
                    pr_state="open",
                    attempt_no=attempt,
                    rework_of_submission_id=prev_info["id"] if prev_info else None,
                )
            )
            transition(s, task_id, S.SUBMITTED, resume_after=None)
            s.get(Problem, problem_id).local_status = LocalStatus.submitted
        log.info("submitted task %s as PR #%s", task_id, number)
        return S.SUBMITTED
