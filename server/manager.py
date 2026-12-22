"""Listener manager for the E2E ingest server.

Manages the ``server.run`` subprocess, its generated config, server keys and
the client allowlist.  Used by the dashboard API to start/stop/monitor the
listener without shelling out manually.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from crypto.key_store import KeyStore
from server.keys import generate_server_keypair

logger = logging.getLogger(__name__)

_ALLOWED_LISTENER_KEYS = {
    "host",
    "port",
    "key_store_path",
    "storage_dir",
    "captures_db",
    "ssl_certfile",
    "ssl_keyfile",
    "max_payload_bytes",
    "rate_limit_per_minute",
    "allow_open_registration",
    "key_rotation_hours",
}


class ListenerManager:
    """Subprocess-backed manager for the E2E collector server."""

    def __init__(self, config: dict[str, Any], data_dir: str = "data") -> None:
        self._full_config = config or {}
        self._listener_cfg: dict[str, Any] = {
            "host": "0.0.0.0",
            "port": 8000,
            "key_store_path": "./server_data/keys/",
            "storage_dir": "./server_data",
            "captures_db": "./data/captures.db",
            "ssl_certfile": "",
            "ssl_keyfile": "",
            **dict(self._full_config.get("listener", {}) or {}),
        }
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._logs_dir = self._data_dir / "logs"
        self._logs_dir.mkdir(parents=True, exist_ok=True)
        self._config_path = self._data_dir / "listener_config.yaml"
        self._state_path = self._data_dir / "listener.pid"
        self._overrides_path = self._data_dir / "listener_settings.json"
        self._proc: subprocess.Popen[bytes] | None = None
        self._load_persisted_overrides()

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _load_persisted_overrides(self) -> None:
        if not self._overrides_path.exists():
            return
        try:
            data = json.loads(self._overrides_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            for key, value in data.items():
                if key in _ALLOWED_LISTENER_KEYS:
                    self._listener_cfg[key] = value

    def _persist_overrides(self) -> None:
        self._overrides_path.parent.mkdir(parents=True, exist_ok=True)
        self._overrides_path.write_text(
            json.dumps(self._listener_cfg, indent=2, default=str), encoding="utf-8"
        )

    def _read_state(self) -> dict[str, Any]:
        if not self._state_path.exists():
            return {}
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_state(self, pid: int) -> None:
        self._state_path.write_text(
            json.dumps(
                {
                    "pid": pid,
                    "started_at": time.time(),
                    "host": self._listener_cfg.get("host", "0.0.0.0"),
                    "port": int(self._listener_cfg.get("port", 8000)),
                }
            ),
            encoding="utf-8",
        )

    def _clear_state(self) -> None:
        with contextlib.suppress(OSError):
            self._state_path.unlink(missing_ok=True)

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if not pid or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def _current_pid(self) -> int | None:
        if self._proc is not None:
            if self._proc.poll() is None:
                return int(self._proc.pid)
            self._proc = None
        state = self._read_state()
        pid = state.get("pid")
        if isinstance(pid, int) and self._pid_alive(pid):
            return pid
        if state:
            self._clear_state()
        return None

    # ------------------------------------------------------------------
    # Config + key helpers
    # ------------------------------------------------------------------

    def _clients_file(self) -> Path:
        return Path(str(self._listener_cfg.get("storage_dir", "./server_data"))) / "clients.json"

    def _server_config(self) -> dict[str, Any]:
        cfg = self._listener_cfg
        storage_dir = str(cfg.get("storage_dir", "./server_data"))
        captures_db = str(
            cfg.get("captures_db")
            or self._full_config.get("storage", {}).get("sqlite_path", "./data/captures.db")
        )
        c2_cfg = self._full_config.get("c2", {}) or {}
        dns_cfg = c2_cfg.get("dns", {}) if isinstance(c2_cfg.get("dns"), dict) else {}
        https_cfg = (
            c2_cfg.get("https_covert", {}) if isinstance(c2_cfg.get("https_covert"), dict) else {}
        )
        shared_key = str(
            c2_cfg.get("shared_key")
            or https_cfg.get("shared_key")
            or os.environ.get("AKL_C2_SHARED_KEY", "")
            or ""
        ).strip()
        return {
            "e2e_server": {
                "c2_db_path": captures_db,
                "c2_shared_key": shared_key,
                "c2_dns_enabled": bool(dns_cfg.get("enabled", False)),
                "c2_dns_domain": str(dns_cfg.get("domain") or "c2.local"),
                "c2_dns_host": str(dns_cfg.get("host") or "0.0.0.0"),
                "c2_dns_port": int(dns_cfg.get("port") or 5353),
                "key_store_path": str(cfg.get("key_store_path", "./server_data/keys/")),
                "storage_dir": storage_dir,
                "captures_db": captures_db,
                "bridge_db_path": captures_db,
                "max_payload_bytes": int(cfg.get("max_payload_bytes", 10 * 1024 * 1024)),
                "max_storage_mb": 1024,
                "retention_hours": 168,
                "replay_ttl_seconds": 3600,
                "replay_cache_max": 10000,
                "rate_limit_per_minute": int(cfg.get("rate_limit_per_minute", 60)),
                "auth_tokens": [],
                "registration_tokens": [],
                "allow_open_registration": bool(cfg.get("allow_open_registration", True)),
                "allowed_client_keys": [],
                "clients_file": str(Path(storage_dir) / "clients.json"),
                "audit_log_path": str(Path(storage_dir) / "audit.log"),
                "payloads_db": str(
                    self._full_config.get("fleet", {}).get("database_path", "./data/fleet.db")
                ),
                "ssl_certfile": str(cfg.get("ssl_certfile", "") or ""),
                "ssl_keyfile": str(cfg.get("ssl_keyfile", "") or ""),
                "key_rotation_hours": float(cfg.get("key_rotation_hours", 0) or 0),
            }
        }

    def _write_server_config(self) -> Path:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(
            yaml.safe_dump(self._server_config(), sort_keys=False), encoding="utf-8"
        )
        return self._config_path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> dict[str, Any]:
        """Start the listener subprocess (idempotent)."""
        if self._current_pid() is not None:
            return self.status()

        cfg_path = self._write_server_config()
        Path(str(self._listener_cfg.get("storage_dir", "./server_data"))).mkdir(
            parents=True, exist_ok=True
        )
        key_dir = Path(str(self._listener_cfg.get("key_store_path", "./server_data/keys/")))
        key_dir.expanduser().mkdir(parents=True, exist_ok=True)
        log_path = self._logs_dir / "listener.log"
        repo_root = Path(__file__).resolve().parent.parent
        cmd = [
            sys.executable,
            "-m",
            "server.run",
            "--config",
            str(cfg_path),
            "--host",
            str(self._listener_cfg.get("host", "0.0.0.0")),
            "--port",
            str(int(self._listener_cfg.get("port", 8000))),
        ]
        with open(log_path, "ab") as log_handle:
            proc = subprocess.Popen(
                cmd,
                cwd=str(repo_root),
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self._proc = proc
        self._write_state(proc.pid)
        logger.info("Listener started (pid=%s, port=%s)", proc.pid, self._listener_cfg.get("port"))
        return self.status()

    def stop(self) -> dict[str, Any]:
        """Stop the listener subprocess (SIGTERM then SIGKILL)."""
        pid = self._current_pid()
        if pid is not None:
            self._terminate_pid(pid)
        self._proc = None
        self._clear_state()
        logger.info("Listener stopped")
        return self.status()

    def _terminate_pid(self, pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                return

        deadline = time.time() + 10.0
        while time.time() < deadline:
            if self._proc is not None and self._proc.pid == pid:
                if self._proc.poll() is not None:
                    return
            elif not self._pid_alive(pid):
                return
            time.sleep(0.1)

        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.kill(pid, signal.SIGKILL)
        if self._proc is not None and self._proc.pid == pid:
            with contextlib.suppress(Exception):
                self._proc.wait(timeout=2)

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def status(self) -> dict[str, Any]:
        pid = self._current_pid()
        state = self._read_state()
        started_at = state.get("started_at") if pid else None
        uptime = max(0.0, time.time() - float(started_at)) if started_at else 0.0
        captures_db = str(
            self._listener_cfg.get("captures_db")
            or self._full_config.get("storage", {}).get("sqlite_path", "./data/captures.db")
        )
        dashboard_db = str(
            self._full_config.get("storage", {}).get("sqlite_path", "./data/captures.db")
        )
        try:
            db_mismatch = (
                Path(captures_db).expanduser().resolve()
                != Path(dashboard_db).expanduser().resolve()
            )
        except OSError:
            db_mismatch = captures_db != dashboard_db
        port = int(self._listener_cfg.get("port", 8000))
        return {
            "running": pid is not None,
            "pid": pid,
            "host": str(self._listener_cfg.get("host", "0.0.0.0")),
            "port": port,
            "public_listener_url": os.environ.get(
                "PUBLIC_LISTENER_URL", f"http://127.0.0.1:{port}/ingest"
            ),
            "public_dashboard_url": os.environ.get(
                "PUBLIC_DASHBOARD_URL", "http://127.0.0.1:8080/api/v1/fleet"
            ),
            "uptime_seconds": uptime,
            "storage_dir": str(self._listener_cfg.get("storage_dir", "./server_data")),
            "captures_db": captures_db,
            "public_key": self.public_key(),
            "db_mismatch": db_mismatch,
            "config": dict(self._listener_cfg),
            "log_path": str(self._logs_dir / "listener.log"),
        }

    def generate_keys(self) -> str:
        """Generate a new server keypair and return the base64 public key."""
        key_store_path = str(self._listener_cfg.get("key_store_path", "./server_data/keys/"))
        public_key = generate_server_keypair(key_store_path)
        logger.info("Generated server keypair in %s", key_store_path)
        return public_key

    def public_key(self) -> str:
        """Return the current base64 server public key, or "" if none exists."""
        key_store_path = str(self._listener_cfg.get("key_store_path", "./server_data/keys/"))
        try:
            store = KeyStore(key_store_path)
            raw = store.load_bytes("server_x25519_public")
        except Exception:
            return ""
        if not raw:
            return ""
        return base64.b64encode(raw).decode("utf-8")

    def list_clients(self) -> list[dict[str, Any]]:
        """List allowed client public keys from clients.json."""
        clients_file = self._clients_file()
        if not clients_file.exists():
            return []
        try:
            data = json.loads(clients_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        raw_keys = data.get("allowed_keys", []) if isinstance(data, dict) else data
        if not isinstance(raw_keys, list):
            return []
        return [
            {
                "key": key,
                "preview": f"{key[:12]}..." if len(key) > 12 else key,
            }
            for key in raw_keys
            if isinstance(key, str) and key
        ]

    def _write_clients(self, keys: set[str]) -> None:
        clients_file = self._clients_file()
        clients_file.parent.mkdir(parents=True, exist_ok=True)
        clients_file.write_text(
            json.dumps({"allowed_keys": sorted(keys)}, indent=2), encoding="utf-8"
        )

    def add_client(self, key_b64: str) -> None:
        """Add a client public key to the allowlist."""
        key = (key_b64 or "").strip()
        try:
            raw = base64.b64decode(key, validate=True)
        except Exception as exc:
            raise ValueError("invalid base64 client key") from exc
        if len(raw) != 32:
            raise ValueError("client key must decode to 32 bytes")
        keys = {item["key"] for item in self.list_clients()}
        keys.add(key)
        self._write_clients(keys)

    def remove_client(self, key_b64: str) -> None:
        """Remove a client public key from the allowlist."""
        key = (key_b64 or "").strip()
        keys = {item["key"] for item in self.list_clients()}
        keys.discard(key)
        self._write_clients(keys)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist a listener config patch."""
        if not isinstance(patch, dict):
            raise ValueError("patch must be an object")
        updated: dict[str, Any] = {}
        rejected: dict[str, str] = {}

        for key, value in patch.items():
            if key not in _ALLOWED_LISTENER_KEYS:
                rejected[key] = "not_allowed"
                continue
            if key in (
                "host",
                "key_store_path",
                "storage_dir",
                "captures_db",
                "ssl_certfile",
                "ssl_keyfile",
            ):
                if not isinstance(value, str):
                    rejected[key] = "expected str"
                    continue
            elif key == "port":
                if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
                    rejected[key] = "expected int 1-65535"
                    continue
            elif key == "max_payload_bytes" or key == "rate_limit_per_minute":
                if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                    rejected[key] = "expected positive int"
                    continue
            elif key == "allow_open_registration":
                if not isinstance(value, bool):
                    rejected[key] = "expected bool"
                    continue
            elif key == "key_rotation_hours" and (
                not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0
            ):
                rejected[key] = "expected non-negative number"
                continue
            updated[key] = value

        self._listener_cfg.update(updated)
        if updated:
            self._persist_overrides()
        return {
            "updated": updated,
            "rejected": rejected,
            "restart_required": self._current_pid() is not None and bool(updated),
            "config": dict(self._listener_cfg),
        }

    def config_file(self) -> Path:
        """Return the generated server config path."""
        return self._config_path
