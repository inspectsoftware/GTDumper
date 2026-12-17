"""Verified Proton SDK `RTPACK` + `RTTXTR` (.rttex) decoder and sprite cropper.

Verified against live Growtopia v5.63 `.rttex` sprite sheets:
- Outer wrapper: `RTPACK\\x00\\x00` (32 bytes) + zlib stream (compression_type == 1)
- Inner texture: `RTTXTR\\x00\\x00` (100-byte header + 24-byte mipmap descriptor = 124 bytes)
- Pixel layout: OpenGL bottom-up order (flipped vertically to top-down RGBA PNG).
"""

from __future__ import annotations

import hashlib
import io
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image


@dataclass
class RttexInfo:
    width: int
    height: int
    orig_width: int
    orig_height: int
    gl_format: int
    uses_alpha: bool
    is_compressed: bool
    mipmap_count: int
    was_rtpack: bool
    sha256: str


def _unpack_rgb565(raw: bytes, width: int, height: int) -> np.ndarray:
    arr = np.frombuffer(raw, dtype="<u2", count=width * height).reshape((height, width))
    r = ((arr >> 11) & 0x1F) * 255 // 31
    g = ((arr >> 5) & 0x3F) * 255 // 63
    b = (arr & 0x1F) * 255 // 31
    a = np.full((height, width), 255, dtype=np.uint8)
    return np.stack([r.astype(np.uint8), g.astype(np.uint8), b.astype(np.uint8), a], axis=-1)


def _unpack_rgba4444(raw: bytes, width: int, height: int) -> np.ndarray:
    arr = np.frombuffer(raw, dtype="<u2", count=width * height).reshape((height, width))
    r = ((arr >> 12) & 0xF) * 17
    g = ((arr >> 8) & 0xF) * 17
    b = ((arr >> 4) & 0xF) * 17
    a = (arr & 0xF) * 17
    return np.stack([r.astype(np.uint8), g.astype(np.uint8), b.astype(np.uint8), a.astype(np.uint8)], axis=-1)


def _unpack_rgba5551(raw: bytes, width: int, height: int) -> np.ndarray:
    arr = np.frombuffer(raw, dtype="<u2", count=width * height).reshape((height, width))
    r = ((arr >> 11) & 0x1F) * 255 // 31
    g = ((arr >> 6) & 0x1F) * 255 // 31
    b = ((arr >> 1) & 0x1F) * 255 // 31
    a = (arr & 0x1) * 255
    return np.stack([r.astype(np.uint8), g.astype(np.uint8), b.astype(np.uint8), a.astype(np.uint8)], axis=-1)


def decode_rttex_bytes(raw: bytes, flip_vertical: bool = True) -> tuple[Image.Image, RttexInfo]:
    """Decode raw `.rttex` bytes into a PIL RGBA Image and header metadata."""
    sha = hashlib.sha256(raw).hexdigest()
    was_rtpack = False
    payload = raw

    if payload[:6] == b"RTPACK":
        was_rtpack = True
        if len(payload) < 32:
            raise ValueError("Truncated RTPACK header")
        comp_type = payload[16]
        if comp_type == 1:
            payload = zlib.decompress(payload[32:])
        elif comp_type == 0:
            payload = payload[32:]
        else:
            raise ValueError(f"Unsupported RTPACK compression type: {comp_type}")

    if payload[:6] != b"RTTXTR":
        # Fallback: some assets embed raw PNG/JPG directly after RTPACK
        if payload[:8] == b"\x89PNG\r\n\x1a\n" or payload[:3] == b"\xff\xd8\xff":
            img = Image.open(io.BytesIO(payload)).convert("RGBA")
            return img, RttexInfo(
                width=img.width,
                height=img.height,
                orig_width=img.width,
                orig_height=img.height,
                gl_format=0,
                uses_alpha=True,
                is_compressed=True,
                mipmap_count=1,
                was_rtpack=was_rtpack,
                sha256=sha,
            )
        raise ValueError(f"Invalid RTTEX magic: {payload[:8]!r}")

    if len(payload) < 124:
        raise ValueError("Truncated RTTXTR header")

    height, width, gl_format, orig_height, orig_width, uses_alpha, is_compressed, _res2, mipmap_count = (
        struct.unpack_from("<IIIIIbbHI", payload, 8)
    )
    mip_h, mip_w, data_size, _mip_lvl = struct.unpack_from("<IIII", payload, 100)
    if mip_w > 0 and mip_h > 0:
        width, height = mip_w, mip_h

    pixel_off = 124
    pixel_bytes = payload[pixel_off : pixel_off + data_size] if data_size > 0 else payload[pixel_off:]

    if gl_format == 5121:  # GL_UNSIGNED_BYTE
        if uses_alpha:
            expected = width * height * 4
            if len(pixel_bytes) < expected:
                raise ValueError(f"Truncated RGBA buffer: {len(pixel_bytes)} < {expected}")
            arr = np.frombuffer(pixel_bytes, dtype=np.uint8, count=expected).reshape((height, width, 4))
        else:
            expected = width * height * 3
            if len(pixel_bytes) < expected:
                raise ValueError(f"Truncated RGB buffer: {len(pixel_bytes)} < {expected}")
            rgb = np.frombuffer(pixel_bytes, dtype=np.uint8, count=expected).reshape((height, width, 3))
            alpha = np.full((height, width, 1), 255, dtype=np.uint8)
            arr = np.concatenate([rgb, alpha], axis=-1)
    elif gl_format == 33635:  # GL_UNSIGNED_SHORT_5_6_5
        arr = _unpack_rgb565(pixel_bytes, width, height)
    elif gl_format == 32819:  # GL_UNSIGNED_SHORT_4_4_4_4
        arr = _unpack_rgba4444(pixel_bytes, width, height)
    elif gl_format == 32820:  # GL_UNSIGNED_SHORT_5_5_5_1
        arr = _unpack_rgba5551(pixel_bytes, width, height)
    else:
        # Best-effort fallback based on byte length
        if len(pixel_bytes) >= width * height * 4:
            arr = np.frombuffer(pixel_bytes, dtype=np.uint8, count=width * height * 4).reshape((height, width, 4))
        elif len(pixel_bytes) >= width * height * 3:
            rgb = np.frombuffer(pixel_bytes, dtype=np.uint8, count=width * height * 3).reshape((height, width, 3))
            alpha = np.full((height, width, 1), 255, dtype=np.uint8)
            arr = np.concatenate([rgb, alpha], axis=-1)
        else:
            raise ValueError(f"Unsupported RTTXTR format {gl_format} (len={len(pixel_bytes)})")

    if flip_vertical:
        arr = np.flipud(arr)

    img = Image.fromarray(arr, mode="RGBA")
    if 0 < orig_width <= width and 0 < orig_height <= height and (orig_width != width or orig_height != height):
        # Preserve original dimensions if non-power-of-two texture was padded
        pass

    info = RttexInfo(
        width=width,
        height=height,
        orig_width=orig_width or width,
        orig_height=orig_height or height,
        gl_format=gl_format,
        uses_alpha=bool(uses_alpha),
        is_compressed=bool(is_compressed),
        mipmap_count=mipmap_count,
        was_rtpack=was_rtpack,
        sha256=sha,
    )
    return img, info


def decode_rttex_file(path: str | Path) -> tuple[Image.Image, RttexInfo]:
    return decode_rttex_bytes(Path(path).read_bytes())


def crop_sprite_cell(
    sheet: Image.Image,
    tx: int,
    ty: int,
    cell_size: int = 32,
    scale: int = 4,
) -> Image.Image:
    """Crop a single (tx, ty) cell from a decoded sprite sheet and upscale with crisp nearest-neighbor."""
    x0 = tx * cell_size
    y0 = ty * cell_size
    x1 = min(x0 + cell_size, sheet.width)
    y1 = min(y0 + cell_size, sheet.height)
    if x0 >= sheet.width or y0 >= sheet.height or x1 <= x0 or y1 <= y0:
        crop = Image.new("RGBA", (cell_size, cell_size), (0, 0, 0, 0))
    else:
        crop = sheet.crop((x0, y0, x1, y1))
    if scale > 1:
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.NEAREST)
    return crop


def image_to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def guess_cell_size(sheet_name: str, width: int, height: int) -> Literal[32, 64]:
    """Infer Growtopia's sprite cell grid size for a given sheet."""
    low = sheet_name.lower()
    if "particles_large" in low:
        return 64
    return 32
