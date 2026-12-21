"""Leak radar: one entry per leaked sprite, whether it has shipped since, and which leaks belong together."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from ..db import Database
from ..parsers.sprite_diff import SPREAD_CELLS

UNRELEASED = "UNRELEASED_PRE_RELEASE"
STORE_BANNER = "STORE_BANNER_LEAK"
LEAK_CLASSES = (UNRELEASED, STORE_BANNER)
ICON_SUFFIX = "_icon.rttex"
DAY_S = 86400
SINGLE_CELL_ACTIONS = {8, 17, 18, 37}
SPRITE_SCAN_LAG_S = DAY_S

KIND_BY_PREFIX: tuple[tuple[str, str], ...] = (
    ("particle", "PARTICLE"),
    ("store_buttons", "STORE"),
    ("gui_shop_buybanner", "STORE"),
    ("player_", "WEARABLE"),
    ("p_", "PET"),
    ("tiles_page", "TILE"),
    ("npc", "NPC"),
    ("bg_", "WEATHER"),
)
SLOT_BY_SHEET: tuple[tuple[str, str], ...] = (
    ("player_feet", "Shoes"),
    ("player_hat", "Hat"),
    ("player_hair", "Hair"),
    ("player_longhanditem", "Long hand item"),
    ("player_handitem", "Hand item"),
    ("player_shirt", "Shirt"),
    ("player_pants", "Pants"),
    ("player_back", "Back item"),
    ("player_wing", "Wings"),
    ("player_cosmetics", "Wearable"),
    ("tiles_page", "Block or consumable"),
)
CONFIDENCE_WEIGHTS: dict[str, int] = {
    "sprite": 30,
    "icon": 15,
    "renderer": 25,
    "reserved_id": 15,
    "sound": 10,
    "text": 10,
    "effects": 5,
    "store_art": 5,
}
GENERIC_NAME_WORDS = {"the", "of", "and", "item", "new", "xml", "renderer", "pet", "wings", "block"}


def base_sheet(sheet_name: str) -> str:
    name = Path(sheet_name).name.lower()
    return name[: -len(ICON_SUFFIX)] + ".rttex" if name.endswith(ICON_SUFFIX) else name


def leak_kind(sheet_name: str) -> str:
    name = base_sheet(sheet_name)
    return next((kind for prefix, kind in KIND_BY_PREFIX if name.startswith(prefix)), "OTHER")


def first_sightings(db: Database, cells: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop cells already seen with the same art in another bucket, and icon copies of a cell on the main sheet."""
    cells = list(cells)
    if not cells:
        return []
    marks = ",".join("?" * len(cells))
    with db._lock:
        rows = db._conn.execute(
            f"""
            SELECT s.id FROM sprite_diffs s WHERE s.id IN ({marks}) AND NOT EXISTS (
                SELECT 1 FROM sprite_diffs e WHERE e.tx = s.tx AND e.ty = s.ty AND (
                    (e.sheet_name = s.sheet_name AND e.id < s.id
                     AND e.classification = s.classification AND e.new_pixels = s.new_pixels)
                    OR (s.sheet_name LIKE '%|_icon.rttex' ESCAPE '|'
                        AND e.sheet_name = replace(s.sheet_name, '_icon.rttex', '.rttex'))
                )
            )
            """,
            [int(c["id"]) for c in cells],
        ).fetchall()
    fresh = {int(r["id"]) for r in rows}
    return [c for c in cells if int(c["id"]) in fresh]


def _release_times(db: Database) -> dict[int, float]:
    with db._lock:
        rows = db._conn.execute(
            "SELECT item_id, MIN(created_at) AS at FROM item_diffs "
            "WHERE change_type IN ('ADDED', 'UN_NULLED', 'RENAMED') AND item_name NOT LIKE 'null_item%' GROUP BY item_id"
        ).fetchall()
    return {int(r["item_id"]): float(r["at"]) for r in rows}


def _items_by_cell(
    db: Database, sheets: set[str]
) -> tuple[dict[tuple[str, int, int], dict[str, Any]], dict[tuple[str, int, int], int], dict[str, dict[str, Any]]]:
    """Real items per sheet cell, `null_item` ids per sheet cell, and items per renderer file."""
    with db._lock:
        rows = db._conn.execute(
            "SELECT id, name, is_null, texture, texture_x, texture_y, renderer_file, spread_type, action_type, "
            "json_extract(full_json, '$.texture2') AS texture2 FROM items WHERE is_seed = 0 ORDER BY id"
        ).fetchall()
    owners: dict[tuple[str, int, int], dict[str, Any]] = {}
    reserved: dict[tuple[str, int, int], int] = {}
    by_renderer: dict[str, dict[str, Any]] = {}
    for r in rows:
        item = {"id": int(r["id"]), "name": r["name"], "spread": int(r["spread_type"]), "action": int(r["action_type"])}
        for texture in (r["texture"], r["texture2"]):
            sheet = base_sheet(texture) if texture else ""
            if sheet in sheets:
                key = (sheet, int(r["texture_x"]), int(r["texture_y"]))
                if r["is_null"]:
                    reserved.setdefault(key, item["id"])
                else:
                    owners.setdefault(key, item)
        if r["renderer_file"] and not r["is_null"]:
            by_renderer.setdefault(Path(r["renderer_file"]).name.lower(), item)
    return owners, reserved, by_renderer


def _iter_renderers(gamedata: dict[str, Any] | None) -> Iterable[dict[str, Any]]:
    for entries in ((gamedata or {}).get("renderers") or {}).values():
        yield from entries


class _CellOverlap:
    """Finds leaks covered by a renderer, whose cells may be larger than the sheet's own grid."""

    def __init__(self, leaks: list[dict[str, Any]]) -> None:
        self._by_sheet: dict[str, list[dict[str, Any]]] = {}
        for leak in leaks:
            self._by_sheet.setdefault(leak["sheet_name"].lower(), []).append(leak)

    def covered_by(self, renderer: dict[str, Any]) -> list[dict[str, Any]]:
        hits: dict[int, dict[str, Any]] = {}
        for file, x, y, width, height in renderer.get("cells") or []:
            for leak in self._by_sheet.get(base_sheet(file), []):
                size = leak["cell_size"]
                left, top = leak["tx"] * size, leak["ty"] * size
                if left < x + width and x < left + size and top < y + height and y < top + size:
                    hits[leak["id"]] = leak
        return list(hits.values())


def _merge_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
    for r in rows:
        merged.setdefault((base_sheet(r["sheet_name"]), int(r["tx"]), int(r["ty"])), []).append(r)
    leaks: list[dict[str, Any]] = []
    for (sheet, tx, ty), sightings in merged.items():
        main = [r for r in sightings if not r["sheet_name"].lower().endswith(ICON_SUFFIX)]
        icons = [r for r in sightings if r["sheet_name"].lower().endswith(ICON_SUFFIX)]
        shown = (main or icons)[-1]
        leaks.append({
            "id": int(shown["id"]),
            "sheet_name": Path(shown["sheet_name"]).name if main else sheet,
            "tx": tx,
            "ty": ty,
            "cell_size": int(shown["cell_size"]),
            "classification": shown["classification"],
            "kind": leak_kind(sheet),
            "changed_pixels": int(shown["changed_pixels"]),
            "new_pixels": int(shown["new_pixels"]),
            "matched_items": [],
            "old_png": shown["old_png"],
            "new_png": shown["new_png"],
            "diff_png": shown["diff_png"],
            "side_by_side_png": shown["side_by_side_png"],
            "icon_png": icons[-1]["new_png"] if icons else "",
            "has_icon": bool(icons and main),
            "buckets": list(dict.fromkeys(r["bucket_id"] or "local" for r in sightings)),
            "bucket_id": shown["bucket_id"],
            "sightings": len(sightings),
            "created_at": min(float(r["created_at"]) for r in sightings),
            "last_seen_at": max(float(r["created_at"]) for r in sightings),
        })
    return leaks


def _days_text(days: int) -> str:
    return "the same day" if days == 0 else f"{days} day{'s' if days != 1 else ''} later"


def _mark_released(leak: dict[str, Any], item: dict[str, Any], released_at: float | None) -> None:
    leak["status"] = "RELEASED"
    leak["released_item"] = {"id": item["id"], "name": item["name"]}
    if released_at is None or released_at < leak["created_at"]:
        leak["status_label"] = f"used by {item['name']}"
        return
    leak["released_at"] = released_at
    leak["days_to_release"] = int((released_at - leak["created_at"]) // DAY_S)
    leak["status_label"] = f"released as {item['name']}, {_days_text(leak['days_to_release'])}"


def _claim_extra_tile_cells(
    leaks: list[dict[str, Any]],
    owners: dict[tuple[str, int, int], dict[str, Any]],
    release_times: dict[int, float],
) -> None:
    """Marks the edge pieces and animation frames that sit beside a released tile's own cell."""
    open_cells = {
        (leak["sheet_name"].lower(), leak["tx"], leak["ty"]): leak
        for leak in leaks
        if leak["status"] == "UNRELEASED" and leak["kind"] == "TILE"
    }

    def claim(cell: tuple[str, int, int], item: dict[str, Any]) -> None:
        if cell in open_cells and cell not in owners:
            _mark_released(open_cells.pop(cell), item, release_times.get(item["id"]))

    def came_with(cell: tuple[str, int, int], item: dict[str, Any]) -> bool:
        released_at = release_times.get(item["id"])
        return (
            cell in open_cells
            and cell not in owners
            and released_at is not None
            and open_cells[cell]["created_at"] <= released_at + SPRITE_SCAN_LAG_S
        )

    for (sheet, x, y), item in sorted(owners.items()):
        width, height = SPREAD_CELLS.get(item["spread"], (1, 1))
        for dy in range(height):
            for dx in range(width):
                claim((sheet, x + dx, y + dy), item)
        if (width, height) == (1, 1) and item["action"] not in SINGLE_CELL_ACTIONS:
            dx = 1
            while came_with((sheet, x + dx, y), item):
                claim((sheet, x + dx, y), item)
                dx += 1


def collect_leaks(db: Database, gamedata: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every leaked cell once, newest first, marked RELEASED when a real item now draws it."""
    with db._lock:
        rows = [dict(r) for r in db._conn.execute(
            "SELECT * FROM sprite_diffs WHERE classification IN (?, ?) ORDER BY id", LEAK_CLASSES
        )]
    leaks = _merge_rows(rows)
    if not leaks:
        return []
    owners, reserved, by_renderer = _items_by_cell(db, {leak["sheet_name"].lower() for leak in leaks})
    release_times = _release_times(db)

    for leak in leaks:
        key = (leak["sheet_name"].lower(), leak["tx"], leak["ty"])
        leak.update({"status": "UNRELEASED", "status_label": "not released", "released_item": None,
                     "released_at": None, "days_to_release": None, "reserved_id": reserved.get(key)})
        if key in owners and leak["classification"] == UNRELEASED:
            _mark_released(leak, owners[key], release_times.get(owners[key]["id"]))

    _claim_extra_tile_cells(leaks, owners, release_times)

    overlap = _CellOverlap([leak for leak in leaks if leak["status"] == "UNRELEASED"])
    for renderer in _iter_renderers(gamedata):
        item = by_renderer.get(renderer["filename"].lower())
        if item:
            for leak in overlap.covered_by(renderer):
                if leak["status"] == "UNRELEASED":
                    _mark_released(leak, item, release_times.get(item["id"]))

    leaks.sort(key=lambda leak: (-leak["created_at"], leak["sheet_name"], leak["ty"], leak["tx"]))
    return leaks


def filter_leaks(
    leaks: list[dict[str, Any]], status: str = "", kind: str = "", sheet: str = "", classification: str = ""
) -> list[dict[str, Any]]:
    """`kind="SPRITE"` means everything except particle cells."""
    sheet_low = base_sheet(sheet) if sheet else ""
    return [
        leak for leak in leaks
        if (not status or leak["status"] == status)
        and (not kind or leak["kind"] == kind or (kind == "SPRITE" and leak["kind"] != "PARTICLE"))
        and (not sheet_low or leak["sheet_name"].lower() == sheet_low)
        and (not classification or leak["classification"] == classification)
    ]


def count_leaks(leaks: list[dict[str, Any]]) -> dict[str, Any]:
    open_leaks = filter_leaks(leaks, status="UNRELEASED")
    return {
        "total": len(leaks),
        "unreleased": len(filter_leaks(open_leaks, kind="SPRITE")),
        "particles": len(filter_leaks(open_leaks, kind="PARTICLE")),
        "released": len(leaks) - len(open_leaks),
        "sightings": sum(leak["sightings"] for leak in leaks),
        "by_kind": dict(Counter(leak["kind"] for leak in open_leaks)),
    }


def _words(text: str) -> set[str]:
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return {w for w in re.findall(r"[a-z]{4,}", split.lower()) if w not in GENERIC_NAME_WORDS}


def _readable(stem: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem).replace("_", " ").strip()


def _slot_guess(leak: dict[str, Any]) -> str:
    sheet = leak["sheet_name"].lower()
    return next((slot for prefix, slot in SLOT_BY_SHEET if sheet.startswith(prefix)), leak["kind"].capitalize())


def _leaked_audio(db: Database) -> list[str]:
    return [
        str(f.get("name") or "")
        for ev in db.list_events(limit=100, category="AUDIO_LEAK")
        for f in (ev.get("payload") or {}).get("files") or []
    ]


def _added_text(diffs: list[dict[str, Any]]) -> dict[str, str]:
    added: dict[str, str] = {}
    for d in diffs:
        semantic = d.get("semantic") or {}
        entries = semantic.get("added") or semantic.get("added_keys")
        if isinstance(entries, dict):
            added.update({k: str(v) for k, v in entries.items()})
    return added


def _new_renderers(
    gamedata: dict[str, Any] | None, diffs: list[dict[str, Any]], released_files: set[str]
) -> list[dict[str, Any]]:
    """Renderers no real item uses: every unused ItemRenderer, plus other kinds that were added while tracking."""
    added_files = {
        Path(d["asset_path"]).name.lower()
        for d in diffs
        if d["change_type"] == "ADDED" and "Renderers/" in d["asset_path"]
    }
    known = {r["filename"].lower(): r for r in _iter_renderers(gamedata)}
    for d in diffs:
        semantic = d.get("semantic") or {}
        if d["change_type"] == "ADDED" and semantic.get("filename") and semantic.get("cells"):
            known.setdefault(semantic["filename"].lower(), semantic)
    return [
        {**r, "is_new": name in added_files}
        for name, r in known.items()
        if name not in released_files and (name in added_files or r.get("category") == "ItemRenderers")
    ]


def _score(evidence: dict[str, Any]) -> int:
    return min(95, sum(weight for key, weight in CONFIDENCE_WEIGHTS.items() if evidence.get(key)))


def group_probable_items(db: Database, gamedata: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Unreleased leaks gathered into the items they most likely become, best supported first."""
    leaks = filter_leaks(collect_leaks(db, gamedata), status="UNRELEASED")
    diffs = db.list_gamedata_diffs(limit=2000)
    with db._lock:
        released_files = {
            Path(r["renderer_file"]).name.lower()
            for r in db._conn.execute("SELECT DISTINCT renderer_file FROM items WHERE renderer_file != '' AND is_null = 0")
        }
    audio, texts = _leaked_audio(db), _added_text(diffs)
    banners = [leak for leak in leaks if leak["kind"] == "STORE"]
    art = [leak for leak in leaks if leak["kind"] != "STORE"]
    overlap = _CellOverlap(art)
    claimed: set[int] = set()
    groups: list[dict[str, Any]] = []

    def add_group(name: str, cells: list[dict[str, Any]], renderer: dict[str, Any] | None) -> None:
        sprites = [c for c in cells if c["kind"] != "PARTICLE"]
        effects = [c for c in cells if c["kind"] == "PARTICLE"]
        words = _words(renderer["name"]) if renderer else set()
        named_audio = [a for a in audio if words & _words(Path(a).stem)]
        text = {k: v for k, v in texts.items() if words and len(words & _words(f"{k} {v}")) == len(words)}
        seen_at = min((c["created_at"] for c in cells), default=0.0)
        same_time = [b for b in banners if seen_at and abs(b["created_at"] - seen_at) < 2 * DAY_S]
        evidence = {
            "sprite": bool(sprites),
            "icon": any(c["has_icon"] for c in sprites),
            "renderer": renderer["filename"] if renderer else "",
            "reserved_id": next((c["reserved_id"] for c in sprites if c["reserved_id"]), None),
            "sound": sorted(set((renderer or {}).get("sounds") or []) | set(named_audio)),
            "text": dict(list(text.items())[:5]),
            "effects": len(effects),
            "store_art": len(same_time) if 0 < len(same_time) <= 3 else 0,
        }
        confidence = _score(evidence)
        shown = max(sprites or effects, key=lambda c: c["new_pixels"], default=None)
        groups.append({
            "key": f"xml:{renderer['filename']}" if renderer else f"cell:{shown['sheet_name']}:{shown['tx']}:{shown['ty']}",
            "name": name,
            "guess": _slot_guess(shown) if shown else (renderer or {}).get("category", ""),
            "confidence": confidence,
            "confidence_label": "high" if confidence >= 70 else "medium" if confidence >= 55 else "low",
            "evidence": evidence,
            "cells": sprites,
            "effect_cells": effects,
            "preview_png": shown["new_png"] if shown else "",
            "first_seen_at": seen_at,
        })
        claimed.update(c["id"] for c in cells)

    for renderer in _new_renderers(gamedata, diffs, released_files):
        cells = overlap.covered_by(renderer)
        if cells or renderer["is_new"]:
            add_group(_readable(renderer["name"]), cells, renderer)
    for leak in art:
        if leak["id"] not in claimed and leak["kind"] != "PARTICLE":
            add_group(f"Unnamed {_slot_guess(leak).lower()} ({leak['tx']},{leak['ty']})", [leak], None)

    groups.sort(key=lambda g: (-g["confidence"], -g["first_seen_at"], g["key"]))
    return groups


def leaked_coords(db: Database) -> set[tuple[str, int, int]]:
    """`(sheet, tx, ty)` of every cell ever flagged as an unreleased sprite."""
    with db._lock:
        rows = db._conn.execute(
            "SELECT DISTINCT sheet_name, tx, ty FROM sprite_diffs WHERE classification = ?", (UNRELEASED,)
        ).fetchall()
    return {(base_sheet(r["sheet_name"]), int(r["tx"]), int(r["ty"])) for r in rows}
