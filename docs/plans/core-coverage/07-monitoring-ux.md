# Package 7 — Monitoring UX (Filters, Attribution, Alerts)

**Goal:** the operator can see per-agent activity with context, not a single
global stream.

Depends on: `00-contracts.md` §5 (`agent_id` on captures).

---

## 1. Agent filter everywhere

### `storage/sqlite_storage.py`

- `get_recent(...)` / query helpers accept `agent_id: str | None`.
- Index: `CREATE INDEX IF NOT EXISTS idx_captures_agent ON captures(agent_id, timestamp)`.

### `dashboard/routes/api.py`

- Add optional `agent_id` query param to:
  - `/api/captures`
  - `/api/screenshots`
  - `/api/analytics/activity`, `/api/analytics/summary`
  - `/api/sessions` (if stored with agent_id)
- Pass through to storage. Return `agents` list in `/api/status` or a new
  `/api/agents` for filter dropdowns (distinct agent_id from captures +
  fleet agents).

### `dashboard/routes/websocket.py`

- `/ws/dashboard?agent_id=...` filters forwarded capture events.

### Frontend

- `captures.html`, `screenshots.html`, `sessions.html`, `live.html`,
  `analytics.html`: add an agent dropdown (populated from `/api/agents`),
  persist selection in the URL query string.
- `captures.js`, `screenshots.js`, `sessions.js`, `dashboard.js`,
  `analytics.js`: send `agent_id` when set.

## 2. Keystroke ↔ active-window attribution

### `capture/keyboard_capture.py` (or a decorator in `main.py`)

- On each keystroke record, attach `window_title` and `window_app` (and URL if
  cheaply available) by reading the current window from the existing
  `capture/window_capture.py` backend; cache for ~1 s to avoid overhead.
- Shape: record `data` keeps the key text; add fields `window_title`,
  `window_app` (columns or JSON — prefer adding to the JSON `data` to avoid a
  migration; add `agent_id` at insert time from `main.py`).
- Agent id must be written on every record (`SQLiteStorage.insert` already has
  `agent_id`? check `storage/sqlite_storage.py`; set it from config
  `agent_id` or `payload_id`).

### Captures UI

- Show window title/app alongside each keystroke; group consecutive keys by
  window; search by window/app.

## 3. Unified per-agent timeline

- New endpoint `GET /api/dashboard/agents/{agent_id}/timeline?since=&limit=`
  merging captures (all types), harvest items, and command results by timestamp.
- New page `/agents/{agent_id}` (or a tab on the fleet agent detail page):
  timeline list, counts, last-seen, link to captures/screenshots/sessions
  filtered by agent.

## 4. Alerts

- In-memory alert ring buffer on `app.state` (no new deps):
  - agent came online / went offline (fleet controller transition),
  - new harvest items for an agent,
  - listener stopped / health check failed,
  - kill date approaching (agent config, if known) — optional.
- `GET /api/dashboard/alerts?since=` and `POST /api/dashboard/alerts/read`.
- Push via existing WebSocket (`/ws/dashboard`) as `type: "alert"`.
- Dashboard header bell with unread count; toast on new alert.

---

## Acceptance

- Captures page agent dropdown filters server-side (not just client-side);
  URL reflects the filter.
- Keystroke records include `window_title`/`window_app` when the window
  backend is available; missing backend degrades gracefully.
- Agent timeline shows captures + harvest + commands in one ordered list.
- Stop the listener → alert appears in UI within the poll interval.
- Tests: `tests/test_monitoring_ux.py` (agent filter in storage/API,
  attribution helper with a mocked window provider, alert buffer).

## Out of scope (P2)

Geolocation, screenshot OCR, keystroke biometrics dashboards, export scheduling.
