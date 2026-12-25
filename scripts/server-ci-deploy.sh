#!/usr/bin/env bash
# Zero-interruption CI/CD deployment handler invoked by GitHub Actions over restricted SSH.
#
# Install on target host:
#   install -m 0755 scripts/server-ci-deploy.sh /usr/local/sbin/tlmc-ci-deploy
#
# Restrict deploy SSH key in /root/.ssh/authorized_keys:
#   command="/usr/local/sbin/tlmc-ci-deploy",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 ...
set -euo pipefail

TLMC_DEPLOY_ROOT="${TLMC_DEPLOY_ROOT:-/The-Last-Math-Competition-AutoResolver}"
TLMC_BACKUP_DIR="${TLMC_BACKUP_DIR:-/opt/the-last-math-competition-autoresolver/backups/ci-deploy-protected}"
TLMC_CONTAINER_NAME="${TLMC_CONTAINER_NAME:-The-Last-Math-Competition-AutoResolver}"
TLMC_DASH_SERVER_SUBDIR="${TLMC_DASH_SERVER_SUBDIR:-The-Last-Math-Competition-AutoResolver-Dashboard-Server}"
TLMC_DASH_FRONTEND_SUBDIR="${TLMC_DASH_FRONTEND_SUBDIR:-The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend}"
TLMC_DASH_SERVER_COMPOSE="${TLMC_DASH_SERVER_COMPOSE:-/opt/the-last-math-competition-autoresolver-dashboard-server/docker-compose.yml}"
TLMC_DASH_FRONTEND_COMPOSE="${TLMC_DASH_FRONTEND_COMPOSE:-/opt/the-last-math-competition-autoresolver-dashboard-server-frontend/docker-compose.yml}"
TLMC_DASH_SERVER_IMAGE="${TLMC_DASH_SERVER_IMAGE:-tlmc-dashboard-server:py312-local}"
TLMC_DASH_SERVER_ROLLBACK_IMAGE="${TLMC_DASH_SERVER_ROLLBACK_IMAGE:-tlmc-dashboard-server:rollback}"
TLMC_DASH_FRONTEND_IMAGE="${TLMC_DASH_FRONTEND_IMAGE:-tlmc-dashboard-frontend:node24-local}"
TLMC_DASH_FRONTEND_ROLLBACK_IMAGE="${TLMC_DASH_FRONTEND_ROLLBACK_IMAGE:-tlmc-dashboard-frontend:rollback}"
TLMC_DASH_SERVER_HEALTH_URLS="${TLMC_DASH_SERVER_HEALTH_URLS:-http://127.0.0.1:8011/healthz http://127.0.0.1:8089/healthz}"
TLMC_DASH_FRONTEND_HEALTH_URLS="${TLMC_DASH_FRONTEND_HEALTH_URLS:-http://127.0.0.1:8012/frontend-healthz http://127.0.0.1:8089/frontend-healthz}"
TLMC_DEPLOY_LOCK_FILE="${TLMC_DEPLOY_LOCK_FILE:-/var/lock/tlmc-ci-deploy.lock}"
TLMC_MAX_BUNDLE_BYTES="${TLMC_MAX_BUNDLE_BYTES:-104857600}"
TLMC_HEALTH_ATTEMPTS="${TLMC_HEALTH_ATTEMPTS:-30}"
TLMC_HEALTH_SLEEP_S="${TLMC_HEALTH_SLEEP_S:-1}"

TMP_DIR=""
DAEMONS_STOPPED=0
DAEMONS_RESTARTED=0

log() {
  printf '[tlmc-ci-deploy %s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

die() {
  printf '[tlmc-ci-deploy ERROR] %s\n' "$*" >&2
  exit 1
}

git_safe() {
  git -c safe.directory='*' "$@"
}

container_exec() {
  local script="$1"
  docker exec "$TLMC_CONTAINER_NAME" env \
    "TLMC_ROOT=$TLMC_DEPLOY_ROOT" \
    "TLMC_VAR_DIR=$TLMC_DEPLOY_ROOT/var" \
    "ELAN_HOME=/root/.elan" \
    "PATH=$TLMC_DEPLOY_ROOT/.venv/bin:/root/.elan/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
    bash -c "$script"
}

cleanup_and_recover() {
  local rc=$?
  set +e
  if [ "$DAEMONS_STOPPED" -eq 1 ] && [ "$DAEMONS_RESTARTED" -eq 0 ]; then
    log "Recovery: ensuring supervisord tlmc:* daemons are started after failure"
    container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf start tlmc:*" >/dev/null 2>&1 || true
  fi
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
  exit "$rc"
}
trap cleanup_and_recover EXIT

parse_command() {
  local raw="${SSH_ORIGINAL_COMMAND:-$*}"
  raw="${raw#"${raw%%[![:space:]]*}"}"
  raw="${raw%"${raw##*[![:space:]]}"}"
  [ -n "$raw" ] || die "Empty command"

  if ! [[ "$raw" =~ ^[A-Za-z0-9_[:space:]-]+$ ]]; then
    die "Rejected command containing disallowed characters"
  fi

  local -a parts=()
  read -r -a parts <<< "$raw"
  [ "${#parts[@]}" -ge 1 ] || die "Empty command"

  ACTION="${parts[0]}"
  TARGET_SHA=""
  FORCE_DEPLOY=0

  case "$ACTION" in
    status)
      [ "${#parts[@]}" -eq 1 ] || die "status takes no arguments"
      ;;
    deploy-main|deploy-dashboard-server|deploy-dashboard-frontend)
      [ "${#parts[@]}" -ge 2 ] && [ "${#parts[@]}" -le 3 ] || die "Usage: $ACTION <40-hex-sha> [--force]"
      TARGET_SHA="${parts[1]}"
      [[ "$TARGET_SHA" =~ ^[0-9a-fA-F]{40}$ ]] || die "Invalid commit SHA: $TARGET_SHA"
      TARGET_SHA="$(printf '%s' "$TARGET_SHA" | tr '[:upper:]' '[:lower:]')"
      if [ "${#parts[@]}" -eq 3 ]; then
        [ "${parts[2]}" = "--force" ] || die "Unknown option: ${parts[2]}"
        FORCE_DEPLOY=1
      fi
      ;;
    *)
      die "Unsupported action: $ACTION"
      ;;
  esac
}

capture_bundle_stdin() {
  TMP_DIR="$(mktemp -d)"
  BUNDLE_FILE="$TMP_DIR/incoming.bundle"
  head -c "$((TLMC_MAX_BUNDLE_BYTES + 1))" > "$BUNDLE_FILE"
  exec </dev/null

  local size
  size="$(wc -c < "$BUNDLE_FILE" | tr -d '[:space:]')"
  [ "$size" -gt 0 ] || die "Empty git bundle on stdin"
  [ "$size" -le "$TLMC_MAX_BUNDLE_BYTES" ] || die "Bundle exceeds max allowed size (${TLMC_MAX_BUNDLE_BYTES} bytes)"
  log "Captured incoming git bundle (${size} bytes)"
}

acquire_deploy_lock() {
  mkdir -p "$(dirname "$TLMC_DEPLOY_LOCK_FILE")"
  exec 9>"$TLMC_DEPLOY_LOCK_FILE"
  flock -w 600 9 || die "Timed out waiting for deploy lock: $TLMC_DEPLOY_LOCK_FILE"
}

ensure_submodule_gitdir() {
  local repo_dir="$1"
  local module_name="$2"
  [ -n "$module_name" ] || return 0
  if git_safe -C "$repo_dir" rev-parse --git-dir >/dev/null 2>&1; then
    return 0
  fi
  local mod_dir="$TLMC_DEPLOY_ROOT/.git/modules/$module_name"
  log "Initializing submodule git directory at $mod_dir"
  mkdir -p "$mod_dir"
  git_safe init --bare "$mod_dir" >/dev/null
  git_safe --git-dir="$mod_dir" config core.bare false
  git_safe --git-dir="$mod_dir" config core.worktree "../../../${module_name}"
  printf 'gitdir: ../.git/modules/%s\n' "$module_name" > "$repo_dir/.git"
  git_safe -C "$repo_dir" rev-parse --git-dir >/dev/null
}

backup_protected_files() {
  local base_dir="$1"
  shift
  local run_backup="$TMP_DIR/protected-backup"
  mkdir -p "$run_backup" "$TLMC_BACKUP_DIR"
  chmod 0700 "$run_backup" "$TLMC_BACKUP_DIR"
  local rel src dst run_dst
  for rel in "$@"; do
    src="$base_dir/$rel"
    if [ -e "$src" ] || [ -L "$src" ]; then
      dst="$TLMC_BACKUP_DIR/$rel"
      run_dst="$run_backup/$rel"
      mkdir -p "$(dirname "$dst")" "$(dirname "$run_dst")"
      cp -a "$src" "$dst"
      cp -a "$src" "$run_dst"
    fi
  done
}

restore_protected_files() {
  local base_dir="$1"
  shift
  local run_backup="$TMP_DIR/protected-backup"
  local rel src dst
  for rel in "$@"; do
    src="$base_dir/$rel"
    dst="$run_backup/$rel"
    if [ -e "$dst" ] || [ -L "$dst" ]; then
      if [ ! -e "$src" ] || ! cmp -s "$src" "$dst" 2>/dev/null; then
        log "Restoring protected file $rel from pre-checkout backup"
        mkdir -p "$(dirname "$src")"
        cp -a "$dst" "$src"
      fi
    fi
  done
}

prepare_bundle_and_check_stale() {
  local repo_dir="$1"
  local module_name="$2"
  local target_sha="$3"
  local force_flag="$4"

  [ -d "$repo_dir" ] || die "Repository directory not found: $repo_dir"
  ensure_submodule_gitdir "$repo_dir" "$module_name"

  git_safe -C "$repo_dir" bundle verify "$BUNDLE_FILE" >/dev/null
  PREV_SHA="$(git_safe -C "$repo_dir" rev-parse --verify HEAD 2>/dev/null || true)"
  git_safe -C "$repo_dir" fetch --no-tags --force "$BUNDLE_FILE" "+refs/heads/main:refs/tlmc-ci-incoming" >/dev/null

  local fetched_sha
  fetched_sha="$(git_safe -C "$repo_dir" rev-parse refs/tlmc-ci-incoming)"
  [ "$fetched_sha" = "$target_sha" ] || die "Bundle refs/heads/main ($fetched_sha) does not match expected SHA ($target_sha)"

  if [ -n "$PREV_SHA" ] && [ "$PREV_SHA" != "$target_sha" ] && [ "$force_flag" != "1" ]; then
    if git_safe -C "$repo_dir" merge-base --is-ancestor "$target_sha" "$PREV_SHA" 2>/dev/null; then
      git_safe -C "$repo_dir" update-ref -d refs/tlmc-ci-incoming 2>/dev/null || true
      log "Skipping stale commit $target_sha (already an ancestor of deployed HEAD $PREV_SHA)"
      return 10
    fi
  fi
  git_safe -C "$repo_dir" update-ref refs/remotes/origin/main "$fetched_sha"
  git_safe -C "$repo_dir" update-ref -d refs/tlmc-ci-incoming 2>/dev/null || true
  return 0
}

cmd_status() {
  local main_sha dash_srv_sha dash_fe_sha container_running
  main_sha="$(git_safe -C "$TLMC_DEPLOY_ROOT" rev-parse --verify HEAD 2>/dev/null || echo unknown)"
  dash_srv_sha="$(git_safe -C "$TLMC_DEPLOY_ROOT/$TLMC_DASH_SERVER_SUBDIR" rev-parse --verify HEAD 2>/dev/null || echo uninitialized)"
  dash_fe_sha="$(git_safe -C "$TLMC_DEPLOY_ROOT/$TLMC_DASH_FRONTEND_SUBDIR" rev-parse --verify HEAD 2>/dev/null || echo uninitialized)"
  container_running="$(docker inspect -f '{{.State.Running}}' "$TLMC_CONTAINER_NAME" 2>/dev/null || echo false)"
  printf 'main_sha=%s\n' "$main_sha"
  printf 'dashboard_server_sha=%s\n' "$dash_srv_sha"
  printf 'dashboard_frontend_sha=%s\n' "$dash_fe_sha"
  printf 'container_running=%s\n' "$container_running"
  if [ "$container_running" = "true" ]; then
    container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf status 2>&1 || true"
  fi
}

poll_supervisor_running() {
  local i status_out
  for i in $(seq 1 25); do
    if status_out="$(container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf status" 2>&1)"; then
      if [ -n "$status_out" ] && ! printf '%s\n' "$status_out" | grep -vq 'RUNNING'; then
        log "All supervisord programs are RUNNING:"
        printf '%s\n' "$status_out"
        return 0
      fi
    fi
    sleep 1
  done
  log "Timed out waiting for all supervisord programs to reach RUNNING"
  container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf status || true"
  return 1
}

cmd_deploy_main() {
  local container_running
  container_running="$(docker inspect -f '{{.State.Running}}' "$TLMC_CONTAINER_NAME" 2>/dev/null || echo false)"
  [ "$container_running" = "true" ] || die "Container $TLMC_CONTAINER_NAME is not running; refusing to deploy"

  local stale_rc=0
  prepare_bundle_and_check_stale "$TLMC_DEPLOY_ROOT" "" "$TARGET_SHA" "$FORCE_DEPLOY" || stale_rc=$?
  if [ "$stale_rc" -eq 10 ]; then
    return 0
  elif [ "$stale_rc" -ne 0 ]; then
    return "$stale_rc"
  fi

  local pre_workers supervisord_alive pre_alembic
  pre_workers="$(container_exec "pgrep -af 'tlmc(\.cli)? (worker|triage)' || true")"
  log "Pre-deploy active worker/triage processes: $(printf '%s\n' "$pre_workers" | sed '/^$/d' | wc -l | tr -d '[:space:]')"
  if [ -n "$pre_workers" ]; then
    printf '%s\n' "$pre_workers"
  fi

  if container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf pid >/dev/null 2>&1"; then
    supervisord_alive=1
  else
    supervisord_alive=0
  fi

  pre_alembic="$(container_exec "cd \"$TLMC_DEPLOY_ROOT\" && .venv/bin/alembic -c alembic.ini current 2>/dev/null | head -n1 | awk '{print \$1}'" || true)"

  local -a protected_files=(
    "config.json"
    "AGENTS.local.md"
    "SK/sk.json"
    "${TLMC_DASH_SERVER_SUBDIR}/SK/sk.json"
  )
  backup_protected_files "$TLMC_DEPLOY_ROOT" "${protected_files[@]}"

  # Untrack files that moved from tracked to ignored across historical commits so checkout preserves them on disk.
  git_safe -C "$TLMC_DEPLOY_ROOT" rm -r --cached --ignore-unmatch -- \
    config.json AGENTS.local.md The-Last-Math-Competition SK/sk.json >/dev/null 2>&1 || true

  if [ "$supervisord_alive" -eq 1 ]; then
    log "Stopping supervisord tlmc:* daemons (active detached workers remain untouched)"
    container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf stop tlmc:* || true"
    DAEMONS_STOPPED=1
  fi

  log "Checking out main @ $TARGET_SHA (previous: ${PREV_SHA:-none})"
  git_safe -C "$TLMC_DEPLOY_ROOT" checkout -f -B main "$TARGET_SHA"
  restore_protected_files "$TLMC_DEPLOY_ROOT" "${protected_files[@]}"

  local apply_rc=0
  container_exec "
    set -euo pipefail
    cd \"$TLMC_DEPLOY_ROOT\"
    deps_file=.venv/.tlmc-deps.sha256
    if command -v sha256sum >/dev/null 2>&1; then
      new_hash=\$(sha256sum requirements.txt pyproject.toml | sha256sum | awk '{print \$1}')
    else
      new_hash=\$(shasum -a 256 requirements.txt pyproject.toml | shasum -a 256 | awk '{print \$1}')
    fi
    old_hash=\$(cat \"\$deps_file\" 2>/dev/null || true)
    if [ \"\$new_hash\" != \"\$old_hash\" ]; then
      echo '[tlmc-ci-deploy] Dependency manifests changed; updating .venv packages'
      .venv/bin/pip install --disable-pip-version-check -r requirements.txt
      .venv/bin/pip install --disable-pip-version-check --no-deps -e .
      printf '%s\n' \"\$new_hash\" > \"\$deps_file\"
    else
      echo '[tlmc-ci-deploy] Dependency manifests unchanged; skipping pip install'
    fi
    .venv/bin/python -m compileall -q src/tlmc
    .venv/bin/tlmc db upgrade
    .venv/bin/tlmc doctor --offline
  " || apply_rc=$?

  if [ "$apply_rc" -eq 0 ]; then
    if [ "$supervisord_alive" -eq 1 ]; then
      log "Reloading supervisord config and starting tlmc:* daemons"
      container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf reread && supervisorctl -c deploy/supervisord.conf update && (supervisorctl -c deploy/supervisord.conf start tlmc:* || true)" || apply_rc=$?
      if [ "$apply_rc" -eq 0 ]; then
        poll_supervisor_running || apply_rc=$?
      fi
      if [ "$apply_rc" -eq 0 ]; then
        DAEMONS_RESTARTED=1
      fi
    elif [ -f "$TLMC_DEPLOY_ROOT/var/autostart" ]; then
      log "Starting supervisord (var/autostart is present)"
      container_exec "cd \"$TLMC_DEPLOY_ROOT\" && mkdir -p var/logs && supervisord -c deploy/supervisord.conf" || apply_rc=$?
      if [ "$apply_rc" -eq 0 ]; then
        poll_supervisor_running || apply_rc=$?
      fi
      if [ "$apply_rc" -eq 0 ]; then
        DAEMONS_RESTARTED=1
      fi
    fi
  fi

  if [ "$apply_rc" -ne 0 ]; then
    local post_alembic
    post_alembic="$(container_exec "cd \"$TLMC_DEPLOY_ROOT\" && .venv/bin/alembic -c alembic.ini current 2>/dev/null | head -n1 | awk '{print \$1}'" || true)"
    if [ -n "$PREV_SHA" ] && [ "$post_alembic" = "$pre_alembic" ]; then
      log "Deploy verification failed before DB revision change; rolling back git to $PREV_SHA"
      git_safe -C "$TLMC_DEPLOY_ROOT" rm -r --cached --ignore-unmatch -- \
        config.json AGENTS.local.md The-Last-Math-Competition SK/sk.json >/dev/null 2>&1 || true
      git_safe -C "$TLMC_DEPLOY_ROOT" checkout -f -B main "$PREV_SHA" || true
      restore_protected_files "$TLMC_DEPLOY_ROOT" "${protected_files[@]}"
      container_exec "cd \"$TLMC_DEPLOY_ROOT\" && .venv/bin/python -m compileall -q src/tlmc" >/dev/null 2>&1 || true
    else
      log "Deploy verification failed (pre_alembic=${pre_alembic:-none}, post_alembic=${post_alembic:-none}); skipping git rollback to preserve schema alignment"
    fi
    if [ "$supervisord_alive" -eq 1 ]; then
      container_exec "cd \"$TLMC_DEPLOY_ROOT\" && supervisorctl -c deploy/supervisord.conf reread && supervisorctl -c deploy/supervisord.conf update && (supervisorctl -c deploy/supervisord.conf start tlmc:* || true)" || true
      DAEMONS_RESTARTED=1
    fi
    die "deploy-main failed"
  fi

  local post_workers
  post_workers="$(container_exec "pgrep -af 'tlmc(\.cli)? (worker|triage)' || true")"
  log "Post-deploy active worker/triage processes: $(printf '%s\n' "$post_workers" | sed '/^$/d' | wc -l | tr -d '[:space:]')"
  if [ -n "$post_workers" ]; then
    printf '%s\n' "$post_workers"
  fi
  container_exec "cd \"$TLMC_DEPLOY_ROOT\" && .venv/bin/tlmc status"
  log "deploy-main completed successfully @ $TARGET_SHA"
}

poll_http_urls() {
  local url i ok
  for url in $1; do
    ok=0
    for i in $(seq 1 "$TLMC_HEALTH_ATTEMPTS"); do
      if curl -fsS --max-time 5 "$url" >/dev/null 2>&1; then
        ok=1
        break
      fi
      sleep "$TLMC_HEALTH_SLEEP_S"
    done
    if [ "$ok" -ne 1 ]; then
      log "Healthcheck failed for $url"
      return 1
    fi
    log "Healthcheck OK: $url"
  done
  return 0
}

deploy_dashboard_component() {
  local subdir="$1"
  local compose_file="$2"
  local primary_image="$3"
  local rollback_image="$4"
  local health_urls="$5"
  local protected_rel="$6"

  local repo_dir="$TLMC_DEPLOY_ROOT/$subdir"
  [ -f "$compose_file" ] || die "Compose file not found: $compose_file"

  local stale_rc=0
  prepare_bundle_and_check_stale "$repo_dir" "$subdir" "$TARGET_SHA" "$FORCE_DEPLOY" || stale_rc=$?
  if [ "$stale_rc" -eq 10 ]; then
    return 0
  elif [ "$stale_rc" -ne 0 ]; then
    return "$stale_rc"
  fi

  if [ -n "$protected_rel" ]; then
    backup_protected_files "$TLMC_DEPLOY_ROOT" "${subdir}/${protected_rel}"
  fi

  log "Checking out $subdir @ $TARGET_SHA (previous: ${PREV_SHA:-none})"
  git_safe -C "$repo_dir" checkout -f -B main "$TARGET_SHA"
  if [ -n "$protected_rel" ]; then
    restore_protected_files "$TLMC_DEPLOY_ROOT" "${subdir}/${protected_rel}"
  fi

  local had_rollback=0
  if docker image inspect "$primary_image" >/dev/null 2>&1; then
    docker tag "$primary_image" "$rollback_image"
    had_rollback=1
  fi

  log "Building $subdir container image (existing container remains live during build)"
  if ! docker compose -f "$compose_file" build; then
    if [ -n "$PREV_SHA" ]; then
      git_safe -C "$repo_dir" checkout -f -B main "$PREV_SHA" || true
      [ -n "$protected_rel" ] && restore_protected_files "$TLMC_DEPLOY_ROOT" "${subdir}/${protected_rel}"
    fi
    die "Docker build failed for $subdir"
  fi

  log "Recreating $subdir container"
  if ! docker compose -f "$compose_file" up -d || ! poll_http_urls "$health_urls"; then
    docker compose -f "$compose_file" logs --tail=80 || true
    log "Rolling back $subdir after deployment failure"
    if [ -n "$PREV_SHA" ]; then
      git_safe -C "$repo_dir" checkout -f -B main "$PREV_SHA" || true
      [ -n "$protected_rel" ] && restore_protected_files "$TLMC_DEPLOY_ROOT" "${subdir}/${protected_rel}"
    fi
    if [ "$had_rollback" -eq 1 ]; then
      docker tag "$rollback_image" "$primary_image" || true
      docker compose -f "$compose_file" up -d --no-build || true
    fi
    die "Deployment or healthcheck failed for $subdir"
  fi

  log "$ACTION completed successfully @ $TARGET_SHA"
}

parse_command "$@"

case "$ACTION" in
  status)
    cmd_status
    ;;
  deploy-main)
    capture_bundle_stdin
    acquire_deploy_lock
    cmd_deploy_main
    ;;
  deploy-dashboard-server)
    capture_bundle_stdin
    acquire_deploy_lock
    deploy_dashboard_component \
      "$TLMC_DASH_SERVER_SUBDIR" \
      "$TLMC_DASH_SERVER_COMPOSE" \
      "$TLMC_DASH_SERVER_IMAGE" \
      "$TLMC_DASH_SERVER_ROLLBACK_IMAGE" \
      "$TLMC_DASH_SERVER_HEALTH_URLS" \
      "SK/sk.json"
    ;;
  deploy-dashboard-frontend)
    capture_bundle_stdin
    acquire_deploy_lock
    deploy_dashboard_component \
      "$TLMC_DASH_FRONTEND_SUBDIR" \
      "$TLMC_DASH_FRONTEND_COMPOSE" \
      "$TLMC_DASH_FRONTEND_IMAGE" \
      "$TLMC_DASH_FRONTEND_ROLLBACK_IMAGE" \
      "$TLMC_DASH_FRONTEND_HEALTH_URLS" \
      ""
    ;;
esac
