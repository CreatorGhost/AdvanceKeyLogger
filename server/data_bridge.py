"""
Server data bridge — parses received payloads into structured SQLite storage.

This is the critical piece that connects:
  Agent -> Transport -> Server /ingest -> **this bridge** -> SQLite -> Dashboard

Without this bridge, the server stores decrypted payloads as flat files
and the dashboard has no way to read them.

The bridge:
  1. Receives decrypted payload bytes from the /ingest handler
  2. Detects the format (JSON, ZIP containing records.json, gzip)
  3. Parses the records array from the payload
  4. Inserts each record into the shared SQLite database
  5. The dashboard reads from this same database

Usage::

    from server.data_bridge import DataBridge

    bridge = DataBridge("./data/captures.db")
    bridge.ingest_payload(decrypted_bytes, sender_id="agent-1")
    bridge.close()
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import logging
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class DataBridge:
    """Parses decrypted payloads into structured SQLite storage.

    Uses the same schema as ``storage.sqlite_storage.SQLiteStorage``
    so the dashboard can read from the same database.

    Parameters
    ----------
    db_path : str
        Path to the SQLite database. Should be the same path the
        dashboard is configured to read from.
    """

    def __init__(self, db_path: str = "./data/captures.db") -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._create_tables()
        except Exception:
            self._conn.close()
            raise
        logger.info("Data bridge initialized: %s", self._db_path)

    def _create_tables(self) -> None:
        """Create the captures table (same schema as SQLiteStorage)."""
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS captures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                data TEXT DEFAULT '',
                file_path TEXT DEFAULT '',
                file_size INTEGER DEFAULT 0,
                timestamp REAL NOT NULL,
                sent INTEGER DEFAULT 0,
                agent_id TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS harvest_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT DEFAULT '',
                harvest_type TEXT NOT NULL,
                data TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_captures_type ON captures(type);
            CREATE INDEX IF NOT EXISTS idx_captures_ts ON captures(timestamp);
            CREATE INDEX IF NOT EXISTS idx_harvest_agent_created
                ON harvest_items(agent_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_harvest_type ON harvest_items(harvest_type);
        """)
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(captures)")}
        if "agent_id" not in columns:
            self._conn.execute("ALTER TABLE captures ADD COLUMN agent_id TEXT DEFAULT ''")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_agent ON captures(agent_id)")
        self._conn.commit()

    def ingest_payload(self, payload: bytes, sender_id: str = "") -> int:
        """Parse a decrypted payload and insert records into SQLite.

        Handles multiple formats:
          - Raw JSON (``{"records": [...], "system": {...}}``)
          - ZIP containing ``records.json``
          - Gzip-compressed JSON or ZIP

        Returns the number of records inserted.
        """
        try:
            # Decompress if gzipped
            if payload[:2] == b"\x1f\x8b":
                payload = gzip.decompress(payload)

            # Extract attachments + JSON from ZIP if needed
            if payload[:4] == b"PK\x03\x04":
                attachments = self._extract_attachments_from_zip(payload)
                self._store_attachments(attachments)
                payload = self._extract_from_zip(payload)

            # Parse JSON
            if not payload:
                return 0

            data = json.loads(payload)
            if not isinstance(data, dict):
                return self._insert_raw(payload, sender_id)
            records = data.get("records", [])
            system_info = data.get("system", {})

            count = 0
            harvest_items = data.get("harvest_items")
            if isinstance(harvest_items, list):
                count += self._insert_harvest_items(harvest_items, sender_id)

            if not records:
                # Single record (non-bundled payload)
                if "type" in data:
                    records = [data]
                elif harvest_items:
                    logger.debug(
                        "Ingested %d harvest items from %s",
                        count,
                        sender_id or "unknown",
                    )
                    return count
                else:
                    return count + self._insert_raw(payload, sender_id)

            count += self._insert_records(records, sender_id, system_info)
            logger.debug("Ingested %d records from %s", count, sender_id or "unknown")
            return count

        except json.JSONDecodeError as exc:
            logger.warning("Payload is not valid JSON: %s", exc)
            # Store as raw binary capture
            return self._insert_raw(payload, sender_id)

        except Exception as exc:
            logger.warning("Failed to ingest payload: %s", exc)
            return 0

    def _extract_from_zip(self, zip_bytes: bytes) -> bytes:
        """Extract records.json from a ZIP payload."""
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                # Look for records.json first
                if "records.json" in zf.namelist():
                    return zf.read("records.json")
                # Try first JSON file
                for name in zf.namelist():
                    if name.endswith(".json"):
                        return zf.read(name)
                # No JSON found -- return empty
                return b""
        except zipfile.BadZipFile:
            return b""

    def _extract_attachments_from_zip(self, zip_bytes: bytes) -> dict[str, bytes]:
        """Return non-JSON attachment files from a ZIP payload."""
        attachments: dict[str, bytes] = {}
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                for name in zf.namelist():
                    if name.endswith("/") or name == "records.json" or name.endswith(".json"):
                        continue
                    safe_name = Path(name).name
                    if safe_name:
                        attachments[safe_name] = zf.read(name)
        except zipfile.BadZipFile:
            return {}
        return attachments

    def _store_attachments(self, attachments: dict[str, bytes]) -> None:
        """Persist screenshot/media attachments next to the captures DB."""
        if not attachments:
            return
        root = self._db_path.parent
        image_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
        for name, data in attachments.items():
            safe_name = Path(name).name
            if not safe_name or safe_name in {".", ".."}:
                continue
            suffix = Path(safe_name).suffix.lower()
            target_dir = root / ("screenshots" if suffix in image_exts else "attachments")
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                (target_dir / safe_name).write_bytes(data)
            except OSError as exc:
                logger.debug("Failed to store attachment %s: %s", safe_name, exc)

    def _insert_records(
        self,
        records: list[dict[str, Any]],
        sender_id: str,
        system_info: dict[str, Any],
    ) -> int:
        """Insert parsed records into SQLite, routing harvest records aside."""
        count = 0
        harvest_items: list[dict[str, Any]] = []
        with self._lock:
            for record in records:
                try:
                    capture_type = record.get("type", "unknown")
                    data = record.get("data", "")
                    file_path = record.get("path", "") or record.get("file_path", "")
                    file_size = record.get("size", 0) or 0
                    timestamp = record.get("timestamp") or time.time()
                    record_agent = str(record.get("agent_id") or sender_id)

                    if capture_type == "harvest":
                        item = data if isinstance(data, dict) else record
                        if isinstance(item, dict):
                            item = dict(item)
                            item.setdefault("timestamp", timestamp)
                            item.setdefault("agent_id", record_agent)
                            harvest_items.append(item)
                        continue

                    if isinstance(data, (dict, list)):
                        data = json.dumps(data)

                    self._conn.execute(
                        "INSERT INTO captures (type, data, file_path, file_size, "
                        "timestamp, sent, agent_id) VALUES (?, ?, ?, ?, ?, 1, ?)",
                        (
                            capture_type,
                            str(data),
                            str(file_path),
                            int(file_size),
                            float(timestamp),
                            record_agent,
                        ),
                    )
                    count += 1
                except Exception as exc:
                    logger.debug("Failed to insert record: %s", exc)

            if count > 0:
                try:
                    self._conn.commit()
                except Exception as exc:
                    logger.warning(
                        "Database commit failed, rolling back %d records: %s",
                        count,
                        exc,
                    )
                    try:
                        self._conn.rollback()
                    except Exception:
                        logger.error("Database rollback failed after commit error", exc_info=True)
                    return 0

        if harvest_items:
            count += self._insert_harvest_items(harvest_items, sender_id)

        return count

    def _insert_harvest_items(self, items: list[dict[str, Any]], agent_id: str) -> int:
        """Insert harvest items into their own table."""
        now = time.time()
        count = 0
        with self._lock:
            for item in items:
                try:
                    if not isinstance(item, dict):
                        continue
                    harvest_type = str(item.get("harvest_type") or item.get("type") or "unknown")
                    created_at = float(item.get("created_at") or item.get("timestamp") or now)
                    item_agent = str(item.get("agent_id") or agent_id)
                    self._conn.execute(
                        "INSERT INTO harvest_items "
                        "(agent_id, harvest_type, data, created_at) "
                        "VALUES (?, ?, ?, ?)",
                        (item_agent, harvest_type, json.dumps(item, default=str), created_at),
                    )
                    count += 1
                except Exception as exc:
                    logger.debug("Failed to insert harvest item: %s", exc)

            if count > 0:
                try:
                    self._conn.commit()
                except Exception as exc:
                    logger.warning("Harvest commit failed, rolling back %d items: %s", count, exc)
                    try:
                        self._conn.rollback()
                    except Exception:
                        logger.error("Harvest rollback failed after commit error", exc_info=True)
                    return 0
        return count

    def _insert_raw(self, payload: bytes, sender_id: str) -> int:
        """Insert a raw non-JSON payload as a binary capture record."""
        import base64

        with self._lock:
            try:
                data_b64 = base64.b64encode(payload).decode("utf-8")
                self._conn.execute(
                    "INSERT INTO captures (type, data, file_path, file_size, "
                    "timestamp, sent, agent_id) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    ("raw_payload", data_b64, "", len(payload), time.time(), sender_id),
                )
                self._conn.commit()
                return 1
            except Exception:
                return 0

    def get_record_count(self) -> int:
        """Return total number of ingested records."""
        try:
            cursor = self._conn.execute("SELECT COUNT(*) FROM captures")
            row = cursor.fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0

    def close(self) -> None:
        """Close the database connection."""
        with contextlib.suppress(Exception):
            self._conn.close()
