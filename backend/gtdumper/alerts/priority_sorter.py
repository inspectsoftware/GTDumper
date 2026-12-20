"""Priority Intelligence Sorter & Automatic 'How to Obtain' Deduction Engine.

Scores every Growtopia item release, pre-release sprite leak, GameData change, and
binary/code diff into priority tiers (`P0`, `P1`, `P2`, `LOW`) so only genuinely
important finds ping the owner — enriched with cropped PNG sprites and deduced
acquisition methods (splice recipes, Dungeon leaderboards, IAP/store/Grow Pass/event
clues, trade-lock dates, and leaked-to-released cross-matching).
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..db import Database

# Ordered (pattern, human label) rules scanned against item lore / Localization / Hints
OBTAIN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sponsored\s+by\s+\S+|completing\s+all\s+epic\s+quests", re.I), "Sponsored / Epic Quest Item"),
    (re.compile(r"royal\s+grow\s*pass", re.I), "Royal Grow Pass"),
    (re.compile(r"grow\s*pass", re.I), "Grow Pass"),
    (re.compile(r"subscriber(?:'s)?\s+item|(?:monthly|annual|yearly)\s+subscriber|subscription", re.I), "Subscriber Item"),
    (re.compile(r"item\s+of\s+the\s+month|\biotm\b", re.I), "Item of the Month (IOTM)"),
    (re.compile(r"voucher\s+dayz?", re.I), "Voucher Dayz"),
    (re.compile(r"growtoken|token\s+store", re.I), "Growtoken Store"),
    (re.compile(r"night\s+market", re.I), "Night Market"),
    (re.compile(r"dungeon|leaderboard", re.I), "Dungeons / Leaderboard"),
    (re.compile(r"winterfest|growch|santa|christmas", re.I), "Winterfest Event"),
    (re.compile(r"harvest\s*fest|mooncake", re.I), "HarvestFest Event"),
    (re.compile(r"halloween|spooky|dark\s+king", re.I), "Halloween Event"),
    (re.compile(r"valentine|love\s*fest", re.I), "Valentine's Week"),
    (re.compile(r"summer\s*fest|beach\s+party", re.I), "SummerFest Event"),
    (re.compile(r"st\.?\s*patrick|leprechaun", re.I), "St. Patrick's Week"),
    (re.compile(r"anniversary", re.I), "Growtopia Anniversary"),
    (re.compile(r"lunar\s+new\s+year|chinese\s+new\s+year", re.I), "Lunar New Year"),
    (re.compile(r"cinco\s+de\s+mayo", re.I), "Cinco de Mayo"),
    (re.compile(r"pineapple\s+party|super\s+pineapple", re.I), "Super Pineapple Party"),
    (re.compile(r"paw\s+day|player\s+appreciation", re.I), "PAW (Player Appreciation Week)"),
    (re.compile(r"carnival|ringmaster", re.I), "Carnival"),
    (re.compile(r"clash\s+event|guild\s+clash", re.I), "Guild Clash"),
    (re.compile(r"auction", re.I), "Auction System"),
    (re.compile(r"surgery|surg-e|malpractice", re.I), "Surgery"),
    (re.compile(r"fishing|bait|angler", re.I), "Fishing"),
    (re.compile(r"geiger", re.I), "Geiger Counter"),
    (re.compile(r"bountiful", re.I), "Bountiful / Farming"),
    (re.compile(r"startopia|star\s+captain", re.I), "Startopia"),
    (re.compile(r"locke\b|traveling\s+salesman", re.I), "Locke the Traveling Salesman"),
    (re.compile(r"store|iap|bundle|pack|gems\b", re.I), "In-Game Store / Pack"),
    (re.compile(r"quest|calendar|daily", re.I), "Quest / Event Calendar"),
    (re.compile(r"fashion\s+show", re.I), "Fashion Show"),
]

RE_TRADE_LOCK = re.compile(
    r"untradeable\s+until\s+(?:(?P<m1>[A-Za-z]+)\s+(?P<d1>\d{1,2})|(?P<d2>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m2>[A-Za-z]+))(?:st|nd|rd|th)?,?\s+(?P<y>\d{4})",
    re.I,
)
RE_EXPLICIT_PRICE = re.compile(
    r"(\$\s?\d+(?:\.\d{2})?(?:\s*USD)?|\b\d{1,3}(?:,\d{3})+\s*(?:gems?|world\s+locks?|diamond\s+locks?|growtokens?|vouchers?)\b|\b\d+\s*(?:growtokens?|vouchers?|mega\s+vouchers?|diamond\s+locks?|world\s+locks?)\b)",
    re.I,
)
RE_MONTH_YEAR = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(20\d{2})\b",
    re.I,
)
RE_GT_COLOR = re.compile(r"`[0-9a-zA-Z!@#$^&`]")

MONTH_NUM: dict[str, int] = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# Standard Ubisoft Growtopia refund-fraud trade-lock duration (~4 months / 120 days)
TRADE_LOCK_DAYS = 120

HIGH_PRIORITY_GAMEDATA_PATHS = (
    "FeatureEnableFlags.yaml",
    "GameplayFeaturesConfig.yaml",
    "AuctionSystemConfig.yaml",
    "DungeonLeaderboardRewards.yaml",
    "iapFallbacks.json",
    "Localization.xml",
    "file.db",
    "SpecialAbilitiesAndBuffs.xml",
    "BattlePets.xml",
    "WeatherTypes.yaml",
)


def strip_gt_colors(text: str) -> str:
    return RE_GT_COLOR.sub("", text or "").strip()


def _normalize_item_enum(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name.upper()).strip("_")
    return f"ITEM_ID_{slug}"


def _parse_trade_lock(text: str) -> tuple[str, int, int] | None:
    """Return `(MonthName, day, year)` if a refund-fraud trade-lock date is found."""
    m = RE_TRADE_LOCK.search(text or "")
    if not m:
        return None
    month = (m.group("m1") or m.group("m2") or "").strip()
    day = int(m.group("d1") or m.group("d2") or 0)
    year = int(m.group("y") or 0)
    if month.lower() not in MONTH_NUM or not day or not year:
        return None
    return month.capitalize(), day, year


def _iap_sku_price(gamedata: dict[str, Any] | None, sku_id: str, fallback: str) -> str:
    """Look up live USD price for an IAP SKU from `interface/iapFallbacks.json` (numeric `$X.XX`)."""
    for pack in (gamedata or {}).get("iap_packs") or []:
        if str(pack.get("id") or "").lower() == sku_id.lower():
            price = str(pack.get("price") or "").strip()
            if price:
                return f"${price}"
    return fallback


def infer_price(
    item: dict[str, Any],
    methods: list[str],
    gamedata: dict[str, Any] | None = None,
    has_trade_lock: bool = False,
) -> dict[str, str]:
    """Estimate or resolve exact store/IAP/currency price from iapFallbacks.json, lore & store rules."""
    name = item.get("name") or ""
    info_clean = strip_gt_colors(item.get("info") or "")
    combined = f"{name}\n{info_clean}"
    low = combined.lower()
    methods_set = set(methods)
    tier = str(item.get("tier") or "")

    # 1. Explicit price written directly in item lore
    m_exp = RE_EXPLICIT_PRICE.search(info_clean)
    if m_exp:
        return {
            "price": f"{m_exp.group(1).strip()} (from item lore)",
            "source": "exact_lore",
        }

    # 1b. Sponsored / Epic Quest items (e.g. iCZE's Cryvern, Slayer7's Nevermore)
    if "Sponsored / Epic Quest Item" in methods_set:
        return {
            "price": "Epic Quest Reward / Store Promo (Sponsored · exact price server-side)",
            "source": "server_side",
        }

    # 2. Exact IAP SKU prices from interface/iapFallbacks.json
    if "Royal Grow Pass" in methods_set:
        p = _iap_sku_price(gamedata, "rt_grope_battlepass_bundle01", "$9.99")
        return {"price": f"{p} USD (Royal Grow Pass IAP)", "source": "exact_iap"}

    if "Subscriber Item" in methods_set:
        p_mo = _iap_sku_price(gamedata, "rt_grope_subs_bundle01", "$5.99")
        p_yr = _iap_sku_price(gamedata, "rt_grope_subs_bundle02", "$49.99")
        if "annual" in low or "yearly" in low:
            return {"price": f"{p_yr}/yr USD (Annual Subscription IAP)", "source": "exact_iap"}
        if "monthly" in low:
            return {"price": f"{p_mo}/mo USD (Monthly Subscription IAP)", "source": "exact_iap"}
        return {"price": f"{p_mo}/mo or {p_yr}/yr USD (Subscription IAP)", "source": "exact_iap"}

    if re.search(r"event\s*pass", low):
        p = _iap_sku_price(gamedata, "rt_grope_eventpass_bundle01", "$14.99")
        return {"price": f"{p} USD (Event Pass IAP)", "source": "exact_iap"}

    if "Grow Pass" in methods_set:
        p = _iap_sku_price(gamedata, "rt_grope_battlepass_bundle01", "$9.99")
        return {"price": f"Free track / {p} USD (Royal Grow Pass)", "source": "exact_iap"}

    # 3. Immortal Tier (Tier 6 direct cash IAP collection)
    if tier == "6":
        return {
            "price": "$29.99 – $99.99 USD (Immortal Cash IAP · exact bundle price is server-side)",
            "source": "estimated_iap",
        }

    # 4. Fixed / standard in-game store currencies
    if "Item of the Month (IOTM)" in methods_set:
        return {"price": "200,000 Gems (In-Game Store IOTM)", "source": "standard_store"}

    if "Growtoken Store" in methods_set:
        return {"price": "50 – 100 Growtokens (Growtoken Store)", "source": "standard_store"}

    if "Voucher Dayz" in methods_set:
        return {"price": "Mega / Event Vouchers (Voucher Dayz · count is server-side)", "source": "standard_store"}

    if "Night Market" in methods_set:
        return {"price": "Gems / Vouchers (Night Market · rotating server-side price)", "source": "server_side"}

    if "Locke the Traveling Salesman" in methods_set:
        return {"price": "World Locks / Diamond Locks (Locke's Store · server-side)", "source": "server_side"}

    # 5. Refund-fraud trade-locked Paid Store / IAP Bundles (SKU range from iapFallbacks.json)
    if has_trade_lock or "Paid Store / Pass / IAP Bundle" in methods_set:
        is_wing = "wing" in name.lower()
        is_cape = "cape" in name.lower() or "cloak" in name.lower()
        is_holiday = any(
            k in low for k in ("winterfest", "christmas", "halloween", "valentine", "summerfest", "holiday")
        ) or ("HOLIDAY" in set(item.get("flag_names") or []))
        if is_wing:
            p_w = _iap_sku_price(gamedata, "rt_grope_wing_bundle02", "$9.99")
            p_hi = _iap_sku_price(gamedata, "rt_grope_event_bundle01", "$29.99")
            return {
                "price": f"~{p_w} – {p_hi} USD (Wing/Cosmetic IAP · exact price server-side)",
                "source": "estimated_iap",
            }
        if is_cape:
            p_c = _iap_sku_price(gamedata, "rt_grope_cape_bundle01", "$9.99")
            p_hi = _iap_sku_price(gamedata, "rt_grope_event_bundle01", "$29.99")
            return {
                "price": f"~{p_c} – {p_hi} USD (Cape/Cosmetic IAP · exact price server-side)",
                "source": "estimated_iap",
            }
        if is_holiday:
            p_hol = _iap_sku_price(gamedata, "rt_grope_gem_xmas17_bundle", "$14.99")
            p_hi = _iap_sku_price(gamedata, "rt_grope_event_bundle01", "$29.99")
            return {
                "price": f"~{p_hol} – {p_hi} USD (Event/Holiday IAP Pack · exact price server-side)",
                "source": "estimated_iap",
            }
        p_lo = _iap_sku_price(gamedata, "rt_grope_cosmetic_bundle01", "$9.99")
        p_hi = _iap_sku_price(gamedata, "rt_grope_generic_bundle16", "$49.99")
        return {
            "price": f"~{p_lo} – {p_hi} USD (Paid IAP Bundle · exact price server-side)",
            "source": "estimated_iap",
        }

    # 6. Generic In-Game Store / Pack
    if "In-Game Store / Pack" in methods_set:
        return {
            "price": "Gems / IAP (In-Game Store · exact price server-side)",
            "source": "server_side",
        }

    # 7. Spliceable or free in-game gameplay/event reward
    if any(m.startswith("Splice ") for m in methods) or (int(item.get("recipe_0") or 0) and int(item.get("recipe_1") or 0)):
        return {"price": "Free (Spliceable)", "source": "free_gameplay"}

    gameplay_keywords = (
        "Dungeon Leaderboard",
        "Winterfest Event",
        "HarvestFest Event",
        "Halloween Event",
        "SummerFest Event",
        "Seasonal Holiday Event",
        "Quest / Event Calendar",
        "Surgery",
        "Fishing",
        "Geiger Counter",
        "Bountiful / Farming",
        "Startopia",
        "Carnival",
        "Guild Clash",
        "Fashion Show",
        "Anniversary",
        "PAW",
        "Valentine",
        "St. Patrick",
        "Lunar New Year",
        "Cinco de Mayo",
        "Pineapple",
    )
    if any(any(k in m for k in gameplay_keywords) for m in methods):
        return {"price": "Free (In-Game Event / Gameplay Reward)", "source": "free_gameplay"}

    return {"price": "Not listed in client files (server-side / trade market)", "source": "unknown"}


def infer_how_to_obtain(
    item: dict[str, Any],
    db: Database,
    gamedata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deduce how to obtain an item and its store/IAP price from recipes, lore, YAML, iapFallbacks & flags."""
    methods: list[str] = []
    notes: list[str] = []

    # 1. Splice recipe (v23 stores splice recipes on the paired Seed item `id + 1`!)
    r0 = int(item.get("recipe_0") or 0)
    r1 = int(item.get("recipe_1") or 0)
    if not (r0 and r1) and not item.get("is_seed") and int(item.get("id") or 0) >= 0:
        seed_it = db.get_item(int(item["id"]) + 1)
        if seed_it and seed_it.get("is_seed"):
            r0 = int(seed_it.get("recipe_0") or 0)
            r1 = int(seed_it.get("recipe_1") or 0)
    if r0 and r1:
        i0 = db.get_item(r0)
        i1 = db.get_item(r1)
        n0 = i0["name"] if i0 else f"#{r0}"
        n1 = i1["name"] if i1 else f"#{r1}"
        methods.append(f"Splice **{n0}** + **{n1}**")

    name = item.get("name") or ""
    info_clean = strip_gt_colors(item.get("info") or "")
    combined = f"{name}\n{info_clean}"

    # 2. Trade-lock / refund-fraud notice (strong signal of IAP / Store / Pass item!)
    tl = _parse_trade_lock(info_clean)
    if tl:
        methods.append("Paid Store / Pass / IAP Bundle")
        notes.append(f"Untradeable until {tl[0]} {tl[1]}, {tl[2]}")

    # 3. Pattern scan over item name + description
    for pat, label in OBTAIN_PATTERNS:
        if pat.search(combined) and label not in methods:
            methods.append(label)

    # 4. Cross-reference GameData configs (DungeonLeaderboardRewards.yaml, SeedDiary.yaml, Localization.xml)
    if gamedata:
        enum_id = _normalize_item_enum(name)
        configs = gamedata.get("configs") or {}

        dung_cfg = (configs.get("DungeonLeaderboardRewards.yaml") or {}).get("data") or {}
        for reward in dung_cfg.get("Rewards") or []:
            rname = reward.get("Name", "Dungeon")
            for cond in reward.get("ConditionalItems") or []:
                for rew_it in cond.get("Items") or []:
                    if rew_it.get("ItemID") == enum_id:
                        c = cond.get("Condition") or {}
                        ctype = c.get("Type", "Rank")
                        tag = f"Dungeon Leaderboard ({rname} {ctype} {c.get('Min')}–{c.get('Max')})"
                        if tag not in methods:
                            methods.append(tag)

        # Check Localization.xml for event announcements referencing this item name
        if len(name) >= 5 and not item.get("is_null_placeholder"):
            low_name = name.lower()
            for loc_key, loc_val in (gamedata.get("localization") or {}).items():
                if low_name in str(loc_val).lower():
                    notes.append(f"Mentioned in Localization `{loc_key}`")
                    break

    # 5. Tier / Rarity / Flag clues
    tier = str(item.get("tier") or "")
    flags = set(item.get("flag_names") or [])
    rarity = int(item.get("rarity") or 0)

    if tier == "6" and "Immortal Tier (Special / IAP / High-End Drop)" not in methods:
        methods.append("Immortal Tier (Special / IAP / High-End Drop)")
    if "HOLIDAY" in flags and not any("Event" in m or "Winterfest" in m or "Halloween" in m for m in methods):
        methods.append("Seasonal Holiday Event")
    if "MOD_FLAG" in flags:
        methods.append("Moderator / Staff Only")
    if not methods:
        if rarity == 999:
            methods.append("Special / Event / Store / Unspliceable (Rarity 999)")
        elif "SEEDLESS" in flags:
            methods.append("Non-farmable / Special Drop (Seedless)")
        elif "UNTRADEABLE" in flags:
            methods.append("Untradeable Reward / Store / Quest")
        else:
            methods.append("Unknown yet (not spliceable in items.dat)")

    price_info = infer_price(item, methods, gamedata, has_trade_lock=bool(tl))

    return {
        "methods": methods[:4],
        "notes": notes[:3],
        "summary": " · ".join(methods[:3]),
        "price": price_info["price"],
        "price_source": price_info["source"],
    }


def infer_release_status(
    item: dict[str, Any] | None,
    was_previously_leaked: bool = False,
    is_recent_diff: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Classify an item or leak as LEAK_ONLY, PLACEHOLDER, PROJECTED (with estimated date), or RELEASED."""
    ref_today = today or datetime.now(timezone.utc).date()

    if item is None:
        return {
            "code": "LEAK_ONLY",
            "label": "LEAK ONLY (Pre-Release)",
            "projected": "TBA — not in items.dat yet",
            "basis": "Detected on CDN / client assets before items.dat entry",
        }

    name = item.get("name") or ""
    if item.get("is_null_placeholder") or name.lower().startswith("null_item"):
        return {
            "code": "PLACEHOLDER",
            "label": "RESERVED PLACEHOLDER",
            "projected": "Upcoming — waiting to be un-nulled",
            "basis": "Reserved null_item slot in items.dat",
        }

    info_clean = strip_gt_colors(item.get("info") or "")
    combined = f"{name}\n{info_clean}"
    flags = set(item.get("flag_names") or [])

    # 1. Trade-lock date math (Ubisoft uses ~120-day / 4-month refund-fraud trade-locks)
    tl = _parse_trade_lock(info_clean)
    if tl:
        m_num = MONTH_NUM.get(tl[0].lower())
        if m_num:
            try:
                lock_dt = date(tl[2], m_num, tl[1])
                est_rel = lock_dt - timedelta(days=TRADE_LOCK_DAYS)
                if est_rel > ref_today + timedelta(days=3):
                    return {
                        "code": "PROJECTED",
                        "label": "PROJECTED / PRE-LOADED",
                        "projected": f"~{est_rel.strftime('%b %d, %Y')} (tradeable {lock_dt.strftime('%b %d, %Y')})",
                        "basis": "120-day trade-lock projection",
                    }
                return {
                    "code": "RELEASED",
                    "label": "RELEASED / LIVE" + (" (was leaked)" if was_previously_leaked else ""),
                    "projected": f"Live (~{est_rel.strftime('%b %Y')}; tradeable {lock_dt.strftime('%b %d, %Y')})",
                    "basis": "Trade-lock window already active",
                }
            except ValueError:
                pass

    # 2. Explicit Month + Year mentioned in name/lore (e.g. "Royal Grow Pass of January 2027")
    my = RE_MONTH_YEAR.search(combined)
    if my:
        m_name = my.group(1).capitalize()
        m_num = MONTH_NUM[my.group(1).lower()]
        yr = int(my.group(2))
        if (yr, m_num) > (ref_today.year, ref_today.month):
            return {
                "code": "PROJECTED",
                "label": "PROJECTED / PRE-LOADED",
                "projected": f"{m_name} {yr}",
                "basis": "Explicit future month/year in item text",
            }
        return {
            "code": "RELEASED",
            "label": "RELEASED / LIVE" + (" (was leaked)" if was_previously_leaked else ""),
            "projected": f"Live ({m_name} {yr})",
            "basis": "Release month reached",
        }

    # 3. BETA flag on a newly added/un-nulled item without an active release date
    if "BETA" in flags and is_recent_diff:
        return {
            "code": "PROJECTED",
            "label": "PRE-LOADED (BETA FLAG)",
            "projected": "Upcoming — flagged BETA in items.dat",
            "basis": "BETA flag set on newly added item",
        }

    # 4. Standard live item in items.dat
    return {
        "code": "RELEASED",
        "label": "RELEASED / LIVE" + (" (was leaked)" if was_previously_leaked else ""),
        "projected": "Live in-game now",
        "basis": "Active entry in live items.dat",
    }


def score_item_change(
    diff_row: dict[str, Any],
    item: dict[str, Any] | None,
    was_previously_leaked_sprite: bool = False,
) -> dict[str, Any]:
    """Compute importance score (0-100) and priority tier (`P0`, `P1`, `P2`, `LOW`) for an item diff."""
    ctype = diff_row.get("change_type", "")
    name = (item or {}).get("name") or diff_row.get("item_name") or ""

    # Skip seeds & raw null_item placeholder additions from high-priority pings
    is_seed = bool((item or {}).get("is_seed")) or name.endswith(" Seed")
    is_null = bool((item or {}).get("is_null_placeholder")) or name.lower().startswith("null_item")
    if is_seed or is_null:
        return {"score": 5, "priority": "LOW", "reasons": ["seed/placeholder"]}

    score = 0
    reasons: list[str] = []

    if ctype == "UN_NULLED":
        score += 35
        reasons.append("un-nulled placeholder")
    elif ctype == "ADDED":
        score += 25
        reasons.append("new item")
    elif ctype == "RENAMED":
        score += 20
        reasons.append("renamed")
    elif ctype == "MODIFIED":
        score += 10

    if was_previously_leaked_sprite:
        score += 35
        reasons.append("previously leaked sprite now released")

    if item:
        tier = str(item.get("tier") or "")
        rarity = int(item.get("rarity") or 0)
        flags = set(item.get("flag_names") or [])

        if tier == "6":
            score += 40
            reasons.append("IMMORTAL tier")
        elif tier:
            score += 20
            reasons.append(f"tier {tier}")

        if item.get("renderer_file"):
            score += 25
            reasons.append("custom XML renderer")

        if item.get("hit_fx_name"):
            score += 25
            reasons.append(f"hit FX ({item['hit_fx_name']})")

        if rarity == 999:
            score += 20
            reasons.append("R999 special")
        elif rarity >= 100:
            score += 10
            reasons.append(f"R{rarity}")

        if item.get("action_type") == 20:  # Wearable / cosmetic
            score += 12
            reasons.append(item.get("clothing_name") or "wearable")

        if "HOLIDAY" in flags:
            score += 10
            reasons.append("holiday")
        if "MOD_FLAG" in flags:
            score += 20
            reasons.append("mod item")

    score = min(100, score)
    if score >= 55:
        priority = "P0"
    elif score >= 35:
        priority = "P1"
    elif score >= 20:
        priority = "P2"
    else:
        priority = "LOW"

    return {"score": score, "priority": priority, "reasons": reasons}


def score_event(ev: dict[str, Any]) -> dict[str, Any]:
    """Score a unified `events` row to decide whether it deserves a priority user ping."""
    sev = ev.get("severity", "INFO")
    cat = ev.get("category", "")
    title = ev.get("title", "")
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else json.loads(ev.get("payload_json") or "{}")

    if "`meta` Token Rotated" in title or cat in ("WOTD", "TRIBUTE"):
        return {"priority": "LOW", "should_ping": False, "reason": "routine"}

    if cat == "PRE_RELEASE_ITEM":
        # Handled with cropped 4x PNG sprite attachments in post_sprites to avoid double-pinging
        return {"priority": "P0", "should_ping": False, "reason": "handled via sprite batch priority ping"}

    if cat == "PRE_RELEASE_SHEET":
        return {"priority": "P0", "should_ping": True, "reason": "brand-new sprite/store sheet on CDN"}

    if cat == "AUDIO_LEAK":
        return {"priority": "P1", "should_ping": True, "reason": "new leaked sound effects in client audio/"}

    if cat == "TRADE_UNLOCK":
        return {"priority": "P1", "should_ping": True, "reason": "high-tier item trade-lock unlock alert"}

    if cat == "CDN_BUCKET" and sev == "LEAK":
        return {"priority": "P0", "should_ping": True, "reason": "unannounced staging CDN bucket"}

    if cat == "SERVER" and sev == "CRITICAL":
        return {"priority": "P0", "should_ping": True, "reason": "maintenance alert"}

    if cat in ("STORE_RELEASE", "CLIENT_UPDATE") and sev == "CRITICAL":
        return {"priority": "P0", "should_ping": True, "reason": "new client release"}

    if cat == "BINARY":
        # Only ping on real code diffs or new RmlUi models (not noisy identical checks)
        if payload.get("diff_text") or payload.get("models"):
            return {"priority": "P1", "should_ping": True, "reason": "client code / RmlUi feature diff"}
        return {"priority": "P2", "should_ping": False, "reason": "binary hash update"}

    if cat == "BETA_SERVER":
        return {"priority": "P1", "should_ping": True, "reason": "beta server routing change"}

    return {"priority": "P2", "should_ping": False, "reason": "standard update"}


def score_gamedata_diff(row: dict[str, Any]) -> dict[str, Any]:
    """Score a `gamedata_diffs` row to surface genuinely important feature/item/IAP leaks."""
    path = row.get("asset_path", "")
    cat = row.get("category", "")
    ctype = row.get("change_type", "")
    fname = Path(path).name

    # Brand-new custom XML renderer (ItemRenderers / NPCRenderers / WeatherRenderers / WorldRenderers)
    if ctype == "ADDED" and "Renderers" in path and fname.endswith(".xml"):
        return {"priority": "P0", "should_ping": True, "reason": f"new {cat} leak ({Path(fname).stem})"}

    # Brand-new RmlUi screen (new game feature UI!)
    if ctype == "ADDED" and fname.endswith(".rml"):
        return {"priority": "P1", "should_ping": True, "reason": f"new RmlUi feature screen ({fname})"}

    # High-value config / IAP / Localization / Buffs / BattlePets changes
    if fname in HIGH_PRIORITY_GAMEDATA_PATHS:
        return {"priority": "P1", "should_ping": True, "reason": f"key GameData change ({fname})"}

    return {"priority": "P2", "should_ping": False, "reason": "routine gamedata edit"}


def find_previously_leaked_coords(db: Database) -> set[tuple[str, int, int]]:
    """Return `(sheet_basename_lower, tx, ty)` for all cells previously flagged as UNRELEASED_PRE_RELEASE."""
    rows = db.list_sprite_diffs(classification="UNRELEASED_PRE_RELEASE", limit=1000)
    return {(Path(r["sheet_name"]).name.lower(), int(r["tx"]), int(r["ty"])) for r in rows}


def sort_item_release_batch(
    diff_rows: list[dict[str, Any]],
    db: Database,
    gamedata: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Rank a batch of `item_diffs` by importance and enrich each with how-to-obtain & leak-match info."""
    leaked_coords = find_previously_leaked_coords(db)
    ranked: list[dict[str, Any]] = []

    for r in diff_rows:
        item = db.get_item(int(r["item_id"]))
        was_leaked = False
        if item and item.get("texture"):
            key = (Path(item["texture"]).name.lower(), int(item.get("texture_x") or 0), int(item.get("texture_y") or 0))
            was_leaked = key in leaked_coords

        scored = score_item_change(r, item, was_previously_leaked_sprite=was_leaked)
        if scored["priority"] not in ("P0", "P1"):
            continue

        obtain = (
            infer_how_to_obtain(item, db, gamedata)
            if item
            else {"methods": [], "notes": [], "summary": "Unknown", "price": "Unknown", "price_source": "unknown"}
        )
        release_status = infer_release_status(
            item,
            was_previously_leaked=was_leaked,
            is_recent_diff=True,
        )
        ranked.append({
            "diff_id": r["id"],
            "item_id": int(r["item_id"]),
            "name": (item or {}).get("name") or r.get("item_name", ""),
            "old_name": r.get("old_name", ""),
            "change_type": r["change_type"],
            "score": scored["score"],
            "priority": scored["priority"],
            "reasons": scored["reasons"],
            "was_previously_leaked": was_leaked,
            "release_status": release_status,
            "obtain": obtain,
            "item": item,
        })

    ranked.sort(key=lambda x: (-x["score"], -x["item_id"]))
    return ranked
