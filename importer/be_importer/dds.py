"""Lossless uncompressed DDS decoder and pure-Python PNG encoder.

Supports all DDS formats used by Butterfly Escape PC:
- 32-bit BGRA (sprites, UI atlases, 3D model skins) -> 8-bit RGBA PNG (color type 6)
- 24-bit BGR (opaque 3D atlas `Textures.dds`) -> 8-bit RGB PNG (color type 2)
- 8-bit A8 (`LevelA*.dds` foreground masks) -> 8-bit Grayscale PNG (color type 0)
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Union


@dataclass(frozen=True)
class DecodedImage:
    width: int
    height: int
    channels: int  # 1 (L), 3 (RGB), or 4 (RGBA)
    pixels: bytes  # tightly packed row-major bytes
    opaque: bool   # True if no transparency (channels != 4 or all alpha == 255)


def write_png(path: Union[str, Path], width: int, height: int, channels: int, pixels: bytes) -> None:
    """Write an 8-bit PNG (L, RGB, or RGBA) using Python stdlib zlib only."""
    color_type = {1: 0, 3: 2, 4: 6}[channels]
    stride = width * channels
    expected = stride * height
    if len(pixels) != expected:
        raise ValueError(f"PNG pixel buffer length mismatch: got {len(pixels)}, expected {expected}")

    # Filter byte 0 (None) per scanline
    raw = bytearray(height * (stride + 1))
    mv = memoryview(pixels)
    for y in range(height):
        dst_off = y * (stride + 1)
        raw[dst_off] = 0
        raw[dst_off + 1 : dst_off + 1 + stride] = mv[y * stride : (y + 1) * stride]

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png_bytes)


def decode_dds(path: Union[str, Path]) -> DecodedImage:
    """Decode an uncompressed DDS file into a tightly packed DecodedImage."""
    data = Path(path).read_bytes()
    if len(data) < 128 or data[:4] != b"DDS ":
        raise ValueError(f"Invalid DDS header: {path}")

    height, width, _pitch = struct.unpack_from("<III", data, 12)
    _pf_flags, fourcc, bit_count = struct.unpack_from("<III", data, 80)
    if fourcc != 0:
        fourcc_str = struct.pack("<I", fourcc).decode("ascii", errors="replace")
        raise ValueError(f"Compressed DDS format '{fourcc_str}' is not supported: {path}")

    px = data[128:]
    if bit_count == 32:
        need = width * height * 4
        if len(px) < need:
            raise ValueError(f"Truncated 32-bit DDS pixel data: {path}")
        buf = bytearray(px[:need])
        # BGRA -> RGBA
        buf[0::4], buf[2::4] = buf[2::4], buf[0::4]
        opaque = min(buf[3::4]) == 255
        return DecodedImage(width=width, height=height, channels=4, pixels=bytes(buf), opaque=opaque)

    if bit_count == 24:
        need = width * height * 3
        if len(px) < need:
            raise ValueError(f"Truncated 24-bit DDS pixel data: {path}")
        buf = bytearray(px[:need])
        # BGR -> RGB
        buf[0::3], buf[2::3] = buf[2::3], buf[0::3]
        return DecodedImage(width=width, height=height, channels=3, pixels=bytes(buf), opaque=True)

    if bit_count == 8:
        need = width * height
        if len(px) < need:
            raise ValueError(f"Truncated 8-bit DDS pixel data: {path}")
        return DecodedImage(width=width, height=height, channels=1, pixels=px[:need], opaque=True)

    raise ValueError(f"Unsupported DDS bit depth {bit_count} in {path}")


def convert_dds_to_png(src_path: Union[str, Path], dst_path: Union[str, Path]) -> DecodedImage:
    """Convert a .dds file losslessly to .png and return the decoded image metadata."""
    img = decode_dds(src_path)
    write_png(dst_path, img.width, img.height, img.channels, img.pixels)
    return img


def read_jpeg_size(path: Union[str, Path]) -> tuple[int, int]:
    """Read (width, height) from a JPEG file header using stdlib only."""
    data = Path(path).read_bytes()
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError(f"Not a JPEG file: {path}")
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            raise ValueError(f"Corrupt JPEG marker stream in {path}")
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack_from(">H", data, i)[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if i + 7 > n:
                break
            height, width = struct.unpack_from(">HH", data, i + 3)
            return int(width), int(height)
        i += seg_len
    raise ValueError(f"Could not determine JPEG dimensions: {path}")
