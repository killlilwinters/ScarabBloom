#!/usr/bin/env python3
"""Bring-your-own-files (BYOF) asset importer for Butterfly Escape Android.

Converts a user-supplied, already-unpacked Windows PC copy of Butterfly Escape
(including its unpacked game executable) into a separate Android-compatible
`app-assets/` directory without modifying game code, downloading game files,
or bypassing DRM.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from be_importer import __version__
from be_importer.pipeline import ImportOptions, run_import


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="import_assets.py",
        description=(
            "Convert a user-supplied unpacked Butterfly Escape PC game directory "
            "(including its executable) into a separate Android-compatible app-assets directory."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "-i",
        "--input",
        required=True,
        type=Path,
        help="Path to the user's unpacked Butterfly Escape PC game folder (containing Defs/, Objects/, Sounds/, Textures/, and game exe).",
    )
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        type=Path,
        help="Destination directory for the generated Android app-assets (must be separate from --input).",
    )
    parser.add_argument(
        "--exe",
        type=Path,
        default=None,
        help="Optional explicit path to the unpacked PC game executable (e.g. ButterflyEscape.RWG or ButterflyEscape.exe). Auto-discovered if omitted.",
    )
    parser.add_argument(
        "--image-backend",
        choices=("auto", "pillow", "ffmpeg"),
        default="auto",
        help="Conventional image backend for wide background upscaling/blurring (default: auto).",
    )
    parser.add_argument(
        "--blur-sigma",
        type=float,
        default=36.0,
        help="Gaussian blur sigma for cover-blurred wide background sides at 3456px width (default: 36.0).",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=92,
        help="JPEG quality (1-100) for wide background outputs (default: 92).",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=0,
        help="Number of parallel worker threads for wide background generation (default: auto).",
    )
    parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        help="Allow writing into a non-empty --output directory.",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="Optional path to write a JSON summary report of imported assets.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not (1 <= args.jpeg_quality <= 100):
        parser.error("--jpeg-quality must be between 1 and 100")
    if args.blur_sigma < 0:
        parser.error("--blur-sigma must be >= 0")

    opts = ImportOptions(
        input_dir=args.input,
        output_dir=args.output,
        exe_path=args.exe,
        image_backend=args.image_backend,
        blur_sigma=args.blur_sigma,
        jpeg_quality=args.jpeg_quality,
        jobs=args.jobs,
        force=args.force,
    )

    try:
        report = run_import(opts)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json_report is not None:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps(dataclasses.asdict(report), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    print(
        f"Imported Butterfly Escape PC assets -> {report.output_dir}\n"
        f"  Source binary:    {report.source_exe}\n"
        f"  Image backend:    {report.image_backend}\n"
        f"  Defs / ObjDefs:   {report.defs_count} / {report.object_defs_count}\n"
        f"  3D Models (.bem): {report.meshes_count} ({report.mesh_verts_total} vertices)\n"
        f"  Sounds (.ogg):    {report.sounds_count}\n"
        f"  Sprites & Masks:  {report.sprites_and_masks_count} (.dds -> lossless .png)\n"
        f"  Wide Backgrounds: {report.wide_backgrounds_count} (.jpg -> wide geometry)\n"
        f"  Texture Manifest: {report.textures_manifest_count} entries (+Hud.png, +Cyrillic.png stub)\n"
        f"  Fonts:            {report.fonts_count} fonts, {report.glyphs_count} glyphs, {report.kerns_count} kerns\n"
        f"  Butterfly Book:   {report.book_entries_count} entries\n"
        f"  Elapsed:          {report.elapsed_seconds:.2f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
