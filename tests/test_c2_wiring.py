"""Tests for stealth/C2 wiring and the C2 beacon loop."""

from __future__ import annotations

import http.server
import threading
import time

import pytest

from c2.beacon import C2Beacon
from c2.protocol import C2Message, MessageType
from config.settings import Settings
from transport import create_transport, list_transports


class TestDomainFrontingRegistration:
    def test_domain_fronting_is_registered(self):
        assert "domain_fronting" in list_transports()

    def test_create_transport_uses_c2_fallback(self):
        config = {
            "transport": {"method": "domain_fronting"},
            "c2": {
                "domain_fronting": {
                    "front_domain": "cdn.example.com",
                    "real_host": "c2.example.com",
                    "path": "/api/v1/analytics",
                }
            },
        }
        transport = create_transport(config)
        assert transport.__class__.__name__ == "DomainFrontedTransport"
        assert transport.get_status()["front_domain"] == "cdn.example.com"
        assert transport.get_status()["real_host"] == "c2.example.com"


class TestC2Beacon:
    def test_https_covert_beacon_interval(self):
        hits: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def do_POST(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            config = {
                "agent_id": "agent-c2",
                "c2": {
                    "enabled": True,
                    "method": "https_covert",
                    "interval_seconds": 0.05,
                    "jitter": 0.0,
                    "https_covert": {"endpoint": f"http://127.0.0.1:{port}/collect"},
                },
            }
            beacon = C2Beacon(config)
            assert beacon.get_status()["method"] == "https_covert"
            beacon.start()
            time.sleep(0.35)
            beacon.stop()
            assert len(hits) >= 2
            assert beacon.get_status()["beacons_sent"] >= 2
        finally:
            server.shutdown()
            server.server_close()

    def test_beacon_dispatches_commands(self):
        responses = []

        class FakeChannel:
            def __init__(self):
                self.beacons = 0
                self.commands = [
                    C2Message(
                        msg_type=MessageType.COMMAND,
                        agent_id="agent-1",
                        payload={
                            "command_id": "cmd-1",
                            "action": "ping",
                            "parameters": {},
                        },
                    ),
                    C2Message(
                        msg_type=MessageType.COMMAND,
                        agent_id="agent-1",
                        payload={
                            "command_id": "cmd-2",
                            "action": "does_not_exist",
                            "parameters": {},
                        },
                    ),
                ]

            def send_beacon(self):
                self.beacons += 1
                return True

            def poll_commands(self):
                cmds = list(self.commands)
                self.commands = []
                return cmds

            def send_response(self, command_id, result):
                responses.append((command_id, result))
                return True

        config = {
            "agent_id": "agent-1",
            "c2": {
                "enabled": True,
                "method": "dns",
                "interval_seconds": 60,
                "dns": {"domain": "c2.example.com"},
            },
        }
        beacon = C2Beacon(
            config,
            command_handlers={"ping": lambda params: {"pong": True, "timestamp": 1.0}},
        )
        fake = FakeChannel()
        beacon._channel = fake
        beacon.run_once()
        status = beacon.get_status()
        assert status["beacons_sent"] == 1
        assert status["commands_processed"] == 2
        assert responses[0][0] == "cmd-1"
        assert responses[0][1]["success"] is True
        assert responses[0][1]["result"]["pong"] is True
        assert responses[1][0] == "cmd-2"
        assert responses[1][1]["success"] is False
        assert "Unknown action" in responses[1][1]["error"]


class TestC2ConfigValidation:
    def test_invalid_c2_interval_rejected(self, tmp_path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("c2:\n  interval_seconds: 0\n")
        with pytest.raises(ValueError, match="c2.interval_seconds"):
            Settings(str(bad))

    def test_invalid_c2_jitter_rejected(self, tmp_path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("c2:\n  jitter: 2.0\n")
        with pytest.raises(ValueError, match="c2.jitter"):
            Settings(str(bad))
