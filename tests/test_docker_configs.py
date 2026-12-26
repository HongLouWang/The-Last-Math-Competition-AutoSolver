
import subprocess
from pathlib import Path

from tlmc.config import repo_root


def test_supervisord_conf_has_no_hardcoded_personal_paths():
    conf = (repo_root() / "docker" / "supervisord.conf").read_text(encoding="utf-8")
    assert "/The-Last-Math-Competition-AutoSolver" not in conf
    assert "/root" not in conf
    assert "%(ENV_TLMC_ROOT)s" in conf
    assert "%(ENV_TLMC_VAR_DIR)s" in conf
    assert "[program:pr-rework]" in conf
    assert "command=tlmc run pr-rework" in conf
    assert "[program:control]" in conf
    assert "command=tlmc run control" in conf
    assert "8021" not in conf


def test_dockerignore_excludes_local_secrets_and_runtime_state():
    lines = {
        line.strip()
        for line in (repo_root() / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required in (
        "config.json",
        "SK/*",
        "!SK/sk.json.example",
        "var/",
        "AGENTS.local.md",
        ".git/",
        ".env",
        "!.env.example",
        "The-Last-Math-Competition-AutoSolver-Terminal/",
    ):
        assert required in lines, f"{required} missing from .dockerignore"


def test_compose_has_init_and_loopback_postgres_binding():
    compose = (repo_root() / "compose.yaml").read_text(encoding="utf-8")
    assert "init: true" in compose
    assert "127.0.0.1:" in compose
    assert "TLMC_AUTOSTART: ${TLMC_AUTOSTART:-0}" in compose
    assert "TLMC_CONTROL_HMAC_KEY: ${TLMC_CONTROL_HMAC_KEY:-}" in compose
    assert "PGDATA: /var/lib/postgresql/data/pgdata" in compose


def test_standalone_infra_and_app_compose_files():
    root = repo_root()
    infra = (root / "docker" / "infra" / "compose.yaml").read_text(encoding="utf-8")
    assert "127.0.0.1:${TLMC_PG_PORT:-5432}:5432" in infra
    assert "127.0.0.1:${TLMC_REDIS_PORT:-6379}:6379" in infra
    assert "PGDATA: /var/lib/postgresql/data/pgdata" in infra

    app_compose = (root / "docker" / "compose.app.yaml").read_text(encoding="utf-8")
    assert "depends_on:" not in app_compose
    assert "TLMC_PG_URL:" in app_compose
    assert "TLMC_PG_HOST:" in app_compose
    assert "TLMC_REDIS_URL:" in app_compose
    assert "TLMC_REDIS_HOST:" in app_compose
    assert "TLMC_CONTROL_HMAC_KEY: ${TLMC_CONTROL_HMAC_KEY:-}" in app_compose

    dash_compose = (root / "docker" / "compose.dashboard.yaml").read_text(encoding="utf-8")
    assert "FRONTEND_BACKEND_UPSTREAM:" in dash_compose
    assert "TLMC_CONTROL_HMAC_KEY: ${TLMC_CONTROL_HMAC_KEY:-}" in dash_compose
    assert "DASHBOARD_ACCESS_KEY_HASH: ${DASHBOARD_ACCESS_KEY_HASH:-}" in dash_compose
    assert "127.0.0.1:${DASHBOARD_PORT:-8011}:8011" in dash_compose
    assert "127.0.0.1:${FRONTEND_PORT:-8012}:8012" in dash_compose

    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "TLMC_PG_URL=" in env_example
    assert "TLMC_REDIS_URL=" in env_example
    assert "TLMC_AUTOSTART=0" in env_example
    assert "TLMC_CODING_AGENTS=all" in env_example


def test_dockerfile_and_compose_wire_coding_agents_install():
    root = repo_root()
    dockerfile = (root / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:22-bookworm-slim AS node-runtime" in dockerfile
    assert "ARG TLMC_CODING_AGENTS=all" in dockerfile
    assert "docker/install-coding-agents.sh" in dockerfile
    assert '/usr/local/bin/tlmc-install-coding-agents "${TLMC_CODING_AGENTS}"' in dockerfile

    compose = (root / "compose.yaml").read_text(encoding="utf-8")
    assert "TLMC_CODING_AGENTS: ${TLMC_CODING_AGENTS:-all}" in compose

    app_compose = (root / "docker" / "compose.app.yaml").read_text(encoding="utf-8")
    assert "TLMC_CODING_AGENTS: ${TLMC_CODING_AGENTS:-all}" in app_compose

    installer = root / "docker" / "install-coding-agents.sh"
    assert installer.is_file()
    res_none = subprocess.run(
        ["bash", str(installer), "none"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_none.returncode == 0, res_none.stderr
    assert "Skipping CodingAgent CLI installation" in res_none.stdout

    res_bad = subprocess.run(
        ["bash", str(installer), "unknown_cli"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode == 2
    assert "Unsupported coding agent" in res_bad.stderr


def test_deploy_script_dry_run_modes():
    script = repo_root() / "scripts" / "deploy.sh"
    assert script.is_file()

    def _run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), "--dry-run", *args],
            cwd=repo_root(),
            capture_output=True,
            text=True,
            check=False,
        )

    res_infra = _run("--infra-only")
    assert res_infra.returncode == 0, res_infra.stderr
    assert "mode=infra-only" in res_infra.stdout
    assert str(Path("docker/infra/compose.yaml")) in res_infra.stdout

    res_ext = _run("--external-db", "--no-dashboard", "--pg-url", "postgresql://u:pw@h:5432/db", "--redis-url", "redis://h:6379/0")
    assert res_ext.returncode == 0, res_ext.stderr
    assert "mode=external-db" in res_ext.stdout
    assert str(Path("docker/compose.app.yaml")) in res_ext.stdout

    res_all = _run("--no-dashboard", "--demo")
    assert res_all.returncode == 0, res_all.stderr
    assert "mode=all-in-one" in res_all.stdout
    assert "demo --real-toolchain --clean" in res_all.stdout
