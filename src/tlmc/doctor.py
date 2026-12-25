"""Workspace bootstrap (`tlmc init`) and environment diagnostics (`tlmc doctor`)."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import redis
from sqlalchemy import text

from tlmc.accounts.crypto import generate_master_key
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.config import Secrets, Settings, load_secrets, load_settings, repo_root, secrets_path, settings_path
from tlmc.db.models import SCHEMA
from tlmc.db.session import make_engine
from tlmc.isolation import available_fs_sandbox
from tlmc.paths import var_dir
from tlmc.proc import Runner, run_cmd

Status = Literal["OK", "WARN", "FAIL"]


@dataclass(frozen=True)
class InitResult:
    config_path: Path
    config_created: bool
    secrets_path: Path
    secrets_created: bool
    var_path: Path


@dataclass(frozen=True)
class CheckRow:
    name: str
    status: Status
    detail: str
    hint: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def init_workspace(
    root: Path | None = None,
    *,
    github_id: str | None = None,
    fork_repo: str | None = None,
    pg_url: str | None = None,
    redis_url: str | None = None,
    force: bool = False,
) -> InitResult:
    """Create safe default ``config.json``, ``SK/sk.json`` (0600), and ``var/`` skeleton."""
    base = root or repo_root()
    tpl_root = base if (base / "config.example.json").is_file() else _package_root()

    cfg_dst = base / "config.json"
    cfg_created = False
    if force or not cfg_dst.exists():
        cfg_src = tpl_root / "config.example.json"
        data = json.loads(cfg_src.read_text(encoding="utf-8"))
        if github_id:
            data["github_id"] = github_id
            data["fork_repo"] = fork_repo or f"{github_id}/The-Last-Math-Competition"
        elif fork_repo:
            data["fork_repo"] = fork_repo
        data["dry_run"] = True
        data.setdefault("submit", {})["mode"] = "manual"
        cfg_dst.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        cfg_created = True

    sk_dst = base / "SK" / "sk.json"
    sk_created = False
    if force or not sk_dst.exists():
        sk_src = tpl_root / "SK" / "sk.json.example"
        sk_data = json.loads(sk_src.read_text(encoding="utf-8"))
        if pg_url and pg_url.strip():
            sk_data["pg_url"] = pg_url.strip()
        if redis_url and redis_url.strip():
            sk_data["redis_url"] = redis_url.strip()
        sk_data["account_master_key"] = generate_master_key()
        atomic_write_0600(sk_dst, json.dumps(sk_data, indent=2) + "\n")
        sk_created = True

    vdir = base / "var"
    (vdir / "logs").mkdir(parents=True, exist_ok=True)
    return InitResult(cfg_dst, cfg_created, sk_dst, sk_created, vdir)


def _expected_alembic_head() -> str | None:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        ini = repo_root() / "alembic.ini"
        if not ini.is_file():
            ini = _package_root() / "alembic.ini"
        if not ini.is_file():
            return None
        return ScriptDirectory.from_config(Config(str(ini))).get_current_head()
    except Exception:
        return None


def _default_pg_probe(pg_url: str) -> CheckRow:
    try:
        eng = make_engine(pg_url)
        try:
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
                rev = conn.execute(
                    text(
                        "SELECT to_regclass(:tbl)"
                    ),
                    {"tbl": f"{SCHEMA}.alembic_version"},
                ).scalar()
                if not rev:
                    return CheckRow(
                        "postgres",
                        "FAIL",
                        f"connected, but schema {SCHEMA}.alembic_version is missing",
                        "run `tlmc db upgrade`",
                    )
                current = conn.execute(text(f'SELECT version_num FROM "{SCHEMA}".alembic_version')).scalar()
                head = _expected_alembic_head()
                if head and current != head:
                    return CheckRow(
                        "postgres",
                        "FAIL",
                        f"connected, revision={current} (expected {head})",
                        "run `tlmc db upgrade`",
                    )
                return CheckRow("postgres", "OK", f"connected (alembic revision={current})")
        finally:
            eng.dispose()
    except Exception as exc:
        if "CHANGE_ME" in pg_url:
            return CheckRow(
                "postgres",
                "FAIL",
                f"connection failed (placeholder password in pg_url): {exc}",
                "replace CHANGE_ME in SK/sk.json or set TLMC_PG_URL (or TLMC_PG_HOST/...)",
            )
        return CheckRow("postgres", "FAIL", f"connection failed: {exc}", "verify pg_url / TLMC_PG_URL and PostgreSQL service")


def _default_redis_probe(redis_url: str) -> CheckRow:
    try:
        client = redis.Redis.from_url(redis_url, socket_connect_timeout=5, socket_timeout=5)
        try:
            client.ping()
            lua_ok = client.eval("return 1", 0)
            if lua_ok != 1:
                return CheckRow("redis", "FAIL", f"unexpected Lua EVAL result: {lua_ok!r}", "check Redis server")
            return CheckRow("redis", "OK", "PING + Lua EVAL ok")
        finally:
            client.close()
    except Exception as exc:
        if "CHANGE_ME" in redis_url:
            return CheckRow(
                "redis",
                "FAIL",
                f"connection failed (placeholder password in redis_url): {exc}",
                "replace CHANGE_ME in SK/sk.json or set TLMC_REDIS_URL (or TLMC_REDIS_HOST/...)",
            )
        return CheckRow("redis", "FAIL", f"connection failed: {exc}", "verify redis_url / TLMC_REDIS_URL and Redis service")


def run_doctor(
    *,
    offline: bool = False,
    require_toolchain: bool = False,
    which_fn: Callable[[str], str | None] = shutil.which,
    run_fn: Runner = run_cmd,
    pg_probe: Callable[[str], CheckRow] | None = None,
    redis_probe: Callable[[str], CheckRow] | None = None,
) -> list[CheckRow]:
    """Run non-destructive environment checks for TLMC AutoSolver."""
    rows: list[CheckRow] = []

    # 1. Python
    ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 12):  # noqa: UP036
        rows.append(CheckRow("python", "OK", ver))
    else:
        rows.append(CheckRow("python", "FAIL", ver, "Python >= 3.12 is required"))

    # 2. Settings
    settings: Settings | None = None
    try:
        settings = load_settings()
        cfg_note = f"{settings_path()} (dry_run={settings.dry_run}, submit.mode={settings.submit.mode})"
        if not settings.dry_run and settings.submit.mode == "auto":
            rows.append(CheckRow("config", "WARN", cfg_note, "auto-submission is enabled; verify this is intentional"))
        else:
            rows.append(CheckRow("config", "OK", cfg_note))
    except Exception as exc:
        rows.append(CheckRow("config", "FAIL", str(exc), "run `tlmc init` or copy config.example.json to config.json"))

    # 3. Secrets
    secrets: Secrets | None = None
    try:
        secrets = load_secrets()
        sk_file = secrets_path()
        if sk_file.is_file():
            mode = sk_file.stat().st_mode & 0o777
            if mode & 0o077:
                rows.append(
                    CheckRow(
                        "secrets",
                        "WARN",
                        f"loaded from {sk_file} (mode {oct(mode)})",
                        f"restrict permissions: chmod 600 {sk_file}",
                    )
                )
            else:
                rows.append(CheckRow("secrets", "OK", f"loaded from {sk_file} (mode 0600)"))
        else:
            rows.append(CheckRow("secrets", "OK", "loaded from environment variables"))
    except Exception as exc:
        rows.append(CheckRow("secrets", "FAIL", str(exc), "run `tlmc init` or set TLMC_PG_URL & TLMC_REDIS_URL"))

    # 4-5. PostgreSQL & Redis
    if secrets is not None:
        rows.append((pg_probe or _default_pg_probe)(secrets.pg_url.get_secret_value()))
        rows.append((redis_probe or _default_redis_probe)(secrets.redis_url.get_secret_value()))
    else:
        rows.append(CheckRow("postgres", "FAIL", "skipped (secrets unavailable)", "fix secrets first"))
        rows.append(CheckRow("redis", "FAIL", "skipped (secrets unavailable)", "fix secrets first"))

    # 6. Core system binaries
    missing_sys = [b for b in ("git", "zstd") if not which_fn(b)]
    if missing_sys:
        rows.append(CheckRow("system_bins", "FAIL", f"missing: {', '.join(missing_sys)}", "install missing binaries"))
    else:
        rows.append(CheckRow("system_bins", "OK", "git, zstd found"))

    # 7. Lean toolchain
    tc_fail_status: Status = "FAIL" if require_toolchain else "WARN"
    missing_lean = [b for b in ("elan", "lake", "lean") if not which_fn(b)]
    if missing_lean:
        rows.append(
            CheckRow(
                "lean",
                tc_fail_status,
                f"missing: {', '.join(missing_lean)}",
                "install elan or run inside the Docker image",
            )
        )
    else:
        detail = "elan, lake, lean found"
        if settings is not None:
            r = run_fn(["elan", "toolchain", "list"], cwd=repo_root(), timeout_s=15)
            want = settings.lean.toolchain.strip()
            candidates = {want, want.replace(":v", ":")}
            installed = r.stdout.strip()
            if r.returncode == 0 and not any(c in installed for c in candidates):
                rows.append(
                    CheckRow(
                        "lean",
                        tc_fail_status,
                        f"toolchain {want!r} not in elan list ({installed or 'empty'})",
                        f"run `elan toolchain install {want}`",
                    )
                )
            else:
                rows.append(CheckRow("lean", "OK", f"{detail} ({want})"))
        else:
            rows.append(CheckRow("lean", "OK", detail))

    # 8. LaTeX toolchain
    missing_tex = [b for b in ("latexmk", "pdflatex") if not which_fn(b)]
    if missing_tex:
        rows.append(
            CheckRow(
                "latex",
                tc_fail_status,
                f"missing: {', '.join(missing_tex)}",
                "install texlive + latexmk or run inside the Docker image",
            )
        )
    else:
        rows.append(CheckRow("latex", "OK", "latexmk, pdflatex found"))

    # 9. GitHub CLI
    if not which_fn("gh"):
        rows.append(CheckRow("gh", "WARN", "gh CLI not found", "install GitHub CLI for sync/submit"))
    elif offline:
        rows.append(CheckRow("gh", "OK", "gh found (auth check skipped: --offline)"))
    else:
        env = os.environ.copy()
        if secrets and secrets.github_token:
            env["GH_TOKEN"] = secrets.github_token.get_secret_value()
        r = run_fn(["gh", "auth", "status"], cwd=repo_root(), timeout_s=15, env=env)
        if r.returncode == 0:
            rows.append(CheckRow("gh", "OK", "gh authenticated"))
        else:
            rows.append(CheckRow("gh", "WARN", "gh not authenticated", "set github_token / TLMC_GITHUB_TOKEN or run `gh auth login`"))

    # 10. Configured Agent CLIs
    cli_binaries: dict[str, tuple[str, ...]] = {"claudecode": ("claude", "claudecode")}
    if settings is not None:
        clis = sorted({spec.cli for chain in (settings.triage.chain(), settings.prover.chain(), settings.reviewer.chain()) for spec in chain})
        missing_clis = [c for c in clis if not any(which_fn(b) for b in cli_binaries.get(c, (c,)))]
        if missing_clis:
            rows.append(
                CheckRow(
                    "agent_clis",
                    "WARN",
                    f"missing configured CLI(s): {', '.join(missing_clis)}",
                    "install the CLI(s) or use `tlmc demo` to test without paid accounts",
                )
            )
        else:
            rows.append(CheckRow("agent_clis", "OK", f"found: {', '.join(clis)}"))

    # 11. Isolation configuration & sandbox backend
    if settings is not None:
        iso = settings.isolation
        if not iso.enabled:
            rows.append(CheckRow("isolation", "WARN", "disabled in config.json", "set isolation.enabled=true to isolate agent runs"))
        else:
            sb_backend = available_fs_sandbox()
            blocked_n = len(settings.effective_blocked_urls())
            detail = (
                f"triage={iso.triage}, resolve={iso.resolve}, fs={iso.filesystem} "
                f"(backend={sb_backend or 'none'}), net={iso.network} (blocked_urls={blocked_n})"
            )
            if iso.filesystem and sb_backend is None:
                rows.append(
                    CheckRow(
                        "isolation",
                        "WARN",
                        detail,
                        "install bubblewrap (Linux) or run on macOS with sandbox-exec for OS filesystem isolation",
                    )
                )
            else:
                rows.append(CheckRow("isolation", "OK", detail))

    # 12. Runtime var dir writable
    vdir = var_dir()
    try:
        vdir.mkdir(parents=True, exist_ok=True)
        rows.append(CheckRow("var_dir", "OK", str(vdir)))
    except OSError as exc:
        rows.append(CheckRow("var_dir", "FAIL", f"not writable: {exc}", "check TLMC_VAR_DIR permissions"))

    return rows


def has_failures(rows: list[CheckRow]) -> bool:
    return any(r.status == "FAIL" for r in rows)


def format_doctor_report(rows: list[CheckRow]) -> str:
    lines = []
    for r in rows:
        line = f"[{r.status:4s}] {r.name:12s} {r.detail}"
        if r.hint:
            line += f"\n{'':19s}hint: {r.hint}"
        lines.append(line)
    return "\n".join(lines)
