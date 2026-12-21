"""REST API routes for dashboard data."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from dashboard.auth import get_current_user

logger = logging.getLogger(__name__)


def _get_db_path(request: Request) -> Path:
    """Get the SQLite DB path from app state or fall back to default."""
    storage = getattr(request.app.state, "sqlite_storage", None)
    if storage is not None and hasattr(storage, "db_path"):
        return Path(storage.db_path)
    return Path("data/captures.db")


def _get_screenshots_dir(request: Request) -> Path:
    """Resolve the screenshots directory from the configured data dir."""
    cfg = getattr(request.app.state, "config", None) or {}
    if isinstance(cfg, dict):
        general = cfg.get("general") or {}
        if isinstance(general, dict) and general.get("data_dir"):
            return Path(str(general["data_dir"])) / "screenshots"
    return Path("data/screenshots")


try:
    import psutil

    _proc = psutil.Process(os.getpid())
except ImportError:
    psutil = None  # type: ignore[assignment]
    _proc = None

api_router = APIRouter(tags=["api"])

_start_time = time.time()

# Cached storage size calculation (30-second TTL to avoid rglob on every call)
_storage_cache: dict[str, Any] = {"value": 0, "ts": 0.0}
_STORAGE_CACHE_TTL = 30.0


def _calc_storage_cached() -> int:
    now = time.time()
    if now - _storage_cache["ts"] < _STORAGE_CACHE_TTL:
        return int(_storage_cache["value"])
    data_dir = Path("data")
    if data_dir.exists():
        total = sum(f.stat().st_size for f in data_dir.rglob("*") if f.is_file())
    else:
        total = 0
    _storage_cache["value"] = total
    _storage_cache["ts"] = now
    return total


# Allowed capture types for whitelisting
_ALLOWED_CAPTURE_TYPES = {
    "audio",
    "clipboard",
    "keystroke",
    "mouse",
    "raw_payload",
    "screenshot",
    "unknown",
    "window",
}


def _require_api_auth(request: Request) -> None:
    """Raise 401 if not authenticated."""
    if get_current_user(request) is None:
        raise HTTPException(status_code=401, detail="Not authenticated")


@api_router.get("/health")
async def health() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok", "timestamp": datetime.now().isoformat()}


@api_router.get("/status")
async def system_status(request: Request) -> dict[str, Any]:
    """System status overview."""
    _require_api_auth(request)

    uptime = time.time() - _start_time
    hours, remainder = divmod(int(uptime), 3600)
    minutes, seconds = divmod(remainder, 60)

    # CPU / memory (safely degraded when psutil unavailable)
    cpu_pct = 0.0
    mem_mb = 0.0
    if _proc is not None:
        cpu_pct = await asyncio.to_thread(_proc.cpu_percent, 0.1)
        mem_mb = round(_proc.memory_info().rss / 1024 / 1024, 1)

    # Check storage (offload blocking rglob + stat to thread, cached 30s)
    storage_used = await asyncio.to_thread(_calc_storage_cached)

    # Check SQLite — reuse app-state instance if available
    db_path = _get_db_path(request)
    db_size = db_path.stat().st_size if db_path.exists() else 0
    pending_count = 0
    total_count = 0

    def _query_counts() -> tuple[int, int]:
        db = getattr(request.app.state, "sqlite_storage", None)
        if db is None:
            if not db_path.exists():
                return 0, 0
            from storage.sqlite_storage import SQLiteStorage

            with SQLiteStorage(str(db_path)) as db:
                return db.count_pending(), db.count_total()
        return db.count_pending(), db.count_total()

    with contextlib.suppress(Exception):
        pending_count, total_count = await asyncio.to_thread(_query_counts)

    return {
        "uptime": f"{hours}h {minutes}m {seconds}s",
        "uptime_seconds": int(uptime),
        "system": {
            "cpu_percent": cpu_pct,
            "memory_mb": mem_mb,
        },
        "storage": {
            "data_dir_bytes": storage_used,
            "data_dir_mb": round(storage_used / 1024 / 1024, 2),
            "db_size_bytes": db_size,
            "db_size_mb": round(db_size / 1024 / 1024, 2),
        },
        "captures": {
            "total": total_count,
            "pending": pending_count,
            "sent": total_count - pending_count,
        },
    }


@api_router.get("/captures")
async def list_captures(
    request: Request,
    capture_type: str | None = Query(None),
    agent_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """List captured data from SQLite."""
    _require_api_auth(request)

    # Validate capture_type against whitelist to prevent unexpected values
    if capture_type is not None and capture_type not in _ALLOWED_CAPTURE_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid capture_type: {capture_type}")

    db_path = _get_db_path(request)
    if not db_path.exists():
        return {"items": [], "total": 0, "limit": limit, "offset": offset}

    def _fetch_captures() -> tuple[int, list[dict[str, Any]]]:
        db = getattr(request.app.state, "sqlite_storage", None)
        close_after = False
        if db is None:
            from storage.sqlite_storage import SQLiteStorage

            db = SQLiteStorage(str(db_path))
            close_after = True
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if capture_type:
                clauses.append("type = ?")
                params.append(capture_type)
            if agent_id:
                clauses.append("agent_id = ?")
                params.append(agent_id)
            where_clause = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            count_rows = db.execute_query(f"SELECT COUNT(*) FROM captures{where_clause}", params)
            total_c = int(count_rows[0][0]) if count_rows else 0
            rows = db.execute_query(
                "SELECT id, type, data, timestamp, sent, agent_id "
                f"FROM captures{where_clause} "
                "ORDER BY timestamp DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
            items_out: list[dict[str, Any]] = []
            for row in rows:
                row_id, row_type, data_val, row_timestamp, sent, row_agent = row
                data_text = data_val[:500] if isinstance(data_val, str) else str(data_val)[:500]
                window_title = ""
                window_app = ""
                if isinstance(data_val, str):
                    stripped = data_val.strip()
                    if stripped.startswith("{") and stripped.endswith("}"):
                        try:
                            parsed = json.loads(stripped)
                        except (json.JSONDecodeError, TypeError):
                            parsed = None
                        if (
                            isinstance(parsed, dict)
                            and "text" in parsed
                            and ("window_title" in parsed or "window_app" in parsed)
                        ):
                            data_text = str(parsed.get("text", ""))[:500]
                            window_title = str(parsed.get("window_title", ""))
                            window_app = str(parsed.get("window_app", ""))
                item: dict[str, Any] = {
                    "id": row_id,
                    "capture_type": row_type,
                    "data": data_text,
                    "timestamp": (
                        datetime.fromtimestamp(row_timestamp).isoformat() if row_timestamp else None
                    ),
                    "status": "sent" if sent else "pending",
                    "agent_id": row_agent or "",
                }
                if window_title or window_app:
                    item["window_title"] = window_title
                    item["window_app"] = window_app
                items_out.append(item)
            return total_c, items_out
        finally:
            if close_after:
                db.close()

    try:
        total, items = await asyncio.to_thread(_fetch_captures)
    except Exception as exc:
        logger.error("Failed to list captures: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to retrieve captures") from exc

    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api_router.get("/screenshots")
async def list_screenshots(
    request: Request,
    agent_id: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    """List available screenshots."""
    _require_api_auth(request)

    def _list_screenshots_sync() -> dict[str, Any]:
        screenshot_dir = _get_screenshots_dir(request)
        if not screenshot_dir.exists():
            return {"screenshots": [], "total": 0}

        agent_map: dict[str, str] = {}
        db_path = _get_db_path(request)
        if db_path.exists():
            db = getattr(request.app.state, "sqlite_storage", None)
            close_after = False
            if db is None:
                from storage.sqlite_storage import SQLiteStorage

                db = SQLiteStorage(str(db_path))
                close_after = True
            try:
                rows = db.execute_query(
                    "SELECT file_path, agent_id FROM captures "
                    "WHERE type = 'screenshot' AND file_path != ''"
                )
                for row in rows:
                    fp, aid = row
                    if fp:
                        filename = Path(str(fp).replace("\\", "/")).name
                        agent_map[filename] = str(aid or "")
            except Exception:
                logger.debug("Failed to load screenshot agent map", exc_info=True)
            finally:
                if close_after:
                    db.close()

        files = sorted(
            screenshot_dir.glob("*.png"),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        if agent_id:
            files = [f for f in files if agent_map.get(f.name) == agent_id]
        total = len(files)
        files = files[:limit]

        screenshots = []
        for f in files:
            stat = f.stat()
            screenshots.append(
                {
                    "filename": f.name,
                    "path": f"/api/screenshots/{f.name}",
                    "size_bytes": stat.st_size,
                    "size_kb": round(stat.st_size / 1024, 1),
                    "timestamp": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "agent_id": agent_map.get(f.name, ""),
                }
            )

        return {"screenshots": screenshots, "total": total}

    return await asyncio.to_thread(_list_screenshots_sync)


@api_router.get("/screenshots/{filename}")
async def get_screenshot(request: Request, filename: str) -> Any:
    """Serve a screenshot file."""
    _require_api_auth(request)

    def _resolve_screenshot_path() -> Path:
        """Resolve and validate the screenshot path (sync filesystem I/O)."""
        # Define the allowed screenshots directory (resolve to absolute path)
        screenshots_dir = _get_screenshots_dir(request).resolve()

        # Construct the requested path and resolve it
        try:
            requested_path = (screenshots_dir / filename).resolve()
        except (ValueError, OSError):
            raise HTTPException(status_code=400, detail="Invalid filename") from None

        # Security check: ensure resolved path is within screenshots directory
        try:
            requested_path.relative_to(screenshots_dir)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid filename") from None

        # Additional checks for safety — reject symlinks to prevent traversal via symlink
        if not requested_path.exists():
            raise HTTPException(status_code=404, detail="Screenshot not found")

        if requested_path.is_symlink():
            raise HTTPException(status_code=400, detail="Invalid filename")

        if not requested_path.is_file():
            raise HTTPException(status_code=400, detail="Invalid filename")

        return requested_path

    requested_path = await asyncio.to_thread(_resolve_screenshot_path)

    from fastapi.responses import FileResponse

    return FileResponse(str(requested_path), media_type="image/png")


@api_router.get("/analytics/activity")
async def activity_data(
    request: Request,
    agent_id: str | None = Query(None),
) -> dict[str, Any]:
    """Activity heatmap data (hour x day-of-week)."""
    _require_api_auth(request)

    db_path = _get_db_path(request)
    if not db_path.exists():
        return {"heatmap": [[0] * 24 for _ in range(7)], "total_events": 0}

    heatmap = [[0] * 24 for _ in range(7)]
    total = 0

    def _build_heatmap() -> tuple[list[list[int]], int]:
        h = [[0] * 24 for _ in range(7)]
        t = 0
        db = getattr(request.app.state, "sqlite_storage", None)
        close_after = False
        if db is None:
            from storage.sqlite_storage import SQLiteStorage

            db = SQLiteStorage(str(db_path))
            close_after = True
        try:
            rows = db.get_pending(limit=10000, agent_id=agent_id)
            for row in rows:
                t += 1
                ts_val = row.get("timestamp")
                if ts_val:
                    try:
                        ts = datetime.fromtimestamp(float(ts_val))
                        h[ts.weekday()][ts.hour] += 1
                    except (ValueError, TypeError, OSError):
                        pass
        finally:
            if close_after:
                db.close()
        return h, t

    try:
        heatmap, total = await asyncio.to_thread(_build_heatmap)
    except Exception:
        logger.warning("Failed to load activity data from storage", exc_info=True)

    return {"heatmap": heatmap, "total_events": total}


@api_router.get("/analytics/summary")
async def analytics_summary(
    request: Request,
    agent_id: str | None = Query(None),
) -> dict[str, Any]:
    """Summary analytics."""
    _require_api_auth(request)

    db_path = _get_db_path(request)
    stats: dict[str, Any] = {
        "total_captures": 0,
        "pending": 0,
        "sent": 0,
        "capture_types": {},
        "screenshots_count": 0,
        "db_size_mb": 0,
    }

    def _build_summary() -> None:
        if not db_path.exists():
            return
        db = getattr(request.app.state, "sqlite_storage", None)
        close_after = False
        if db is None:
            from storage.sqlite_storage import SQLiteStorage

            db = SQLiteStorage(str(db_path))
            close_after = True
        try:
            if agent_id:
                stats["total_captures"] = db.count_captures(agent_id=agent_id)
                pending_rows = db.execute_query(
                    "SELECT COUNT(*) FROM captures WHERE sent = 0 AND agent_id = ?",
                    (agent_id,),
                )
                stats["pending"] = int(pending_rows[0][0]) if pending_rows else 0
            else:
                stats["total_captures"] = db.count_total()
                stats["pending"] = db.count_pending()
            stats["sent"] = stats["total_captures"] - stats["pending"]
            type_rows = db.execute_query(
                "SELECT type, COUNT(*) FROM captures"
                + (" WHERE agent_id = ?" if agent_id else "")
                + " GROUP BY type",
                (agent_id,) if agent_id else (),
            )
            stats["capture_types"] = {str(t): int(c) for t, c in type_rows}
        finally:
            if close_after:
                db.close()
        stats["db_size_mb"] = round(db_path.stat().st_size / 1024 / 1024, 2)
        if agent_id:
            stats["screenshots_count"] = int(stats["capture_types"].get("screenshot", 0))
        else:
            screenshot_dir = Path("data/screenshots")
            if screenshot_dir.exists():
                stats["screenshots_count"] = len(list(screenshot_dir.glob("*.png")))

    try:
        await asyncio.to_thread(_build_summary)
    except Exception:
        logger.warning("Failed to load analytics summary from storage", exc_info=True)

    return stats


@api_router.get("/agents")
async def list_agents(request: Request) -> dict[str, Any]:
    """Return distinct agent ids from captures and fleet state."""
    _require_api_auth(request)
    ids: set[str] = set()
    details: list[dict[str, Any]] = []

    db_path = _get_db_path(request)
    if db_path.exists():

        def _capture_agents() -> list[str]:
            db = getattr(request.app.state, "sqlite_storage", None)
            close_after = False
            if db is None:
                from storage.sqlite_storage import SQLiteStorage

                db = SQLiteStorage(str(db_path))
                close_after = True
            try:
                return db.get_distinct_agents()
            finally:
                if close_after:
                    db.close()

        try:
            capture_agents = await asyncio.to_thread(_capture_agents)
            for aid in capture_agents:
                ids.add(aid)
                details.append({"agent_id": aid, "source": "captures"})
        except Exception:
            logger.debug("Failed to load capture agents", exc_info=True)

    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is not None:
        for agent in controller.get_all_agents():
            ids.add(agent.agent_id)
            details.append(
                {
                    "agent_id": agent.agent_id,
                    "source": "fleet",
                    "hostname": agent.hostname,
                    "platform": agent.platform,
                    "status": agent.status.name,
                    "campaign": agent.campaign,
                    "payload_id": agent.payload_id,
                }
            )

    return {"agents": sorted(ids), "details": details}


_SENSITIVE_CONFIG_KEYS = {"jwt_secret", "secret_key", "password", "api_key", "token", "private_key"}


@api_router.get("/config")
async def get_config(request: Request) -> dict[str, Any]:
    """Get current configuration (sensitive values redacted)."""
    _require_api_auth(request)
    try:
        from config.settings import Settings

        def _load_settings() -> dict[str, Any]:
            settings = Settings()
            return settings.as_dict()

        raw = await asyncio.to_thread(_load_settings)
        return {"config": _redact_sensitive(raw)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Failed to load config: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to load configuration") from exc


def _redact_sensitive(obj: Any, _depth: int = 0) -> Any:
    """Recursively redact values whose keys look sensitive."""
    if _depth > 10:
        return obj
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            if any(s in k.lower() for s in _SENSITIVE_CONFIG_KEYS):
                result[k] = "***REDACTED***"
            else:
                result[k] = _redact_sensitive(v, _depth + 1)
        return result
    if isinstance(obj, list):
        return [_redact_sensitive(item, _depth + 1) for item in obj]
    return obj


@api_router.get("/modules")
async def list_modules(request: Request) -> dict[str, Any]:
    """List registered capture and transport modules."""
    _require_api_auth(request)

    capture_modules = []
    transport_modules = []

    try:
        from capture import _CAPTURE_REGISTRY

        for name, cls in _CAPTURE_REGISTRY.items():
            capture_modules.append(
                {
                    "name": name,
                    "class": cls.__name__,
                    "module": cls.__module__,
                }
            )
    except Exception:
        logger.warning("Failed to load capture module registry", exc_info=True)

    try:
        from transport import _TRANSPORT_REGISTRY

        for name, transport_cls in _TRANSPORT_REGISTRY.items():
            transport_modules.append(
                {
                    "name": name,
                    "class": transport_cls.__name__,
                    "module": transport_cls.__module__,
                }
            )
    except Exception:
        logger.warning("Failed to load transport module registry", exc_info=True)

    return {
        "capture_modules": capture_modules,
        "transport_modules": transport_modules,
    }
