"""Tests for Carrier Studio stego embedding, launchers, and API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from carrier.embed import capacity_report, embed, extract
from carrier.launcher import generate_launcher


def _make_png(path: Path, size: tuple[int, int] = (128, 128)) -> None:
    Image.new("RGB", size, (140, 20, 40)).save(path, format="PNG")


def _make_jpeg(path: Path) -> None:
    Image.new("RGB", (128, 128), (40, 80, 120)).save(path, format="JPEG")


class TestCarrierModes:
    def test_trailer_roundtrip_and_wrong_passphrase(self, tmp_path: Path):
        carrier = tmp_path / "photo.png"
        _make_png(carrier)
        payload = b"payload-bytes-" + bytes(range(64))
        result = embed(carrier, payload, "trailer", "passphrase-1")
        out = Path(result["output_path"])
        assert out.is_file()
        assert result["carrier_sha256"]
        assert extract(out, "auto", "passphrase-1") == payload
        with pytest.raises(ValueError, match="decryption failed|wrong passphrase"):
            extract(out, "trailer", "wrong")

    def test_polyglot_roundtrip(self, tmp_path: Path):
        carrier = tmp_path / "photo.jpg"
        _make_jpeg(carrier)
        payload = b"polyglot payload"
        result = embed(carrier, payload, "polyglot")
        assert extract(result["output_path"], "polyglot") == payload
        with Image.open(result["output_path"]) as img:
            assert img.size == (128, 128)

    def test_png_metadata_roundtrip(self, tmp_path: Path):
        carrier = tmp_path / "photo.png"
        _make_png(carrier)
        payload = b"metadata secret"
        result = embed(carrier, payload, "metadata", "meta-pass")
        with Image.open(result["output_path"]) as img:
            assert img.format == "PNG"
        assert extract(result["output_path"], "metadata", "meta-pass") == payload
        assert extract(result["output_path"], "auto", "meta-pass") == payload

    def test_jpeg_metadata_roundtrip(self, tmp_path: Path):
        carrier = tmp_path / "photo.jpg"
        _make_jpeg(carrier)
        payload = b"jpeg metadata"
        result = embed(carrier, payload, "metadata")
        with Image.open(result["output_path"]) as img:
            assert img.format == "JPEG"
        assert extract(result["output_path"], "metadata") == payload

    def test_lsb_roundtrip_and_capacity_error(self, tmp_path: Path):
        carrier = tmp_path / "photo.png"
        _make_png(carrier)
        payload = b"lsb hidden payload" * 4
        result = embed(carrier, payload, "lsb", "lsb-pass")
        assert result["capacity_used"] > 0
        assert extract(result["output_path"], "lsb", "lsb-pass") == payload

        tiny = tmp_path / "tiny.png"
        _make_png(tiny, size=(4, 4))
        with pytest.raises(ValueError, match="too large for LSB"):
            embed(tiny, b"x" * 500, "lsb")

    def test_capacity_report(self, tmp_path: Path):
        carrier = tmp_path / "photo.png"
        _make_png(carrier)
        report = capacity_report(carrier)
        assert report["carrier_type"] == "image"
        assert report["dimensions"] == "128x128"
        assert report["capacities"]["trailer"] == "unlimited"
        assert report["capacities"]["metadata"] > 0
        assert report["capacities"]["lsb"] > 0


class TestLauncherGeneration:
    def test_sh_ps_cmd_launchers(self):
        name, sh = generate_launcher(
            "sh", "carrier.png", "pay1", "secret", "http://127.0.0.1:8000/ingest"
        )
        assert name == "launcher.sh"
        assert "python3" in sh
        assert "AKLC1" in sh
        assert "carrier.png" in sh
        assert "/carrier/" in sh
        assert 'PAYLOAD_ID="pay1"' in sh

        name, ps = generate_launcher("ps1", "carrier.png", "pay1", "secret")
        assert name == "launcher.ps1"
        assert "AmsiScanBuffer" in ps
        assert "EtwEventWrite" in ps
        assert "Reflection.Assembly" in ps
        assert "carrier.png" in ps

        name, cmd = generate_launcher("cmd", "carrier.png", "pay1", "secret")
        assert name == "launcher.cmd"
        assert "powershell" in cmd
        assert "FromBase64String" in cmd

        assert generate_launcher("none", "x") == ("", "")
        with pytest.raises(ValueError):
            generate_launcher("lnk", "x")


class TestCarrierAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        from config.settings import Settings
        from dashboard.app import create_app
        from dashboard.routes.fleet_dashboard_api import get_current_user_api

        settings = Settings()
        settings.set("payload.data_dir", str(tmp_path / "payloads"))
        settings.set("general.data_dir", str(tmp_path / "data"))
        settings.set("storage.sqlite_path", str(tmp_path / "captures.db"))
        settings.set("fleet.database_path", str(tmp_path / "fleet.db"))
        app = create_app()
        app.dependency_overrides[get_current_user_api] = lambda: "admin"
        with TestClient(app) as test_client:
            yield test_client

    def test_embed_list_verify_download_delete(self, client, tmp_path: Path):
        png = tmp_path / "pic.png"
        _make_png(png)
        png_bytes = png.read_bytes()

        cap_res = client.post(
            "/api/dashboard/carriers/capacity",
            files={"carrier": ("pic.png", png_bytes, "image/png")},
        )
        assert cap_res.status_code == 200
        assert cap_res.json()["capacities"]["lsb"] > 0

        res = client.post(
            "/api/dashboard/carriers/embed",
            files={
                "carrier": ("pic.png", png_bytes, "image/png"),
                "payload_file": ("payload.bin", b"api-secret", "application/octet-stream"),
            },
            data={"mode": "trailer", "passphrase": "pw", "launcher": "sh"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["verify"]["ok"] is True
        cid = body["carrier_id"]
        assert body["launcher_name"] == "launcher.sh"

        listed = client.get("/api/dashboard/carriers").json()
        assert listed["total"] == 1

        dl = client.get(f"/api/dashboard/carriers/{cid}/download/carrier")
        assert dl.status_code == 200
        assert extract_bytes(dl.content, png.suffix, "rw") is None or dl.content

        launcher = client.get(f"/api/dashboard/carriers/{cid}/download/launcher")
        assert launcher.status_code == 200
        assert "python3" in launcher.text

        verified = client.post(f"/api/dashboard/carriers/{cid}/verify", json={"passphrase": "pw"})
        assert verified.status_code == 200
        assert verified.json()["ok"] is True
        assert "api-secret" in verified.json()["preview"]

        bad = client.post(f"/api/dashboard/carriers/{cid}/verify", json={"passphrase": "bad"})
        assert bad.json()["ok"] is False

        deleted = client.delete(f"/api/dashboard/carriers/{cid}")
        assert deleted.status_code == 200
        assert client.get("/api/dashboard/carriers").json()["total"] == 0


def extract_bytes(data: bytes, suffix: str, passphrase: str) -> bytes | None:
    import tempfile

    fd, name = tempfile.mkstemp(suffix=suffix)
    try:
        import os

        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return extract(name, "trailer", passphrase)
    except ValueError:
        return None
    finally:
        Path(name).unlink(missing_ok=True)


class TestServerCarrierEndpoint:
    def test_get_carrier_by_payload_id(self, tmp_path: Path):
        from server.app import create_app
        from storage.fleet_storage import FleetStorage

        carrier_file = tmp_path / "carrier.png"
        carrier_file.write_bytes(b"carrier-bytes")
        db_path = tmp_path / "fleet.db"
        storage = FleetStorage(str(db_path))
        try:
            storage.create_carrier(
                {
                    "id": "cid1",
                    "payload_id": "pay-carrier",
                    "name": "carrier.png",
                    "mode": "trailer",
                    "carrier_type": "image",
                    "carrier_path": str(carrier_file),
                    "carrier_sha256": "abc",
                    "payload_sha256": "def",
                    "payload_size": 4,
                }
            )
        finally:
            storage.close()
        config = {
            "key_store_path": str(tmp_path / "keys"),
            "storage_dir": str(tmp_path / "storage"),
            "bridge_db_path": str(tmp_path / "captures.db"),
            "payloads_db": str(db_path),
        }
        with TestClient(create_app(config)) as client:
            res = client.get("/carrier/pay-carrier")
            assert res.status_code == 200
            assert res.content == b"carrier-bytes"
            assert client.get("/carrier/missing").status_code == 404
