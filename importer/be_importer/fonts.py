"""Generate Fonts.txt from the user's Defs/World.def and decoded font DDS alpha channels.

Matches the exact column-scanning algorithm of the original engine's FontDef::resolve
and the Android port's build_assets.py.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple, Union

from .dds import DecodedImage

_FONT_HEADER_RE = re.compile(r'"([^"\n]+)"\s*\{\s*Texture\s*=\s*"([^"]+)"')
_NEXT_FONT_RE = re.compile(r'"[^"\n]+"\s*\{\s*(Texture|Family)\s*=')
_SPACE_WIDTH_RE = re.compile(r"SpaceCharWidth\s*=\s*(\d+)")
_ROW_RE = re.compile(
    r'"([^"\n]+)"\s*TopLeft\s*=\s*\((\d+),\s*(\d+)\)\s*LetterHeight\s*=\s*(\d+)\s*LetterGap\s*=\s*(\d+)'
)
_KERN_RE = re.compile(r'"(..)"\s*=\s*(-?\d+)')


def build_fonts_txt(
    world_def_path: Union[str, Path],
    decoded_textures: Dict[str, DecodedImage],
    skip_textures: Set[str],
) -> Tuple[str, int, int, int]:
    """Parse bitmap fonts from World.def and return (content, font_count, glyph_count, kern_count)."""
    text = Path(world_def_path).read_bytes().decode("latin1").replace("\r", "")
    start = text.index("Fonts\n{")
    end = text.index("\nParticles", start)
    section = text[start:end]

    out: List[str] = []
    font_count = 0
    glyph_count = 0
    kern_count = 0

    for match in _FONT_HEADER_RE.finditer(section):
        rest = section[match.end() :]
        nxt = _NEXT_FONT_RE.search(rest)
        body = rest[: nxt.start()] if nxt else rest
        font_name = match.group(1)
        tex_stem = match.group(2).split(".")[0]
        if tex_stem in skip_textures:
            continue

        img = decoded_textures.get(tex_stem)
        if img is None:
            raise KeyError(f"Font '{font_name}' references missing texture '{tex_stem}'")
        if img.channels != 4:
            raise ValueError(f"Font texture '{tex_stem}' must be 32-bit RGBA, got {img.channels} channels")

        alpha = img.pixels[3::4]
        width, height = img.width, img.height

        sp_match = _SPACE_WIDTH_RE.search(body)
        if not sp_match:
            raise ValueError(f"Font '{font_name}' is missing SpaceCharWidth in World.def")
        out.append(f"F\t{font_name}\t{tex_stem}\t{sp_match.group(1)}")
        font_count += 1

        for row in _ROW_RE.finditer(body):
            chars = row.group(1)
            x = int(row.group(2))
            y = int(row.group(3))
            letter_h = int(row.group(4))
            gap = int(row.group(5))
            y_end = min(height, y + letter_h)

            for ch in chars:
                w = 0
                empty_run = 0
                x0 = x
                while x < width:
                    w += 1
                    x += 1
                    if x < width and any(alpha[yy * width + x] for yy in range(y, y_end)):
                        empty_run = 0
                    else:
                        empty_run += 1
                        if empty_run >= gap:
                            break
                if w:
                    out.append(f"G\t{ord(ch)}\t{x0}\t{y}\t{w}\t{letter_h}")
                    glyph_count += 1

        for kern in _KERN_RE.finditer(body):
            pair = kern.group(1)
            out.append(f"K\t{ord(pair[0])}\t{ord(pair[1])}\t{kern.group(2)}")
            kern_count += 1

    return "\n".join(out) + "\n", font_count, glyph_count, kern_count
