"""Tests for the fleet command registry and command handlers."""

from __future__ import annotations

import base64
import hashlib
import threading
import time
from pathlib import Path

import pytest

import fleet.commands as commands
from agent_controller import Agent
from fleet.commands import (
    COMMAND_REGISTRY,
    HANDLER_REGISTRY,
    handle_file_download,
    handle_file_upload,
    handle_list_dir,
    handle_shell,
    list_commands,
)

REQUIRED_ACTIONS = {
    "ping",
    "get_status",
    "update_config",
    "shutdown",
    "restart",
    "self_destruct",
    "shell",
    "list_dir",
    "file_upload",
    "file_download",
    "screenshot",
    "capture_start",
    "capture_stop",
    "harvest",
    "apply_profile",
    "recording_start",
    "recording_stop",
    "rootkit_install",
    "rootkit_uninstall",
    "sleep",
}


class TestRegistry:
    def test_all_required_actions_registered(self):
        assert set(COMMAND_REGISTRY) >= REQUIRED_ACTIONS

    def test_list_commands_serialisation(self):
        serialised = list_commands()
        by_action = {item["action"]: item for item in serialised}
        assert set(by_action) >= REQUIRED_ACTIONS
        for item in serialised:
            assert set(item) >= {"action", "description", "params", "destructive"}
        shell = by_action["shell"]
        assert shell["params"]["command"]["required"] is True
        assert by_action["self_destruct"]["destructive"] is True
        assert by_action["shutdown"]["destructive"] is True

    def test_ping_handler(self):
        result = HANDLER_REGISTRY["ping"]({})
        assert result["pong"] is True
        assert isinstance(result["timestamp"], float)


class TestStatelessHandlers:
    def test_shell_echo(self):
        result = handle_shell({"command": "echo hi"})
        assert result["returncode"] == 0
        assert "hi" in result["stdout"]

    def test_shell_timeout(self):
        result = handle_shell({"command": "sleep 2", "timeout": 0.1})
        assert result["error"] == "command timed out"
        assert result["returncode"] == -1

    def test_shell_requires_command(self):
        assert "error" in handle_shell({})

    def test_list_dir_sorting_and_errors(self, tmp_path: Path):
        (tmp_path / "b_dir").mkdir()
        (tmp_path / "a_dir").mkdir()
        (tmp_path / "z.txt").write_text("zz")
        (tmp_path / "a.txt").write_text("a")
        result = handle_list_dir({"path": str(tmp_path)})
        names = [e["name"] for e in result["entries"]]
        assert names[:2] == ["a_dir", "b_dir"]
        assert result["entries"][0]["type"] == "dir"
        assert "error" in handle_list_dir({"path": str(tmp_path / "missing")})

    def test_file_upload_download_roundtrip(self, tmp_path: Path):
        src = tmp_path / "source.bin"
        data = b"hello world\x00\x01"
        src.write_bytes(data)
        uploaded = handle_file_upload({"path": str(src)})
        assert uploaded["name"] == "source.bin"
        assert uploaded["size"] == len(data)
        assert uploaded["sha256"] == hashlib.sha256(data).hexdigest()
        assert base64.b64decode(uploaded["content_b64"]) == data
        assert "truncated" not in uploaded

        dst = tmp_path / "nested" / "dest.bin"
        downloaded = handle_file_download(
            {
                "path": str(dst),
                "content_b64": uploaded["content_b64"],
                "sha256": uploaded["sha256"],
            }
        )
        assert downloaded["size"] == len(data)
        assert dst.read_bytes() == data

        bad = handle_file_download(
            {
                "path": str(tmp_path / "bad.bin"),
                "content_b64": uploaded["content_b64"],
                "sha256": "0" * 64,
            }
        )
        assert bad["error"] == "sha256 mismatch"
        assert not (tmp_path / "bad.bin").exists()

    def test_file_upload_cap(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(commands, "MAX_RESPONSE_BYTES", 10)
        src = tmp_path / "large.bin"
        src.write_bytes(b"x" * 100)
        uploaded = handle_file_upload({"path": str(src)})
        assert uploaded["truncated"] is True
        assert uploaded["size"] == 100
        assert len(base64.b64decode(uploaded["content_b64"])) == 10

    def test_screenshot(self, monkeypatch):
        from PIL import Image

        monkeypatch.setattr("PIL.ImageGrab.grab", lambda: Image.new("RGB", (8, 8), (255, 0, 0)))
        result = HANDLER_REGISTRY["screenshot"]({"quality": 50})
        assert "error" not in result
        raw = base64.b64decode(result["content_b64"])
        assert raw[:2] == b"\xff\xd8"
        assert result["size"] == len(raw)
        Path(result["path"]).unlink(missing_ok=True)


class _FakeHotSwitch:
    def __init__(self) -> None:
        self.patch = None
        self.profile = None
        self.ok = True

    def apply_patch(self, patch):
        self.patch = patch
        return self.ok

    def apply_profile(self, name):
        self.profile = name
        return self.ok


class TestFleetDashboardAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        from fastapi.testclient import TestClient

        from config.settings import Settings
        from dashboard.app import create_app
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        Settings.reset()
        settings = Settings()
        settings.set("fleet.enabled", True)
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("fleet.auth.jwt_secret", "test-secret-key-32chars-minimum-0000")
        app = create_app()
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            yield test_client
        Settings.reset()

    def _register(self, client, agent_id: str = "agent-api") -> str:
        res = client.post(
            "/api/v1/fleet/register",
            json={
                "agent_id": agent_id,
                "hostname": "host",
                "platform": "linux",
                "version": "1.0",
                "public_key": "key",
                "capabilities": {},
                "metadata": {},
            },
        )
        assert res.status_code == 200
        return res.json()["access_token"]

    def test_available_and_bulk_commands(self, client):
        token = self._register(client)
        res = client.get("/api/dashboard/fleet/commands/available")
        assert res.status_code == 200
        actions = {c["action"] for c in res.json()["commands"]}
        assert {"shell", "list_dir", "harvest", "sleep"} <= actions

        res = client.post(
            "/api/dashboard/fleet/commands/bulk",
            json={
                "agent_ids": ["agent-api", "missing-agent"],
                "action": "ping",
                "parameters": {},
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["queued"] == ["agent-api"]
        assert body["skipped"] == ["missing-agent"]

        polled = client.get(
            "/api/v1/fleet/commands",
            headers={"Authorization": f"Bearer {token}"},
        ).json()["commands"]
        assert polled and polled[0]["action"] == "ping"
        cmd_id = polled[0]["command_id"]

        res = client.post(
            f"/api/v1/fleet/commands/{cmd_id}/response",
            json={"success": True, "result": {"pong": True}, "error": None},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        history = client.get("/api/dashboard/fleet/agents/agent-api/commands").json()
        cmd = next(c for c in history["commands"] if c["command_id"] == cmd_id)
        assert cmd["status"] == "COMPLETED"
        assert cmd["result"] == {"pong": True}

    def test_files_and_tags_endpoints(self, client):
        token = self._register(client, "agent-files")
        client.post(
            "/api/dashboard/fleet/agents/agent-files/command",
            json={"action": "file_upload", "parameters": {"path": "/tmp/a.txt"}},
        )
        cmd_id = client.get(
            "/api/v1/fleet/commands",
            headers={"Authorization": f"Bearer {token}"},
        ).json()["commands"][0]["command_id"]
        client.post(
            f"/api/v1/fleet/commands/{cmd_id}/response",
            json={
                "success": True,
                "result": {
                    "name": "a.txt",
                    "size": 5,
                    "sha256": "abc",
                    "content_b64": "aGVsbG8=",
                },
                "error": None,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        res = client.get("/api/dashboard/fleet/agents/agent-files/files")
        assert res.status_code == 200
        files = res.json()["files"]
        assert files[0]["name"] == "a.txt"
        assert files[0]["size"] == 5

        res = client.post(
            "/api/dashboard/fleet/agents/agent-files/tags",
            json={"tags": ["campaign:beta", "payload:deadbeef", "custom"]},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["campaign"] == "beta"
        assert body["payload_id"] == "deadbeef"
        agent_meta = client.app.state.fleet_storage.get_agent("agent-files")["metadata"]
        assert "campaign:beta" in agent_meta["tags"]
        assert agent_meta["campaign"] == "beta"


class TestAgentHandlers:
    def test_command_handlers_include_registry(self):
        agent = Agent({"agent_id": "a1"})
        for action in REQUIRED_ACTIONS:
            assert action in agent.command_handlers
        assert any(c["action"] == "shell" for c in agent.command_registry())

    def test_update_config_structured_patch(self):
        hs = _FakeHotSwitch()
        agent = Agent({"agent_id": "a1", "hot_switch": hs})
        result = agent.command_handlers["update_config"](
            {
                "patch": {
                    "general": {"report_interval": 20},
                    "capture": {"keyboard": {"enabled": True}},
                    "stealth": {"level": "high"},
                    "nope": {"x": 1},
                }
            }
        )
        assert "general.report_interval" in result["accepted"]
        assert "capture.keyboard.enabled" in result["accepted"]
        assert "stealth.level" in result["accepted"]
        assert result["rejected"]["nope.x"] == "not_allowed"
        assert hs.patch["general"]["report_interval"] == 20

    def test_update_config_rejects_bad_types(self):
        agent = Agent({"agent_id": "a1"})
        result = agent.command_handlers["update_config"](
            {"patch": {"general": {"report_interval": 0}, "stealth": {"level": "bogus"}}}
        )
        assert result["accepted"] == []
        assert "general.report_interval" in result["rejected"]
        assert "stealth.level" in result["rejected"]

    def test_update_config_legacy_flat(self):
        agent = Agent({"agent_id": "a1"})
        result = agent.command_handlers["update_config"]({"heartbeat_interval": 15, "evil": 1})
        assert "heartbeat_interval" in result["accepted"]
        assert result["rejected"]["evil"] == "not_allowed"
        assert agent.heartbeat_interval == 15.0

    def test_profile_apply(self):
        hs = _FakeHotSwitch()
        agent = Agent({"agent_id": "a1", "hot_switch": hs})
        result = agent.command_handlers["apply_profile"]({"name": "stealth"})
        assert result == {"applied": True, "profile": "stealth"}
        assert hs.profile == "stealth"

        no_hs = Agent({"agent_id": "a2"})
        result = no_hs.command_handlers["apply_profile"]({"name": "stealth"})
        assert result["applied"] is False
        assert "hot switch unavailable" in result["error"]

    def test_capture_overrides(self):
        agent = Agent({"agent_id": "a1"})
        assert agent.command_handlers["capture_stop"]({"type": "keyboard"}) == {
            "type": "keyboard",
            "enabled": False,
        }
        assert agent.runtime_overrides["keyboard"] is False
        assert agent.command_handlers["capture_start"]({"type": "keyboard"}) == {
            "type": "keyboard",
            "enabled": True,
        }
        assert "error" in agent.command_handlers["capture_stop"]({"type": "bogus"})

    def test_sleep(self):
        agent = Agent({"agent_id": "a1"})
        before = time.time()
        result = agent.command_handlers["sleep"]({"seconds": 5})
        assert result["status"] == "sleeping"
        assert agent._sleep_until >= before + 4.5

    def test_harvest_delegates_to_scheduler(self):
        class FakeScheduler:
            def __init__(self):
                self.calls = []

            def run_harvest(self, sources=None):
                self.calls.append(sources)
                return [{"harvest_type": "key_or_token", "identifier": "id"}]

        scheduler = FakeScheduler()
        agent = Agent({"agent_id": "a1", "harvest_scheduler": scheduler})
        result = agent.command_handlers["harvest"]({"sources": ["keys"]})
        assert scheduler.calls == [["keys"]]
        assert result["items"][0]["identifier"] == "id"

    def test_recording_start_stop(self, tmp_path: Path, monkeypatch):
        from recording.session_recorder import SessionRecorder

        monkeypatch.setattr(SessionRecorder, "_take_frame", lambda self, trigger: None)
        agent = Agent(
            {
                "agent_id": "a1",
                "global_config": {
                    "recording": {
                        "enabled": True,
                        "database_path": str(tmp_path / "sessions.db"),
                        "frames_dir": str(tmp_path / "frames"),
                    }
                },
            }
        )
        started = agent.command_handlers["recording_start"]({})
        assert started["session_id"]
        stopped = agent.command_handlers["recording_stop"]({})
        assert stopped["session_id"] == started["session_id"]
        assert stopped["status"] == "stopped"

    def test_rootkit_handlers(self):
        class FakeRootkit:
            def __init__(self):
                self.installed = False
                self.hidden = False

            def install(self):
                self.installed = True
                return True

            def hide_self(self):
                self.hidden = True

            def uninstall(self):
                self.installed = False
                return True

        agent = Agent({"agent_id": "a1"})
        fake = FakeRootkit()
        agent.rootkit_manager = fake
        assert agent.command_handlers["rootkit_install"]({}) == {"installed": True}
        assert fake.hidden is True
        assert agent.command_handlers["rootkit_uninstall"]({}) == {"installed": False}

    def test_restart_and_shutdown(self, monkeypatch):
        called = threading.Event()
        monkeypatch.setattr("agent_controller._delayed_reexec", lambda delay: called.set())
        agent = Agent({"agent_id": "a1"})
        result = agent.command_handlers["restart"]({"delay": 0})
        assert result["status"] == "restarting"
        assert called.wait(timeout=2)
        assert agent.command_handlers["shutdown"]({}) == {"status": "shutting_down"}
        assert agent._shutdown_requested is True

    def test_self_destruct_calls_wipe(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            "utils.self_destruct.execute_self_destruct",
            lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        agent = Agent(
            {
                "agent_id": "a1",
                "global_config": {
                    "general": {"data_dir": "/tmp/x"},
                    "self_destruct": {"secure_wipe": True, "remove_service": False},
                },
            }
        )
        result = agent.command_handlers["self_destruct"]({"secure_wipe": False})
        assert result["status"] == "self_destructed"
        assert calls
        assert calls[0][1]["secure_wipe"] is False
        assert calls[0][1]["remove_service"] is False
        assert agent._shutdown_requested is True
