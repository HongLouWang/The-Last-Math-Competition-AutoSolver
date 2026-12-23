#!/usr/bin/env bash
set -euo pipefail

export TLMC_ROOT="${TLMC_ROOT:-/app}"
export TLMC_VAR_DIR="${TLMC_VAR_DIR:-$TLMC_ROOT/var}"
mkdir -p "$TLMC_VAR_DIR/logs"

# Ensure a safe default config.json exists when running one-off commands or first boot
if [ ! -f "$TLMC_ROOT/config.json" ] && [ -z "${TLMC_CONFIG:-}" ] && [ -f "$TLMC_ROOT/config.example.json" ]; then
  cp "$TLMC_ROOT/config.example.json" "$TLMC_ROOT/config.json"
fi

# If an explicit command is supplied (e.g. `tlmc demo`, `tlmc doctor`, `bash`), execute it directly
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

# Default container boot: apply migrations when enabled, then start services only if opted-in
if [ "${TLMC_AUTO_MIGRATE:-1}" = "1" ]; then
  tlmc db upgrade
fi

if [ -f "$TLMC_VAR_DIR/autostart" ] || [ "${TLMC_AUTOSTART:-0}" = "1" ]; then
  exec supervisord -n -c "$TLMC_ROOT/docker/supervisord.conf"
fi

echo "[tlmc] Container is ready (autostart is disabled to avoid spending quota automatically)."
echo "[tlmc] Run a zero-account demo:   docker compose run --rm app tlmc demo --real-toolchain"
echo "[tlmc] Check environment health:  docker compose run --rm app tlmc doctor --offline"
echo "[tlmc] Enable background daemons: touch var/autostart && docker compose restart app"
exec tail -f /dev/null
