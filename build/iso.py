"""Minimal pure-Python ISO9660 image builder for delivery bundles."""

from __future__ import annotations

import struct
import time
from typing import Any

SECTOR = 2048


def _both16(value: int) -> bytes:
    return struct.pack("<H", value) + struct.pack(">H", value)


def _both32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _date7(ts: float | None = None) -> bytes:
    t = time.gmtime(ts if ts is not None else time.time())
    year = max(0, t.tm_year - 1900)
    return bytes([year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0])


def _date17() -> bytes:
    return time.strftime("%Y%m%d%H%M%S00", time.gmtime()).encode("ascii")


def _make_iso_name(name: str) -> bytes:
    """Normalize a filename to ISO9660 8.3 + version."""
    raw = name.upper().replace(" ", "_")
    if "." in raw:
        base, _, ext = raw.partition(".")
    else:
        base, ext = raw, ""
    base = "".join(ch for ch in base if ch.isalnum() or ch == "_")[:8] or "FILE"
    ext = "".join(ch for ch in ext if ch.isalnum())[:3]
    return (f"{base}.{ext}" if ext else base).encode("ascii") + b";1"


def _dir_record(name: bytes, extent: int, size: int, is_dir: bool, date7: bytes) -> bytes:
    flags = 0x02 if is_dir else 0x00
    rec = bytearray()
    rec += b"\x00"
    rec += b"\x00"
    rec += _both32(extent)
    rec += _both32(size)
    rec += date7
    rec += bytes([flags, 0, 0])
    rec += _both16(1)
    rec += bytes([len(name)])
    rec += name
    if len(name) % 2:
        rec += b"\x00"
    rec[0] = len(rec)
    return bytes(rec)


def build_iso(files: dict[str, bytes | str], volume_id: str = "PACKAGE") -> bytes:
    """Build a minimal ISO9660 image containing *files* (8.3 names)."""
    normalized: list[tuple[str, bytes]] = []
    used: set[str] = set()
    for name, content in files.items():
        iso_name = _make_iso_name(name).decode("ascii")
        if iso_name in used:
            continue
        used.add(iso_name)
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        normalized.append((iso_name, data))

    pvd_lba = 16
    terminator_lba = 17
    path_table_lba = 18
    root_lba = 19
    next_lba = 20
    layout: list[tuple[str, bytes, int, int]] = []
    for iso_name, data in normalized:
        sectors = max(1, (len(data) + SECTOR - 1) // SECTOR)
        layout.append((iso_name, data, next_lba, len(data)))
        next_lba += sectors
    total_sectors = max(next_lba, 20)

    date7 = _date7()
    root_entries: list[bytes] = [
        _dir_record(b"\x00", root_lba, SECTOR, True, date7),
        _dir_record(b"\x01", root_lba, SECTOR, True, date7),
    ]
    for iso_name, _data, lba, size in layout:
        root_entries.append(_dir_record(iso_name.encode("ascii"), lba, size, False, date7))
    root_dir = b"".join(root_entries)
    if len(root_dir) > SECTOR:
        raise ValueError("too many files for single-sector ISO root directory")
    root_dir = root_dir.ljust(SECTOR, b"\x00")

    path_table = (
        bytes([1, 0]) + struct.pack("<I", root_lba) + struct.pack("<H", 1) + b"\x00\x00"
    ).ljust(SECTOR, b"\x00")

    pvd = bytearray(SECTOR)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    pvd[8:40] = b" " * 32
    vol = volume_id.upper().encode("ascii", errors="ignore")[:32].ljust(32, b" ")
    pvd[40:72] = vol
    pvd[80:88] = _both32(total_sectors)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(SECTOR)
    pvd[132:140] = _both32(len(path_table.rstrip(b"\x00")))
    pvd[140:144] = struct.pack("<I", path_table_lba)
    pvd[144:148] = struct.pack("<I", 0)
    pvd[148:152] = struct.pack(">I", 0)
    pvd[152:156] = struct.pack(">I", 0)
    root_rec = _dir_record(b"\x00", root_lba, SECTOR, True, date7)
    pvd[156 : 156 + len(root_rec)] = root_rec
    for start in (190, 318, 446, 574):
        pvd[start : start + 128] = b" " * 128
    for start in (702, 739, 776):
        pvd[start : start + 37] = b" " * 37
    now17 = _date17()
    for start in (950, 970, 990, 1010):
        pvd[start : start + 17] = now17
    pvd[1030] = 1

    terminator = bytearray(SECTOR)
    terminator[0] = 255
    terminator[1:6] = b"CD001"
    terminator[6] = 1

    image = bytearray(b"\x00" * (total_sectors * SECTOR))
    image[pvd_lba * SECTOR : (pvd_lba + 1) * SECTOR] = pvd
    image[terminator_lba * SECTOR : (terminator_lba + 1) * SECTOR] = terminator
    image[path_table_lba * SECTOR : (path_table_lba + 1) * SECTOR] = path_table
    image[root_lba * SECTOR : (root_lba + 1) * SECTOR] = root_dir
    for _iso_name, data, lba, _size in layout:
        start = lba * SECTOR
        image[start : start + len(data)] = data
    return bytes(image)


def build_payload_iso(
    *,
    payload_id: str,
    target: str,
    config_yaml: str,
    script_name: str = "",
    script_text: str = "",
    stub_name: str = "",
    stub_text: str = "",
    launcher_text: str = "",
    clickfix_html: str = "",
    manifest: dict[str, Any] | None = None,
) -> bytes:
    """Assemble the delivery files into an ISO9660 bundle."""
    import json

    files: dict[str, bytes | str] = {
        "CONFIG.YML": config_yaml,
        "MANIFEST.TXT": json.dumps(
            manifest or {"payload_id": payload_id, "target_os": target}, indent=2
        ),
        "AUTORUN.INF": "[autorun]\nopen=DEPLOY.CMD\n",
    }
    if script_text:
        if target == "windows":
            files["DEPLOY.PS1"] = script_text
            files["DEPLOY.CMD"] = (
                "@echo off\r\n"
                'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0DEPLOY.PS1" %*\r\n'
            )
        else:
            files["DEPLOY.SH"] = script_text
    if stub_text:
        files["STUB.PS1" if target == "windows" else "STUB.PY"] = stub_text
    if launcher_text:
        files["LAUNCH.PS1"] = launcher_text
        if target == "windows":
            files["LAUNCH.CMD"] = (
                "@echo off\r\n"
                'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0LAUNCH.PS1" %*\r\n'
            )
    if clickfix_html:
        files["CLICKFX.HTM"] = clickfix_html
    return build_iso(files, volume_id=f"PAYLOAD-{payload_id[:8]}")
