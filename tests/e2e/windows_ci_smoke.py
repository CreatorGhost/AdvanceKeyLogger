"""Windows CI smoke: in-process operator + real FleetAgent over HTTP.

Covers register, get_status, shell, list_dir, file_upload, and self_destruct.
Run directly: python tests/e2e/windows_ci_smoke.py
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import requests
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(level=logging.WARNING)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_http(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            res = requests.get(url, timeout=2)
            if res.status_code < 500:
                return
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"operator did not start at {url}: {last_error}")


def _wait_agent(session: requests.Session, base_url: str, agent_id: str) -> dict[str, Any]:
    deadline = time.time() + 30.0
    while time.time() < deadline:
        res = session.get(f"{base_url}/api/dashboard/fleet/agents", timeout=10)
        if res.status_code == 200:
            for agent in res.json().get("agents", []):
                if agent.get("agent_id") == agent_id:
                    return agent
        time.sleep(0.5)
    raise RuntimeError(f"agent {agent_id} did not register")


def _send_command(
    session: requests.Session,
    base_url: str,
    agent_id: str,
    action: str,
    params: dict[str, Any],
    csrf: str,
    timeout: float = 45.0,
) -> dict[str, Any]:
    res = session.post(
        f"{base_url}/api/dashboard/fleet/agents/{agent_id}/command",
        json={"action": action, "parameters": params},
        headers={"X-CSRF-Token": csrf},
        timeout=15,
    )
    assert res.status_code == 200, res.text
    command_id = res.json().get("command_id") or res.json().get("id")
    deadline = time.time() + timeout
    while time.time() < deadline:
        history = session.get(
            f"{base_url}/api/dashboard/fleet/agents/{agent_id}/commands", timeout=10
        )
        assert history.status_code == 200, history.text
        for cmd in history.json().get("commands", []):
            if (cmd.get("command_id") == command_id or cmd.get("id") == command_id) and str(
                cmd.get("status", "")
            ).upper() in {"COMPLETED", "FAILED"}:
                return cmd
        time.sleep(0.5)
    raise RuntimeError(f"command {action} did not complete in {timeout}s")


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="akl-win-ci-"))
    data_dir = tmpdir / "data"
    data_dir.mkdir()
    upload_file = tmpdir / "upload.txt"
    upload_file.write_text("windows ci upload\n", encoding="utf-8")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    os.environ["APP_ENV"] = "test"
    os.environ["SVC_GENERAL__DATA_DIR"] = str(data_dir)
    os.environ["SVC_STORAGE__SQLITE_PATH"] = str(data_dir / "captures.db")
    os.environ["SVC_FLEET__DATABASE_PATH"] = str(data_dir / "fleet.db")
    os.environ["SVC_FLEET__ENABLED"] = "true"
    os.environ["SVC_FLEET__AUTH__JWT_SECRET"] = "windows-ci-jwt-secret-0123456789abcdef"
    os.environ["SVC_FLEET__AUTH__ALLOW_DEFAULT_SECRET"] = "false"

    from config.settings import Settings

    Settings.reset()
    settings = Settings()
    settings.set("fleet.enabled", True)
    settings.set("fleet.database_path", str(data_dir / "fleet.db"))
    settings.set("storage.sqlite_path", str(data_dir / "captures.db"))
    settings.set("general.data_dir", str(data_dir))
    settings.set("fleet.auth.jwt_secret", "windows-ci-jwt-secret-0123456789abcdef")

    from dashboard.app import create_app
    from dashboard.auth import configure_auth, hash_password

    configure_auth("admin", hash_password("windows-ci-pass"))
    app = create_app(secret_key="windows-ci-session-secret")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    _wait_http(f"{base_url}/api/health")

    session = requests.Session()
    login = session.post(
        f"{base_url}/auth/login",
        data={"username": "admin", "password": "windows-ci-pass"},
        allow_redirects=False,
        timeout=15,
    )
    assert login.status_code == 302, login.text
    csrf = session.cookies.get("csrf_token") or ""

    from fleet.agent import FleetAgent

    agent_id = "windows-ci-agent"
    agent_config: dict[str, Any] = {
        "agent_id": agent_id,
        "controller_url": f"{base_url}/api/v1/fleet",
        "hostname": socket.gethostname(),
        "platform": "windows",
        "version": "1.0.0",
        "cap_file_upload": True,
        "cap_file_download": True,
        "cap_shell": True,
        "heartbeat_interval": 1.5,
        "global_config": {
            "general": {"data_dir": str(data_dir), "log_file": str(data_dir / "agent.log")},
            "self_destruct": {"remove_service": False, "remove_program": False},
        },
    }
    agent = FleetAgent(agent_config)
    agent_loop = asyncio.new_event_loop()
    agent_thread = threading.Thread(target=agent_loop.run_forever, daemon=True)
    agent_thread.start()
    asyncio.run_coroutine_threadsafe(agent.start(), agent_loop).result(timeout=30)

    try:
        registered = _wait_agent(session, base_url, agent_id)
        assert registered.get("status") in {"ONLINE", "online"}, registered

        status = _send_command(session, base_url, agent_id, "get_status", {}, csrf)
        assert status["status"] == "COMPLETED", status
        assert status["result"]["agent_id"] == agent_id

        shell = _send_command(session, base_url, agent_id, "shell", {"command": "echo hi"}, csrf)
        assert shell["status"] == "COMPLETED", shell
        assert "hi" in str(shell["result"].get("stdout", "")), shell

        listing = _send_command(
            session, base_url, agent_id, "list_dir", {"path": str(tmpdir)}, csrf
        )
        assert listing["status"] == "COMPLETED", listing
        assert any(e.get("name") == "upload.txt" for e in listing["result"].get("entries", []))

        upload = _send_command(
            session, base_url, agent_id, "file_upload", {"path": str(upload_file)}, csrf
        )
        assert upload["status"] == "COMPLETED", upload
        decoded = base64.b64decode(upload["result"]["content_b64"]).decode("utf-8")
        assert "windows ci upload" in decoded

        destruct = _send_command(
            session, base_url, agent_id, "self_destruct", {"secure_wipe": False}, csrf
        )
        assert destruct["status"] == "COMPLETED", destruct
        assert destruct["result"].get("status") == "self_destructed", destruct
        print("WINDOWS CI E2E PASS: register/get_status/shell/list_dir/file_upload/self_destruct")
        return 0
    finally:
        agent.request_shutdown()
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(agent.stop(), agent_loop).result(timeout=10)
        agent_loop.call_soon_threadsafe(agent_loop.stop)
        server.should_exit = True
        server_thread.join(timeout=10)
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
