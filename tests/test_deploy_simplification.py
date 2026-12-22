"""Tests for Package 12 dashboard simplification: presets, oneclick, bundles."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config.settings import Settings


class TestDeploySimplification:
    @pytest.fixture
    def client(self, tmp_path: Path):
        settings = Settings()
        settings.set("payload.data_dir", str(tmp_path / "payloads"))
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        settings.set("fleet.enrollment.required", True)

        from dashboard.app import create_app
        from dashboard.auth import configure_auth, hash_password
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        configure_auth("admin", hash_password("admin"))
        app = create_app(secret_key="test-secret")
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            login = test_client.post(
                "/auth/login",
                data={"username": "admin", "password": "admin"},
                follow_redirects=False,
            )
            assert login.status_code == 302
            yield test_client

    def test_presets_endpoint_contains_all_missions(self, client):
        res = client.get("/api/dashboard/presets")
        assert res.status_code == 200
        presets = {p["id"]: p for p in res.json()["presets"]}
        assert {
            "full_monitor",
            "stealth_implant",
            "credential_grabber",
            "recon",
            "session_spy",
            "carrier_delivery",
        } <= set(presets)
        assert presets["stealth_implant"]["form"]["stealth"]["level"] == "maximum"
        assert presets["recon"]["form"]["report_interval"] == 10
        assert presets["recon"]["form"]["stealth"]["level"] == "off"
        for preset in presets.values():
            assert preset["name"] and preset["description"]
            assert preset["bullets"]

    def test_oneclick_deploy_with_mocked_listener(self, client, tmp_path: Path):
        key = base64.b64encode(b"k" * 32).decode()

        class FakeManager:
            def __init__(self):
                self.running = False
                self.public_key_value = ""

            def status(self):
                return {
                    "running": self.running,
                    "public_key": self.public_key_value,
                    "host": "127.0.0.1",
                    "port": 8000,
                    "public_listener_url": "http://127.0.0.1:8000/ingest",
                    "public_dashboard_url": "http://testserver/api/v1/fleet",
                }

            def generate_keys(self):
                self.public_key_value = key
                return key

            def start(self):
                self.running = True
                return self.status()

            def stop(self):
                self.running = False
                return self.status()

        fake = FakeManager()
        client.app.state.listener_manager = fake
        csrf = client.cookies.get("csrf_token") or ""
        if not csrf:
            client.get("/api/health")
            csrf = client.cookies.get("csrf_token") or ""

        res = client.post(
            "/api/dashboard/deploy/oneclick",
            json={
                "preset": "stealth_implant",
                "name": "stealth-test",
                "target_os": "linux",
                "campaign": "alpha",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["payload_id"]
        assert body["manifest_id"]
        assert body["listener"]["key_generated"] is True
        assert body["listener"]["started"] is True
        assert body["listener"]["url"].endswith("/ingest")
        assert body["run_command"] == "bash deploy.sh"
        assert body["bundle_url"] == (
            f"/api/dashboard/payloads/{body['payload_id']}/download/bundle"
        )
        assert "max" in body["config_yaml"].lower()
        kinds = {a["kind"] for a in body["artifacts"]}
        assert {"config", "script", "stub", "bundle"} <= kinds

        # Enrollment key was auto-created because enrollment.required=true
        keys = client.app.state.fleet_storage.list_enrollment_keys()
        assert keys and keys[0]["label"] == "alpha"

        bundle = client.get(body["bundle_url"])
        assert bundle.status_code == 200
        assert bundle.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as zf:
            names = set(zf.namelist())
            assert "config.yaml" in names
            assert "deploy.sh" in names
            assert "manifest.json" in names
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["payload_id"] == body["payload_id"]
            assert manifest["preset"] == "stealth_implant"
            assert manifest["run_command"] == "bash deploy.sh"

        # Advanced builder remains available
        adv = client.get("/payload")
        assert adv.status_code == 200

    def test_deploy_page_and_navigation_markup(self, client):
        res = client.get("/deploy")
        assert res.status_code == 200
        text = res.text
        assert "Deploy a Mission" in text
        assert "presetGrid" in text
        assert "Advanced configuration" in text
        assert 'href="/deploy"' in text
        # 5-item primary navigation
        for label in ("Overview", "Deploy", "Fleet", "Data", "Settings"):
            assert f">{label}<" in text or label in text
        assert "Payloads" not in text.split('class="sidebar-nav"')[1].split("</div>")[0]

        dash = client.get("/dashboard")
        assert dash.status_code == 200
        assert "homeEmptyState" in dash.text
        assert "Get started in 3 steps" in dash.text

        settings = client.get("/settings")
        assert settings.status_code == 200
        assert "settingsTabs" in settings.text
        for tab in ("Capture", "Transport", "Stealth", "Fleet", "Advanced"):
            assert tab in settings.text


import json  # noqa: E402
