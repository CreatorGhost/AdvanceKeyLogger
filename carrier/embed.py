"""Carrier embed/extract orchestration across trailer, metadata, LSB, polyglot."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
from typing import Any

from carrier import lsb, metadata

MAGIC = b"AKLC1"
VERSION = 1
MODE_CODES = {"trailer": 1, "metadata": 2, "lsb": 3, "polyglot": 4}
CODE_MODES = {v: k for k, v in MODE_CODES.items()}
PBKDF2_ITERATIONS = 200_000
SALT_LEN = 16
NONCE_LEN = 12

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
_VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"}


def derive_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return kdf.derive((passphrase or "").encode("utf-8"))


def build_blob(payload_bytes: bytes, mode: str, passphrase: str = "") -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    mode_code = MODE_CODES.get(mode.lower())
    if mode_code is None:
        raise ValueError(f"unknown carrier mode: {mode}")
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    key = derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, payload_bytes, None)
    header = MAGIC + bytes([VERSION, mode_code]) + salt + nonce + struct.pack(">I", len(ciphertext))
    return header + ciphertext


def decode_blob(blob: bytes, passphrase: str = "") -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    header_len = len(MAGIC) + 2 + SALT_LEN + NONCE_LEN + 4
    if len(blob) < header_len or not blob.startswith(MAGIC):
        raise ValueError("carrier payload header missing")
    version = blob[len(MAGIC)]
    if version != VERSION:
        raise ValueError(f"unsupported carrier version: {version}")
    offset = len(MAGIC) + 2
    salt = blob[offset : offset + SALT_LEN]
    offset += SALT_LEN
    nonce = blob[offset : offset + NONCE_LEN]
    offset += NONCE_LEN
    length = struct.unpack(">I", blob[offset : offset + 4])[0]
    offset += 4
    ciphertext = blob[offset : offset + length]
    if len(ciphertext) != length:
        raise ValueError("carrier payload truncated")
    key = derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise ValueError("decryption failed (wrong passphrase or corrupted carrier)") from exc


def _blob_at(data: bytes, offset: int) -> bytes:
    header_len = len(MAGIC) + 2 + SALT_LEN + NONCE_LEN + 4
    if offset + header_len > len(data):
        raise ValueError("carrier payload header truncated")
    length = struct.unpack(
        ">I", data[offset + len(MAGIC) + 2 + SALT_LEN + NONCE_LEN : offset + header_len]
    )[0]
    end = offset + header_len + length
    if end > len(data):
        raise ValueError("carrier payload truncated")
    return data[offset:end]


def _extract_trailer(data: bytes, passphrase: str) -> bytes:
    search_end = len(data)
    while True:
        idx = data.rfind(MAGIC, 0, search_end)
        if idx < 0:
            raise ValueError("no carrier payload found")
        try:
            blob = _blob_at(data, idx)
            return decode_blob(blob, passphrase)
        except ValueError as exc:
            if "decryption failed" in str(exc) or "truncated" in str(exc):
                raise
            search_end = idx
            if search_end <= 0:
                raise ValueError("no carrier payload found") from exc


def carrier_type_for_name(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in _IMAGE_EXTENSIONS:
        return "image"
    if suffix in _VIDEO_EXTENSIONS:
        return "video"
    raise ValueError(f"unsupported carrier file type: {suffix or '(none)'}")


def capacity_report(carrier_path: str | Path) -> dict[str, Any]:
    path = Path(carrier_path)
    data = path.read_bytes()
    suffix = path.suffix.lower()
    carrier_type = carrier_type_for_name(path.name)
    report: dict[str, Any] = {
        "carrier_type": carrier_type,
        "format": suffix.lstrip("."),
        "size": len(data),
        "dimensions": "",
        "capacities": {
            "trailer": "unlimited",
            "polyglot": "unlimited",
            "metadata": metadata.metadata_capacity(suffix),
            "lsb": lsb.lsb_capacity_for_path(path),
        },
    }
    if carrier_type == "image":
        try:
            width, height = lsb.lsb_dimensions(data)
            report["dimensions"] = f"{width}x{height}"
        except Exception:
            pass
    return report


def embed(
    carrier_path: str | Path,
    payload_bytes: bytes,
    mode: str,
    passphrase: str = "",
    *,
    split: int = 1,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    if split != 1:
        raise ValueError("split carriers are not implemented")
    path = Path(carrier_path)
    mode = str(mode or "trailer").lower()
    if mode not in MODE_CODES:
        raise ValueError(f"mode must be one of {sorted(MODE_CODES)}")
    carrier_bytes = path.read_bytes()
    suffix = path.suffix.lower()
    carrier_type = carrier_type_for_name(path.name)
    blob = build_blob(payload_bytes, mode, passphrase)

    if mode in ("trailer", "polyglot"):
        out_bytes = carrier_bytes + blob
        capacity_used = 0.0
    elif mode == "metadata":
        out_bytes = metadata.embed_metadata(carrier_bytes, suffix, blob)
        cap = metadata.metadata_capacity(suffix)
        capacity_used = round(len(blob) / cap, 4) if cap else 0.0
    else:  # lsb
        if suffix not in {".png", ".bmp"}:
            raise ValueError("LSB mode requires a PNG or BMP carrier")
        capacity = lsb.lsb_capacity_from_bytes(carrier_bytes)
        if 4 + len(blob) > capacity:
            raise ValueError(
                f"payload too large for LSB ({len(blob) + 4} bytes needed, "
                f"{capacity} bytes capacity); use trailer mode"
            )
        out_bytes = lsb.lsb_embed(carrier_bytes, blob, suffix)
        capacity_used = round((len(blob) + 4) / capacity, 4) if capacity else 0.0

    out_path = (
        Path(output_path)
        if output_path is not None
        else path.with_name(f"{path.stem}.carrier{path.suffix}")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out_bytes)
    return {
        "output_path": str(out_path),
        "carrier_sha256": hashlib.sha256(out_bytes).hexdigest(),
        "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "capacity_used": capacity_used,
        "carrier_type": carrier_type,
        "mode": mode,
        "output_size": len(out_bytes),
    }


def extract(carrier_path: str | Path, mode: str = "auto", passphrase: str = "") -> bytes:
    path = Path(carrier_path)
    data = path.read_bytes()
    suffix = path.suffix.lower()
    mode = str(mode or "auto").lower()
    if mode not in {"auto", "trailer", "metadata", "lsb", "polyglot"}:
        raise ValueError(f"mode must be auto|{'|'.join(MODE_CODES)}")

    if mode in ("trailer", "polyglot"):
        return _extract_trailer(data, passphrase)
    if mode == "metadata":
        raw = metadata.extract_metadata(data, suffix)
        if raw is None:
            raise ValueError("no metadata payload found")
        idx = raw.rfind(MAGIC)
        if idx < 0:
            raise ValueError("no metadata payload found")
        return decode_blob(raw[idx:], passphrase)
    if mode == "lsb":
        raw = lsb.lsb_extract(data)
        idx = raw.rfind(MAGIC)
        if idx < 0:
            raise ValueError("no LSB payload found")
        return decode_blob(raw[idx:], passphrase)

    # auto: trailer -> metadata -> lsb
    errors: list[str] = []
    try:
        return _extract_trailer(data, passphrase)
    except ValueError as exc:
        errors.append(str(exc))
        if "decryption failed" in str(exc) or "truncated" in str(exc):
            raise
    raw_meta = metadata.extract_metadata(data, suffix)
    if raw_meta is not None:
        idx = raw_meta.rfind(MAGIC)
        if idx >= 0:
            return decode_blob(raw_meta[idx:], passphrase)
    try:
        raw_lsb = lsb.lsb_extract(data)
    except Exception:
        raw_lsb = None
    if raw_lsb:
        idx = raw_lsb.rfind(MAGIC)
        if idx >= 0:
            return decode_blob(raw_lsb[idx:], passphrase)
    raise ValueError("no carrier payload found" + (f" ({errors[0]})" if errors else ""))
