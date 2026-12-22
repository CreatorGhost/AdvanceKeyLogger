# Core Coverage Plan — Everything From the Dashboard

**Goal:** an operator can do the full lifecycle from the dashboard UI — start the
listener, generate a payload, deploy it, watch it, command it, harvest from it,
and tear it down — with no hand-edited YAML and no CLI steps.

**Status of this plan:** draft. Contracts in `00-contracts.md` are frozen; every
work package implements against them.

---

## End-to-end flow

```
Operator (Dashboard UI)
  ├─ Listener page  ──► server/ (ingest :8000) ──► DataBridge ──► captures.db ──► Dashboard pages
  ├─ Payload page   ──► build/ + config.yaml + deploy script ──► victim
  ├─ Fleet page     ──► /api/v1/fleet ◄──► agent (poll commands, report results)
  └─ Harvest / Monitoring pages ──► captures.db / fleet.db
```

Two channels, kept separate:
- **Data plane:** agent → `server/` (`/ingest`) → `server/data_bridge.py` → `captures.db` → dashboard.
- **Control plane:** agent ↔ fleet API mounted on the dashboard (`/api/v1/fleet`).

The payload builder is the link: it embeds the **listener URL + server public key**
(data plane) and the **fleet controller URL + enrollment key** (control plane).

---

## Current state (verified)

| Area | State |
|---|---|
| Listener control from UI | none — `server/run.py` is a separate process |
| Server key generation from UI | none — CLI `--generate-keys` only |
| Payload builder / builder UI | none — `build/` package referenced in docs does not exist |
| `python -m build.pipeline` | fails (no `build/` dir) |
| Fleet command handlers | only 4 (`ping`, `get_status`, `update_config`, `shutdown`) in `agent_controller.py:760-769` |
| Fleet UI command form | hard-coded 4 options in `dashboard/templates/fleet/agent_details.html:26-31` |
| `harvest/` | never imported by `main.py`; results returned but never exfiltrated |
| `c2/` | `dns` and `https_covert` are registered transports; `domain_fronting` is not; `c2/` config section missing |
| Stealth | `ProcessHollowing` and `EtwEvasion` never instantiated in `stealth/core.py` |
| Recording | dashboard-triggered only; agent never starts `SessionRecorder` |
| Persistence | manual `main.py service install`; no auto-install, no kill date |
| Captures UI | global views only; no agent filter; no keystroke↔window attribution |
| Enrollment keys | accepted at register, stored as a tag, never validated (`fleet_api.py:201`) |

---

## Work packages

| # | Package | File | Depends on | Priority |
|---|---|---|---|---|
| 0 | Contracts (config, command registry, payload manifest, listener API, storage) | `00-contracts.md` | — | first |
| 1 | Listener manager + Listener UI | `01-listener.md` | 0 | P0 |
| 2 | Payload builder (`build/` + API + UI) | `02-payload-builder.md` | 0, 1 | P0 |
| 3 | Command registry + agent handlers + dynamic Fleet UI | `03-command-registry-fleet.md` | 0 | P0 |
| 4 | Harvest wiring + Harvest page | `04-harvest.md` | 0, 3 | P0 |
| 5 | Stealth / C2 wiring | `05-stealth-c2.md` | 0 | P1 |
| 6 | Persistence / kill date / staged stub | `06-persistence-lifecycle.md` | 0, 2 | P1 |
| 7 | Monitoring UX (filters, attribution, alerts) | `07-monitoring-ux.md` | 0 | P1 |
| 8 | Wiring audit (built-but-unwired + dashboard coverage) | `08-wiring-audit.md` | — | P0 |
| 9 | 2026 research brief (Windows, ABE, stego, EDR, infostealers) | `09-research-2026.md` | — | reference |
| 10 | Carrier Studio (image/video payload hiding) | `10-carrier-stego.md` | 2, 11 | P1 |
| 11 | Dockerized dashboard + listener (isolation) | `11-docker-dashboard.md` | 1–7 | P0 |
| 12 | Dashboard simplification (one-click mission presets) | `12-dashboard-simplification.md` | 2, 11 | P0 |
| 13 | End-to-end test plan (attacker → Windows target) | `13-e2e-test-plan.md` | 11, 12 | next |
| 14 | Closure checklist (cleanups + remaining tests before real E2E) | `14-closure-checklist.md` | all | pre-E2E gate |

**P0** makes the system usable end-to-end from the UI. **P1** makes it robust
and stealthy. Live shell, DNS/domain-fronting listener, bulk ops, self-update
are P2 and are listed as "out of scope" in the package files.

---

## Execution order for parallel agents

1. One agent lands `00-contracts.md` first (schema keys, `fleet/commands.py`,
   payload manifest model, `server/manager.py` skeleton, storage migrations).
   Everything else imports these — do not start other packages before this lands.
2. Then packages 1–7 in parallel, one agent per package, one branch per package.
3. Integration pass: run `pytest`, `ruff check .`, and the manual smoke test in
   "Acceptance gates" below.

---

## Repo conventions (all packages)

- Python 3.10+, type hints, `from __future__ import annotations`.
- Keep routes async; offload blocking I/O with `asyncio.to_thread` (match
  existing dashboard code).
- Auth: UI pages use `require_auth(request)`; JSON APIs use
  `get_current_user_api` (`dashboard/routes/fleet_dashboard_api.py`).
- CSRF middleware in `dashboard/app.py` applies to POST/PUT/DELETE except
  `/api/v1/fleet/` and `/ws/` — dashboard API calls from JS must send the CSRF
  token (see `dashboard/static/js/app.js` for the existing pattern).
- Tests live in `tests/`; every package adds at least one focused test file.
- No new third-party dependencies unless already in `pyproject.toml`.
- Git: one branch per package; **no `Co-Authored-By` trailer** in commits.

---

## Acceptance gates (whole project)

1. `pytest -q` passes (existing suite + new tests).
2. `ruff check .` clean for touched files.
3. Manual smoke test on localhost:
   - Dashboard → Listener → Generate key → Start listener.
   - Dashboard → Payload → fill form → preview YAML → download config + deploy script.
   - Run agent with downloaded config on the same machine.
   - Agent appears under Fleet within one heartbeat; captures appear under Captures.
   - Fleet → Agent → run `shell` (`echo hi`), `get_status`, `harvest`, `file_upload`.
   - Harvest page shows results; agent filter works on Captures.
   - Fleet → Agent → `self_destruct` removes data and stops the agent.
