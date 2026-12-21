"""Dashboard alerts API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from dashboard.alerts import AlertBuffer
from dashboard.routes.fleet_dashboard_api import get_current_user_api

router = APIRouter(tags=["alerts_dashboard"])


class ReadAlertsRequest(BaseModel):
    ids: list[str] | None = None


def _buffer(request: Request) -> AlertBuffer:
    buf = getattr(request.app.state, "alert_buffer", None)
    if buf is None:
        buf = AlertBuffer()
        request.app.state.alert_buffer = buf
    return buf


@router.get("/alerts")
async def get_alerts(
    request: Request,
    since: float | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    buf = _buffer(request)
    return {"alerts": buf.list(since=since, limit=limit), "unread": buf.unread_count()}


@router.post("/alerts/read")
async def mark_alerts_read(
    request: Request,
    body: ReadAlertsRequest | None = None,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    buf = _buffer(request)
    ids = body.ids if body else None
    read = buf.mark_read(ids)
    return {"read": read, "unread": buf.unread_count()}
