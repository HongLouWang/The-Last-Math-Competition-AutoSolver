import shutil
from pathlib import Path

import pytest

from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, SyncRun
from tlmc.db.session import session_scope
from tlmc.sync.run import run_sync

pytestmark = pytest.mark.integration
FIX = Path(__file__).parent / "fixtures"


class FakeMirror:
    def __init__(self, path: Path):
        self.path = path
        self.fork_repo = "example-user/The-Last-Math-Competition"

    def ensure(self):
        shutil.copy(FIX / "metadata_sample.csv", self.path / "metadata.csv")
        shutil.copytree(FIX / "conjectures", self.path / "conjectures", dirs_exist_ok=True)

    def fetch_upstream(self):
        return "f" * 40

    def checkout_upstream(self):
        pass


class FakeGh:
    synced = False

    def list_open_prs(self, repo):
        return [{"number": 3, "url": "u", "title": "Proof of 00000000001", "headRefName": "x",
                 "author": {"login": "someone"}, "files": []}]

    def repo_sync(self, fork):
        self.synced = True


def test_run_sync_populates_problems(engine, tmp_path: Path):
    settings = load_settings(repo_root() / "config.example.json")
    gh = FakeGh()
    res = run_sync(engine, settings, FakeMirror(tmp_path), gh)
    assert res.upstream_sha == "f" * 40 and res.counts.new == 2 and gh.synced
    with session_scope(engine) as s:
        p1 = s.get(Problem, "00000000001")
        assert p1.foreign_open_prs[0]["number"] == 3
        assert s.get(Problem, "00000000214").local_status == "solved_upstream"
        assert s.get(SyncRun, res.sync_run_id).finished_at is not None
