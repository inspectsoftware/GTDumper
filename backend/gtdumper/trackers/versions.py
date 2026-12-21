"""Archived `items.dat` versions and the differences between any two of them."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import Config
from ..db import Database
from ..parsers.items_dat import diff_items_dat, parse_items_dat


class UnknownVersion(ValueError):
    pass


def _archived_file(config: Config, snapshot: dict[str, Any]) -> Path | None:
    """The stored path is absolute, so a moved data folder is also searched by file name."""
    if not snapshot.get("file_path"):
        return None
    stored = Path(snapshot["file_path"])
    name = snapshot["file_path"].replace("\\", "/").rsplit("/", 1)[-1]
    return next((p for p in (stored, config.snapshots_dir / "items" / name) if p.is_file()), None)


def list_versions(config: Config, db: Database, limit: int = 200) -> list[dict[str, Any]]:
    """Newest first; only versions whose file is still on disk."""
    return [
        {key: s[key] for key in ("id", "label", "source", "sha256", "item_count", "version", "created_at")}
        for s in db.list_snapshots(kind="items_dat", limit=limit)
        if _archived_file(config, s)
    ]


@lru_cache(maxsize=8)
def _diff_files(old: Path, new: Path) -> dict[str, Any]:
    return diff_items_dat(parse_items_dat(old), parse_items_dat(new))


def _find_version(config: Config, db: Database, snapshot_id: int) -> tuple[dict[str, Any], Path]:
    snapshot = next((s for s in db.list_snapshots(kind="items_dat", limit=1000) if s["id"] == snapshot_id), None)
    path = _archived_file(config, snapshot) if snapshot else None
    if not snapshot or not path:
        raise UnknownVersion(f"items.dat version {snapshot_id} is not archived")
    return snapshot, path


def compare_versions(config: Config, db: Database, old_id: int, new_id: int) -> dict[str, Any]:
    old_snapshot, old_path = _find_version(config, db, old_id)
    new_snapshot, new_path = _find_version(config, db, new_id)
    diff = _diff_files(old_path, new_path)

    def meta(side: str, snapshot: dict[str, Any]) -> dict[str, Any]:
        return {**diff[side], "snapshot_id": snapshot["id"], "created_at": snapshot["created_at"], "label": snapshot["label"]}

    return {**diff, "old_meta": meta("old_meta", old_snapshot), "new_meta": meta("new_meta", new_snapshot)}
