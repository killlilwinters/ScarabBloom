"""Procedural Android HUD sprite sheet generator (Textures/Hud.png).

Builds the 256x256 logical (1024x1024 @ 4x) RGBA sheet required by Android's App::drawHud():
  - Left/right translucent blue panel (9-slice):  (0, 0)     64x64
  - Vertical progress tube frame (9-slice):       (70, 0)    32x64
  - Progress tube fills yellow/green/red:         (110/140/170, 0) 24x48
  - Progress full warm glow (9-slice):            (200, 0)   48x80
  - 5 power-up button discs with user's icons:    (i*50, 90) 48x48
  - Pause button disc with yellow pause bars:     (0, 142)   48x48

Uses pure Python stdlib only; power-up icons are cropped directly from the user's
TexturesA2 sheet so no artwork is bundled.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import List, Sequence, Tuple, Union

from .dds import DecodedImage, write_png

HUD_LOGICAL_SIZE = 256
HUD_SCALE = 4  # 1024x1024 matching Hud.png dimensions


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _rr_sdf(x: float, y: float, hw: float, hh: float, inset: float, r: float) -> float:
    qx = abs(x) - (hw - inset - r)
    qy = abs(y) - (hh - inset - r)
    ox = qx if qx > 0.0 else 0.0
    oy = qy if qy > 0.0 else 0.0
    inside = qx if qx > qy else qy
    if inside > 0.0:
        inside = 0.0
    return math.hypot(ox, oy) + inside - r


def _interp_ramp(t: float, stops: Sequence[Tuple[float, Tuple[int, int, int]]]) -> Tuple[float, float, float]:
    if t <= stops[0][0]:
        c = stops[0][1]
        return float(c[0]), float(c[1]), float(c[2])
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            return (
                c0[0] + (c1[0] - c0[0]) * f,
                c0[1] + (c1[1] - c0[1]) * f,
                c0[2] + (c1[2] - c0[2]) * f,
            )
    c = stops[-1][1]
    return float(c[0]), float(c[1]), float(c[2])


def _over(
    dst_r: float,
    dst_g: float,
    dst_b: float,
    dst_a: float,
    src_r: float,
    src_g: float,
    src_b: float,
    src_a: float,
) -> Tuple[float, float, float, float]:
    """Porter-Duff source-over on premultiplied float RGBA."""
    inv = 1.0 - src_a
    return (
        src_r * src_a + dst_r * inv,
        src_g * src_a + dst_g * inv,
        src_b * src_a + dst_b * inv,
        src_a + dst_a * inv,
    )


def _sample_bilinear_rgba(img: DecodedImage, fx: float, fy: float) -> Tuple[float, float, float, float]:
    """Bilinear sample of a DecodedImage (4 channels), returning straight (r,g,b,a) with a in 0..1."""
    w, h = img.width, img.height
    px = img.pixels
    fx = _clamp(fx, 0.0, w - 1.001)
    fy = _clamp(fy, 0.0, h - 1.001)
    x0 = int(fx)
    y0 = int(fy)
    x1 = min(w - 1, x0 + 1)
    y1 = min(h - 1, y0 + 1)
    tx = fx - x0
    ty = fy - y0
    w00 = (1.0 - tx) * (1.0 - ty)
    w10 = tx * (1.0 - ty)
    w01 = (1.0 - tx) * ty
    w11 = tx * ty

    i00 = (y0 * w + x0) * 4
    i10 = (y0 * w + x1) * 4
    i01 = (y1 * w + x0) * 4
    i11 = (y1 * w + x1) * 4

    # Premultiplied interpolation avoids dark RGB fringes around transparent icon pixels
    a00 = px[i00 + 3] / 255.0
    a10 = px[i10 + 3] / 255.0
    a01 = px[i01 + 3] / 255.0
    a11 = px[i11 + 3] / 255.0

    a = a00 * w00 + a10 * w10 + a01 * w01 + a11 * w11
    if a <= 1e-5:
        return 0.0, 0.0, 0.0, 0.0

    r = (px[i00] * a00 * w00 + px[i10] * a10 * w10 + px[i01] * a01 * w01 + px[i11] * a11 * w11) / a
    g = (px[i00 + 1] * a00 * w00 + px[i10 + 1] * a10 * w10 + px[i01 + 1] * a01 * w01 + px[i11 + 1] * a11 * w11) / a
    b = (px[i00 + 2] * a00 * w00 + px[i10 + 2] * a10 * w10 + px[i01 + 2] * a01 * w01 + px[i11 + 2] * a11 * w11) / a
    return r, g, b, a


def _put_premul(sheet: bytearray, sheet_w: int, px_x: int, px_y: int, r: float, g: float, b: float, a: float) -> None:
    if a <= 1e-5:
        return
    inv = 1.0 / a
    off = (px_y * sheet_w + px_x) * 4
    sheet[off] = int(_clamp(r * inv, 0.0, 255.0) + 0.5)
    sheet[off + 1] = int(_clamp(g * inv, 0.0, 255.0) + 0.5)
    sheet[off + 2] = int(_clamp(b * inv, 0.0, 255.0) + 0.5)
    sheet[off + 3] = int(_clamp(a * 255.0, 0.0, 255.0) + 0.5)


def build_hud_png(textures_a2: DecodedImage, dst_path: Union[str, Path], scale: int = HUD_SCALE) -> Tuple[int, int]:
    """Generate Hud.png at (256*scale, 256*scale) using power-up icons from the user's TexturesA2."""
    if textures_a2.channels != 4:
        raise ValueError("TexturesA2 must be 32-bit RGBA to build Hud.png")

    z = scale
    sw = HUD_LOGICAL_SIZE * z
    sh = HUD_LOGICAL_SIZE * z
    sheet = bytearray(sw * sh * 4)

    # 1. Left/right panel at (0, 0, 64, 64)
    for py in range(64 * z):
        ly = (py + 0.5) / z - 32.0
        for px in range(64 * z):
            lx = (px + 0.5) / z - 32.0
            d = _rr_sdf(lx, ly, 32.0, 32.0, 2.0, 26.0)
            r = g = b = a = 0.0
            r, g, b, a = _over(r, g, b, a, 4.0, 12.0, 40.0, 0.75 * _clamp(0.5 - (d - 0.8) * z))
            r, g, b, a = _over(r, g, b, a, 112.0, 160.0, 214.0, _clamp(0.5 - d * z))
            r, g, b, a = _over(r, g, b, a, 20.0, 44.0, 100.0, _clamp(0.5 - (d + 2.0) * z))
            if d < -2.2:
                r *= 0.62
                g *= 0.62
                b *= 0.62
                a *= 0.62
            _put_premul(sheet, sw, px, py, r, g, b, a)

    # 2. Progress tube frame at (70, 0, 32, 64)
    ox = 70 * z
    for py in range(64 * z):
        ly = (py + 0.5) / z - 32.0
        for px in range(32 * z):
            lx = (px + 0.5) / z - 16.0
            d = _rr_sdf(lx, ly, 16.0, 32.0, 2.0, 14.0)
            r = g = b = a = 0.0
            r, g, b, a = _over(r, g, b, a, 4.0, 12.0, 40.0, 0.80 * _clamp(0.5 - (d - 0.8) * z))
            r, g, b, a = _over(r, g, b, a, 150.0, 185.0, 225.0, _clamp(0.5 - d * z))
            r, g, b, a = _over(r, g, b, a, 40.0, 66.0, 120.0, _clamp(0.5 - (d + 1.2) * z))
            r, g, b, a = _over(r, g, b, a, 6.0, 12.0, 38.0, _clamp(0.5 - (d + 2.6) * z))
            if d < -2.8:
                r *= 0.80
                g *= 0.80
                b *= 0.80
                a *= 0.80
            _put_premul(sheet, sw, ox + px, py, r, g, b, a)

    # 3. Tube fills: yellow (110, 0), green (140, 0), red (170, 0), each 24x48
    fill_specs = (
        (110, (255.0, 226.0, 0.0)),
        (140, (86.0, 214.0, 20.0)),
        (170, (255.0, 52.0, 20.0)),
    )
    # Precompute horizontal shading profile across x in [0, 24)
    x_profile: List[Tuple[float, float]] = []
    for px in range(24 * z):
        x_val = (px + 0.5) / z
        highlight = math.exp(-(((x_val - 8.0) / 3.0) ** 2)) * 0.65
        edge = (_clamp(abs(x_val - 12.0) / 10.0) ** 3) * 0.45
        x_profile.append((highlight, edge))

    for bx, base_col in fill_specs:
        ox = bx * z
        for py in range(48 * z):
            ly = (py + 0.5) / z - 24.0
            for px in range(24 * z):
                lx = (px + 0.5) / z - 12.0
                d = _rr_sdf(lx, ly, 12.0, 24.0, 2.0, 10.0)
                al = _clamp(0.5 - d * z)
                if al <= 1e-5:
                    continue
                hi, ed = x_profile[px]
                c0 = base_col[0] * (1.0 - ed)
                c1 = base_col[1] * (1.0 - ed)
                c2 = base_col[2] * (1.0 - ed)
                cr = c0 * (1.0 - hi) + 255.0 * hi
                cg = c1 * (1.0 - hi) + 255.0 * hi
                cb = c2 * (1.0 - hi) + 255.0 * hi
                _put_premul(sheet, sw, ox + px, py, cr * al, cg * al, cb * al, al)

    # 4. Progress full warm glow at (200, 0, 48, 80)
    ox = 200 * z
    for py in range(80 * z):
        ly = (py + 0.5) / z - 40.0
        for px in range(48 * z):
            lx = (px + 0.5) / z - 24.0
            d = _rr_sdf(lx, ly, 24.0, 40.0, 12.0, 12.0)
            al = _clamp(1.0 - max(d, 0.0) / 12.0) ** 2
            if al <= 1e-5:
                continue
            _put_premul(sheet, sw, ox + px, py, 255.0 * al, 255.0 * al, 190.0 * al, al)

    # 5. Button discs: 5 power-up icons at (i*50, 90) and pause at (0, 142)
    disc_stops = (
        (0.0, (6, 8, 84)),
        (0.35, (10, 14, 92)),
        (0.75, (96, 124, 170)),
        (1.0, (186, 208, 228)),
    )
    disc_ramp = [_interp_ramp((py + 0.5) / (48.0 * z), disc_stops) for py in range(48 * z)]
    tex_scale = textures_a2.width / 512.0

    for i in range(6):
        bx, by = (i * 50, 90) if i < 5 else (0, 142)
        ox = bx * z
        oy = by * z
        if i == 5:
            # Pause button: disc + two yellow bars with dark outline
            for py in range(48 * z):
                ly = (py + 0.5) / z - 24.0
                dr, dg, db = disc_ramp[py]
                for px in range(48 * z):
                    lx = (px + 0.5) / z - 24.0
                    dd = _rr_sdf(lx, ly, 24.0, 24.0, 2.0, 22.0)
                    r = g = b = a = 0.0
                    r, g, b, a = _over(r, g, b, a, dr, dg, db, _clamp(0.5 - dd * z))
                    for shift in (-5.5, 5.5):
                        bx1 = abs(lx - shift) - 1.6
                        by1 = abs(ly) - 7.6
                        bd = math.hypot(max(bx1, 0.0), max(by1, 0.0)) + min(max(bx1, by1), 0.0) - 1.6
                        r, g, b, a = _over(r, g, b, a, 0.0, 0.0, 30.0, 0.90 * _clamp(0.5 - (bd - 1.3) * z))
                        r, g, b, a = _over(r, g, b, a, 255.0, 240.0, 0.0, _clamp(0.5 - bd * z))
                    _put_premul(sheet, sw, ox + px, oy + py, r, g, b, a)
        else:
            # Power-up disc with circularly masked icon cropped from user's TexturesA2
            cx = 191.0 + 36.0 + 52.0 * i
            cy = 463.0 + 22.0
            rad = 17.6
            for py in range(48 * z):
                ly = (py + 0.5) / z - 24.0
                dr, dg, db = disc_ramp[py]
                for px in range(48 * z):
                    lx = (px + 0.5) / z - 24.0
                    dd = _rr_sdf(lx, ly, 24.0, 24.0, 2.0, 22.0)
                    da = _clamp(0.5 - dd * z)
                    if da <= 1e-5:
                        continue
                    r, g, b, a = dr * da, dg * da, db * da, da

                    # Soft circular icon interior (radius ~18.0 logical px, feather ~2.0 px)
                    dist = math.hypot(lx, ly)
                    mask = _clamp((18.8 - dist) / 2.6)
                    if mask > 1e-4:
                        # Map [-21, 21] logical icon space -> [cx - rad, cx + rad] in TexturesA2
                        sx = (cx + (lx / 21.0) * rad) * tex_scale - 0.5
                        sy = (cy + (ly / 21.0) * rad) * tex_scale - 0.5
                        ir, ig, ib, ia = _sample_bilinear_rgba(textures_a2, sx, sy)
                        # Composite icon over deep blue disc background (40, 50, 110)
                        br = ir * ia + 40.0 * (1.0 - ia)
                        bg = ig * ia + 50.0 * (1.0 - ia)
                        bb = ib * ia + 110.0 * (1.0 - ia)
                        # Blend over disc
                        r = r * (1.0 - mask) + br * mask * a
                        g = g * (1.0 - mask) + bg * mask * a
                        b = b * (1.0 - mask) + bb * mask * a

                    _put_premul(sheet, sw, ox + px, oy + py, r, g, b, a)

    write_png(dst_path, sw, sh, 4, bytes(sheet))
    return sw, sh
