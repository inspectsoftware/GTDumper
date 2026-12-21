"""Daily database backup, then removal of old CDN copies, diff images and telemetry detail."""

from __future__ import annotations

import gzip
import logging
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config
from .db import Database

log = logging.getLogger("gtdumper.maintenance")

DAY_S = 86400
DEFAULTS: dict[str, Any] = {
    "maintenance_enabled": True,
    "backup_keep": 7,
    "cdn_keep_days": 30,
    "diff_image_keep_days": 60,
    "telemetry_full_days": 3,
    "telemetry_keep_days": 365,
}
HUNTED_BUCKETS = 4
BACKUP_GLOB = "gtdumper_*.db.gz"
VACUUM_FREE_RATIO = 0.25


def _setting(db: Database, key: str) -> Any:
    value = db.get_setting(key, DEFAULTS[key])
    return max(1, int(value)) if not isinstance(DEFAULTS[key], bool) else bool(value)


def _size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def backups_dir(config: Config) -> Path:
    return config.data_dir / "backups"


def list_backups(config: Config) -> list[dict[str, Any]]:
    files = sorted(backups_dir(config).glob(BACKUP_GLOB), reverse=True)
    return [{"name": p.name, "size": p.stat().st_size, "created_at": p.stat().st_mtime} for p in files]


def backup_database(config: Config, db: Database, keep: int | None = None) -> Path:
    """Write a consistent compressed copy of the live database and drop the oldest copies."""
    folder = backups_dir(config)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    plain, packed = folder / f"_{stamp}.db", folder / f"gtdumper_{stamp}.db.gz"
    partial = folder / f"_{stamp}.gz"
    try:
        copy = sqlite3.connect(plain)
        try:
            with db._lock:
                db._conn.commit()
                db._conn.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("database backup failed its integrity check")
        finally:
            copy.close()
        with plain.open("rb") as src, gzip.open(partial, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        partial.replace(packed)
    finally:
        plain.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
    for old in sorted(folder.glob(BACKUP_GLOB), reverse=True)[keep or _setting(db, "backup_keep"):]:
        old.unlink()
    return packed


def prune_cdn_copies(config: Config, db: Database, now: float) -> int:
    """Delete downloads of buckets that are neither live, nor still hunted, nor recently checked."""
    root = config.snapshots_dir / "cdn"
    buckets = db.list_cdn_buckets()
    custom = db.get_setting("custom_cdn_buckets", []) or []
    keep = {b["bucket_id"] for b in buckets if b["is_live_installer"]}
    keep |= {b["bucket_id"] for b in buckets[:HUNTED_BUCKETS]} | {str(b) for b in custom}
    cutoff = now - _setting(db, "cdn_keep_days") * DAY_S
    freed = 0
    for folder in root.iterdir() if root.exists() else ():
        if not folder.is_dir() or folder.name in keep:
            continue
        newest = max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()), default=0.0)
        if newest < cutoff:
            freed += _size(folder)
            shutil.rmtree(folder, ignore_errors=True)
    return freed


def prune_diff_images(config: Config, db: Database, now: float) -> int:
    """Old diffs keep only the new sprite; the before, heatmap and full-sheet images go."""
    cutoff = now - _setting(db, "diff_image_keep_days") * DAY_S
    with db._lock, db._conn:
        rows = db._conn.execute(
            "SELECT id, old_png, new_png, diff_png, side_by_side_png FROM sprite_diffs "
            "WHERE created_at < ? AND side_by_side_png != ''", (cutoff,)
        ).fetchall()
        recent = {
            Path(r["new_png"]).parent.as_posix()
            for r in db._conn.execute("SELECT DISTINCT new_png FROM sprite_diffs WHERE created_at >= ?", (cutoff,))
        }
        freed = 0
        cleared: list[tuple[int]] = []
        folders: set[str] = set()
        for r in rows:
            folder = Path(r["new_png"]).parent.as_posix()
            if folder in recent or not r["new_png"]:
                continue
            folders.add(folder)
            for column in ("old_png", "diff_png", "side_by_side_png"):
                freed += _delete(config.renders_dir, r[column])
            cleared.append((r["id"],))
        for folder in folders:
            for name in ("sheet_old.png", "sheet_new.png"):
                freed += _delete(config.renders_dir, f"{folder}/{name}")
        db._conn.executemany(
            "UPDATE sprite_diffs SET old_png = '', diff_png = '', side_by_side_png = '' WHERE id = ?", cleared
        )
    return freed


def _delete(root: Path, rel: str) -> int:
    path = root / rel
    if not rel or not path.is_file():
        return 0
    size = path.stat().st_size
    path.unlink()
    return size


def thin_telemetry(db: Database, now: float) -> int:
    """Past the first days keep one sample per hour, and any sample taken during maintenance."""
    full_cutoff = now - _setting(db, "telemetry_full_days") * DAY_S
    keep_cutoff = now - _setting(db, "telemetry_keep_days") * DAY_S
    with db._lock, db._conn:
        deleted = db._conn.execute(
            """
            DELETE FROM telemetry_logs WHERE created_at < :keep OR (
                created_at < :full AND maint_active = 0 AND id NOT IN (
                    SELECT MAX(id) FROM telemetry_logs WHERE created_at < :full
                    GROUP BY CAST(created_at / 3600 AS INTEGER)
                )
            )
            """,
            {"keep": keep_cutoff, "full": full_cutoff},
        ).rowcount
    return max(0, deleted)


def _reclaim_space(db: Database) -> bool:
    with db._lock:
        pages = db._conn.execute("PRAGMA page_count").fetchone()[0]
        free = db._conn.execute("PRAGMA freelist_count").fetchone()[0]
        if not pages or free / pages < VACUUM_FREE_RATIO:
            return False
        db._conn.execute("VACUUM")
    return True


def storage_report(config: Config, db: Database) -> dict[str, Any]:
    return {
        "database": config.db_path.stat().st_size if config.db_path.exists() else 0,
        "cdn_copies": _size(config.snapshots_dir / "cdn"),
        "items_archive": _size(config.snapshots_dir / "items"),
        "diff_images": _size(config.renders_dir / "diffs"),
        "backups": _size(backups_dir(config)),
        "backup_files": list_backups(config),
        "last_run": db.get_setting("maintenance_last", None),
        "settings": {key: _setting(db, key) for key in DEFAULTS},
    }


def run_maintenance(config: Config, db: Database, now: float | None = None) -> dict[str, Any]:
    """Back up first; nothing is deleted when the backup fails."""
    now = now or time.time()
    backup = backup_database(config, db)
    result = {
        "at": now,
        "backup": backup.name,
        "cdn_freed": prune_cdn_copies(config, db, now),
        "images_freed": prune_diff_images(config, db, now),
        "telemetry_rows_removed": thin_telemetry(db, now),
    }
    result["vacuumed"] = _reclaim_space(db)
    db.set_setting("maintenance_last", result)
    log.info("maintenance: %s", result)
    return result


def is_due(db: Database, now: float | None = None) -> bool:
    last = db.get_setting("maintenance_last", None) or {}
    return bool(_setting(db, "maintenance_enabled")) and (now or time.time()) - float(last.get("at") or 0) >= DAY_S
