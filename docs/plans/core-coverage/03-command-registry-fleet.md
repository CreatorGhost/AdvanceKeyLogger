# Package 3 — Command Registry + Agent Handlers + Dynamic Fleet UI

**Goal:** every capability the agent advertises is actually executable from the
Fleet UI, with a form generated from a server-side registry.

Depends on: `00-contracts.md` §2 (registry), §5 (enrollment/tags).

---

## 1. Agent handlers

### `fleet/commands.py`

Implement every action from `00-contracts.md` §2. Handlers are sync and
return JSON-serialisable dicts. Keep them defensive: wrap filesystem/shell
errors and return `{"error": "..."}` or raise (both are handled upstream —
`_process_command` reports `success: false` with `error`).

Implementation notes:
- `shell`: `subprocess.run(command, shell=True, capture_output=True, text=True,
  timeout=timeout or 60)`; truncate stdout/stderr to 64 KB.
- `list_dir`: `os.scandir`; sort dirs first; cap 1000 entries.
- `file_upload` (victim → operator): read file, cap at `max_bytes` (default
  2 MB), return `{name, size, sha256, content_b64}`; if larger, return
  `truncated: true` with first 2 MB.
- `file_download` (operator → victim): decode `content_b64`, verify `sha256`
  if given, write to `path` (create parent dirs), return `{path, size}`.
- `screenshot`: use existing screenshot capture (`capture/screenshot_capture.py`
  or `PIL.ImageGrab`), return PNG/JPEG base64 + temp path; cap 2 MB.
- `capture_start` / `capture_stop`: toggle a runtime override map on the
  `Agent`/`FleetAgent` instance (the main capture loop must read it — add a
  shared `runtime_overrides` dict passed from `main.py` into `FleetAgent`; when
  the key is `False` the capture plugin is skipped or started/stopped).
- `harvest`: call `HarvestScheduler.run_harvest()` (Package 4 wires storage);
  filter by `sources` if given; return `{items}` (secrets included — operator
  side only).
- `apply_profile`: use `config.profile_manager.ProfileManager` +
  `config.hot_switch.HotSwitch` (Package 6 wires HotSwitch into the agent).
  If not wired yet, return `{applied: false, error: "hot switch unavailable"}`.
- `update_config`: accept `{patch: dict}` (whitelist of safe runtime keys:
  intervals, capture toggles, stealth level, harvest settings) and/or
  `{profile: str}`. Apply to `self.config` and `HotSwitch` if present.
  Keep the old `ALLOWED_CONFIG_KEYS` flat form working.
- `restart`: schedule `os.execv(sys.executable, [sys.executable] + sys.argv)`
  after `delay` seconds in a daemon thread, or set a restart flag the main loop
  handles. Return `{status: "restarting"}` first.
- `self_destruct`: run `utils.self_destruct.execute_self_destruct` with
  `secure_wipe` from params/config; set `_shutdown_requested = True`.
- `recording_start` / `recording_stop`: instantiate/stop
  `recording.session_recorder.SessionRecorder` on the agent (Package 6).
- `rootkit_install` / `rootkit_uninstall`: `rootkit.manager.RootkitManager`.
- `sleep`: store `self._sleep_until = time.time() + seconds`; main loop
  respects it.

### `agent_controller.py`

- Replace `_register_default_handlers` body with a load from
  `fleet.commands.HANDLER_REGISTRY` (keep the 4 existing methods if you prefer;
  register specs for them in `fleet/commands.py`).
- Add `Agent.command_registry()` returning `list_commands()` for the API.
- Make sure `FleetAgent` (subclass) inherits the handlers — it calls
  `super().__init__(config)` (`fleet/agent.py:121`), so this is automatic once
  the base registers them.

### Result size / binary

- Keep JSON responses under ~2 MB. For larger files return
  `truncated: true` + `size` (chunked transfer is P2).

---

## 2. Dashboard API

### `dashboard/routes/fleet_dashboard_api.py`

```
GET    /commands/available                 # list_commands()
POST   /agents/{agent_id}/command          # existing; keep
POST   /commands/bulk   {agent_ids, action, parameters, priority}
GET    /agents/{agent_id}/commands         # existing
GET    /agents/{agent_id}/harvest          # harvest results for agent (Package 4 storage)
GET    /agents/{agent_id}/files            # recent file transfers (if stored)
POST   /agents/{agent_id}/tags             # {tags: [...]} -> update tags/campaign
```

- Bulk: enqueue the command for each online agent; return
  `{queued: [ids], skipped: [ids]}`.
- Tags: persist via `fleet_storage` (add `set_agent_tags` in Package 0 if
  missing).

### `dashboard/routes/fleet_api.py`

- Enrollment validation (Package 1).
- On register, derive `campaign` and `payload_id` from tags
  (`campaign:<x>`, `payload:<id>`); store in agent metadata if columns allow.

---

## 3. Fleet UI

### `dashboard/templates/fleet/agent_details.html`

- Replace the hard-coded `<select>` with a select populated from
  `GET /api/dashboard/fleet/commands/available`.
- When an action is chosen, render a parameter form from `spec.params`
  (text/number/checkbox/textarea-for-dict) + a **Raw JSON** toggle.
- Destructive actions (`self_destruct`, `shutdown`, `restart`, `file_download`
  overwriting) show a confirm dialog.
- Command history table: render result summary (stdout, file link, size,
  truncated badge); expandable raw JSON.
- Tabs or cards: **Commands**, **Harvest**, **Files**, **System**.

### `dashboard/templates/fleet/index.html`

- Agent table: tags/campaign column, status, last seen, platform, IP.
- Multi-select checkboxes + bulk action bar (pick action, fill params, send).
- Filter by tag/campaign.

### `dashboard/static/js/fleet-commands.js` (new)

Form builder from param schema, send, poll history every 5 s.

---

## Acceptance

- `GET /api/dashboard/fleet/commands/available` returns all actions with
  params.
- From UI on a local agent: `shell` `echo hi` returns `hi`; `list_dir` lists
  home; `screenshot` returns an image; `file_upload` of a small file returns
  base64; `file_download` writes it back; `harvest` returns items;
  `self_destruct` wipes and stops the agent.
- Unknown action still returns `Unknown action: ...`.
- Tests: `tests/test_fleet_commands.py` (registry serialisation, each handler
  with tmp paths, file round-trip, shell timeout, base64 cap).

## Out of scope (P2)

Interactive live shell (WebSocket), chunked/resumable file transfer, port
forwarding, SOCKS proxy, self-update.
