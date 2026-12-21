"""One summary per game update: new items, leaks, code and data changes, and prices."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import Config
from ..db import Database
from ..trackers.versions import UnknownVersion, compare_versions, list_versions
from .leaks import collect_leaks, filter_leaks
from .priority_sorter import infer_how_to_obtain

SETTLE_S = 30 * 60
STALE_S = 2 * 86400
POSTED_SETTING = "recap_posted_snapshot"
RE_ADDED_PACK = re.compile(r'^\+\s*"title":\s*"([^"]+)"(?:(?!^[+ -]\s*\}).)*?^\+\s*"price":\s*"([^"]+)"', re.M | re.S)
RELEASE_CHANGES = (("added", "new"), ("un_nulled", "filled a reserved slot"), ("renamed", "renamed"))


def _new_items(db: Database, gamedata: dict[str, Any] | None, diff: dict[str, Any]) -> list[dict[str, Any]]:
    leaks = {
        leak["released_item"]["id"]: leak
        for leak in collect_leaks(db, gamedata)
        if leak["released_at"] and leak["days_to_release"] is not None
    }
    items = []
    for key, change in RELEASE_CHANGES:
        for entry in diff[key]:
            item = entry["item"]
            if item["is_seed"] or item["is_null_placeholder"]:
                continue
            full = db.get_item(item["id"]) or item
            obtain = infer_how_to_obtain(full, db, gamedata)
            leak = leaks.get(item["id"])
            items.append({
                "id": item["id"],
                "name": item["name"],
                "old_name": entry.get("old_name", "") if key == "renamed" else "",
                "change": change,
                "type": item.get("clothing_name") or item.get("action_name") or "",
                "how": obtain["summary"],
                "price": obtain.get("price", "") if obtain.get("price_source") != "unknown" else "",
                "has_renderer": bool(item.get("renderer_file")),
                "tier_name": item.get("tier_name", ""),
                "leaked_days_before": leak["days_to_release"] if leak else None,
                "item": full,
            })
    items.sort(key=lambda i: (i["change"] == "renamed", not i["has_renderer"], -i["id"]))
    return items


def _packs_added(gamedata_diffs: list[dict[str, Any]]) -> list[dict[str, str]]:
    packs: dict[str, str] = {}
    for d in gamedata_diffs:
        if d["asset_path"].endswith("iapFallbacks.json"):
            packs.update(RE_ADDED_PACK.findall(d.get("unified_diff") or ""))
    return [{"title": title, "price": price} for title, price in packs.items()]


def _latest_per_file(diffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for d in diffs:
        by_name.setdefault(Path(d["asset_path"]).name, d)
    return [
        {"file": name, "change_type": d["change_type"], "category": d["category"], "summary": d["summary"]}
        for name, d in by_name.items()
    ]


def build_recap(
    config: Config,
    db: Database,
    gamedata: dict[str, Any] | None = None,
    new_id: int | None = None,
    old_id: int | None = None,
) -> dict[str, Any]:
    """Recap of the update that brought version `new_id` (default: the newest) since `old_id` (default: the one before)."""
    versions = list_versions(config, db)
    new = next((v for v in versions if new_id in (None, v["id"])), None)
    old = next((v for v in versions if new and v["created_at"] < new["created_at"] and old_id in (None, v["id"])), None)
    if not new or not old:
        raise UnknownVersion("a recap needs two archived items.dat versions")

    diff = compare_versions(config, db, old["id"], new["id"])
    since, until = old["created_at"], new["created_at"] + SETTLE_S
    with_window = [d for d in db.list_gamedata_diffs(limit=5000) if since < d["created_at"] <= until]
    events = [e for e in db.list_events(limit=2000) if since < e["created_at"] <= until]
    leaks = [leak for leak in collect_leaks(db, gamedata) if since < leak["created_at"] <= until]
    fresh = filter_leaks(leaks, status="UNRELEASED", kind="SPRITE")
    items = _new_items(db, gamedata, diff)
    summary = diff["summary"]
    return {
        "snapshot_id": new["id"],
        "previous_snapshot_id": old["id"],
        "title": f"Update recap: items.dat v{new['version']}, {old['item_count']:,} to {new['item_count']:,} items",
        "from": since,
        "to": new["created_at"],
        "counts": {
            "new_items": len(items),
            "modified_items": summary["modified"],
            "removed_items": summary["removed"],
            "reserved_slots": sum(1 for e in diff["added"] if e["item"]["is_null_placeholder"]),
            "new_leaks": len(fresh),
            "leaks_released": sum(1 for i in items if i["leaked_days_before"] is not None),
        },
        "items": items,
        "leaks": fresh,
        "gamedata": _latest_per_file(with_window),
        "packs": _packs_added(with_window),
        "code": [
            {"title": e["title"], "summary": e["summary"]}
            for e in events if e["category"] in ("BINARY", "CLIENT_UPDATE", "STORE_RELEASE")
        ],
    }


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def recap_summary(recap: dict[str, Any]) -> str:
    c = recap["counts"]
    parts = [_plural(c["new_items"], "new item"), _plural(c["modified_items"], "changed item"),
             _plural(c["new_leaks"], "unreleased sprite"), _plural(len(recap["gamedata"]), "data file") + " changed"]
    if recap["packs"]:
        parts.append(_plural(len(recap["packs"]), "new store pack"))
    if c["leaks_released"]:
        parts.append(f"{c['leaks_released']} seen as leaks first")
    return ", ".join(parts)


def _item_text(item: dict[str, Any]) -> str:
    leaked = item["leaked_days_before"]
    notes = [n for n in (item["price"], f"leaked {leaked}d earlier" if leaked is not None else "") if n]
    renamed = f"{item['old_name']} → " if item["old_name"] else ""
    return f"#{item['id']} {renamed}**{item['name']}**" + (f" · {' · '.join(notes)}" if notes else "")


def recap_sections(recap: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Headed lists shared by the Discord embed and the Markdown export."""
    sections = [
        ("New items", [_item_text(i) for i in recap["items"]]),
        ("Still unreleased", [f"`{leak['sheet_name']}` ({leak['tx']},{leak['ty']})" for leak in recap["leaks"]]),
        ("Data changes", [f"`{g['file']}` · {g['summary']}" for g in recap["gamedata"]]),
        ("New store packs", [f"{p['title']} · ${p['price']}" for p in recap["packs"]]),
        ("Client and code", [f"**{c['title']}** · {c['summary']}" for c in recap["code"]]),
    ]
    return [(title, lines) for title, lines in sections if lines]


def recap_markdown(recap: dict[str, Any]) -> str:
    def day(ts: float) -> str:
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")

    lines = [f"# {recap['title']}", "", f"{day(recap['from'])} to {day(recap['to'])}: {recap_summary(recap)}."]
    for title, entries in recap_sections(recap):
        lines += ["", f"## {title}", *(f"- {e}" for e in entries)]
    return "\n".join(lines) + "\n"


def due_recap(config: Config, db: Database, now: float | None = None) -> tuple[int, int] | None:
    """`(new_id, old_id)` once the newest version has settled; versions already covered or too old are skipped."""
    now = now or time.time()
    versions = list_versions(config, db, limit=50)
    if len(versions) < 2:
        return None
    newest = versions[0]
    posted = int(db.get_setting(POSTED_SETTING, 0) or 0)
    age = now - newest["created_at"]
    if newest["id"] <= posted or age < SETTLE_S:
        return None
    if age > STALE_S:
        db.set_setting(POSTED_SETTING, newest["id"])
        return None
    covered = next((v["id"] for v in versions[1:] if v["id"] == posted), versions[1]["id"])
    return newest["id"], covered
