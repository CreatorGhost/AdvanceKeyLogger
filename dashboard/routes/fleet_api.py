"""
Fleet management API endpoints for agents.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, field_validator

from agent_controller import AgentCapabilities, AgentMetadata, AgentStatus, CommandStatus
from fleet.auth import FleetAuth
from fleet.controller import FleetController
from utils.crypto import verify_with_public_key

logger = logging.getLogger(__name__)

router = APIRouter(tags=["fleet"])

# Dependency Injection Helpers


def get_controller(request: Request) -> FleetController:
    controller: FleetController | None = getattr(request.app.state, "fleet_controller", None)
    if not controller:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Fleet services unavailable"
        )
    return controller


def get_auth_service(request: Request) -> FleetAuth:
    auth_service: FleetAuth | None = getattr(request.app.state, "fleet_auth", None)
    if not auth_service:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Auth services unavailable"
        )
    return auth_service


async def verify_agent_token(
    authorization: str = Header(None),
    auth_service: FleetAuth = Depends(get_auth_service),  # noqa: B008
) -> str:
    """Verify Bearer token and return agent_id."""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authorization header"
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication scheme"
        )

    agent_id = auth_service.verify_token(token)
    if not agent_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        )

    return agent_id


async def verify_signature(
    request: Request,
    x_signature: str | None = Header(None, alias="X-Signature"),
    agent_id: str = Depends(verify_agent_token),
    controller: FleetController = Depends(get_controller),  # noqa: B008
) -> str:
    """Verify message signature if required by config.

    Returns the agent_id if verification passes.
    """
    # Check if signature verification is required
    config = getattr(request.app.state, "config", {})
    require_sig = (
        config.get("fleet", {}).get("security", {}).get("require_signature_verification", False)
    )

    if not require_sig:
        return agent_id

    if not x_signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing X-Signature header (signature verification enabled)",
        )

    # Get agent's public key from storage (offload to thread — acquires lock + SQLite)
    agent_data = await asyncio.to_thread(controller.storage.get_agent, agent_id)
    if not agent_data or not agent_data.get("public_key"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent public key not found",
        )

    public_key_pem = agent_data["public_key"].encode("utf-8")

    # Get request body (already consumed, need to cache it)
    body = await request.body()

    # Decode signature (base64)
    try:
        signature = base64.b64decode(x_signature)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature encoding (expected base64)",
        ) from None

    # Verify signature
    if not verify_with_public_key(public_key_pem, body, signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Signature verification failed",
        )

    logger.debug(f"Signature verified for agent {agent_id}")
    return agent_id


# Pydantic Models


_MAX_METADATA_SIZE = 10 * 1024  # 10 KB


class RegisterRequest(BaseModel):
    agent_id: str
    hostname: str
    platform: str
    version: str
    public_key: str
    capabilities: dict[str, bool] = {}
    metadata: dict[str, Any] = {}
    enrollment_key: str | None = None  # Optional pre-shared key for enrollment validation
    tags: list[str] = []
    payload_id: str | None = None

    @field_validator("agent_id")
    @classmethod
    def validate_agent_id(cls, v: str) -> str:
        import re

        if not v or len(v) > 128:
            raise ValueError("agent_id must be 1-128 characters")
        if not re.match(r"^[a-zA-Z0-9_\-\.]+$", v):
            raise ValueError(
                "agent_id may only contain alphanumeric characters, hyphens, underscores, and dots"
            )
        return v

    @field_validator("metadata")
    @classmethod
    def validate_metadata_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        import json as _json

        if len(_json.dumps(v)) > _MAX_METADATA_SIZE:
            raise ValueError(
                f"metadata must be less than {_MAX_METADATA_SIZE} bytes when serialized"
            )
        return v


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str = "Bearer"
    controller_public_key: str | None = None


class HeartbeatRequest(BaseModel):
    status: str = "ONLINE"
    uptime: float = 0.0
    metrics: dict[str, Any] = {}


class CommandResponseRequest(BaseModel):
    result: dict[str, Any]
    success: bool
    error: str | None = None


class SessionFrameUpload(BaseModel):
    offset_sec: float = 0.0
    trigger: str = "event"
    width: int = 0
    height: int = 0
    timestamp: float = 0.0
    content_b64: str = ""


class SessionEventUpload(BaseModel):
    offset_sec: float = 0.0
    event_type: str = "unknown"
    data: Any = ""
    timestamp: float = 0.0


class SessionUploadRequest(BaseModel):
    session: dict[str, Any]
    frames: list[SessionFrameUpload] = []
    events: list[SessionEventUpload] = []


# Endpoints


def _enrollment_key_valid(request: Request, controller: FleetController, key: str) -> bool:
    """Return True when *key* is a non-revoked enrollment key."""
    key = (key or "").strip()
    if not key:
        return False
    try:
        if controller.storage.validate_enrollment_key(key):
            return True
    except Exception:
        logger.debug("Enrollment key storage validation failed", exc_info=True)
    config = getattr(request.app.state, "config", {}) or {}
    configured = config.get("fleet", {}).get("enrollment", {}).get("keys", []) or []
    for entry in configured:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("key", "")) == key and not entry.get("revoked", False):
            return True
    return False


@router.post("/register", response_model=TokenResponse)
async def register_agent(
    req: RegisterRequest,
    request: Request,
    controller: FleetController = Depends(get_controller),  # noqa: B008
    auth_service: FleetAuth = Depends(get_auth_service),  # noqa: B008
):
    """Register a new agent and return auth tokens."""
    try:
        # Construct metadata
        # Get IP from request if behind proxy?
        ip = request.client.host if request.client else "0.0.0.0"

        config = getattr(request.app.state, "config", {}) or {}
        enrollment_cfg = config.get("fleet", {}).get("enrollment", {}) or {}
        if enrollment_cfg.get("required", False) and not _enrollment_key_valid(
            request, controller, req.enrollment_key or ""
        ):
            raise HTTPException(
                status_code=403,
                detail="Enrollment key missing, invalid, or revoked",
            )

        # Build tags set, including enrollment key and payload/campaign tags
        tags: set[str] = set()
        if req.enrollment_key:
            tags.add(f"enrollment_key:{req.enrollment_key}")
        for tag in req.tags or []:
            if isinstance(tag, str) and tag:
                tags.add(tag)

        campaign = ""
        payload_id = (req.payload_id or "").strip()
        for tag in list(tags):
            if tag.startswith("campaign:"):
                campaign = tag[len("campaign:") :]
            elif tag.startswith("payload:") and not payload_id:
                payload_id = tag[len("payload:") :]
        if payload_id:
            tags.add(f"payload:{payload_id}")
        if campaign:
            tags.add(f"campaign:{campaign}")

        metadata = AgentMetadata(
            agent_id=req.agent_id,
            hostname=req.hostname,
            platform=req.platform,
            version=req.version,
            ip_address=ip,
            mac_address=req.metadata.get("mac_address", ""),
            capabilities=AgentCapabilities(**req.capabilities),
            status=AgentStatus.ONLINE,
            first_seen=time.time(),
            last_seen=time.time(),
            tags=tags,
            campaign=campaign,
            payload_id=payload_id,
        )

        # Register with controller (async — handles storage I/O internally).
        await controller.register_agent(metadata, None, req.public_key.encode())

        # Generate tokens
        tokens = auth_service.create_tokens(req.agent_id)

        # Persist both token JTIs atomically so revocation checks work
        # (is_token_revoked treats unknown JTIs as revoked).
        import hashlib as _hashlib

        token_entries: list[tuple[str, str, str, float]] = []
        for prefix in ("access", "refresh"):
            jti = tokens.get(f"{prefix}_jti")
            expires_at = tokens.get(f"{prefix}_expires_at")
            raw_token = tokens.get(f"{prefix}_token", "")
            token_hash = _hashlib.sha256(raw_token.encode()).hexdigest()
            if jti and expires_at:
                token_entries.append((req.agent_id, token_hash, jti, expires_at))

        if token_entries:
            try:
                await asyncio.to_thread(
                    controller.storage.create_tokens_batch,
                    token_entries,
                )
            except Exception as tok_exc:
                # Token JTI persistence failed — the agent would receive tokens
                # whose JTIs are unknown to the DB, and is_token_revoked() treats
                # unknown JTIs as revoked, effectively locking the agent out.
                # Roll back the registration so the agent can retry cleanly.
                logger.error("Token JTI persistence failed, rolling back registration: %s", tok_exc)
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(controller.unregister_agent, req.agent_id)
                raise HTTPException(
                    status_code=500,
                    detail="Registration failed (token persistence error)",
                ) from tok_exc

        # Include controller public key for secure channel
        tokens["controller_public_key"] = controller.get_public_key()

        # Strip internal JTI metadata before returning to the client
        for key in ("access_jti", "refresh_jti", "access_expires_at", "refresh_expires_at"):
            tokens.pop(key, None)

        return tokens

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Registration failed: {e}")
        raise HTTPException(status_code=500, detail="Registration failed") from e


@router.post("/heartbeat")
async def heartbeat(
    req: HeartbeatRequest,
    request: Request,
    agent_id: str = Depends(verify_agent_token),
    controller: FleetController = Depends(get_controller),  # noqa: B008
    x_signature: str | None = Header(None, alias="X-Signature"),
):
    """Receive heartbeat from agent (optionally with signature verification)."""
    # Verify signature if required
    config = getattr(request.app.state, "config", {})
    require_sig = (
        config.get("fleet", {}).get("security", {}).get("require_signature_verification", False)
    )

    if require_sig:
        if not x_signature:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing X-Signature header (signature verification enabled)",
            )
        # Offload blocking storage call to thread (acquires lock + SQLite)
        agent_data = await asyncio.to_thread(controller.storage.get_agent, agent_id)
        if not agent_data or not agent_data.get("public_key"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Agent public key not found",
            )
        body = await request.body()
        try:
            signature = base64.b64decode(x_signature)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid signature encoding (expected base64)",
            ) from None
        public_key_pem = agent_data["public_key"].encode("utf-8")
        if not verify_with_public_key(public_key_pem, body, signature):
            raise HTTPException(status_code=401, detail="Invalid signature")

    await controller.handle_heartbeat(agent_id, req.model_dump())
    return {"status": "ok"}


@router.get("/commands")
async def get_commands(
    agent_id: str = Depends(verify_agent_token),
    controller: FleetController = Depends(get_controller),  # noqa: B008
):
    """Poll for pending commands."""
    # Acquire the controller lock to safely read command_queues and mutate
    # command status — other code paths (_process_commands, _cleanup_loop,
    # handle_command_response) all hold this lock for the same state.
    async with controller._lock:
        queue = controller.command_queues.get(agent_id)
        if not queue:
            return {"commands": []}

        # Drain all available commands from the queue
        drained: list[tuple[int, int, Any]] = []
        while True:
            try:
                entry = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            drained.append(entry)

        commands = []
        for _priority, _seq, cmd in drained:
            commands.append(cmd.to_dict())

            # Update status to SENT (use .get() to guard against concurrent cleanup).
            tracked_cmd = controller.commands.get(cmd.command_id)
            if tracked_cmd is not None:
                tracked_cmd.status = CommandStatus.SENT

    # Persist status updates outside the lock — DB I/O can be slow and the
    # commands have already been dequeued, so we must deliver them regardless.
    for _priority, _seq, cmd in drained:
        try:
            await asyncio.to_thread(
                controller.storage.update_command_status, cmd.command_id, "sent"
            )
        except Exception as exc:
            logger.warning(
                "Failed to persist SENT status for command %s: %s",
                cmd.command_id,
                exc,
            )

    return {"commands": commands}


@router.post("/commands/{cmd_id}/response")
async def command_response(
    cmd_id: str,
    req: CommandResponseRequest,
    request: Request,
    agent_id: str = Depends(verify_agent_token),
    controller: FleetController = Depends(get_controller),  # noqa: B008
    x_signature: str | None = Header(None, alias="X-Signature"),
):
    """Submit command execution result (optionally with signature verification)."""
    # Verify signature if required
    config = getattr(request.app.state, "config", {})
    require_sig = (
        config.get("fleet", {}).get("security", {}).get("require_signature_verification", False)
    )

    if require_sig:
        if not x_signature:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing X-Signature header (signature verification enabled)",
            )
        # Offload blocking storage call to thread (acquires lock + SQLite)
        agent_data = await asyncio.to_thread(controller.storage.get_agent, agent_id)
        if not agent_data or not agent_data.get("public_key"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Agent public key not found",
            )
        body = await request.body()
        try:
            signature = base64.b64decode(x_signature)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid signature encoding (expected base64)",
            ) from None
        public_key_pem = agent_data["public_key"].encode("utf-8")
        if not verify_with_public_key(public_key_pem, body, signature):
            raise HTTPException(status_code=401, detail="Invalid signature")

    await controller.handle_command_response(agent_id, cmd_id, req.model_dump())
    if req.success and isinstance(req.result, dict):
        items = req.result.get("items")
        command = controller.get_command(cmd_id)
        if (
            command is not None
            and command.action == "harvest"
            and isinstance(items, list)
            and items
        ):
            storage = getattr(request.app.state, "sqlite_storage", None)
            if storage is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(storage.insert_harvest, items, agent_id)
            from dashboard.alerts import emit_alert

            emit_alert(
                request.app.state,
                "harvest_items",
                f"{len(items)} harvest item(s) collected",
                agent_id=agent_id,
                data={"count": len(items)},
            )
    return {"status": "received"}


@router.post("/sessions/upload")
async def upload_session(
    req: SessionUploadRequest,
    request: Request,
    agent_id: str = Depends(verify_agent_token),
):
    """Import a completed agent recording session into the dashboard store."""
    store = getattr(request.app.state, "session_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session store unavailable",
        )
    session_id = str(req.session.get("id") or "").strip()
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    if not session_id or len(session_id) > 128 or any(c not in allowed for c in session_id):
        raise HTTPException(status_code=400, detail="Invalid session id")
    frames_dir = getattr(request.app.state, "frames_dir", None)
    target_dir = Path(frames_dir) if frames_dir else Path("data/sessions/frames")

    def _save() -> int:
        target_dir.mkdir(parents=True, exist_ok=True)
        saved_frames: list[dict[str, Any]] = []
        for idx, frame in enumerate(req.frames):
            raw = base64.b64decode(frame.content_b64) if frame.content_b64 else b""
            path = target_dir / f"{session_id}_{idx:04d}.jpg"
            if raw:
                path.write_bytes(raw)
            saved_frames.append(
                {
                    "offset_sec": frame.offset_sec,
                    "file_path": str(path),
                    "file_size": len(raw),
                    "width": frame.width,
                    "height": frame.height,
                    "trigger": frame.trigger,
                    "timestamp": frame.timestamp or time.time(),
                }
            )
        events = [event.model_dump() for event in req.events]
        store.import_session(dict(req.session), saved_frames, events)
        return len(saved_frames)

    frame_count = await asyncio.to_thread(_save)
    return {
        "status": "received",
        "session_id": session_id,
        "agent_id": agent_id,
        "frames": frame_count,
        "events": len(req.events),
    }
