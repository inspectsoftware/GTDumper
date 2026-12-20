"""Local Growtopia installation ingester & continuous file-change watcher.

Ingests & monitors `%LOCALAPPDATA%\\Growtopia`:
- `cache/items.dat` (v27 full index + automatic historical diffing + `null_item` flip alerts)
- `cache/player_tribute.dat` (Hall of Fame roster & diffs)
- `GameData/` & `cache/GameData/` (Configs, Renderers, Buffs, BattlePets, Localization, RmlUi, IAP)
- `Growtopia.exe` (PE metadata, sections, packer signature)
- `game/*.rttex` & `cache/game/*.rttex` (resolves latest sheet for every item sprite crop!)
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from ..config import Config
from ..db import Database
from ..parsers.binary_diff import analyze_binary_file
from ..parsers.gamedata import scan_gamedata_root, sha256_file
from ..parsers.items_dat import ItemsDatBundle, diff_items_dat, parse_items_dat
from ..parsers.tribute import diff_player_tribute, parse_player_tribute
from .client_extractor import latest_extracted_baseline


class LocalGrowtopiaEngine:
    """Manages local Growtopia ingestion, in-memory indices, and sheet path resolution."""

    def __init__(self, config: Config, db: Database) -> None:
        self.config = config
        self.db = db
        self.items_bundle: ItemsDatBundle | None = None
        self.gamedata_snapshot: dict[str, Any] = {}
        self._last_items_sha: str = ""
        self._last_tribute_sha: str = ""
        self._last_exe_sha: str = ""

    def effective_gt_dir(self) -> Path | None:
        if self.config.gt_dir and self.config.gt_dir.exists():
            return self.config.gt_dir
        return latest_extracted_baseline(self.config)

    def resolve_sheet_path(self, sheet_name: str, prefer_cdn: bool = True) -> Path | None:
        """Resolve the freshest `.rttex` sheet across downloaded CDN buckets, local/extracted `cache/game`, and `game/`."""
        clean = Path(sheet_name).name
        if prefer_cdn:
            cdn_root = self.config.snapshots_dir / "cdn"
            if cdn_root.exists():
                candidates = sorted(
                    cdn_root.glob(f"*/cache/game/{clean}"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if candidates:
                    return candidates[0]
        gt = self.effective_gt_dir()
        if gt:
            for sub in (
                gt / "cache" / "game" / clean,
                gt / "game" / clean,
                gt / "cache" / "interface" / "large" / clean,
                gt / "interface" / "large" / clean,
                gt / "interface" / clean,
            ):
                if sub.exists():
                    return sub
        return None

    def list_available_sheets(self) -> list[dict[str, Any]]:
        """List all known `.rttex` sprite sheets (local/extracted + CDN) with metadata."""
        sheets: dict[str, dict[str, Any]] = {}
        gt = self.effective_gt_dir()
        if gt:
            for origin, folder in (
                ("base", gt / "game"),
                ("local_cache", gt / "cache" / "game"),
            ):
                if not folder.exists():
                    continue
                for p in folder.glob("*.rttex"):
                    st = p.stat()
                    sheets[p.name] = {
                        "name": p.name,
                        "origin": origin,
                        "size": st.st_size,
                        "mtime": st.st_mtime,
                        "has_cdn_update": False,
                        "local_path": str(p),
                        "cdn_path": "",
                    }

        cdn_root = self.config.snapshots_dir / "cdn"
        if cdn_root.exists():
            for p in sorted(cdn_root.glob("*/cache/game/*.rttex"), key=lambda x: x.stat().st_mtime):
                st = p.stat()
                bucket_id = p.relative_to(cdn_root).parts[0]
                if p.name in sheets:
                    sheets[p.name]["has_cdn_update"] = st.st_size != sheets[p.name]["size"]
                    sheets[p.name]["cdn_path"] = str(p)
                    sheets[p.name]["cdn_size"] = st.st_size
                    sheets[p.name]["cdn_bucket"] = bucket_id
                else:
                    sheets[p.name] = {
                        "name": p.name,
                        "origin": f"cdn:{bucket_id}",
                        "size": st.st_size,
                        "mtime": st.st_mtime,
                        "has_cdn_update": True,
                        "local_path": "",
                        "cdn_path": str(p),
                        "cdn_size": st.st_size,
                        "cdn_bucket": bucket_id,
                    }

        return sorted(sheets.values(), key=lambda x: (not x["has_cdn_update"], x["name"].lower()))

    def ingest_items_dat(self, items_path: Path, source: str = "local_cache") -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        sha = sha256_file(items_path)
        prev_snap = self.db.get_latest_snapshot("items_dat")
        if self.items_bundle is None or sha != self._last_items_sha:
            bundle = parse_items_dat(items_path)
            prev_bundle: ItemsDatBundle | None = None
            if prev_snap and prev_snap["sha256"] != sha and prev_snap.get("file_path"):
                pp = Path(prev_snap["file_path"])
                if pp.exists():
                    try:
                        prev_bundle = parse_items_dat(pp)
                    except Exception:
                        prev_bundle = None

            # Archive copy of this items.dat version
            archive_name = f"items_v{bundle.version}_{bundle.item_count}_{sha[:10]}.dat"
            archive_path = self.config.snapshots_dir / "items" / archive_name
            if not archive_path.exists():
                shutil.copy2(items_path, archive_path)

            if not prev_snap or prev_snap["sha256"] != sha:
                snap_id = self.db.record_snapshot(
                    kind="items_dat",
                    label=f"items.dat v{bundle.version} ({bundle.item_count} items)",
                    source=source,
                    sha256=sha,
                    item_count=bundle.item_count,
                    version=bundle.version,
                    file_path=str(archive_path),
                    meta={
                        "proton_hash": bundle.proton_hash,
                        "file_size": bundle.file_size,
                        "null_placeholders": len(bundle.null_placeholders()),
                    },
                )
                self.db.upsert_items_bundle(bundle)

                if prev_bundle is not None:
                    diff_rep = diff_items_dat(prev_bundle, bundle)
                    self.db.record_item_diffs(prev_snap["id"] if prev_snap else None, snap_id, diff_rep)
                    s = diff_rep["summary"]
                    sev = "LEAK" if (s["added"] > 0 or s["un_nulled"] > 0) else "UPDATE"
                    alerts.append({
                        "severity": sev,
                        "category": "ITEMS_DAT",
                        "title": f"items.dat Updated -> v{bundle.version} ({bundle.item_count} items)",
                        "summary": (
                            f"+{s['added']} added, {s['un_nulled']} un-nulled placeholders, "
                            f"{s['renamed']} renamed, {s['modified']} modified!"
                        ),
                        "payload": s,
                    })
                else:
                    alerts.append({
                        "severity": "INFO",
                        "category": "ITEMS_DAT",
                        "title": f"Indexed Baseline items.dat v{bundle.version}",
                        "summary": (
                            f"Decoded all {bundle.item_count:,} items (0 leftover bytes), "
                            f"{len(bundle.null_placeholders())} reserved null_item slots ready."
                        ),
                        "payload": {"version": bundle.version, "count": bundle.item_count},
                    })
            elif self.db.get_items_stats()["total"] == 0:
                self.db.upsert_items_bundle(bundle)

            self.items_bundle = bundle
            self._last_items_sha = sha
        return alerts

    def restore_items_bundle(self) -> None:
        if self.items_bundle is not None:
            return
        snap = self.db.get_latest_snapshot("items_dat")
        path = Path(snap["file_path"]) if snap and snap.get("file_path") else None
        if not path or not path.exists():
            return
        self.items_bundle = parse_items_dat(path)
        self._last_items_sha = snap["sha256"]
        if self.db.get_items_stats()["total"] == 0:
            self.db.upsert_items_bundle(self.items_bundle)

    def sync_local(self) -> dict[str, Any]:
        """Ingest or refresh local Growtopia installation (or extracted CDN client baseline)."""
        alerts: list[dict[str, Any]] = []
        gt = self.effective_gt_dir()
        if not gt or not gt.exists():
            self.restore_items_bundle()
            return {"ok": False, "error": "Growtopia installation directory not found", "alerts": alerts}

        items_path = gt / "cache" / "items.dat"
        if items_path.exists():
            alerts.extend(self.ingest_items_dat(items_path))
        else:
            self.restore_items_bundle()

        # 2. player_tribute.dat
        trib_path = gt / "cache" / "player_tribute.dat"
        if trib_path.exists():
            tsha = sha256_file(trib_path)
            if tsha != self._last_tribute_sha:
                prev_t = self.db.get_latest_tribute()
                parsed_t = parse_player_tribute(trib_path)
                if not prev_t or prev_t["sha256"] != tsha:
                    tdiff = diff_player_tribute(prev_t, parsed_t) if prev_t else {"added": [], "removed": [], "has_changes": False}
                    self.db.record_tribute(parsed_t, tdiff["added"], tdiff["removed"])
                    if prev_t and tdiff["has_changes"]:
                        alerts.append({
                            "severity": "UPDATE",
                            "category": "TRIBUTE",
                            "title": "Hall of Fame / Player Tribute Updated",
                            "summary": f"+{len(tdiff['added'])} added ({', '.join(tdiff['added'][:5])}), -{len(tdiff['removed'])} removed",
                            "payload": {"added": tdiff["added"], "removed": tdiff["removed"]},
                        })
                self._last_tribute_sha = tsha

        # 3. GameData semantic scan (in-memory for fast UI queries)
        self.gamedata_snapshot = scan_gamedata_root(gt)

        # 4. Growtopia.exe binary report
        exe_path = gt / "Growtopia.exe"
        if exe_path.exists():
            esha = sha256_file(exe_path)
            if esha != self._last_exe_sha:
                existing_bins = self.db.list_binary_reports(limit=5)
                if not any(b["sha256"] == esha for b in existing_bins):
                    rep = analyze_binary_file(exe_path)
                    self.db.record_binary_report("Local Growtopia.exe", rep)
                    if existing_bins:
                        alerts.append({
                            "severity": "FEATURE",
                            "category": "BINARY",
                            "title": "Local Growtopia.exe Binary Updated",
                            "summary": f"New SHA-256 {esha[:12]} ({rep['file_size']:,} bytes, {rep['header'].get('packer')})",
                            "payload": {"sha256": esha, "size": rep["file_size"]},
                        })
                self._last_exe_sha = esha

        return {
            "ok": True,
            "gt_dir": str(gt),
            "items_version": self.items_bundle.version if self.items_bundle else 0,
            "items_count": self.items_bundle.item_count if self.items_bundle else 0,
            "gamedata_counts": self.gamedata_snapshot.get("counts", {}),
            "alerts": alerts,
            "synced_at": time.time(),
        }
