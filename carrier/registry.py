"""Carrier manifest table + artifact paths."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

CARRIERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS carriers (
    id TEXT PRIMARY KEY,
    payload_id TEXT DEFAULT '',
    name TEXT NOT NULL,
    mode TEXT NOT NULL,
    carrier_type TEXT NOT NULL,
    original_name TEXT,
    carrier_path TEXT NOT NULL,
    launcher_path TEXT DEFAULT '',
    carrier_sha256 TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    payload_size INTEGER NOT NULL,
    capacity_used REAL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_carriers_payload_id ON carriers(payload_id);
CREATE INDEX IF NOT EXISTS idx_carriers_created ON carriers(created_at DESC);
"""


def carriers_root(config: dict[str, Any] | None = None) -> Path:
    env_dir = os.environ.get("AKL_CARRIERS_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    cfg = config or {}
    payload_cfg = cfg.get("payload", {}) if isinstance(cfg.get("payload"), dict) else {}
    if payload_cfg.get("carriers_dir"):
        return Path(str(payload_cfg["carriers_dir"])).expanduser()
    general = cfg.get("general", {}) if isinstance(cfg.get("general"), dict) else {}
    data_dir = Path(str(general.get("data_dir") or "./data")).expanduser()
    return data_dir / "carriers"


def carrier_dir(config: dict[str, Any] | None, carrier_id: str) -> Path:
    return carriers_root(config) / carrier_id


def ensure_carriers_table(conn: Any) -> None:
    conn.executescript(CARRIERS_SCHEMA)
