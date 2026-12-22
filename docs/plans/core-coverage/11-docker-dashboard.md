# Package 11 — Dockerized Dashboard + Listener (Isolation)

**Goal:** the whole operator side — dashboard, fleet controller, ingest
listener, payload builder, storage — runs in a Docker container so nothing it
does can touch the operator's personal filesystem. Everything is controllable
from the dashboard UI inside the container.

Depends on: Packages 1–7 (already landed in the working tree).

---

## 1. Current state

- `Dockerfile.server` — runs only `python -m server.run`; no dashboard, no
  fleet, no payload builder.
- `Dockerfile.agent` / `Dockerfile.test` — victim / test images.
- `docker-compose.test.yml` — test-only: runs server + dashboard in one
  container as **root**, mounts `./config`, `./server_data`, `./data` from the
  host, passes `--admin-pass` on the command line, test JWT secret.
- No production compose file, no non-root user, no resource limits, no
  read-only root filesystem, no healthcheck on the dashboard.

---

## 2. Target architecture

```
host (only two ports published, bound to 127.0.0.1)
  └─ container "akl-operator"  (non-root, no host mounts)
       ├─ dashboard.run  :8080  (UI + fleet API + payload API)
       ├─ server.run     :8000  (managed child process by ListenerManager)
       └─ volumes: akl-data:/data, akl-server-data:/server_data, akl-config:/config
```

- **No host bind mounts.** All state lives in named Docker volumes. The
  operator's `$HOME` and repo checkout are never mounted.
- **Builds run in-container.** `build/pipeline.py` writes to
  `/data/payloads/<id>/`; Nuitka output stays in the volume and is downloaded
  through the dashboard.
- **Non-root.** Dedicated `app` user (uid/gid 1000); `/data` etc. chowned.
- **Least privilege.** `no-new-privileges`, `cap_drop: ALL`, no Docker socket,
  no `privileged`, no host network.
- **Bounded resources.** memory / CPU / pids limits so a Nuitka build or a
  runaway listener cannot starve the host.

---

## 3. Files to add

### `Dockerfile.dashboard` (new)

- Base `python:3.11-slim-bookworm`.
- System packages: `curl`, `sqlite3`, `build-essential`, `patchelf`, `ccache`,
  `python3-dev`, `upx-ucl` (optional), `dnsutils` (for listener checks).
- `pip install --no-cache-dir -e ".[all]"` (or explicit list from
  `Dockerfile.server` + `build` deps). Do **not** install agent-only GUI deps.
- Create user `app` (uid 1000), dirs `/data /server_data /config /app/logs`
  owned by `app`.
- Copy repo to `/app`; `USER app`; `WORKDIR /app`.
- Env defaults:
  ```
  APP_ENV=production
  PYTHONUNBUFFERED=1
  SVC_GENERAL__DATA_DIR=/data
  SVC_STORAGE__SQLITE_PATH=/data/captures.db
  SVC_FLEET__DATABASE_PATH=/data/fleet.db
  SVC_FLEET__ENABLED=true
  SVC_RECORDING__DATABASE_PATH=/data/sessions.db
  SVC_RECORDING__FRAMES_DIR=/data/sessions/frames
  SVC_PAYLOAD__OUTPUT_DIR=/data/payloads
  SVC_PAYLOAD__DATA_DIR=/data/payloads
  SVC_LISTENER__HOST=0.0.0.0
  SVC_LISTENER__PORT=8000
  SVC_LISTENER__STORAGE_DIR=/server_data
  SVC_LISTENER__KEY_STORE_PATH=/server_data/keys/
  SVC_LISTENER__CAPTURES_DB=/data/captures.db
  ```
- `EXPOSE 8080 8000`.
- `HEALTHCHECK` → `curl -fsS http://127.0.0.1:8080/login >/dev/null` (or a
  dedicated `/api/health` endpoint — add one, no auth).
- Entrypoint: `python -m dashboard.run --host 0.0.0.0 --port 8080 --enable-fleet`
  (admin password from env `AKL_ADMIN_PASS`, see below).

### `docker-compose.yml` (new, production)

```yaml
services:
  operator:
    build:
      context: .
      dockerfile: Dockerfile.dashboard
    container_name: akl-operator
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:8080"   # dashboard UI
      - "127.0.0.1:8000:8000"   # ingest listener (managed inside container)
    volumes:
      - akl-data:/data
      - akl-server-data:/server_data
      - akl-config:/config
    environment:
      APP_ENV: production
      AKL_ADMIN_PASS: ${AKL_ADMIN_PASS:?set AKL_ADMIN_PASS}
      SVC_FLEET__AUTH__JWT_SECRET: ${AKL_JWT_SECRET:?set AKL_JWT_SECRET}
      SVC_FLEET__AUTH__ALLOW_DEFAULT_SECRET: "false"
    security_opt: ["no-new-privileges:true"]
    cap_drop: ["ALL"]
    read_only: true
    tmpfs: ["/tmp", "/app/logs"]
    mem_limit: 2g
    cpus: 2
    pids_limit: 512
    healthcheck:
      test: ["CMD-SHELL", "curl -fsS http://127.0.0.1:8080/login >/dev/null || exit 1"]
      interval: 15s
      timeout: 5s
      retries: 5
volumes:
  akl-data:
  akl-server-data:
  akl-config:
```

Notes:
- `AKL_ADMIN_PASS` / `AKL_JWT_SECRET` in `.env` (gitignored) or `docker secret`;
  never on the command line.
- With `read_only: true`, the writable paths must be volumes or tmpfs
  (`/data`, `/server_data`, `/config`, `/tmp`, `/app/logs`). If `-e .` install
  needs writes at runtime, move install into build and add `--no-build-isolation`
  or keep `/app` writable in v1 (drop `read_only` until verified).
- Dashboard page shows `PUBLIC_LISTENER_URL` / `PUBLIC_DASHBOARD_URL` from env
  (default `http://127.0.0.1:8000/ingest`, `http://127.0.0.1:8080/api/v1/fleet`)
  because container-internal `localhost` differs from the operator's browser.
  Add these two env vars and use them as payload-builder defaults.

### Listener-manager changes for container

- `server/manager.py` currently starts `server.run` with paths from the
  `listener:` config; make sure it uses the env-overridden paths and
  `--host 0.0.0.0 --port 8000` inside the container.
- Listener PID/log files go to `/data/listener.pid` and `/data/logs/listener.log`.
- Ensure the manager stops the child on SIGTERM (dashboard lifespan already
  calls `stop()`; verify with `docker stop` → no orphan `server.run`).

### `server/app.py` health

- Add `GET /api/health` (or `/health` already exists on listener) for the
  dashboard container healthcheck; `/login` works without auth today.

---

## 4. Isolation guarantees (acceptance)

1. `docker compose up -d --build` → dashboard reachable at
   `http://127.0.0.1:8080`, listener startable from `/listener`.
2. `docker compose exec operator sh -c 'echo $HOME; ls /data'` → `/home/app`,
   data only in volumes.
3. Host repo working tree shows **no new files** after: generating a key,
   building a payload, running an agent, harvesting, uploading files.
4. `docker inspect` shows: non-root user, `no-new-privileges`, `cap_drop: ALL`,
   no host bind mounts, no docker socket, only 8080/8000 published on
   127.0.0.1.
5. `docker stop` → container exits cleanly; listener subprocess is gone;
   restart keeps data (named volumes).
6. Memory/CPU limits enforced (`docker stats` capped).
7. `docker compose down -v` wipes everything (reset path).

---

## 5. Builds inside the container

- `build/pipeline.py` runs Nuitka inside the container for `--target linux`
  (matching the container OS). Document that Windows/macOS binaries require a
  matching build host or a `--target` runner; the config/script/stub artifacts
  work for any target from the Linux container.
- Add `nuitka` to an optional `[build]` extra in `pyproject.toml` and install
  it in `Dockerfile.dashboard` (it is already referenced in
  `docs/build-obfuscation.md`).
- Build job output path must be inside `/data/payloads` so the download
  endpoint can serve it.

---

## 6. Dev / test workflow

- Keep `docker-compose.test.yml` for the agent simulator; add a
  `dashboard` profile or reuse the same image.
- Smoke script `scripts/verify-docker-dashboard.sh`: build, up, wait healthy,
  login, start listener, preview payload, download config, `docker compose down`.
- Update `README.md` Quick Start with the Docker path as the default operator
  setup and the venv path as the dev fallback.
