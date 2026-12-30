"""Copy/patch Defs, ObjectDefs, Sounds, and write runtime compatibility stubs."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import List, Union

from .dds import write_png

_GAME_DEF_SPACING_RE = re.compile(rb"(\d+x\d+)([A-Z])")

REQUIRED_DEFS = ("Game.def", "World.def", "SkySunAndHorizon.def")


def find_ci_child(directory: Path, target_name: str) -> Path:
    """Case-insensitive lookup of a direct child inside directory."""
    direct = directory / target_name
    if direct.exists():
        return direct
    target_low = target_name.lower()
    if directory.is_dir():
        for entry in directory.iterdir():
            if entry.name.lower() == target_low:
                return entry
    raise FileNotFoundError(f"Required entry '{target_name}' not found inside {directory}")


def import_defs(src_defs_dir: Union[str, Path], dst_defs_dir: Union[str, Path]) -> List[str]:
    """Copy Defs/*.def and apply the Game.def token-spacing fix."""
    src_dir = Path(src_defs_dir)
    dst_dir = Path(dst_defs_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    # Verify required defs exist
    for req in REQUIRED_DEFS:
        find_ci_child(src_dir, req)

    copied: List[str] = []
    for entry in sorted(src_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.suffix.lower() != ".def":
            continue
        raw = entry.read_bytes()
        if entry.name.lower() == "game.def":
            raw = _GAME_DEF_SPACING_RE.sub(rb"\1 \2", raw)
        out_name = next((r for r in REQUIRED_DEFS if r.lower() == entry.name.lower()), entry.name)
        (dst_dir / out_name).write_bytes(raw)
        copied.append(out_name)

    return copied


def import_object_defs(src_objdefs_dir: Union[str, Path], dst_objdefs_dir: Union[str, Path]) -> List[str]:
    """Copy Objects/Defs/*.def -> ObjectDefs/*.def."""
    src_dir = Path(src_objdefs_dir)
    dst_dir = Path(dst_objdefs_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    copied: List[str] = []
    for entry in sorted(src_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or entry.suffix.lower() != ".def":
            continue
        shutil.copy2(entry, dst_dir / entry.name)
        copied.append(entry.name)

    if not copied:
        raise FileNotFoundError(f"No .def files found in {src_dir}")
    return copied


def import_sounds(src_sounds_dir: Union[str, Path], dst_sounds_dir: Union[str, Path]) -> List[str]:
    """Copy Sounds/*.ogg -> Sounds/*.ogg."""
    src_dir = Path(src_sounds_dir)
    dst_dir = Path(dst_sounds_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    copied: List[str] = []
    for entry in sorted(src_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or entry.suffix.lower() != ".ogg":
            continue
        shutil.copy2(entry, dst_dir / entry.name)
        copied.append(entry.name)

    if not copied:
        raise FileNotFoundError(f"No .ogg sound files found in {src_dir}")
    return copied


def write_cyrillic_placeholder(dst_path: Union[str, Path], size: int = 512) -> None:
    """Write a transparent power-of-two RGBA PNG so Android's preload('Cyrillic') never errors."""
    write_png(dst_path, size, size, 4, bytes(size * size * 4))


def write_ru_stub(dst_path: Union[str, Path]) -> None:
    """Write an empty translation table stub so Assets::init() opens ru.txt cleanly."""
    Path(dst_path).write_bytes(
        b"# No translation table bundled; English UI strings from user game files are used.\n"
    )
