#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

MODE="all-in-one"
PG_URL="${TLMC_PG_URL:-}"
REDIS_URL="${TLMC_REDIS_URL:-}"
DASHBOARD="auto"
AUTOSTART=0
RUN_DEMO=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: ./scripts/deploy.sh [OPTIONS]

One-click deployment helper for TLMC AutoResolver.

Modes:
  --mode <all-in-one|infra-only|external-db>
  --infra-only            Deploy only standalone PostgreSQL + Redis (docker/infra/compose.yaml)
  --external-db           Deploy only the app container connected to custom PostgreSQL + Redis

Options:
  --pg-url <url>          Custom PostgreSQL URL (sets TLMC_PG_URL; useful with --external-db)
  --redis-url <url>       Custom Redis URL (sets TLMC_REDIS_URL; useful with --external-db)
  --with-dashboard        Include Dashboard Backend + Frontend overlay (requires submodules)
  --no-dashboard          Exclude Dashboard overlay even if submodules exist
  --autostart             Create var/autostart so supervisord daemons start automatically
  --demo                  Run `tlmc demo --real-toolchain --clean` after db upgrade & doctor
  --dry-run               Print resolved compose files and commands without modifying files or running Docker
  -h, --help              Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      [ "$#" -ge 2 ] || { echo "Missing value for --mode" >&2; exit 2; }
      MODE="$2"
      shift 2
      ;;
    --infra-only)
      MODE="infra-only"
      shift
      ;;
    --external-db)
      MODE="external-db"
      shift
      ;;
    --pg-url)
      [ "$#" -ge 2 ] || { echo "Missing value for --pg-url" >&2; exit 2; }
      PG_URL="$2"
      shift 2
      ;;
    --redis-url)
      [ "$#" -ge 2 ] || { echo "Missing value for --redis-url" >&2; exit 2; }
      REDIS_URL="$2"
      shift 2
      ;;
    --with-dashboard)
      DASHBOARD="yes"
      shift
      ;;
    --no-dashboard)
      DASHBOARD="no"
      shift
      ;;
    --autostart)
      AUTOSTART=1
      shift
      ;;
    --demo)
      RUN_DEMO=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  all-in-one|infra-only|external-db) ;;
  *)
    echo "Invalid mode: $MODE (expected all-in-one, infra-only, or external-db)" >&2
    exit 2
    ;;
esac

DASH_BACKEND_DOCKERFILE="$ROOT_DIR/The-Last-Math-Competition-AutoResolver-Dashboard-Server/Dockerfile"
DASH_FRONTEND_DOCKERFILE="$ROOT_DIR/The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend/Dockerfile"
SUBMODULES_PRESENT=0
if [ -f "$DASH_BACKEND_DOCKERFILE" ] && [ -f "$DASH_FRONTEND_DOCKERFILE" ]; then
  SUBMODULES_PRESENT=1
fi

if [ "$DASHBOARD" = "auto" ]; then
  if [ "$MODE" != "infra-only" ] && [ "$SUBMODULES_PRESENT" -eq 1 ]; then
    DASHBOARD="yes"
  else
    DASHBOARD="no"
  fi
fi

if [ "$DASHBOARD" = "yes" ] && [ "$MODE" = "infra-only" ]; then
  echo "--with-dashboard cannot be combined with --infra-only" >&2
  exit 2
fi

if [ "$DASHBOARD" = "yes" ] && [ "$SUBMODULES_PRESENT" -ne 1 ]; then
  echo "Dashboard submodules not found. Run: git submodule update --init --recursive" >&2
  exit 2
fi

COMPOSE_FILES=()
if [ "$MODE" = "infra-only" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/infra/compose.yaml")
elif [ "$MODE" = "external-db" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.app.yaml")
  if [ -f "$ROOT_DIR/config.json" ] || [ "$DRY_RUN" -eq 1 ]; then
    COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.config.yaml")
  fi
else
  COMPOSE_FILES+=(-f "$ROOT_DIR/compose.yaml")
  if [ -f "$ROOT_DIR/config.json" ] || [ "$DRY_RUN" -eq 1 ]; then
    COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.config.yaml")
  fi
fi

if [ "$DASHBOARD" = "yes" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.dashboard.yaml")
fi

compose_cmd() {
  local env_file_args=()
  if [ -f "$ROOT_DIR/.env" ]; then
    env_file_args+=(--env-file "$ROOT_DIR/.env")
  fi
  docker compose "${env_file_args[@]}" "${COMPOSE_FILES[@]}" "$@"
}

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] mode=$MODE dashboard=$DASHBOARD autostart=$AUTOSTART demo=$RUN_DEMO"
  echo "[dry-run] compose_files=${COMPOSE_FILES[*]}"
  if [ "$MODE" = "infra-only" ]; then
    echo "[dry-run] command: docker compose -f $ROOT_DIR/docker/infra/compose.yaml up -d"
  else
    echo "[dry-run] command: docker compose ${COMPOSE_FILES[*]} up -d --build"
    echo "[dry-run] command: docker compose ${COMPOSE_FILES[*]} run --rm app tlmc db upgrade"
    echo "[dry-run] command: docker compose ${COMPOSE_FILES[*]} run --rm app tlmc doctor --offline --require-toolchain"
    if [ "$RUN_DEMO" -eq 1 ]; then
      echo "[dry-run] command: docker compose ${COMPOSE_FILES[*]} run --rm app tlmc demo --real-toolchain --clean"
    fi
  fi
  exit 0
fi

gen_token() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets; print(secrets.token_urlsafe(24))'
  else
    openssl rand -base64 24 | tr '+/' '-_' | tr -d '='
  fi
}

gen_fernet_key() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
  else
    openssl rand -base64 32 | tr '+/' '-_'
  fi
}

ensure_env_file() {
  if [ ! -f "$ROOT_DIR/.env" ]; then
    cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
    chmod 0600 "$ROOT_DIR/.env"
    python3 - "$ROOT_DIR/.env" "$(gen_token)" "$(gen_token)" "$(gen_fernet_key)" "$(gen_token)" <<'PY'
import pathlib, sys
env_path = pathlib.Path(sys.argv[1])
pg_pw, redis_pw, master_key, dj_key = sys.argv[2:6]
lines = env_path.read_text(encoding="utf-8").splitlines()
out = []
for line in lines:
    if line.startswith("TLMC_PG_PASSWORD="):
        out.append(f"TLMC_PG_PASSWORD={pg_pw}")
    elif line.startswith("TLMC_REDIS_PASSWORD="):
        out.append(f"TLMC_REDIS_PASSWORD={redis_pw}")
    elif line.startswith("TLMC_ACCOUNT_MASTER_KEY="):
        out.append(f"TLMC_ACCOUNT_MASTER_KEY={master_key}")
    elif line.startswith("DJANGO_SECRET_KEY="):
        out.append(f"DJANGO_SECRET_KEY={dj_key}")
    else:
        out.append(line)
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
    echo "[deploy] Created .env (0600) with generated random credentials"
  fi

  if [ -n "$PG_URL" ] || [ -n "$REDIS_URL" ]; then
    python3 - "$ROOT_DIR/.env" "$PG_URL" "$REDIS_URL" <<'PY'
import pathlib, sys
env_path = pathlib.Path(sys.argv[1])
pg_url, redis_url = sys.argv[2], sys.argv[3]
lines = env_path.read_text(encoding="utf-8").splitlines()
seen_pg = False
seen_redis = False
out = []
for line in lines:
    if pg_url and line.startswith("TLMC_PG_URL="):
        out.append(f"TLMC_PG_URL={pg_url}")
        seen_pg = True
    elif redis_url and line.startswith("TLMC_REDIS_URL="):
        out.append(f"TLMC_REDIS_URL={redis_url}")
        seen_redis = True
    else:
        out.append(line)
if pg_url and not seen_pg:
    out.append(f"TLMC_PG_URL={pg_url}")
if redis_url and not seen_redis:
    out.append(f"TLMC_REDIS_URL={redis_url}")
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
  fi
}

ensure_app_files() {
  mkdir -p "$ROOT_DIR/var/logs" "$ROOT_DIR/SK"
  if [ ! -f "$ROOT_DIR/config.json" ] && [ -z "${TLMC_CONFIG:-}" ]; then
    cp "$ROOT_DIR/config.example.json" "$ROOT_DIR/config.json"
    echo "[deploy] Created config.json from config.example.json (dry_run=true, submit.mode=manual)"
  fi
  if [ ! -f "$ROOT_DIR/SK/sk.json" ] && [ -z "${TLMC_SECRETS:-}" ]; then
    cp "$ROOT_DIR/SK/sk.json.example" "$ROOT_DIR/SK/sk.json"
    chmod 0600 "$ROOT_DIR/SK/sk.json"
    python3 - "$ROOT_DIR/SK/sk.json" "$(gen_fernet_key)" "$PG_URL" "$REDIS_URL" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
master_key, pg_url, redis_url = sys.argv[2:5]
data = json.loads(p.read_text(encoding="utf-8"))
data["account_master_key"] = master_key
if pg_url:
    data["pg_url"] = pg_url
if redis_url:
    data["redis_url"] = redis_url
p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
    echo "[deploy] Created SK/sk.json (0600)"
  fi
  if [ "$AUTOSTART" -eq 1 ]; then
    touch "$ROOT_DIR/var/autostart"
    echo "[deploy] Enabled var/autostart"
  fi
}

ensure_env_file

if [ "$MODE" = "infra-only" ]; then
  compose_cmd up -d
  echo "[deploy] Standalone PostgreSQL and Redis are starting."
  echo "[deploy] Next: deploy the app with ./scripts/deploy.sh --external-db --pg-url <URL> --redis-url <URL>"
  exit 0
fi

ensure_app_files

# Recompute compose overlay list now that config.json may have been created.
COMPOSE_FILES=()
if [ "$MODE" = "external-db" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.app.yaml")
else
  COMPOSE_FILES+=(-f "$ROOT_DIR/compose.yaml")
fi
if [ -f "$ROOT_DIR/config.json" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.config.yaml")
fi
if [ "$DASHBOARD" = "yes" ]; then
  COMPOSE_FILES+=(-f "$ROOT_DIR/docker/compose.dashboard.yaml")
fi

if [ "$MODE" = "external-db" ]; then
  has_custom=$(python3 - "$ROOT_DIR/.env" "$ROOT_DIR/SK/sk.json" <<'PY'
import json, os, pathlib, sys
env_vals = {}
for line in pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        env_vals[k.strip()] = v.strip()
sk = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")) if pathlib.Path(sys.argv[2]).is_file() else {}
pg_ok = bool(os.environ.get("TLMC_PG_URL") or os.environ.get("TLMC_PG_HOST") or env_vals.get("TLMC_PG_URL") or env_vals.get("TLMC_PG_HOST") or (sk.get("pg_url") and "CHANGE_ME" not in sk.get("pg_url", "")))
redis_ok = bool(os.environ.get("TLMC_REDIS_URL") or os.environ.get("TLMC_REDIS_HOST") or env_vals.get("TLMC_REDIS_URL") or env_vals.get("TLMC_REDIS_HOST") or (sk.get("redis_url") and "CHANGE_ME" not in sk.get("redis_url", "")))
print("1" if (pg_ok and redis_ok) else "0")
PY
)
  if [ "$has_custom" != "1" ]; then
    echo "External DB mode requires custom PostgreSQL & Redis settings via --pg-url/--redis-url, .env, or SK/sk.json." >&2
    exit 1
  fi
fi

if [ "$DASHBOARD" = "yes" ] && [ "$MODE" = "all-in-one" ]; then
  eval "$(python3 - "$ROOT_DIR/.env" <<'PY'
import pathlib, shlex, sys
from urllib.parse import quote_plus, urlunsplit
vals = {}
for line in pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        vals[k.strip()] = v.strip()
if not vals.get("TLMC_PG_URL"):
    u = quote_plus(vals.get("TLMC_PG_USER") or "tlmc")
    pw = vals.get("TLMC_PG_PASSWORD") or "tlmc"
    db = quote_plus(vals.get("TLMC_PG_DB") or "tlmc")
    pg_url = urlunsplit(("postgresql", f"{u}:{quote_plus(pw)}@postgres:5432", f"/{db}", "", ""))
    print(f"export TLMC_PG_URL={shlex.quote(pg_url)}")
if not vals.get("TLMC_REDIS_URL"):
    rpw = vals.get("TLMC_REDIS_PASSWORD") or ""
    rdb = vals.get("TLMC_REDIS_DB") or "0"
    auth = f":{quote_plus(rpw)}@" if rpw else ""
    redis_url = urlunsplit(("redis", f"{auth}redis:6379", f"/{rdb}", "", ""))
    print(f"export TLMC_REDIS_URL={shlex.quote(redis_url)}")
PY
)"
fi

if [ "$MODE" = "all-in-one" ]; then
  compose_cmd up -d postgres redis
fi

compose_cmd build app
compose_cmd run --rm --no-deps app tlmc db upgrade
compose_cmd run --rm --no-deps app tlmc doctor --offline --require-toolchain

if [ "$RUN_DEMO" -eq 1 ]; then
  compose_cmd run --rm --no-deps app tlmc demo --real-toolchain --clean
fi

compose_cmd up -d

echo "[deploy] TLMC AutoResolver stack is up (mode=$MODE, dashboard=$DASHBOARD)."
echo "[deploy] Check status: ./scripts/deploy.sh --help or docker compose ps"
