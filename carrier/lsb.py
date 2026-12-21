"""Pixel LSB steganography for PNG/BMP carriers."""

from __future__ import annotations

import io
import struct
from pathlib import Path

_LSB_EXTENSIONS = {".png", ".bmp"}


def _open_image(data: bytes):
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow is a core dependency
        raise ValueError("Pillow is required for LSB mode") from exc
    return Image.open(io.BytesIO(data))


def lsb_capacity_from_bytes(data: bytes) -> int:
    with _open_image(data) as img:
        width, height = img.size
    total = (width * height * 3) // 8
    return max(0, total - 4)


def lsb_dimensions(data: bytes) -> tuple[int, int]:
    with _open_image(data) as img:
        width, height = img.size
        return int(width), int(height)


def lsb_embed(data: bytes, blob: bytes, suffix: str) -> bytes:
    from PIL import Image

    if suffix.lower() not in _LSB_EXTENSIONS:
        raise ValueError("LSB mode requires a PNG or BMP carrier")
    with _open_image(data) as img:
        rgb = img.convert("RGB")
        width, height = rgb.size
        capacity = (width * height * 3) // 8
        stream = struct.pack(">I", len(blob)) + blob
        if len(stream) > capacity:
            raise ValueError(
                f"payload too large for LSB ({len(stream)} bytes needed, "
                f"{capacity} bytes capacity); use trailer mode"
            )
        pixels = bytearray(rgb.tobytes())
    total_bits = len(stream) * 8
    for bit_index in range(total_bits):
        bit = (stream[bit_index >> 3] >> (7 - (bit_index & 7))) & 1
        pixels[bit_index] = (pixels[bit_index] & 0xFE) | bit
    out_img = Image.frombytes("RGB", (width, height), bytes(pixels))
    buf = io.BytesIO()
    fmt = "BMP" if suffix.lower() == ".bmp" else "PNG"
    out_img.save(buf, format=fmt)
    return buf.getvalue()


def lsb_extract(data: bytes) -> bytes:
    with _open_image(data) as img:
        rgb = img.convert("RGB")
        pixels = rgb.tobytes()
    capacity = len(pixels) // 8
    if capacity < 4:
        raise ValueError("image too small for LSB payload")
    header = bytearray(4)
    for bit_index in range(32):
        bit = pixels[bit_index] & 1
        header[bit_index >> 3] |= bit << (7 - (bit_index & 7))
    length = struct.unpack(">I", bytes(header))[0]
    if length <= 0 or 4 + length > capacity:
        raise ValueError("no LSB payload found")
    payload = bytearray(length)
    base_bit = 32
    for i in range(length):
        value = 0
        for bit in range(8):
            value = (value << 1) | (pixels[base_bit + i * 8 + bit] & 1)
        payload[i] = value
    return bytes(payload)


def lsb_capacity_for_path(path: str | Path) -> int | None:
    p = Path(path)
    if p.suffix.lower() not in _LSB_EXTENSIONS:
        return None
    try:
        return lsb_capacity_from_bytes(p.read_bytes())
    except Exception:
        return None
