"""Tests for harvest scheduling, serialisation, routing, and API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config.settings import Settings
from harvest.scheduler import HarvestScheduler
from server.data_bridge import DataBridge
from storage.sqlite_storage import SQLiteStorage
from utils.secure_string import SecureString


class TestScheduler:
    def test_callback_serialises_secure_strings(self, monkeypatch):
        import harvest.browser_creds as bc

        seen_include = []

        class FakeHarvester:
            def harvest_all(self, include_secrets=False):
                seen_include.append(include_secrets)
                return [
                    {
                        "browser": "chrome",
                        "url": "https://example.com",
                        "username": "alice",
                        "password": SecureString.from_plain("hunter2"),
                    }
                ]

        monkeypatch.setattr(bc, "BrowserCredentialHarvester", FakeHarvester)
        scheduler = HarvestScheduler({"sources": ["browser_creds"], "change_detection": False})
        monkeypatch.setattr(scheduler, "_source_files_changed", lambda source: True)

        captured = []
        scheduler.set_callback(lambda items: captured.append(items))
        results = scheduler.run_harvest()
        assert seen_include == [True]
        assert captured and captured[0] == results
        assert results[0]["harvest_type"] == "browser_credential"
        assert results[0]["password"] == "hunter2"
        json.dumps(results)  # must be JSON-serialisable

    def test_sources_override(self, monkeypatch):
        import harvest.browser_creds as bc
        import harvest.keys as hk

        calls = []

        class FakeBrowser:
            def harvest_all(self, include_secrets=False):
                calls.append("browser")
                return [{"browser": "chrome"}]

        class FakeKeys:
            def harvest_all(self, include_secrets=False):
                calls.append("keys")
                return [{"key_type": "ssh", "identifier": "id_rsa"}]

        monkeypatch.setattr(bc, "BrowserCredentialHarvester", FakeBrowser)
        monkeypatch.setattr(hk, "KeyHarvester", FakeKeys)
        scheduler = HarvestScheduler({"sources": ["browser_creds"], "change_detection": False})
        monkeypatch.setattr(scheduler, "_source_files_changed", lambda source: True)

        results = scheduler.run_harvest(sources=["keys"])
        assert calls == ["keys"]
        assert results[0]["harvest_type"] == "key_or_token"


class TestDataBridgeHarvestRouting:
    def test_records_route_to_harvest_items(self, tmp_path: Path):
        db_path = tmp_path / "captures.db"
        bridge = DataBridge(str(db_path))
        payload = json.dumps(
            {
                "system": {},
                "records": [
                    {
                        "type": "harvest",
                        "data": {
                            "harvest_type": "browser_credential",
                            "username": "alice",
                            "password": "secret",
                        },
                    },
                    {"type": "keystroke", "data": "a", "timestamp": 1.0},
                ],
            }
        ).encode()
        count = bridge.ingest_payload(payload, sender_id="agent-1")
        assert count == 2
        bridge.close()

        storage = SQLiteStorage(str(db_path))
        try:
            items = storage.get_harvest(agent_id="agent-1")
            assert len(items) == 1
            assert items[0]["harvest_type"] == "browser_credential"
            assert items[0]["data"]["password"] == "secret"
        finally:
            storage.close()

    def test_record_agent_id_overrides_sender(self, tmp_path: Path):
        db_path = tmp_path / "captures.db"
        bridge = DataBridge(str(db_path))
        payload = json.dumps(
            {
                "system": {},
                "records": [
                    {
                        "type": "keystroke",
                        "data": "x",
                        "timestamp": 1.0,
                        "agent_id": "payload-123",
                    }
                ],
            }
        ).encode()
        assert bridge.ingest_payload(payload, sender_id="sender-key") == 1
        bridge.close()
        storage = SQLiteStorage(str(db_path))
        try:
            rows = storage.get_recent(agent_id="payload-123")
            assert len(rows) == 1
            assert rows[0]["data"] == "x"
        finally:
            storage.close()

    def test_harvest_items_payload_route(self, tmp_path: Path):
        db_path = tmp_path / "captures.db"
        bridge = DataBridge(str(db_path))
        payload = json.dumps(
            {
                "records": [],
                "harvest_items": [
                    {
                        "harvest_type": "key_or_token",
                        "identifier": "aws",
                        "content": "secret-key",
                    }
                ],
            }
        ).encode()
        count = bridge.ingest_payload(payload, sender_id="agent-2")
        assert count == 1
        bridge.close()
        storage = SQLiteStorage(str(db_path))
        try:
            assert storage.get_harvest(agent_id="agent-2", harvest_type="key_or_token")
            assert storage.get_harvest(agent_id="agent-2", harvest_type="browser_data") == []
        finally:
            storage.close()


class TestExfilHelper:
    def test_exfil_to_sqlite_records(self):
        import main

        class FakeSqlite:
            def __init__(self):
                self.records = None

            def insert_many(self, records):
                self.records = records
                return len(records)

        store = FakeSqlite()
        items = [{"harvest_type": "key_or_token", "identifier": "k", "timestamp": 10.0}]
        count = main._exfil_harvest_items(
            items,
            sqlite_store=store,
            transport=None,
            config={},
            sys_info={},
            e2e_protocol=None,
            data_dir="data",
            agent_id="agent-x",
        )
        assert count == 1
        assert store.records[0]["type"] == "harvest"
        assert store.records[0]["agent_id"] == "agent-x"
        assert json.loads(store.records[0]["data"])["identifier"] == "k"


class TestHarvestAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        Settings.reset()
        settings = Settings()
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("storage.backend", "sqlite")
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("general.data_dir", str(tmp_path / "data"))

        from dashboard.app import create_app
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        app = create_app()
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            test_client.app.state.sqlite_storage.insert_harvest(
                [
                    {
                        "harvest_type": "browser_credential",
                        "url": "https://example.com",
                        "username": "alice",
                        "password": "hunter2",
                        "timestamp": 100.0,
                    }
                ],
                agent_id="agent-1",
            )
            test_client.app.state.sqlite_storage.insert_harvest(
                [
                    {
                        "harvest_type": "key_or_token",
                        "identifier": "id_rsa",
                        "content": "PRIVATE KEY",
                        "timestamp": 200.0,
                    }
                ],
                agent_id="agent-2",
            )
            yield test_client
        Settings.reset()

    def test_list_filter_and_redact(self, client: TestClient):
        res = client.get("/api/dashboard/harvest/items")
        assert res.status_code == 200
        assert res.json()["total"] == 2

        res = client.get("/api/dashboard/harvest/items?agent_id=agent-1")
        assert res.json()["total"] == 1
        assert res.json()["items"][0]["data"]["password"] == "hunter2"

        res = client.get(
            "/api/dashboard/harvest/items?agent_id=agent-1&type=browser_credential&redact=1"
        )
        item = res.json()["items"][0]
        assert item["data"]["password"] == "***"
        assert item["data"]["username"] == "alice"

        res = client.get("/api/dashboard/harvest/items?q=example.com")
        assert res.json()["total"] == 1

    def test_summary(self, client: TestClient):
        res = client.get("/api/dashboard/harvest/summary")
        assert res.status_code == 200
        data = res.json()
        assert data["total"] == 2
        assert data["by_agent"]["agent-1"] == 1
        assert data["by_type"]["browser_credential"] == 1

    def test_trigger_sends_command(self, client: TestClient):
        class FakeController:
            def __init__(self):
                self.calls = []

            async def stop(self):
                pass

            async def send_command_async(self, agent_id, action, params, priority):
                self.calls.append((agent_id, action, params))
                return "cmd-1"

        fake = FakeController()
        client.app.state.fleet_controller = fake
        res = client.post(
            "/api/dashboard/harvest/trigger",
            json={"agent_id": "agent-1", "sources": ["keys"]},
        )
        assert res.status_code == 200
        assert res.json()["command_id"] == "cmd-1"
        assert fake.calls == [("agent-1", "harvest", {"sources": ["keys"]})]

    def test_fleet_agent_harvest_endpoint(self, client: TestClient):
        res = client.get("/api/dashboard/fleet/agents/agent-2/harvest")
        assert res.status_code == 200
        assert res.json()["total"] == 1
