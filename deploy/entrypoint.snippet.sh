# --- TLMC AutoResolver services (insert into the host entrypoint.sh before the final exec) ---
TLMC_DIR=/The-Last-Math-Competition-AutoResolver
if [ -x "$TLMC_DIR/.venv/bin/tlmc" ] && [ -f "$TLMC_DIR/SK/sk.json" ]; then
  mkdir -p "$TLMC_DIR/var/logs"
  supervisord -c "$TLMC_DIR/deploy/supervisord.conf"
fi
