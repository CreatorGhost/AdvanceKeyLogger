"""Per-agent timeline API."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from dashboard.routes.fleet_dashboard_api import get_current_user_api

router = APIRouter(tags=["agent_dashboard"])


@router.get("/agents/{agent_id}/timeline")
async def agent_timeline(
    agent_id: str,
    request: Request,
    since: float | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    """Merge captures, harvest items and command results for an agent."""
    events: list[dict[str, Any]] = []

    def _load_storage_events() -> list[dict[str, Any]]:
        storage = getattr(request.app.state, "sqlite_storage", None)
        close_after = False
        if storage is None:
            from storage.sqlite_storage import SQLiteStorage

            db_path = (
                (getattr(request.app.state, "config", {}) or {})
                .get("storage", {})
                .get("sqlite_path", "./data/captures.db")
            )
            storage = SQLiteStorage(str(db_path))
            close_after = True
        out: list[dict[str, Any]] = []
        try:
            clauses = ["agent_id = ?"]
            params: list[Any] = [agent_id]
            if since is not None:
                clauses.append("timestamp > ?")
                params.append(since)
            params.append(limit)
            rows = storage.execute_query(
                "SELECT id, type, data, file_path, timestamp FROM captures "
                f"WHERE {' AND '.join(clauses)} ORDER BY timestamp DESC LIMIT ?",
                params,
            )
            for row_id, row_type, data_val, file_path, ts in rows:
                data_text = data_val if isinstance(data_val, str) else str(data_val)
                out.append(
                    {
                        "kind": "capture",
                        "id": row_id,
                        "type": row_type,
                        "timestamp": ts,
                        "data": data_text[:500],
                        "file_path": file_path or "",
                    }
                )
            harvest_rows = storage.get_harvest(agent_id=agent_id, limit=limit)
            for item in harvest_rows:
                ts = float(item.get("created_at") or 0)
                if since is not None and ts <= since:
                    continue
                out.append(
                    {
                        "kind": "harvest",
                        "id": item.get("id"),
                        "type": item.get("harvest_type"),
                        "timestamp": ts,
                        "data": item.get("data"),
                    }
                )
        finally:
            if close_after:
                storage.close()
        return out

    try:
        events.extend(await asyncio.to_thread(_load_storage_events))
    except Exception as exc:
        raise HTTPException(500, f"Failed to load agent timeline: {exc}") from exc

    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is not None:
        for cmd in controller.get_agent_commands(agent_id):
            ts = cmd.completed_at or cmd.timestamp
            if since is not None and float(ts) <= since:
                continue
            result = cmd.result
            if isinstance(result, dict) and "success" in result and "result" in result:
                result = result.get("result")
            events.append(
                {
                    "kind": "command",
                    "id": cmd.command_id,
                    "type": cmd.action,
                    "timestamp": ts,
                    "status": cmd.status.name,
                    "result": result,
                    "error": cmd.error_message,
                }
            )

    events.sort(key=lambda e: float(e.get("timestamp") or 0), reverse=True)
    events = events[:limit]
    counts: dict[str, int] = {}
    for event in events:
        counts[event["kind"]] = counts.get(event["kind"], 0) + 1
    return {
        "agent_id": agent_id,
        "events": events,
        "total": len(events),
        "counts": counts,
    }
