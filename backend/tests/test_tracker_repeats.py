"""Tests that trackers do not repeat alerts or downloads for unchanged data."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.trackers import client_extractor, scheduler
from gtdumper.trackers.cdn_hunter import _is_cached_copy_current

INSTALLER_MODIFIED = "Tue, 01 Dec 2026 10:00:00 GMT"


def _snapshot(maintenance: bool, players: int) -> dict:
    return {
        "server_data": {"growtopia1": {"ok": True, "server": "game.test", "port": 1, "maint_active": maintenance}},
        "detail": {"ok": players > 0, "online_user": players},
        "stores": {},
    }


def test_blocked_polls_alert_once() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None)
        cfg.ensure_dirs()
        db = Database(cfg.db_path)
        hub = scheduler.IntelligenceHub(cfg, db)
        polls = iter([_snapshot(False, 5000), _snapshot(True, 0), _snapshot(True, 0), _snapshot(True, 0)])

        async def next_poll(_config: Config) -> dict:
            return next(polls)

        async def run() -> None:
            for _ in range(4):
                await hub.run_telemetry_poll()

        with patch.object(scheduler, "collect_full_telemetry", next_poll):
            asyncio.run(run())
        started = [e for e in db.list_events(limit=50) if "Maintenance STARTED" in e["title"]]
        db.close()
        assert len(started) == 1, started


def test_cached_cdn_copy() -> None:
    unchanged = {"changed": False, "previous": {"last_modified": INSTALLER_MODIFIED}}
    replaced = {"changed": True, "previous": {"last_modified": "Mon, 02 Nov 2026 10:00:00 GMT"}}
    with tempfile.TemporaryDirectory() as td:
        cached = Path(td) / "sheet.rttex"
        assert not _is_cached_copy_current(cached, INSTALLER_MODIFIED, unchanged)
        cached.write_bytes(b"x")
        modified_at = 1796119200
        os.utime(cached, (modified_at + 60, modified_at + 60))
        assert _is_cached_copy_current(cached, INSTALLER_MODIFIED, unchanged)
        assert not _is_cached_copy_current(cached, INSTALLER_MODIFIED, replaced)
        os.utime(cached, (modified_at - 60, modified_at - 60))
        assert not _is_cached_copy_current(cached, INSTALLER_MODIFIED, unchanged)
        assert not _is_cached_copy_current(cached, "", {"changed": True, "previous": None})


class _FakeInstallerSession:
    def __init__(self, **_kwargs: object) -> None:
        self.status = 200
        self.headers = {"Content-Length": "200000000", "Last-Modified": INSTALLER_MODIFIED}

    async def __aenter__(self) -> "_FakeInstallerSession":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def head(self, _url: str, **_kwargs: object) -> "_FakeInstallerSession":
        return self


def _count_installer_downloads(download_ok: bool) -> int:
    downloads: list[str] = []

    async def download(_session: object, url: str, *_args: object) -> tuple[bool, int, str]:
        downloads.append(url)
        return download_ok, 1, "sha"

    def broken_unpack(*_args: object) -> dict:
        raise RuntimeError("cannot unpack")

    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None)
        cfg.ensure_dirs()
        db = Database(cfg.db_path)
        client_extractor._unextractable_installers.clear()
        with (
            patch.object(client_extractor, "find_7z_binary", lambda: "7z"),
            patch.object(client_extractor.aiohttp, "ClientSession", _FakeInstallerSession),
            patch.object(client_extractor, "_stream_download", download),
            patch.object(client_extractor, "unpack_archive_to_baseline", broken_unpack),
        ):
            for _ in range(2):
                asyncio.run(client_extractor.sync_bucket_client_baseline(cfg, db, "b1"))
        client_extractor._unextractable_installers.clear()
        db.close()
    return len(downloads)


def test_broken_installer_is_not_downloaded_again() -> None:
    assert _count_installer_downloads(download_ok=True) == 2
    assert _count_installer_downloads(download_ok=False) == 4


if __name__ == "__main__":
    test_blocked_polls_alert_once()
    test_cached_cdn_copy()
    test_broken_installer_is_not_downloaded_again()
    print("PASS: no repeated alerts or downloads for unchanged data")
