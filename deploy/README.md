# Deployment

Container compose dir on the host: `/opt/the-last-math-competition-autoresolver/`.

1. Append `deploy/Dockerfile.tlmc.snippet` to the host `Dockerfile` (before `ENTRYPOINT`).
2. Build with the pinned toolchain from `config.json` (`lean.toolchain`):
   `docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1 && docker compose up -d`
3. Inside the container: create the venv and install the package:
   `cd /The-Last-Math-Competition-AutoResolver && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`
4. Copy secrets (never via git): `scp -P <ssh-port> SK/sk.json root@your-server.example:/The-Last-Math-Competition-AutoResolver/SK/sk.json`
   then `chmod 600` it inside the container.
5. `tlmc db upgrade` then `tlmc sync`.

## Services (Plan 3)

1. Insert `deploy/entrypoint.snippet.sh` into the host `entrypoint.sh` (before the final `exec`)
   and add `init: true` to the service in `docker-compose.yml` so orphaned workers are reaped.
2. `docker compose up -d` (the image must contain `supervisor`, `gh`, `psql` and `zstd`).
3. Without a restart, start the services by hand inside the container:
   `mkdir -p /The-Last-Math-Competition-AutoResolver/var/logs && supervisord -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf`
4. Control: `supervisorctl -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf status|restart tlmc:*`.
   Restarting services does not stop running workers.
5. Services start at container boot only when `var/autostart` exists (`touch var/autostart`);
   remove it to keep the container from spending quota after a restart.
