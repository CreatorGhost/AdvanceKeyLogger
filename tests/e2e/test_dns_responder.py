"""DNSResponder loopback integration test for the covert C2 channel."""

from __future__ import annotations

import socket
import time
from pathlib import Path

from c2.protocol import C2Protocol, MessageType
from server.covert import C2Store, DNSResponder


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_dns_responder_loopback_beacon_and_command(tmp_path: Path, monkeypatch):
    import c2.dns_tunnel as dns_tunnel

    db_path = str(tmp_path / "captures.db")
    key_hex = "55" * 32
    port = _free_udp_port()
    responder = DNSResponder(
        db_path=db_path,
        domain="c2.e2e.local",
        host="127.0.0.1",
        port=port,
        shared_key=bytes.fromhex(key_hex),
    )
    responder.start()
    try:
        monkeypatch.setattr(dns_tunnel, "_DNS_PORT", port)
        tunnel = dns_tunnel.DNSTunnel(
            {
                "domain": "c2.e2e.local",
                "nameserver": "127.0.0.1",
                "shared_key": key_hex,
                "agent_id": "agent-dns-e2e",
            }
        )
        assert tunnel.send_beacon() is True

        store = C2Store(db_path)
        deadline = time.time() + 2.0
        beacons = []
        while time.time() < deadline:
            beacons = store.list_beacons()
            if beacons:
                break
            time.sleep(0.05)
        assert beacons
        assert beacons[0]["agent_id"] == "agent-dns-e2e"
        assert beacons[0]["channel"] == "dns"

        store.enqueue_command("agent-dns-e2e", "ping", {"ok": True})
        commands = tunnel.poll_commands()
        assert commands
        assert commands[0].msg_type == MessageType.COMMAND
        assert commands[0].payload["action"] == "ping"
        assert commands[0].payload["parameters"] == {"ok": True}
    finally:
        responder.stop()

    # Shared key round-trip sanity check
    protocol = C2Protocol(shared_key=bytes.fromhex(key_hex))
    assert protocol.decode(protocol.encode(commands[0])) is not None
