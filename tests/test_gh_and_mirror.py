import json
import subprocess
from pathlib import Path

from tlmc.db.session import utcnow
from tlmc.gh import GhClient
from tlmc.git_mirror import GitMirror, mirror_lock
from tlmc.proc import CmdResult


class FakeRunner:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        out = self.outputs.pop(0)
        return CmdResult(args, 0, out, "", False, False, utcnow(), utcnow())


def test_gh_list_and_create_use_token_env():
    fr = FakeRunner([json.dumps([{"number": 5}]), "https://github.com/RSI-Labs/x/pull/77\n"])
    gh = GhClient("tok", runner=fr)
    assert gh.list_open_prs("RSI-Labs/x") == [{"number": 5}]
    assert gh.pr_create("RSI-Labs/x", "HongLouWang:b", "main", "t", "b") == (77, "https://github.com/RSI-Labs/x/pull/77")
    args, kw = fr.calls[0]
    assert args[:3] == ["gh", "pr", "list"] and kw["env"]["GH_TOKEN"] == "tok"


def _git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_mirror_against_local_bare_repos(tmp_path: Path, monkeypatch):
    up = tmp_path / "up.git"
    fork = tmp_path / "fork.git"
    seed = tmp_path / "seed"
    for bare in (up, fork):
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    (seed / "metadata.csv").write_text("id\n")
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    _git(seed, "push", str(up), "main")
    m = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                  url_for=lambda repo: str(up) if repo == "up" else str(fork))
    with mirror_lock(m.path):
        m.ensure()
        sha = m.fetch_upstream()
        m.checkout_upstream()
        assert len(sha) == 40 and (m.path / "metadata.csv").exists()
        m.start_branch("submission-00000000001")
        (m.path / "solutions").mkdir()
        (m.path / "solutions" / "a.txt").write_text("x")
        commit = m.commit_all("Add submission", "HongLouWang <HongLouWang@users.noreply.github.com>")
        m.push("submission-00000000001")
    out = subprocess.run(["git", "--git-dir", str(fork), "rev-parse", "submission-00000000001"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == commit
