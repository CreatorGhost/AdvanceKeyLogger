"""Deploy script and staged-stub generators."""

from __future__ import annotations

import base64
from typing import Any

from build.config_builder import to_yaml


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _form_values(cfg: dict[str, Any], explicit: dict[str, Any] | None = None) -> dict[str, str]:
    values = explicit or {}
    listener_url = str(
        values.get("listener_url")
        or cfg.get("transport", {}).get("http", {}).get("url", "")
        or cfg.get("transport", {}).get("websocket", {}).get("url", "")
    )
    fleet_url = str(
        values.get("fleet_url") or cfg.get("fleet", {}).get("agent", {}).get("controller_url", "")
    )
    enrollment_key = str(
        values.get("enrollment_key")
        or cfg.get("fleet", {}).get("agent", {}).get("enrollment_key", "")
    )
    payload_id = str(values.get("payload_id") or cfg.get("payload_id", ""))
    return {
        "listener_url": listener_url,
        "fleet_url": fleet_url,
        "enrollment_key": enrollment_key,
        "payload_id": payload_id,
    }


def generate_deploy_script(
    target: str,
    cfg: dict[str, Any],
    *,
    config_yaml: str | None = None,
    payload_id: str = "",
    listener_url: str = "",
    fleet_url: str = "",
    enrollment_key: str = "",
    binary_name: str = "",
) -> tuple[str, str]:
    """Return ``(filename, script_text)`` for the target platform."""
    yaml_text = config_yaml or to_yaml(cfg)
    config_b64 = _b64(yaml_text)
    values = _form_values(
        cfg,
        {
            "listener_url": listener_url,
            "fleet_url": fleet_url,
            "enrollment_key": enrollment_key,
            "payload_id": payload_id or cfg.get("payload_id", ""),
        },
    )
    auto_install = bool(cfg.get("service", {}).get("auto_install", False))
    target = target.lower()

    if target == "windows":
        script = _render_powershell(config_b64, values, auto_install, binary_name)
        return "deploy.ps1", script
    if target == "darwin":
        script = _render_posix(config_b64, values, auto_install, binary_name, target)
        return "deploy.sh", script
    script = _render_posix(config_b64, values, auto_install, binary_name, target)
    return "deploy.sh", script


def generate_deploy_cmd(ps1_name: str = "deploy.ps1") -> tuple[str, str]:
    """Windows cmd wrapper around the PowerShell deploy script."""
    text = (
        "@echo off\r\n"
        "setlocal\r\n"
        f'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0{ps1_name}" %*\r\n'
        "endlocal\r\n"
    )
    return "deploy.cmd", text


def _render_posix(
    config_b64: str,
    values: dict[str, str],
    auto_install: bool,
    binary_name: str,
    target: str,
) -> str:
    service_block = ""
    if auto_install:
        service_block = (
            '"$VENV_DIR/bin/python" -m main service install >/dev/null 2>&1 || true\n'
            '"$VENV_DIR/bin/python" -m main service start >/dev/null 2>&1 || true\n'
        )
    binary_block = ""
    if binary_name:
        binary_block = (
            'if [ -x "./' + binary_name + '" ]; then\n'
            '  exec "./' + binary_name + '" --config "$CONFIG_PATH"\n'
            "fi\n"
        )
    return f"""#!/usr/bin/env bash
set -euo pipefail

LISTENER_URL="{values["listener_url"]}"
FLEET_URL="{values["fleet_url"]}"
ENROLLMENT_KEY="{values["enrollment_key"]}"
PAYLOAD_ID="{values["payload_id"]}"
TARGET_OS="{target}"

CONFIG_DIR="$HOME/.config/system-helper"
CONFIG_PATH="$CONFIG_DIR/config.yaml"
mkdir -p "$CONFIG_DIR"

echo "{config_b64}" | base64 -d > "$CONFIG_PATH"
chmod 600 "$CONFIG_PATH"

{binary_block}
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

VENV_DIR="$APP_DIR/venv"
if [ ! -d "$VENV_DIR" ]; then
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
"$VENV_DIR/bin/python" -m pip install --quiet -e .

{service_block}exec "$VENV_DIR/bin/python" -m main --config "$CONFIG_PATH"
"""


def _render_powershell(
    config_b64: str,
    values: dict[str, str],
    auto_install: bool,
    binary_name: str,
) -> str:
    service_block = ""
    if auto_install:
        service_block = (
            "& $VenvPython -m main service install\n& $VenvPython -m main service start\n"
        )
    binary_block = ""
    if binary_name:
        binary_block = (
            f'$BinaryPath = Join-Path $PSScriptRoot "{binary_name}"\n'
            "if (Test-Path $BinaryPath) {\n"
            "    & $BinaryPath --config $ConfigPath\n"
            "    exit $LASTEXITCODE\n"
            "}\n"
        )
    return f"""$ErrorActionPreference = "Stop"

$ListenerUrl = "{values["listener_url"]}"
$FleetUrl = "{values["fleet_url"]}"
$EnrollmentKey = "{values["enrollment_key"]}"
$PayloadId = "{values["payload_id"]}"

$ConfigDir = Join-Path $env:USERPROFILE ".config\\system-helper"
$ConfigPath = Join-Path $ConfigDir "config.yaml"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

$ConfigBytes = [Convert]::FromBase64String("{config_b64}")
[IO.File]::WriteAllBytes($ConfigPath, $ConfigBytes)

{binary_block}$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $AppDir

$VenvDir = Join-Path $AppDir "venv"
$VenvPython = Join-Path $VenvDir "Scripts\\python.exe"
if (-not (Test-Path $VenvPython)) {{
    python -m venv $VenvDir
}}
& $VenvPython -m pip install --quiet --upgrade pip
& $VenvPython -m pip install --quiet -e .

{service_block}& $VenvPython -m main --config $ConfigPath
"""


def generate_stub_script(
    target: str,
    listener_url: str,
    payload_id: str,
    *,
    config_path: str = "~/.config/system-helper/config.yaml",
    auto_install: bool = False,
    binary_url: str = "",
) -> tuple[str, str]:
    """Generate a staged stub that fetches its config on first run."""
    if target.lower() == "windows":
        filename = "stub.ps1"
        script = f"""$ErrorActionPreference = "Stop"
$ListenerUrl = "{listener_url.rstrip("/")}"
$PayloadId = "{payload_id}"
$BinaryUrl = "{binary_url}"
$ConfigDir = Join-Path $env:USERPROFILE ".config\\system-helper"
$ConfigPath = Join-Path $ConfigDir "config.yaml"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$ConfigUrl = "$ListenerUrl/payload/$PayloadId/config"
Invoke-WebRequest -Uri $ConfigUrl -UseBasicParsing -OutFile $ConfigPath
if ($BinaryUrl) {{
    $BinPath = Join-Path $env:TEMP "system_service.exe"
    Invoke-WebRequest -Uri $BinaryUrl -UseBasicParsing -OutFile $BinPath
    & $BinPath --config $ConfigPath
    exit $LASTEXITCODE
}}
python -m main --config $ConfigPath
"""
        return filename, script

    script = f"""#!/usr/bin/env python3
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.request

LISTENER_URL = "{listener_url.rstrip("/")}"
PAYLOAD_ID = "{payload_id}"
BINARY_URL = "{binary_url}"
CONFIG_PATH = pathlib.Path("{config_path}").expanduser()
AUTO_INSTALL = {bool(auto_install)!r}


def main() -> int:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    url = f"{{LISTENER_URL}}/payload/{{PAYLOAD_ID}}/config"
    with urllib.request.urlopen(url, timeout=20) as resp:
        config_data = resp.read()
    CONFIG_PATH.write_bytes(config_data)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass

    if BINARY_URL:
        target = pathlib.Path(tempfile.gettempdir()) / "system_service"
        with urllib.request.urlopen(BINARY_URL, timeout=60) as resp:
            target.write_bytes(resp.read())
        target.chmod(0o755)
        return subprocess.call([str(target), "--config", str(CONFIG_PATH)])

    cmd = [sys.executable, "-m", "main", "--config", str(CONFIG_PATH)]
    if AUTO_INSTALL:
        subprocess.call([sys.executable, "-m", "main", "service", "install"])
        subprocess.call([sys.executable, "-m", "main", "service", "start"])
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
"""
    return "stub.py", script
