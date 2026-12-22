"""Tests for persistence, lifecycle, embedded config, and staged stub."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

import main
from config.hot_switch import HotSwitch
from config.settings import Settings
from service.linux_systemd import SystemdManager
from service.manager import ServiceSpec
from storage.fleet_storage import FleetStorage


class TestEmbeddedConfig:
    def test_resolve_config_path_explicit(self):
        assert main.resolve_config_path("/tmp/custom.yaml") == "/tmp/custom.yaml"

    def test_resolve_config_path_embedded_fallback(self, tmp_path: Path, monkeypatch):
        fake_main = tmp_path / "main.py"
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        embedded = config_dir / "_embedded_config.yaml"
        embedded.write_text(
            "payload_id: embedded123\n"
            "general:\n  report_interval: 45\n"
            "capture:\n  keyboard:\n    enabled: true\n"
        )
        monkeypatch.setattr(main, "__file__", str(fake_main))
        resolved = main.resolve_config_path(None)
        assert resolved == str(embedded)
        Settings.reset()
        settings = Settings(resolved)
        assert settings.get("payload_id") == "embedded123"
        assert settings.get("general.report_interval") == 45


class TestKillDate:
    def test_parse_epoch_and_iso(self):
        assert main._parse_kill_date(1700000000) == 1700000000.0
        assert main._parse_kill_date("1700000000") == 1700000000.0
        assert main._parse_kill_date("") is None
        assert main._parse_kill_date("not-a-date") is None
        iso = main._parse_kill_date("2020-01-01")
        assert iso is not None and iso < time.time()

    def test_kill_date_passed(self):
        config = {"self_destruct": {"kill_date": "2020-01-01"}}
        assert main._kill_date_passed(config) is True
        config["self_destruct"]["kill_date"] = "2999-01-01"
        assert main._kill_date_passed(config) is False
        config["self_destruct"]["kill_date"] = ""
        assert main._kill_date_passed(config) is False


class TestAutoInstall:
    def test_auto_install_calls_manager(self, monkeypatch):
        calls = []

        class FakeManager:
            def __init__(self, config):
                self.config = config

            def install(self):
                calls.append("install")
                return "Installed"

            def start(self):
                calls.append("start")
                return "Started"

        monkeypatch.setattr("service.ServiceManager", FakeManager)
        monkeypatch.setattr(main, "_service_unit_exists", lambda name: False)
        monkeypatch.setattr(main, "_running_under_service_manager", lambda: False)

        result = main._maybe_auto_install(
            {"service": {"auto_install": True, "name": "system-helper"}}
        )
        assert result == "Installed"
        assert calls == ["install", "start"]

    def test_auto_install_guards(self, monkeypatch):
        calls = []

        class FakeManager:
            def __init__(self, config):
                pass

            def install(self):
                calls.append("install")
                return "Installed"

            def start(self):
                calls.append("start")
                return "Started"

        monkeypatch.setattr("service.ServiceManager", FakeManager)
        # disabled by config
        assert main._maybe_auto_install({"service": {"auto_install": False}}) is None
        # no-persist flag
        assert (
            main._maybe_auto_install({"service": {"auto_install": True}}, no_persist=True) is None
        )
        # existing unit guard
        monkeypatch.setattr(main, "_service_unit_exists", lambda name: True)
        assert main._maybe_auto_install({"service": {"auto_install": True}}) == "already_installed"
        assert calls == []

    def test_systemd_unit_created_once(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setattr(
            "service.linux_systemd._run",
            lambda cmd, check=True: type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
        )
        spec = ServiceSpec(
            name="system-helper",
            description="System Helper Service",
            config_path=str(tmp_path / "config.yaml"),
            restart_sec=10,
            start_limit_burst=3,
            start_limit_interval=60,
            display=":0",
        )
        manager = SystemdManager()
        manager.install(spec)
        unit = tmp_path / ".config" / "systemd" / "user" / "system-helper.service"
        assert unit.exists()
        first = unit.read_text()
        manager.install(spec)
        assert len(list(unit.parent.glob("*.service"))) == 1
        assert unit.read_text() == first


class TestHotSwitchListeners:
    def test_apply_capture_change(self):
        class FakeCapture:
            def __init__(self, name, running):
                self.capture_name = name
                self.is_running = running
                self.started = 0
                self.stopped = 0

            def start(self):
                self.started += 1
                self.is_running = True

            def stop(self):
                self.stopped += 1
                self.is_running = False

        keyboard = FakeCapture("keyboard", False)
        screenshot = FakeCapture("screenshot", True)
        old = {"capture": {"keyboard": {"enabled": False}, "screenshot": {"enabled": True}}}
        new = {"capture": {"keyboard": {"enabled": True}, "screenshot": {"enabled": False}}}
        assert main._apply_capture_change([keyboard, screenshot], old, new) is True
        assert keyboard.started == 1 and keyboard.is_running is True
        assert screenshot.stopped == 1 and screenshot.is_running is False

    def test_apply_capture_change_instantiates_new_capture(self, monkeypatch):
        class FakeNewCapture:
            def __init__(self, cfg, global_config=None):
                self.cfg = cfg
                self.global_config = global_config
                self.capture_name = None
                self.is_running = False

            def start(self):
                self.is_running = True

            def stop(self):
                self.is_running = False

        monkeypatch.setattr(main, "get_capture_class", lambda name: FakeNewCapture)
        captures = []
        old = {"capture": {"audio": {"enabled": False}}}
        new = {"capture": {"audio": {"enabled": True}}}
        assert main._apply_capture_change(captures, old, new) is True
        assert len(captures) == 1
        assert captures[0].capture_name == "audio"
        assert captures[0].is_running is True
        assert captures[0].global_config == new

    def test_apply_harvest_change(self):
        class FakeScheduler:
            _interval = 3600
            _enabled_sources = ["browser_creds"]
            _change_detection = True

        scheduler = FakeScheduler()
        main._apply_harvest_change(
            scheduler,
            {},
            {
                "harvest": {
                    "interval_seconds": 120,
                    "sources": ["keys"],
                    "change_detection": False,
                }
            },
        )
        assert scheduler._interval == 120
        assert scheduler._enabled_sources == ["keys"]
        assert scheduler._change_detection is False

    def test_hot_switch_report_interval_listener(self):
        Settings.reset()
        settings = Settings()
        hs = HotSwitch(settings)
        seen = []

        def listener(old, new):
            seen.append((new.get("general", {}) or {}).get("report_interval"))
            return True

        hs.on_change("general.report_interval", listener)
        assert hs.apply_patch({"general": {"report_interval": 45}}) is True
        assert settings.get("general.report_interval") == 45
        assert seen == [45]
        Settings.reset()


class TestStagedStubEndpoint:
    def test_payload_config_endpoint(self, tmp_path: Path):
        storage = FleetStorage(str(tmp_path / "fleet.db"))
        try:
            storage.create_payload(
                {
                    "name": "stub-test",
                    "target_os": "linux",
                    "config_yaml": "payload_id: stubcfg\ngeneral:\n  report_interval: 10\n",
                    "config_hash": "abc",
                    "payload_id": "stubid",
                    "artifacts": [],
                }
            )
        finally:
            storage.close()

        from server.app import create_app

        app = create_app(
            {
                "key_store_path": str(tmp_path / "keys"),
                "storage_dir": str(tmp_path / "storage"),
                "payloads_db": str(tmp_path / "fleet.db"),
            }
        )
        client = TestClient(app)
        res = client.get("/payload/stubid/config")
        assert res.status_code == 200
        assert "payload_id: stubcfg" in res.text
        res = client.get("/payload/stubid")
        assert res.status_code == 200
        assert res.json()["name"] == "stub-test"
        assert "config_yaml" not in res.json()
        assert client.get("/payload/missing/config").status_code == 404
