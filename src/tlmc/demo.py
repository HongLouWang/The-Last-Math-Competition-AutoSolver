"""Self-contained zero-account end-to-end demonstration (`tlmc demo`)."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import redis
from sqlalchemy import Engine, select, text

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountLease, AccountRecord, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import AgentRequest, AgentResult, AgentRunner
from tlmc.agents.fake import FakeAgentRunner, ok_result
from tlmc.checker import CheckItem, CheckResult, check_layout, run_checks, scan_forbidden
from tlmc.config import Settings, load_secrets, load_settings, repo_root
from tlmc.db.models import Account, Round, Task
from tlmc.db.repo import ProblemSnapshot, create_task, upsert_problems
from tlmc.db.session import create_schema, make_engine, session_scope
from tlmc.paths import var_dir
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.states import TaskState
from tlmc.worker import Worker, WorkerDeps

DEMO_SCHEMA = "tlmc_demo"
DEMO_PROBLEM_ID = "00000000001"
DEMO_STATEMENT = (
    "# 00000000001\n\n"
    "**English.** Definition: Let `n` be a natural number. "
    "Conjecture: For every natural number `n`, `n + 0 = n`. (synthetic demo conjecture)\n"
)
DEMO_RULES = "## Rules\n\nProvide a Lean 4 proof with no `sorry` or extra axioms and a LaTeX report.\n"
DEMO_LEAN_BAD = "theorem demo_main : ∀ n : Nat, n + 0 = n := by\n  intro n\n  sorry\n"
DEMO_LEAN_GOOD = "theorem demo_main : ∀ n : Nat, n + 0 = n := by\n  intro n\n  exact Nat.add_zero n\n"
DEMO_REPORT_TEX = r"""\documentclass[11pt]{article}
\usepackage{amsmath,amssymb,amsthm}
\usepackage[margin=1in]{geometry}
\title{Conjecture 00000000001: Proof (Demo)}
\author{tlmc-demo}
\date{\today}
\begin{document}
\maketitle
\section{Statement}
For every natural number $n$, $n + 0 = n$.
\section{Formalization}
Encoded in \texttt{Main.lean} as \texttt{demo\_main}.
\section{Proof}
Immediate by \texttt{Nat.add\_zero}.
\end{document}
"""


@dataclass(frozen=True)
class DemoSummary:
    schema: str
    task_id: uuid.UUID
    final_state: TaskState
    rounds: int
    round_statuses: list[str]
    workspace_path: Path
    review_sandbox_path: Path
    real_toolchain: bool


class _DemoAdapter:
    """Zero-network ProviderAdapter for synthetic demo accounts."""

    def __init__(self, provider: str):
        self.provider = provider

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict) -> dict[str, Path]:
        home.mkdir(parents=True, exist_ok=True)
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict) -> dict | None:
        return None

    def build_env(self, home: Path | None, creds: dict, base_env: dict[str, str], **_kw) -> dict[str, str]:
        return dict(base_env)

    def compatible_coding_agents(self, creds: dict, metadata: dict | None = None) -> frozenset[str]:
        if self.provider == "agy":
            return frozenset({"agy"})
        return frozenset({"zcode", "opencode", "mcode"})

    def build_runtime_overlay(self, creds: dict, metadata: dict | None = None):
        return None

    def infer_expiry(self, creds: dict) -> datetime | None:
        return None

    def infer_subject(self, creds: dict) -> str | None:
        return f"demo@{self.provider}"

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict,
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        return RefreshOutcome(refreshed=False)

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict) -> list[QuotaReading]:
        return [QuotaReading(self.provider, "5h", 1.0, None), QuotaReading(self.provider, "weekly", 1.0, None)]


def create_demo_lean_template(dst: Path, toolchain: str) -> Path:
    """Create a minimal zero-Mathlib Lean 4 template so real `lake build` needs no network."""
    if dst.exists():
        shutil.rmtree(dst)
    (dst / ".lake" / "packages").mkdir(parents=True)
    (dst / "lean-toolchain").write_text(toolchain.strip() + "\n", encoding="utf-8")
    (dst / "lakefile.toml").write_text(
        'name = "TlmcDemo"\ndefaultTargets = ["Main"]\n\n[[lean_lib]]\nname = "Main"\n',
        encoding="utf-8",
    )
    (dst / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packagesDir": ".lake/packages",
                "packages": [],
                "name": "TlmcDemo",
                "lakeDir": ".lake",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return dst


def _prover_round_1(req: AgentRequest) -> AgentResult:
    sub = req.cwd / "submission"
    (sub / "lean" / "Main.lean").write_text(DEMO_LEAN_BAD, encoding="utf-8")
    (sub / "report.tex").write_text(DEMO_REPORT_TEX, encoding="utf-8")
    (req.cwd / "result.json").write_text(
        json.dumps({"verdict": "proved", "main_theorem": "demo_main"}),
        encoding="utf-8",
    )
    return ok_result("zcode", session_id="demo-prover-sess-1")


def _prover_round_2(req: AgentRequest) -> AgentResult:
    if "[check]" not in req.prompt or "sorry" not in req.prompt:
        raise AssertionError("expected deterministic check feedback mentioning `sorry` in round 2 prompt")
    sub = req.cwd / "submission"
    (sub / "lean" / "Main.lean").write_text(DEMO_LEAN_GOOD, encoding="utf-8")
    (sub / "report.tex").write_text(DEMO_REPORT_TEX, encoding="utf-8")
    (req.cwd / "result.json").write_text(
        json.dumps({"verdict": "proved", "main_theorem": "demo_main"}),
        encoding="utf-8",
    )
    return ok_result("zcode", session_id="demo-prover-sess-1")


def _reviewer_approve(req: AgentRequest) -> AgentResult:
    if (req.cwd / "result.json").exists():
        raise AssertionError("review sandbox leaked prover result.json")
    if not (req.cwd / "submission" / "lean" / "Main.lean").is_file():
        raise AssertionError("review sandbox missing submission/lean/Main.lean")
    verdict = {
        "pass": True,
        "compiled": True,
        "semantic_match": True,
        "format_ok": True,
        "issues": [],
        "summary": "Demo proof verified: Main.lean proves demo_main without sorry or extra axioms.",
    }
    return ok_result("agy", session_id=f"demo-review-{uuid.uuid4().hex[:6]}", text=json.dumps(verdict))


def _fast_checker(ws: Path, main_theorem: str) -> CheckResult:
    """Real forbidden-token + layout checks with simulated Lean/LaTeX compilation."""
    sub, lean = ws / "submission", ws / "submission" / "lean"
    res = CheckResult()
    hits = scan_forbidden(lean)
    res.items.append(CheckItem("forbidden_tokens", not hits, "\n".join(hits)))
    if hits:
        res.items.append(CheckItem("lake_build", False, "skipped due to forbidden token"))
        return res
    # Simulate successful PDF generation so real check_layout() validates every required file.
    (sub / "report.pdf").write_bytes(b"%PDF-1.4\n% synthetic demo pdf\n")
    res.items.append(CheckItem("lake_build", True, f"simulated build ok for {main_theorem}"))
    res.items.append(CheckItem("axioms", True, "axioms: []"))
    res.items.append(CheckItem("latex", True, "simulated latexmk ok"))
    layout = check_layout(sub)
    res.items.append(CheckItem("layout", not layout, "\n".join(layout)))
    res.items.append(CheckItem("scripts", True, "no scripts/verify"))
    return res


def run_demo_with_deps(
    engine: Engine,
    redis_state: RedisState,
    settings: Settings,
    demo_root: Path,
    *,
    schema: str = DEMO_SCHEMA,
    real_toolchain: bool = False,
) -> DemoSummary:
    """Execute a full 2-round Worker demo inside an isolated workspace and DB schema."""
    demo_settings = settings.model_copy(
        update={
            "dry_run": True,
            "pause": "none",
            "submit": settings.submit.model_copy(update={"mode": "manual"}),
        }
    )
    if demo_root.exists():
        shutil.rmtree(demo_root)
    demo_root.mkdir(parents=True, exist_ok=True)
    tpl = create_demo_lean_template(demo_root / "lean-template", demo_settings.lean.toolchain)

    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    digest = hashlib.sha256(DEMO_STATEMENT.encode("utf-8")).hexdigest()
    with session_scope(engine) as s:
        seed_builtin_routing(s)
        for name, prov_id, auth_method, creds in (
            ("demo-zai", "zai_sub", "coding_plan_key", {"api_key": "demo-zai-key"}),
            ("demo-agy", "agy", "cli_oauth", {"refresh_token": "demo-agy-token"}),
        ):
            if s.scalar(select(Account).where(Account.name == name)) is None:
                aid = uuid.uuid4()
                enc, sha = ring.encrypt_json(aid, prov_id, creds)
                s.add(
                    Account(
                        id=aid,
                        name=name,
                        provider_id=prov_id,
                        auth_method=auth_method,
                        encrypted_credentials=enc,
                        credentials_sha256=sha,
                    )
                )
        upsert_problems(
            s,
            [ProblemSnapshot(DEMO_PROBLEM_ID, DEMO_STATEMENT, digest, "open", None, [])],
            datetime.now(UTC),
        )
        tid = create_task(s, DEMO_PROBLEM_ID).id

    cache = RoutingSnapshotCache(engine, redis_state)
    pool = AccountPool(
        engine,
        lambda: demo_settings,
        redis_state,
        ring,
        demo_root / "sandboxes",
        routing_cache=cache,
        adapter_resolver=lambda prov: _DemoAdapter(prov.id),
    )
    prover_runner = FakeAgentRunner("zcode", [_prover_round_1, _prover_round_2])
    reviewer_runner = FakeAgentRunner("agy", [_reviewer_approve])

    def _runner_factory(lease: AccountLease, *, role: str = "prover", **_kw) -> AgentRunner:
        return reviewer_runner if role == "reviewer" else prover_runner

    checker = (
        (lambda ws, thm: run_checks(ws, thm, demo_settings, redis_state))
        if real_toolchain
        else _fast_checker
    )
    deps = WorkerDeps(
        engine=engine,
        settings_fn=lambda: demo_settings,
        redis_state=redis_state,
        checker=checker,
        submitter=None,
        lean_template=tpl,
        runs_base=demo_root / "runs",
        reviews_base=demo_root / "reviews",
        archive_base=demo_root / "archive",
        rules_md=DEMO_RULES,
        account_pool=pool,
        runner_factory=_runner_factory,
        heartbeat_s=0.2,
    )
    final_state = Worker(tid, deps).run()
    with session_scope(engine) as s:
        task = s.get(Task, tid)
        rounds = list(s.scalars(select(Round).where(Round.task_id == tid).order_by(Round.n)))
        round_statuses = [r.status for r in rounds]
        ws_path = Path(task.workspace_path)
    return DemoSummary(
        schema=schema,
        task_id=tid,
        final_state=final_state,
        rounds=len(rounds),
        round_statuses=round_statuses,
        workspace_path=ws_path,
        review_sandbox_path=demo_root / "reviews" / str(tid) / f"round-{len(rounds)}",
        real_toolchain=real_toolchain,
    )


def run_demo(*, real_toolchain: bool = False, clean: bool = False) -> DemoSummary:
    """Bootstrap isolated PostgreSQL schema `tlmc_demo`, run the 2-round demo, and optionally drop it."""
    try:
        settings = load_settings()
    except FileNotFoundError:
        settings = load_settings(repo_root() / "config.example.json")
    secrets = load_secrets()

    eng = make_engine(secrets.pg_url.get_secret_value(), schema=DEMO_SCHEMA)
    rclient = redis.Redis.from_url(secrets.redis_url.get_secret_value(), socket_timeout=10, socket_connect_timeout=5)
    try:
        with eng.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{DEMO_SCHEMA}" CASCADE'))
        create_schema(eng, DEMO_SCHEMA)
        rs = RedisState(rclient, prefix="tlmc:demo:")
        summary = run_demo_with_deps(
            eng,
            rs,
            settings,
            var_dir() / "demo",
            schema=DEMO_SCHEMA,
            real_toolchain=real_toolchain,
        )
        if clean:
            with eng.begin() as conn:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{DEMO_SCHEMA}" CASCADE'))
            shutil.rmtree(var_dir() / "demo", ignore_errors=True)
        return summary
    finally:
        rclient.close()
        eng.dispose()
