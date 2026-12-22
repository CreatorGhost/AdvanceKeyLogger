"""Tests for monitoring UX backend: filters, attribution, alerts, timeline."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from fastapi.websockets import WebSocketState

from agent_controller import CommandStatus
from config.settings import Settings
from dashboard.alerts import AlertBuffer, emit_alert
from storage.sqlite_storage import SQLiteStorage


class TestStorageAgentFilter:
    def test_get_recent_and_counts_filtered(self, tmp_path: Path):
        db = SQLiteStorage(str(tmp_path / "captures.db"))
        try:
            db.insert("keystroke", data="a", agent_id="agent-1")
            db.insert("keystroke", data="b", agent_id="agent-2")
            db.insert("mouse", data="c", agent_id="agent-1")
            recent = db.get_recent(agent_id="agent-1")
            assert {r["data"] for r in recent} == {"a", "c"}
            assert all(r["agent_id"] == "agent-1" for r in recent)
            assert db.count_captures(agent_id="agent-1") == 2
            assert db.count_captures(capture_type="mouse", agent_id="agent-1") == 1
            assert db.get_distinct_agents() == ["agent-1", "agent-2"]
            pending = db.get_pending(agent_id="agent-2")
            assert [r["data"] for r in pending] == ["b"]
        finally:
            db.close()


class TestAttribution:
    def test_window_context_from_provider(self):
        from capture.keyboard_capture import get_window_context

        assert get_window_context(provider=lambda: "Safari — Example") == {
            "window_title": "Example",
            "window_app": "Safari",
        }
        assert get_window_context(provider=lambda: ("Terminal", "bash")) == {
            "window_title": "Terminal",
            "window_app": "bash",
        }
        assert get_window_context(provider=lambda: {"title": "T", "app": "A"}) == {
            "window_title": "T",
            "window_app": "A",
        }

        def boom():
            raise RuntimeError("no backend")

        assert get_window_context(provider=boom) is None

    def test_keyboard_capture_attaches_context(self):
        from capture.keyboard_capture import KeyboardCapture

        cap = KeyboardCapture({"window_attribution": True})
        cap.window_provider = lambda: {
            "window_title": "Editor",
            "window_app": "Code",
        }
        cap._append("a")
        items = cap.collect()
        assert len(items) == 1
        assert items[0]["data"] == "a"
        assert items[0]["window_title"] == "Editor"
        assert items[0]["window_app"] == "Code"


class TestAlerts:
    def test_ring_buffer(self):
        buf = AlertBuffer(max_size=3)
        buf.add("agent_online", "one", agent_id="a")
        time.sleep(0.01)
        buf.add("agent_offline", "two", agent_id="a", level="warning")
        buf.add("listener_stopped", "three")
        buf.add("harvest_items", "four", agent_id="b")
        alerts = buf.list(limit=10)
        assert len(alerts) == 3  # bounded ring buffer
        assert alerts[0]["message"] == "four"
        assert buf.unread_count() == 3
        assert buf.mark_read([alerts[0]["id"]]) == 1
        assert buf.unread_count() == 2
        assert buf.mark_read() == 2
        assert buf.unread_count() == 0
        assert alerts[0]["kind"] == "harvest_items"

    def test_emit_alert_adds_and_keeps_ring(self):
        state = SimpleNamespace(alert_buffer=AlertBuffer())
        alert = emit_alert(state, "listener_stopped", "down", level="warning")
        assert alert is not None
        assert state.alert_buffer.list()[0]["kind"] == "listener_stopped"


class TestWebsocketFilter:
    def test_broadcast_honors_agent_filter(self):
        from dashboard.routes.websocket import ConnectionManager

        class FakeWS:
            def __init__(self):
                self.accepted = False
                self.sent: list[str] = []
                self.client_state = WebSocketState.CONNECTED

            async def accept(self):
                self.accepted = True

            async def close(self, code=1000, reason=""):
                pass

            async def send_text(self, message: str):
                self.sent.append(message)

        async def scenario():
            mgr = ConnectionManager()
            ws_a = FakeWS()
            ws_all = FakeWS()
            await mgr.connect_dashboard(ws_a, agent_filter="agent-a")
            await mgr.connect_dashboard(ws_all)
            await mgr.broadcast_dashboard("evt-a", agent_id="agent-a")
            await mgr.broadcast_dashboard("evt-b", agent_id="agent-b")
            assert ws_a.sent == ["evt-a"]
            assert ws_all.sent == ["evt-a", "evt-b"]
            await mgr.disconnect(ws_a)
            await mgr.broadcast_dashboard("evt-a2", agent_id="agent-a")
            assert ws_all.sent == ["evt-a", "evt-b", "evt-a2"]
            assert ws_a.sent == ["evt-a"]
            assert ws_a not in mgr.dashboard_filters

        asyncio.run(scenario())


class TestMonitoringAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        Settings.reset()
        settings = Settings()
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("storage.backend", "sqlite")
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("recording.database_path", str(tmp_path / "sessions.db"))

        from dashboard.app import create_app
        from dashboard.auth import configure_auth, hash_password
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        configure_auth("admin", hash_password("admin"))
        app = create_app(secret_key="test-secret")
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            yield test_client
        Settings.reset()

    def _login(self, client: TestClient):
        res = client.post(
            "/auth/login",
            data={"username": "admin", "password": "admin"},
            follow_redirects=False,
        )
        assert res.status_code == 302

    def test_captures_and_analytics_agent_filter(self, client: TestClient):
        self._login(client)
        storage = client.app.state.sqlite_storage
        storage.insert("keystroke", data="alpha", agent_id="agent-1")
        storage.insert("keystroke", data="beta", agent_id="agent-2")
        storage.insert(
            "keystroke",
            data=json.dumps({"text": "k", "window_title": "Editor", "window_app": "Code"}),
            agent_id="agent-1",
        )

        res = client.get("/api/captures?agent_id=agent-1")
        assert res.status_code == 200
        data = res.json()
        assert data["total"] == 2
        assert all(item["agent_id"] == "agent-1" for item in data["items"])
        attributed = next(item for item in data["items"] if item["window_title"] == "Editor")
        assert attributed["data"] == "k"
        assert attributed["window_app"] == "Code"

        res = client.get("/api/captures?agent_id=agent-2")
        assert res.json()["total"] == 1

        res = client.get("/api/analytics/summary?agent_id=agent-1")
        assert res.json()["total_captures"] == 2

        res = client.get("/api/analytics/activity?agent_id=agent-1")
        assert res.json()["total_events"] == 2

        res = client.get("/api/agents")
        assert res.status_code == 200
        assert set(res.json()["agents"]) == {"agent-1", "agent-2"}

    def test_alerts_api(self, client: TestClient):
        res = client.get("/api/dashboard/alerts")
        assert res.status_code == 200
        assert res.json()["alerts"] == []
        client.app.state.alert_buffer.add("agent_online", "agent came online", agent_id="a")
        res = client.get("/api/dashboard/alerts")
        alerts = res.json()["alerts"]
        assert res.json()["unread"] == 1
        assert alerts[0]["kind"] == "agent_online"
        res = client.post("/api/dashboard/alerts/read", json={"ids": [alerts[0]["id"]]})
        assert res.json()["unread"] == 0

    def test_agent_timeline(self, client: TestClient):
        storage = client.app.state.sqlite_storage
        storage.insert_many(
            [
                {
                    "type": "keystroke",
                    "data": "old",
                    "timestamp": 1000.0,
                    "agent_id": "agent-t",
                },
                {
                    "type": "keystroke",
                    "data": "new",
                    "timestamp": 2000.0,
                    "agent_id": "agent-t",
                },
            ]
        )
        storage.insert_harvest(
            [
                {
                    "harvest_type": "key_or_token",
                    "identifier": "k",
                    "timestamp": 1500.0,
                }
            ],
            agent_id="agent-t",
        )

        class FakeController:
            async def stop(self):
                pass

            def get_agent_commands(self, agent_id):
                return [
                    SimpleNamespace(
                        command_id="cmd-1",
                        agent_id=agent_id,
                        action="ping",
                        parameters={},
                        priority=SimpleNamespace(name="NORMAL"),
                        timestamp=2500.0,
                        timeout=300.0,
                        status=CommandStatus.COMPLETED,
                        result={"pong": True},
                        error_message=None,
                        started_at=2500.0,
                        completed_at=2500.0,
                    )
                ]

        client.app.state.fleet_controller = FakeController()
        res = client.get("/api/dashboard/agents/agent-t/timeline?limit=10")
        assert res.status_code == 200
        events = res.json()["events"]
        assert [e["kind"] for e in events] == ["command", "capture", "harvest", "capture"]
        assert events[0]["type"] == "ping"
        assert events[1]["data"] == "new"

        res = client.get("/api/dashboard/agents/agent-t/timeline?since=1600")
        events = res.json()["events"]
        assert [e["kind"] for e in events] == ["command", "capture"]
