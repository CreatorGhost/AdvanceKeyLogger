"""
SQLite-based storage for fleet management (agents, commands, configs).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)


class FleetStorage:
    """Store fleet state, commands, and telemetry in SQLite."""

    def __init__(self, db_path: str = "./data/fleet.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            str(self.db_path), check_same_thread=False, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row  # Return dict-like rows
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._create_tables()

        # Key encryption for private keys at rest
        self._key_passphrase: str | None = os.environ.get("FLEET_KEY_PASSPHRASE")
        if not self._key_passphrase:
            logger.warning(
                "FLEET_KEY_PASSPHRASE not set — controller private keys stored in plaintext. "
                "Set this env var to enable encryption at rest."
            )
        logger.info("Fleet storage initialized: %s", self.db_path)

    def _create_tables(self) -> None:
        """Create fleet tables if they don't exist."""
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS agents (
                id TEXT PRIMARY KEY,
                name TEXT,
                public_key TEXT,
                status TEXT DEFAULT 'offline',
                ip_address TEXT,
                hostname TEXT,
                platform TEXT,
                version TEXT,
                metadata TEXT,  -- JSON
                created_at REAL,
                last_seen_at REAL,
                enrollment_key TEXT
            );

            CREATE TABLE IF NOT EXISTS heartbeats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                metrics TEXT,  -- JSON
                ip_address TEXT,
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS commands (
                id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                type TEXT NOT NULL,
                payload TEXT,  -- JSON
                status TEXT DEFAULT 'pending', -- pending, sent, completed, failed
                priority TEXT DEFAULT 'medium',
                created_at REAL,
                sent_at REAL,
                completed_at REAL,
                response TEXT,  -- JSON
                error_message TEXT,
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                token_jti TEXT UNIQUE NOT NULL,
                issued_at REAL,
                expires_at REAL,
                revoked_at REAL,
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_configs (
                agent_id TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT,
                version INTEGER DEFAULT 1,
                updated_at REAL,
                PRIMARY KEY (agent_id, key),
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT,
                action TEXT NOT NULL,
                target_agent_id TEXT,
                details TEXT, -- JSON
                timestamp REAL,
                ip_address TEXT
            );

            CREATE TABLE IF NOT EXISTS controller_keys (
                id TEXT PRIMARY KEY DEFAULT 'default',
                private_key TEXT NOT NULL,
                public_key TEXT NOT NULL,
                algorithm TEXT DEFAULT 'RSA',
                key_size INTEGER DEFAULT 2048,
                created_at REAL,
                rotated_at REAL
            );

            CREATE INDEX IF NOT EXISTS idx_heartbeats_agent_time
                ON heartbeats(agent_id, timestamp DESC);

            CREATE INDEX IF NOT EXISTS idx_commands_agent_status
                ON commands(agent_id, status);

            CREATE INDEX IF NOT EXISTS idx_audit_timestamp
                ON audit_logs(timestamp DESC);

            CREATE TABLE IF NOT EXISTS enrollment_keys (
                key TEXT PRIMARY KEY,
                label TEXT DEFAULT '',
                created_at REAL NOT NULL,
                revoked INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS payloads (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                campaign TEXT DEFAULT '',
                tags TEXT DEFAULT '[]',
                target_os TEXT NOT NULL,
                target_arch TEXT DEFAULT '',
                level TEXT DEFAULT 'standard',
                config_yaml TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                payload_id TEXT NOT NULL,
                enrollment_key TEXT DEFAULT '',
                created_at REAL NOT NULL,
                artifacts TEXT DEFAULT '[]'
            );

            CREATE INDEX IF NOT EXISTS idx_payloads_created
                ON payloads(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_payloads_payload_id
                ON payloads(payload_id);
            CREATE INDEX IF NOT EXISTS idx_enrollment_keys_created
                ON enrollment_keys(created_at DESC);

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
            CREATE INDEX IF NOT EXISTS idx_carriers_payload_id
                ON carriers(payload_id);
            CREATE INDEX IF NOT EXISTS idx_carriers_created
                ON carriers(created_at DESC);
        """)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> FleetStorage:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # --- Agent Methods ---

    def register_agent(self, agent_id: str, data: dict[str, Any]) -> None:
        """Register or update an agent."""
        now = time.time()
        metadata = json.dumps(data.get("metadata", {}))

        with self._lock:
            try:
                self._conn.execute("BEGIN")
                # Check if exists to preserve created_at if updating
                exists = self._conn.execute(
                    "SELECT 1 FROM agents WHERE id = ?", (agent_id,)
                ).fetchone()

                if exists:
                    self._conn.execute(
                        """
                        UPDATE agents SET
                            name = ?, public_key = ?, status = ?, ip_address = ?,
                            hostname = ?, platform = ?, version = ?, metadata = ?,
                            last_seen_at = ?, enrollment_key = ?
                        WHERE id = ?
                    """,
                        (
                            data.get("name"),
                            data.get("public_key"),
                            data.get("status", "online"),
                            data.get("ip_address"),
                            data.get("hostname"),
                            data.get("platform"),
                            data.get("version"),
                            metadata,
                            now,
                            data.get("enrollment_key"),
                            agent_id,
                        ),
                    )
                else:
                    self._conn.execute(
                        """
                        INSERT INTO agents (
                            id, name, public_key, status, ip_address, hostname,
                            platform, version, metadata, created_at, last_seen_at, enrollment_key
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                        (
                            agent_id,
                            data.get("name"),
                            data.get("public_key"),
                            data.get("status", "online"),
                            data.get("ip_address"),
                            data.get("hostname"),
                            data.get("platform"),
                            data.get("version"),
                            metadata,
                            now,
                            now,
                            data.get("enrollment_key"),
                        ),
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("metadata"):
            try:
                d["metadata"] = json.loads(d["metadata"])
            except (json.JSONDecodeError, TypeError):
                d["metadata"] = {}
        return d

    def list_agents(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agents ORDER BY last_seen_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        agents = []
        for row in rows:
            d = dict(row)
            if d.get("metadata"):
                try:
                    d["metadata"] = json.loads(d["metadata"])
                except (json.JSONDecodeError, TypeError):
                    d["metadata"] = {}
            agents.append(d)
        return agents

    def update_agent_status(self, agent_id: str, status: str, ip: str | None = None) -> None:
        now = time.time()
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                if ip:
                    self._conn.execute(
                        "UPDATE agents SET status = ?, last_seen_at = ?, ip_address = ? "
                        "WHERE id = ?",
                        (status, now, ip, agent_id),
                    )
                else:
                    self._conn.execute(
                        "UPDATE agents SET status = ?, last_seen_at = ? WHERE id = ?",
                        (status, now, agent_id),
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # --- Heartbeat Methods ---

    def record_heartbeat(
        self,
        agent_id: str,
        metrics: dict[str, Any],
        ip: str | None = None,
        status: str = "ONLINE",
    ) -> None:
        now = time.time()
        metrics_json = json.dumps(metrics)
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "INSERT INTO heartbeats "
                    "(agent_id, timestamp, metrics, ip_address) VALUES (?, ?, ?, ?)",
                    (agent_id, now, metrics_json, ip),
                )
                # Also update agent last seen and status (inline to reuse the lock)
                if ip:
                    self._conn.execute(
                        "UPDATE agents SET status = ?, last_seen_at = ?, ip_address = ? "
                        "WHERE id = ?",
                        (status, now, ip, agent_id),
                    )
                else:
                    self._conn.execute(
                        "UPDATE agents SET status = ?, last_seen_at = ? WHERE id = ?",
                        (status, now, agent_id),
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_latest_heartbeat(self, agent_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM heartbeats WHERE agent_id = ? ORDER BY timestamp DESC LIMIT 1",
                (agent_id,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("metrics"):
            try:
                d["metrics"] = json.loads(d["metrics"])
            except (json.JSONDecodeError, TypeError):
                d["metrics"] = {}
        return d

    # --- Command Methods ---

    def create_command(
        self,
        cmd_id: str,
        agent_id: str,
        type_: str,
        payload: dict[str, Any],
        priority: str = "medium",
    ) -> None:
        now = time.time()
        payload_json = json.dumps(payload)
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    """
                    INSERT INTO commands (id, agent_id, type, payload, status, priority, created_at)
                    VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                    (cmd_id, agent_id, type_, payload_json, priority, now),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_pending_commands(self, agent_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Get pending commands for an agent, ordered by priority and time.

        Returns dicts with both ``type`` (DB column) and ``action`` (Command dataclass)
        keys so callers can use either name safely.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM commands
                WHERE agent_id = ? AND status = 'pending'
                ORDER BY
                    CASE priority
                        WHEN 'high' THEN 1
                        WHEN 'medium' THEN 2
                        WHEN 'low' THEN 3
                        ELSE 4
                    END ASC,
                    created_at ASC
                LIMIT ?
            """,
                (agent_id, limit),
            ).fetchall()

        commands = []
        for row in rows:
            d = dict(row)
            if d.get("payload"):
                try:
                    d["payload"] = json.loads(d["payload"])
                except (json.JSONDecodeError, TypeError):
                    d["payload"] = {}
            # Provide both 'type' (DB column) and 'action' (Command dataclass) for compatibility
            if "type" in d and "action" not in d:
                d["action"] = d["type"]
            commands.append(d)
        return commands

    def update_command_status(
        self,
        cmd_id: str,
        status: str,
        response: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        now = time.time()
        update_fields = ["status = ?"]
        params: list[Any] = [status]

        if status == "sent":
            update_fields.append("sent_at = ?")
            params.append(now)
        elif status in ("completed", "failed"):
            update_fields.append("completed_at = ?")
            params.append(now)

        if response:
            update_fields.append("response = ?")
            params.append(json.dumps(response))

        if error:
            update_fields.append("error_message = ?")
            params.append(error)

        params.append(cmd_id)

        sql = f"UPDATE commands SET {', '.join(update_fields)} WHERE id = ?"
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(sql, params)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_command(self, cmd_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM commands WHERE id = ?", (cmd_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("payload"):
            try:
                d["payload"] = json.loads(d["payload"])
            except (json.JSONDecodeError, TypeError):
                d["payload"] = {}
        if d.get("response"):
            try:
                d["response"] = json.loads(d["response"])
            except (json.JSONDecodeError, TypeError):
                d["response"] = {}
        # Provide 'action' alias for 'type' column
        if "type" in d and "action" not in d:
            d["action"] = d["type"]
        return d

    def list_commands(
        self, agent_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        params: tuple[Any, ...]
        if agent_id:
            sql = (
                "SELECT * FROM commands WHERE agent_id = ? "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?"
            )
            params = (agent_id, limit, offset)
        else:
            sql = "SELECT * FROM commands ORDER BY created_at DESC LIMIT ? OFFSET ?"
            params = (limit, offset)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        commands = []
        for row in rows:
            d = dict(row)
            if d.get("payload"):
                try:
                    d["payload"] = json.loads(d["payload"])
                except (json.JSONDecodeError, TypeError):
                    d["payload"] = {}
            if d.get("response"):
                try:
                    d["response"] = json.loads(d["response"])
                except (json.JSONDecodeError, TypeError):
                    d["response"] = {}
            # Provide 'action' alias for 'type' column
            if "type" in d and "action" not in d:
                d["action"] = d["type"]
            commands.append(d)
        return commands

    # --- Token Methods ---

    def create_token(
        self, agent_id: str, token_hash: str, jti: str, expires_at: float
    ) -> int | None:
        now = time.time()
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                cursor = self._conn.execute(
                    """
                    INSERT INTO agent_tokens
                        (agent_id, token_hash, token_jti, issued_at, expires_at)
                    VALUES (?, ?, ?, ?, ?)
                """,
                    (agent_id, token_hash, jti, now, expires_at),
                )
                self._conn.execute("COMMIT")
                return cursor.lastrowid
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def create_tokens_batch(self, entries: list[tuple[str, str, str, float]]) -> None:
        """Persist multiple token JTIs atomically in a single transaction.

        Each entry is a tuple of ``(agent_id, token_hash, jti, expires_at)``.
        Either all rows are inserted or none are.
        """
        now = time.time()
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                for agent_id, token_hash, jti, expires_at in entries:
                    self._conn.execute(
                        """
                        INSERT INTO agent_tokens
                            (agent_id, token_hash, token_jti, issued_at, expires_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (agent_id, token_hash, jti, now, expires_at),
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def revoke_token(self, jti: str) -> None:
        now = time.time()
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                self._conn.execute(
                    "UPDATE agent_tokens SET revoked_at = ? WHERE token_jti = ?", (now, jti)
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def is_token_revoked(self, jti: str) -> bool:
        """Check if a token JTI is revoked.

        Returns True if the JTI is unknown (not in DB) or explicitly revoked.
        Returns False only if the JTI exists and has not been revoked.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT revoked_at FROM agent_tokens WHERE token_jti = ?", (jti,)
            ).fetchone()
        if row is None:
            # Unknown JTI — treat as revoked to prevent forged JTIs
            return True
        # Row exists: revoked if revoked_at is set
        return row[0] is not None

    # --- Controller Keys Methods ---

    def _encrypt_private_key(self, private_key: str) -> str:
        """Encrypt a private key string if a passphrase is configured.

        Uses a random 16-byte salt prepended to the ciphertext (base64-encoded
        as ``<b64salt>$<fernet_token>``) so that each encryption produces unique
        output even for the same passphrase.
        """
        if not self._key_passphrase:
            return private_key
        try:
            import base64 as _b64

            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

            salt = os.urandom(16)
            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480_000)
            key = Fernet(_b64.urlsafe_b64encode(kdf.derive(self._key_passphrase.encode())))
            token = key.encrypt(private_key.encode()).decode("ascii")
            salt_b64 = _b64.b64encode(salt).decode("ascii")
            return f"{salt_b64}${token}"
        except ImportError:
            raise ImportError(
                "SECURITY: 'cryptography' package is required to encrypt private "
                "keys before storage. Refusing to store plaintext keys. "
                "Install the package: pip install cryptography"
            ) from None

    def _decrypt_private_key(self, encrypted_key: str) -> str:
        """Decrypt a private key string if a passphrase is configured.

        Supports both the new ``<b64salt>$<fernet_token>`` format and the
        legacy deterministic-salt format for backward compatibility.
        """
        if not self._key_passphrase:
            return encrypted_key
        # If the key looks like a PEM key already, it was stored before encryption
        # was enabled — return as-is (backward compatible).
        if encrypted_key.startswith("-----BEGIN"):
            return encrypted_key
        try:
            import base64 as _b64
            import hashlib

            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

            # New format: "<b64salt>$<fernet_token>"
            if "$" in encrypted_key:
                salt_b64, token = encrypted_key.split("$", 1)
                salt = _b64.b64decode(salt_b64)
            else:
                # Legacy deterministic salt for keys encrypted before this fix
                salt = hashlib.sha256(self._key_passphrase.encode()).digest()[:16]
                token = encrypted_key

            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480_000)
            key = Fernet(_b64.urlsafe_b64encode(kdf.derive(self._key_passphrase.encode())))
            return key.decrypt(token.encode()).decode("utf-8")
        except ImportError:
            raise ImportError(
                "SECURITY: 'cryptography' package is required to decrypt private "
                "keys. Install the package: pip install cryptography"
            ) from None
        except Exception as exc:
            logger.error("Failed to decrypt private key (details omitted for security)")
            raise ValueError("Private key decryption failed") from exc

    def save_controller_keys(
        self,
        private_key: str,
        public_key: str,
        key_id: str = "default",
        algorithm: str = "RSA",
        key_size: int = 2048,
    ) -> None:
        """Save or update controller RSA keys.

        Args:
            private_key: PEM-encoded private key string
            public_key: PEM-encoded public key string
            key_id: Key identifier (default: 'default')
            algorithm: Key algorithm (default: 'RSA')
            key_size: Key size in bits (default: 2048)
        """
        now = time.time()
        stored_private_key = self._encrypt_private_key(private_key)

        with self._lock:
            try:
                self._conn.execute("BEGIN")
                exists = self._conn.execute(
                    "SELECT 1 FROM controller_keys WHERE id = ?", (key_id,)
                ).fetchone()

                if exists:
                    self._conn.execute(
                        """
                        UPDATE controller_keys SET
                            private_key = ?, public_key = ?, algorithm = ?,
                            key_size = ?, rotated_at = ?
                        WHERE id = ?
                    """,
                        (stored_private_key, public_key, algorithm, key_size, now, key_id),
                    )
                    logger.info("Controller keys rotated for key_id: %s", key_id)
                else:
                    self._conn.execute(
                        """
                        INSERT INTO controller_keys
                            (id, private_key, public_key, algorithm, key_size, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """,
                        (key_id, stored_private_key, public_key, algorithm, key_size, now),
                    )
                    logger.info("Controller keys saved for key_id: %s", key_id)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_controller_keys(self, key_id: str = "default") -> dict[str, Any] | None:
        """Retrieve controller keys by key_id.

        Returns:
            Dict with private_key, public_key, algorithm, key_size, created_at, rotated_at
            or None if no keys found.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM controller_keys WHERE id = ?", (key_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        # Decrypt private key if encryption is configured
        if d.get("private_key"):
            d["private_key"] = self._decrypt_private_key(d["private_key"])
        return d

    # --- Enrollment key methods ---

    def create_enrollment_key(self, key: str | None = None, label: str = "") -> dict[str, Any]:
        """Create (or upsert) an enrollment key and return its record."""
        key_value = (key or secrets.token_urlsafe(24)).strip()
        if not key_value:
            raise ValueError("enrollment key must not be empty")
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO enrollment_keys (key, label, created_at, revoked) "
                "VALUES (?, ?, ?, 0) "
                "ON CONFLICT(key) DO UPDATE SET label = excluded.label, revoked = 0",
                (key_value, label, now),
            )
        return {
            "key": key_value,
            "label": label,
            "created_at": now,
            "revoked": False,
        }

    def list_enrollment_keys(self, include_revoked: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM enrollment_keys"
        if not include_revoked:
            sql += " WHERE revoked = 0"
        sql += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["revoked"] = bool(d.get("revoked"))
            result.append(d)
        return result

    def revoke_enrollment_key(self, key: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE enrollment_keys SET revoked = 1 WHERE key = ?", (key,)
            )
        return cursor.rowcount > 0

    def validate_enrollment_key(self, key: str) -> bool:
        if not key:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT revoked FROM enrollment_keys WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return False
        return not bool(row["revoked"])

    def seed_enrollment_keys(self, keys: list[dict[str, Any]]) -> int:
        """Insert configured enrollment keys that are not already stored."""
        added = 0
        for entry in keys or []:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key", "")).strip()
            if not key:
                continue
            label = str(entry.get("label", ""))
            created_at = float(entry.get("created_at") or time.time())
            revoked = 1 if entry.get("revoked", False) else 0
            with self._lock:
                exists = self._conn.execute(
                    "SELECT 1 FROM enrollment_keys WHERE key = ?", (key,)
                ).fetchone()
                if exists:
                    continue
                self._conn.execute(
                    "INSERT INTO enrollment_keys (key, label, created_at, revoked) "
                    "VALUES (?, ?, ?, ?)",
                    (key, label, created_at, revoked),
                )
                added += 1
        return added

    # --- Agent tag helpers ---

    def get_agent_tags(self, agent_id: str) -> list[str]:
        agent = self.get_agent(agent_id)
        if not agent:
            return []
        meta = agent.get("metadata") or {}
        tags = meta.get("tags", []) if isinstance(meta, dict) else []
        return [str(t) for t in tags] if isinstance(tags, list) else []

    def set_agent_tags(
        self,
        agent_id: str,
        tags: list[str],
        campaign: str | None = None,
        payload_id: str | None = None,
    ) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT metadata FROM agents WHERE id = ?", (agent_id,)
            ).fetchone()
            if row is None:
                return False
            try:
                metadata = json.loads(row["metadata"]) if row["metadata"] else {}
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            metadata["tags"] = [str(t) for t in tags]
            if campaign is not None:
                metadata["campaign"] = campaign
            if payload_id is not None:
                metadata["payload_id"] = payload_id
            self._conn.execute(
                "UPDATE agents SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), agent_id),
            )
        return True

    # --- Payload manifest methods ---

    def create_payload(self, data: dict[str, Any]) -> str:
        payload_id = str(data.get("id") or uuid4().hex)
        now = float(data.get("created_at") or time.time())
        tags = data.get("tags", [])
        artifacts = data.get("artifacts", [])
        with self._lock:
            self._conn.execute(
                "INSERT INTO payloads (id, name, campaign, tags, target_os, "
                "target_arch, level, config_yaml, config_hash, payload_id, "
                "enrollment_key, created_at, artifacts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    payload_id,
                    str(data.get("name", "unnamed")),
                    str(data.get("campaign", "")),
                    json.dumps(tags if isinstance(tags, list) else []),
                    str(data.get("target_os", "linux")),
                    str(data.get("target_arch", "")),
                    str(data.get("level", "standard")),
                    str(data.get("config_yaml", "")),
                    str(data.get("config_hash", "")),
                    str(data.get("payload_id") or payload_id),
                    str(data.get("enrollment_key", "")),
                    now,
                    json.dumps(artifacts if isinstance(artifacts, list) else []),
                ),
            )
        return payload_id

    def _parse_payload_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("tags", "artifacts"):
            if d.get(key):
                try:
                    d[key] = json.loads(d[key])
                except (json.JSONDecodeError, TypeError):
                    d[key] = []
            else:
                d[key] = []
        return d

    def get_payload(self, identifier: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM payloads WHERE id = ? OR payload_id = ? LIMIT 1",
                (identifier, identifier),
            ).fetchone()
        return self._parse_payload_row(row) if row else None

    def list_payloads(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM payloads ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._parse_payload_row(row) for row in rows]

    def update_payload_artifacts(self, identifier: str, artifacts: list[dict[str, Any]]) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE payloads SET artifacts = ? WHERE id = ? OR payload_id = ?",
                (
                    json.dumps(artifacts if isinstance(artifacts, list) else []),
                    identifier,
                    identifier,
                ),
            )
        return cursor.rowcount > 0

    def delete_payload(self, identifier: str) -> dict[str, Any] | None:
        payload = self.get_payload(identifier)
        if payload is None:
            return None
        with self._lock:
            self._conn.execute("DELETE FROM payloads WHERE id = ?", (payload["id"],))
        return payload

    # --- Carrier manifest methods ---

    def create_carrier(self, data: dict[str, Any]) -> str:
        carrier_id = str(data.get("id") or uuid4().hex)
        now = float(data.get("created_at") or time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO carriers (id, payload_id, name, mode, carrier_type, "
                "original_name, carrier_path, launcher_path, carrier_sha256, "
                "payload_sha256, payload_size, capacity_used, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    carrier_id,
                    str(data.get("payload_id", "")),
                    str(data.get("name", "carrier")),
                    str(data.get("mode", "trailer")),
                    str(data.get("carrier_type", "image")),
                    str(data.get("original_name", "")),
                    str(data.get("carrier_path", "")),
                    str(data.get("launcher_path", "")),
                    str(data.get("carrier_sha256", "")),
                    str(data.get("payload_sha256", "")),
                    int(data.get("payload_size", 0) or 0),
                    float(data.get("capacity_used", 0) or 0),
                    now,
                ),
            )
        return carrier_id

    def get_carrier(self, identifier: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM carriers WHERE id = ? OR payload_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (identifier, identifier),
            ).fetchone()
        return dict(row) if row else None

    def list_carriers(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM carriers ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (int(limit), int(offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_carrier(self, identifier: str) -> dict[str, Any] | None:
        carrier = self.get_carrier(identifier)
        if carrier is None:
            return None
        with self._lock:
            self._conn.execute("DELETE FROM carriers WHERE id = ?", (carrier["id"],))
        return carrier

    def delete_controller_keys(self, key_id: str = "default") -> bool:
        """Delete controller keys by key_id.

        Returns:
            True if deleted, False if not found.
        """
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                cursor = self._conn.execute("DELETE FROM controller_keys WHERE id = ?", (key_id,))
                self._conn.execute("COMMIT")
                return cursor.rowcount > 0
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
