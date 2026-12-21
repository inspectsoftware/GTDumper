"""Diffs live hotfix files (Growtopia's `cache/` folder) against the version players had before."""

from __future__ import annotations

import io
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable, Iterator

from ..config import Config
from ..db import Database
from ..parsers.items_dat import ItemsDatBundle
from .client_extractor import ContentOrigin, diff_content_trees

CACHE_ROOTS = ("GameData/", "game/", "interface/", "audio/")
MAX_FILE_BYTES = 25 * 1024 * 1024
SETTLE_S = 3
HOTFIX_SOURCE = "hotfix"


def files_in_zip(zip_bytes: bytes) -> Iterator[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in zf.infolist():
            if not info.is_dir() and info.file_size <= MAX_FILE_BYTES:
                yield info.filename.replace("\\", "/").lstrip("/"), zf.read(info.filename)


def files_in_cache_dir(cache_dir: Path, seen: dict[str, tuple[int, int]]) -> Iterator[tuple[str, bytes]]:
    """Files whose size or time changed since the last call; `seen` remembers them between calls."""
    for path in cache_dir.rglob("*"):
        rel = path.relative_to(cache_dir).as_posix()
        if not rel.startswith(CACHE_ROOTS) or not path.is_file():
            continue
        stat = path.stat()
        stamp = (stat.st_size, stat.st_mtime_ns)
        may_be_mid_write = abs(time.time() - stat.st_mtime) < SETTLE_S
        if stat.st_size <= MAX_FILE_BYTES and seen.get(rel) != stamp and not may_be_mid_write:
            yield rel, path.read_bytes()
            seen[rel] = stamp


def _is_on_cdn(config: Config, rel: str, raw: bytes) -> bool:
    copies = (config.snapshots_dir / "cdn").glob(f"*/cache/{rel}")
    return any(p.stat().st_size == len(raw) and p.read_bytes() == raw for p in copies)


def _write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def absorb_hotfix_files(
    config: Config,
    db: Database,
    files: Iterable[tuple[str, bytes]],
    mirror_dir: Path,
    base_dir: Path | None,
    items_bundle: ItemsDatBundle | None = None,
) -> dict[str, Any]:
    """Store changed files in `mirror_dir` and report what changed; the first files ever stored are only a baseline."""
    mirror_dir.mkdir(parents=True, exist_ok=True)
    has_baseline = any(p.is_file() for p in mirror_dir.rglob("*"))
    updated: list[str] = []
    alerts: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="hotfix_") as tmp:
        old_dir, new_dir = Path(tmp) / "old", Path(tmp) / "new"
        for root in CACHE_ROOTS:
            (old_dir / root).mkdir(parents=True)
            (new_dir / root).mkdir(parents=True)
        compared: list[str] = []
        for rel, raw in files:
            dest = (mirror_dir / rel).resolve()
            if ".." in rel.split("/") or not rel.startswith(CACHE_ROOTS) or not dest.is_relative_to(mirror_dir.resolve()):
                continue
            if dest.is_file() and dest.stat().st_size == len(raw) and dest.read_bytes() == raw:
                continue
            if has_baseline and not _is_on_cdn(config, rel, raw):
                shipped = base_dir / rel if base_dir else None
                previous = dest if dest.is_file() else shipped
                if previous and previous.is_file():
                    if previous.read_bytes() != raw:
                        compared.append(rel)
                    _write(old_dir / rel, previous.read_bytes())
                else:
                    compared.append(rel)
                _write(new_dir / rel, raw)
            _write(dest, raw)
            updated.append(rel)
        if compared:
            origin = ContentOrigin(HOTFIX_SOURCE, "a live hotfix", "")
            alerts = diff_content_trees(config, db, old_dir, new_dir, origin, items_bundle)["alerts"]
            names = ", ".join(Path(rel).name for rel in compared[:8])
            more = f" (+{len(compared) - 8} more)" if len(compared) > 8 else ""
            alerts.append({
                "severity": "UPDATE",
                "category": "HOTFIX",
                "title": f"Live Hotfix: {len(compared)} File(s) Changed",
                "summary": f"Growtopia changed {names}{more} without a client update.",
                "payload": {"count": len(compared), "files": ", ".join(compared[:20])},
            })
    return {"updated": updated, "alerts": alerts}
