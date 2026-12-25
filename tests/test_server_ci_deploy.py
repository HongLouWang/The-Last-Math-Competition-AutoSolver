import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tlmc.config import repo_root

DEPLOY_SCRIPT = repo_root() / "scripts" / "server-ci-deploy.sh"


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "ci-test@example.com")
    _git(path, "config", "user.name", "CI Test")


def _write_fake_docker(bin_dir: Path, log_file: Path, worker_pattern: str = "tlmc-test-worker") -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    docker_sh = bin_dir / "docker"
    docker_sh.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
LOG_FILE={str(log_file)!r}
printf '%s\\n' "$*" >> "$LOG_FILE"
cmd="${{1:-}}"
shift || true
case "$cmd" in
  inspect)
    printf 'true\\n'
    ;;
  exec)
    container="$1"
    shift
    # Expect: env K=V ... bash -c <script>
    if [ "${{1:-}}" = "env" ]; then
      shift
      while [ "$#" -gt 0 ] && [[ "$1" == *=* ]]; do
        shift
      done
    fi
    if [ "${{1:-}}" = "bash" ] && [ "${{2:-}}" = "-c" ]; then
      script="$3"
      if printf '%s' "$script" | grep -q 'pgrep -af'; then
        pgrep -af '{worker_pattern}' || true
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'supervisorctl -c deploy/supervisord.conf pid'; then
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'alembic -c alembic.ini current'; then
        printf '0003 (head)\\n'
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'supervisorctl -c deploy/supervisord.conf stop'; then
        printf 'STOP_DAEMONS\\n' >> "$LOG_FILE"
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'supervisorctl -c deploy/supervisord.conf status'; then
        printf 'tlmc:account-manager RUNNING pid 101, uptime 0:00:05\\n'
        printf 'tlmc:scheduler RUNNING pid 102, uptime 0:00:05\\n'
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'supervisorctl -c deploy/supervisord.conf reread'; then
        printf 'START_DAEMONS\\n' >> "$LOG_FILE"
        exit 0
      fi
      if printf '%s' "$script" | grep -q 'tlmc db upgrade'; then
        printf 'DB_UPGRADE\\n' >> "$LOG_FILE"
        printf 'DOCTOR_OFFLINE\\n' >> "$LOG_FILE"
        exit 0
      fi
      if printf '%s' "$script" | grep -q '.venv/bin/tlmc status'; then
        printf 'effective pause: none\\n'
        exit 0
      fi
      exit 0
    fi
    exit 0
    ;;
  image)
    if [ "${{1:-}}" = "inspect" ]; then
      exit 0
    fi
    exit 0
    ;;
  tag)
    exit 0
    ;;
  compose)
    if [ "${{*: -1}}" = "--tail=80" ]; then
      printf 'mock container logs\\n'
      exit 0
    fi
    exit 0
    ;;
  restart|stop|rm|kill)
    echo "FORBIDDEN DOCKER COMMAND: $cmd $*" >&2
    exit 99
    ;;
  *)
    exit 0
    ;;
esac
""",
        encoding="utf-8",
    )
    docker_sh.chmod(0o755)


def _write_fake_flock(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    flock_sh = bin_dir / "flock"
    flock_sh.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    flock_sh.chmod(0o755)


def _write_fake_curl(bin_dir: Path, fail_flag: Path | None = None) -> None:
    curl_sh = bin_dir / "curl"
    fail_path = str(fail_flag) if fail_flag is not None else ""
    curl_sh.write_text(
        f"""#!/usr/bin/env bash
if [ -n {fail_path!r} ] && [ -e {fail_path!r} ]; then
  exit 22
fi
printf '{{"status":"ok"}}\\n'
exit 0
""",
        encoding="utf-8",
    )
    curl_sh.chmod(0o755)


@pytest.mark.parametrize(
    "bad_cmd",
    [
        "",
        "id",
        "deploy-main $(whoami)",
        "deploy-main abc123",
        "deploy-main 0123456789abcdef0123456789abcdef01234567;id",
        "deploy-main 0123456789abcdef0123456789abcdef01234567 --badflag",
        "status extra",
    ],
)
def test_rejects_disallowed_commands(bad_cmd: str, tmp_path: Path) -> None:
    env = os.environ.copy()
    env["SSH_ORIGINAL_COMMAND"] = bad_cmd
    env["TLMC_DEPLOY_LOCK_FILE"] = str(tmp_path / "deploy.lock")
    res = subprocess.run(
        ["bash", str(DEPLOY_SCRIPT)],
        env=env,
        input=b"",
        capture_output=True,
    )
    assert res.returncode != 0


def test_deploy_main_preserves_config_secrets_and_active_worker(tmp_path: Path) -> None:
    upstream = tmp_path / "upstream"
    _init_git_repo(upstream)
    (upstream / "config.json").write_text('{"old": true}\n', encoding="utf-8")
    (upstream / "pyproject.toml").write_text('[project]\nname = "tlmc"\nversion = "0.1.0"\n', encoding="utf-8")
    (upstream / "requirements.txt").write_text("typer>=0.12\n", encoding="utf-8")
    (upstream / "src" / "tlmc").mkdir(parents=True)
    (upstream / "src" / "tlmc" / "__init__.py").write_text("__version__ = '1'\n", encoding="utf-8")
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-m", "initial")
    old_sha = _git(upstream, "rev-parse", "HEAD")

    # Commit 2: remove tracked config.json, ignore it, add config.example.json and update code.
    _git(upstream, "rm", "config.json")
    (upstream / "config.example.json").write_text('{"example": true}\n', encoding="utf-8")
    (upstream / ".gitignore").write_text("/config.json\n/SK/*\nAGENTS.local.md\n/var/\n", encoding="utf-8")
    (upstream / "src" / "tlmc" / "__init__.py").write_text("__version__ = '2'\n", encoding="utf-8")
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-m", "move config to example")
    new_sha = _git(upstream, "rev-parse", "HEAD")

    bundle = tmp_path / "main.bundle"
    _git(upstream, "bundle", "create", str(bundle), "HEAD", "refs/heads/main")

    # Simulate production directory currently checked out at old_sha with customized untracked/ignored files.
    prod = tmp_path / "prod"
    _git(tmp_path, "clone", str(upstream), str(prod))
    _git(prod, "checkout", "-f", "-B", "main", old_sha)
    (prod / "config.json").write_text('{"dry_run": false, "prod": true}\n', encoding="utf-8")
    (prod / "AGENTS.local.md").write_text("# local server notes\n", encoding="utf-8")
    (prod / "SK").mkdir(parents=True, exist_ok=True)
    (prod / "SK" / "sk.json").write_text('{"pg_url": "secret"}\n', encoding="utf-8")
    (prod / "The-Last-Math-Competition-AutoResolver-Dashboard-Server" / "SK").mkdir(parents=True, exist_ok=True)
    (prod / "The-Last-Math-Competition-AutoResolver-Dashboard-Server" / "SK" / "sk.json").write_text(
        '{"control_hmac_key": "secret"}\n',
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    docker_log = tmp_path / "docker.log"
    _write_fake_docker(bin_dir, docker_log, worker_pattern="tlmc-test-worker-sentinel")
    _write_fake_flock(bin_dir)

    # Launch a real detached worker process in its own session (like Spawner.spawn_worker).
    worker = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "tlmc-test-worker-sentinel"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        time.sleep(0.2)
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
        env["SSH_ORIGINAL_COMMAND"] = f"deploy-main {new_sha}"
        env["TLMC_DEPLOY_ROOT"] = str(prod)
        env["TLMC_BACKUP_DIR"] = str(tmp_path / "backups")
        env["TLMC_DEPLOY_LOCK_FILE"] = str(tmp_path / "deploy.lock")

        res = subprocess.run(
            ["bash", str(DEPLOY_SCRIPT)],
            env=env,
            input=bundle.read_bytes(),
            capture_output=True,
        )
        assert res.returncode == 0, f"stdout:\n{res.stdout.decode()}\nstderr:\n{res.stderr.decode()}"
        assert _git(prod, "rev-parse", "HEAD") == new_sha
        assert (prod / "config.json").read_text(encoding="utf-8") == '{"dry_run": false, "prod": true}\n'
        assert (prod / "AGENTS.local.md").read_text(encoding="utf-8") == "# local server notes\n"
        assert (prod / "SK" / "sk.json").read_text(encoding="utf-8") == '{"pg_url": "secret"}\n'
        assert (
            prod / "The-Last-Math-Competition-AutoResolver-Dashboard-Server" / "SK" / "sk.json"
        ).read_text(encoding="utf-8") == '{"control_hmac_key": "secret"}\n'
        assert (prod / "src" / "tlmc" / "__init__.py").read_text(encoding="utf-8") == "__version__ = '2'\n"

        # Detached worker must remain alive and uninterrupted.
        assert worker.poll() is None

        # Verify expected daemon stop -> upgrade -> doctor -> start order, without container restart.
        log_lines = docker_log.read_text(encoding="utf-8").splitlines()
        assert "STOP_DAEMONS" in log_lines
        assert "DB_UPGRADE" in log_lines
        assert "START_DAEMONS" in log_lines
        assert log_lines.index("STOP_DAEMONS") < log_lines.index("DB_UPGRADE") < log_lines.index("START_DAEMONS")
        assert not any(line.startswith(("restart ", "stop ", "rm ", "kill ")) for line in log_lines)

        # Stale ancestor commit must be skipped without stopping daemons or downgrading HEAD.
        old_bundle = tmp_path / "old.bundle"
        _git(upstream, "checkout", "--detach")
        _git(upstream, "branch", "-f", "main", old_sha)
        _git(upstream, "bundle", "create", str(old_bundle), "main")
        docker_log.unlink()
        env["SSH_ORIGINAL_COMMAND"] = f"deploy-main {old_sha}"
        res_stale = subprocess.run(
            ["bash", str(DEPLOY_SCRIPT)],
            env=env,
            input=old_bundle.read_bytes(),
            capture_output=True,
        )
        assert res_stale.returncode == 0, res_stale.stderr.decode()
        assert b"Skipping stale commit" in res_stale.stdout
        assert _git(prod, "rev-parse", "HEAD") == new_sha
        assert "STOP_DAEMONS" not in docker_log.read_text(encoding="utf-8")

        # --force allows explicit rollback to ancestor commit.
        env["SSH_ORIGINAL_COMMAND"] = f"deploy-main {old_sha} --force"
        res_force = subprocess.run(
            ["bash", str(DEPLOY_SCRIPT)],
            env=env,
            input=old_bundle.read_bytes(),
            capture_output=True,
        )
        assert res_force.returncode == 0, res_force.stderr.decode()
        assert _git(prod, "rev-parse", "HEAD") == old_sha
        assert (prod / "config.json").read_text(encoding="utf-8") == '{"dry_run": false, "prod": true}\n'
    finally:
        if worker.poll() is None:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()


def test_deploy_dashboard_submodules_initializes_gitdir_and_rolls_back_on_health_failure(tmp_path: Path) -> None:
    sub_up = tmp_path / "dash_srv_upstream"
    _init_git_repo(sub_up)
    (sub_up / "app.py").write_text("v = 1\n", encoding="utf-8")
    _git(sub_up, "add", ".")
    _git(sub_up, "commit", "-m", "v1")
    sha1 = _git(sub_up, "rev-parse", "HEAD")
    bundle1 = tmp_path / "b1.bundle"
    _git(sub_up, "bundle", "create", str(bundle1), "HEAD", "refs/heads/main")

    (sub_up / "app.py").write_text("v = 2\n", encoding="utf-8")
    _git(sub_up, "add", ".")
    _git(sub_up, "commit", "-m", "v2")
    sha2 = _git(sub_up, "rev-parse", "HEAD")
    bundle2 = tmp_path / "b2.bundle"
    _git(sub_up, "bundle", "create", str(bundle2), "HEAD", "refs/heads/main")

    prod = tmp_path / "prod"
    (prod / ".git" / "modules").mkdir(parents=True)
    sub_dir = prod / "The-Last-Math-Competition-AutoResolver-Dashboard-Server"
    sub_dir.mkdir(parents=True)
    # Reproduce live server state: .git file points to missing .git/modules/<name>.
    (sub_dir / ".git").write_text(
        "gitdir: ../.git/modules/The-Last-Math-Competition-AutoResolver-Dashboard-Server\n",
        encoding="utf-8",
    )
    (sub_dir / "SK").mkdir()
    (sub_dir / "SK" / "sk.json").write_text('{"control_hmac_key": "keep"}\n', encoding="utf-8")

    compose_file = tmp_path / "dash-compose.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    docker_log = tmp_path / "docker.log"
    fail_curl_flag = tmp_path / "fail_curl"
    _write_fake_docker(bin_dir, docker_log)
    _write_fake_flock(bin_dir)
    _write_fake_curl(bin_dir, fail_flag=fail_curl_flag)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["TLMC_DEPLOY_ROOT"] = str(prod)
    env["TLMC_BACKUP_DIR"] = str(tmp_path / "backups")
    env["TLMC_DEPLOY_LOCK_FILE"] = str(tmp_path / "deploy.lock")
    env["TLMC_DASH_SERVER_COMPOSE"] = str(compose_file)
    env["TLMC_DASH_SERVER_HEALTH_URLS"] = "http://127.0.0.1:8011/healthz"
    env["TLMC_HEALTH_ATTEMPTS"] = "2"
    env["TLMC_HEALTH_SLEEP_S"] = "0"

    # First deploy succeeds and initializes .git/modules/...
    env["SSH_ORIGINAL_COMMAND"] = f"deploy-dashboard-server {sha1}"
    res1 = subprocess.run(["bash", str(DEPLOY_SCRIPT)], env=env, input=bundle1.read_bytes(), capture_output=True)
    assert res1.returncode == 0, res1.stderr.decode()
    assert _git(sub_dir, "rev-parse", "HEAD") == sha1
    assert (sub_dir / "SK" / "sk.json").read_text(encoding="utf-8") == '{"control_hmac_key": "keep"}\n'

    # Second deploy fails healthcheck and rolls back to sha1 + :rollback image.
    fail_curl_flag.write_text("1", encoding="utf-8")
    env["SSH_ORIGINAL_COMMAND"] = f"deploy-dashboard-server {sha2}"
    res2 = subprocess.run(["bash", str(DEPLOY_SCRIPT)], env=env, input=bundle2.read_bytes(), capture_output=True)
    assert res2.returncode != 0
    assert _git(sub_dir, "rev-parse", "HEAD") == sha1
    assert "tag tlmc-dashboard-server:rollback tlmc-dashboard-server:py312-local" in docker_log.read_text(
        encoding="utf-8"
    )

    # Frontend deploy and status action also succeed cleanly.
    fe_up = tmp_path / "dash_fe_upstream"
    _init_git_repo(fe_up)
    (fe_up / "index.html").write_text("<html>v1</html>\n", encoding="utf-8")
    _git(fe_up, "add", ".")
    _git(fe_up, "commit", "-m", "fe v1")
    fe_sha = _git(fe_up, "rev-parse", "HEAD")
    fe_bundle = tmp_path / "fe.bundle"
    _git(fe_up, "bundle", "create", str(fe_bundle), "HEAD", "refs/heads/main")

    fe_dir = prod / "The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend"
    fe_dir.mkdir(parents=True)
    fe_compose = tmp_path / "fe-compose.yml"
    fe_compose.write_text("services: {}\n", encoding="utf-8")

    fail_curl_flag.unlink()
    env["TLMC_DASH_FRONTEND_COMPOSE"] = str(fe_compose)
    env["TLMC_DASH_FRONTEND_HEALTH_URLS"] = "http://127.0.0.1:8012/frontend-healthz"
    env["SSH_ORIGINAL_COMMAND"] = f"deploy-dashboard-frontend {fe_sha}"
    res_fe = subprocess.run(["bash", str(DEPLOY_SCRIPT)], env=env, input=fe_bundle.read_bytes(), capture_output=True)
    assert res_fe.returncode == 0, res_fe.stderr.decode()
    assert _git(fe_dir, "rev-parse", "HEAD") == fe_sha

    env["SSH_ORIGINAL_COMMAND"] = "status"
    res_status = subprocess.run(["bash", str(DEPLOY_SCRIPT)], env=env, input=b"", capture_output=True)
    assert res_status.returncode == 0, res_status.stderr.decode()
    status_out = res_status.stdout.decode()
    assert f"dashboard_server_sha={sha1}" in status_out
    assert f"dashboard_frontend_sha={fe_sha}" in status_out
