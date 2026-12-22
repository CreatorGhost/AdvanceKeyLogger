"""
Dashboard API for fleet management (used by UI).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from dashboard.auth import get_current_user
from fleet.commands import list_commands
from fleet.controller import CommandPriority, FleetController

logger = logging.getLogger(__name__)

router = APIRouter(tags=["fleet_dashboard"])


# Dependency
def get_controller(request: Request) -> FleetController:
    controller: FleetController | None = getattr(request.app.state, "fleet_controller", None)
    if not controller:
        raise HTTPException(503, "Fleet services unavailable")
    return controller


def get_current_user_api(request: Request) -> str:
    """Dependency to check auth for API routes."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user


# Models
class AgentResponse(BaseModel):
    agent_id: str
    hostname: str
    platform: str
    version: str
    ip_address: str
    status: str
    last_seen: float
    capabilities: dict[str, bool]


class CommandRequest(BaseModel):
    action: str
    parameters: dict[str, Any] = {}
    priority: str = "NORMAL"


class BulkCommandRequest(BaseModel):
    agent_ids: list[str] = []
    action: str
    parameters: dict[str, Any] = {}
    priority: str = "NORMAL"


class TagsRequest(BaseModel):
    tags: list[str] = []


def _parse_priority(value: str) -> CommandPriority:
    try:
        return CommandPriority[str(value).upper()]
    except (KeyError, AttributeError):
        return CommandPriority.NORMAL


def _unwrap_command_result(result: Any) -> Any:
    """Return the handler result from a stored command response wrapper."""
    if isinstance(result, dict) and "success" in result and "result" in result:
        return result.get("result")
    return result


def _serialize_command(cmd: Any) -> dict[str, Any]:
    data: dict[str, Any] = dict(cmd.to_dict())
    data["status"] = cmd.status.name
    data["result"] = _unwrap_command_result(cmd.result)
    data["error_message"] = cmd.error_message
    data["started_at"] = cmd.started_at
    data["completed_at"] = cmd.completed_at
    return data


def _get_captures_storage(request: Request):
    storage = getattr(request.app.state, "sqlite_storage", None)
    if storage is not None:
        return storage, False
    from storage.sqlite_storage import SQLiteStorage

    db_path = request.app.state.config.get("storage", {}).get("sqlite_path", "./data/captures.db")
    return SQLiteStorage(str(db_path)), True


# Endpoints


@router.get("/commands/available")
async def available_commands(
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    """Return the command registry for dynamic UI form generation."""
    return {"commands": list_commands()}


@router.get("/agents")
async def list_agents(
    request: Request,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
):
    """List all registered agents."""
    agents = controller.get_all_agents()
    return {"agents": [a.to_dict() for a in agents]}


@router.post("/commands/bulk")
async def send_bulk_command(
    body: BulkCommandRequest,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
) -> dict[str, Any]:
    """Enqueue a command for every online agent in ``agent_ids``."""
    priority = _parse_priority(body.priority)
    queued: list[str] = []
    skipped: list[str] = []
    command_ids: list[str] = []
    for agent_id in body.agent_ids:
        agent = controller.get_agent(agent_id)
        if agent is None or agent.status.name.upper() != "ONLINE":
            skipped.append(agent_id)
            continue
        cmd_id = await controller.send_command_async(
            agent_id, body.action, body.parameters, priority
        )
        if cmd_id:
            queued.append(agent_id)
            command_ids.append(cmd_id)
        else:
            skipped.append(agent_id)
    return {"queued": queued, "skipped": skipped, "command_ids": command_ids}


@router.get("/agents/{agent_id}")
async def get_agent(
    agent_id: str,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
):
    """Get agent details."""
    agent = controller.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return agent.to_dict()


@router.post("/agents/{agent_id}/command")
async def send_command(
    agent_id: str,
    cmd: CommandRequest,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
):
    """Send command to agent."""
    priority = _parse_priority(cmd.priority)
    cmd_id = await controller.send_command_async(agent_id, cmd.action, cmd.parameters, priority)

    if not cmd_id:
        raise HTTPException(400, "Failed to send command (agent offline or invalid)")

    return {"command_id": cmd_id, "status": "queued"}


@router.get("/agents/{agent_id}/commands")
async def get_agent_commands(
    agent_id: str,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
):
    """Get command history for agent."""
    commands = controller.get_agent_commands(agent_id)
    commands.sort(key=lambda c: c.timestamp, reverse=True)
    return {"commands": [_serialize_command(c) for c in commands]}


@router.get("/agents/{agent_id}/harvest")
async def get_agent_harvest(
    agent_id: str,
    request: Request,
    limit: int = Query(200, ge=1, le=1000),
    harvest_type: str | None = Query(None),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    """Return harvest items collected from an agent."""
    storage, close_after = _get_captures_storage(request)
    try:
        items = await asyncio.to_thread(
            storage.get_harvest, agent_id=agent_id, harvest_type=harvest_type, limit=limit
        )
    finally:
        if close_after:
            storage.close()
    return {"items": items, "total": len(items)}


@router.get("/agents/{agent_id}/files")
async def get_agent_files(
    agent_id: str,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
) -> dict[str, Any]:
    """Return recent file transfer command results for an agent."""
    commands = controller.get_agent_commands(agent_id)
    transfers: list[dict[str, Any]] = []
    for cmd in sorted(commands, key=lambda c: c.timestamp, reverse=True):
        if cmd.action not in ("file_upload", "file_download"):
            continue
        result = _unwrap_command_result(cmd.result)
        if not isinstance(result, dict):
            result = {}
        entry: dict[str, Any] = {
            "command_id": cmd.command_id,
            "action": cmd.action,
            "timestamp": cmd.timestamp,
            "status": cmd.status.name,
            "path": cmd.parameters.get("path", ""),
        }
        if cmd.action == "file_upload":
            entry.update(
                {
                    "name": result.get("name", ""),
                    "size": result.get("size", 0),
                    "sha256": result.get("sha256", ""),
                    "truncated": bool(result.get("truncated", False)),
                }
            )
        else:
            entry.update({"size": result.get("size", 0)})
        if cmd.error_message:
            entry["error"] = cmd.error_message
        transfers.append(entry)
    return {"files": transfers, "total": len(transfers)}


@router.post("/agents/{agent_id}/tags")
async def update_agent_tags(
    agent_id: str,
    body: TagsRequest,
    user: str = Depends(get_current_user_api),
    controller: FleetController = Depends(get_controller),  # noqa: B008
) -> dict[str, Any]:
    """Update an agent's tags (and derived campaign/payload metadata)."""
    agent = controller.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")

    tags = sorted({str(t) for t in body.tags if str(t).strip()})
    campaign = ""
    payload_id = ""
    for tag in tags:
        if tag.startswith("campaign:"):
            campaign = tag[len("campaign:") :]
        elif tag.startswith("payload:"):
            payload_id = tag[len("payload:") :]

    stored = await asyncio.to_thread(
        controller.storage.set_agent_tags, agent_id, tags, campaign, payload_id
    )
    if not stored:
        raise HTTPException(404, "Agent not found in storage")

    async with controller._lock:
        agent.tags = set(tags)
        agent.campaign = campaign
        agent.payload_id = payload_id

    return {
        "agent_id": agent_id,
        "tags": tags,
        "campaign": campaign,
        "payload_id": payload_id,
    }
