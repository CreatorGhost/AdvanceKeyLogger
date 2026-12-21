"""Tests for the listener manager and listener/enrollment dashboard API."""

from __future__ import annotations

import base64
import json
import socket
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config.settings import Settings
from server.manager import ListenerManager


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _config(tmp_path: Path, port: int, captures_db: Path | None = None) -> dict:
    return {
        "listener": {
            "host": "127.0.0.1",
            "port": port,
            "key_store_path": str(tmp_path / "keys"),
            "storage_dir": str(tmp_path / "server_data"),
            "captures_db": str(captures_db or (tmp_path / "captures.db")),
        },
        "storage": {"sqlite_path": str(tmp_path / "captures.db")},
        "fleet": {"database_path": str(tmp_path / "fleet.db")},
    }


class TestListenerManager:
    def test_key_generation_roundtrip(self, tmp_path: Path):
        manager = ListenerManager(_config(tmp_path, _free_port()), data_dir=str(tmp_path / "data"))
        assert manager.public_key() == ""
        pub = manager.generate_keys()
        raw = base64.b64decode(pub)
        assert len(raw) == 32
        assert manager.public_key() == pub
        assert (tmp_path / "keys" / "server_x25519_public.key").exists()

    def test_client_add_remove(self, tmp_path: Path):
        manager = ListenerManager(_config(tmp_path, _free_port()), data_dir=str(tmp_path / "data"))
        key = base64.b64encode(b"k" * 32).decode()
        manager.add_client(key)
        clients = manager.list_clients()
        assert any(c["key"] == key for c in clients)
        clients_file = tmp_path / "server_data" / "clients.json"
        assert key in json.loads(clients_file.read_text())["allowed_keys"]

        manager.remove_client(key)
        assert manager.list_clients() == []
        with pytest.raises(ValueError):
            manager.add_client("not-base64!")

    def test_update_config_validation_and_persistence(self, tmp_path: Path):
        cfg = _config(tmp_path, _free_port())
        manager = ListenerManager(cfg, data_dir=str(tmp_path / "data"))
        result = manager.update_config({"port": 9100, "host": "127.0.0.1", "bogus": 1})
        assert result["updated"]["port"] == 9100
        assert result["rejected"]["bogus"] == "not_allowed"

        bad = manager.update_config({"port": 70000})
        assert "port" in bad["rejected"]

        reloaded = ListenerManager(cfg, data_dir=str(tmp_path / "data"))
        status = reloaded.status()
        assert status["port"] == 9100

    def test_db_mismatch_flag(self, tmp_path: Path):
        cfg = _config(tmp_path, _free_port(), captures_db=tmp_path / "other.db")
        manager = ListenerManager(cfg, data_dir=str(tmp_path / "data"))
        assert manager.status()["db_mismatch"] is True

    def test_start_stop_status(self, tmp_path: Path):
        port = _free_port()
        manager = ListenerManager(_config(tmp_path, port), data_dir=str(tmp_path / "data"))
        manager.generate_keys()
        try:
            status = manager.start()
            assert status["running"] is True
            assert status["pid"]

            deadline = time.time() + 10
            healthy = False
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/health", timeout=1
                    ) as resp:
                        if resp.status == 200:
                            healthy = True
                            break
                except Exception:
                    time.sleep(0.15)
            assert healthy, "listener did not become healthy"
            assert manager.status()["running"] is True
        finally:
            stopped = manager.stop()
        assert stopped["running"] is False
        assert stopped["pid"] is None


class TestListenerAndEnrollmentAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        Settings.reset()
        settings = Settings()
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("listener.key_store_path", str(tmp_path / "keys"))
        settings.set("listener.storage_dir", str(tmp_path / "server_data"))
        settings.set("listener.captures_db", str(tmp_path / "captures.db"))
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("fleet.enabled", True)
        settings.set("fleet.auth.jwt_secret", "test-secret-key-32chars-minimum-0000")
        settings.set("fleet.enrollment.required", True)

        from dashboard.app import create_app
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        app = create_app()
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            yield test_client
        Settings.reset()

    def test_listener_status_and_keys(self, client: TestClient):
        res = client.get("/api/dashboard/listener/status")
        assert res.status_code == 200
        data = res.json()
        assert data["running"] is False
        assert data["port"] == 8000

        res = client.post("/api/dashboard/listener/generate-keys")
        assert res.status_code == 200
        pub_key = res.json()["public_key"]
        assert pub_key

        res = client.get("/api/dashboard/listener/status")
        assert res.json()["public_key"] == pub_key

        res = client.put(
            "/api/dashboard/listener/config",
            json={"port": 8123, "nope": 1},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["updated"]["port"] == 8123
        assert body["rejected"]["nope"] == "not_allowed"
        assert body["restart_required"] is False

    def test_enrollment_key_validation_and_tags(self, client: TestClient):
        created = client.post("/api/dashboard/enrollment-keys", json={"label": "team-a"})
        assert created.status_code == 200
        key = created.json()["key"]

        listed = client.get("/api/dashboard/enrollment-keys")
        assert any(k["key"] == key for k in listed.json()["keys"])

        base_payload = {
            "agent_id": "agent-req",
            "hostname": "host",
            "platform": "linux",
            "version": "1.0",
            "public_key": "key",
            "capabilities": {},
            "metadata": {},
        }
        # Missing key rejected when enrollment.required is true
        res = client.post("/api/v1/fleet/register", json=base_payload)
        assert res.status_code == 403

        # Valid key accepted; payload/campaign tags derived and stored
        res = client.post(
            "/api/v1/fleet/register",
            json={
                **base_payload,
                "agent_id": "agent-ok",
                "enrollment_key": key,
                "payload_id": "deadbeef",
                "tags": ["campaign:alpha"],
            },
        )
        assert res.status_code == 200
        agent = client.app.state.fleet_storage.get_agent("agent-ok")
        assert agent is not None
        assert agent["enrollment_key"] == key
        meta = agent["metadata"]
        assert meta["payload_id"] == "deadbeef"
        assert meta["campaign"] == "alpha"
        assert "payload:deadbeef" in meta["tags"]
        assert "campaign:alpha" in meta["tags"]

        # Revoke -> next registration rejected
        rev = client.delete(f"/api/dashboard/enrollment-keys/{key}")
        assert rev.status_code == 200
        res = client.post(
            "/api/v1/fleet/register",
            json={**base_payload, "agent_id": "agent-bad", "enrollment_key": key},
        )
        assert res.status_code == 403
