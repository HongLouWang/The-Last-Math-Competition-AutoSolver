from pathlib import Path

from tlmc.config import repo_root


def test_supervisord_conf_has_no_hardcoded_personal_paths():
    conf = (repo_root() / "docker" / "supervisord.conf").read_text(encoding="utf-8")
    assert "/The-Last-Math-Competition-AutoResolver" not in conf
    assert "/root" not in conf
    assert "%(ENV_TLMC_ROOT)s" in conf
    assert "%(ENV_TLMC_VAR_DIR)s" in conf


def test_dockerignore_excludes_local_secrets_and_runtime_state():
    lines = {
        line.strip()
        for line in (repo_root() / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required in ("config.json", "SK/*", "!SK/sk.json.example", "var/", "AGENTS.local.md", ".git/"):
        assert required in lines, f"{required} missing from .dockerignore"


def test_compose_has_init_and_loopback_postgres_binding():
    compose = (repo_root() / "compose.yaml").read_text(encoding="utf-8")
    assert "init: true" in compose
    assert "127.0.0.1:" in compose
    assert "TLMC_AUTOSTART: ${TLMC_AUTOSTART:-0}" in compose
