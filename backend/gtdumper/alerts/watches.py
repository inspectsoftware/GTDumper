"""Personal watchlists: which new rows of a feed table match which person's terms."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from ..db import Database
from .leaks import first_sightings

MIN_TERM = 3
MAX_PER_USER = 25
WATCHED_EVENTS = {
    "SERVER", "STORE_RELEASE", "CLIENT_UPDATE", "BINARY", "BETA_SERVER", "AUDIO_LEAK", "CDN_BUCKET",
    "PRE_RELEASE_SHEET", "TRADE_UNLOCK", "WOTD",
}


class WatchError(ValueError):
    pass


def normalize_term(term: str) -> str:
    """Item ids become `#123`; sheet file names lose their extension."""
    clean = " ".join(term.lower().split()).removesuffix(".rttex")
    if clean.lstrip("#").isdigit():
        return f"#{int(clean.lstrip('#'))}"
    if len(clean) < MIN_TERM:
        raise WatchError(f"Use at least {MIN_TERM} characters, or an item id.")
    return clean[:80]


def add_watch(db: Database, user_id: str, channel_id: str, term: str) -> str:
    clean = normalize_term(term)
    existing = db.list_watches(user_id)
    if len(existing) >= MAX_PER_USER and clean not in {w["term"] for w in existing}:
        raise WatchError(f"You already watch {MAX_PER_USER} things. Remove one with /unwatch first.")
    db.add_watch(user_id, channel_id, clean)
    return clean


def _item_entry(row: dict[str, Any]) -> dict[str, Any]:
    names = " → ".join(n for n in (row.get("old_name"), row["item_name"]) if n)
    change = row["change_type"].lower().replace("un_nulled", "filled reserved slot").replace("_", " ")
    return {"ids": {row["item_id"]}, "text": names, "line": f"Item {change}: #{row['item_id']} {names}"}


def _sprite_entry(row: dict[str, Any]) -> dict[str, Any]:
    matched = row.get("matched_items")
    items = matched if isinstance(matched, list) else json.loads(row.get("matched_items_json") or "[]")
    owners = ", ".join(i["name"] for i in items[:3])
    sheet = Path(row["sheet_name"]).stem
    kind = row["classification"].lower().replace("_", " ")
    return {
        "ids": {i["id"] for i in items},
        "text": f"{sheet} {owners}",
        "line": f"Sprite ({kind}): {sheet} ({row['tx']},{row['ty']})" + (f" · {owners}" if owners else ""),
    }


def _gamedata_entry(row: dict[str, Any]) -> dict[str, Any]:
    changed = [line for line in (row.get("unified_diff") or "").splitlines() if line[:1] in "+-"]
    name = Path(row["asset_path"]).name
    return {
        "ids": set(),
        "text": " ".join([row["asset_path"], row["summary"], *changed]),
        "line": f"File {row['change_type'].lower()}: {name} · {row['summary'][:120]}",
    }


def _event_entry(row: dict[str, Any]) -> dict[str, Any]:
    return {"ids": set(), "text": f"{row['title']} {row['summary']}", "line": f"{row['title']} · {row['summary'][:120]}"}


ENTRY_OF: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "item_diffs": _item_entry,
    "sprite_diffs": _sprite_entry,
    "gamedata_diffs": _gamedata_entry,
    "events": _event_entry,
}


def match_rows(db: Database, table: str, rows: list[dict[str, Any]], watches: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str]]:
    """`(watch, line)` for every row a watch matches; a row reaches the same person once."""
    if table == "sprite_diffs":
        rows = first_sightings(db, rows)
    elif table == "events":
        rows = [r for r in rows if r["category"] in WATCHED_EVENTS]
    hits: list[tuple[dict[str, Any], str]] = []
    for row in rows:
        entry = ENTRY_OF[table](row)
        text = entry["text"].lower()
        told: set[str] = set()
        for watch in watches:
            term = watch["term"]
            matches = int(term[1:]) in entry["ids"] if term.startswith("#") and term[1:].isdigit() else term in text
            if matches and watch["user_id"] not in told and row["created_at"] >= watch["created_at"]:
                told.add(watch["user_id"])
                hits.append((watch, entry["line"]))
    return hits
