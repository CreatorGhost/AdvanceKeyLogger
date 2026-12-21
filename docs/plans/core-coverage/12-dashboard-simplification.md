# Package 12 — Dashboard Simplification: One-Click Mission Presets

Reviewed by running the dashboard locally (port 8099, temp data dir) and
viewing it in ego-browser on 2026-12-22. The current UI is polished and works;
the problem is **configuration surface**, not looks.

---

## 1. What the review found

**Good:** dark console theme, grouped sidebar, live listener/fleet pages,
dynamic command forms, build history, YAML preview, template chips, alerts.

**Complex / friction:**

1. **Payload Builder is a 10-section, ~50-field form.** First paint asks for
   name, campaign, tags, OS, arch, payload ID, kill date, report interval,
   build level, listener URL, server key, transport, failover — and shows a red
   `Preview error: server_public_key is required when encryption is enabled`
   before the user has touched anything (key is empty until the Listener page is
   used).
2. **Deploying takes ~10 actions across 3 pages:** Listener → Generate key →
   Start → Payloads → fill fields → Preview → Generate → download config →
   download script → copy both to target. There is no single "deploy" button,
   no bundle, no ready-to-paste run command.
3. **Templates are chips, not missions.** `stealth` / `full_capture` /
   `harvest_only` only patch a few fields; they do not bundle listener, fleet,
   enrollment, artifacts or a run command.
4. **Navigation has 11 destinations** in 4 groups. Dashboard home has 5 KPI
   cards + risk gauge + 6 panels, mostly `--` / empty before the first agent —
   no guided next step.
5. **Settings is a giant read-only key/value dump** (`keyboard.include_key_up`,
   `email.smtp_port`, …) with no grouping, no save, no presets.
6. **Fleet command select is flat** — 20 actions in one dropdown (good form
   builder, poor discoverability).

---

## 2. Simplification: "Missions" (one-click attack bundles)

### 2.1 Preset bundles (built-in)

Each preset = partial config + artifact defaults + description + bullets.

| id | Name | What it bundles |
|---|---|---|
| `full_monitor` | **Full Monitor** | keyboard, mouse, screenshot, clipboard, window; stealth `medium`; fleet on; sync on; harvest off; report 30 s. Default daily driver. |
| `stealth_implant` | **Stealth Implant** | keyboard + window + screenshot; stealth `maximum` (+ rootkit); harvest `keys` + `browser_creds` hourly; report 120 s; auto-install service. |
| `credential_grabber` | **Credential Grabber** | harvest `browser_creds` + `keys` + `browser_data`, exfil on; minimal capture (window + clipboard); stealth `high`. |
| `recon` | **Recon (quick)** | screenshot + window + clipboard; no keyboard; report 10 s; no stealth — for testing a target in minutes. |
| `session_spy` | **Session Spy** | recording on (auto-start), screenshot, keyboard, clipboard, audio; stealth `medium`. |
| `carrier_delivery` | **Carrier Delivery** (P1, with Package 10) | stealth `high` + staged stub + stego carrier artifact; minimal capture. |

Keep the existing 3 template names as aliases for backwards compatibility.

### 2.2 One-click Deploy page (`/deploy`, replaces the top of `/payload`)

**Minimal form (4 inputs):**
1. **Mission** — preset cards (icon, name, one-line description, bullet list of
   what it does).
2. **Name** — auto-suggested (`<preset>-<hostname>` or `mission-<shortid>`).
3. **Target OS** — Linux / macOS / Windows (segmented control).
4. **Campaign** — optional.

**One primary button: `Deploy`** (server does the orchestration below).
Result panel:
- `payload_id`, summary of what was enabled;
- **copyable run command** (one line for the target);
- **Download bundle (.zip)** — `config.yaml` + `deploy.sh|ps1|cmd` + manifest
  (+ `stub` / `binary` if requested);
- links: **Open in Advanced** (existing builder prefilled), **View agents**.

**Advanced** — a toggle/link "Advanced configuration" that reveals the existing
10-section builder unchanged (so nothing is lost for power users).

### 2.3 Backend contract

New endpoints in `dashboard/routes/payload_api.py` (or `deploy_api.py`):

```
GET  /api/dashboard/presets
     → {"presets": [{id, name, description, icon, bullets[], form, artifacts}]}

POST /api/dashboard/deploy/oneclick
     body: {preset: str, name: str, target_os: str, campaign?: str,
            artifacts?: ["config","script","stub","binary"]}
     → {payload_id, manifest_id, config_yaml, artifacts[], bundle_url,
        run_command, listener: {started, key_generated, url},
        warnings[]}

GET  /api/dashboard/payloads/{id}/download/bundle   → application/zip
```

Server-side orchestration for `oneclick`:
1. **Listener:** if no server key → `listener_manager.generate_keys()`;
   if listener not running → `listener_manager.start()` (wait for `/health`,
   ~5 s timeout; warn but continue if it fails).
2. **Defaults:** listener URL + public key + fleet controller URL from the
   same logic as `payload_defaults` (honours `PUBLIC_LISTENER_URL` /
   `PUBLIC_DASHBOARD_URL`).
3. **Enrollment:** if `fleet.enrollment.required` and no key exists → create
   one labeled with the campaign; else pick the first non-revoked key.
4. **Config:** preset form + identity fields → `build_config`.
5. **Build:** `_build_sync_artifacts` for config + script (+ stub); `binary`
   only if explicitly requested (async job).
6. **Bundle:** zip the artifacts + `manifest.json` into
   `/data/payloads/<id>/bundle.zip`.
7. **Run command:** from the generated script (e.g.
   `bash deploy.sh` / `powershell -ExecutionPolicy Bypass -File deploy.ps1`).

Also:
- `POST /payloads/preview` should return **200 with warnings** (not 400) when
  `server_public_key` is missing, or auto-fill it; never show a red error on
  first paint.
- Payload builder on load should auto-populate listener URL/key/fleet URL and
  show "Listener not running — Deploy will start it" instead of a blank key.

### 2.4 Navigation and home

- **Sidebar → 5 items:** `Overview` (Dashboard, Live, Analytics as tabs or
  sub-nav), `Deploy` (one-click presets + Advanced; Listener as a "Server"
  tab inside Deploy), `Fleet`, `Data` (Captures, Screenshots, Sessions,
  Harvest), `Settings`.
- Keep existing URLs working (redirects/aliases for `/payload`, `/listener`,
  `/captures`, …).
- **Home empty state:** when no agents/captures yet, show a 3-step checklist:
  `1 Start server · 2 Deploy a payload · 3 Watch agents` with buttons.
  Once data exists, show 4 KPIs + agents table + recent activity; move
  Exposure Risk / Capture Mix / Infrastructure to Analytics.
- **Settings:** tabs (`Capture`, `Transport`, `Stealth`, `Fleet`, `Advanced`)
  with Save (Package 8 §2.3); replace the flat dump.
- **Fleet:** group the command dropdown by category (`Recon`, `Capture`,
  `Files`, `Harvest`, `Lifecycle`, `Stealth`) and add quick-action buttons:
  Screenshot, Shell, Harvest, Self-destruct (confirm).

---

## 3. Acceptance

- Fresh dashboard (no key, listener stopped): open `/deploy`, pick **Stealth
  Implant**, choose OS, click **Deploy** → listener key auto-generated,
  listener started, payload built, bundle downloads, run command copies.
  Total: **3 clicks, 2 fields**.
- The bundle unzips to config + deploy script + manifest; running the script
  on localhost connects the agent and it appears under Fleet.
- `/payload` Advanced still shows all 10 sections, prefilled from the preset.
- Existing tests pass; add tests for `presets`, `oneclick` (mocked listener
  manager), and bundle zip contents.
- All new UI calls work inside the Docker dashboard (Package 11).

## Out of scope

Drag-and-drop dashboard widgets, theme changes, multi-user roles.
