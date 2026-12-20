"""Advanced Growtopia Intelligence Engines:
- Trade-Lock Unlock Calendar & Automated 7d / 24h / Live Unlock Alerts
- Full Recursive Splice Tree & Base Seed Calculator (+ Reverse "Used In" Lookup)
- Unified Upcoming Feature Dossiers (correlating RmlUi + Localization + Flags + Mach-O RPCs)
- Full Leak -> Release Lifecycle Timeline Tracker
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from ..db import Database
from .priority_sorter import MONTH_NUM, _parse_trade_lock, strip_gt_colors


def _fmt_duration(seconds: int) -> str:
    if seconds <= 0:
        return "0s"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h >= 24:
        d, h2 = divmod(h, 24)
        return f"{d}d {h2}h" if h2 else f"{d}d"
    if h:
        return f"{h}h {m}m" if m else f"{h}h"
    if m:
        return f"{m}m {s}s" if s else f"{m}m"
    return f"{s}s"


# ============================================================================
# 1. Trade-Lock Unlock Calendar & Automated Alerts
# ============================================================================
def scan_trade_lock_calendar(
    db: Database,
    today: date | None = None,
    days_ahead: int = 365,
    include_recent_days: int = 7,
) -> list[dict[str, Any]]:
    """Return all trade-locked items sorted chronologically by unlock date."""
    ref_today = today or datetime.now(timezone.utc).date()
    with db._lock:
        rows = db._conn.execute(
            "SELECT id, name, tier, rarity, info, texture, texture_x, texture_y, renderer_file "
            "FROM items WHERE is_null = 0 AND is_seed = 0 AND info LIKE '%untradeable until%' "
            "ORDER BY id DESC"
        ).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        info_clean = strip_gt_colors(r["info"] or "")
        tl = _parse_trade_lock(info_clean)
        if not tl:
            continue
        m_num = MONTH_NUM.get(tl[0].lower())
        if not m_num:
            continue
        try:
            udt = date(tl[2], m_num, tl[1])
        except ValueError:
            continue
        days_left = (udt - ref_today).days
        if days_left < -include_recent_days or days_left > days_ahead:
            continue

        if days_left < 0:
            status = "RECENTLY_UNLOCKED"
        elif days_left == 0:
            status = "UNLOCKING_TODAY"
        elif days_left == 1:
            status = "SOON_24H"
        elif days_left <= 7:
            status = "SOON_7D"
        else:
            status = "UPCOMING"

        out.append({
            "item_id": int(r["id"]),
            "name": str(r["name"]),
            "tier": str(r["tier"] or ""),
            "is_immortal": str(r["tier"] or "") == "6",
            "rarity": int(r["rarity"] or 0),
            "unlock_date": udt.strftime("%b %d, %Y"),
            "unlock_iso": udt.isoformat(),
            "days_left": days_left,
            "status": status,
            "texture": str(r["texture"] or ""),
            "texture_x": int(r["texture_x"] or 0),
            "texture_y": int(r["texture_y"] or 0),
            "renderer_file": str(r["renderer_file"] or ""),
        })

    out.sort(key=lambda x: (x["days_left"], not x["is_immortal"], -x["item_id"]))
    return out


def check_due_unlock_alerts(db: Database, today: date | None = None) -> list[dict[str, Any]]:
    """Find trade-locked items crossing 7-day, 24-hour, or NOW TRADEABLE milestones (deduped in DB)."""
    ref_today = today or datetime.now(timezone.utc).date()
    cal = scan_trade_lock_calendar(db, today=ref_today, days_ahead=8, include_recent_days=0)
    if not cal:
        return []

    notified: dict[str, Any] = db.get_setting("trade_unlock_notified", {}) or {}
    due: list[dict[str, Any]] = []
    changed = False

    for entry in cal:
        dl = entry["days_left"]
        milestone = ""
        if dl == 0:
            milestone = "LIVE"
        elif dl == 1:
            milestone = "24H"
        elif dl == 7:
            milestone = "7D"
        if not milestone:
            continue

        key = f"{entry['item_id']}:{entry['unlock_iso']}:{milestone}"
        if key in notified:
            continue
        notified[key] = ref_today.isoformat()
        changed = True
        due.append({**entry, "milestone": milestone})

    if changed:
        # Keep map bounded to latest 1500 keys
        if len(notified) > 1500:
            notified = dict(list(notified.items())[-1200:])
        db.set_setting("trade_unlock_notified", notified)
    return due


# ============================================================================
# 2. Full Recursive Splice Tree & Reverse "Used In" Lookup
# ============================================================================
def build_splice_tree(db: Database, item_id: int, max_depth: int = 6) -> dict[str, Any]:
    """Expand an item's splice recipe recursively down to base farmables + list what it splices into."""
    root_item = db.get_item(item_id)
    if not root_item:
        return {"ok": False, "error": "Item not found"}

    # If user picked the Seed, jump to its block/item partner if needed (even ID = item, odd = seed)
    if root_item.get("is_seed") and int(root_item["id"]) > 0:
        parent = db.get_item(int(root_item["id"]) - 1)
        if parent and not parent.get("is_seed"):
            root_item = parent

    base_counts: Counter[str] = Counter()
    all_nodes: set[int] = set()
    tree_lines: list[str] = []

    def _walk(iid: int, prefix: str, is_last: bool, depth: int, stack: set[int]) -> dict[str, Any]:
        it = db.get_item(iid)
        if not it:
            node_lbl = f"#{iid} (Unknown)"
            if depth > 0:
                tree_lines.append(f"{prefix}{'└── ' if is_last else '├── '}{node_lbl}")
            return {"id": iid, "name": node_lbl, "rarity": 0, "grow_time": 0, "children": []}

        # In items.dat v23, splice recipes are stored on the odd-numbered Seed item (`block_id + 1`)!
        display_it = it
        seed_it = it if it.get("is_seed") else db.get_item(iid + 1)
        if it.get("is_seed") and iid > 0 and it["name"].endswith(" Seed"):
            even = db.get_item(iid - 1)
            if even and not even.get("is_seed") and even["name"].lower() == it["name"][:-5].lower():
                display_it = even

        r0 = int(display_it.get("recipe_0") or 0)
        r1 = int(display_it.get("recipe_1") or 0)
        if not (r0 and r1) and seed_it and seed_it.get("is_seed"):
            r0 = int(seed_it.get("recipe_0") or 0)
            r1 = int(seed_it.get("recipe_1") or 0)

        name = display_it["name"]
        rarity = int(display_it.get("rarity") or 0)
        grow = int(display_it.get("grow_time") or (seed_it.get("grow_time") if seed_it else 0) or 0)
        all_nodes.add(int(display_it["id"]))

        tag = f"{name} (R{rarity}" + (f", {_fmt_duration(grow)}" if grow else "") + ")"
        if depth == 0:
            tree_lines.append(tag)
        else:
            tree_lines.append(f"{prefix}{'└── ' if is_last else '├── '}{tag}")

        children: list[dict[str, Any]] = []
        if r0 and r1 and depth < max_depth and int(display_it["id"]) not in stack:
            next_stack = stack | {int(display_it["id"])}
            child_prefix = prefix + ("    " if is_last else "│   ") if depth > 0 else ""
            children.append(_walk(r0, child_prefix, False, depth + 1, next_stack))
            children.append(_walk(r1, child_prefix, True, depth + 1, next_stack))
        else:
            if depth > 0:
                base_counts[name] += 1

        return {
            "id": int(display_it["id"]),
            "name": name,
            "rarity": rarity,
            "grow_time": grow,
            "children": children,
        }

    tree = _walk(int(root_item["id"]), "", True, 0, set())

    # Reverse lookup: what items use this item (or its seed ID) as a splice ingredient?
    rid = int(root_item["id"])
    seed_id = rid + 1
    with db._lock:
        used_rows = db._conn.execute(
            "SELECT id, name, rarity, is_seed FROM items WHERE is_null = 0 "
            "AND (recipe_0 IN (?, ?) OR recipe_1 IN (?, ?)) ORDER BY rarity ASC, name ASC LIMIT 25",
            (rid, seed_id, rid, seed_id),
        ).fetchall()
    used_in = []
    seen_used: set[int] = set()
    for r in used_rows:
        uid = int(r["id"]) - 1 if r["is_seed"] and int(r["id"]) > 0 else int(r["id"])
        if uid in seen_used:
            continue
        seen_used.add(uid)
        u_it = db.get_item(uid) if uid != int(r["id"]) else dict(r)
        if u_it:
            used_in.append({"id": int(u_it["id"]), "name": str(u_it["name"]), "rarity": int(u_it["rarity"])})

    is_spliceable = bool(tree["children"])
    return {
        "ok": True,
        "item": root_item,
        "is_spliceable": is_spliceable,
        "tree": tree,
        "tree_text": "\n".join(tree_lines[:45]),
        "base_ingredients": [{"name": k, "count": v} for k, v in base_counts.most_common(15)],
        "total_steps": max(0, len(all_nodes) - 1),
        "used_in": used_in,
    }


# ============================================================================
# 3. Unified "Upcoming Feature Dossiers"
# ============================================================================
_FEATURE_NOISE_WORDS = {
    "ui", "model", "screen", "popup", "dialog", "panel", "button", "item", "items",
    "config", "data", "game", "gamedata", "xml", "yaml", "rml", "json", "txt",
    "default", "main", "base", "common", "generic", "render", "renderer", "on",
    "set", "get", "update", "start", "end", "show", "hide", "new", "old", "the",
}


def _extract_feature_tokens(text: str) -> list[str]:
    """Split CamelCase / snake_case identifiers into meaningful lowercase feature tokens."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"[^A-Za-z0-9]+", " ", spaced).lower()
    return [tok for tok in spaced.split() if len(tok) >= 4 and tok not in _FEATURE_NOISE_WORDS]


def build_feature_dossiers(
    db: Database,
    gamedata: dict[str, Any] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Correlate FeatureEnableFlags, RmlUi C++ models, Localization keys, recent GameData diffs & Mach-O RPCs."""
    gd = gamedata or {}
    buckets: dict[str, dict[str, Any]] = {}

    def get_dossier(stem: str, title: str) -> dict[str, Any]:
        key = stem.lower()
        if key not in buckets:
            buckets[key] = {
                "key": key,
                "title": title,
                "flags": [],
                "ui_screens": [],
                "cpp_models": [],
                "localization_keys": [],
                "rpcs": [],
                "recent_diffs": [],
                "score": 0,
            }
        return buckets[key]

    # 1. Seed dossiers from RmlUi C++ data-models (strongest signal of a real game feature!)
    for sc in gd.get("ui_screens") or []:
        for model in sc.get("data_models") or []:
            clean = re.sub(r"(?:Ui)?Model$", "", model)
            if len(clean) < 3:
                continue
            d = get_dossier(clean, re.sub(r"([a-z])([A-Z])", r"\1 \2", clean))
            if model not in d["cpp_models"]:
                d["cpp_models"].append(model)
            if sc["path"] not in d["ui_screens"]:
                d["ui_screens"].append(sc["path"])
            d["score"] += 10

    # 2. Seed / enrich from FeatureEnableFlags.yaml & GameplayFeaturesConfig.yaml & AuctionSystemConfig.yaml
    configs = gd.get("configs") or {}
    for cfg_name in ("FeatureEnableFlags.yaml", "GameplayFeaturesConfig.yaml", "AuctionSystemConfig.yaml"):
        cfg_data = (configs.get(cfg_name) or {}).get("data")
        cfg_stem = re.sub(r"(?:System)?Config\.yaml$", "", cfg_name, flags=re.I)
        if isinstance(cfg_data, dict):
            for k, v in cfg_data.items():
                toks = _extract_feature_tokens(f"{cfg_stem} {k}")
                entry_str = f"{k}={v}"
                matched = False
                for dk, d in buckets.items():
                    if any(t in dk or dk in t for t in toks):
                        if entry_str not in d["flags"]:
                            d["flags"].append(entry_str)
                            d["score"] += 15
                        matched = True
                if not matched and toks:
                    d = get_dossier(toks[0], str(k))
                    if entry_str not in d["flags"]:
                        d["flags"].append(entry_str)
                        d["score"] += 12

    # 3. Correlate Localization.xml keys (especially recent event mail / promo / feature strings)
    loc = gd.get("localization") or {}
    for lk, lv in loc.items():
        low_k = lk.lower()
        for dk, d in buckets.items():
            if len(dk) >= 5 and dk in low_k and len(d["localization_keys"]) < 6:
                d["localization_keys"].append(lk)
                d["score"] += 2

    # 4. Correlate latest binary Mach-O / PE RPCs & action| commands
    bins = db.list_binary_reports(limit=2)
    if bins:
        sigs = (bins[0].get("report") or {}).get("signals") or {}
        rpcs = (sigs.get("on_rpcs") or []) + (sigs.get("action_cmds") or [])
        for sig in rpcs:
            low_s = sig.lower()
            for dk, d in buckets.items():
                if len(dk) >= 5 and dk in low_s and len(d["rpcs"]) < 6:
                    d["rpcs"].append(sig)
                    d["score"] += 4

    # 5. Correlate recent GameData diffs (highest weight — shows ACTIVE changes!)
    diffs = db.list_gamedata_diffs(limit=60)
    for gd_row in diffs:
        ap = gd_row.get("asset_path", "")
        summ = gd_row.get("summary", "")
        low_blob = f"{ap} {summ}".lower()
        for dk, d in buckets.items():
            if len(dk) >= 4 and dk in low_blob and len(d["recent_diffs"]) < 5:
                d["recent_diffs"].append(f"`{Path(ap).name}` — {summ[:90]}")
                d["score"] += 25

    ranked = [
        d for d in buckets.values()
        if (len(d["cpp_models"]) + len(d["flags"]) + len(d["recent_diffs"])) >= 2
        or bool(d["recent_diffs"])
    ]
    ranked.sort(key=lambda x: (-x["score"], x["title"]))
    return ranked[:limit]


# ============================================================================
# 4. Full Leak -> Release Lifecycle Timeline Tracker
# ============================================================================
def build_item_lifecycle(db: Database, item: dict[str, Any]) -> dict[str, Any]:
    """Assemble the complete timeline of an item from first CDN leak -> XML -> items.dat -> trade unlock."""
    iid = int(item["id"])
    name = str(item.get("name") or "")
    tex = Path(str(item.get("texture") or "")).name
    tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    rfile = Path(str(item.get("renderer_file") or "")).name

    timeline: list[dict[str, Any]] = []

    # 1. Sprite diff / pre-release CDN sighting
    if tex:
        with db._lock:
            sp_rows = db._conn.execute(
                "SELECT bucket_id, classification, changed_pixels, created_at FROM sprite_diffs "
                "WHERE lower(sheet_name) = ? AND tx = ? AND ty = ? ORDER BY created_at ASC LIMIT 5",
                (tex.lower(), tx, ty),
            ).fetchall()
        for sr in sp_rows:
            ts = float(sr["created_at"])
            timeline.append({
                "ts": ts,
                "date": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "stage": "CDN SPRITE LEAK" if sr["classification"] == "UNRELEASED_PRE_RELEASE" else "SPRITE DIFF",
                "detail": f"Spotted on `{tex}` ({tx},{ty}) in bucket `{sr['bucket_id'] or 'local'}` ({sr['changed_pixels']}px)",
            })

    # 2. ItemRenderer XML diff sighting
    if rfile:
        with db._lock:
            gd_rows = db._conn.execute(
                "SELECT source, change_type, summary, created_at FROM gamedata_diffs "
                "WHERE lower(asset_path) LIKE ? ORDER BY created_at ASC LIMIT 5",
                (f"%{rfile.lower()}",),
            ).fetchall()
        for gr in gd_rows:
            ts = float(gr["created_at"])
            timeline.append({
                "ts": ts,
                "date": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "stage": f"XML {gr['change_type']}",
                "detail": f"`{rfile}` via `{gr['source']}` — {gr['summary'][:100]}",
            })

    # 3. items.dat mutations (ADDED / UN_NULLED / RENAMED / MODIFIED)
    with db._lock:
        id_rows = db._conn.execute(
            "SELECT change_type, item_name, old_name, changes_json, created_at FROM item_diffs "
            "WHERE item_id = ? ORDER BY created_at ASC LIMIT 10",
            (iid,),
        ).fetchall()
    for ir in id_rows:
        ts = float(ir["created_at"])
        ct = str(ir["change_type"])
        det = f"#{iid} **{ir['item_name']}**"
        if ct == "RENAMED" and ir["old_name"]:
            det = f"`{ir['old_name']}` → **{ir['item_name']}**"
        timeline.append({
            "ts": ts,
            "date": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "stage": f"ITEMS.DAT {ct}",
            "detail": det,
        })

    # 4. Trade-lock unlock milestone (past or future!)
    tl = _parse_trade_lock(strip_gt_colors(item.get("info") or ""))
    if tl:
        m_num = MONTH_NUM.get(tl[0].lower())
        if m_num:
            try:
                udt = date(tl[2], m_num, tl[1])
                days_left = (udt - datetime.now(timezone.utc).date()).days
                state = f"in {days_left}d" if days_left > 0 else ("TODAY!" if days_left == 0 else f"{-days_left}d ago")
                timeline.append({
                    "ts": datetime(udt.year, udt.month, udt.day, tzinfo=timezone.utc).timestamp(),
                    "date": udt.strftime("%Y-%m-%d"),
                    "stage": "TRADE UNLOCK",
                    "detail": f"Becomes tradeable on **{udt.strftime('%b %d, %Y')}** ({state})",
                })
            except ValueError:
                pass

    timeline.sort(key=lambda x: x["ts"])

    # Look up original Discord leak message link if recorded
    leak_msg_map: dict[str, Any] = db.get_setting("leak_msg_map", {}) or {}
    orig_msg = leak_msg_map.get(f"{tex.lower()}:{tx}:{ty}") if tex else None

    return {
        "item_id": iid,
        "name": name,
        "timeline": timeline,
        "was_leaked_before_release": any(t["stage"] == "CDN SPRITE LEAK" for t in timeline),
        "original_leak_message": orig_msg,
    }
