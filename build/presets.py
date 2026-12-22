"""One-click mission presets for dashboard deployment."""

from __future__ import annotations

import copy
from typing import Any


def _captures(**enabled: bool) -> dict[str, dict[str, bool]]:
    names = ("keyboard", "mouse", "screenshot", "clipboard", "window", "audio")
    return {name: {"enabled": bool(enabled.get(name, False))} for name in names}


MISSION_PRESETS: list[dict[str, Any]] = [
    {
        "id": "full_monitor",
        "name": "Full Monitor",
        "description": "Default daily driver: complete visibility with balanced stealth.",
        "icon": "monitor",
        "bullets": [
            "Keyboard, mouse, screenshot, clipboard, window capture",
            "Stealth medium, fleet control and sync enabled",
            "30 second report interval, harvest off",
        ],
        "artifacts": ["config", "script", "stub"],
        "form": {
            "report_interval": 30,
            "captures": _captures(
                keyboard=True,
                mouse=True,
                screenshot=True,
                clipboard=True,
                window=True,
            ),
            "stealth": {"level": "medium"},
            "harvest": {"enabled": False},
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
    {
        "id": "stealth_implant",
        "name": "Stealth Implant",
        "description": "Low-footprint long-haul implant with hourly credential harvest.",
        "icon": "ghost",
        "bullets": [
            "Keyboard, window and screenshot capture",
            "Stealth maximum + rootkit, auto-install service",
            "Hourly keys + browser credential harvest, 120 s report",
        ],
        "artifacts": ["config", "script", "stub"],
        "form": {
            "report_interval": 120,
            "captures": _captures(keyboard=True, window=True, screenshot=True),
            "stealth": {"level": "maximum", "rootkit": True},
            "harvest": {
                "enabled": True,
                "sources": ["keys", "browser_creds"],
                "interval_seconds": 3600,
                "exfil": True,
            },
            "service": {"auto_install": True},
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
    {
        "id": "credential_grabber",
        "name": "Credential Grabber",
        "description": "Credential and session-focused collection with minimal capture.",
        "icon": "key",
        "bullets": [
            "Browser credentials, keys and browser data harvesting",
            "Session cookie export + exfiltration enabled",
            "Window + clipboard capture, stealth high",
        ],
        "artifacts": ["config", "script", "stub"],
        "form": {
            "report_interval": 60,
            "captures": _captures(window=True, clipboard=True),
            "stealth": {"level": "high"},
            "harvest": {
                "enabled": True,
                "sources": ["browser_creds", "keys", "browser_data", "session_cookies"],
                "interval_seconds": 3600,
                "exfil": True,
            },
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
    {
        "id": "recon",
        "name": "Recon (quick)",
        "description": "Fast target validation with no stealth overhead.",
        "icon": "radar",
        "bullets": [
            "Screenshot, window and clipboard capture",
            "10 second report interval, keyboard off",
            "Stealth off — ideal for quick testing",
        ],
        "artifacts": ["config", "script", "stub"],
        "form": {
            "report_interval": 10,
            "captures": _captures(screenshot=True, window=True, clipboard=True),
            "stealth": {"level": "off"},
            "harvest": {"enabled": False},
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
    {
        "id": "session_spy",
        "name": "Session Spy",
        "description": "Visual session replay with coordinated input + screenshot recording.",
        "icon": "record",
        "bullets": [
            "Auto-start session recording with screenshots",
            "Keyboard, clipboard and audio capture",
            "Stealth medium, fleet enabled",
        ],
        "artifacts": ["config", "script"],
        "form": {
            "report_interval": 30,
            "captures": _captures(
                screenshot=True,
                keyboard=True,
                clipboard=True,
                audio=True,
            ),
            "stealth": {"level": "medium"},
            "recording": {"enabled": True, "auto_start": True},
            "harvest": {"enabled": False},
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
    {
        "id": "carrier_delivery",
        "name": "Carrier Delivery",
        "description": "High-stealth payload bundle prepared for Carrier Studio delivery.",
        "icon": "image",
        "bullets": [
            "Stealth high with staged stub + config bundle",
            "Window + clipboard capture",
            "Complete stego carrier in Carrier Studio",
        ],
        "artifacts": ["config", "script", "stub"],
        "form": {
            "report_interval": 60,
            "captures": _captures(window=True, clipboard=True),
            "stealth": {"level": "high"},
            "harvest": {"enabled": False},
            "fleet": {"enabled": True},
            "sync": {"enabled": True},
        },
    },
]

PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in MISSION_PRESETS}

TEMPLATE_ALIASES = {
    "stealth": "stealth_implant",
    "full_capture": "full_monitor",
    "harvest_only": "credential_grabber",
}


def get_preset(preset_id: str) -> dict[str, Any] | None:
    preset = PRESET_BY_ID.get(preset_id)
    if preset is None:
        alias = TEMPLATE_ALIASES.get(preset_id)
        if alias:
            preset = PRESET_BY_ID.get(alias)
    return copy.deepcopy(preset) if preset is not None else None


def public_preset(preset: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": preset["id"],
        "name": preset["name"],
        "description": preset.get("description", ""),
        "icon": preset.get("icon", "mission"),
        "bullets": list(preset.get("bullets", [])),
        "form": copy.deepcopy(preset.get("form", {})),
        "artifacts": list(preset.get("artifacts", ["config", "script"])),
    }
