"""Extract original Butterfly Book names and descriptions from the user's PC game binary."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union


@dataclass(frozen=True)
class BookEntry:
    mesh: str
    title: str        # multi-line titles separated by '|'
    description: str


_PRINTABLE_RUN_RE = re.compile(rb"[\x20-\x7e\r\n\t]{6,}")


def _extract_from_binary_bytes(data: bytes, butterfly_names: Sequence[str]) -> Dict[str, BookEntry]:
    """Extract Butterfly Book entries from an unpacked PC executable's read-only strings.

    Primary strategy: parse NUL-separated printable ASCII runs (matching the exact
    `.rdata` string table layout: `<description>\\0+<title>\\0+<mesh_name>\\0+`).
    Fallback strategy: line-split printable runs (matching the original pestr/build_assets scan).
    """
    # Strategy 1: NUL-terminated printable runs (exact .rdata string records)
    nul_strings: List[str] = []
    for match in _PRINTABLE_RUN_RE.finditer(data):
        raw = match.group(0).decode("latin1")
        nul_strings.append(raw)

    found: Dict[str, BookEntry] = {}
    for mesh_name in butterfly_names:
        for idx, val in enumerate(nul_strings):
            if val.strip() != mesh_name or idx < 2:
                continue
            title_raw = nul_strings[idx - 1]
            desc_raw = nul_strings[idx - 2].strip()
            if len(desc_raw) > 80 and len(title_raw.strip()) <= 60:
                title_lines = [line.strip() for line in title_raw.replace("\r", "").split("\n") if line.strip()]
                if title_lines:
                    found[mesh_name] = BookEntry(
                        mesh=mesh_name,
                        title="|".join(title_lines),
                        description=" ".join(desc_raw.split()),
                    )
                    break

    if len(found) == len(butterfly_names):
        return found

    # Strategy 2: line-split scan (handles compilers/linkers that merge or split newlines)
    lines = [line.strip() for line in "\n".join(nul_strings).replace("\r", "").split("\n")]
    for mesh_name in butterfly_names:
        if mesh_name in found:
            continue
        for idx, val in enumerate(lines):
            if val != mesh_name or idx < 3:
                continue
            if max(len(lines[idx - 2]), len(lines[idx - 3])) <= 80:
                continue
            title_parts = [lines[idx - 1]]
            j = idx - 2
            if len(lines[j]) < 40:
                title_parts.insert(0, lines[j])
                j -= 1
            desc = lines[j].strip()
            if len(desc) > 80:
                found[mesh_name] = BookEntry(
                    mesh=mesh_name,
                    title="|".join(title_parts),
                    description=desc,
                )
                break

    return found


def discover_exe_candidates(game_dir: Path) -> List[Path]:
    """List candidate game executable binaries in the user's unpacked PC game root."""
    candidates: List[Path] = []
    for entry in sorted(game_dir.iterdir()):
        if not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower.endswith((".exe", ".rwg")):
            candidates.append(entry)

    # Prefer main game binaries over wrappers/uninstallers
    def priority(p: Path) -> Tuple[int, str]:
        low = p.name.lower()
        if "uninstall" in low:
            return (3, low)
        if low.endswith(".rwg") or low.endswith(".rwg.exe"):
            return (0, low)
        if "butterfly" in low:
            return (1, low)
        return (2, low)

    candidates.sort(key=priority)
    return candidates


def extract_book_entries(
    game_dir: Union[str, Path],
    butterfly_names: Sequence[str],
    exe_path: Optional[Union[str, Path]] = None,
) -> Tuple[Path, List[BookEntry]]:
    """Extract all Butterfly Book entries from the user's PC game executable.

    Returns (source_exe_path, ordered_entries). Raises RuntimeError if any entry is missing.
    """
    root = Path(game_dir)
    if not butterfly_names:
        raise ValueError("No butterfly ObjectDefs found to match against game binary.")

    if exe_path is not None:
        explicit = Path(exe_path)
        if not explicit.is_file():
            raise FileNotFoundError(f"Specified game executable not found: {explicit}")
        candidates = [explicit]
    else:
        candidates = discover_exe_candidates(root)
        if not candidates:
            raise FileNotFoundError(
                f"No .exe or .RWG binary found in {root}. "
                "Provide an unpacked PC game directory including its game executable, or pass --exe."
            )

    best_path: Optional[Path] = None
    best_found: Dict[str, BookEntry] = {}

    for cand in candidates:
        data = cand.read_bytes()
        found = _extract_from_binary_bytes(data, butterfly_names)
        if len(found) > len(best_found):
            best_path = cand
            best_found = found
        if len(found) == len(butterfly_names):
            break

    missing = [name for name in butterfly_names if name not in best_found]
    if missing or best_path is None:
        checked = ", ".join(p.name for p in candidates)
        raise RuntimeError(
            f"Could not extract all Butterfly Book descriptions ({len(best_found)}/{len(butterfly_names)} found; "
            f"missing: {', '.join(missing)}). Checked: [{checked}]. "
            "Make sure the input folder contains the unpacked main game binary (e.g. ButterflyEscape.RWG or "
            "unpacked ButterflyEscape.exe, not only a launcher wrapper or installer)."
        )

    ordered = [best_found[name] for name in butterfly_names]
    return best_path, ordered


def format_book_txt(entries: Sequence[BookEntry]) -> str:
    """Format entries as tab-separated Book.txt expected by Android App::readBook()."""
    lines = [f"{e.mesh}\t{e.title}\t{e.description}" for e in entries]
    return "\n".join(lines) + "\n"
