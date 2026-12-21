# Package 2 — Payload Builder (`build/` + API + UI)

**Goal:** from the dashboard, fill a form → preview config → generate artifacts
(config, deploy script, single binary, staged stub) → download.

Depends on: `00-contracts.md` §3 (payload manifest), Package 1 (listener URL +
public key + enrollment keys).

---

## 1. `build/` package (new)

```
build/
  __init__.py
  pipeline.py          # CLI + library entry: build_payload(...)
  config_builder.py    # merge base defaults + form values -> YAML
  string_encryptor.py  # AST string encryption (Fernet) -> rewritten source
  nuitka_config.py     # platform flags + innocuous metadata
  embed.py             # embed config into built artifact / _embedded_config.py
  scripts.py           # deploy.sh / deploy.ps1 / deploy.cmd generators
```

### `build/config_builder.py`

```python
def build_config(form: dict[str, Any], base_path: str | None = None) -> dict[str, Any]
def to_yaml(cfg: dict[str, Any]) -> str
```
- Start from `config/default_config.yaml`; deep-merge the form overrides
  (reuse `config/settings.py::_deep_merge` or `config/profile_manager.py`).
- Form shape (keep flat, document in docstring):
  `name, campaign, tags, target_os, payload_id, kill_date, report_interval,
   listener_url, server_public_key, transport_method, failover, captures{...},
   stealth{level, subsystems...}, harvest{...}, recording{...}, fleet{...},
   sync{...}, self_destruct{...}`.
- Validate: `listener_url` non-empty for http/websocket, `server_public_key`
  non-empty when `encryption.enabled`, `target_os` in linux/darwin/windows.
- Always set `payload_id`, `fleet.agent.controller_url`, and
  `fleet.agent.enrollment_key` when given.

### `build/pipeline.py`

```python
def build_payload(config_path: str, target: str, level: str,
                  output_dir: str, output_name: str = "system_service",
                  embed: bool = True) -> dict[str, Any]
# returns {"artifact_path", "size", "sha256", "kind": "binary"}
```
- `standard`: Nuitka `--onefile` with includes for `capture`, `transport`,
  `stealth`, `harvest`, `fleet`, `c2`, `sync`, `pipeline`, `engine`,
  `biometrics`, `profiler`, `service`, `storage`, `utils`, `config`, `crypto`,
  `recording`, `rootkit`, `main`.
- `hardened`: + `string_encryptor` on a temp copy of the source tree + symbol
  strip + `--python-flag=no_docstrings,no_annotations`.
- `maximum`: + UPX (`--upx-dir` if available; skip gracefully if not).
- `embed=True`: write the config into the build temp tree as
  `config/_embedded_config.yaml` and include it; `main.py` (Package 6) loads it
  when `-c` is absent.
- Platform metadata: app name/company/description innocuous per OS.
- CLI:
  ```
  python -m build.pipeline --config config.yaml --target linux \
      --level hardened --output dist/ [--name system_service] [--no-embed]
  ```
  Prints JSON result on stdout.
- If `nuitka` is not installed: return a clear error (`{"error": "nuitka not installed"}`)
  — do not crash the dashboard.

### `build/string_encryptor.py`

- Walk `.py` files in a temp copy; for string literals matching sensitive
  patterns (URLs, "keylogger", paths, service names, C2 domains) replace with
  `_sdec(b"...")`; emit `_sdec` helper with Fernet key (key lives in generated
  `_strkey.py`; note it is extractable — obfuscation only).
- Must not break imports/docstrings; skip `__init__` re-export strings.

### `build/scripts.py`

Generate deploy scripts with the config embedded or downloaded:
- `deploy.sh`: create venv, `pip install -e .` (or use binary if provided),
  write `~/.config/system-helper/config.yaml`, run `main.py -c ...`, optional
  `service install && service start`.
- `deploy.ps1`: same for Windows (Python launcher, `-m main`, service install).
- `deploy.cmd`: thin wrapper calling `deploy.ps1`.
- Embed the listener URL + fleet URL + enrollment key as script variables.
- A `stub` artifact: minimal script/binary that fetches
  `GET <listener>/payload/<payload_id>/config` on first run and writes the
  config. Add that GET endpoint to `server/app.py` (public, keyed by payload_id,
  stores configs from the payload manifest).

---

## 2. Dashboard API — `dashboard/routes/payload_api.py` (new)

Prefix `/api/dashboard/payloads`, auth `get_current_user_api`.

```
GET    /templates                     # presets: stealth, full_capture, harvest_only + saved templates
POST   /preview        {form}        # -> {config_yaml, config_hash, warnings[]}
POST   /build          {form, artifacts: ["config","script","binary","stub"]}
                                      # -> {job_id}  (background task; Nuitka is slow)
GET    /jobs/{job_id}                 # -> {status: queued|running|done|error, progress, result, error}
GET    /                              # list payloads (manifest)
GET    /{id}                          # detail
GET    /{id}/download/{kind}          # FileResponse (config|script|binary|stub)
DELETE /{id}                          # remove row + artifacts
```

- Build jobs in an in-memory dict + `asyncio.create_task` (or
  `run_in_executor`); persist the payload row on completion.
- Artifacts stored under `data/payloads/<payload_id>/`.
- Default form values come from Listener status (URL = `http://<host>:<port>/ingest`,
  public key = listener public key, controller URL = dashboard `/api/v1/fleet`).
- `config` and `script` artifacts must complete synchronously/instantly; only
  `binary` needs the background job. If only config+script requested, still
  return a job id (uniform) but finish in milliseconds.

---

## 3. Frontend

### `dashboard/templates/payload_builder.html` (new)

Layout: two columns — form (left), live YAML preview + build results (right).

Form sections (collapsible):
1. **Target** — name, campaign, tags, OS (linux/darwin/windows), arch,
   payload ID (auto, readonly), kill date, report interval.
2. **Listener** — URL, server public key (auto-filled from `/listener/status`,
   editable), transport method, failover chain, TLS verify/pin.
3. **Capture** — toggles + key options for keyboard, mouse, screenshot,
   clipboard, window, audio.
4. **Stealth** — level selector + per-subsystem checkboxes (process mask, FS
   cloak, log control, detection awareness, network normalizer, memory cloak,
   image scrubber, env sanitizer, crash guard, hollowing, ETW, rootkit).
5. **Harvest** — sources, interval, change detection, exfil.
6. **Recording** — enable, idle screenshot, retention.
7. **Fleet** — enable, controller URL (auto), capabilities, enrollment key
   (dropdown from enrollment keys).
8. **Sync** — batch, interval, compression.
9. **Self-destruct** — secure wipe, remove service/program.

Actions:
- **Preview YAML** → calls `/preview`, shows YAML + warnings.
- **Generate** → choose artifacts (config / script / binary / stub) → calls
  `/build`, polls `/jobs/{id}`, shows progress; on done shows download buttons.
- **Save as template** / load preset.
- **Build history** table below: name, target, level, created, artifacts,
  download, delete.

### `dashboard/static/js/payload-builder.js` (new)

- Serialize form → `form` object matching `build_config` shape.
- Poll job every 1 s; render progress.
- Copy YAML button.

### Navigation

Add `Payload` to `base.html` sidebar + command palette; page route in
`pages.py`: `/payload` → `payload_builder.html`, `page="payload"`.

---

## Acceptance

- Listener running → open Payload → listener URL and public key pre-filled.
- Preview returns valid YAML; `Settings(tmp_yaml)` loads without error.
- Build `config` + `script` → both downloadable; deploy script runs on
  localhost and the agent connects to the listener and fleet.
- Build `binary` on a machine with Nuitka → single executable runs and sends
  captures; without Nuitka → job shows a clear error, config/script still work.
- Payload history persists across dashboard restart.
- Tests: `tests/test_build_pipeline.py` (config builder merge/validation, YAML
  round-trip, script generation, payload manifest CRUD; mock Nuitka).

## Out of scope (P2)

Code signing, installer packages (`.pkg`/`.msi`), `.lnk`/macro wrappers,
self-update, anti-VM build checks.
