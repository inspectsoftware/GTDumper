"""Pre-Release Akamai CDN Bucket Hunter, N+1 Sprite Sheet Prober & Live Asset Differ.

Exploits Ubisoft's real Growtopia CDN pattern (`https://ubistatic-a.akamaihd.net/0098/<BUCKET_ID>/`)
where `<BUCKET_ID>` is a hand-typed upload date plus one digit (e.g. `0171220264`, `181220260`, `1712020261`).

Capabilities:
1. Proactively hunts upcoming / staging / unannounced CDN buckets BEFORE `growtopiagame.com` switches.
2. Probes high-churn sprite sheets + N+1 pages (e.g. `tiles_page19.rttex`, `player_cosmetics5.rttex`).
3. Downloads modified `.rttex` sheets, runs 32x32 pixel-level diffing against local baseline/previous
   snapshots, cross-references `items.dat`, and flags **UNRELEASED_PRE_RELEASE** items with 4x PNGs!
4. Probes & semantically diffs live CDN `GameData/` configs, `Localization.xml`, `BattlePets.xml`,
   `SpecialAbilitiesAndBuffs.xml`, `ItemRenderers/*.xml`, and `interface/iapFallbacks.json`!
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import aiohttp

from ..config import Config
from ..db import Database
from ..parsers.gamedata import (
    diff_chat_filter_dbs,
    diff_text_unified,
    diff_yaml_objects,
    parse_localization_xml,
    parse_yaml_config,
)
from ..parsers.items_dat import ItemsDatBundle
from ..parsers.sprite_diff import diff_rttex_sheets
from .client_extractor import latest_extracted_baseline

log = logging.getLogger("gtdumper.cdn")

AKAMAI_BASE = "https://ubistatic-a.akamaihd.net/0098"

# High-value anchor files checked to confirm a bucket exists
BUCKET_ANCHORS = [
    "cache/GameData/Configs/FeatureEnableFlags.yaml",
    "cache/game/tiles_page18.rttex",
    "GrowtopiaInstaller.exe",
]

# High-churn sprite sheet families (including N+1 proactive sheet discovery!)
SPRITE_SERIES: list[tuple[str, int, int]] = [
    ("cache/game/tiles_page{n}.rttex", 15, 22),
    ("cache/game/player_cosmetics{n}.rttex", 3, 7),
    ("cache/game/player_cosmetics{n}_icon.rttex", 3, 7),
    ("cache/game/player_feet{n}.rttex", 14, 19),
    ("cache/game/player_feet{n}_icon.rttex", 14, 19),
    ("cache/game/player_hair{n}.rttex", 14, 19),
    ("cache/game/player_handitem{n}.rttex", 15, 21),
    ("cache/game/player_longhanditem{n}.rttex", 3, 7),
    ("cache/game/player_hat{n}.rttex", 15, 21),
    ("cache/game/player_mask{n}.rttex", 12, 18),
    ("cache/game/player_neck{n}.rttex", 12, 18),
    ("cache/game/player_pants{n}.rttex", 12, 18),
    ("cache/game/player_shirt{n}.rttex", 14, 20),
    ("cache/game/player_wings{n}.rttex", 14, 20),
    ("cache/game/player_chestitem{n}.rttex", 3, 7),
    ("cache/game/particles{n}.rttex", 10, 15),
    ("cache/game/particles_large{n}.rttex", 17, 22),
    # Store IAP pack buttons & shop buy banners (leaks upcoming bundles/passes/Immortal sales!)
    ("cache/interface/large/store_buttons/store_buttons{n}.rttex", 38, 52),
    ("cache/interface/large/gui_shop_buybanner{n}.rttex", 3, 10),
]

# High-value GameData & interface files watched directly on CDN
GAMEDATA_WATCHLIST: list[str] = [
    "cache/GameData/Configs/FeatureEnableFlags.yaml",
    "cache/GameData/Configs/GameplayFeaturesConfig.yaml",
    "cache/GameData/Configs/AuctionSystemConfig.yaml",
    "cache/GameData/Configs/DungeonLeaderboardRewards.yaml",
    "cache/GameData/Configs/Hints.yaml",
    "cache/GameData/Configs/Notifications.yaml",
    "cache/GameData/Configs/QuestlineRefresher.yaml",
    "cache/GameData/Configs/SeedDiary.yaml",
    "cache/GameData/Configs/WeatherTypes.yaml",
    "cache/GameData/Localization/Localization.xml",
    "cache/GameData/Localization/file.db",
    "cache/GameData/SpecialAbilitiesAndBuffs/SpecialAbilitiesAndBuffs.xml",
    "cache/GameData/BattlePets/BattlePets.xml",
    "cache/interface/iapFallbacks.json",
    "cache/interface/currencies.json",
]


def bucket_ids_for_day(day: date) -> list[str]:
    spellings = (
        f"0{day:%d%m%Y}",
        f"{day:%d%m%Y}",
        f"{day:%d%m}0{day:%Y}",
        f"0{day:%d}{day.month}{day:%Y}",
        f"0{day:%Y%m%d}",
    )
    return [f"{spelling}{channel}" for spelling in dict.fromkeys(spellings) for channel in range(10)]


def _day_of_live_bucket(live_bucket: str) -> date | None:
    try:
        return datetime.strptime(live_bucket[:9], "0%d%m%Y").date()
    except ValueError:
        return None


def generate_candidate_bucket_ids(
    live_bucket: str = "",
    days_back: int = 3,
    days_forward: int = 2,
    extra_ids: list[str] | None = None,
) -> list[str]:
    """Generate candidate Akamai bucket IDs around today & live bucket."""
    candidates: list[str] = []
    seen: set[str] = set()

    def add(bid: str) -> None:
        if bid and bid not in seen:
            seen.add(bid)
            candidates.append(bid)

    if live_bucket:
        add(live_bucket)
        live_day = _day_of_live_bucket(live_bucket)
        for bid in bucket_ids_for_day(live_day) if live_day else ():
            add(bid)

    today = datetime.now(timezone.utc).date()
    for delta in range(days_forward, -days_back - 1, -1):
        for bid in bucket_ids_for_day(today + timedelta(days=delta)):
            add(bid)

    for bid in extra_ids or []:
        add(bid.strip())

    return candidates


async def _head_asset(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    bucket_id: str,
    asset_path: str,
    user_agent: str,
) -> dict[str, Any]:
    url = f"{AKAMAI_BASE}/{bucket_id}/{asset_path}"
    async with sem:
        try:
            async with session.head(url, headers={"User-Agent": user_agent}) as resp:
                return {
                    "bucket_id": bucket_id,
                    "asset_path": asset_path,
                    "url": url,
                    "status": resp.status,
                    "content_length": int(resp.headers.get("Content-Length") or 0),
                    "last_modified": resp.headers.get("Last-Modified", ""),
                    "etag": resp.headers.get("ETag", "").strip('"'),
                }
        except Exception as exc:
            return {
                "bucket_id": bucket_id,
                "asset_path": asset_path,
                "url": url,
                "status": 0,
                "content_length": 0,
                "last_modified": "",
                "etag": "",
                "error": str(exc),
            }


async def _download_asset(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    bucket_id: str,
    asset_path: str,
    user_agent: str,
) -> bytes | None:
    url = f"{AKAMAI_BASE}/{bucket_id}/{asset_path}"
    async with sem:
        try:
            async with session.get(url, headers={"User-Agent": user_agent}) as resp:
                if resp.status == 200:
                    return await resp.read()
        except Exception:
            return None
    return None


def _effective_gt_dir(config: Config) -> Path | None:
    if config.gt_dir and config.gt_dir.exists():
        return config.gt_dir
    return latest_extracted_baseline(config)


def _find_local_baseline(config: Config, asset_path: str) -> Path | None:
    """Resolve the matching baseline file inside local Growtopia install or extracted CDN baseline."""
    gt = _effective_gt_dir(config)
    if not gt:
        return None
    # asset_path is like `cache/game/tiles_page18.rttex` or `cache/GameData/...`
    rel = asset_path[6:] if asset_path.startswith("cache/") else asset_path
    for cand in (gt / "cache" / rel, gt / rel):
        if cand.exists() and cand.is_file():
            return cand
    return None


def _collect_local_high_sheet_paths(config: Config, items_bundle: ItemsDatBundle | None) -> list[str]:
    """Build exact probe list combining series probes, local/extracted cache/game files, and latest textures in items.dat."""
    paths: set[str] = set()
    for tpl, start, end in SPRITE_SERIES:
        for n in range(start, end + 1):
            paths.add(tpl.format(n=n))

    gt = _effective_gt_dir(config)
    # Always include everything currently in local cache/game (recently updated sheets!)
    if gt:
        cg = gt / "cache" / "game"
        if cg.exists():
            for p in cg.glob("*.rttex"):
                paths.add(f"cache/game/{p.name}")
            if (cg / "pets").exists():
                for p in (cg / "pets").glob("*.rttex"):
                    paths.add(f"cache/game/pets/{p.name}")
        # Include store buttons & buy banners from cache/interface/large
        for sub_rel in ("interface/large/store_buttons", "interface/large"):
            for base_sub in (gt / "cache" / sub_rel, gt / sub_rel):
                if base_sub.exists():
                    for p in base_sub.glob("*.rttex"):
                        if "store_buttons" in p.name.lower() or "buybanner" in p.name.lower():
                            paths.add(f"cache/{sub_rel}/{p.name}")
        # Also include top-numbered local game sheets + N+1
        gdir = gt / "game"
        if gdir.exists():
            for p in gdir.glob("tiles_page*.rttex"):
                paths.add(f"cache/game/{p.name}")

    # Include top textures from the newest 400 items in items.dat
    if items_bundle:
        for it in items_bundle.items[-400:]:
            if it.texture and it.texture.endswith(".rttex"):
                tname = Path(it.texture).name
                paths.add(f"cache/game/{tname}")

    return sorted(paths)


async def hunt_cdn_buckets(
    config: Config,
    db: Database,
    live_bucket: str = "",
    days_back: int = 2,
    days_forward: int = 1,
    extra_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Scan candidate Akamai `0098/<ID>` buckets and classify live vs staging/unannounced builds."""
    candidates = generate_candidate_bucket_ids(
        live_bucket=live_bucket,
        days_back=days_back,
        days_forward=days_forward,
        extra_ids=extra_ids,
    )
    sem = asyncio.Semaphore(config.cdn_concurrency)
    timeout = aiohttp.ClientTimeout(total=10)
    discovered: list[dict[str, Any]] = []
    new_buckets: list[dict[str, Any]] = []

    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Phase 1: fast parallel HEAD probe on primary anchor across all candidates
        anchor = BUCKET_ANCHORS[0]
        tasks = [_head_asset(session, sem, bid, anchor, config.user_agent) for bid in candidates]
        results = await asyncio.gather(*tasks)

        hits = [r for r in results if r["status"] == 200]
        # Phase 2: enrich each discovered bucket with installer + tiles_page18 metadata
        for hit in hits:
            bid = hit["bucket_id"]
            inst_res = await _head_asset(session, sem, bid, "GrowtopiaInstaller.exe", config.user_agent)
            is_live = bid == live_bucket
            if is_live:
                status = "LIVE_INSTALLER"
            else:
                status = "UNANNOUNCED_STAGING"

            is_new = db.upsert_cdn_bucket(
                bucket_id=bid,
                base_url=f"{AKAMAI_BASE}/{bid}/",
                status=status,
                is_live_installer=is_live,
                installer_size=inst_res.get("content_length", 0),
                installer_last_modified=inst_res.get("last_modified", ""),
                anchor_last_modified=hit.get("last_modified", ""),
                meta={"anchor": anchor, "installer_status": inst_res.get("status", 0)},
            )
            info = {
                "bucket_id": bid,
                "base_url": f"{AKAMAI_BASE}/{bid}/",
                "status": status,
                "is_live_installer": is_live,
                "anchor_last_modified": hit.get("last_modified", ""),
                "installer_size": inst_res.get("content_length", 0),
                "installer_last_modified": inst_res.get("last_modified", ""),
                "newly_discovered": is_new,
            }
            discovered.append(info)
            if is_new:
                new_buckets.append(info)

    return {
        "probed_count": len(candidates),
        "discovered_count": len(discovered),
        "discovered": discovered,
        "new_buckets": new_buckets,
    }


def _is_cached_copy_current(cached_file: Path, last_modified: str, mutation: dict[str, Any]) -> bool:
    """True when the file on disk was downloaded after the CDN last changed it."""
    if not cached_file.exists():
        return False
    prev_modified = (mutation["previous"] or {}).get("last_modified") or ""
    if prev_modified and last_modified and prev_modified != last_modified:
        return False
    try:
        return cached_file.stat().st_mtime >= parsedate_to_datetime(last_modified).timestamp()
    except (TypeError, ValueError):
        return not mutation["changed"]


async def scan_bucket_assets_and_diff(
    config: Config,
    db: Database,
    bucket_id: str,
    items_bundle: ItemsDatBundle | None = None,
    max_downloads: int = 30,
) -> dict[str, Any]:
    """Probe sprite sheets & GameData inside a CDN bucket, download deltas, and detect pre-release items!"""
    sprite_paths = _collect_local_high_sheet_paths(config, items_bundle)
    all_paths = list(dict.fromkeys(GAMEDATA_WATCHLIST + sprite_paths))
    sem = asyncio.Semaphore(config.cdn_concurrency)
    timeout = aiohttp.ClientTimeout(total=config.http_timeout_s)

    new_sprite_diffs: list[dict[str, Any]] = []
    new_gamedata_diffs: list[dict[str, Any]] = []
    new_n_plus_1_sheets: list[dict[str, Any]] = []
    probed_hits: list[dict[str, Any]] = []

    bucket_cache_dir = config.snapshots_dir / "cdn" / bucket_id
    bucket_cache_dir.mkdir(parents=True, exist_ok=True)

    known_paths = db.known_asset_paths()
    has_reference = bool(_effective_gt_dir(config)) or bool(known_paths)
    item_sheets = {Path(it.texture).name for it in items_bundle.items if it.texture} if items_bundle else set()

    async with aiohttp.ClientSession(timeout=timeout) as session:
        head_results = await asyncio.gather(
            *[_head_asset(session, sem, bucket_id, p, config.user_agent) for p in all_paths]
        )

        to_download: list[dict[str, Any]] = []
        for res in head_results:
            if res["status"] != 200:
                continue
            probed_hits.append(res)
            apath = res["asset_path"]
            mut = db.upsert_cdn_asset(
                bucket_id=bucket_id,
                asset_path=apath,
                status_code=200,
                content_length=res["content_length"],
                last_modified=res["last_modified"],
                etag=res["etag"],
            )

            local_base = _find_local_baseline(config, apath)
            cached_file = bucket_cache_dir / apath
            need_dl = False

            if local_base is None:
                if apath.endswith(".rttex") and has_reference and apath not in known_paths and Path(apath).name not in item_sheets:
                    new_n_plus_1_sheets.append(res)
                need_dl = True
            else:
                local_sz = local_base.stat().st_size
                cdn_sz = res["content_length"]
                # Download if size differs from local baseline, or CDN header reports chunked/unknown length for GameData,
                # or asset changed since last check
                if mut["changed"] or (cdn_sz > 0 and cdn_sz != local_sz) or (cdn_sz == 0 and not cached_file.exists()):
                    need_dl = True
                elif not cached_file.exists() and apath in GAMEDATA_WATCHLIST:
                    need_dl = True

            if need_dl and not _is_cached_copy_current(cached_file, res["last_modified"], mut):
                to_download.append(res)

        # Download & diff changed assets (prioritize .rttex sprite sheets & high-value GameData!)
        to_download.sort(key=lambda r: (0 if r["asset_path"].endswith(".rttex") else 1, r["asset_path"]))
        for res in to_download[:max_downloads]:
            apath = res["asset_path"]
            raw = await _download_asset(session, sem, bucket_id, apath, config.user_agent)
            if not raw:
                continue
            sha = hashlib.sha256(raw).hexdigest()
            cached_file = bucket_cache_dir / apath
            prev_bytes = cached_file.read_bytes() if cached_file.exists() else None
            cached_file.parent.mkdir(parents=True, exist_ok=True)
            cached_file.write_bytes(raw)

            db.upsert_cdn_asset(
                bucket_id=bucket_id,
                asset_path=apath,
                status_code=200,
                content_length=len(raw),
                last_modified=res["last_modified"],
                etag=res["etag"],
                sha256=sha,
                local_path=str(cached_file),
            )

            # Determine baseline to diff against (previous cached CDN version if different, else local install baseline)
            local_base = _find_local_baseline(config, apath)
            baseline_bytes: bytes | None = None
            if prev_bytes is not None and hashlib.sha256(prev_bytes).hexdigest() != sha:
                baseline_bytes = prev_bytes
            elif local_base is not None:
                lb = local_base.read_bytes()
                if hashlib.sha256(lb).hexdigest() != sha:
                    baseline_bytes = lb

            if apath.endswith(".rttex") and baseline_bytes is not None:
                try:
                    diff_rep = await asyncio.to_thread(
                        diff_rttex_sheets,
                        sheet_name=Path(apath).name,
                        old_bytes=baseline_bytes,
                        new_bytes=raw,
                        renders_dir=config.renders_dir,
                        items_bundle=items_bundle,
                        save_images=True,
                    )
                    if diff_rep["total_changes"] > 0:
                        inserted = db.record_sprite_diffs(bucket_id, diff_rep)
                        new_sprite_diffs.extend(inserted)
                except Exception:
                    log.exception("sprite diff failed for %s in bucket %s", apath, bucket_id)
            elif apath.lower().endswith("file.db") and baseline_bytes is not None:
                # SQLite Chat Filter word-by-word diff!
                tmp_old = config.snapshots_dir / "cdn" / "_tmp_old_file.db"
                tmp_old.write_bytes(baseline_bytes)
                try:
                    cf_diff = await asyncio.to_thread(diff_chat_filter_dbs, tmp_old, cached_file)
                except Exception:
                    cf_diff = None
                finally:
                    tmp_old.unlink(missing_ok=True)
                if cf_diff and (cf_diff["added_count"] or cf_diff["removed_count"]):
                    cat = "ChatFilter"
                    summary = f"Chat filter updated: +{cf_diff['added_count']} added, -{cf_diff['removed_count']} removed words"
                    gd_id = db.record_gamedata_diff(
                        source=f"cdn:{bucket_id}",
                        category=cat,
                        asset_path=apath,
                        change_type="MODIFIED",
                        summary=summary,
                        semantic=cf_diff,
                        unified_diff=cf_diff["unified_diff"],
                    )
                    if gd_id is not None:
                        new_gamedata_diffs.append({
                            "id": gd_id,
                            "bucket_id": bucket_id,
                            "category": cat,
                            "asset_path": apath,
                            "summary": summary,
                            "semantic": cf_diff,
                        })
            elif not apath.endswith(".rttex") and baseline_bytes is not None:
                # Semantic GameData diff!
                old_txt = baseline_bytes.decode("utf-8", errors="replace")
                new_txt = raw.decode("utf-8", errors="replace")
                udiff = await asyncio.to_thread(diff_text_unified, old_txt, new_txt, apath)
                semantic: dict[str, Any] = {}
                cat = "GameData"
                summary = f"Updated on CDN bucket {bucket_id} ({len(baseline_bytes)} -> {len(raw)} bytes)"
                if apath.endswith(".yaml"):
                    cat = "Configs"
                    try:
                        import yaml

                        sdiff = diff_yaml_objects(yaml.safe_load(old_txt), yaml.safe_load(new_txt))
                        semantic = {"yaml_changes": sdiff}
                        summary = f"{len(sdiff)} config key(s) changed in {Path(apath).name}"
                    except Exception:
                        pass
                elif apath.endswith("Localization.xml"):
                    cat = "Localization"
                    tmp_old = config.snapshots_dir / "cdn" / "_tmp_old_loc.xml"
                    tmp_old.write_bytes(baseline_bytes)
                    ol = parse_localization_xml(tmp_old)
                    nl = parse_localization_xml(cached_file)
                    tmp_old.unlink(missing_ok=True)
                    added_k = {k: nl[k] for k in nl if k not in ol}
                    changed_k = {k: {"old": ol[k], "new": nl[k]} for k in nl if k in ol and ol[k] != nl[k]}
                    semantic = {"added_keys": added_k, "changed_keys": changed_k}
                    summary = f"Localization updated: +{len(added_k)} new keys, {len(changed_k)} modified"
                elif "BattlePets" in apath:
                    cat = "BattlePets"
                    summary = f"BattlePets.xml updated on CDN ({len(raw) - len(baseline_bytes):+d} bytes)"
                elif "SpecialAbilities" in apath:
                    cat = "Buffs"
                    summary = f"SpecialAbilitiesAndBuffs.xml updated on CDN ({len(raw) - len(baseline_bytes):+d} bytes)"
                elif apath.endswith(".json"):
                    cat = "IAP"
                    summary = f"{Path(apath).name} updated on CDN ({len(raw) - len(baseline_bytes):+d} bytes)"

                gd_id = db.record_gamedata_diff(
                    source=f"cdn:{bucket_id}",
                    category=cat,
                    asset_path=apath,
                    change_type="MODIFIED",
                    summary=summary,
                    semantic=semantic,
                    unified_diff=udiff,
                )
                if gd_id is None:
                    continue
                new_gamedata_diffs.append({
                    "id": gd_id,
                    "bucket_id": bucket_id,
                    "category": cat,
                    "asset_path": apath,
                    "summary": summary,
                    "semantic": semantic,
                })

    return {
        "bucket_id": bucket_id,
        "probed_paths": len(all_paths),
        "live_assets_found": len(probed_hits),
        "downloaded": min(len(to_download), max_downloads),
        "new_n_plus_1_sheets": new_n_plus_1_sheets,
        "new_sprite_diffs": new_sprite_diffs,
        "new_gamedata_diffs": new_gamedata_diffs,
    }
