# Package 6 — Persistence / Lifecycle / Staged Stub

**Goal:** a payload can install itself, survive reboot, reload config at runtime,
respect a kill date, and run from an embedded config without `-c`.

Depends on: `00-contracts.md` §1 (`service.auto_install`, `service.level`,
`payload_id`), Package 2 (embedded config, stub artifact).

---

## 1. Embedded config fallback (`main.py`)

- When `-c/--config` is absent and `config/_embedded_config.yaml` exists
  (written at build time by `build/embed.py`), load it.
- When `-c` is given, current behaviour.
- Expose `payload_id` from config into fleet tags (`payload:<id>`) and into
  `general`/metadata so the operator sees which payload an agent came from.

## 2. Auto-persistence

- `service.auto_install: true` → on first run (no service unit/plist/registry
  entry), call `ServiceManager.install()` (and `start()` if not running under
  the service manager).
- `service.level: user` (default) → per-user unit:
  - Linux: `~/.config/systemd/user/<name>.service` (existing
    `service/linux_systemd.py` already uses `--user`).
  - macOS: `~/Library/LaunchAgents/<label>.plist` (existing).
  - Windows: user-level Run key fallback when pywin32/Admin is unavailable;
    service install when available.
- Guard against double-install (check unit path exists); never crash if the
  platform tool is missing — log and continue.
- `--no-persist` CLI flag to skip for testing.

## 3. Kill date + remote lifecycle

- Config: `self_destruct.kill_date` (ISO date `YYYY-MM-DD` or epoch) —
  checked in the main loop (every ~60 s); when passed, run
  `execute_self_destruct` (secure_wipe/remove_service/remove_program from
  config).
- `restart` and `self_destruct` command handlers (Package 3) must work with
  the running main loop:
  - `self_destruct`: set `_shutdown_requested` so the loop exits cleanly,
    then execute wipe.
  - `restart`: re-exec the process after a delay.
- Hot-switch runtime config:
  - Create `HotSwitch` + `ProfileManager` in `main.py`, register listeners
    for `capture.*`, `stealth.*`, `harvest.*`, `general.report_interval`.
  - Pass `HotSwitch` into `FleetAgent` so `update_config` and `apply_profile`
    work live.
  - Profiles load from `config/profiles/` + inline `profiles:` config.

## 4. Staged stub

- `server/app.py`: `GET /payload/{payload_id}/config` returns the YAML from
  the payload manifest (public endpoint, no auth; 404 if unknown). Optional
  `GET /payload/{payload_id}` metadata.
- Stub artifact (generated in Package 2, `build/scripts.py`): a tiny script
  or binary that:
  1. fetches `http://<listener>/payload/<payload_id>/config`,
  2. writes `~/.config/system-helper/config.yaml`,
  3. installs the service (if `service.auto_install`),
  4. starts the agent (or downloads the binary artifact if present).
- `build/embed.py` writes `config/_embedded_config.yaml` into the build tree
  and includes `config` package data.

## 5. Recording on the agent

- When `recording.enabled: true`, start `SessionRecorder` in `main.py` with
  the agent's screenshot capture (or PIL fallback), store in
  `recording.database_path`; stop on shutdown.
- The dashboard's session pages already read `recording.database_path` —
  ensure the agent writes to the same DB path or the synced copy. If agent and
  dashboard are on different machines, the recording DB must be shipped with
  captures (add to `_build_report_bundle` attachments or sync engine).

---

## Acceptance

- Run agent with no `-c` and an embedded config → starts, connects.
- `service.auto_install: true` on Linux → user systemd unit created and
  enabled; `systemctl --user status` shows it; second run does not duplicate.
- Kill date in the past → agent wipes data and exits within ~60 s.
- `apply_profile stealth` via Fleet → config changes live, listener updates
  (e.g. report interval).
- Stub: run on localhost → fetches config, writes file, starts agent.
- Tests: `tests/test_persistence.py` (embedded config, kill date, auto-install
  with mocked systemctl, hot switch listener).

## Out of scope (P2)

Self-update / binary replacement, privilege escalation, Windows service
hardening, scheduler tasks beyond systemd/launchd/Run-key.
