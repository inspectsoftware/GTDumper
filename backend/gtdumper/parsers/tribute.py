"""Growtopia `player_tribute.dat` parser & diff engine (Hall of Fame / Epic Players / Legends).

Verified exact 4-section layout (0 leftover bytes):
- Section 0: Epic Players (semicolon-delimited)
- Section 1: Exceptional Players
- Section 2: Annual Legends (color-coded year blocks, semicolon-delimited)
- Section 3: Monthly Winners (color-coded `<CR>` blocks with 1st/2nd/3rd placements)
"""

from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path
from typing import Any

RE_GT_COLOR = re.compile(r"`[0-9a-zA-Z!@#$^&`]")
RE_CLEAN_SPLIT = re.compile(r"(?:;|<CR>|\n|,)")

SECTION_LABELS = [
    "Epic Players",
    "Exceptional Players",
    "Annual Legends",
    "Monthly Winners",
]


def _strip_gt_colors(text: str) -> str:
    return RE_GT_COLOR.sub("", text).strip()


def _extract_names(section_idx: int, raw: str) -> list[str]:
    clean = _strip_gt_colors(raw)
    if "No players are this amazing" in clean:
        return []
    names: list[str] = []
    for token in RE_CLEAN_SPLIT.split(clean):
        tok = token.strip()
        if not tok:
            continue
        # Strip year headers like "2026:" or rank prefixes like "- Oct: 1st - Emo"
        if ":" in tok:
            tok = tok.rsplit(":", 1)[-1].strip()
        if " - " in tok:
            tok = tok.rsplit(" - ", 1)[-1].strip()
        tok = tok.strip(" -:")
        if tok and len(tok) <= 32 and not tok.isdigit():
            names.append(tok)
    return names


def parse_player_tribute_bytes(data: bytes) -> dict[str, Any]:
    """Decode `player_tribute.dat` (4 length-prefixed sections)."""
    off = 0
    sections: list[dict[str, Any]] = []
    all_names: list[str] = []

    idx = 0
    while off + 2 <= len(data):
        slen = struct.unpack_from("<H", data, off)[0]
        off += 2
        if off + slen > len(data):
            break
        raw = data[off : off + slen].decode("utf-8", errors="replace")
        off += slen
        names = _extract_names(idx, raw)
        all_names.extend(names)
        label = SECTION_LABELS[idx] if idx < len(SECTION_LABELS) else f"Section {idx}"
        sections.append({
            "index": idx,
            "label": label,
            "raw": raw,
            "names": names,
        })
        idx += 1

    unique_players = sorted(set(all_names))
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "file_size": len(data),
        "leftover_bytes": len(data) - off,
        "section_count": len(sections),
        "sections": sections,
        "epic_players": sections[0]["names"] if sections else [],
        "total_players": len(unique_players),
        "all_players": unique_players,
    }


def parse_player_tribute(path: str | Path) -> dict[str, Any]:
    return parse_player_tribute_bytes(Path(path).read_bytes())


def diff_player_tribute(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    old_set = set(old.get("all_players", []))
    new_set = set(new.get("all_players", []))
    added = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)
    return {
        "added": added,
        "removed": removed,
        "old_total": len(old_set),
        "new_total": len(new_set),
        "has_changes": bool(added or removed),
    }
