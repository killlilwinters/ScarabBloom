"""End-to-end bring-your-own-files import pipeline for Butterfly Escape Android."""

from __future__ import annotations

import concurrent.futures
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .backgrounds import ImageBackend, build_wide_background, detect_backend
from .book import extract_book_entries, format_book_txt
from .dds import DecodedImage, convert_dds_to_png
from .defs import (
    find_ci_child,
    import_defs,
    import_object_defs,
    import_sounds,
    write_cyrillic_placeholder,
    write_ru_stub,
)
from .fonts import build_fonts_txt
from .hud import HUD_LOGICAL_SIZE, HUD_SCALE, build_hud_png
from .meshes import convert_x_to_bem

# PC-only textures not used by the Android port (matching build_assets.py)
SKIP_TEXTURES = frozenset(
    {
        "Terminal Font",
        "Tournament",
        "TournamentOverall",
        "BukaTournament",
    }
)


@dataclass
class ImportOptions:
    input_dir: Path
    output_dir: Path
    exe_path: Optional[Path] = None
    image_backend: ImageBackend = "auto"
    blur_sigma: float = 36.0
    jpeg_quality: int = 92
    jobs: int = 0  # 0 = auto
    force: bool = False


@dataclass
class ImportReport:
    input_dir: str
    output_dir: str
    source_exe: str
    image_backend: str
    defs_count: int = 0
    object_defs_count: int = 0
    meshes_count: int = 0
    mesh_verts_total: int = 0
    sounds_count: int = 0
    sprites_and_masks_count: int = 0
    wide_backgrounds_count: int = 0
    textures_manifest_count: int = 0
    fonts_count: int = 0
    glyphs_count: int = 0
    kerns_count: int = 0
    book_entries_count: int = 0
    elapsed_seconds: float = 0.0
    wide_geometries: Dict[str, Tuple[int, int, int, int]] = field(default_factory=dict)


def _validate_paths(opts: ImportOptions) -> Tuple[Path, Path, Path, Path, Path, Path]:
    src = opts.input_dir.resolve()
    dst = opts.output_dir.resolve()

    if not src.is_dir():
        raise FileNotFoundError(f"Input PC game directory does not exist: {src}")
    if src == dst or src in dst.parents or dst in src.parents:
        raise ValueError(f"Output directory ({dst}) must be separate from input directory ({src}).")

    if dst.exists():
        if not dst.is_dir():
            raise ValueError(f"Output path exists and is not a directory: {dst}")
        if any(dst.iterdir()) and not opts.force:
            raise FileExistsError(
                f"Output directory is not empty: {dst}. Pass --force to overwrite an existing output directory."
            )

    defs_dir = find_ci_child(src, "Defs")
    objects_dir = find_ci_child(src, "Objects")
    objdefs_dir = find_ci_child(objects_dir, "Defs")
    sounds_dir = find_ci_child(src, "Sounds")
    textures_dir = find_ci_child(src, "Textures")

    return src, defs_dir, objects_dir, objdefs_dir, sounds_dir, textures_dir


def run_import(opts: ImportOptions) -> ImportReport:
    """Run the full local BYOF import pipeline and return a structured report."""
    t0 = time.monotonic()
    src, defs_dir, objects_dir, objdefs_dir, sounds_dir, textures_dir = _validate_paths(opts)
    backend = detect_backend(opts.image_backend)

    out = opts.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)

    # 1. Defs & ObjectDefs
    copied_defs = import_defs(defs_dir, out / "Defs")
    copied_objdefs = import_object_defs(objdefs_dir, out / "ObjectDefs")

    # 2. Butterfly Book names & descriptions from user's PC game executable
    butterfly_names = sorted(
        Path(name).stem for name in copied_objdefs if Path(name).stem not in ("Ball", "Buka")
    )
    source_exe, book_entries = extract_book_entries(src, butterfly_names, exe_path=opts.exe_path)
    book_txt = format_book_txt(book_entries)
    (out / "Book.txt").write_bytes(book_txt.encode("utf-8"))
    (out / "Book_ru.txt").write_bytes(book_txt.encode("utf-8"))
    write_ru_stub(out / "ru.txt")

    # 3. Sounds / music (.ogg)
    copied_sounds = import_sounds(sounds_dir, out / "Sounds")

    # 4. 3D Models (.x -> .bem)
    x_files = sorted(
        (p for p in objects_dir.iterdir() if p.is_file() and p.suffix.lower() == ".x"),
        key=lambda p: p.name,
    )
    if not x_files:
        raise FileNotFoundError(f"No .x model files found in {objects_dir}")

    mesh_verts_total = 0
    out_objects = out / "Objects"
    out_objects.mkdir(parents=True, exist_ok=True)
    for xf in x_files:
        stats = convert_x_to_bem(xf, out_objects / f"{xf.stem}.bem")
        mesh_verts_total += stats["verts"]

    # 5. Textures: DDS -> PNG (lossless 1:1 preserving sprites/masks/UVs) and JPG -> wide remaster geometry
    out_textures = out / "Textures"
    out_textures.mkdir(parents=True, exist_ok=True)

    dds_files: List[Path] = []
    jpg_files: List[Path] = []
    for entry in sorted(textures_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        if entry.stem in SKIP_TEXTURES:
            continue
        ext = entry.suffix.lower()
        if ext == ".dds":
            dds_files.append(entry)
        elif ext in (".jpg", ".jpeg"):
            jpg_files.append(entry)

    decoded_dds: Dict[str, DecodedImage] = {}
    tex_rows: Dict[str, Tuple[str, int, int, int]] = {}

    for df in dds_files:
        out_name = f"{df.stem}.png"
        img = convert_dds_to_png(df, out_textures / out_name)
        decoded_dds[df.stem] = img
        tex_rows[df.stem] = (out_name, img.width, img.height, 1 if img.opaque else 0)

    # Build wide backgrounds (parallelized across worker threads)
    max_workers = opts.jobs if opts.jobs > 0 else min(8, max(1, os.cpu_count() or 2))
    wide_geometries: Dict[str, Tuple[int, int, int, int]] = {}

    def _process_bg(jf: Path) -> Tuple[str, str, int, int, int, int]:
        out_name = f"{jf.stem}.jpg"
        geom, (ow, oh) = build_wide_background(
            jf,
            out_textures / out_name,
            name=jf.stem,
            backend=backend,
            blur_sigma=opts.blur_sigma,
            jpeg_quality=opts.jpeg_quality,
        )
        return jf.stem, out_name, ow, oh, geom.target_w, geom.target_h

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_process_bg, jf) for jf in jpg_files]
        for fut in futures:
            stem, out_name, ow, oh, tw, th = fut.result()
            tex_rows[stem] = (out_name, ow, oh, 1)
            wide_geometries[stem] = (ow, oh, tw, th)

    # 6. Procedural Hud.png (using power-up icons from user's TexturesA2) + Cyrillic.png stub
    if "TexturesA2" not in decoded_dds:
        raise FileNotFoundError("Required texture TexturesA2.dds was not found in input Textures/")
    build_hud_png(decoded_dds["TexturesA2"], out_textures / "Hud.png", scale=HUD_SCALE)
    write_cyrillic_placeholder(out_textures / "Cyrillic.png", size=512)

    # Write Textures.txt (sorted user textures, followed by Cyrillic and Hud matching build_assets.py)
    manifest_lines: List[str] = []
    for stem in sorted(tex_rows.keys()):
        fname, lw, lh, opaque = tex_rows[stem]
        manifest_lines.append(f"{stem}\t{fname}\t{lw}\t{lh}\t{opaque}")
    manifest_lines.append("Cyrillic\tCyrillic.png\t512\t512\t0")
    manifest_lines.append(f"Hud\tHud.png\t{HUD_LOGICAL_SIZE}\t{HUD_LOGICAL_SIZE}\t0")
    (out / "Textures.txt").write_bytes(("\n".join(manifest_lines) + "\n").encode("utf-8"))

    # 7. Fonts.txt from World.def + user's decoded font DDS alpha channels
    fonts_txt, font_count, glyph_count, kern_count = build_fonts_txt(
        out / "Defs" / "World.def",
        decoded_dds,
        set(SKIP_TEXTURES),
    )
    (out / "Fonts.txt").write_bytes(fonts_txt.encode("utf-8"))

    elapsed = time.monotonic() - t0
    return ImportReport(
        input_dir=str(src),
        output_dir=str(out),
        source_exe=str(source_exe),
        image_backend=backend,
        defs_count=len(copied_defs),
        object_defs_count=len(copied_objdefs),
        meshes_count=len(x_files),
        mesh_verts_total=mesh_verts_total,
        sounds_count=len(copied_sounds),
        sprites_and_masks_count=len(dds_files),
        wide_backgrounds_count=len(jpg_files),
        textures_manifest_count=len(manifest_lines),
        fonts_count=font_count,
        glyphs_count=glyph_count,
        kerns_count=kern_count,
        book_entries_count=len(book_entries),
        elapsed_seconds=round(elapsed, 3),
        wide_geometries=wide_geometries,
    )
