"""Unit & integration tests for the autonomous CDN client extractor & full-build differ."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.parsers.binary_diff import analyze_binary_bytes
from gtdumper.trackers.client_extractor import diff_extracted_baselines, latest_extracted_baseline
from gtdumper.trackers.local_watcher import LocalGrowtopiaEngine


def _make_baseline(root: Path, variant: str) -> None:
    (root / "GameData" / "Configs").mkdir(parents=True)
    (root / "GameData" / "Localization").mkdir(parents=True)
    (root / "GameData" / "ItemRenderers").mkdir(parents=True)
    (root / "GameData" / "UI" / "Windows" / "Auction").mkdir(parents=True)
    (root / "game").mkdir(parents=True)
    (root / "interface").mkdir(parents=True)

    if variant == "old":
        (root / "GameData" / "Configs" / "FeatureEnableFlags.yaml").write_text("EnableNewFTUE: 'true'\n", encoding="utf-8")
        (root / "GameData" / "Localization" / "Localization.xml").write_text(
            '<Resources><String id="[HELLO]">Hi</String></Resources>', encoding="utf-8"
        )
    else:
        (root / "GameData" / "Configs" / "FeatureEnableFlags.yaml").write_text(
            "EnableNewFTUE: 'true'\nEnableWinterBoss: 'true'\n", encoding="utf-8"
        )
        (root / "GameData" / "Localization" / "Localization.xml").write_text(
            '<Resources><String id="[HELLO]">Hi</String><String id="[WINTER_BOSS]">Frost King</String></Resources>',
            encoding="utf-8",
        )
        (root / "GameData" / "ItemRenderers" / "FrostCrown.xml").write_text(
            '<ItemRenderer><Data><Sprite name="s_hat" fileName="game/player_cosmetics4.rttex" frame="1,2"/></Data></ItemRenderer>',
            encoding="utf-8",
        )
        (root / "GameData" / "UI" / "Windows" / "Auction" / "WinterBoss.rml").write_text(
            '<rml><head><title>WinterBoss</title></head><body><div data-model="WinterBossModel" data-event-click="ClaimReward()"></div></body></rml>',
            encoding="utf-8",
        )


def test_full_baseline_diff_and_fallback() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        cfg = Config(root_dir=base, gt_dir=None)
        cfg.ensure_dirs()
        db = Database(cfg.db_path)

        old_dir = cfg.data_dir / "client_baselines" / "0171220264"
        new_dir = cfg.data_dir / "client_baselines" / "0241220264"
        _make_baseline(old_dir, "old")
        _make_baseline(new_dir, "new")

        old_bin = analyze_binary_bytes(
            b"\xcf\xfa\xed\xfe" + b"\x00" * 32 + b"OnDialogRequest\x00ITEM_ID_DIRT\x00", "Growtopia"
        )
        new_bin = analyze_binary_bytes(
            b"\xcf\xfa\xed\xfe"
            + b"\x00" * 32
            + b"OnDialogRequest\x00OnWinterBossSpawn\x00ITEM_ID_DIRT\x00ITEM_ID_FROST_CROWN\x00action|winter_boss\x00",
            "Growtopia",
        )

        res = diff_extracted_baselines(
            cfg, db, old_dir, new_dir, "0171220264", "0241220264", old_bin, new_bin, items_bundle=None
        )
        assert res["gamedata_diffs_recorded"] >= 4, f"Expected >=4 GameData diffs, got {res}"
        assert res["binary_diff_summary"]["on_rpcs"]["added"] == 1
        assert res["binary_diff_summary"]["item_ids"]["added"] == 1
        assert res["binary_diff_summary"]["action_cmds"]["added"] == 1

        bin_alerts = [a for a in res["alerts"] if a["category"] == "BINARY"]
        assert len(bin_alerts) == 2  # Mach-O binary code diff + New RmlUi C++ model alert!
        assert "OnWinterBossSpawn" in bin_alerts[0]["payload"]["diff_text"]
        assert "ITEM_ID_FROST_CROWN" in bin_alerts[0]["payload"]["diff_text"]
        assert "WinterBossModel" in bin_alerts[1]["summary"]

        # Verify LocalGrowtopiaEngine falls back to extracted baseline when gt_dir is None
        latest = latest_extracted_baseline(cfg)
        assert latest in (old_dir, new_dir)
        local = LocalGrowtopiaEngine(cfg, db)
        sync_res = local.sync_local()
        assert sync_res["ok"] is True
        assert local.gamedata_snapshot["counts"]["configs"] >= 1

        # Verify dedupe: running the exact same diff again inserts 0 duplicate gamedata_diffs
        res2 = diff_extracted_baselines(
            cfg, db, old_dir, new_dir, "0171220264", "0241220264", old_bin, new_bin, items_bundle=None
        )
        assert res2["gamedata_diffs_recorded"] == 0

        db.close()
        print("PASS: autonomous client extractor full-build diff, binary diff, RmlUi & fallback verified!")


if __name__ == "__main__":
    test_full_baseline_diff_and_fallback()
