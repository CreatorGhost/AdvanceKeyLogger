"""Tests for Package 8 wiring: image scrubber, adaptive/budget, settings API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from config.settings import Settings


class TestScreenshotScrubber:
    def test_high_stealth_strips_exif(self, tmp_path: Path, monkeypatch):
        from capture.screenshot_capture import ScreenshotCapture

        def fake_pil_capture(self, output_path, fmt, quality):
            img = Image.new("RGB", (24, 24), "red")
            exif = img.getexif()
            exif[0x010F] = "SecretCameraMake"
            img.save(str(output_path), format="JPEG", exif=exif)

        monkeypatch.setattr(ScreenshotCapture, "_pil_capture", fake_pil_capture)
        cap = ScreenshotCapture(
            {"format": "jpg", "quality": 80},
            global_config={
                "general": {"data_dir": str(tmp_path)},
                "stealth": {"enabled": True, "level": "high"},
            },
        )
        cap._use_native = False
        cap.start()
        path = cap.take_screenshot()
        assert path is not None and path.exists()
        with Image.open(path) as img:
            assert len(img.getexif()) == 0

    def test_medium_stealth_keeps_file_unchanged_scrub_flag(self, tmp_path: Path):
        from capture.screenshot_capture import ScreenshotCapture

        cap = ScreenshotCapture(
            {"format": "png"},
            global_config={
                "general": {"data_dir": str(tmp_path)},
                "stealth": {"enabled": True, "level": "medium"},
            },
        )
        assert cap._scrub_images is False
        cap.set_stealth_config({"enabled": True, "level": "high"})
        assert cap._scrub_images is True


class TestAdaptiveAndResources:
    def test_adaptive_policy_skips_screenshots_high_cpu(self):
        from capture.adaptive_engine import AdaptiveEngine, SystemSnapshot

        engine = AdaptiveEngine({"adaptive": {"enabled": True}})
        policy = engine.evaluate(system=SystemSnapshot(cpu_percent=90, memory_percent=40))
        assert policy.screenshot_enabled is False
        assert "CPU high" in (policy.throttle_reason or "")
        assert engine.get_status()["last_policy"]["screenshot_enabled"] is False
        engine.update_config({"cpu_high_threshold": 70})
        assert engine.get_status()["thresholds"]["cpu_high_threshold"] == 70

    def test_screenshot_skipped_by_adaptive_policy(self, tmp_path: Path):
        from capture.adaptive_engine import AdaptivePolicy
        from capture.screenshot_capture import ScreenshotCapture

        cap = ScreenshotCapture(
            {"format": "png"}, global_config={"general": {"data_dir": str(tmp_path)}}
        )
        cap._use_native = False
        cap.start()
        cap.set_adaptive_policy(AdaptivePolicy(screenshot_enabled=False))
        assert cap.take_screenshot() is None

    def test_resource_budget_denies_when_over_limit(self, monkeypatch):
        from capture.resource_manager import ResourceManager, ResourceUsage

        rm = ResourceManager(
            {
                "resources": {
                    "enabled": True,
                    "cpu_limit": 10,
                    "budgets": {"screenshot": {"priority": 5}},
                }
            }
        )

        def fake_refresh():
            with rm._lock:
                rm._usage = ResourceUsage(cpu_percent=99.0)
                rm._enforce_budgets(rm._usage)
            return rm._usage

        monkeypatch.setattr(rm, "refresh", fake_refresh)
        with rm.budget("screenshot") as budget:
            assert budget is None
        assert rm.can_proceed("screenshot") is False
        status = rm.get_status()
        assert status["budgets"]["screenshot"]["paused"] is True

        rm.set_limits(cpu_limit=100)
        with rm.budget("screenshot") as budget:
            assert budget is not None

    def test_agent_handlers_status_adaptive_budget_and_scrub(self, tmp_path: Path):
        from agent_controller import Agent
        from stealth.image_scrubber import ImageScrubber

        screenshots = tmp_path / "screenshots"
        screenshots.mkdir()
        img_path = screenshots / "shot.jpg"
        img = Image.new("RGB", (20, 20), "blue")
        exif = img.getexif()
        exif[0x010F] = "Camera"
        img.save(str(img_path), format="JPEG", exif=exif)

        agent = Agent(
            {
                "agent_id": "a1",
                "global_config": {
                    "general": {"data_dir": str(tmp_path)},
                    "adaptive": {"enabled": False},
                    "resources": {"enabled": False},
                },
            }
        )
        status = agent.command_handlers["get_status"]({})
        assert "adaptive" in status and "resources" in status and "stealth" in status

        res = agent.command_handlers["set_adaptive"]({"enabled": True, "base_interval": 2.0})
        assert res["accepted"]["base_interval"] == 2.0
        assert agent.adaptive_engine.enabled is True

        res = agent.command_handlers["set_budget"](
            {"enabled": True, "cpu_limit": 25, "component": "screenshot", "max_cpu_percent": 10}
        )
        assert res["accepted"]["cpu_limit"] == 25
        assert res["resources"]["budgets"]["screenshot"]["max_cpu_percent"] == 10

        scrub = agent.command_handlers["scrub_images"]({"path": str(screenshots)})
        assert scrub["scrubbed"] == 1
        assert ImageScrubber.clean_existing_file(str(img_path))
        with Image.open(img_path) as opened:
            assert len(opened.getexif()) == 0


class TestSettingsAndProfilesAPI:
    @pytest.fixture
    def client(self, tmp_path: Path, monkeypatch):
        settings = Settings()
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("fleet.auth.jwt_secret", "test-secret-key-32chars-minimum-0000")
        monkeypatch.setenv("AKL_CONFIG_DIR", str(tmp_path / "config"))

        from dashboard.app import create_app
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        app = create_app()
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            yield test_client

    def test_put_config_accepts_valid_and_rejects_invalid(self, client):
        res = client.put(
            "/api/dashboard/config",
            json={"patch": {"capture": {"keyboard": {"enabled": True}}, "bogus": {"x": 1}}},
        )
        assert res.status_code == 200
        body = res.json()
        assert "capture.keyboard.enabled" in body["accepted"]
        assert body["rejected"]["bogus.x"] == "not_allowed"
        assert Settings().get("capture.keyboard.enabled") is True

        res = client.put(
            "/api/dashboard/config",
            json={"patch": {"adaptive": {"base_interval": 0}, "nope": 1}},
        )
        assert res.json()["applied"] is False
        assert "adaptive.base_interval" in res.json()["rejected"]
        assert "nope" in res.json()["rejected"]

        res = client.put(
            "/api/dashboard/config",
            json={"patch": {"stealth": {"level": "high"}, "adaptive": {"enabled": True}}},
        )
        assert res.json()["applied"] is True
        assert Settings().get("stealth.level") == "high"

    def test_profile_crud_roundtrip(self, client, tmp_path: Path):
        res = client.post(
            "/api/dashboard/profiles",
            json={
                "name": "low_power",
                "description": "Low power mode",
                "overrides": {
                    "capture": {"screenshot": {"enabled": False}},
                    "adaptive": {"base_interval": 5.0},
                },
            },
        )
        assert res.status_code == 200, res.text
        profile = res.json()["profile"]
        assert profile["name"] == "low_power"
        assert profile["overrides"]["adaptive"]["base_interval"] == 5.0
        assert (tmp_path / "config" / "profiles" / "low_power.yaml").is_file()

        listed = client.get("/api/dashboard/profiles").json()
        assert listed["profiles"][0]["name"] == "low_power"

        res = client.put(
            "/api/dashboard/profiles/low_power",
            json={
                "description": "Updated",
                "overrides": {"capture": {"clipboard": {"enabled": False}}},
            },
        )
        assert res.status_code == 200
        assert res.json()["profile"]["description"] == "Updated"

        detail = client.get("/api/dashboard/profiles/low_power")
        assert detail.status_code == 200
        assert detail.json()["profile"]["overrides"]["capture"]["clipboard"]["enabled"] is False

        res = client.post("/api/dashboard/profiles", json={"name": "bad/name", "overrides": {}})
        assert res.status_code == 400

        deleted = client.delete("/api/dashboard/profiles/low_power")
        assert deleted.status_code == 200
        assert client.get("/api/dashboard/profiles/low_power").status_code == 404
