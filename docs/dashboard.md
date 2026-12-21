# Dashboard (Web UI)

FastAPI-based web dashboard with real-time WebSocket updates, session replay, fleet management, and command palette.

- **Source:** [`dashboard/`](../dashboard/)

## Pages

| Page | URL | Description |
|------|-----|-------------|
| Dashboard | `/` | Overview with status cards and activity feed |
| Analytics | `/analytics` | Capture metrics, activity heatmap |
| Captures | `/captures` | Keystroke log viewer |
| Screenshots | `/screenshots` | Screenshot gallery with viewer |
| Sessions | `/sessions` | Session recording list |
| Session Replay | `/sessions/{id}/replay` | Visual timeline replay player |
| Settings | `/settings` | Tabbed config, profiles CRUD, adaptive/resource controls |
| Live | `/live` | Real-time activity feed via WebSocket |
| Deploy | `/deploy` | One-click mission presets with copyable run command + bundle |
| Listener | `/listener` | Listener lifecycle, keypairs, client/enrollment keys, C2 beacons |
| Payload Builder | `/payload` | Advanced build: config, script, binary, stub, launcher, ClickFix, ISO |
| Carrier Studio | `/carrier` | Embed/verify payloads in images/video, launchers, history |
| Harvest | `/harvest` | Harvested credentials, keys, browser data, filters + export |
| Fleet | `/fleet` | Agent management, grouped command dispatch |
| Agent Details | `/fleet/agents/{id}` | Individual agent status and command history |
| Agent Timeline | `/agents/{id}` | Per-agent capture timeline |

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/status` | GET | System status |
| `/api/captures` | GET | Recent captures |
| `/api/screenshots` | GET | Screenshot list |
| `/api/analytics/activity` | GET | Activity heatmap data |
| `/api/analytics/summary` | GET | Analytics summary |
| `/api/sessions` | GET | Session recording list |
| `/api/sessions/{id}/timeline` | GET | Full timeline for replay |
| `/api/sessions/start` | POST | Start recording |
| `/api/sessions/stop` | POST | Stop recording |
| `/api/dashboard/presets` | GET | Mission presets for one-click deploy |
| `/api/dashboard/deploy/oneclick` | POST | Auto key/start listener + build bundle |
| `/api/dashboard/payloads/preview` | POST | Preview YAML for a payload form |
| `/api/dashboard/payloads/build` | POST | Build artifacts (async job) |
| `/api/dashboard/payloads/jobs/{id}` | GET | Poll build job |
| `/api/dashboard/payloads/{ref}/download/bundle` | GET | Download bundle zip |
| `/api/dashboard/payloads/{ref}/download/{kind}` | GET | Download one artifact |
| `/api/dashboard/listener/status` | GET | Listener status |
| `/api/dashboard/listener/start` | POST | Start listener |
| `/api/dashboard/listener/stop` | POST | Stop listener |
| `/api/dashboard/listener/restart` | POST | Restart listener |
| `/api/dashboard/listener/generate-keys` | POST | Generate server keypair |
| `/api/dashboard/listener/clients` | GET/POST/DELETE | Manage client allow-list keys |
| `/api/dashboard/listener/config` | PUT | Update listener host/port/options |
| `/api/dashboard/enrollment-keys` | GET/POST | List/create enrollment keys |
| `/api/dashboard/enrollment-keys/{key}` | DELETE | Revoke enrollment key |
| `/api/dashboard/c2/status` | GET | HTTPS-covert + DNS responder status |
| `/api/dashboard/c2/beacons` | GET | Stored covert beacons |
| `/api/dashboard/c2/commands` | GET/POST | List/queue covert commands |
| `/api/dashboard/carriers/capacity` | POST | Carrier capacity report |
| `/api/dashboard/carriers/embed` | POST | Embed payload in carrier + verify |
| `/api/dashboard/carriers` | GET | Carrier history |
| `/api/dashboard/carriers/{id}/verify` | POST | Verify embedded payload |
| `/api/dashboard/carriers/{id}/download/{carrier,launcher}` | GET | Download carrier/launcher |
| `/api/dashboard/config` | GET/PUT | Read/update runtime config |
| `/api/dashboard/profiles` | GET/POST | List/create config profiles |
| `/api/dashboard/profiles/{name}` | GET/PUT/DELETE | Profile CRUD |
| `/api/dashboard/harvest/items` | GET | Harvested items with filters |
| `/api/dashboard/harvest/summary` | GET | Harvest summary |
| `/api/dashboard/harvest/trigger` | POST | Trigger harvest on agents |
| `/api/dashboard/alerts` | GET | Recent operator alerts |
| `/api/dashboard/alerts/read` | POST | Mark alerts read |
| `/api/dashboard/agents/{id}/timeline` | GET | Per-agent capture timeline |
| `/ws/dashboard` | WS | Real-time dashboard updates |

## Running

```bash
# Basic dashboard
python -m dashboard.run --port 8080

# With fleet management
python -m dashboard.run --port 8080 --enable-fleet --admin-pass your_password

# With custom config
python -m dashboard.run --config my_config.yaml
```

## Session Replay Player

The session replay system records user sessions as coordinated screenshot + input event streams and plays them back in a web-based timeline player.

**Features:**
- Scrub bar with drag-to-seek
- Play/pause/stop with keyboard shortcuts (Space, Arrow keys, Home/End)
- Variable speed playback (0.25x to 4x)
- Mouse cursor overlay with click ripple animation
- Keystroke overlay (rolling text buffer)
- Window title overlay
- Binary search for O(log n) seeking
- Event log table with clickable timestamps

**Source:** [`dashboard/static/js/session-replay.js`](../dashboard/static/js/session-replay.js)

## Frontend Stack

- **Server:** FastAPI + Jinja2 templates + uvicorn
- **JS:** Vanilla JavaScript (no framework)
- **CSS:** Custom dark theme (Vercel-inspired)
- **Real-time:** WebSocket with auto-reconnect
- **UX:** Command palette (Ctrl+K) for quick navigation
