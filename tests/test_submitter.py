import subprocess
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Event, Problem, Submission, Task
from tlmc.db.session import session_scope
from tlmc.git_mirror import GitError, GitMirror
from tlmc.redis_state import RedisState
from tlmc.states import TaskState
from tlmc.submitter import PrSubmitter

pytestmark = pytest.mark.integration
PID = "00000000001"
NOW = datetime(2026, 12, 22, 1, 2, 3, tzinfo=UTC)


def _git(cwd, *a) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


class FakeGh:
    def __init__(self, open_prs=()):
        self.open_prs = list(open_prs)
        self.created: list[dict] = []

    def list_open_prs(self, repo):
        return self.open_prs

    def pr_create(self, repo, head, base, title, body):
        self.created.append({"repo": repo, "head": head, "base": base, "title": title, "body": body})
        return 42, "https://github.com/RSI-Labs/The-Last-Math-Competition/pull/42"


class BrokenMirror:
    def __init__(self, path: Path):
        self.path = path

    def ensure(self):
        pass

    def fetch_upstream(self):
        return "f" * 40

    def start_branch(self, branch):
        pass

    def commit_all(self, message, author):
        return "c" * 40

    def push(self, branch):
        raise GitError("network down")


def make_workspace(tmp_path: Path, pid: str) -> Path:
    ws = tmp_path / "runs" / pid / "task"
    lean = ws / "submission" / "lean"
    (lean / ".lake" / "build").mkdir(parents=True)
    (lean / ".lake" / "build" / "junk.olean").write_text("x")
    (lean / "Main.lean").write_text("theorem main : True := trivial\n")
    for name, body in (("report.tex", "\\documentclass{article}"), ("report.pdf", "%PDF"),
                       ("README.md", "# r"), ("report.aux", "aux")):
        (ws / "submission" / name).write_text(body)
    (ws / "result.json").write_text(f'{{"verdict": "disproved", "main_theorem": "TLMC.P{pid}.main"}}')
    return ws


def bare_repos(tmp_path: Path) -> tuple[Path, Path]:
    up, fork, seed = tmp_path / "up.git", tmp_path / "fork.git", tmp_path / "seed"
    for bare in (up, fork):
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    (seed / "metadata.csv").write_text("id\n")
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    _git(seed, "push", str(up), "main")
    return up, fork


def settings(**submit):
    s = load_settings(repo_root() / "config.example.json").model_copy(
        update={"dry_run": False, "github_id": "example-user", "fork_repo": "example-user/The-Last-Math-Competition"}
    )
    return s.model_copy(update={"submit": s.submit.model_copy(update=submit)}) if submit else s


def make_submitter(engine, mirror, gh, settings_obj=None, rs=None) -> PrSubmitter:
    return PrSubmitter(engine, lambda: settings_obj or settings(), rs or RedisState(fakeredis.FakeRedis()),
                       mirror, gh, sync_fn=lambda: None, clock=lambda: NOW, sleep=lambda s: None)


def test_submit_pushes_branch_and_records_pr(engine, tmp_path: Path):
    up, fork = bare_repos(tmp_path)
    mirror = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                       url_for=lambda r: str(up) if r == "up" else str(fork))
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    gh = FakeGh()
    assert make_submitter(engine, mirror, gh).submit(tid) == TaskState.SUBMITTED
    files = _git(tmp_path, "--git-dir", str(fork), "ls-tree", "-r", "--name-only", f"submission-{PID}").split()
    base = f"solutions/{PID}/example-user_submission_20261222010203"
    assert f"{base}/lean/Main.lean" in files and f"{base}/report.pdf" in files
    assert not any(".lake" in f or f.endswith("report.aux") or f.endswith("result.json") for f in files)
    msg = _git(tmp_path, "--git-dir", str(fork), "log", "-1", "--format=%s", f"submission-{PID}").strip()
    assert msg == f"Add submission for conjecture {PID} (disproof)"
    pr = gh.created[0]
    assert (pr["head"], pr["base"]) == (f"example-user:submission-{PID}", "main")
    assert pr["title"] == f"Disproof of conjecture {PID}"
    assert f"TLMC.P{PID}.main" in pr["body"] and "propext" in pr["body"] and base in pr["body"]
    assert "TLMC-AutoSolver" in pr["body"] and "@example-user" in pr["body"]
    with session_scope(engine) as s:
        sub = s.query(Submission).filter_by(task_id=tid).one()
        assert (sub.pr_number, sub.branch, sub.submission_dir, sub.pr_state) == (42, f"submission-{PID}", base, "open")
        assert s.get(Problem, PID).local_status == "submitted"
        assert s.get(Task, tid).state == "SUBMITTED"


def test_submit_reuses_existing_own_pr(engine, tmp_path: Path):
    up, fork = bare_repos(tmp_path)
    mirror = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                       url_for=lambda r: str(up) if r == "up" else str(fork))
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    gh = FakeGh(open_prs=[{"number": 7, "url": "u7", "headRefName": f"submission-{PID}",
                           "author": {"login": "example-user"}}])
    assert make_submitter(engine, mirror, gh).submit(tid) == TaskState.SUBMITTED
    assert gh.created == []
    with session_scope(engine) as s:
        assert s.query(Submission).filter_by(task_id=tid).one().pr_number == 7


def test_submit_aborts_when_solved_or_foreign_pr(engine, tmp_path: Path):
    pid2 = "00000000002"
    seed_problems(engine, [PID, pid2], foreign={pid2: [{"number": 3, "url": "u3", "author": "bob"}]})
    t1 = ready_task(engine, make_workspace(tmp_path, PID), PID)
    t2 = ready_task(engine, make_workspace(tmp_path, pid2), pid2)
    with session_scope(engine) as s:
        s.get(Problem, PID).upstream_status = "proven"
    assert make_submitter(engine, None, FakeGh()).submit(t1) == TaskState.ABORTED
    assert make_submitter(engine, None, FakeGh()).submit(t2) == TaskState.ABORTED
    with session_scope(engine) as s:
        assert s.get(Problem, PID).local_status == "solved_upstream"
        assert s.get(Problem, pid2).local_status == "available"


def test_submit_defers_on_rate_limit_and_push_failure(engine, tmp_path: Path):
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    rs = RedisState(fakeredis.FakeRedis())
    rs.pr_rate_allow(1, NOW.timestamp())
    limited = make_submitter(engine, BrokenMirror(tmp_path / "m"), FakeGh(), settings(max_prs_per_hour=1), rs)
    assert limited.submit(tid) == TaskState.READY_TO_SUBMIT
    assert make_submitter(engine, BrokenMirror(tmp_path / "m"), FakeGh()).submit(tid) == TaskState.READY_TO_SUBMIT
    with session_scope(engine) as s:
        types = {e.type for e in s.query(Event).filter_by(task_id=tid)}
        assert {"pr_rate_limited", "submit_failed"} <= types
        t = s.get(Task, tid)
        assert t.state == "READY_TO_SUBMIT" and t.resume_after is not None
