"""Dashboard API for Carrier Studio (stego embed/extract + launchers)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from carrier.embed import capacity_report, embed, extract
from carrier.launcher import generate_launcher
from carrier.registry import carrier_dir, carriers_root
from dashboard.routes.fleet_dashboard_api import get_current_user_api

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/carriers", tags=["carrier_dashboard"])

_ALLOWED_MODES = {"trailer", "metadata", "lsb", "polyglot"}
_ALLOWED_LAUNCHERS = {"ps1", "sh", "cmd", "none"}
_MAX_CARRIER_BYTES = 200 * 1024 * 1024
_MAX_PAYLOAD_BYTES = 100 * 1024 * 1024


class VerifyBody(BaseModel):
    passphrase: str = ""


def _storage(request: Request):
    storage = getattr(request.app.state, "fleet_storage", None)
    if storage is None:
        storage = getattr(request.app.state, "payload_storage", None)
    if storage is None:
        raise HTTPException(503, "Carrier storage unavailable")
    return storage


def _config(request: Request) -> dict[str, Any]:
    return getattr(request.app.state, "config", {}) or {}


def _listener_url(request: Request) -> str:
    env = os.environ.get("PUBLIC_LISTENER_URL")
    if env:
        return env
    manager = getattr(request.app.state, "listener_manager", None)
    if manager is not None:
        try:
            return str(manager.status().get("public_listener_url") or "")
        except Exception:
            pass
    return "http://127.0.0.1:8000/ingest"


async def _read_upload(upload: UploadFile | None, limit: int, label: str) -> bytes:
    if upload is None:
        return b""
    data = await upload.read()
    if len(data) > limit:
        raise HTTPException(413, f"{label} too large (limit {limit} bytes)")
    return data


@router.post("/capacity")
async def carrier_capacity(
    carrier: UploadFile = File(...),  # noqa: B008
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    suffix = Path(carrier.filename or "carrier.png").suffix.lower()
    data = await _read_upload(carrier, _MAX_CARRIER_BYTES, "carrier")
    if not data:
        raise HTTPException(400, "carrier file is empty")
    fd, tmp_name = tempfile.mkstemp(suffix=suffix or ".bin")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        try:
            report = await asyncio.to_thread(capacity_report, tmp_name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    report["original_name"] = Path(carrier.filename or "carrier").name
    return report


@router.post("/embed")
async def embed_carrier(
    request: Request,
    carrier: UploadFile = File(...),  # noqa: B008
    mode: str = Form("trailer"),
    passphrase: str = Form(""),
    launcher: str = Form("none"),
    payload_id: str = Form(""),
    payload_file: UploadFile | None = File(None),  # noqa: B008
    name: str = Form(""),
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    mode = (mode or "trailer").lower()
    if mode not in _ALLOWED_MODES:
        raise HTTPException(400, f"mode must be one of {sorted(_ALLOWED_MODES)}")
    launcher_kind = (launcher or "none").lower().lstrip(".")
    if launcher_kind in ("", "none"):
        launcher_kind = "none"
    elif launcher_kind in ("command", "bash"):
        launcher_kind = "sh"
    if launcher_kind not in _ALLOWED_LAUNCHERS:
        raise HTTPException(
            400, "launcher must be one of ps1, sh, cmd, none (lnk is not supported)"
        )

    original_name = Path(carrier.filename or "carrier.png").name
    suffix = Path(original_name).suffix.lower()
    carrier_bytes = await _read_upload(carrier, _MAX_CARRIER_BYTES, "carrier")
    if not carrier_bytes:
        raise HTTPException(400, "carrier file is empty")

    storage = _storage(request)
    payload_ref = ""
    payload_bytes = b""
    if payload_file is not None and (payload_file.filename or ""):
        payload_bytes = await _read_upload(payload_file, _MAX_PAYLOAD_BYTES, "payload")
    elif payload_id.strip():
        manifest = await asyncio.to_thread(storage.get_payload, payload_id.strip())
        if manifest is None:
            raise HTTPException(404, "Payload not found")
        payload_ref = str(manifest.get("payload_id") or manifest.get("id") or "")
        config_path = None
        for art in manifest.get("artifacts", []) or []:
            if art.get("kind") == "config":
                config_path = Path(str(art.get("path", "")))
                break
        if config_path is not None and config_path.is_file():
            payload_bytes = config_path.read_bytes()
        else:
            payload_bytes = str(manifest.get("config_yaml", "")).encode("utf-8")
    if not payload_bytes:
        raise HTTPException(400, "Select a payload or upload a payload file")

    carrier_id = uuid4().hex
    directory = carrier_dir(_config(request), carrier_id)
    directory.mkdir(parents=True, exist_ok=True)
    input_path = directory / f"input{suffix}"
    output_path = directory / f"carrier{suffix}"
    input_path.write_bytes(carrier_bytes)
    try:
        result = await asyncio.to_thread(
            embed,
            str(input_path),
            payload_bytes,
            mode,
            passphrase,
            output_path=str(output_path),
        )
    except ValueError as exc:
        shutil.rmtree(directory, ignore_errors=True)
        detail = str(exc)
        if "too large" in detail.lower():
            detail += ". Try mode=trailer or polyglot with a larger carrier."
        raise HTTPException(400, detail) from exc
    finally:
        input_path.unlink(missing_ok=True)

    try:
        extracted = await asyncio.to_thread(extract, str(output_path), mode, passphrase)
    except Exception as exc:
        shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(500, f"Carrier verification failed: {exc}") from exc
    verify = {
        "ok": hashlib.sha256(extracted).hexdigest() == hashlib.sha256(payload_bytes).hexdigest(),
        "sha256": hashlib.sha256(extracted).hexdigest(),
        "expected_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "size": len(extracted),
    }
    if not verify["ok"]:
        shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(500, "Carrier verification hash mismatch")

    launcher_path = ""
    launcher_name = ""
    if launcher_kind != "none":
        try:
            filename, text = generate_launcher(
                launcher_kind,
                output_path.name,
                payload_ref,
                passphrase,
                _listener_url(request),
            )
        except ValueError as exc:
            shutil.rmtree(directory, ignore_errors=True)
            raise HTTPException(400, str(exc)) from exc
        if filename:
            lp = directory / filename
            lp.write_text(text, encoding="utf-8")
            if filename.endswith(".sh"):
                lp.chmod(0o755)
            launcher_path = str(lp)
            launcher_name = filename

    manifest = {
        "id": carrier_id,
        "payload_id": payload_ref,
        "name": name.strip() or output_path.name,
        "mode": mode,
        "carrier_type": result["carrier_type"],
        "original_name": original_name,
        "carrier_path": str(output_path),
        "launcher_path": launcher_path,
        "carrier_sha256": result["carrier_sha256"],
        "payload_sha256": result["payload_sha256"],
        "payload_size": len(payload_bytes),
        "capacity_used": result["capacity_used"],
        "created_at": time.time(),
    }
    await asyncio.to_thread(storage.create_carrier, manifest)
    record = await asyncio.to_thread(storage.get_carrier, carrier_id)
    return {
        "carrier_id": carrier_id,
        "output_name": output_path.name,
        "carrier": record or manifest,
        "launcher_name": launcher_name,
        "verify": verify,
        "capacity": result["capacity_used"],
        "stub_url": (
            f"{_listener_url(request).rsplit('/ingest', 1)[0].rstrip('/')}/carrier/{payload_ref}"
            if payload_ref
            else ""
        ),
    }


@router.get("")
async def list_carriers(
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _storage(request)
    carriers = await asyncio.to_thread(storage.list_carriers)
    return {"carriers": carriers, "total": len(carriers)}


@router.get("/{carrier_id}")
async def get_carrier(
    carrier_id: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _storage(request)
    carrier = await asyncio.to_thread(storage.get_carrier, carrier_id)
    if carrier is None:
        raise HTTPException(404, "Carrier not found")
    return dict(carrier)


@router.get("/{carrier_id}/download/carrier")
async def download_carrier(
    carrier_id: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> FileResponse:
    storage = _storage(request)
    carrier = await asyncio.to_thread(storage.get_carrier, carrier_id)
    if carrier is None:
        raise HTTPException(404, "Carrier not found")
    path = Path(str(carrier.get("carrier_path", "")))
    if not path.is_file():
        raise HTTPException(404, "Carrier file missing")
    return FileResponse(str(path), filename=path.name)


@router.get("/{carrier_id}/download/launcher")
async def download_launcher(
    carrier_id: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> FileResponse:
    storage = _storage(request)
    carrier = await asyncio.to_thread(storage.get_carrier, carrier_id)
    if carrier is None:
        raise HTTPException(404, "Carrier not found")
    launcher_path = str(carrier.get("launcher_path") or "")
    path = Path(launcher_path) if launcher_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, "Launcher not found")
    return FileResponse(str(path), filename=path.name)


@router.post("/{carrier_id}/verify")
async def verify_carrier(
    carrier_id: str,
    body: VerifyBody,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _storage(request)
    carrier = await asyncio.to_thread(storage.get_carrier, carrier_id)
    if carrier is None:
        raise HTTPException(404, "Carrier not found")
    path = Path(str(carrier.get("carrier_path", "")))
    if not path.is_file():
        raise HTTPException(404, "Carrier file missing")
    try:
        extracted = await asyncio.to_thread(
            extract, str(path), str(carrier.get("mode") or "auto"), body.passphrase
        )
    except ValueError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "payload_sha256": "",
            "expected_sha256": carrier.get("payload_sha256", ""),
            "preview": "",
        }
    sha = hashlib.sha256(extracted).hexdigest()
    return {
        "ok": sha == carrier.get("payload_sha256"),
        "payload_sha256": sha,
        "expected_sha256": carrier.get("payload_sha256", ""),
        "size": len(extracted),
        "preview": extracted[:600].decode("utf-8", errors="replace"),
    }


@router.delete("/{carrier_id}")
async def delete_carrier(
    carrier_id: str,
    request: Request,
    user: str = Depends(get_current_user_api),
) -> dict[str, Any]:
    storage = _storage(request)
    carrier = await asyncio.to_thread(storage.delete_carrier, carrier_id)
    if carrier is None:
        raise HTTPException(404, "Carrier not found")
    root = carriers_root(_config(request)).resolve()
    target = carrier_dir(_config(request), carrier["id"]).resolve()
    if target.is_relative_to(root) and target.exists():
        await asyncio.to_thread(shutil.rmtree, target, True)
    return {"status": "deleted", "id": carrier["id"]}
