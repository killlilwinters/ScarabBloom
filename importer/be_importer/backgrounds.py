"""Wide background builder matching the wide background geometry using conventional filtering only.

Geometry rules (matching app-assets and gfx.cpp):
- 820x620 level/menu/score backgrounds -> 3456x1488 (2.4x vertical scale, 1440 logical width):
    * Centered foreground: exact 2.4x Lanczos upscale (1968x1488) at x = 744, y = 0.
    * Left/right sides (x < 744 and x >= 2712): aspect-preserving cover-scaled,
      Gaussian-blurred backdrop derived solely from the same user image.
    * LevelMainMenu.jpg: strips its 10 px white border first (rebuilding the 10 px bleed
      from the inner 800x600 while preserving the inner 800x600 pixel-for-pixel).
- 800x600 page backgrounds (ButterflyBook, Credits, HowToPlay, LoadScreen, Map) -> 3456x1440:
    * Centered foreground: exact 2.4x Lanczos upscale (1920x1440) at x = 768, y = 0.
    * Left/right sides (x < 768 and x >= 2688): cover-scaled, Gaussian-blurred backdrop.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Tuple, Union

from .dds import read_jpeg_size

ImageBackend = Literal["auto", "pillow", "ffmpeg"]

REMASTER_SCALE = 2.4
REMASTER_LOGICAL_WIDTH = 1440  # 1440 * 2.4 = 3456


@dataclass(frozen=True)
class WideGeometry:
    orig_w: int
    orig_h: int
    target_w: int
    target_h: int
    center_w: int
    center_h: int
    offset_x: int
    cover_w: int
    cover_h: int


def compute_wide_geometry(orig_w: int, orig_h: int) -> WideGeometry:
    """Compute exact wide background geometry."""
    center_w = int(round(orig_w * REMASTER_SCALE))
    center_h = int(round(orig_h * REMASTER_SCALE))
    target_w = int(round(REMASTER_LOGICAL_WIDTH * REMASTER_SCALE))
    target_h = center_h
    if target_w < center_w:
        target_w = center_w
    offset_x = (target_w - center_w) // 2

    # Cover dimensions (aspect-preserving scale to cover target_w x target_h)
    cover_scale = max(target_w / orig_w, target_h / orig_h)
    cover_w = max(target_w, int(math.ceil(orig_w * cover_scale)))
    cover_h = max(target_h, int(math.ceil(orig_h * cover_scale)))

    return WideGeometry(
        orig_w=orig_w,
        orig_h=orig_h,
        target_w=target_w,
        target_h=target_h,
        center_w=center_w,
        center_h=center_h,
        offset_x=offset_x,
        cover_w=cover_w,
        cover_h=cover_h,
    )


def detect_backend(requested: ImageBackend = "auto") -> Literal["pillow", "ffmpeg"]:
    """Resolve an available conventional image processing backend."""
    has_pillow = False
    try:
        import PIL.Image  # noqa: F401
        has_pillow = True
    except ImportError:
        has_pillow = False

    has_ffmpeg = shutil.which("ffmpeg") is not None

    if requested == "pillow":
        if not has_pillow:
            raise RuntimeError("Requested image backend 'pillow' is not installed.")
        return "pillow"
    if requested == "ffmpeg":
        if not has_ffmpeg:
            raise RuntimeError("Requested image backend 'ffmpeg' was not found on PATH.")
        return "ffmpeg"

    if has_pillow:
        return "pillow"
    if has_ffmpeg:
        return "ffmpeg"
    raise RuntimeError(
        "No supported image processing backend found. Install Pillow (`pip install pillow`) "
        "or ensure `ffmpeg` is available on PATH."
    )


def _build_wide_pillow(
    src_path: Path,
    dst_path: Path,
    geom: WideGeometry,
    fix_main_menu_border: bool,
    blur_sigma: float,
    jpeg_quality: int,
) -> None:
    from PIL import Image, ImageFilter

    lanczos = getattr(Image, "Resampling", Image).LANCZOS
    im = Image.open(src_path).convert("RGB")
    if fix_main_menu_border and im.size == (820, 620):
        inner = im.crop((10, 10, 810, 610))
        rebuilt = inner.resize((820, 620), lanczos)
        rebuilt.paste(inner, (10, 10))
        im = rebuilt

    # Cover-scaled blurred backdrop
    cover = im.resize((geom.cover_w, geom.cover_h), lanczos)
    cx = (geom.cover_w - geom.target_w) // 2
    cy = (geom.cover_h - geom.target_h) // 2
    canvas = cover.crop((cx, cy, cx + geom.target_w, cy + geom.target_h))
    if blur_sigma > 0:
        canvas = canvas.filter(ImageFilter.GaussianBlur(radius=blur_sigma))

    # Centered exact 2.4x Lanczos upscale
    center = im.resize((geom.center_w, geom.center_h), lanczos)
    canvas.paste(center, (geom.offset_x, 0))

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_path, format="JPEG", quality=jpeg_quality, subsampling=0)


def _build_wide_ffmpeg(
    src_path: Path,
    dst_path: Path,
    geom: WideGeometry,
    fix_main_menu_border: bool,
    blur_sigma: float,
    jpeg_quality: int,
) -> None:
    # Map JPEG quality (1..100) to ffmpeg mjpeg -q:v (2..15, lower is better)
    qv = max(2, min(15, int(round(2 + (95 - min(95, jpeg_quality)) * 0.25))))

    filters = []
    if fix_main_menu_border and geom.orig_w == 820 and geom.orig_h == 620:
        # Strip 10px white border from LevelMainMenu.jpg in RGB24 while keeping inner 800x600 exact
        filters.append("[0:v]format=rgb24,crop=800:600:10:10,split=2[mm_inner][mm_tmp]")
        filters.append("[mm_tmp]scale=820:620:flags=lanczos[mm_bleed]")
        filters.append("[mm_bleed][mm_inner]overlay=10:10:format=rgb,split=2[fg_in][bg_in]")
    else:
        # Process in RGB24 to avoid chroma subsampling bleed before final JPEG encoding
        filters.append("[0:v]format=rgb24,split=2[fg_in][bg_in]")

    # Cover-scale + center-crop + Gaussian blur for wide sides
    bg_chain = (
        f"[bg_in]scale={geom.cover_w}:{geom.cover_h}:flags=lanczos,"
        f"crop={geom.target_w}:{geom.target_h}"
    )
    if blur_sigma > 0:
        # Fast & exact separable Gaussian blur on the cover backdrop
        bg_chain += f",gblur=sigma={blur_sigma:.2f}:steps=2"
    bg_chain += "[bg]"
    filters.append(bg_chain)

    # Exact 2.4x Lanczos centered foreground
    filters.append(
        f"[fg_in]scale={geom.center_w}:{geom.center_h}:flags=lanczos[fg]"
    )
    filters.append(f"[bg][fg]overlay={geom.offset_x}:0:format=rgb,format=yuvj420p[out]")

    filter_complex = ";".join(filters)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[out]",
        "-frames:v",
        "1",
        "-q:v",
        str(qv),
        str(dst_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {src_path}: {res.stderr.strip()}")


def build_wide_background(
    src_path: Union[str, Path],
    dst_path: Union[str, Path],
    name: str,
    backend: Literal["pillow", "ffmpeg"],
    blur_sigma: float = 36.0,
    jpeg_quality: int = 92,
) -> Tuple[WideGeometry, Tuple[int, int]]:
    """Build a wide background JPEG from a user's original JPEG."""
    src = Path(src_path)
    dst = Path(dst_path)
    orig_w, orig_h = read_jpeg_size(src)
    geom = compute_wide_geometry(orig_w, orig_h)
    fix_main_menu_border = name == "LevelMainMenu"

    if backend == "pillow":
        _build_wide_pillow(src, dst, geom, fix_main_menu_border, blur_sigma, jpeg_quality)
    elif backend == "ffmpeg":
        _build_wide_ffmpeg(src, dst, geom, fix_main_menu_border, blur_sigma, jpeg_quality)
    else:
        raise ValueError(f"Unsupported backend: {backend}")

    return geom, (orig_w, orig_h)
