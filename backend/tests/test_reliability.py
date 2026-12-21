"""Tests hotfix diffs, quiet-tracker alerts, store alerts, the 24h series, backups and cleanup."""

from __future__ import annotations

import asyncio
import gzip
import io
import sqlite3
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper import maintenance
from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.trackers.health import SOURCES, HealthMonitor
from gtdumper.trackers.scheduler import IntelligenceHub
from gtdumper.trackers.telemetry import diff_telemetry, merge_telemetry_fallback

FLAGS = "GameData/Configs/FeatureEnableFlags.yaml"
DAY_S = 86400


@contextmanager
def temp_hub() -> Iterator[tuple[IntelligenceHub, Config, Database]]:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None)
        cfg.ensure_dirs()
        db = Database(cfg.db_path)
        try:
            yield IntelligenceHub(cfg, db), cfg, db
        finally:
            db.close()


def bundle(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


def test_hotfix_changes_are_diffed_and_announced_once() -> None:
    with temp_hub() as (hub, _cfg, db):
        def push(files: dict[str, str]) -> dict:
            return asyncio.run(hub.ingest_cache_upload(bundle(files)))

        assert push({FLAGS: "A: 'true'\n"})["alerts"] == [], "the first push is the baseline"
        assert push({FLAGS: "A: 'true'\n"})["updated_count"] == 0
        changed = push({FLAGS: "A: 'true'\nWinterBoss: 'true'\n", "GameData/UI/Boss.rml": '<div data-model="BossModel"></div>'})
        assert any("Live Hotfix: 2 File(s)" in t for t in changed["alerts"]), changed
        diffs = {d["asset_path"]: d for d in db.list_gamedata_diffs()}
        assert "+WinterBoss: 'true'" in diffs[FLAGS]["unified_diff"] and diffs[FLAGS]["source"] == "hotfix"
        assert diffs["GameData/UI/Boss.rml"]["change_type"] == "ADDED"
        assert len([e for e in db.list_events() if e["category"] == "HOTFIX"]) == 1
        push({"../evil.txt": "x", "GameData/../../evil.txt": "x"})
        assert not list(hub.config.data_dir.rglob("evil.txt"))


def test_hotfix_already_seen_on_the_cdn_is_not_news() -> None:
    with temp_hub() as (hub, cfg, db):
        asyncio.run(hub.ingest_cache_upload(bundle({FLAGS: "A: 1\n"})))
        copy = cfg.snapshots_dir / "cdn" / "b1" / "cache" / FLAGS
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"A: 2\n")
        assert asyncio.run(hub.ingest_cache_upload(bundle({FLAGS: "A: 2\n"})))["alerts"] == []
        assert not db.list_gamedata_diffs()


def test_quiet_and_recovered_sources_alert_once() -> None:
    with temp_hub() as (_hub, _cfg, db):
        start = time.time()
        health = HealthMonitor(db, started_at=start)
        limit = SOURCES["pusher"].quiet_after_s
        assert health.check(now=start + 10 * limit) == [], "a source that never delivered is not missing"
        health.mark_ok("pusher", start)
        assert health.check(now=start + limit - 5) == []
        quiet = health.check(now=start + limit + 5)
        assert [a["title"] for a in quiet] == ["PC pusher Went Quiet"]
        assert health.check(now=start + 2 * limit) == []
        restarted = HealthMonitor(db, started_at=start + 3 * limit)
        assert restarted.check(now=start + 3 * limit + 5) == [], "a restart is not a recovery"
        restarted.mark_ok("pusher", start + 3 * limit + 10)
        back = restarted.check(now=start + 3 * limit + 20)
        assert [a["title"] for a in back] == ["PC pusher Is Back"] and "60 min" in back[0]["summary"], back
        assert restarted.check(now=start + 3 * limit + 30) == []
        assert restarted.check({"pusher"}, now=start + 9 * limit) == [], "a switched-off tracker is not quiet"


def test_android_and_macos_updates_alert() -> None:
    def snap(android: dict, mac: str, win: str = "b1") -> dict:
        return {"stores": {"android": {"ok": True, **android}, "macos": {"ok": True, "cdn_bucket": mac},
                           "windows": {"ok": True, "cdn_bucket": win}}}

    old = snap({"version": "5.63", "updated_on": "Dec 1"}, "b1")
    titles = [(a["severity"], a["title"]) for a in diff_telemetry(old, snap({"version": "5.64", "updated_on": "Dec 9"}, "b2"))]
    assert titles == [("CRITICAL", "New Android Client Released: v5.64"), ("CRITICAL", "New macOS Installer CDN Bucket: b2")], titles
    hidden = merge_telemetry_fallback(old, snap({"version": "", "updated_on": "Dec 1"}, "b1"))
    assert hidden["stores"]["android"]["version"] == "5.63" and not diff_telemetry(old, hidden)
    follow = diff_telemetry(snap({}, "b1", "b2"), snap({}, "b2", "b2"))
    assert [a["severity"] for a in follow] == ["UPDATE"], "the Windows build was already announced"


def _telemetry(db: Database, at: float, players: int) -> None:
    db.record_telemetry({"detail": {"online_user": players}})
    db._conn.execute("UPDATE telemetry_logs SET created_at = ? WHERE id = (SELECT MAX(id) FROM telemetry_logs)", (at,))


def test_player_series_covers_the_whole_day() -> None:
    with temp_hub() as (_hub, _cfg, db):
        now = time.time()
        for minute in range(0, 30 * 60, 2):
            _telemetry(db, now - minute * 60, 1000 + minute)
        series = db.telemetry_series(hours=24, points=288, now=now)
        assert 280 <= len(series) <= 289, len(series)
        assert series[0]["created_at"] > now - 400 and series[-1]["created_at"] < now - 23.8 * 3600


def test_backup_then_cleanup() -> None:
    with temp_hub() as (_hub, cfg, db):
        now = time.time()
        for minute in range(120):
            _telemetry(db, now - 10 * DAY_S - minute * 60, 1000)
        _telemetry(db, now, 2000)
        for bucket in ("live", "old", "b2", "b3", "b4", "b5"):
            db.upsert_cdn_bucket(bucket, "", "LIVE", is_live_installer=bucket == "live")
        db._conn.execute("UPDATE cdn_buckets SET last_checked_at = 1, first_seen_at = 1 WHERE bucket_id = 'old'")
        kept, stale = (cfg.snapshots_dir / "cdn" / b / "cache" / "x.bin" for b in ("live", "old"))
        import os
        for path in (kept, stale):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"x" * 100)
            os.utime(path, (now - 90 * DAY_S,) * 2)
        change = {"sheet_name": "a.rttex", "tx": 0, "ty": 0, "cell_size": 32, "classification": "NEW_SPRITE", "changed_pixels": 1,
                  "old_non_empty_pixels": 0, "new_non_empty_pixels": 1, "old_png": "diffs/a/o.png", "new_png": "diffs/a/n.png",
                  "diff_png": "diffs/a/d.png", "side_by_side_png": "diffs/a/s.png"}
        db.record_sprite_diffs("old", {"changes": [change]})
        db._conn.execute("UPDATE sprite_diffs SET created_at = ?", (now - 90 * DAY_S,))
        (cfg.renders_dir / "diffs" / "a").mkdir()
        for name in ("o", "n", "d", "s", "sheet_old", "sheet_new"):
            (cfg.renders_dir / "diffs" / "a" / f"{name}.png").write_bytes(b"p")

        assert maintenance.is_due(db, now)
        report = maintenance.run_maintenance(cfg, db, now)
        assert not maintenance.is_due(db, now + 60)
        assert kept.exists() and not stale.exists(), report
        assert [p.name for p in (cfg.renders_dir / "diffs" / "a").iterdir()] == ["n.png"]
        assert db.list_sprite_diffs()[0]["side_by_side_png"] == "" and db.list_sprite_diffs()[0]["new_png"]
        assert 2 <= db._conn.execute("SELECT COUNT(*) FROM telemetry_logs").fetchone()[0] <= 4

        packed = maintenance.backups_dir(cfg) / report["backup"]
        restored = cfg.data_dir / "restored.db"
        restored.write_bytes(gzip.decompress(packed.read_bytes()))
        copy = sqlite3.connect(restored)
        assert copy.execute("SELECT COUNT(*) FROM telemetry_logs").fetchone()[0] == 121, "the backup precedes the cleanup"
        copy.close()


def test_nothing_is_deleted_when_the_backup_fails() -> None:
    with temp_hub() as (_hub, cfg, db):
        stale = cfg.snapshots_dir / "cdn" / "old" / "x.bin"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"x")
        maintenance.backups_dir(cfg).write_text("a file where the folder should be")
        try:
            maintenance.run_maintenance(cfg, db, time.time() + 400 * DAY_S)
        except OSError:
            pass
        else:
            raise AssertionError("a failed backup must stop the cleanup")
        assert stale.exists()


if __name__ == "__main__":
    test_hotfix_changes_are_diffed_and_announced_once()
    test_hotfix_already_seen_on_the_cdn_is_not_news()
    test_quiet_and_recovered_sources_alert_once()
    test_android_and_macos_updates_alert()
    test_player_series_covers_the_whole_day()
    test_backup_then_cleanup()
    test_nothing_is_deleted_when_the_backup_fails()
    print("PASS: hotfix diffs, quiet alerts, store alerts, 24h series, backups and cleanup")
