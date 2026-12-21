"""Suggestions for slash command options: items, sheets, renderers, archived versions and a person's watches."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from ..config import Config
from ..db import Database
from ..parsers.gamedata import RENDERER_CATEGORIES
from ..trackers.versions import list_versions

MAX_CHOICES = 25
MAX_TEXT = 100

Choice = dict[str, str]


def _choices(values: Iterable[tuple[str, str]]) -> list[Choice]:
    fitting = ((name[:MAX_TEXT], value) for name, value in values if value and len(value) <= MAX_TEXT)
    return [{"name": name, "value": value} for name, value in fitting][:MAX_CHOICES]


def _ranked(names: Iterable[str], typed: str) -> list[str]:
    low = typed.lower()
    found = {n for n in names if low in n.lower()}
    return sorted(found, key=lambda n: (not n.lower().startswith(low), n.lower()))[:MAX_CHOICES]


def suggest_items(db: Database, typed: str) -> list[tuple[str, str]]:
    return [(f"{name} (#{iid})", str(iid)) for iid, name in db.suggest_items(typed.strip(), MAX_CHOICES)]


def _suggest_item_list(db: Database, typed: str) -> list[tuple[str, str]]:
    """Completes the last entry of a comma-separated list, keeping what was already picked."""
    done, _, last = typed.rpartition(",")
    prefix = f"{done.strip()}, " if done.strip() else ""
    return [(prefix + label, prefix + value) for label, value in suggest_items(db, last)]


def _renderer_names(gamedata: dict[str, Any] | None) -> list[str]:
    renderers = (gamedata or {}).get("renderers") or {}
    return [Path(r["filename"]).stem for category in RENDERER_CATEGORIES for r in renderers.get(category, [])]


def _suggest_versions(config: Config, db: Database, typed: str) -> list[tuple[str, str]]:
    out = []
    for v in list_versions(config, db):
        day = datetime.fromtimestamp(v["created_at"], timezone.utc).strftime("%Y-%m-%d")
        out.append((f"#{v['id']} · {day} · {v['item_count']:,} items (v{v['version']})", str(v["id"])))
    return [c for c in out if typed.lower() in c[0].lower()]


def suggest(
    config: Config, db: Database, gamedata: dict[str, Any] | None, command: str, option: str, typed: str, user_id: str
) -> list[Choice]:
    def items() -> list[tuple[str, str]]:
        return suggest_items(db, typed)

    def items_and_renderers() -> list[tuple[str, str]]:
        renderers = [(f"{n} (renderer)", n) for n in _ranked(_renderer_names(gamedata), typed)] if typed else []
        return items()[: MAX_CHOICES - min(10, len(renderers))] + renderers

    def sheets() -> list[tuple[str, str]]:
        return [(n, n) for n in _ranked(db.sheet_names(), typed)]

    def versions() -> list[tuple[str, str]]:
        return _suggest_versions(config, db, typed)

    def watches() -> list[tuple[str, str]]:
        return [(w["term"], w["term"]) for w in db.list_watches(user_id) if typed.lower() in w["term"]]

    sources: dict[tuple[str, str], Callable[[], list[tuple[str, str]]]] = {
        ("animate", "query"): items_and_renderers,
        ("wear", "items"): lambda: _suggest_item_list(db, typed),
        ("leaks", "sheet"): sheets,
        ("sprite", "sheet"): sheets,
        ("sheet", "name"): sheets,
        ("compare", "old"): versions,
        ("compare", "new"): versions,
        ("recap", "version"): versions,
        ("unwatch", "term"): watches,
    }
    return _choices(sources.get((command, option), items)())
