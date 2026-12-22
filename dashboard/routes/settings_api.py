"""Dashboard API for runtime settings patches and profile CRUD."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request

from config.hot_switch import HotSwitch
from config.profile_manager import ProfileManager
from config.settings import Settings
from dashboard.routes.api import _redact_sensitive
from dashboard.routes.fleet_dashboard_api import get_current_user_api

logger = logging.getLogger(__name__)

router = APIRouter(tags=["settings_dashboard"])

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _positive(value: Any) -> bool:
    return _is_number(value) and value > 0


def _non_negative(value: Any) -> bool:
    return _is_number(value) and value >= 0


_SETTING_RULES: list[tuple[re.Pattern[str], Any]] = [
    (
        re.compile(r"^general\.report_interval$"),
        lambda v: None if _is_number(v) and v >= 1 else "expected number >= 1",
    ),
    (
        re.compile(r"^capture\.[a-z_]+\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^capture\.[a-z_]+\.(poll_interval|interval)$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
    (
        re.compile(r"^capture\.screenshot\.quality$"),
        lambda v: None if _is_number(v) and 1 <= v <= 100 else "expected number 1-100",
    ),
    (
        re.compile(r"^capture\.screenshot\.max_count$"),
        lambda v: None if _is_number(v) and v >= 0 else "expected number >= 0",
    ),
    (
        re.compile(r"^stealth\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^stealth\.level$"),
        lambda v: (
            None
            if isinstance(v, str) and v in {"off", "low", "medium", "high", "maximum"}
            else "expected off|low|medium|high|maximum"
        ),
    ),
    (
        re.compile(r"^stealth\.(hollowing|etw)\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^harvest\.(enabled|change_detection|exfil)$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^harvest\.interval_seconds$"),
        lambda v: None if _is_number(v) and v >= 1 else "expected number >= 1",
    ),
    (
        re.compile(r"^harvest\.sources$"),
        lambda v: (
            None
            if isinstance(v, list) and all(isinstance(s, str) for s in v)
            else "expected list of strings"
        ),
    ),
    (
        re.compile(r"^recording\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^c2\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^c2\.method$"),
        lambda v: (
            None
            if isinstance(v, str) and v in {"dns", "https_covert", "domain_fronting"}
            else "expected dns|https_covert|domain_fronting"
        ),
    ),
    (
        re.compile(r"^c2\.interval_seconds$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
    (
        re.compile(r"^adaptive\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^adaptive\.(base_interval|idle_interval|burst_interval)$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
    (
        re.compile(r"^adaptive\.idle_pause_seconds$"),
        lambda v: None if _non_negative(v) else "expected number >= 0",
    ),
    (
        re.compile(
            r"^adaptive\.(cpu_high_threshold|cpu_critical_threshold|memory_high_threshold|battery_saver_threshold)$"
        ),
        lambda v: None if _is_number(v) and 0 <= v <= 100 else "expected number 0-100",
    ),
    (
        re.compile(r"^resources\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^resources\.cpu_limit$"),
        lambda v: None if _is_number(v) and 0 <= v <= 100 else "expected number 0-100",
    ),
    (
        re.compile(r"^resources\.(memory_limit_mb|disk_limit_mb)$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
    (
        re.compile(r"^resources\.check_interval$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
    (
        re.compile(r"^transport\.method$"),
        lambda v: (
            None
            if isinstance(v, str)
            and v
            in {
                "http",
                "websocket",
                "dns",
                "https_covert",
                "domain_fronting",
                "email",
                "telegram",
            }
            else "expected valid transport method"
        ),
    ),
    (
        re.compile(r"^transport\.http\.url$"),
        lambda v: None if isinstance(v, str) else "expected str",
    ),
    (
        re.compile(r"^transport\.http\.timeout$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
    (
        re.compile(r"^transport\.(batch_size|retry_attempts)$"),
        lambda v: None if _is_number(v) and v >= 0 else "expected number >= 0",
    ),
    (
        re.compile(r"^transport\.failover\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^fleet\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^fleet\.enrollment\.required$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^fleet\.agent\.controller_url$"),
        lambda v: None if isinstance(v, str) else "expected str",
    ),
    (
        re.compile(r"^fleet\.agent\.(heartbeat_interval|command_poll_interval)$"),
        lambda v: None if _positive(v) else "expected positive number",
    ),
]

_EDITABLE_KEYS = [
    "general.report_interval",
    "capture.keyboard.enabled",
    "capture.mouse.enabled",
    "capture.screenshot.enabled",
    "capture.screenshot.quality",
    "capture.clipboard.enabled",
    "capture.window.enabled",
    "capture.audio.enabled",
    "stealth.enabled",
    "stealth.level",
    "stealth.hollowing.enabled",
    "stealth.etw.enabled",
    "harvest.enabled",
    "harvest.interval_seconds",
    "harvest.change_detection",
    "harvest.exfil",
    "harvest.sources",
    "adaptive.enabled",
    "adaptive.base_interval",
    "adaptive.cpu_high_threshold",
    "adaptive.cpu_critical_threshold",
    "adaptive.memory_high_threshold",
    "adaptive.idle_pause_seconds",
    "adaptive.idle_interval",
    "adaptive.burst_interval",
    "resources.enabled",
    "resources.cpu_limit",
    "resources.memory_limit_mb",
    "resources.disk_limit_mb",
    "resources.check_interval",
    "recording.enabled",
    "transport.method",
    "transport.http.url",
    "transport.http.timeout",
    "transport.batch_size",
    "transport.retry_attempts",
    "transport.failover.enabled",
    "fleet.enabled",
    "fleet.enrollment.required",
    "fleet.agent.controller_url",
    "fleet.agent.heartbeat_interval",
    "fleet.agent.command_poll_interval",
    "c2.enabled",
    "c2.method",
    "c2.interval_seconds",
]


def _validate_key(key: str, value: Any) -> str | None:
    for pattern, validator in _SETTING_RULES:
        if pattern.match(key):
            result = validator(value)
            return str(result) if result is not None else None
    return "not_allowed"


def _flatten_patch(patch: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in patch.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(_flatten_patch(value, full))
        else:
            flat[full] = value
    return flat


def _set_nested(target: dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    cursor = target
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[parts[-1]] = value


def _profiles_dir() -> Path:
    config_dir = os.environ.get("AKL_CONFIG_DIR")
    if config_dir:
        return Path(config_dir) / "profiles"
    return Path(__file__).resolve().parents[2] / "config" / "profiles"


def _validate_profile_name(name: str) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name) or ".." in name:
        raise HTTPException(400, "Invalid profile name")
    return name


def _profile_path(name: str) -> Path:
    _validate_profile_name(name)
    return _profiles_dir() / f"{name}.yaml"


def _read_profile_file(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    data = dict(raw)
    description = str(data.pop("description", "") or "")
    extends = data.pop("extends", None)
    if extends is not None:
        extends = str(extends)
    return {
        "name": path.stem,
        "description": description,
        "extends": extends,
        "overrides": data,
        "active": False,
    }


def _write_profile_file(name: str, data: dict[str, Any]) -> dict[str, Any]:
    description = str(data.get("description", "") or "")
    extends = data.get("extends")
    if extends in ("", None):
        extends = None
    elif not isinstance(extends, str):
        raise HTTPException(400, "extends must be a string")
    overrides = data.get("overrides")
    if overrides is None:
        overrides = {
            k: v
            for k, v in data.items()
            if k not in {"name", "description", "extends", "overrides"}
        }
    if not isinstance(overrides, dict):
        raise HTTPException(400, "overrides must be an object")

    profiles_dir = _profiles_dir()
    existing_names = (
        {p.stem for p in profiles_dir.glob("*.yaml")} if profiles_dir.is_dir() else set()
    )
    inline = Settings().get("profiles", {}) or {}
    if isinstance(inline, dict):
        existing_names.update(str(k) for k in inline)
    if extends:
        if extends == name:
            raise HTTPException(400, "Profile cannot extend itself")
        if extends not in existing_names:
            raise HTTPException(400, f"Unknown extends profile: {extends}")

    path = _profile_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(overrides)
    if extends:
        payload["extends"] = extends
    if description:
        payload["description"] = description
    try:
        manager = ProfileManager({}, {name: payload})
        manager.export_profile(name, path)
    except Exception as exc:
        logger.error("Failed to write profile %s: %s", name, exc)
        raise HTTPException(500, f"Failed to save profile: {exc}") from exc
    return _read_profile_file(path)


@router.get("/config")
async def get_dashboard_config(
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    settings = await asyncio.to_thread(Settings)
    return {
        "config": _redact_sensitive(settings.as_dict()),
        "editable_keys": _EDITABLE_KEYS,
    }


@router.put("/config")
async def put_dashboard_config(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be a JSON object")
    patch = body.get("patch", body)
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(400, "patch must be a non-empty object")

    accepted: dict[str, Any] = {}
    rejected: dict[str, str] = {}
    for key, value in _flatten_patch(patch).items():
        err = _validate_key(key, value)
        if err:
            rejected[key] = err
        else:
            accepted[key] = value

    if not accepted:
        return {"applied": False, "accepted": [], "rejected": rejected}

    nested: dict[str, Any] = {}
    for key, value in accepted.items():
        _set_nested(nested, key, value)

    def _apply() -> bool:
        settings = Settings()
        hot_switch = getattr(request.app.state, "hot_switch", None) or HotSwitch(settings)
        ok = bool(hot_switch.apply_patch(nested))
        if ok:
            request.app.state.config = settings.as_dict()
        return ok

    ok = await asyncio.to_thread(_apply)
    if not ok:
        for key in accepted:
            rejected[key] = "apply_failed"
        accepted = {}
    return {
        "applied": ok and bool(accepted),
        "accepted": sorted(accepted.keys()),
        "rejected": rejected,
    }


@router.get("/profiles")
async def list_profiles(
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    directory = _profiles_dir()

    def _load() -> list[dict[str, Any]]:
        if not directory.is_dir():
            return []
        return [_read_profile_file(p) for p in sorted(directory.glob("*.yaml"))]

    profiles = await asyncio.to_thread(_load)
    return {"profiles": profiles}


@router.get("/profiles/{name}")
async def get_profile(
    name: str,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    path = _profile_path(name)
    if not path.is_file():
        raise HTTPException(404, "Profile not found")
    profile = await asyncio.to_thread(_read_profile_file, path)
    return {"profile": profile}


@router.post("/profiles")
async def create_profile(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be a JSON object")
    name = _validate_profile_name(str(body.get("name", "") or ""))
    path = _profile_path(name)
    if path.exists():
        raise HTTPException(409, "Profile already exists")
    profile = await asyncio.to_thread(_write_profile_file, name, body)
    return {"profile": profile}


@router.put("/profiles/{name}")
async def update_profile(
    name: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    path = _profile_path(name)
    if not path.is_file():
        raise HTTPException(404, "Profile not found")
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be a JSON object")
    if body.get("name") and str(body["name"]) != name:
        raise HTTPException(400, "Renaming profiles is not supported")
    profile = await asyncio.to_thread(_write_profile_file, name, body)
    return {"profile": profile}


@router.delete("/profiles/{name}")
async def delete_profile(
    name: str,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    path = _profile_path(name)
    if not path.is_file():
        raise HTTPException(404, "Profile not found")
    await asyncio.to_thread(path.unlink)
    return {"deleted": name}
