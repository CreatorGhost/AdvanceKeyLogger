# Package 1 — Listener Manager + Listener UI

**Goal:** start/stop the E2E ingest server and manage its keys/clients from the
dashboard, so the payload builder can auto-fill the listener URL and public key.

Depends on: `00-contracts.md` §4.

---

## Backend

### `server/manager.py` (skeleton in Package 0; fill in here)

- Subprocess-backed: `python -m server.run --config data/listener_config.yaml --host <host> --port <port>`.
  Use `subprocess.Popen` with `start_new_session=True`; capture stdout/stderr
  to `data/logs/listener.log`.
- `start()`: if already running (check PID + `os.kill(pid, 0)`), return status.
  Write `data/listener_config.yaml` from the `listener:` config section
  (mirror `config/server_config.example.yaml` keys under `e2e_server:`).
- `stop()`: SIGTERM, wait up to 10 s, SIGKILL; clear PID.
- `status()`: `{running, pid, host, port, uptime_seconds, storage_dir, captures_db, public_key}`.
- `generate_keys()`: call `server.keys.generate_server_keypair(key_store_path)`
  and return the base64 public key.
- `public_key()`: load existing key from `server.keys` / key store; `""` if none.
- `list_clients()` / `add_client()` / `remove_client()`: read/write
  `server_data/clients.json` via `server.clients.ClientRegistry` (or read the
  file directly; check `server/clients.py` for the format).
- `update_config(patch)`: validate allowed keys, persist, mark `restart_required`.
- Config mismatch warning: if `listener.captures_db` != `storage.sqlite_path`
  (the DB the dashboard reads), include `db_mismatch: true` in `status()`.

### `dashboard/routes/listener_api.py` (new)

Endpoints from `00-contracts.md` §4. Auth: `get_current_user_api`.
CSRF: POST/PUT/DELETE need the CSRF header (same pattern as existing JS).

Also add fleet/enrollment endpoints here or in `fleet_dashboard_api.py`:

```
GET    /api/dashboard/enrollment-keys
POST   /api/dashboard/enrollment-keys          {label}
DELETE /api/dashboard/enrollment-keys/{key}
```

### Fleet enrollment validation (`dashboard/routes/fleet_api.py`, `fleet/controller.py`)

- `fleet.enrollment.required` true → `RegisterRequest.enrollment_key` must be
  in the non-revoked key list, else 403.
- On success store the key on the agent row (column exists) and keep the tag.
- `fleet.enrollment.required` false → current behaviour (accept any).

### `dashboard/app.py`

- Lifespan: create `ListenerManager` from the `listener:` config, store on
  `app.state.listener_manager`; stop it on shutdown.
- Register `listener_api_router` under `/api/dashboard`.

---

## Frontend

### `dashboard/templates/listener.html` (new)

Sections:
1. **Server status** — running/stopped pill, PID, host:port, uptime, start /
   stop / restart buttons.
2. **Server key** — public key (monospace, copy button), Generate / Rotate.
3. **Clients** — table of allowed client keys with add/remove; registration
   tokens / open-registration toggle if exposed.
4. **Config** — host, port, storage_dir, captures_db, TLS cert/key, max payload,
   rate limit; Save (marks restart required).
5. **Enrollment keys** — list, create (label), revoke, copy.
6. **Fleet controller** — status, agent count.

### `dashboard/static/js/listener.js` (new)

Fetch/poll status every 5 s while page visible; wire buttons; copy-to-clipboard.

### Navigation

Add `Listener` (and later `Payload`, `Harvest`) to:
- `dashboard/templates/base.html` sidebar (`nav-item`) and command palette
  (`cmd-item`).
- `dashboard/routes/pages.py` page route:
  `@pages_router.get("/listener")` → `listener.html`, `page="listener"`.

---

## Acceptance

- Start listener from UI → `curl http://localhost:8000/health` returns
  `{"status":"ok"}`; Stop → connection refused.
- Generate key → public key shown and copied; `server_data/keys/` contains the
  new keypair.
- Add a client key → `server_data/clients.json` updated; `/ingest` accepts it.
- Enrollment key: create → register agent with it → agent listed with key;
  revoke → next registration rejected when `required: true`.
- Tests: `tests/test_listener_manager.py` (start/stop/status with a free port,
  key generation, client add/remove).

## Out of scope (P2)

DNS tunnel listener (UDP 53), HTTPS covert endpoint, domain-fronting host,
log-tail streaming.
