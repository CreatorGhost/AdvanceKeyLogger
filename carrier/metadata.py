"""Metadata/chunk readers and writers for PNG, JPEG, and MP4 carriers."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

PNG_SIG = b"\x89PNG\r\n\x1a\n"
MP4_UUID = b"AKLCARRIER000001"  # 16 bytes
PNG_METADATA_LIMIT = 4 * 1024 * 1024
JPEG_METADATA_LIMIT = 65535 - 4
MP4_METADATA_LIMIT = 64 * 1024 * 1024


def _find_magic(data: bytes, magic: bytes) -> bytes | None:
    idx = data.rfind(magic)
    if idx < 0:
        return None
    return data[idx:]


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _png_chunks(data: bytes):
    if not data.startswith(PNG_SIG):
        raise ValueError("not a PNG file")
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        start = pos
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("truncated PNG chunk")
        yield ctype, start, end, data[pos + 8 : pos + 8 + length]
        pos = end


def embed_png(data: bytes, blob: bytes, max_size: int = PNG_METADATA_LIMIT) -> bytes:
    if len(blob) > max_size:
        raise ValueError(
            f"payload too large for PNG metadata ({len(blob)} bytes > "
            f"{max_size} bytes); use trailer mode"
        )
    iend_start = None
    for ctype, start, _end, _payload in _png_chunks(data):
        if ctype == b"IEND":
            iend_start = start
            break
    if iend_start is None:
        raise ValueError("PNG missing IEND chunk")
    text_chunk = _png_chunk(b"tEXt", b"Comment\x00" + blob)
    return data[:iend_start] + text_chunk + data[iend_start:]


def extract_png(data: bytes) -> bytes | None:
    try:
        for ctype, _start, _end, payload in _png_chunks(data):
            if ctype == b"tEXt":
                _key, sep, text = payload.partition(b"\x00")
                if sep:
                    found = _find_magic(text, b"AKLC1")
                    if found is not None:
                        return found
            elif ctype == b"zTXt":
                key, sep, rest = payload.partition(b"\x00")
                if sep and rest[:1] == b"\x00":
                    try:
                        text = zlib.decompress(rest[1:])
                    except Exception:
                        continue
                    found = _find_magic(text, b"AKLC1")
                    if found is not None:
                        return found
            elif ctype == b"iTXt" and b"AKLC1" in payload:
                found = _find_magic(payload, b"AKLC1")
                if found is not None:
                    return found
    except ValueError:
        return None
    return None


def embed_jpeg(data: bytes, blob: bytes, max_size: int = JPEG_METADATA_LIMIT) -> bytes:
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG file")
    if len(blob) > max_size:
        raise ValueError(
            f"payload too large for JPEG metadata ({len(blob)} bytes > "
            f"{max_size} bytes); use trailer mode"
        )
    segment = b"\xff\xfe" + struct.pack(">H", len(blob) + 2) + blob
    return data[:2] + segment + data[2:]


def extract_jpeg(data: bytes) -> bytes | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        if marker == 0xDA:
            break
        if pos + 2 > len(data):
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > len(data):
            break
        segment = data[pos + 2 : pos + seg_len]
        if marker == 0xFE:
            found = _find_magic(segment, b"AKLC1")
            if found is not None:
                return found
        pos += seg_len
    return None


def embed_mp4(data: bytes, blob: bytes, max_size: int = MP4_METADATA_LIMIT) -> bytes:
    if len(blob) > max_size:
        raise ValueError(
            f"payload too large for MP4 metadata ({len(blob)} bytes > "
            f"{max_size} bytes); use trailer mode"
        )
    size = 8 + 16 + len(blob)
    box = struct.pack(">I", size) + b"uuid" + MP4_UUID + blob
    return data + box


def extract_mp4(data: bytes) -> bytes | None:
    pos = 0
    total = len(data)
    while pos + 8 <= total:
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        box_type = data[pos + 4 : pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > total:
                break
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = total - pos
        if size < header or pos + size > total:
            break
        if box_type == b"uuid" and size >= header + 16:
            usertype = data[pos + header : pos + header + 16]
            if usertype == MP4_UUID:
                payload = data[pos + header + 16 : pos + size]
                found = _find_magic(payload, b"AKLC1")
                if found is not None:
                    return found
        pos += size
    return None


def metadata_capacity(suffix: str) -> int | None:
    suffix = suffix.lower()
    if suffix == ".png":
        return PNG_METADATA_LIMIT
    if suffix in (".jpg", ".jpeg"):
        return JPEG_METADATA_LIMIT
    if suffix in (".mp4", ".mov", ".m4v"):
        return MP4_METADATA_LIMIT
    return None


def embed_metadata(data: bytes, suffix: str, blob: bytes) -> bytes:
    suffix = suffix.lower()
    if suffix == ".png":
        return embed_png(data, blob)
    if suffix in (".jpg", ".jpeg"):
        return embed_jpeg(data, blob)
    if suffix in (".mp4", ".mov", ".m4v"):
        return embed_mp4(data, blob)
    raise ValueError(f"metadata mode is not supported for '{suffix or 'unknown'}' carriers")


def extract_metadata(data: bytes, suffix: str) -> bytes | None:
    suffix = suffix.lower()
    if suffix == ".png":
        return extract_png(data)
    if suffix in (".jpg", ".jpeg"):
        return extract_jpeg(data)
    if suffix in (".mp4", ".mov", ".m4v"):
        return extract_mp4(data)
    # Extension may be missing/wrong: sniff magic headers.
    if data.startswith(PNG_SIG):
        return extract_png(data)
    if data.startswith(b"\xff\xd8"):
        return extract_jpeg(data)
    if len(data) >= 8 and data[4:8] in (b"ftyp", b"moov", b"mdat", b"uuid"):
        return extract_mp4(data)
    return None


def metadata_capacity_for_path(path: str | Path) -> int | None:
    return metadata_capacity(Path(path).suffix)
