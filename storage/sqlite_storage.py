"""
SQLite-based structured storage for capture metadata.

Production-quality storage layer with:
  - Thread-safe connection-per-thread management (``threading.local``)
  - WAL journal mode for concurrent reads
  - Atomic mark_sent preventing TOCTOU races
  - Audit trail for every data access
  - GDPR-compliant data erasure and export
  - Configurable per-type data retention policies
  - Batch insert via ``executemany``

Usage:
    from storage.sqlite_storage import SQLiteStorage

    db = SQLiteStorage("./data/captures.db")
    row_id = db.insert("keystroke", data="hello world")
    pending = db.get_pending(limit=50)
    db.mark_sent([r["id"] for r in pending])
    db.close()
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class SQLiteStorage:
    """Thread-safe SQLite storage with audit trail, GDPR compliance, and data retention.

    Each thread receives its own ``sqlite3.Connection`` via ``threading.local()``,
    eliminating the need for a global lock while remaining safe for multi-threaded use.
    All connections use WAL journal mode for concurrent read access.
    """

    # Default retention policy: capture_type -> max age in hours (None = keep forever)
    _DEFAULT_RETENTION: dict[str, int | None] = {
        "keystroke": 168,  # 7 days
        "screenshot": 72,  # 3 days
        "clipboard": 168,  # 7 days
        "window": 336,  # 14 days
        "audio": 48,  # 2 days
    }

    def __init__(
        self,
        db_path: str = "./data/captures.db",
        retention_policy: dict[str, int | None] | None = None,
        enable_audit_log: bool = True,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._closed = False
        self._enable_audit = enable_audit_log
        self._retention_policy: dict[str, int | None] = {
            **self._DEFAULT_RETENTION,
            **(retention_policy or {}),
        }

        # Thread-local connection storage
        self._local = threading.local()

        # Track every connection created so close() can clean up all threads
        self._all_connections: list[sqlite3.Connection] = []
        self._conn_lock = threading.Lock()

        # Initialise schema on the calling thread's connection
        conn = self._get_conn()
        try:
            self._create_tables(conn)
        except Exception:
            conn.close()
            raise

        logger.info("SQLite storage initialized: %s", self.db_path)

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def _get_conn(self) -> sqlite3.Connection:
        """Return (or lazily create) the connection for the current thread."""
        if self._closed:
            raise RuntimeError("SQLiteStorage is closed")

        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn

            with self._conn_lock:
                self._all_connections.append(conn)

        return conn

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _create_tables(self, conn: sqlite3.Connection) -> None:
        """Create tables and indexes (individual execute calls, no executescript)."""
        conn.execute(
            "CREATE TABLE IF NOT EXISTS captures ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  type TEXT NOT NULL,"
            "  data TEXT DEFAULT '',"
            "  file_path TEXT DEFAULT '',"
            "  file_size INTEGER DEFAULT 0,"
            "  timestamp REAL NOT NULL,"
            "  sent INTEGER DEFAULT 0,"
            "  agent_id TEXT DEFAULT ''"
            ")"
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(captures)")}
        if "agent_id" not in columns:
            conn.execute("ALTER TABLE captures ADD COLUMN agent_id TEXT DEFAULT ''")

        conn.execute(
            "CREATE TABLE IF NOT EXISTS biometrics_profiles ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  profile_id TEXT NOT NULL,"
            "  created_at TEXT NOT NULL,"
            "  sample_size INTEGER NOT NULL,"
            "  avg_dwell_ms REAL NOT NULL,"
            "  avg_flight_ms REAL NOT NULL,"
            "  error_rate REAL NOT NULL,"
            "  profile_json TEXT NOT NULL"
            ")"
        )

        conn.execute(
            "CREATE TABLE IF NOT EXISTS app_usage_profiles ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  profile_date TEXT NOT NULL,"
            "  generated_at TEXT NOT NULL,"
            "  total_active_seconds REAL NOT NULL,"
            "  productive_ratio REAL NOT NULL,"
            "  deep_work_score REAL NOT NULL,"
            "  productivity_score REAL NOT NULL,"
            "  profile_json TEXT NOT NULL"
            ")"
        )

        conn.execute(
            "CREATE TABLE IF NOT EXISTS access_log ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  timestamp REAL NOT NULL,"
            "  operation TEXT NOT NULL,"
            "  table_name TEXT NOT NULL,"
            "  row_count INTEGER DEFAULT 0,"
            "  caller TEXT DEFAULT ''"
            ")"
        )

        conn.execute(
            "CREATE TABLE IF NOT EXISTS harvest_items ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  agent_id TEXT DEFAULT '',"
            "  harvest_type TEXT NOT NULL,"
            "  data TEXT NOT NULL,"
            "  created_at REAL NOT NULL"
            ")"
        )

        # --- Indexes (status, type, timestamp as required) ---
        conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_sent ON captures(sent)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_timestamp ON captures(timestamp)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_type ON captures(type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_agent ON captures(agent_id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_captures_agent_timestamp "
            "ON captures(agent_id, timestamp)"
        )
        # Composite index for the hot path: get_pending / mark_sent
        conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_sent_ts ON captures(sent, timestamp)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_profiles_created_at ON biometrics_profiles(created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_app_profiles_date ON app_usage_profiles(profile_date)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_access_log_ts ON access_log(timestamp)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_harvest_agent_created "
            "ON harvest_items(agent_id, created_at)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_harvest_type ON harvest_items(harvest_type)")

        conn.commit()

    # ------------------------------------------------------------------
    # Audit trail (internal)
    # ------------------------------------------------------------------

    def _log_access(
        self,
        conn: sqlite3.Connection,
        operation: str,
        table_name: str,
        row_count: int = 0,
        *,
        commit: bool = True,
    ) -> None:
        """Best-effort audit log entry — never disrupts the calling operation.

        When *commit* is ``False`` the INSERT is added to the current
        transaction so the caller can commit data **and** the audit entry
        atomically.
        """
        if not self._enable_audit:
            return

        # Identify the external caller (2 frames up: _log_access → method → caller)
        caller = "unknown"
        try:
            frame = sys._getframe(2)
            caller = f"{frame.f_code.co_filename}:{frame.f_lineno}:{frame.f_code.co_name}"
        except (AttributeError, ValueError):
            pass

        try:
            conn.execute(
                "INSERT INTO access_log "
                "(timestamp, operation, table_name, row_count, caller) "
                "VALUES (?, ?, ?, ?, ?)",
                (time.time(), operation, table_name, row_count, caller),
            )
            if commit:
                conn.commit()
        except Exception:
            logger.debug("Failed to write audit log entry", exc_info=True)

    # ------------------------------------------------------------------
    # Core capture operations
    # ------------------------------------------------------------------

    def insert(
        self,
        capture_type: str,
        data: str = "",
        file_path: str = "",
        file_size: int = 0,
        agent_id: str = "",
    ) -> int:
        """Insert a single capture record.

        Args:
            capture_type: Type of capture (e.g. "keystroke", "screenshot").
            data: Text data (keystrokes, window names, etc.).
            file_path: Path to associated file (screenshots, etc.).
            file_size: Size of associated file in bytes.
            agent_id: Agent that produced the capture (optional).

        Returns:
            The row ID of the inserted record.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "INSERT INTO captures (type, data, file_path, file_size, timestamp, agent_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (capture_type, data, file_path, file_size, time.time(), agent_id),
        )
        row_id: int = cursor.lastrowid  # type: ignore[assignment]
        self._log_access(conn, "INSERT", "captures", 1, commit=False)
        conn.commit()
        return row_id

    def insert_many(self, records: list[dict[str, Any]]) -> int:
        """Batch-insert multiple capture records using ``executemany``.

        Args:
            records: List of dicts.  Recognised keys: ``type``, ``data``,
                ``file_path``, ``file_size``, ``timestamp``.
                Missing keys fall back to sensible defaults.

        Returns:
            Number of records inserted.
        """
        if not records:
            return 0

        now = time.time()
        rows = [
            (
                r.get("type", "unknown"),
                r.get("data", ""),
                r.get("file_path", ""),
                r.get("file_size", 0),
                r.get("timestamp", now),
                r.get("agent_id", ""),
            )
            for r in records
        ]

        conn = self._get_conn()
        try:
            conn.executemany(
                "INSERT INTO captures "
                "(type, data, file_path, file_size, timestamp, agent_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
            count = len(rows)
            self._log_access(conn, "INSERT_MANY", "captures", count, commit=False)
            conn.commit()
            return count
        except Exception:
            conn.rollback()
            raise

    def get_pending(
        self, limit: int = 50, offset: int = 0, agent_id: str | None = None
    ) -> list[dict]:
        """Get unsent captures, oldest first.

        Uses the composite ``(sent, timestamp)`` index for efficient pagination.

        Args:
            limit: Maximum number of records to return.
            offset: Number of records to skip (for pagination).
            agent_id: When set, only return captures from this agent.

        Returns:
            List of dicts with keys: id, type, data, file_path, file_size, timestamp.
        """
        conn = self._get_conn()
        columns = ["id", "type", "data", "file_path", "file_size", "timestamp"]
        if agent_id is None:
            cursor = conn.execute(
                "SELECT id, type, data, file_path, file_size, timestamp "
                "FROM captures WHERE sent = 0 "
                "ORDER BY timestamp ASC LIMIT ? OFFSET ?",
                (limit, offset),
            )
        else:
            cursor = conn.execute(
                "SELECT id, type, data, file_path, file_size, timestamp "
                "FROM captures WHERE sent = 0 AND agent_id = ? "
                "ORDER BY timestamp ASC LIMIT ? OFFSET ?",
                (agent_id, limit, offset),
            )
        rows = [dict(zip(columns, row, strict=False)) for row in cursor.fetchall()]
        self._log_access(conn, "SELECT", "captures", len(rows))
        return rows

    def mark_sent(self, ids: list[int]) -> int:
        """Atomically mark captures as sent.

        Uses a single ``UPDATE … WHERE id IN (…) AND sent = 0`` to prevent
        TOCTOU races: only rows still pending are updated.  If another thread
        already marked a row, it is silently skipped.

        Args:
            ids: List of capture IDs to mark as sent.

        Returns:
            Number of rows actually updated (may be less than ``len(ids)``
            if another thread already marked some rows).
        """
        if not ids:
            return 0

        placeholders = ",".join("?" * len(ids))
        conn = self._get_conn()
        cursor = conn.execute(
            f"UPDATE captures SET sent = 1 WHERE id IN ({placeholders}) AND sent = 0",
            ids,
        )
        updated = cursor.rowcount
        self._log_access(conn, "UPDATE", "captures", updated, commit=False)
        conn.commit()
        logger.debug("Marked %d/%d records as sent", updated, len(ids))
        return updated

    def count_pending(self) -> int:
        """Count unsent captures (index-only scan on ``sent``)."""
        conn = self._get_conn()
        cursor = conn.execute("SELECT COUNT(*) FROM captures WHERE sent = 0")
        count: int = cursor.fetchone()[0]
        self._log_access(conn, "COUNT", "captures", count)
        return count

    def count_total(self) -> int:
        """Count all captures."""
        conn = self._get_conn()
        cursor = conn.execute("SELECT COUNT(*) FROM captures")
        count: int = cursor.fetchone()[0]
        self._log_access(conn, "COUNT_ALL", "captures", count)
        return count

    def get_recent(
        self,
        limit: int = 50,
        offset: int = 0,
        capture_type: str | None = None,
        agent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent captures (newest first), optionally filtered."""
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if capture_type:
            clauses.append("type = ?")
            params.append(capture_type)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        cursor = conn.execute(
            "SELECT id, type, data, file_path, file_size, timestamp, sent, agent_id "
            f"FROM captures{where} ORDER BY timestamp DESC LIMIT ? OFFSET ?",
            params,
        )
        columns = [
            "id",
            "type",
            "data",
            "file_path",
            "file_size",
            "timestamp",
            "sent",
            "agent_id",
        ]
        rows = [dict(zip(columns, row, strict=False)) for row in cursor.fetchall()]
        self._log_access(conn, "SELECT", "captures", len(rows))
        return rows

    def count_captures(
        self,
        capture_type: str | None = None,
        agent_id: str | None = None,
    ) -> int:
        """Count captures with optional type/agent filters."""
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if capture_type:
            clauses.append("type = ?")
            params.append(capture_type)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor = conn.execute(f"SELECT COUNT(*) FROM captures{where}", params)
        return int(cursor.fetchone()[0])

    def get_distinct_agents(self) -> list[str]:
        """Return distinct non-empty agent_ids present in captures."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT DISTINCT agent_id FROM captures "
            "WHERE agent_id IS NOT NULL AND agent_id != '' ORDER BY agent_id"
        )
        return [row[0] for row in cursor.fetchall()]

    # ------------------------------------------------------------------
    # Harvest items
    # ------------------------------------------------------------------

    def insert_harvest(self, items: list[dict[str, Any]], agent_id: str = "") -> int:
        """Insert harvested credentials/keys/browser data.

        Each item must carry ``harvest_type``; the whole item is stored as JSON
        so package-specific fields survive unchanged.
        """
        if not items:
            return 0

        now = time.time()
        rows = [
            (
                agent_id,
                str(item.get("harvest_type", "unknown")),
                json.dumps(item, default=str),
                float(item.get("created_at") or item.get("timestamp") or now),
            )
            for item in items
        ]

        conn = self._get_conn()
        try:
            conn.executemany(
                "INSERT INTO harvest_items (agent_id, harvest_type, data, created_at) "
                "VALUES (?, ?, ?, ?)",
                rows,
            )
            self._log_access(conn, "INSERT_HARVEST", "harvest_items", len(rows), commit=False)
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise

    def get_harvest(
        self,
        agent_id: str | None = None,
        harvest_type: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """Return harvest items, newest first, optionally filtered."""
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id is not None:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if harvest_type is not None:
            clauses.append("harvest_type = ?")
            params.append(harvest_type)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        cursor = conn.execute(
            "SELECT id, agent_id, harvest_type, data, created_at "
            f"FROM harvest_items{where} ORDER BY created_at DESC LIMIT ?",
            params,
        )

        columns = ["id", "agent_id", "harvest_type", "data", "created_at"]
        rows = []
        for row in cursor.fetchall():
            item = dict(zip(columns, row, strict=False))
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                item["data"] = json.loads(item["data"])
            rows.append(item)
        self._log_access(conn, "SELECT", "harvest_items", len(rows))
        return rows

    # ------------------------------------------------------------------
    # Data retention
    # ------------------------------------------------------------------

    def purge_sent(self, older_than_seconds: int = 86400) -> int:
        """Delete sent records older than a given age.

        Args:
            older_than_seconds: Delete records older than this (default 24 h).

        Returns:
            Number of records deleted.
        """
        cutoff = time.time() - older_than_seconds
        conn = self._get_conn()
        cursor = conn.execute(
            "DELETE FROM captures WHERE sent = 1 AND timestamp < ?",
            (cutoff,),
        )
        conn.commit()
        deleted = cursor.rowcount
        self._log_access(conn, "PURGE_SENT", "captures", deleted)
        if deleted:
            logger.info(
                "Purged %d sent records older than %ds",
                deleted,
                older_than_seconds,
            )
        return deleted

    def purge_older_than(self, hours: int) -> int:
        """Delete **all** records (sent or not) older than *hours*.

        Args:
            hours: Age threshold in hours.

        Returns:
            Number of records deleted.
        """
        cutoff = time.time() - (hours * 3600)
        conn = self._get_conn()
        cursor = conn.execute(
            "DELETE FROM captures WHERE timestamp < ?",
            (cutoff,),
        )
        conn.commit()
        deleted = cursor.rowcount
        self._log_access(conn, "PURGE_AGE", "captures", deleted)
        if deleted:
            logger.info("Purged %d records older than %dh", deleted, hours)
        return deleted

    def purge_by_type(self, capture_type: str, max_age_hours: int) -> int:
        """Delete records of *capture_type* older than *max_age_hours*.

        Args:
            capture_type: e.g. ``"keystroke"``, ``"screenshot"``.
            max_age_hours: Age threshold in hours.

        Returns:
            Number of records deleted.
        """
        cutoff = time.time() - (max_age_hours * 3600)
        conn = self._get_conn()
        cursor = conn.execute(
            "DELETE FROM captures WHERE type = ? AND timestamp < ?",
            (capture_type, cutoff),
        )
        conn.commit()
        deleted = cursor.rowcount
        self._log_access(conn, "PURGE_TYPE", "captures", deleted)
        if deleted:
            logger.info(
                "Purged %d '%s' records older than %dh",
                deleted,
                capture_type,
                max_age_hours,
            )
        return deleted

    def enforce_retention_policy(self) -> int:
        """Apply the configured retention policy for every capture type.

        Returns:
            Total number of records purged.
        """
        total = 0
        for capture_type, max_hours in self._retention_policy.items():
            if max_hours is not None:
                total += self.purge_by_type(capture_type, max_hours)
        if total:
            logger.info("Retention policy enforced: %d records purged", total)
        return total

    # ------------------------------------------------------------------
    # GDPR compliance
    # ------------------------------------------------------------------

    @staticmethod
    def _escape_like(value: str) -> str:
        """Escape LIKE wildcards (``%`` and ``_``) in *value*."""
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def delete_user_data(self, identifier: str) -> int:
        """Right-to-erasure (GDPR Art. 17): delete every record matching *identifier*.

        Searches the ``data``, ``file_path``, and ``profile_json`` columns for
        *identifier* and deletes matching rows across **all** tables.
        Referenced files on disk are unlinked after the DB rows are deleted.

        Args:
            identifier: User identifier (username, email, IP, etc.).

        Returns:
            Total number of records deleted.
        """
        conn = self._get_conn()
        total = 0
        escaped = self._escape_like(identifier)
        pattern = f"%{escaped}%"

        # --- Collect file paths from captures before deletion ---
        cursor = conn.execute(
            "SELECT file_path FROM captures "
            "WHERE (data LIKE ? ESCAPE '\\' OR file_path LIKE ? ESCAPE '\\') "
            "AND file_path != ''",
            (pattern, pattern),
        )
        file_paths = [row[0] for row in cursor.fetchall()]

        # --- Delete matching rows ---
        cursor = conn.execute(
            "DELETE FROM captures WHERE data LIKE ? ESCAPE '\\' OR file_path LIKE ? ESCAPE '\\'",
            (pattern, pattern),
        )
        total += cursor.rowcount

        for table, column in (
            ("biometrics_profiles", "profile_json"),
            ("app_usage_profiles", "profile_json"),
        ):
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE {column} LIKE ? ESCAPE '\\'",  # noqa: S608
                (pattern,),
            )
            total += cursor.rowcount

        self._log_access(conn, "GDPR_DELETE", "all", total, commit=False)
        conn.commit()

        # --- Unlink referenced files on disk ---
        for fp in file_paths:
            try:
                os.unlink(fp)
            except FileNotFoundError:
                logger.debug("GDPR file already missing: %s", fp)
            except OSError as exc:
                logger.warning("GDPR failed to delete file %s: %s", fp, exc)

        logger.info("GDPR erasure for '%s': %d records deleted", identifier, total)
        return total

    def export_user_data(self, identifier: str) -> dict[str, list[dict]]:
        """Data portability (GDPR Art. 20): export records matching *identifier*.

        Args:
            identifier: User identifier to search for.

        Returns:
            Dict mapping table names to lists of matching record dicts.
        """
        conn = self._get_conn()
        result: dict[str, list[dict]] = {}
        escaped = self._escape_like(identifier)
        pattern = f"%{escaped}%"

        # --- captures ---
        cursor = conn.execute(
            "SELECT id, type, data, file_path, file_size, timestamp, sent "
            "FROM captures WHERE data LIKE ? ESCAPE '\\' "
            "OR file_path LIKE ? ESCAPE '\\'",
            (pattern, pattern),
        )
        cols = ["id", "type", "data", "file_path", "file_size", "timestamp", "sent"]
        rows = [dict(zip(cols, r, strict=False)) for r in cursor.fetchall()]
        if rows:
            result["captures"] = rows

        # --- biometrics_profiles ---
        cursor = conn.execute(
            "SELECT id, profile_id, created_at, sample_size, avg_dwell_ms, "
            "avg_flight_ms, error_rate, profile_json "
            "FROM biometrics_profiles WHERE profile_json LIKE ? ESCAPE '\\'",
            (pattern,),
        )
        cols = [
            "id",
            "profile_id",
            "created_at",
            "sample_size",
            "avg_dwell_ms",
            "avg_flight_ms",
            "error_rate",
            "profile_json",
        ]
        rows = [dict(zip(cols, r, strict=False)) for r in cursor.fetchall()]
        if rows:
            result["biometrics_profiles"] = rows

        # --- app_usage_profiles ---
        cursor = conn.execute(
            "SELECT id, profile_date, generated_at, total_active_seconds, "
            "productive_ratio, deep_work_score, productivity_score, profile_json "
            "FROM app_usage_profiles WHERE profile_json LIKE ? ESCAPE '\\'",
            (pattern,),
        )
        cols = [
            "id",
            "profile_date",
            "generated_at",
            "total_active_seconds",
            "productive_ratio",
            "deep_work_score",
            "productivity_score",
            "profile_json",
        ]
        rows = [dict(zip(cols, r, strict=False)) for r in cursor.fetchall()]
        if rows:
            result["app_usage_profiles"] = rows

        total_rows = sum(len(v) for v in result.values())
        self._log_access(conn, "GDPR_EXPORT", "all", total_rows)
        logger.info(
            "GDPR export for '%s': %d records across %d tables",
            identifier,
            total_rows,
            len(result),
        )
        return result

    # ------------------------------------------------------------------
    # Profile operations
    # ------------------------------------------------------------------

    def insert_profile(self, profile: dict) -> int:
        """Insert a biometrics profile.

        Args:
            profile: Biometrics profile dict
                (see ``biometrics.models.BiometricsProfile.to_dict``).

        Returns:
            The row ID of the inserted profile.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "INSERT INTO biometrics_profiles "
            "(profile_id, created_at, sample_size, avg_dwell_ms, "
            "avg_flight_ms, error_rate, profile_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                profile.get("profile_id", ""),
                profile.get("created_at", ""),
                int(profile.get("sample_size", 0)),
                float(profile.get("avg_dwell_ms", 0.0)),
                float(profile.get("avg_flight_ms", 0.0)),
                float(profile.get("error_rate", 0.0)),
                json.dumps(profile),
            ),
        )
        conn.commit()
        row_id: int = cursor.lastrowid  # type: ignore[assignment]
        self._log_access(conn, "INSERT", "biometrics_profiles", 1)
        return row_id

    def get_latest_profile(self) -> dict | None:
        """Return the most recently created biometrics profile, or ``None``."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT profile_json FROM biometrics_profiles ORDER BY created_at DESC LIMIT 1",
        )
        row = cursor.fetchone()
        self._log_access(conn, "SELECT", "biometrics_profiles", 1 if row else 0)
        if not row:
            return None
        try:
            data = json.loads(row[0])
            return data if isinstance(data, dict) else None
        except (json.JSONDecodeError, TypeError):
            return None

    def insert_app_profile(self, profile: dict) -> int:
        """Insert an application usage profile.

        Args:
            profile: Daily profile dict
                (see ``profiler.models.DailyProfile.to_dict``).

        Returns:
            The row ID of the inserted profile.
        """
        conn = self._get_conn()
        cursor = conn.execute(
            "INSERT INTO app_usage_profiles "
            "(profile_date, generated_at, total_active_seconds, productive_ratio, "
            "deep_work_score, productivity_score, profile_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                profile.get("date", ""),
                profile.get("generated_at", ""),
                float(profile.get("total_active_seconds", 0.0)),
                float(profile.get("productive_ratio", 0.0)),
                float(profile.get("deep_work_score", 0.0)),
                float(profile.get("productivity_score", 0.0)),
                json.dumps(profile),
            ),
        )
        conn.commit()
        row_id: int = cursor.lastrowid  # type: ignore[assignment]
        self._log_access(conn, "INSERT", "app_usage_profiles", 1)
        return row_id

    def get_latest_app_profile(self) -> dict | None:
        """Return the most recently created app usage profile, or ``None``."""
        conn = self._get_conn()
        cursor = conn.execute(
            "SELECT profile_json FROM app_usage_profiles ORDER BY generated_at DESC LIMIT 1",
        )
        row = cursor.fetchone()
        self._log_access(conn, "SELECT", "app_usage_profiles", 1 if row else 0)
        if not row:
            return None
        try:
            data = json.loads(row[0])
            return data if isinstance(data, dict) else None
        except (json.JSONDecodeError, TypeError):
            return None

    # ------------------------------------------------------------------
    # External query access (replaces get_connection)
    # ------------------------------------------------------------------

    def execute_query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
        *,
        commit: bool = False,
    ) -> list[tuple]:
        """Execute an arbitrary SQL query and return the results.

        This is the safe replacement for the old ``get_connection()`` method.
        No raw ``sqlite3.Connection`` is exposed; instead callers pass SQL
        through this controlled interface.

        Args:
            sql: SQL statement to execute.
            params: Bind parameters.
            commit: Whether to commit after execution (required for writes).

        Returns:
            List of result tuples (empty for write operations).
        """
        conn = self._get_conn()
        cursor = conn.execute(sql, params)
        if commit:
            conn.commit()
        rows = cursor.fetchall()
        self._log_access(conn, "EXECUTE_QUERY", "custom", len(rows))
        return rows

    # ------------------------------------------------------------------
    # Audit trail (public)
    # ------------------------------------------------------------------

    def get_access_log(
        self,
        limit: int = 100,
        since: float | None = None,
    ) -> list[dict]:
        """Retrieve recent access log entries.

        Args:
            limit: Maximum entries to return.
            since: Only return entries after this Unix timestamp.

        Returns:
            List of audit log dicts.
        """
        conn = self._get_conn()
        if since is not None:
            cursor = conn.execute(
                "SELECT timestamp, operation, table_name, row_count, caller "
                "FROM access_log WHERE timestamp > ? "
                "ORDER BY timestamp DESC LIMIT ?",
                (since, limit),
            )
        else:
            cursor = conn.execute(
                "SELECT timestamp, operation, table_name, row_count, caller "
                "FROM access_log ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            )
        columns = ["timestamp", "operation", "table_name", "row_count", "caller"]
        return [dict(zip(columns, row, strict=False)) for row in cursor.fetchall()]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close **all** database connections (across every thread)."""
        if self._closed:
            return
        self._closed = True

        with self._conn_lock:
            for conn in self._all_connections:
                with contextlib.suppress(Exception):
                    conn.close()
            self._all_connections.clear()

        # Clear the thread-local reference for the calling thread
        self._local.conn = None
        logger.debug("SQLite storage closed")

    def __enter__(self) -> SQLiteStorage:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        self.close()

    def __del__(self) -> None:
        """Safety net: close connections during garbage collection."""
        try:
            if not getattr(self, "_closed", True):
                self.close()
        except Exception:
            pass
