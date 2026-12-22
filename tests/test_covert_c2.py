"""Tests for the C2 HTTPS-covert endpoint and DNS responder."""

from __future__ import annotations

import socket
import time
from pathlib import Path

from fastapi.testclient import TestClient

from c2.protocol import C2Message, C2Protocol, MessageType
from server.app import create_app
from server.covert import C2Store, DNSResponder


def _server_config(tmp_path: Path, shared_key: str = "") -> dict:
    return {
        "key_store_path": str(tmp_path / "keys"),
        "storage_dir": str(tmp_path / "storage"),
        "bridge_db_path": str(tmp_path / "captures.db"),
        "c2_db_path": str(tmp_path / "captures.db"),
        "payloads_db": str(tmp_path / "fleet.db"),
        "c2_shared_key": shared_key,
    }


class TestHTTPSConvertEndpoint:
    def test_collect_stores_beacon_and_returns_commands(self, tmp_path: Path):
        key_hex = "11" * 32
        config = _server_config(tmp_path, key_hex)
        store = C2Store(config["c2_db_path"])
        store.enqueue_command("agent-https", "ping", {"n": 1})
        protocol = C2Protocol(shared_key=bytes.fromhex(key_hex))
        beacon = protocol.encode(
            C2Message(msg_type=MessageType.BEACON, agent_id="agent-https")
        ).decode("ascii")

        with TestClient(create_app(config)) as client:
            res = client.get("/collect", headers={"X-Request-ID": beacon})
            assert res.status_code == 200
            found = None
            for name in (
                "X-Request-ID",
                "X-Correlation-ID",
                "X-Trace-Id",
                "ETag",
                "X-Amzn-Trace-Id",
                "X-Cloud-Trace-Context",
            ):
                if res.headers.get(name):
                    found = protocol.decode(res.headers[name].encode("ascii"))
                    if found and found.msg_type == MessageType.COMMAND:
                        break
            assert found is not None
            assert found.msg_type == MessageType.COMMAND
            assert found.payload["action"] == "ping"
            assert found.payload["parameters"] == {"n": 1}

        beacons = store.list_beacons()
        assert beacons
        assert beacons[0]["agent_id"] == "agent-https"
        assert beacons[0]["channel"] == "https_covert"

    def test_collect_accepts_cookie_and_body_formats(self, tmp_path: Path):
        key_hex = "22" * 32
        config = _server_config(tmp_path, key_hex)
        store = C2Store(config["c2_db_path"])
        protocol = C2Protocol(shared_key=bytes.fromhex(key_hex))
        token = protocol.encode(
            C2Message(msg_type=MessageType.BEACON, agent_id="agent-cookie")
        ).decode("ascii")
        token2 = protocol.encode(
            C2Message(msg_type=MessageType.BEACON, agent_id="agent-body")
        ).decode("ascii")
        with TestClient(create_app(config)) as client:
            assert client.get("/collect", headers={"Cookie": f"_ga={token}"}).status_code == 200
            assert client.post("/collect", json={"session_id": token2}).status_code == 200
        agents = {b["agent_id"] for b in store.list_beacons()}
        assert {"agent-cookie", "agent-body"} <= agents


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class TestDNSResponder:
    def test_loopback_beacon_and_command_roundtrip(self, tmp_path: Path, monkeypatch):
        import c2.dns_tunnel as dns_tunnel

        db_path = str(tmp_path / "captures.db")
        key = bytes.fromhex("33" * 32)
        port = _free_udp_port()
        responder = DNSResponder(
            db_path=db_path,
            domain="c2.local",
            host="127.0.0.1",
            port=port,
            shared_key=key,
        )
        responder.start()
        try:
            monkeypatch.setattr(dns_tunnel, "_DNS_PORT", port)
            tunnel = dns_tunnel.DNSTunnel(
                {
                    "domain": "c2.local",
                    "nameserver": "127.0.0.1",
                    "shared_key": "33" * 32,
                    "agent_id": "agent-dns",
                }
            )
            assert tunnel.send_beacon() is True
            deadline = time.time() + 2
            store = C2Store(db_path)
            beacons = []
            while time.time() < deadline:
                beacons = store.list_beacons()
                if beacons:
                    break
                time.sleep(0.05)
            assert beacons
            assert beacons[0]["agent_id"] == "agent-dns"
            assert beacons[0]["channel"] == "dns"

            store.enqueue_command("agent-dns", "ping", {"ok": True})
            commands = tunnel.poll_commands()
            assert commands
            assert commands[0].msg_type == MessageType.COMMAND
            assert commands[0].payload["action"] == "ping"
            assert commands[0].payload["parameters"] == {"ok": True}
        finally:
            responder.stop()
