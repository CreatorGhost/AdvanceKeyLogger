# Package 8 — Wiring Audit: Built but Not (Fully) Wired

Audit of the working tree after the Command Code run (2026-12-21). Goal: every
subsystem that already exists is reachable and controllable from the dashboard,
and nothing important is left as dead code.

---

## 1. Verified wired (already landed)

| Subsystem | Wiring point | Dashboard control |
|---|---|---|
| Harvest scheduler | `main.py:939` starts `HarvestScheduler`; results exfiltrated via `server/data_bridge.py` → `harvest_items` | `/harvest` page, `harvest_api.py`, `harvest` command |
| Session recording (agent) | `main.py:891` starts `SessionRecorder` | `/sessions`, replay, `recording_start/stop` |
| C2 beacon (client) | `main.py:1056` starts `C2Beacon` (`dns`, `https_covert`, `domain_fronting`) | payload builder C2 section; no server-side listener yet (see §2.4) |
| Hot switch / profiles | `main.py:760-765` creates `ProfileManager` + `HotSwitch` | `apply_profile` / `update_config` commands |
| Process hollowing / ETW evasion | `stealth/core.py:174-179` | payload builder stealth toggles |
| Domain-fronting transport | `transport/__init__.py` registers `c2.domain_fronting` | transport selector |
| Listener manager | `server/manager.py`, `app.state.listener_manager` | `/listener` page, `listener_api.py` |
| Payload builder | `build/` package, `payload_api.py` | `/payload` page |
| Command registry | `fleet/commands.py`, 20+ handlers | dynamic form in `fleet/agent_details.html` + `fleet-commands.js` |
| Enrollment keys | `storage/fleet_storage.py`, `fleet_api.py` | listener page |
| Agent filter / timeline / alerts | `agent_api.py`, `alerts_api.py`, `agent_timeline.html` | captures/screenshots/live pages, header bell |

---

## 2. Still unwired or partial (ranked)

### 2.1 `stealth/image_scrubber.py` — instantiated, never called
`stealth/core.py:166` creates `self.image_scrubber = ImageScrubber()` but
nothing ever calls `strip_metadata()` / `strip_and_save()` / `clean_existing_file()`.

**Wire it:**
- In the screenshot path (`capture/screenshot_capture.py` / `main.py` before
  storing/attaching an image): when `stealth.enabled` and level ≥ `high`, strip
  EXIF before writing to disk / sending.
- Expose a `scrub_images` command (or stealth status field) so the operator can
  scrub existing files on demand.
- Test: screenshot with EXIF → stored file has no EXIF.

### 2.2 `capture/adaptive_engine.py` + `capture/resource_manager.py` — never imported
Both are complete modules with no callers anywhere (`grep` finds only their own
files). They implement adaptive capture policy and CPU/mem/disk budgets.

**Wire them:**
- `main.py`: create `AdaptiveEngine` and `ResourceManager` from config
  (`adaptive:` / `resources:` sections); query the policy each loop iteration;
  skip/adjust capture when over budget; wrap expensive capture calls in
  `rm.budget(...)`.
- Config keys: `adaptive.enabled`, `adaptive.base_interval`, `resources.enabled`,
  `resources.cpu_limit`, `resources.memory_limit`, `resources.disk_limit_mb`.
- Expose status in `get_status` and a `set_budget` / `set_adaptive` command.
- Tests: policy skips screenshots at high CPU; budget denies when over limit.

### 2.3 Settings / profiles are read-only from the UI
`dashboard/routes/api.py:515` exposes only `GET /api/config`. There is no write
endpoint and no profile CRUD UI, so runtime config changes still need YAML edits
or a fleet command.

**Add:**
- `PUT /api/dashboard/config` — whitelist of safe keys (intervals, capture
  toggles, stealth level, harvest settings), validates types, calls `HotSwitch`
  when the dashboard hosts the agent; returns accepted/rejected.
- `GET/POST/PUT/DELETE /api/dashboard/profiles` — CRUD on
  `config/profiles/*.yaml` (reuse `config/profile_manager.py`).
- Settings page: editable form + profiles list + "push to agent" button
  (sends `apply_profile` / `update_config` to selected agents).
- Tests: invalid key rejected, valid patch applied, profile round-trip.

### 2.4 C2 listener side missing
`c2/beacon.py` (client) is wired, and `dns` / `https_covert` /
`domain_fronting` transports are registered — but `server/app.py` only exposes
`/health`, `/payload/{id}/config`, `/payload/{id}`, `/register`, `/ingest`.
There is no DNS responder (UDP 53), no HTTPS-covert endpoint, no domain-front
host configuration.

**Add (minimum viable):**
- `server/covert.py`: HTTP endpoint `/collect` accepting covert-encoded
  beacons (`c2/https_covert.py` format) and returning queued commands in the
  same encoding; store beacons in a table; show in a C2 tab on the listener
  page.
- DNS: a UDP listener on port 53 (or configurable) that decodes
  `c2/dns_tunnel.py` queries and replies with TXT commands; run inside the
  listener container; UI shows zone + nameserver to put in payload config.
- Domain fronting needs a CDN in front; document required DNS/CDN setup and
  expose `front_domain`/`real_host` fields (already in payload form).
- Tests: loopback DNS query round-trip; HTTPS-covert POST round-trip.

### 2.5 Docker: dashboard is not containerized
Only `Dockerfile.server` (runs `server.run`, not the dashboard) and
`docker-compose.test.yml` (test-only, root, host bind mounts) exist. See
`11-docker-dashboard.md`.

### 2.6 Rootkit native build is manual
`rootkit/native/` C sources are built by hand (`make`, `clang`), and
`rootkit.auto_compile` is untested. Add the toolchain to the agent image /
document it; surface rootkit status in `get_status` and the UI (already
`rootkit_install`/`rootkit_uninstall` commands exist). Auto-enable only at
`maximum` — keep that.

### 2.7 Leftovers
- `credentials.example.json` — no code references it (only `credentials.json.example`).
- `plugins/` — plugin loader is not wired into `main.py`; either wire
  `plugins/` discovery or delete the directory.
- `capture/adaptive_engine.py`, `capture/resource_manager.py` — see §2.2.
- `--self-destruct` local CLI still prompts on stdin; remote command works.

---

## 3. Dashboard controllability matrix (target: 100% UI)

| Capability | Page | Status |
|---|---|---|
| Start/stop listener, keys, clients, enrollment | `/listener` | ✅ |
| Build payload (config / script / binary / stub), history, download | `/payload` | ✅ |
| Configure transport, capture, stealth, harvest, recording, sync, self-destruct | `/payload` | ✅ |
| Register / view agents, send any command, bulk, tags | `/fleet` | ✅ |
| Shell, list dir, file up/down, screenshot, capture start/stop, harvest, profiles, restart, self-destruct | `/fleet/agents/{id}` | ✅ |
| Harvest results + trigger | `/harvest` | ✅ |
| Captures / screenshots / sessions / live filtered by agent | `/captures`, `/screenshots`, `/sessions`, `/live` | ✅ |
| Per-agent timeline | `/agents/{id}` | ✅ (verify template renders) |
| Alerts | header bell | ✅ |
| Edit global settings / profiles | `/settings` | ❌ read-only → §2.3 |
| C2 beacon traffic + covert listener config | `/listener` | ❌ → §2.4 |
| Adaptive capture / resource budget controls | `/settings` or `/fleet` | ❌ → §2.2 |
| Carrier Studio (image/video stego) | `/carrier` | ❌ new → `10-carrier-stego.md` |

---

## 4. Priority

1. **Dockerize the dashboard + listener** (`11-docker-dashboard.md`) — isolation
   from the operator's personal machine is a hard requirement.
2. **Wire `image_scrubber`, `adaptive_engine`, `resource_manager`** — dead code
   today, small diffs.
3. **Settings + profiles write API/UI** — removes the last YAML-only step.
4. **C2 listener endpoints** (HTTPS-covert first, DNS second).
5. **Carrier Studio** (`10-carrier-stego.md`).
6. Clean up leftovers (`credentials.example.json`, `plugins/`).
