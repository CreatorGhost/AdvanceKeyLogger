"""Build an agent configuration from the payload-builder form.

The form is a flat-ish dict.  Documented keys::

    name, campaign, tags, target_os, target_arch, payload_id, kill_date,
    report_interval, listener_url, server_public_key, transport_method,
    failover, captures{...}, stealth{level, subsystems...}, harvest{...},
    recording{...}, fleet{...}, sync{...}, self_destruct{...}, c2{...}

Only the account-relevant values are merged over ``config/default_config.yaml``;
the rest (name/campaign/tags) are manifest metadata handled by the API layer.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import yaml

_VALID_TARGETS = {"linux", "darwin", "windows"}

_DEFAULT_BASE = Path(__file__).resolve().parent.parent / "config" / "default_config.yaml"


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge *overlay* into *base* (non-destructive)."""
    result = copy.deepcopy(base)
    for key, value in overlay.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _normalise_stealth(stealth_form: dict[str, Any]) -> dict[str, Any]:
    """Map flat form toggles onto the nested stealth config shape."""
    out: dict[str, Any] = {}
    alias_map = {
        "process_mask": "process",
        "process_masking": "process",
        "fs_cloak": "filesystem",
        "log_control": "logging",
        "detection_awareness": "detection",
        "network_normalizer": "network",
    }
    for key, value in stealth_form.items():
        if key == "rootkit":
            if isinstance(value, bool):
                out["rootkit"] = {"enabled": value}
            elif isinstance(value, dict):
                out["rootkit"] = copy.deepcopy(value)
            continue
        if key in ("hollowing", "etw"):
            if isinstance(value, bool):
                out[key] = {"enabled": value}
            elif isinstance(value, dict):
                out[key] = copy.deepcopy(value)
            continue
        if key in alias_map and isinstance(value, bool):
            out[alias_map[key]] = {"enabled": value}
            continue
        if key in ("level", "enabled"):
            continue
        if isinstance(value, bool):
            out[key] = {"enabled": value}
        else:
            out[key] = copy.deepcopy(value)
    return out


def build_config(form: dict[str, Any], base_path: str | None = None) -> dict[str, Any]:
    """Merge *form* overrides onto the default config and validate.

    Raises:
        ValueError: when required values are missing or invalid.
    """
    if not isinstance(form, dict):
        raise ValueError("form must be an object")

    base_file = Path(base_path).expanduser() if base_path else _DEFAULT_BASE
    try:
        base = yaml.safe_load(base_file.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise ValueError(f"base config not found: {base_file}") from exc

    cfg: dict[str, Any] = copy.deepcopy(base) if isinstance(base, dict) else {}

    # --- Target validation ---
    target_os = str(
        form.get("target_os")
        or form.get("target")
        or cfg.get("payload", {}).get("default_target", "linux")
    ).lower()
    if target_os not in _VALID_TARGETS:
        raise ValueError(f"target_os must be one of {sorted(_VALID_TARGETS)}, got {target_os!r}")
    cfg.setdefault("payload", {})["default_target"] = target_os

    # --- Payload id (always set) ---
    payload_id = str(form.get("payload_id") or "").strip() or uuid4().hex
    cfg["payload_id"] = payload_id

    # --- Report interval + kill date ---
    if form.get("report_interval") is not None:
        try:
            report_interval = float(form["report_interval"])
        except (TypeError, ValueError) as exc:
            raise ValueError("report_interval must be a number") from exc
        if report_interval < 1:
            raise ValueError("report_interval must be >= 1")
        cfg.setdefault("general", {})["report_interval"] = report_interval

    if form.get("kill_date"):
        cfg.setdefault("self_destruct", {})["kill_date"] = str(form["kill_date"])

    # --- Transport ---
    transport_method = str(
        form.get("transport_method") or cfg.get("transport", {}).get("method", "http")
    ).lower()
    cfg.setdefault("transport", {})["method"] = transport_method

    listener_url = str(form.get("listener_url") or "").strip()
    if transport_method in ("http", "websocket") and not listener_url:
        raise ValueError(f"listener_url is required for {transport_method} transport")
    if listener_url:
        if transport_method == "websocket":
            cfg["transport"].setdefault("websocket", {})["url"] = listener_url
        else:
            cfg["transport"].setdefault("http", {})["url"] = listener_url

    failover = form.get("failover")
    if isinstance(failover, list):
        cfg["transport"]["failover"] = {
            **dict(cfg["transport"].get("failover", {})),
            "enabled": bool(failover),
            "methods": list(failover),
        }
    elif isinstance(failover, dict):
        cfg["transport"]["failover"] = _deep_merge(cfg["transport"].get("failover", {}), failover)

    # --- Encryption ---
    enc_cfg = cfg.setdefault("encryption", {})
    if form.get("encryption_enabled") is not None:
        enc_cfg["enabled"] = bool(form["encryption_enabled"])
    server_public_key = str(form.get("server_public_key") or "").strip()
    if server_public_key:
        enc_cfg.setdefault("e2e", {})["server_public_key"] = server_public_key
    if (
        enc_cfg.get("enabled", True)
        and not str(enc_cfg.get("e2e", {}).get("server_public_key", "")).strip()
    ):
        raise ValueError("server_public_key is required when encryption is enabled")

    # --- Capture / harvest / recording / sync / self_destruct / c2 ---
    captures = (
        form.get("captures") if isinstance(form.get("captures"), dict) else form.get("capture")
    )
    if isinstance(captures, dict):
        cfg["capture"] = _deep_merge(
            cast(dict[str, Any], cfg.get("capture") or {}),
            cast(dict[str, Any], captures),
        )

    if isinstance(form.get("harvest"), dict):
        cfg["harvest"] = _deep_merge(
            cast(dict[str, Any], cfg.get("harvest") or {}),
            cast(dict[str, Any], form["harvest"]),
        )

    if isinstance(form.get("recording"), dict):
        cfg["recording"] = _deep_merge(
            cast(dict[str, Any], cfg.get("recording") or {}),
            cast(dict[str, Any], form["recording"]),
        )

    if isinstance(form.get("service"), dict):
        cfg["service"] = _deep_merge(
            cast(dict[str, Any], cfg.get("service") or {}),
            cast(dict[str, Any], form["service"]),
        )

    if isinstance(form.get("sync"), dict):
        cfg["sync"] = _deep_merge(
            cast(dict[str, Any], cfg.get("sync") or {}),
            cast(dict[str, Any], form["sync"]),
        )

    if isinstance(form.get("self_destruct"), dict):
        cfg["self_destruct"] = _deep_merge(
            cast(dict[str, Any], cfg.get("self_destruct") or {}),
            cast(dict[str, Any], form["self_destruct"]),
        )

    if isinstance(form.get("stealth"), dict):
        stealth_form: dict[str, Any] = dict(cast(dict[str, Any], form["stealth"]))
        level = stealth_form.get("level") or form.get("stealth_level")
        normalized = _normalise_stealth(stealth_form)
        base_stealth = cast(dict[str, Any], cfg.get("stealth") or {})
        if level:
            try:
                from stealth.core import _LEVEL_PRESETS

                preset = _LEVEL_PRESETS.get(str(level), {})
                if preset:
                    base_stealth = _deep_merge(base_stealth, copy.deepcopy(preset))
            except Exception:
                pass
        cfg["stealth"] = _deep_merge(base_stealth, normalized)
        if level:
            level_str = str(level)
            cfg["stealth"]["level"] = level_str
            if "enabled" not in stealth_form and level_str != "off":
                cfg["stealth"]["enabled"] = True
        if "enabled" in stealth_form:
            cfg["stealth"]["enabled"] = bool(stealth_form["enabled"])
        if isinstance(cfg["stealth"].get("rootkit"), dict):
            rootkit_cfg = dict(cfg["stealth"]["rootkit"])
            if "enabled" in rootkit_cfg:
                cfg.setdefault("rootkit", {})["enabled"] = bool(rootkit_cfg["enabled"])
    elif form.get("stealth_level"):
        level_str = str(form["stealth_level"])
        base_stealth = cast(dict[str, Any], cfg.get("stealth") or {})
        try:
            from stealth.core import _LEVEL_PRESETS

            preset = _LEVEL_PRESETS.get(level_str, {})
            if preset:
                base_stealth = _deep_merge(base_stealth, copy.deepcopy(preset))
        except Exception:
            pass
        cfg["stealth"] = base_stealth
        cfg["stealth"]["level"] = level_str
        if level_str != "off":
            cfg["stealth"]["enabled"] = True

    # --- C2 ---
    if isinstance(form.get("c2"), dict):
        c2_form: dict[str, Any] = copy.deepcopy(cast(dict[str, Any], form["c2"]))
        method = str(c2_form.get("method") or "").lower()
        if c2_form.get("domain") and method == "dns":
            c2_form.setdefault("dns", {})["domain"] = c2_form.pop("domain")
        if c2_form.get("endpoint"):
            endpoint = c2_form.pop("endpoint")
            if method in ("https_covert", ""):
                c2_form.setdefault("https_covert", {})["endpoint"] = endpoint
        cfg["c2"] = _deep_merge(cast(dict[str, Any], cfg.get("c2") or {}), c2_form)

    # --- Fleet ---
    fleet_form: dict[str, Any] = (
        cast(dict[str, Any], form.get("fleet")) if isinstance(form.get("fleet"), dict) else {}
    )
    fleet_merged: dict[str, Any] = _deep_merge(
        cast(dict[str, Any], cfg.get("fleet") or {}), fleet_form
    )
    cfg["fleet"] = fleet_merged

    fleet_agent_form = fleet_form.get("agent")
    if not isinstance(fleet_agent_form, dict):
        fleet_agent_form = {}

    controller_url = (
        form.get("controller_url")
        or fleet_form.get("controller_url")
        or fleet_agent_form.get("controller_url")
    )
    if controller_url:
        cfg["fleet"].setdefault("agent", {})["controller_url"] = str(controller_url)

    enrollment_key = (
        form.get("enrollment_key")
        or fleet_form.get("enrollment_key")
        or fleet_agent_form.get("enrollment_key")
    )
    if enrollment_key:
        cfg["fleet"].setdefault("agent", {})["enrollment_key"] = str(enrollment_key)

    # Derive fleet capability flags from the enabled modules so the Fleet UI
    # reports what the agent can actually do.
    cap: dict[str, Any] = cast(dict[str, Any], cfg.get("capture") or {})
    fleet_agent_cfg: dict[str, Any] = cast(dict[str, Any], cfg["fleet"].setdefault("agent", {}))
    fleet_agent_cfg.setdefault(
        "cap_keylogging", bool((cap.get("keyboard") or {}).get("enabled", False))
    )
    fleet_agent_cfg.setdefault(
        "cap_screenshots", bool((cap.get("screenshot") or {}).get("enabled", False))
    )
    fleet_agent_cfg.setdefault(
        "cap_clipboard", bool((cap.get("clipboard") or {}).get("enabled", False))
    )
    fleet_agent_cfg.setdefault(
        "cap_microphone", bool((cap.get("audio") or {}).get("enabled", False))
    )
    fleet_agent_cfg.setdefault(
        "cap_process", bool((cfg.get("profiler") or {}).get("enabled", False))
    )
    fleet_agent_cfg.setdefault("cap_file_upload", True)
    fleet_agent_cfg.setdefault("cap_file_download", True)
    fleet_agent_cfg.setdefault("cap_shell", True)

    # Agent-side configs never hold the controller JWT secret; allow the
    # default placeholder so Settings validation succeeds on the endpoint.
    if cfg["fleet"].get("enabled"):
        auth_form: dict[str, Any] = (
            cast(dict[str, Any], fleet_form.get("auth"))
            if isinstance(fleet_form.get("auth"), dict)
            else {}
        )
        if not auth_form.get("jwt_secret") and not form.get("jwt_secret"):
            cfg["fleet"].setdefault("auth", {})["allow_default_secret"] = True

    return cfg


def to_yaml(cfg: dict[str, Any]) -> str:
    """Serialise a config dict to YAML."""
    return str(yaml.safe_dump(cfg, sort_keys=False, default_flow_style=False))


def config_hash(config_yaml: str) -> str:
    """SHA-256 hash of the rendered config text."""
    return hashlib.sha256(config_yaml.encode("utf-8")).hexdigest()
