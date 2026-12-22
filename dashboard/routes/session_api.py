"""
REST API endpoints for Session Recording & Replay.

Provides endpoints for listing sessions, fetching timeline data,
serving frame images, and controlling recording.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from dashboard.auth import get_current_user, validate_csrf_token

logger = logging.getLogger(__name__)

session_api_router = APIRouter(prefix="/api/sessions", tags=["sessions"])

_SESSION_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_\-]{1,128}$")


def _require_auth(request: Request) -> None:
    if get_current_user(request) is None:
        raise HTTPException(status_code=401, detail="Not authenticated")


def _validate_csrf(request: Request) -> None:
    """Validate CSRF token on state-changing requests."""
    if not validate_csrf_token(request):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


def _validate_session_id(session_id: str) -> None:
    """Validate session_id format and length."""
    if not _SESSION_ID_PATTERN.match(session_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid session_id format (alphanumeric, hyphens, underscores; max 128 chars)",
        )


def _get_store(request: Request):
    """Retrieve the SessionStore from app state (set during lifespan)."""
    store = getattr(request.app.state, "session_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="Session recording not available")
    return store


# ------------------------------------------------------------------
# Session listing
# ------------------------------------------------------------------


@session_api_router.get("")
def list_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None),
    agent_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """List recorded sessions, newest first."""
    _require_auth(request)
    store = _get_store(request)
    sessions = store.list_sessions(limit=limit, status=status)
    if agent_id:
        filtered = []
        for session in sessions:
            meta = session.get("metadata")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except (json.JSONDecodeError, TypeError):
                    meta = {}
            if isinstance(meta, dict) and str(meta.get("agent_id", "")) == agent_id:
                filtered.append(session)
        sessions = filtered

    # Enrich with thumbnail URL
    for s in sessions:
        if s.get("thumbnail"):
            s["thumbnail_url"] = f"/api/sessions/{s['id']}/frames/0"
        else:
            s["thumbnail_url"] = None

    return {"sessions": sessions, "total": len(sessions)}


@session_api_router.get("/stats")
def session_stats(request: Request) -> dict[str, Any]:
    """Return aggregate recording statistics."""
    _require_auth(request)
    store = _get_store(request)
    return cast(dict[str, Any], store.get_stats())


# NOTE: Fixed-path routes MUST be registered BEFORE parameterized routes.
# FastAPI matches in registration order -- /{session_id} would swallow
# "recorder" as a session_id, making /recorder/status unreachable.
@session_api_router.get("/recorder/status")
def recorder_status(request: Request) -> dict[str, Any]:
    """Return current recorder status."""
    _require_auth(request)
    recorder = getattr(request.app.state, "session_recorder", None)
    if recorder is None:
        return {"enabled": False, "recording": False}
    return cast(dict[str, Any], recorder.get_status())


# ------------------------------------------------------------------
# Single session detail
# ------------------------------------------------------------------


@session_api_router.get("/{session_id}")
def get_session(request: Request, session_id: str) -> dict[str, Any]:
    """Return session metadata."""
    _require_auth(request)
    _validate_session_id(session_id)
    store = _get_store(request)
    session = store.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return cast(dict[str, Any], session)


@session_api_router.get("/{session_id}/timeline")
def get_timeline(request: Request, session_id: str) -> dict[str, Any]:
    """Return the full timeline: session metadata + all frames + all events.

    This is the primary endpoint the replay player uses.
    """
    _require_auth(request)
    _validate_session_id(session_id)
    store = _get_store(request)
    timeline = cast(dict[str, Any], store.get_timeline(session_id))
    if not timeline:
        raise HTTPException(status_code=404, detail="Session not found")

    # Add frame URLs for the player
    for frame in timeline.get("frames", []):
        frame["url"] = f"/api/sessions/{session_id}/frames/{frame['id']}"

    return timeline


# ------------------------------------------------------------------
# Frame serving
# ------------------------------------------------------------------


@session_api_router.get("/{session_id}/frames/{frame_id}")
def get_frame(request: Request, session_id: str, frame_id: int) -> FileResponse:
    """Serve a session frame image by ID."""
    _require_auth(request)
    _validate_session_id(session_id)
    if frame_id < 0 or frame_id > 2_000_000_000:
        raise HTTPException(status_code=400, detail="frame_id out of valid range")
    store = _get_store(request)

    frames = store.get_frames(session_id)
    if not frames:
        raise HTTPException(status_code=404, detail="Session not found")

    # frame_id=0 means "first frame" (thumbnail)
    if frame_id == 0:
        frame = frames[0]
    else:
        # O(1) lookup via dict instead of O(n) linear scan
        frames_by_id = {f["id"]: f for f in frames}
        frame = frames_by_id.get(frame_id)
        if frame is None:
            raise HTTPException(status_code=404, detail="Frame not found")

    file_path = Path(frame["file_path"])

    # Path traversal protection: validate against the configured frames directory
    # (not cwd, which would wrongly block frames stored outside the working dir)
    frames_dir = getattr(request.app.state, "frames_dir", None)
    if frames_dir is None:
        raise HTTPException(status_code=503, detail="Frames directory not configured")

    def _validate_frame_path() -> Path:
        """Validate frame file path (sync filesystem I/O)."""
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Frame file not found on disk")
        try:
            file_path.resolve().relative_to(Path(frames_dir).resolve())
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Access denied") from exc
        return file_path

    validated_path = _validate_frame_path()

    media_type = "image/jpeg"
    if validated_path.suffix.lower() == ".png":
        media_type = "image/png"

    return FileResponse(
        path=str(validated_path),
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ------------------------------------------------------------------
# Events
# ------------------------------------------------------------------


@session_api_router.get("/{session_id}/events")
def get_events(
    request: Request,
    session_id: str,
    event_type: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return events for a session, optionally filtered by type."""
    _require_auth(request)
    _validate_session_id(session_id)
    store = _get_store(request)
    events = store.get_events(session_id, event_type=event_type)
    return {"events": events, "total": len(events)}


# ------------------------------------------------------------------
# Recording control
# ------------------------------------------------------------------


@session_api_router.post("/start")
def start_recording(request: Request) -> dict[str, Any]:
    """Start a new recording session (if a recorder is attached)."""
    _require_auth(request)
    _validate_csrf(request)
    recorder = getattr(request.app.state, "session_recorder", None)
    if recorder is None:
        raise HTTPException(status_code=503, detail="Session recorder not available")
    if recorder.is_recording:
        return {"status": "already_recording", "session_id": recorder.session_id}
    session_id = recorder.start_session()
    if not session_id:
        raise HTTPException(status_code=503, detail="Recording is disabled in configuration")
    return {"status": "started", "session_id": session_id}


@session_api_router.post("/stop")
def stop_recording(request: Request) -> dict[str, Any]:
    """Stop the current recording session."""
    _require_auth(request)
    _validate_csrf(request)
    recorder = getattr(request.app.state, "session_recorder", None)
    if recorder is None:
        raise HTTPException(status_code=503, detail="Session recorder not available")
    if not recorder.is_recording:
        return {"status": "not_recording"}
    session_id = recorder.session_id
    recorder.stop_session()
    return {"status": "stopped", "session_id": session_id}


# ------------------------------------------------------------------
# Deletion
# ------------------------------------------------------------------


@session_api_router.delete("/{session_id}")
def delete_session(request: Request, session_id: str) -> dict[str, Any]:
    """Delete a session and all its data."""
    _require_auth(request)
    _validate_csrf(request)
    _validate_session_id(session_id)
    store = _get_store(request)
    session = store.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    store.delete_session(session_id)
    return {"status": "deleted", "session_id": session_id}
