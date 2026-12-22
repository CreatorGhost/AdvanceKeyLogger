"""One-click mission presets + deploy orchestration API."""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import os
import time
import urllib.request
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from build.presets import MISSION_PRESETS, get_preset, public_preset
from dashboard.routes.fleet_dashboard_api import get_current_user_api
from dashboard.routes.payload_api import (
    _build_sync_artifacts,
    _payloads_dir,
    _write_artifact_record,
    ensure_bundle_zip,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["deploy_dashboard"])

HEALTH_TIMEOUT = 5.0
_SYNC_ARTIFACTS = ["config", "script", "stub", "launcher", "clickfix", "iso"]


class OneClickRequest(BaseModel):
    preset: str
    name: str = ""
    target_os: str = "linux"
    campaign: str = ""
    artifacts: list[str] | None = None


def _storage(request: Request):
    storage = getattr(request.app.state, "fleet_storage", None)
    if storage is None:
        storage = getattr(request.app.state, "payload_storage", None)
    if storage is None:
        raise HTTPException(503, "Payload storage unavailable")
    return storage


async def _call_manager(manager: Any, method: str, *args: Any) -> Any:
    if manager is None:
        return None
    value = getattr(manager, method, None)
    if value is None:
        return None
    if not callable(value):
        return value
    if inspect.iscoroutinefunction(value):
        return await value(*args)
    return await asyncio.to_thread(value, *args)


def _wait_health(port: int, timeout: float) -> bool:
    deadline = time.time() + max(0.0, timeout)
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _public_urls(request: Request, status: dict[str, Any]) -> tuple[str, str]:
    host = str(status.get("host") or "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        host = "localhost"
    port = int(status.get("port") or 8000)
    base_url = str(request.base_url).rstrip("/")
    listener = (
        os.environ.get("PUBLIC_LISTENER_URL")
        or status.get("public_listener_url")
        or f"http://{host}:{port}/ingest"
    )
    dashboard = (
        os.environ.get("PUBLIC_DASHBOARD_URL")
        or status.get("public_dashboard_url")
        or f"{base_url}/api/v1/fleet"
    )
    return str(listener), str(dashboard)


def _run_command_for(target: str, built: list[dict[str, Any]]) -> str:
    preferred_kinds = ["script", "launcher", "stub", "clickfix", "iso"]
    chosen = None
    for kind in preferred_kinds:
        chosen = next((a for a in built if a.get("kind") == kind), None)
        if chosen:
            break
    if chosen is None:
        return ""
    name = os.path.basename(str(chosen.get("path", "")))
    if not name:
        return ""
    lower = name.lower()
    if lower.endswith(".ps1"):
        return f"powershell -NoProfile -ExecutionPolicy Bypass -File {name}"
    if lower.endswith(".cmd") or lower.endswith(".bat"):
        return name
    if lower.endswith(".sh"):
        return f"bash {name}"
    if lower.endswith(".py"):
        return f"python3 {name}"
    if lower.endswith(".html") or lower.endswith(".htm"):
        return f"open {name}"
    return name


@router.get("/presets")
async def list_presets(
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    return {"presets": [public_preset(p) for p in MISSION_PRESETS]}


@router.post("/deploy/oneclick")
async def deploy_oneclick(
    body: OneClickRequest,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    preset = get_preset(body.preset)
    if preset is None:
        raise HTTPException(400, f"Unknown preset: {body.preset}")
    target_os = (body.target_os or "linux").lower()
    if target_os not in {"linux", "darwin", "windows"}:
        raise HTTPException(400, "target_os must be linux, darwin, or windows")

    warnings: list[str] = []
    listener_info: dict[str, Any] = {
        "started": False,
        "key_generated": False,
        "url": "",
    }
    manager = getattr(request.app.state, "listener_manager", None)
    status: dict[str, Any] = {}
    public_key = ""
    key_generated = False
    started = False

    if manager is not None:
        try:
            status = await _call_manager(manager, "status") or {}
        except Exception as exc:
            logger.debug("Listener status failed: %s", exc)
            status = {}
        if not isinstance(status, dict):
            status = {}

        public_key = str(status.get("public_key") or "")
        if not public_key:
            try:
                pub = await _call_manager(manager, "generate_keys")
                if pub:
                    public_key = str(pub)
                    key_generated = True
            except Exception as exc:
                warnings.append(f"Server key generation failed: {exc}")
            try:
                refreshed = await _call_manager(manager, "status") or {}
                if isinstance(refreshed, dict):
                    status.update(refreshed)
                    public_key = str(status.get("public_key") or public_key)
            except Exception:
                pass
            if not public_key:
                try:
                    pk = getattr(manager, "public_key", None)
                    if callable(pk):
                        value = pk()
                        if inspect.isawaitable(value):
                            value = await value
                        public_key = str(value or "")
                        key_generated = bool(public_key)
                    elif isinstance(pk, str):
                        public_key = pk
                except Exception:
                    pass

        was_running = bool(status.get("running"))
        if not was_running:
            try:
                start_result = await _call_manager(manager, "start")
                if isinstance(start_result, dict):
                    started = bool(start_result.get("running", True))
                    status.update({k: v for k, v in start_result.items() if v is not None})
                else:
                    started = bool(start_result) if start_result is not None else True
                if started:
                    try:
                        refreshed = await _call_manager(manager, "status") or {}
                        if isinstance(refreshed, dict):
                            status.update(refreshed)
                    except Exception:
                        pass
                    port = int(status.get("port") or 8000)
                    has_real_pid = bool(
                        status.get("pid")
                        or (isinstance(start_result, dict) and start_result.get("pid"))
                    )
                    if has_real_pid:
                        timeout = float(os.environ.get("AKL_DEPLOY_HEALTH_TIMEOUT", HEALTH_TIMEOUT))
                        healthy = await asyncio.to_thread(_wait_health, port, timeout)
                        if not healthy:
                            warnings.append(
                                "Listener started but /health did not respond in time; continuing."
                            )
            except Exception as exc:
                warnings.append(f"Listener start failed: {exc}")
        else:
            started = True
    else:
        warnings.append("Listener manager unavailable; deploy will not auto-start it.")

    listener_url, fleet_url = _public_urls(request, status)
    listener_info = {
        "started": bool(started or status.get("running")),
        "key_generated": key_generated,
        "url": listener_url,
    }

    if not public_key:
        warnings.append("No server public key available; encryption disabled in this deployment.")

    name = (body.name or "").strip() or f"{preset['id']}-{uuid4().hex[:6]}"
    campaign = (body.campaign or "").strip()

    storage = _storage(request)
    enrollment_key = ""
    try:
        keys = await asyncio.to_thread(storage.list_enrollment_keys, False)
    except Exception:
        keys = []
    if keys:
        enrollment_key = str(keys[0].get("key") or "")
    elif bool(
        (getattr(request.app.state, "config", {}) or {})
        .get("fleet", {})
        .get("enrollment", {})
        .get("required", False)
    ):
        try:
            record = await asyncio.to_thread(storage.create_enrollment_key, None, campaign or name)
            enrollment_key = str(record.get("key") or "")
            warnings.append("Created a new fleet enrollment key for this mission.")
        except Exception as exc:
            warnings.append(f"Enrollment key creation failed: {exc}")

    form = copy.deepcopy(preset.get("form", {}))
    payload_id = uuid4().hex
    form.update(
        {
            "name": name,
            "campaign": campaign,
            "target_os": target_os,
            "payload_id": payload_id,
            "listener_url": listener_url,
            "server_public_key": public_key,
            "controller_url": fleet_url,
            "enrollment_key": enrollment_key,
        }
    )
    if not public_key:
        form["encryption_enabled"] = False
    fleet_form = form.setdefault("fleet", {})
    if isinstance(fleet_form, dict):
        fleet_form.setdefault("enabled", True)
        agent = fleet_form.setdefault("agent", {})
        if isinstance(agent, dict):
            agent["controller_url"] = fleet_url
            if enrollment_key:
                agent["enrollment_key"] = enrollment_key

    requested = list(body.artifacts or preset.get("artifacts") or ["config", "script"])
    if "binary" in requested:
        warnings.append("Binary builds are async — run them from Advanced configuration.")
    artifacts = [a for a in requested if a in _SYNC_ARTIFACTS]
    if not artifacts:
        artifacts = ["config", "script"]

    try:
        manifest, built = await asyncio.to_thread(
            _build_sync_artifacts, request, storage, form, artifacts
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    run_command = _run_command_for(target_os, built)
    payload_ref = str(manifest.get("payload_id") or manifest.get("id") or payload_id)
    bundle_path = await asyncio.to_thread(
        ensure_bundle_zip,
        request,
        manifest,
        run_command=run_command,
        preset_id=preset["id"],
    )
    bundle_record = _write_artifact_record("bundle", bundle_path)
    await asyncio.to_thread(
        storage.update_payload_artifacts, manifest["id"], [*built, bundle_record]
    )
    updated = await asyncio.to_thread(storage.get_payload, manifest["id"])
    payload_dir = _payloads_dir(request) / payload_ref
    config_path = payload_dir / "config.yaml"
    config_yaml = (
        config_path.read_text(encoding="utf-8")
        if config_path.is_file()
        else str(manifest.get("config_yaml", ""))
    )
    return {
        "payload_id": payload_ref,
        "manifest_id": manifest["id"],
        "config_yaml": config_yaml,
        "artifacts": [*built, bundle_record],
        "artifact_kinds": [a.get("kind") for a in [*built, bundle_record]],
        "bundle_url": f"/api/dashboard/payloads/{payload_ref}/download/bundle",
        "run_command": run_command,
        "listener": listener_info,
        "warnings": warnings,
        "preset": preset["id"],
        "name": name,
        "target_os": target_os,
        "manifest": updated or manifest,
    }
