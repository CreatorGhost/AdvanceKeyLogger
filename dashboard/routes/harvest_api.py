"""Dashboard API for harvested credentials/keys/browser data."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from dashboard.routes.fleet_dashboard_api import get_current_user_api
from fleet.controller import CommandPriority

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/harvest", tags=["harvest_dashboard"])

_REDACT_KEYS = {"content", "password", "value"}


class TriggerRequest(BaseModel):
    agent_id: str
    sources: list[str] | None = None


def _storage(request: Request):
    storage = getattr(request.app.state, "sqlite_storage", None)
    if storage is not None:
        return storage, False
    from storage.sqlite_storage import SQLiteStorage

    db_path = (
        (getattr(request.app.state, "config", {}) or {})
        .get("storage", {})
        .get("sqlite_path", "./data/captures.db")
    )
    return SQLiteStorage(str(db_path)), True


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if k in _REDACT_KEYS else _redact_value(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(v) for v in value]
    return value


@router.get("/items")
async def list_harvest_items(
    request: Request,
    agent_id: str | None = Query(None),
    type: str | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    redact: bool = Query(False),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage, close_after = _storage(request)

    def _fetch() -> tuple[int, list[dict[str, Any]]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if type:
            clauses.append("harvest_type = ?")
            params.append(type)
        if q:
            clauses.append("data LIKE ? ESCAPE '\\'")
            params.append(f"%{_escape_like(q)}%")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            count_rows = storage.execute_query(f"SELECT COUNT(*) FROM harvest_items{where}", params)
            total = int(count_rows[0][0]) if count_rows else 0
            rows = storage.execute_query(
                "SELECT id, agent_id, harvest_type, data, created_at "
                f"FROM harvest_items{where} "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
            items: list[dict[str, Any]] = []
            for row in rows:
                item: dict[str, Any] = {
                    "id": row[0],
                    "agent_id": row[1],
                    "harvest_type": row[2],
                    "created_at": row[4],
                }
                try:
                    data = json.loads(row[3])
                except (json.JSONDecodeError, TypeError):
                    data = row[3]
                item["data"] = _redact_value(data) if redact else data
                items.append(item)
            return total, items
        finally:
            if close_after:
                storage.close()

    try:
        total, items = await asyncio.to_thread(_fetch)
    except Exception as exc:
        raise HTTPException(500, f"Failed to load harvest items: {exc}") from exc
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/summary")
async def harvest_summary(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage, close_after = _storage(request)

    def _summary() -> dict[str, Any]:
        try:
            rows = storage.execute_query(
                "SELECT agent_id, harvest_type, COUNT(*) "
                "FROM harvest_items GROUP BY agent_id, harvest_type"
            )
        finally:
            if close_after:
                storage.close()
        by_agent: dict[str, int] = {}
        by_type: dict[str, int] = {}
        counts: list[dict[str, Any]] = []
        total = 0
        for agent_id, harvest_type, count in rows:
            c = int(count)
            total += c
            by_agent[str(agent_id or "")] = by_agent.get(str(agent_id or ""), 0) + c
            by_type[str(harvest_type)] = by_type.get(str(harvest_type), 0) + c
            counts.append(
                {
                    "agent_id": agent_id or "",
                    "harvest_type": harvest_type,
                    "count": c,
                }
            )
        return {
            "total": total,
            "by_agent": by_agent,
            "by_type": by_type,
            "counts": counts,
        }

    try:
        return await asyncio.to_thread(_summary)
    except Exception as exc:
        raise HTTPException(500, f"Failed to summarize harvest: {exc}") from exc


@router.post("/trigger")
async def trigger_harvest(
    body: TriggerRequest,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is None:
        raise HTTPException(503, "Fleet services unavailable")
    params: dict[str, Any] = {}
    if body.sources:
        params["sources"] = list(body.sources)
    cmd_id = await controller.send_command_async(
        body.agent_id, "harvest", params, CommandPriority.NORMAL
    )
    if not cmd_id:
        raise HTTPException(400, "Failed to send harvest command (agent offline or invalid)")
    return {"command_id": cmd_id, "status": "queued"}
