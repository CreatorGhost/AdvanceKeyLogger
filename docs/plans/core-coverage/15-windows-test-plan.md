# Package 15 — Windows Test Execution Plan (current UTM VM)

Concrete run plan for the VM that is up now, with **what the dashboard shows**
for every test. Strategy: `13-e2e-test-plan.md`; closure gate:
`14-closure-checklist.md`.

## 0. Environment status (checked 2026-12-22)

| Item | State |
|---|---|
| VM `Windows` (UTM) | **started**, IP `192.168.64.2` |
| OS | Windows 11 **Home**, 26H2, build 26300.9457, ARM64 |
| UTM guest agent | **working** — `utmctl exec "Windows" --cmd ...` returns output |
| VM → operator host | `Test-NetConnection 192.168.64.1 -Port 18080` = **True** |
| Operator container | healthy on `127.0.0.1:18080` / `0.0.0.0:18000`, listener running |
| Python / git in VM | **not installed yet** |
| `C:\akl`, fixtures, snapshot | **not yet** |

VM prep can now be automated from the Mac via `utmctl exec` + `utmctl file push`
(no GUI clicking needed):
1. Push `akl-src.zip`, `tests/e2e/windows/*.ps1`, fixtures (or fetch from
   `http://192.168.64.1:9000` after `~/akl-test/serve.sh`).
2. Run `windows_setup.ps1` (Python 3.12 ARM64, `C:\akl\venv`, deps, pywin32),
   `seed_fixtures.ps1`; install Edge/Chrome + a dummy saved login.
3. UTM snapshot `clean-base`.
4. Note: the VM is **Home** edition (no Hyper-V/RDP server by default; fine).
   UTM guest agent gives us shell + file push.

---

## 1. What the dashboard shows / logs (display map)

| Data | Dashboard page | API | DB / evidence |
|---|---|---|---|
| Agent online/offline, hostname, OS, IP, tags, campaign | **Fleet** `/fleet` | `/api/dashboard/fleet/agents` | `fleet.db: agents` |
| Agent system metrics (CPU/mem/disk), capabilities | **Fleet → agent** (System tab) | `/api/dashboard/fleet/agents/{id}` | `fleet.db: heartbeats` |
| Command queue + results (stdout, files, errors) | **Fleet → agent** (Commands tab) | `/api/dashboard/fleet/agents/{id}/commands` | `fleet.db: commands` |
| Keylog with window title/app | **Captures** `/captures` (agent filter) | `/api/captures?agent_id=` | `captures.db: captures type=keystroke` |
| Screenshots (gallery, EXIF scrubbed) | **Screenshots** `/screenshots` | `/api/screenshots` | `captures` type=screenshot + files |
| Clipboard captures | **Captures** | `/api/captures` | `captures` type=clipboard |
| Window titles | **Captures** | `/api/captures` | `captures` type=window |
| Mouse clicks | **Captures** | `/api/captures` | `captures` type=mouse |
| Audio clips | **Captures** | `/api/captures` | `captures` type=audio |
| Session recording + replay | **Sessions** `/sessions`, `/sessions/{id}/replay` | `/api/sessions`, `/timeline` | `sessions.db` + frames |
| Live feed | **Live** `/live` (WebSocket) | `/ws/dashboard` | — |
| Activity heatmap / summary | **Analytics** `/analytics` | `/api/analytics/*` | `captures.db` |
| Per-agent unified timeline | **Agents** `/agents/{id}` | `/api/dashboard/agents/{id}/timeline` | all tables |
| Harvested creds/keys/cookies | **Harvest** `/harvest` (filter, redact, export, trigger) | `/api/dashboard/harvest/items` | `captures.db: harvest_items` |
| Files uploaded from agent | **Fleet → agent** (Files tab) | `/api/dashboard/fleet/agents/{id}/files` | `fleet.db` / command results |
| Listener state, key, clients, C2 beacons | **Listener** `/listener` (Status, C2 tabs) | `/api/dashboard/listener/*` | `/data/listener_config.yaml`, `c2_beacons` |
| Payloads, bundles, build history | **Deploy** `/deploy`, `/payload` | `/api/dashboard/presets`, `/deploy/oneclick`, `/payloads` | `fleet.db: payloads`, `/data/payloads/` |
| Carrier history + verify | **Carrier** `/carrier` | `/api/dashboard/carriers/*` | `/data/carriers/` |
| Alerts (agent online/offline, listener, harvest) | header bell + **Overview** | `/api/dashboard/alerts` | in-memory ring + WS |
| Config + profiles | **Settings** `/settings` | `/api/dashboard/config`, `/profiles` | `config/profiles/*.yaml` |

---

## 2. Tests to run (in order)

Each test: **Action on Windows/UI → Expected → Dashboard view (evidence)**.

### Phase A — Prep & deployment
| ID | Action | Expected | Dashboard / evidence |
|---|---|---|---|
| A0 | Push repo + scripts, run `windows_setup.ps1`, `seed_fixtures.ps1`, snapshot | `imports ok`; fixtures exist | `utmctl exec` output |
| A1 | `/deploy` → preset **Recon (quick)** → target Windows → Deploy | listener key/start auto, bundle zip downloads | Deploy result panel; `/data/payloads/<id>/bundle.zip` |
| A2 | Push bundle, run `deploy.ps1` in desktop session | agent registers, appears online | **Fleet** shows agent (online, Windows 11, IP, capabilities) |
| A3 | Enrollment-required run (listener page: enrollment key + `required: true`) | agent without key rejected; with key accepted | Fleet shows `enrollment_key:` tag |
| A4 | Reboot VM (or `restart` command) | agent reconnects automatically | Fleet last-seen updates; alert on offline/online |
| A5 | Kill-date config (past date) | agent wipes data and exits ≤60 s | Fleet → offline; agent data dir gone |

### Phase B — Capture
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| B1 | Open Notepad, type `hello world 123` | keystrokes with `window_title`/`window_app` | **Captures** (filter agent) rows show text + Notepad |
| B2 | Switch apps (Edge, Explorer) | window titles recorded | **Captures** / **Live** |
| B3 | Move/click mouse | click events; click-triggered screenshot | **Captures** + **Screenshots** |
| B4 | Copy text (`Set-Clipboard`) | clipboard item | **Captures** type clipboard |
| B5 | Wait screenshot interval / send `screenshot` command | PNG/JPEG captured | **Screenshots** gallery; image opens |
| B6 | Check EXIF after stealth `high` | no EXIF/Make/Model | `exiftool`/PIL on file; **Screenshots** still valid |
| B7 | `recording_start` → type/click → `recording_stop` | session + frames + replay | **Sessions** → **Replay** plays timeline |
| B8 | Audio (if device; else skip) | audio record appears | **Captures** type audio |
| B9 | Adaptive/budget: `set_adaptive`/`set_budget` via command | status reflects; throttling if over budget | Fleet → agent System tab / command result |

### Phase C — Fleet commands (Windows)
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| C1 | `ping`, `get_status` | pong; agent_id, uptime, capabilities | Fleet → agent Commands tab |
| C2 | `shell` `whoami` / `echo hi` | stdout returned | Commands tab result |
| C3 | `list_dir` `C:\akl` | entries | Commands tab result |
| C4 | `file_upload` `C:\akl-test\fixtures\secret-notes.txt` | content_b64 + sha256 | Commands tab + Files tab |
| C5 | `file_download` write `C:\akl-test\dl.txt` | file written on VM | Commands tab; check VM file |
| C6 | `screenshot` | base64 image | Commands tab (image) |
| C7 | `capture_stop keyboard` → type → `capture_start keyboard` | keys pause/resume | Captures before/after |
| C8 | `apply_profile stealth` / `update_config` | accepted; report interval changes | Commands tab; agent heartbeat timing |
| C9 | `sleep 30` | collection pauses, resumes | command result; captures gap |
| C10 | `restart` | agent restarts and re-registers | Fleet last-seen; Commands tab |
| C11 | Bulk command (`get_status`) to selected agents | queued to each | Fleet bulk bar |
| C12 | `self_destruct` | data wiped, service removed, offline | Fleet offline; VM files gone |

### Phase D — Harvest (Windows)
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| D1 | `harvest` / `/harvest` Trigger | SSH, AWS, `.env` items | **Harvest** page + summary tiles |
| D2 | Edge/Chrome saved login → harvest | browser credential (DPAPI; Chrome ABE path) | Harvest → Browser Credentials |
| D3 | Browser history/cookies/bookmarks | browser data items | Harvest → Browser Data |
| D4 | Redact toggle + export JSON/CSV | secrets masked; file downloads | Harvest page |
| D5 | Exfil check | items in `harvest_items` with `agent_id` | `/api/dashboard/harvest/summary`; DB |

### Phase E — Stealth (Windows VM)
| ID | Action | Expected | Dashboard / evidence |
|---|---|---|---|
| E1 | Payload with stealth `maximum` | subsystems activate; VM detection triggers configured response | command `get_status`/stealth status; logs |
| E2 | Process mask | process/argv name innocuous | Task Manager / `Get-Process` |
| E3 | FS cloak + log control | hidden data dirs, silent console, sanitized log | VM filesystem / log file |
| E4 | Image scrubber | screenshot without EXIF | PIL/exiftool |
| E5 | Network normalizer | UA rotation / jitter | listener logs / mock endpoint |
| E6 | Hollowing / ETW (ARM64 best-effort) | no crash; status reports activated or graceful skip | command result; logs |
| E7 | Crash guard | kill agent process → auto-restart | Fleet online again |
| E8 | Rootkit | skip on ARM64 Home unless module built; expect graceful error | command result |

### Phase F — Transport, sync, C2
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| F1 | E2E envelope on wire | encrypted; no plaintext | listener logs; `tcpdump` |
| F2 | Stop listener → capture 1 min → start listener | queue flushes, no loss | Captures count before/after |
| F3 | Replay same envelope (test client) | 409 replay | listener audit log |
| F4 | `https_covert` beacon | beacon stored, visible | Listener → **C2** tab; `c2_beacons` |
| F5 | Failover to mock email/websocket | second transport delivers | mock server log |

### Phase G — Carrier Studio (Windows)
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| G1 | `/carrier` upload PNG + payload, mode `trailer`, launcher `ps1` | embed ok, verify sha matches | Carrier page → verify OK |
| G2 | Download carrier + launcher, run on VM | payload extracted and runs | Carrier page history; VM output |
| G3 | Modes `metadata`, `lsb`, `polyglot` | round-trip / capacity errors as expected | Carrier page |
| G4 | Stub `GET /carrier/{payload_id}` | launcher fetches from listener | listener log |

### Phase H — Ops / UI / isolation
| ID | Action | Expected | Dashboard |
|---|---|---|---|
| H1 | Login/CSRF/auth | unauth 401; POST without CSRF 403 | API responses |
| H2 | Settings save + profile CRUD | applied / persisted | **Settings** page |
| H3 | Alerts: stop listener, harvest hit, agent offline | bell + toast | header bell; `/api/dashboard/alerts` |
| H4 | Docker isolation | no host files written; non-root; limits | `docker inspect`; host `git status` |
| H5 | Operator restart | data persists; agents re-register | Fleet/Captures after restart |

---

## 3. Evidence & reporting

- Screenshot of the dashboard page for every PASS (ego-browser), saved under
  `~/akl-test/reports/<run>/`.
- Command results copied from `/api/dashboard/fleet/agents/{id}/commands`.
- DB spot-checks (`captures`, `harvest_items`, `c2_beacons`, `agents`).
- `utmctl exec` outputs for VM-side checks.
- Final `report.md`: matrix ID → PASS/FAIL/SKIP, evidence path, notes.

## 4. Execution order

1. Phase A (prep + deploy) — gate: agent online in Fleet.
2. Phase B (capture) — gate: all capture types visible.
3. Phase C (commands) — gate: all 23 handlers exercised (skip rootkit if unsupported).
4. Phase D (harvest) — gate: items in Harvest + DB.
5. Phase E (stealth) — gate: no crash, status reflects activation.
6. Phase F (transport/C2) — gate: offline flush + covert beacon.
7. Phase G (carrier) — gate: embed → verify → launcher run.
8. Phase H (ops/isolation) — gate: all green.
9. Write report; reset VM snapshot `clean-base`.
