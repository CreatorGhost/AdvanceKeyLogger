"""Linux victim E2E test (Docker marker).

Requires a running operator stack + Docker image; enable with:
  AKL_RUN_DOCKER_E2E=1 AKL_E2E_ADMIN_PASS=... pytest -q -m docker tests/e2e/test_linux_agent_e2e.py
Optional: AKL_E2E_DASHBOARD_URL (default http://127.0.0.1:18080),
AKL_E2E_LISTENER_URL, AKL_E2E_FLEET_URL, AKL_E2E_AGENT_IMAGE.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
import requests
import yaml

pytestmark = pytest.mark.docker


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _container_url(url: str) -> str:
    return url.replace("http://127.0.0.1", "http://host.docker.internal").replace(
        "http://localhost", "http://host.docker.internal"
    )


def _login(base_url: str, password: str) -> requests.Session:
    session = requests.Session()
    res = session.post(
        f"{base_url}/auth/login",
        data={"username": "admin", "password": password},
        allow_redirects=False,
        timeout=15,
    )
    assert res.status_code == 302, res.text
    return session


def _headers(session: requests.Session) -> dict[str, str]:
    return {"X-CSRF-Token": session.cookies.get("csrf_token") or ""}


def _wait_for_agent(session: requests.Session, base_url: str, timeout: float = 45.0) -> dict:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            res = session.get(f"{base_url}/api/dashboard/fleet/agents", timeout=10)
            if res.status_code == 200:
                agents = res.json().get("agents", [])
                if agents:
                    return agents[-1]
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        time.sleep(1.0)
    pytest.fail(f"agent did not register within {timeout}s: {last_error}")


def _run_command(
    session: requests.Session,
    base_url: str,
    agent_id: str,
    action: str,
    params: dict,
    timeout: float = 45.0,
) -> dict:
    res = session.post(
        f"{base_url}/api/dashboard/fleet/agents/{agent_id}/command",
        json={"action": action, "parameters": params},
        headers=_headers(session),
        timeout=15,
    )
    assert res.status_code == 200, res.text
    command_id = res.json().get("command_id") or res.json().get("id")
    deadline = time.time() + timeout
    while time.time() < deadline:
        history = session.get(
            f"{base_url}/api/dashboard/fleet/agents/{agent_id}/commands", timeout=10
        )
        assert history.status_code == 200
        for cmd in history.json().get("commands", []):
            if (cmd.get("command_id") == command_id or cmd.get("id") == command_id) and str(
                cmd.get("status", "")
            ).upper() in {"COMPLETED", "FAILED"}:
                return cmd
        time.sleep(0.75)
    pytest.fail(f"command {action} did not complete within {timeout}s")


def test_linux_agent_e2e_operator_flow():
    if _env("AKL_RUN_DOCKER_E2E") != "1":
        pytest.skip("set AKL_RUN_DOCKER_E2E=1 to run the Docker Linux agent E2E")
    if not shutil.which("docker"):
        pytest.skip("docker CLI not available")
    admin_pass = _env("AKL_E2E_ADMIN_PASS")
    if not admin_pass:
        pytest.skip("set AKL_E2E_ADMIN_PASS for the operator dashboard")

    base_url = _env("AKL_E2E_DASHBOARD_URL", "http://127.0.0.1:18080").rstrip("/")
    listener_url = _env("AKL_E2E_LISTENER_URL", f"{base_url}/ingest")
    fleet_url = _env("AKL_E2E_FLEET_URL", f"{base_url}/api/v1/fleet")
    image = _env("AKL_E2E_AGENT_IMAGE", "advancekeylogger-agent:test")
    container_name = f"akl-victim-e2e-{int(time.time())}"

    session = _login(base_url, admin_pass)
    deploy = session.post(
        f"{base_url}/api/dashboard/deploy/oneclick",
        json={
            "preset": "full_monitor",
            "target_os": "linux",
            "name": "docker-linux-e2e",
            "campaign": "docker-e2e",
        },
        headers=_headers(session),
        timeout=30,
    )
    assert deploy.status_code == 200, deploy.text
    body = deploy.json()
    cfg = yaml.safe_load(body["config_yaml"])
    cfg.setdefault("transport", {}).setdefault("http", {})["url"] = _container_url(listener_url)
    cfg.setdefault("general", {})["report_interval"] = 2
    cfg.setdefault("fleet", {}).setdefault("agent", {})["controller_url"] = _container_url(
        fleet_url
    )
    cfg["fleet"]["agent"]["agent_id"] = "docker-linux-e2e"

    tmpdir = Path(tempfile.mkdtemp(prefix="akl-e2e-"))
    (tmpdir / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    (tmpdir / "upload.txt").write_text("the quick brown fox\n", encoding="utf-8")
    startup = (
        "Xvfb :99 -screen 0 1024x768x24 >/dev/null 2>&1 & sleep 1; "
        "export DISPLAY=:99; exec python main.py -c /e2e/config.yaml --no-persist"
    )
    subprocess.run(["docker", "rm", "-f", container_name], check=False, capture_output=True)
    subprocess.Popen(
        [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--add-host=host.docker.internal:host-gateway",
            "-v",
            f"{tmpdir}:/e2e",
            image,
            "sh",
            "-c",
            startup,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        agent = _wait_for_agent(session, base_url)
        agent_id = agent.get("agent_id") or agent.get("id")
        assert agent_id

        subprocess.run(
            [
                "docker",
                "exec",
                container_name,
                "sh",
                "-c",
                "DISPLAY=:99 xdotool type 'akl-e2e-typed-text'",
            ],
            check=False,
            capture_output=True,
        )
        deadline = time.time() + 30
        captured = False
        while time.time() < deadline:
            res = session.get(
                f"{base_url}/api/captures",
                params={"agent_id": agent_id, "limit": 20},
                timeout=10,
            )
            if res.status_code == 200 and res.json().get("items"):
                captured = True
                break
            time.sleep(1.0)
        assert captured, "no captures arrived from the Linux container agent"

        status = _run_command(session, base_url, agent_id, "get_status", {})
        assert status.get("status") == "COMPLETED", status

        shell = _run_command(session, base_url, agent_id, "shell", {"command": "echo hi"})
        shell_result = shell.get("result") or {}
        assert "hi" in str(shell_result.get("stdout", "")), shell

        listing = _run_command(session, base_url, agent_id, "list_dir", {"path": "/e2e"})
        entries = (listing.get("result") or {}).get("entries", [])
        assert any(e.get("name") == "config.yaml" for e in entries), listing

        upload = _run_command(
            session, base_url, agent_id, "file_upload", {"path": "/e2e/upload.txt"}
        )
        upload_result = upload.get("result") or {}
        decoded = base64.b64decode(upload_result.get("content_b64", "")).decode("utf-8")
        assert "the quick brown fox" in decoded, upload

        harvest = _run_command(session, base_url, agent_id, "harvest", {})
        assert harvest.get("status") == "COMPLETED", harvest
    finally:
        subprocess.run(["docker", "rm", "-f", container_name], check=False, capture_output=True)
        shutil.rmtree(tmpdir, ignore_errors=True)
