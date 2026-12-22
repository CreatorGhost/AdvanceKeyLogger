# Package 4 — Harvest Wiring + Harvest Page

**Goal:** credential/key/browser-data harvesting runs on the agent, results reach
the operator database, and the dashboard shows them per agent.

Depends on: `00-contracts.md` §5 (harvest_items table, agent_id), Package 3
(`harvest` command handler).

---

## 1. Agent side (`main.py`, `harvest/`)

### `main.py`

- Import `HarvestScheduler` when `harvest.enabled` (config section from
  Package 0).
- Start periodic harvest in a daemon thread (`scheduler.start_periodic()`);
  stop on shutdown (`scheduler.stop()`).
- **Exfil:** after each harvest cycle, push results into the same pipeline the
  captures use:
  - Preferred: insert into `sqlite_store` (`storage/sqlite_storage.py`) as
    records of type `harvest` (or via `insert_harvest`) so the sync engine
    ships them; or
  - If sync is off: send a batch via `transport.send` as a `records` payload
    with `type: "harvest"` entries (check `main.py::_build_report_bundle` for
    the expected shape).
  - Keep `harvest.exfil: true` default; when false, only the `harvest`
    command returns items.
- Pass the scheduler to `FleetAgent` (config key or attribute) so the
  `harvest` command can trigger `run_harvest()` on demand and return items.

### `harvest/scheduler.py`

- Add `set_callback(fn)` / call an `on_results` callback after each cycle
  (used by `main.py` to enqueue exfil).
- `run_harvest()` already returns a list of dicts; ensure every item is
  JSON-serialisable (`SecureString` → `str` / `to_dict(include_secrets=True)`).
- Default sources from config; `sources` param overrides for one run.

### `server/data_bridge.py` + `storage/sqlite_storage.py`

- DataBridge: when a record has `type == "harvest"` (or payload key
  `harvest_items`), insert into `harvest_items` with `agent_id` from the
  sender/tag, else insert into `captures` as before.
- Add `SQLiteStorage.insert_harvest(items, agent_id)` and
  `get_harvest(agent_id=None, harvest_type=None, limit=200)`.

---

## 2. Dashboard API — `dashboard/routes/harvest_api.py` (new)

Prefix `/api/dashboard/harvest`, auth `get_current_user_api`.

```
GET  /items?agent_id=&type=&q=&limit=&offset=   # list from harvest_items
GET  /summary                                   # counts per agent/type
POST /trigger  {agent_id, sources?}             # send `harvest` command via fleet
```

Also add `GET /api/dashboard/fleet/agents/{agent_id}/harvest` (Package 3) that
calls the same query.

Redaction: `GET /items` returns secrets as stored (operator view). Add
`?redact=1` to mask `content`/`password`/`value` fields.

---

## 3. Harvest UI — `dashboard/templates/harvest.html` (new)

- Filters: agent dropdown, type (browser credential / key or token / browser
  data), text search, limit.
- Table/cards per item: agent, type, identifier, source path, value
  (monospace, copy button, show/hide toggle), timestamp.
- **Trigger harvest** button: pick agent + sources → calls `/trigger`.
- Summary tiles: total items, per type, per agent.
- Export JSON/CSV of current filter.

### `dashboard/static/js/harvest.js` (new)

### Navigation

Add `Harvest` to `base.html` sidebar + command palette; page route `/harvest`
in `pages.py` (`page="harvest"`).

---

## Acceptance

- Config `harvest.enabled: true` → agent logs a harvest cycle and
  `harvest_items` rows appear in `captures.db` after sync.
- Fleet → Agent → `harvest` returns items in the command result.
- Harvest page lists items, filters by agent/type, copy works, trigger works.
- No secrets leak into logs (`harvest/keys.py` already redacts by default).
- Tests: `tests/test_harvest_wiring.py` (scheduler callback, serialisation of
  SecureString, DataBridge routing into harvest_items, API list/filter).

## Out of scope (P2)

Password-manager/Telegram/Discord/crypto-wallet harvesters, chunked large
harvest exfil, dedup across runs beyond the existing change detection.
