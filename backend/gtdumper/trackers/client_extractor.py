"""Autonomous CDN Client Installer / DMG Extractor & Full-Build Diff Engine (Railway Pro).

Whenever a new Growtopia Akamai CDN bucket (`0098/<ID>`) is discovered (or its installer
metadata changes), this engine:
1. Streams `Growtopia.dmg` (macOS — contains unpacked Mach-O binary + all Resources) or
   falls back to `GrowtopiaInstaller.exe` (Windows NSIS installer) to a temp file.
2. Unpacks it with `7z` (handling 2-stage UDIF -> APFS/HFS+ DMG extraction automatically)
   and immediately deletes raw archives to keep volume usage lean.
3. Stores a clean normalized baseline in `data/client_baselines/<bucket_id>/` (retaining
   the latest 2 baselines on disk).
4. Analyzes the client binary (`Growtopia` Mach-O or `Growtopia.exe` PE) and diffs it
   against the previous extracted build (`On*` RPCs, `ITEM_ID_*` constants, `action|`
   commands, `GameData/` refs, URLs, C++ symbols) -> emits `BINARY` event for `#code-diffs`.
5. Diffs the entire `GameData/` + `interface/` tree (Renderers, RmlUi C++ models/events,
   Configs, Localization, BattlePets, Buffs, IAP) -> records deduped `gamedata_diffs`
   and emits RmlUi feature events -> `#gamedata` & `#code-diffs`.
6. Diffs every changed/new `.rttex` sprite sheet against the previous baseline -> records
   `sprite_diffs` (with 4x PNG crops & heatmaps) -> `#sprites` & `#item-leaks`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp

from ..alerts.leaks import LEAK_CLASSES, first_sightings, leak_kind
from ..config import Config
from ..db import Database
from ..parsers.binary_diff import analyze_binary_file, diff_binaries
from ..parsers.gamedata import (
    diff_gamedata_dirs,
    parse_rml_ui_file,
    scan_gamedata_root,
    sha256_file,
)
from ..parsers.items_dat import ItemsDatBundle
from ..parsers.sprite_diff import diff_rttex_sheets

AKAMAI_BASE = "https://ubistatic-a.akamaihd.net/0098"
log = logging.getLogger("gtdumper.extractor")

KEEP_BASELINES = 2
MAX_GAMEDATA_DIFFS_PER_BUILD = 60
MAX_SPRITE_SHEETS_TO_DIFF = 40


@dataclass(frozen=True)
class ContentOrigin:
    source: str
    where: str
    bucket_id: str


_unextractable_installers: set[tuple[str, int, str]] = set()


def find_7z_binary() -> str | None:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    for win_cand in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if Path(win_cand).exists():
            return win_cand
    return None


def latest_extracted_baseline(config: Config) -> Path | None:
    root = config.data_dir / "client_baselines"
    if not root.exists():
        return None
    dirs = [d for d in root.iterdir() if d.is_dir() and (d / "GameData").exists()]
    if not dirs:
        return None
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    return dirs[0]


def _run_7z(seven_z: str, archive: Path, out_dir: Path) -> tuple[int, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [seven_z, "x", "-y", "-bd", f"-o{out_dir}", str(archive)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    return proc.returncode, (proc.stdout + "\n" + proc.stderr)[-800:]


def _locate_assets_root(root: Path) -> Path | None:
    """Find the extracted folder containing `GameData` and `game`."""
    if (root / "GameData").is_dir():
        return root
    for gd in root.rglob("GameData"):
        if gd.is_dir() and ((gd.parent / "game").is_dir() or (gd.parent / "interface").is_dir()):
            return gd.parent
    return None


def _locate_client_binary(root: Path) -> tuple[Path | None, str]:
    """Find either macOS unpacked Mach-O `Growtopia` binary or Windows `Growtopia.exe`."""
    for cand in root.rglob("MacOS/Growtopia"):
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand, "macOS"
    for cand in root.rglob("Growtopia.exe"):
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand, "Windows"
    return None, "Unknown"


def unpack_archive_to_baseline(
    seven_z: str,
    archive_path: Path,
    target_baseline_dir: Path,
    work_dir: Path,
) -> dict[str, Any]:
    """Extract `.dmg` (1- or 2-stage UDIF->APFS/HFS+) or NSIS `.exe` into a clean normalized baseline."""
    stage1 = work_dir / "stage1"
    rc, out = _run_7z(seven_z, archive_path, stage1)
    assets_root = _locate_assets_root(stage1)
    search_root = stage1

    # macOS UDIF DMG often unpacks partition files (*.apfs / *.hfs / *.img) on stage 1
    if assets_root is None:
        partitions = sorted(
            [
                p
                for p in stage1.rglob("*")
                if p.is_file()
                and p.stat().st_size > 50_000_000
                and p.suffix.lower() in (".apfs", ".hfs", ".hfsx", ".img", ".dmg", "")
            ],
            key=lambda p: p.stat().st_size,
            reverse=True,
        )
        for part in partitions[:2]:
            stage2 = work_dir / "stage2"
            rc2, out2 = _run_7z(seven_z, part, stage2)
            found = _locate_assets_root(stage2)
            if found is not None:
                assets_root = found
                search_root = stage2
                break
            out = out2

    if assets_root is None:
        raise RuntimeError(f"Could not locate GameData/ after 7z extract (rc={rc}): {out[-300:]}")

    if target_baseline_dir.exists():
        shutil.rmtree(target_baseline_dir, ignore_errors=True)
    target_baseline_dir.mkdir(parents=True, exist_ok=True)

    copied_dirs: list[str] = []
    for sub in ("GameData", "game", "interface", "Shaders", "audio"):
        src = assets_root / sub
        if src.is_dir():
            shutil.move(str(src), str(target_baseline_dir / sub))
            copied_dirs.append(sub)

    bin_src, platform = _locate_client_binary(search_root)
    bin_dst: Path | None = None
    if bin_src is not None:
        bin_dir = target_baseline_dir / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        bin_dst = bin_dir / bin_src.name
        shutil.move(str(bin_src), str(bin_dst))

    return {
        "assets_dir": str(target_baseline_dir),
        "copied_dirs": copied_dirs,
        "binary_path": str(bin_dst) if bin_dst else "",
        "platform": platform,
    }


def format_binary_diff_text(bdiff: dict[str, Any]) -> str:
    """Format a structured binary diff into a clean Discord-friendly diff block."""
    lines: list[str] = [
        f"# {bdiff.get('old_file')} -> {bdiff.get('new_file')} (size delta: {bdiff.get('size_delta', 0):+d} B)",
    ]
    labels = [
        ("on_rpcs", "On* Variant RPCs"),
        ("item_ids", "ITEM_ID_* Constants"),
        ("action_cmds", "Protocol action| Commands"),
        ("loc_keys", "Localization Keys"),
        ("gamedata_refs", "GameData/Asset Refs"),
        ("urls", "Endpoints / URLs"),
        ("cpp_symbols", "C++ Symbols"),
    ]
    for key, title in labels:
        d = (bdiff.get("diffs") or {}).get(key) or {}
        added = d.get("added") or []
        removed = d.get("removed") or []
        if not added and not removed:
            continue
        lines.append(f"\n@@ {title} (+{len(added)} / -{len(removed)}) @@")
        for s in added[:30]:
            lines.append(f"+ {s}")
        if len(added) > 30:
            lines.append(f"+ ... ({len(added) - 30} more added)")
        for s in removed[:15]:
            lines.append(f"- {s}")
        if len(removed) > 15:
            lines.append(f"- ... ({len(removed) - 15} more removed)")

    for sc in bdiff.get("section_changes") or []:
        lines.append(
            f"~ section {sc['name']} ({sc['type']}): vsize {sc.get('vsize_delta', 0):+d}, rsize {sc.get('rsize_delta', 0):+d}"
        )
    return "\n".join(lines)


def diff_content_trees(
    config: Config,
    db: Database,
    old_dir: Path,
    new_dir: Path,
    origin: ContentOrigin,
    items_bundle: ItemsDatBundle | None = None,
) -> dict[str, Any]:
    """Record every GameData, sprite sheet and sound change between two game folders."""
    alerts: list[dict[str, Any]] = []
    where = origin.where

    # 1. Full GameData + interface tree diff
    gd_recorded = 0
    new_rml_models: list[str] = []
    for sub in ("GameData", "interface"):
        od, nd = old_dir / sub, new_dir / sub
        if not (od.is_dir() and nd.is_dir()):
            continue
        tree_diff = diff_gamedata_dirs(od, nd)

        for entry in tree_diff["added"]:
            if gd_recorded >= MAX_GAMEDATA_DIFFS_PER_BUILD:
                break
            rel = f"{sub}/{entry['path']}"
            cat = entry["path"].split("/")[0] if "/" in entry["path"] else sub
            summary = f"New {cat} file added in {where} ({entry['size']:,} bytes)"
            udiff = ""
            if entry["path"].endswith(".rml"):
                parsed = entry.get("parsed") or {}
                models = parsed.get("data_models") or []
                events = parsed.get("event_handlers") or []
                new_rml_models.extend(models)
                summary = f"New RmlUi screen `{entry['path']}` — models: {', '.join(models) or 'none'} | events: {len(events)}"
                udiff = "\n".join(
                    [f"+ model: {m}" for m in models]
                    + [f"+ event: {e}" for e in events[:20]]
                    + [f"+ loc: {k}" for k in (parsed.get("localization_keys") or [])[:15]]
                )
            elif entry["path"].endswith(".xml") and "Renderers" in entry["path"]:
                parsed = entry.get("parsed") or {}
                sprites = parsed.get("sprites") or []
                actions = parsed.get("actions") or []
                summary = f"New {cat} XML `{Path(rel).stem}` ({len(sprites)} sprites, actions: {', '.join(actions) or 'none'})"
                udiff = "\n".join(f"+ sprite {s['name']}: {s['file']} [{s['frame']}]" for s in sprites[:15])
            if db.record_gamedata_diff(origin.source, cat, rel, "ADDED", summary, entry.get("parsed") or {}, udiff) is not None:
                gd_recorded += 1

        for entry in tree_diff["modified"]:
            if gd_recorded >= MAX_GAMEDATA_DIFFS_PER_BUILD:
                break
            rel = f"{sub}/{entry['path']}"
            cat = entry["path"].split("/")[0] if "/" in entry["path"] else sub
            delta = entry["new_size"] - entry["old_size"]
            summary = f"Modified in {where} ({delta:+d} bytes)"
            if entry.get("localization_diff"):
                ld = entry["localization_diff"]
                summary = f"Localization updated: +{len(ld['added'])} new keys, {len(ld['changed'])} modified, -{len(ld['removed'])} removed"
            elif entry.get("chat_filter_diff"):
                cf = entry["chat_filter_diff"]
                cat = "ChatFilter"
                summary = f"Chat filter updated: +{cf['added_count']} added, -{cf['removed_count']} removed words"
            elif entry.get("semantic_diff"):
                summary = f"{len(entry['semantic_diff'])} config key(s) changed in {Path(rel).name}"
            if (
                db.record_gamedata_diff(
                    origin.source,
                    cat,
                    rel,
                    "MODIFIED",
                    summary,
                    entry.get("chat_filter_diff") or entry.get("localization_diff") or {"yaml_changes": entry.get("semantic_diff") or []},
                    entry.get("unified_diff") or "",
                )
                is not None
            ):
                gd_recorded += 1

    if new_rml_models:
        uniq_models = sorted(set(new_rml_models))
        alerts.append({
            "severity": "FEATURE",
            "category": "BINARY",
            "title": f"New RmlUi C++ Feature Models Detected ({where})",
            "summary": f"Discovered {len(uniq_models)} new UI C++ data-model(s): {', '.join(uniq_models[:10])}",
            "payload": {"bucket_id": origin.bucket_id, "models": ", ".join(uniq_models[:15])},
        })

    # 2. Full Sprite Sheet Diff across `game/`, `game/pets/`, and Store Banners (`interface/large/`)!
    sheet_roots = [
        ("game", "*.rttex", "cache/game"),
        ("game/pets", "*.rttex", "cache/game/pets"),
        ("interface/large/store_buttons", "*.rttex", "cache/interface/large/store_buttons"),
        ("interface/large", "*buybanner*.rttex", "cache/interface/large"),
    ]
    new_sprites: list[dict[str, Any]] = []
    sheets_diffed = 0
    for sub_dir, pattern, cache_prefix in sheet_roots:
        od_s = old_dir / sub_dir
        nd_s = new_dir / sub_dir
        if not (od_s.is_dir() and nd_s.is_dir()):
            continue
        for np_ in sorted(nd_s.glob(pattern)):
            if sheets_diffed >= MAX_SPRITE_SHEETS_TO_DIFF:
                break
            op_ = od_s / np_.name
            if not op_.exists():
                alerts.append({
                    "severity": "LEAK",
                    "category": "PRE_RELEASE_SHEET",
                    "title": f"New Sheet in {where}: {np_.name}",
                    "summary": f"{where.capitalize()} added brand-new sheet `{sub_dir}/{np_.name}` ({np_.stat().st_size:,} bytes)!",
                    "payload": {"bucket_id": origin.bucket_id, "asset_path": f"{cache_prefix}/{np_.name}", "content_length": np_.stat().st_size},
                })
                continue
            if op_.stat().st_size == np_.stat().st_size and sha256_file(op_) == sha256_file(np_):
                continue
            try:
                rep = diff_rttex_sheets(
                    sheet_name=np_.name,
                    old_bytes=op_.read_bytes(),
                    new_bytes=np_.read_bytes(),
                    renders_dir=config.renders_dir,
                    items_bundle=items_bundle,
                    save_images=True,
                )
                if rep["total_changes"] > 0:
                    inserted = db.record_sprite_diffs(origin.bucket_id, rep)
                    new_sprites.extend(inserted)
                sheets_diffed += 1
            except Exception as exc:
                log.warning("sprite diff failed for %s: %s", np_.name, exc)

    # 3. Audio / SFX Leak Diff (`audio/*.wav`, `audio/*.ogg`)
    old_audio = old_dir / "audio"
    new_audio = new_dir / "audio"
    added_audio: list[dict[str, Any]] = []
    if old_audio.is_dir() and new_audio.is_dir():
        old_names = {p.name.lower() for p in old_audio.rglob("*") if p.is_file()}
        for ap in sorted(new_audio.rglob("*")):
            if ap.is_file() and ap.suffix.lower() in (".wav", ".ogg", ".mp3") and ap.name.lower() not in old_names:
                added_audio.append({
                    "name": ap.name,
                    "rel_path": f"audio/{ap.relative_to(new_audio).as_posix()}",
                    "size": ap.stat().st_size,
                })
        if added_audio:
            names_preview = ", ".join(a["name"] for a in added_audio[:8])
            alerts.append({
                "severity": "LEAK",
                "category": "AUDIO_LEAK",
                "title": f"{len(added_audio)} New Sound Effect(s) in {where}",
                "summary": f"Added audio files: {names_preview}" + (f" (+{len(added_audio) - 8} more)" if len(added_audio) > 8 else ""),
                "payload": {"bucket_id": origin.bucket_id, "files": added_audio[:15]},
            })

    unreleased = [
        s for s in first_sightings(db, new_sprites)
        if s["classification"] in LEAK_CLASSES and leak_kind(s["sheet_name"]) != "PARTICLE"
    ]
    if unreleased:
        sheets_str = ", ".join(sorted({s["sheet_name"] for s in unreleased}))
        banner_cnt = sum(1 for s in unreleased if s["classification"] == "STORE_BANNER_LEAK")
        label = "Store Banner / Unreleased Sprite(s)" if banner_cnt else "Unreleased Sprite(s)"
        alerts.append({
            "severity": "LEAK",
            "category": "PRE_RELEASE_ITEM",
            "title": f"{len(unreleased)} {label} in {where}!",
            "summary": f"Comparing {origin.source} uncovered {len(unreleased)} new leak(s) across {sheets_str}.",
            "payload": {"bucket_id": origin.bucket_id, "count": len(unreleased), "sheets": sheets_str, "store_banners": banner_cnt},
        })

    return {
        "gamedata_diffs_recorded": gd_recorded,
        "sprite_diffs_recorded": len(new_sprites),
        "unreleased_sprites": len(unreleased),
        "alerts": alerts,
    }


def diff_extracted_baselines(
    config: Config,
    db: Database,
    old_dir: Path,
    new_dir: Path,
    old_bucket: str,
    new_bucket: str,
    old_binary_report: dict[str, Any] | None,
    new_binary_report: dict[str, Any] | None,
    items_bundle: ItemsDatBundle | None = None,
) -> dict[str, Any]:
    """Run full-tree GameData diff, RmlUi C++ model diff, sprite sheet diff & binary code diff."""
    alerts: list[dict[str, Any]] = []

    binary_diff_summary: dict[str, Any] = {}
    if old_binary_report and new_binary_report and old_binary_report.get("sha256") != new_binary_report.get("sha256"):
        bdiff = diff_binaries(old_binary_report, new_binary_report)
        binary_diff_summary = bdiff["summary"]
        diff_text = format_binary_diff_text(bdiff)
        sig_parts = [
            f"+{v['added']}/-{v['removed']} {k}"
            for k, v in bdiff["summary"].items()
            if v["added"] or v["removed"]
        ]
        summary = (
            f"Client binary changed ({bdiff['size_delta']:+d} B): " + (", ".join(sig_parts[:6]) or "section/code changes")
        )
        alerts.append({
            "severity": "FEATURE",
            "category": "BINARY",
            "title": f"Client Binary Code Diff ({new_bucket} · {new_binary_report.get('header', {}).get('format', 'BIN')})",
            "summary": summary,
            "payload": {
                "bucket_id": new_bucket,
                "old_bucket": old_bucket,
                "size_delta": bdiff["size_delta"],
                "diff_text": diff_text,
            },
        })

    content = diff_content_trees(
        config,
        db,
        old_dir,
        new_dir,
        ContentOrigin(f"build:{old_bucket}->{new_bucket}", f"client build {new_bucket}", new_bucket),
        items_bundle,
    )
    return {**content, "binary_diff_summary": binary_diff_summary, "alerts": alerts + content["alerts"]}


def _prune_old_baselines(config: Config, keep: int = KEEP_BASELINES) -> None:
    root = config.data_dir / "client_baselines"
    if not root.exists():
        return
    dirs = sorted(
        [d for d in root.iterdir() if d.is_dir() and not d.name.startswith("_tmp_")],
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for stale in dirs[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


async def _stream_download(session: aiohttp.ClientSession, url: str, dest: Path, user_agent: str) -> tuple[bool, int, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    total = 0
    try:
        async with session.get(url, headers={"User-Agent": user_agent}) as resp:
            if resp.status != 200:
                return False, 0, ""
            with dest.open("wb") as f:
                async for chunk in resp.content.iter_chunked(1024 * 1024):
                    f.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
        return True, total, h.hexdigest()
    except Exception as exc:
        log.warning("download failed for %s: %s", url, exc)
        dest.unlink(missing_ok=True)
        return False, 0, ""


async def sync_bucket_client_baseline(
    config: Config,
    db: Database,
    bucket_id: str,
    items_bundle: ItemsDatBundle | None = None,
) -> dict[str, Any]:
    """Download & unpack the official macOS DMG (or Windows NSIS installer) for a CDN bucket."""
    seven_z = find_7z_binary()
    if not seven_z:
        return {"ok": False, "skipped": True, "reason": "7z binary not installed", "alerts": []}

    # Check installer headers first so we never re-download an unchanged build
    timeout = aiohttp.ClientTimeout(total=600, sock_read=120)
    chosen_name = ""
    chosen_lm = ""
    chosen_size = 0

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for cand_name in ("Growtopia.dmg", "GrowtopiaInstaller.exe"):
            url = f"{AKAMAI_BASE}/{bucket_id}/{cand_name}"
            try:
                async with session.head(url, headers={"User-Agent": config.user_agent}) as resp:
                    if resp.status == 200 and int(resp.headers.get("Content-Length") or 0) > 50_000_000:
                        chosen_name = cand_name
                        chosen_lm = resp.headers.get("Last-Modified", "")
                        chosen_size = int(resp.headers.get("Content-Length") or 0)
                        break
            except Exception:
                continue

        if not chosen_name:
            return {"ok": False, "skipped": True, "reason": "no installer on bucket", "alerts": []}

        installer_key = (chosen_name, chosen_size, chosen_lm)
        if installer_key in _unextractable_installers:
            return {"ok": False, "skipped": True, "reason": "installer could not be extracted earlier", "alerts": []}

        prev_snaps = db.list_snapshots(kind="client_extract", limit=10)
        has_baseline = latest_extracted_baseline(config) is not None
        for s in prev_snaps:
            m = s.get("meta") or {}
            same_installer = m.get("installer_size") == chosen_size and m.get("last_modified") == chosen_lm
            if same_installer and has_baseline and (chosen_lm or m.get("bucket_id") == bucket_id):
                return {"ok": True, "skipped": True, "reason": f"already extracted from {m.get('bucket_id')}", "alerts": []}

        # Download & unpack (with fallback to Windows NSIS if DMG extraction fails)
        baselines_root = config.data_dir / "client_baselines"
        baselines_root.mkdir(parents=True, exist_ok=True)
        work_dir = baselines_root / f"_tmp_{bucket_id}"
        target_dir = baselines_root / bucket_id
        shutil.rmtree(work_dir, ignore_errors=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        extracted: dict[str, Any] | None = None
        archive_sha = ""
        archive_size = 0
        extraction_failed = False
        used_archive = ""
        fallback_order = [chosen_name] + ([n for n in ("GrowtopiaInstaller.exe", "Growtopia.dmg") if n != chosen_name])

        try:
            for cand_name in fallback_order:
                url = f"{AKAMAI_BASE}/{bucket_id}/{cand_name}"
                dl_path = work_dir / cand_name
                log.info("downloading %s from bucket %s...", cand_name, bucket_id)
                ok, dl_size, dl_sha = await _stream_download(session, url, dl_path, config.user_agent)
                if not ok:
                    continue
                try:
                    extracted = await asyncio.to_thread(
                        unpack_archive_to_baseline, seven_z, dl_path, target_dir, work_dir
                    )
                    archive_sha = dl_sha
                    used_archive = cand_name
                    archive_size = dl_size
                    break
                except Exception as exc:
                    extraction_failed = True
                    log.warning("extract failed for %s (%s): %s", cand_name, bucket_id, exc)
                    dl_path.unlink(missing_ok=True)
                    shutil.rmtree(work_dir / "stage1", ignore_errors=True)
                    shutil.rmtree(work_dir / "stage2", ignore_errors=True)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    if not extracted:
        if extraction_failed:
            _unextractable_installers.add(installer_key)
        return {"ok": False, "error": "Failed to extract both DMG and NSIS installer", "alerts": []}

    # Analyze extracted client binary
    new_bin_report: dict[str, Any] | None = None
    if extracted.get("binary_path") and Path(extracted["binary_path"]).is_file():
        new_bin_report = await asyncio.to_thread(analyze_binary_file, extracted["binary_path"])
        db.record_binary_report(f"CDN {bucket_id} ({extracted['platform']})", new_bin_report)

    # Scan GameData counts
    gd_scan = await asyncio.to_thread(scan_gamedata_root, target_dir)
    gd_counts = gd_scan.get("counts") or {}

    # Find previous extracted baseline for full-build diffing
    prev_snap = prev_snaps[0] if prev_snaps else None
    prev_dir = Path(prev_snap["file_path"]) if prev_snap and prev_snap.get("file_path") else None
    prev_bucket = (prev_snap.get("meta") or {}).get("bucket_id", "prev") if prev_snap else ""
    prev_bin_report = None
    if prev_snap:
        bin_reports = db.list_binary_reports(limit=10)
        prev_bin_sha = (prev_snap.get("meta") or {}).get("binary_sha256", "")
        for br in bin_reports:
            if br["sha256"] == prev_bin_sha:
                prev_bin_report = br["report"]
                break

    # Record snapshot
    db.record_snapshot(
        kind="client_extract",
        label=f"Client {extracted['platform']} ({bucket_id})",
        source=f"cdn:{bucket_id}/{used_archive}",
        sha256=archive_sha,
        item_count=gd_counts.get("item_renderers", 0),
        version=0,
        file_path=str(target_dir),
        meta={
            "bucket_id": bucket_id,
            "archive": used_archive,
            "platform": extracted["platform"],
            "installer_size": chosen_size,
            "last_modified": chosen_lm,
            "binary_sha256": new_bin_report["sha256"] if new_bin_report else "",
            "gamedata_counts": gd_counts,
        },
    )

    alerts: list[dict[str, Any]] = []
    diff_result: dict[str, Any] = {}
    if prev_dir and prev_dir.is_dir() and prev_dir != target_dir:
        diff_result = await asyncio.to_thread(
            diff_extracted_baselines,
            config,
            db,
            prev_dir,
            target_dir,
            prev_bucket,
            bucket_id,
            prev_bin_report,
            new_bin_report,
            items_bundle,
        )
        alerts.extend(diff_result.get("alerts") or [])
        alerts.append({
            "severity": "UPDATE",
            "category": "CLIENT_UPDATE",
            "title": f"Extracted & Diffed Client Build {bucket_id} ({extracted['platform']})",
            "summary": (
                f"Unpacked {used_archive} ({archive_size // (1024 * 1024)} MB). "
                f"Recorded {diff_result.get('gamedata_diffs_recorded', 0)} GameData diffs & "
                f"{diff_result.get('sprite_diffs_recorded', 0)} sprite cell diffs vs {prev_bucket}."
            ),
            "payload": {
                "bucket_id": bucket_id,
                "platform": extracted["platform"],
                "archive": used_archive,
                "gamedata_diffs": diff_result.get("gamedata_diffs_recorded", 0),
                "sprite_diffs": diff_result.get("sprite_diffs_recorded", 0),
            },
        })
    else:
        sig_cnt = (new_bin_report or {}).get("signal_counts") or {}
        alerts.append({
            "severity": "INFO",
            "category": "CLIENT_UPDATE",
            "title": f"Extracted Full Client Baseline {bucket_id} ({extracted['platform']})",
            "summary": (
                f"Unpacked {used_archive} ({archive_size // (1024 * 1024)} MB): "
                f"{gd_counts.get('item_renderers', 0)} ItemRenderers, {gd_counts.get('ui_screens', 0)} RmlUi screens, "
                f"{sig_cnt.get('on_rpcs', 0)} On* RPCs, {sig_cnt.get('item_ids', 0)} ITEM_ID_* constants indexed."
            ),
            "payload": {
                "bucket_id": bucket_id,
                "platform": extracted["platform"],
                "archive": used_archive,
                "item_renderers": gd_counts.get("item_renderers", 0),
                "ui_screens": gd_counts.get("ui_screens", 0),
                "on_rpcs": sig_cnt.get("on_rpcs", 0),
            },
        })

    _prune_old_baselines(config, keep=KEEP_BASELINES)
    return {
        "ok": True,
        "bucket_id": bucket_id,
        "platform": extracted["platform"],
        "archive": used_archive,
        "target_dir": str(target_dir),
        "gamedata_counts": gd_counts,
        "diff": diff_result,
        "alerts": alerts,
    }
