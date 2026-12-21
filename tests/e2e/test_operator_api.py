"""E2E operator API coverage using TestClient (no Docker/VM required)."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from config.settings import Settings


class FakeListenerManager:
    def __init__(self, public_key: str = "", captures_db: str = "") -> None:
        self.running = False
        self.public_key_value = public_key
        self.captures_db = captures_db

    def status(self) -> dict:
        return {
            "running": self.running,
            "public_key": self.public_key_value,
            "host": "127.0.0.1",
            "port": 8000,
            "public_listener_url": "http://127.0.0.1:8000/ingest",
            "public_dashboard_url": "http://testserver/api/v1/fleet",
            "captures_db": self.captures_db,
        }

    def generate_keys(self) -> str:
        if not self.public_key_value:
            self.public_key_value = base64.b64encode(b"k" * 32).decode()
        return self.public_key_value

    def start(self) -> dict:
        self.running = True
        return self.status()

    def stop(self) -> dict:
        self.running = False
        return self.status()


@pytest.fixture
def operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    Settings.reset()
    settings = Settings()
    settings.set("payload.data_dir", str(tmp_path / "payloads"))
    settings.set("general.data_dir", str(tmp_path / "data"))
    settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
    settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
    settings.set("fleet.enabled", True)
    settings.set("fleet.auth.jwt_secret", "test-secret-key-32chars-minimum-0000")
    settings.set("fleet.enrollment.required", True)
    settings.set("listener.key_store_path", str(tmp_path / "keys"))
    settings.set("listener.storage_dir", str(tmp_path / "server_data"))
    settings.set("listener.captures_db", str(tmp_path / "captures.db"))
    monkeypatch.setenv("AKL_CONFIG_DIR", str(tmp_path / "config"))

    from dashboard.app import create_app
    from dashboard.routes.fleet_dashboard_api import get_current_user_api

    app = create_app(secret_key="test-secret")
    app.dependency_overrides[get_current_user_api] = lambda: "admin"
    app.state.listener_manager = FakeListenerManager(captures_db=str(tmp_path / "captures.db"))
    with TestClient(app) as client:
        yield client, tmp_path
    Settings.reset()


def _png_bytes(
    size: tuple[int, int] = (128, 128), color: tuple[int, int, int] = (140, 20, 40)
) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpg_bytes(size: tuple[int, int] = (128, 128)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (40, 80, 120)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_presets_endpoint(operator):
    client, _ = operator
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


@pytest.mark.parametrize(
    ("target_os", "expected_artifact", "expected_run"),
    [
        ("linux", "deploy.sh", "bash deploy.sh"),
        (
            "windows",
            "deploy.ps1",
            "powershell -NoProfile -ExecutionPolicy Bypass -File deploy.ps1",
        ),
    ],
)
def test_oneclick_deploy_linux_and_windows_bundle(
    operator, target_os: str, expected_artifact: str, expected_run: str
):
    client, _ = operator
    res = client.post(
        "/api/dashboard/deploy/oneclick",
        json={
            "preset": "stealth_implant",
            "name": f"mission-{target_os}",
            "target_os": target_os,
            "campaign": "e2e",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["payload_id"]
    assert body["listener"]["key_generated"] is True
    assert body["listener"]["started"] is True
    assert body["run_command"] == expected_run
    assert body["bundle_url"].endswith(f"/{body['payload_id']}/download/bundle")

    bundle = client.get(body["bundle_url"])
    assert bundle.status_code == 200
    assert bundle.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as zf:
        names = set(zf.namelist())
        assert {"config.yaml", expected_artifact, "manifest.json"} <= names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["payload_id"] == body["payload_id"]
        assert manifest["target_os"] == target_os
        assert manifest["preset"] == "stealth_implant"
        assert manifest["run_command"] == expected_run


@pytest.mark.parametrize(
    ("mode", "filename", "content_type", "payload", "passphrase"),
    [
        ("trailer", "photo.png", "image/png", b"trailer-payload", "pass-1"),
        ("metadata", "photo.jpg", "image/jpeg", b"metadata-payload", "pass-2"),
        ("lsb", "photo.png", "image/png", b"lsb-hidden-payload", "pass-3"),
        ("polyglot", "photo.jpg", "image/jpeg", b"polyglot-payload", "pass-4"),
    ],
)
def test_carrier_modes_roundtrip_via_api(
    operator,
    mode: str,
    filename: str,
    content_type: str,
    payload: bytes,
    passphrase: str,
):
    client, _ = operator
    carrier = _png_bytes() if filename.endswith(".png") else _jpg_bytes()
    res = client.post(
        "/api/dashboard/carriers/embed",
        files={
            "carrier": (filename, carrier, content_type),
            "payload_file": ("payload.bin", payload, "application/octet-stream"),
        },
        data={"mode": mode, "passphrase": passphrase, "launcher": "ps1"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["verify"]["ok"] is True
    assert body["launcher_name"] == "launcher.ps1"
    carrier_id = body["carrier_id"]

    verified = client.post(
        f"/api/dashboard/carriers/{carrier_id}/verify",
        json={"passphrase": passphrase},
    )
    assert verified.status_code == 200
    assert verified.json()["ok"] is True
    assert payload.decode("utf-8", errors="replace") in verified.json()["preview"]

    downloaded = client.get(f"/api/dashboard/carriers/{carrier_id}/download/carrier")
    assert downloaded.status_code == 200
    assert downloaded.content

    bad = client.post(
        f"/api/dashboard/carriers/{carrier_id}/verify",
        json={"passphrase": "wrong-passphrase"},
    )
    assert bad.json()["ok"] is False
    client.delete(f"/api/dashboard/carriers/{carrier_id}")


def test_settings_put_and_profiles_crud(operator):
    client, tmp_path = operator
    res = client.put(
        "/api/dashboard/config",
        json={
            "patch": {
                "capture": {"keyboard": {"enabled": True}},
                "adaptive": {"enabled": True},
                "bogus": {"x": 1},
            }
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] is True
    assert "capture.keyboard.enabled" in body["accepted"]
    assert "adaptive.enabled" in body["accepted"]
    assert "bogus.x" in body["rejected"]
    assert Settings().get("capture.keyboard.enabled") is True

    created = client.post(
        "/api/dashboard/profiles",
        json={
            "name": "e2e_profile",
            "description": "E2E profile",
            "overrides": {
                "capture": {"screenshot": {"enabled": False}},
                "adaptive": {"base_interval": 5.0},
            },
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["profile"]["name"] == "e2e_profile"
    assert (tmp_path / "config" / "profiles" / "e2e_profile.yaml").is_file()

    listed = client.get("/api/dashboard/profiles")
    assert listed.status_code == 200
    assert any(p["name"] == "e2e_profile" for p in listed.json()["profiles"])

    updated = client.put(
        "/api/dashboard/profiles/e2e_profile",
        json={"description": "Updated", "overrides": {"capture": {"audio": {"enabled": False}}}},
    )
    assert updated.status_code == 200
    assert updated.json()["profile"]["description"] == "Updated"

    detail = client.get("/api/dashboard/profiles/e2e_profile")
    assert detail.status_code == 200
    assert detail.json()["profile"]["overrides"]["capture"]["audio"]["enabled"] is False

    deleted = client.delete("/api/dashboard/profiles/e2e_profile")
    assert deleted.status_code == 200
    assert client.get("/api/dashboard/profiles/e2e_profile").status_code == 404


def test_covert_collect_and_dashboard_beacon_list(operator):
    client, tmp_path = operator
    from c2.protocol import C2Message, C2Protocol, MessageType
    from server.app import create_app as create_server_app

    key_hex = "44" * 32
    server_config = {
        "key_store_path": str(tmp_path / "server_keys"),
        "storage_dir": str(tmp_path / "server_storage"),
        "bridge_db_path": str(tmp_path / "captures.db"),
        "c2_db_path": str(tmp_path / "captures.db"),
        "payloads_db": str(tmp_path / "fleet.db"),
        "c2_shared_key": key_hex,
    }
    protocol = C2Protocol(shared_key=bytes.fromhex(key_hex))
    beacon = protocol.encode(
        C2Message(msg_type=MessageType.BEACON, agent_id="agent-covert")
    ).decode("ascii")
    with TestClient(create_server_app(server_config)) as server_client:
        res = server_client.get("/collect", headers={"X-Request-ID": beacon})
        assert res.status_code == 200

    listed = client.get("/api/dashboard/c2/beacons")
    assert listed.status_code == 200
    beacons = listed.json()["beacons"]
    assert beacons
    assert beacons[0]["agent_id"] == "agent-covert"
    assert beacons[0]["channel"] == "https_covert"


def test_alerts_list_and_mark_read(operator):
    client, _ = operator
    from dashboard.alerts import AlertBuffer

    buffer = AlertBuffer()
    alert = buffer.add("test_event", "E2E alert", agent_id="agent-1")
    client.app.state.alert_buffer = buffer

    listed = client.get("/api/dashboard/alerts")
    assert listed.status_code == 200
    body = listed.json()
    assert body["unread"] == 1
    assert any(a["id"] == alert["id"] for a in body["alerts"])

    read = client.post("/api/dashboard/alerts/read", json={"ids": [alert["id"]]})
    assert read.status_code == 200
    assert read.json()["read"] == 1
    assert read.json()["unread"] == 0
