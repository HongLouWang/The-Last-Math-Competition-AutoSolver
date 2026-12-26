import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import FakeSpawner, new_task, seed_problems
from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountLease, AccountRecord, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.checker import CheckItem, CheckResult
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import TaskState
from tlmc.worker import Worker, WorkerDeps

pytestmark = pytest.mark.integration

PASS_VERDICT = json.dumps({"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"})
REJECT_VERDICT = json.dumps({"pass": False, "compiled": True, "semantic_match": False, "format_ok": True,
                             "issues": [{"severity": "major", "location": "Main.lean", "description": "gap", "fix_hint": "fix"}],
                             "summary": "gap"})


class StubAdapter:
    def __init__(self, provider: str):
        self.provider = provider

    def compatible_coding_agents(self, creds: dict, metadata: dict | None = None) -> set[str]:
        return {"zai": {"zcode"}, "codex_sub": {"codex"}, "agy": {"agy"}}.get(self.provider, set())

    def watched_files(self, home: Path):
        return {}

    def materialize(self, home: Path, creds: dict):
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict):
        return None

    def build_env(self, home, creds, base_env):
        return {**base_env, "STUB_PROV": self.provider}

    def infer_expiry(self, creds):
        return None

    def infer_subject(self, creds):
        return "stub"

    def refresh_if_needed(self, account: AccountRecord, home, creds, now, lead_s=900, force=False):
        return RefreshOutcome(False, creds, None, "stub")

    def probe_quota(self, account: AccountRecord, home, creds):
        now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
        return [
            QuotaReading(self.provider, "5h", 0.9, now + timedelta(hours=3)),
            QuotaReading(self.provider, "weekly", 0.9, now + timedelta(days=3)),
        ]


def _seed_account(engine, ring, name: str, provider: str, roles: list[str], priority: int = 10):
    with session_scope(engine) as s:
        a = Account(name=name, provider=provider, roles=roles, priority=priority, max_concurrent=2,
                    encrypted_credentials="", credentials_sha256="")
        s.add(a)
        s.flush()
        env, sha = ring.encrypt_json(a.id, provider, {"token": name})
        a.encrypted_credentials, a.credentials_sha256 = env, sha
        return a.id


def test_sticky_prover_distinct_reviewer_and_pinned_pause(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    raw_cfg = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    raw_cfg["dry_run"] = True
    raw_cfg["triage"]["enabled"] = False
    raw_cfg["prover"] = {"cli": "codex", "model": "gpt-5.4", "effort": "high", "timeout_hours": 1}
    raw_cfg["reviewer"] = {
        "cli": "codex", "model": "gpt-5.4", "effort": "high", "timeout_hours": 1,
        "fallbacks": [{"cli": "agy", "model": "gemini-4-carbon-high"}],
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(raw_cfg), encoding="utf-8")
    settings = load_settings(cfg_path)

    adapters = {p: StubAdapter(p) for p in ("zai", "agy", "codex_sub", "github")}
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sandboxes")

    codex_a1 = _seed_account(engine, ring, "codex-1", "codex_sub", ["prover", "reviewer"], priority=10)
    _seed_account(engine, ring, "codex-2", "codex_sub", ["prover", "reviewer"], priority=20)
    agy_r1 = _seed_account(engine, ring, "agy-1", "agy", ["reviewer"], priority=10)

    seed_problems(engine, ["00000000001"])
    tid = new_task(engine, "00000000001")
    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml", "lake-manifest.json"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    # Round 1: prover (codex-1) succeeds -> reviewer rejects (must skip codex-* and pick agy-1!)
    # Round 2: prover must stick to codex-1 with resume_session="thr_round1", then hits quota -> PAUSED_QUOTA
    seen_leases: list[tuple[str, str, str | None]] = []

    def make_runner(lease: AccountLease):
        def step(req):
            seen_leases.append((req.role, lease.account.name, req.resume_session))
            if req.role == "prover" and req.resume_session is None:
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P1.main"}))
                return ok_result(lease.provider, session_id="thr_round1")
            if req.role == "reviewer":
                return ok_result(lease.provider, session_id="conv_rev1", text=REJECT_VERDICT)
            return fail_result(lease.provider, FailureKind.quota, code="codex_quota",
                               reset_at=utcnow() + timedelta(hours=2), session_id="thr_round1")
        return FakeAgentRunner(lease.provider, [step])

    deps = WorkerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        prover=FakeAgentRunner("zcode", []), reviewer=FakeAgentRunner("agy", []),
        quota=None, account_pool=pool, runner_factory=make_runner,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None, lean_template=lean_tpl, runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews", archive_base=tmp_path / "archive", rules_md="rules",
    )
    final_state = Worker(tid, deps).run()
    assert final_state == TaskState.PAUSED_QUOTA
    assert seen_leases == [
        ("prover", "codex-1", None),          # Round 1 picked codex-1
        ("reviewer", "agy-1", None),          # Distinct-provider rule skipped codex-1/codex-2 and picked agy-1!
        ("prover", "codex-1", "thr_round1"),  # Round 2 stayed strictly pinned to codex-1 (did NOT hop to codex-2)
    ]

    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert t.prover_account_id == codex_a1
        assert t.prover_provider == "codex_sub"
        assert t.prover_session_id == "thr_round1"
        rnd1 = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd1.reviewer_account_id == agy_r1
        assert rnd1.reviewer_provider == "agy"

    # Even though codex-1 is in quota cooldown, codex-2 is still healthy so Scheduler can dispatch a second problem!
    seed_problems(engine, ["00000000002"])
    spawner = FakeSpawner()
    sched = Scheduler(SchedulerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        quota=None, account_pool=pool, sync_fn=lambda: None, spawner=spawner,
    ))
    rep = sched.tick()
    assert len(rep.dispatched) == 1

    # Meanwhile Resumer keeps task 1 deferred even when resume_after arrives, because its pinned account codex-1 is still in cooldown
    with session_scope(engine) as s:
        s.get(Task, tid).resume_after = utcnow() - timedelta(seconds=1)
    resumer = Resumer(ResumerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        quota=None, account_pool=pool, spawner=spawner,
    ))
    r_rep = resumer.tick()
    assert r_rep["deferred"] == 1
    assert r_rep["resumed"] == 0


def test_reviewer_rate_limit_immediate_failover(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    raw_cfg = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    raw_cfg["dry_run"] = True
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(raw_cfg), encoding="utf-8")
    settings = load_settings(cfg_path)

    adapters = {p: StubAdapter(p) for p in ("zai", "agy", "codex_sub", "github")}
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sandboxes")
    _seed_account(engine, ring, "zcode-1", "zai", ["prover"], priority=10)
    _seed_account(engine, ring, "agy-primary", "agy", ["reviewer"], priority=10)
    agy_backup = _seed_account(engine, ring, "agy-backup", "agy", ["reviewer"], priority=20)

    seed_problems(engine, ["00000000009"])
    tid = new_task(engine, "00000000009")
    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml", "lake-manifest.json"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    attempts: list[str] = []

    def make_runner(lease: AccountLease):
        def step(req):
            attempts.append(f"{req.role}:{lease.account.name}")
            if req.role == "prover":
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P9.main"}))
                return ok_result(lease.provider, session_id="sess_z1")
            if lease.account.name == "agy-primary":
                return fail_result(lease.provider, FailureKind.rate_limit, code="429")
            return ok_result(lease.provider, session_id="conv_ok", text=PASS_VERDICT)
        return FakeAgentRunner(lease.provider, [step])

    deps = WorkerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        prover=FakeAgentRunner("zcode", []), reviewer=FakeAgentRunner("agy", []),
        quota=None, account_pool=pool, runner_factory=make_runner,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None, lean_template=lean_tpl, runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews", archive_base=tmp_path / "archive", rules_md="rules",
    )
    assert Worker(tid, deps).run() == TaskState.READY_TO_SUBMIT
    assert attempts == ["prover:zcode-1", "reviewer:agy-primary", "reviewer:agy-backup"]
    with session_scope(engine) as s:
        rnd = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd.reviewer_account_id == agy_backup
