"""Dashboard API for the E2E listener and fleet enrollment keys."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from dashboard.alerts import emit_alert
from dashboard.routes.fleet_dashboard_api import get_current_user_api

logger = logging.getLogger(__name__)

router = APIRouter(tags=["listener_dashboard"])


class ClientKeyRequest(BaseModel):
    key: str


class EnrollmentKeyRequest(BaseModel):
    label: str = ""
    key: str | None = None


class C2CommandRequest(BaseModel):
    agent_id: str = ""
    action: str
    parameters: dict[str, Any] = {}


def _get_manager(request: Request):
    manager = getattr(request.app.state, "listener_manager", None)
    if manager is None:
        raise HTTPException(503, "Listener manager unavailable")
    return manager


def _get_fleet_storage(request: Request):
    storage = getattr(request.app.state, "fleet_storage", None)
    if storage is None:
        storage = getattr(request.app.state, "payload_storage", None)
    if storage is None:
        raise HTTPException(503, "Fleet storage unavailable")
    return storage


# ------------------------------------------------------------------
# Listener control
# ------------------------------------------------------------------


@router.get("/listener/status")
async def listener_status(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    return cast(dict[str, Any], await asyncio.to_thread(manager.status))


@router.post("/listener/start")
async def listener_start(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    try:
        before = bool((await asyncio.to_thread(manager.status)).get("running"))
        result: dict[str, Any] = await asyncio.to_thread(manager.start)
        if result.get("running") and not before:
            request.app.state._listener_was_running = True
            emit_alert(request.app.state, "listener_started", "Listener started")
        return result
    except Exception as exc:
        logger.error("Failed to start listener: %s", exc)
        raise HTTPException(500, f"Failed to start listener: {exc}") from exc


@router.post("/listener/stop")
async def listener_stop(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    before = bool((await asyncio.to_thread(manager.status)).get("running"))
    result: dict[str, Any] = await asyncio.to_thread(manager.stop)
    request.app.state._listener_was_running = False
    if before:
        emit_alert(
            request.app.state,
            "listener_stopped",
            "Listener stopped",
            level="warning",
        )
    return result


@router.post("/listener/restart")
async def listener_restart(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    try:
        result: dict[str, Any] = await asyncio.to_thread(manager.restart)
        if result.get("running"):
            request.app.state._listener_was_running = True
            emit_alert(request.app.state, "listener_started", "Listener restarted")
        return result
    except Exception as exc:
        logger.error("Failed to restart listener: %s", exc)
        raise HTTPException(500, f"Failed to restart listener: {exc}") from exc


@router.post("/listener/generate-keys")
async def listener_generate_keys(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    try:
        public_key = await asyncio.to_thread(manager.generate_keys)
    except Exception as exc:
        logger.error("Failed to generate listener keys: %s", exc)
        raise HTTPException(500, f"Failed to generate keys: {exc}") from exc
    return {"public_key": public_key}


@router.get("/listener/clients")
async def listener_list_clients(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    clients = await asyncio.to_thread(manager.list_clients)
    return {"clients": clients}


@router.post("/listener/clients")
async def listener_add_client(
    body: ClientKeyRequest,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    try:
        await asyncio.to_thread(manager.add_client, body.key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    clients = await asyncio.to_thread(manager.list_clients)
    return {"status": "added", "clients": clients}


@router.delete("/listener/clients")
async def listener_remove_client(
    request: Request,
    key: str | None = Query(None),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    key_value = key
    if not key_value:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            key_value = body.get("key") or body.get("key_b64")
    if not key_value:
        raise HTTPException(400, "Missing client key")
    await asyncio.to_thread(manager.remove_client, key_value)
    clients = await asyncio.to_thread(manager.list_clients)
    return {"status": "removed", "clients": clients}


@router.put("/listener/config")
async def listener_update_config(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    manager = _get_manager(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be an object")
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
    try:
        return cast(dict[str, Any], await asyncio.to_thread(manager.update_config, patch))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# ------------------------------------------------------------------
# Enrollment keys
# ------------------------------------------------------------------


@router.get("/enrollment-keys")
async def list_enrollment_keys(
    request: Request,
    include_revoked: bool = Query(False),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _get_fleet_storage(request)
    keys = await asyncio.to_thread(storage.list_enrollment_keys, include_revoked)
    return {"keys": keys}


@router.post("/enrollment-keys")
async def create_enrollment_key(
    request: Request,
    body: EnrollmentKeyRequest | None = None,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _get_fleet_storage(request)
    label = body.label if body else ""
    key_value = body.key if body else None
    try:
        record: dict[str, Any] = await asyncio.to_thread(
            storage.create_enrollment_key, key_value, label
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return record


@router.delete("/enrollment-keys/{key}")
async def revoke_enrollment_key(
    key: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _get_fleet_storage(request)
    revoked = await asyncio.to_thread(storage.revoke_enrollment_key, key)
    if not revoked:
        raise HTTPException(404, "Enrollment key not found")
    return {"status": "revoked", "key": key}


# ------------------------------------------------------------------
# C2 covert listener (HTTPS /collect + DNS responder)
# ------------------------------------------------------------------


def _c2_context(request: Request) -> dict[str, Any]:
    from server.covert import C2Store

    manager = getattr(request.app.state, "listener_manager", None)
    status: dict[str, Any] = {}
    if manager is not None:
        try:
            status = manager.status()
        except Exception:
            status = {}
    cfg = getattr(request.app.state, "config", {}) or {}
    storage_cfg = cfg.get("storage", {}) or {}
    db_path = str(
        status.get("captures_db") or storage_cfg.get("sqlite_path") or "./data/captures.db"
    )
    c2_cfg = cfg.get("c2", {}) or {}
    dns_cfg = c2_cfg.get("dns", {}) if isinstance(c2_cfg.get("dns"), dict) else {}
    public_listener = str(status.get("public_listener_url") or "http://127.0.0.1:8000/ingest")
    base = public_listener.rsplit("/ingest", 1)[0].rstrip("/")
    https_url = f"{base}/collect"
    public_dashboard = str(
        status.get("public_dashboard_url") or "http://127.0.0.1:8080/api/v1/fleet"
    )
    dashboard_base = public_dashboard.rsplit("/api/v1/fleet", 1)[0].rstrip("/")
    return {
        "store": C2Store(db_path),
        "db_path": db_path,
        "c2_cfg": c2_cfg,
        "dns_cfg": dns_cfg,
        "https_url": https_url,
        "dns_nameserver": dashboard_base.split("://", 1)[-1].split(":", 1)[0] or "127.0.0.1",
    }


@router.get("/c2/status")
async def c2_status(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    def _collect() -> dict[str, Any]:
        ctx = _c2_context(request)
        store = ctx["store"]
        dns_cfg = ctx["dns_cfg"]
        return {
            "https_covert": {
                "url": ctx["https_url"],
                "path": "/collect",
                "enabled": True,
            },
            "dns": {
                "enabled": bool(dns_cfg.get("enabled", False)),
                "domain": str(dns_cfg.get("domain") or "c2.local"),
                "nameserver": str(dns_cfg.get("nameserver") or ctx["dns_nameserver"]),
                "host": str(dns_cfg.get("host") or "0.0.0.0"),
                "port": int(dns_cfg.get("port") or 5353),
            },
            "stats": store.stats(),
        }

    return await asyncio.to_thread(_collect)


@router.get("/c2/beacons")
async def list_c2_beacons(
    request: Request,
    limit: int = Query(200, ge=1, le=1000),
    agent_id: str | None = Query(None),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    def _list() -> list[dict[str, Any]]:
        ctx = _c2_context(request)
        return cast(list[dict[str, Any]], ctx["store"].list_beacons(limit=limit, agent_id=agent_id))

    beacons = await asyncio.to_thread(_list)
    return {"beacons": beacons, "total": len(beacons)}


@router.get("/c2/commands")
async def list_c2_commands(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    def _list() -> list[dict[str, Any]]:
        ctx = _c2_context(request)
        return cast(list[dict[str, Any]], ctx["store"].list_commands(limit=limit))

    commands = await asyncio.to_thread(_list)
    return {"commands": commands, "total": len(commands)}


@router.post("/c2/commands")
async def queue_c2_command(
    body: C2CommandRequest,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    action = (body.action or "").strip()
    if not action:
        raise HTTPException(400, "action is required")

    def _queue() -> dict[str, Any]:
        ctx = _c2_context(request)
        return cast(
            dict[str, Any],
            ctx["store"].enqueue_command(body.agent_id.strip(), action, body.parameters),
        )

    record = await asyncio.to_thread(_queue)
    return {"status": "queued", "command": record}
