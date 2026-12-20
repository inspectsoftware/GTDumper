"""Verification tests for Priority Intelligence Sorter & How-to-Obtain deduction engine."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datetime import date

from gtdumper.alerts.priority_sorter import (
    infer_how_to_obtain,
    infer_release_status,
    score_event,
    score_gamedata_diff,
    score_item_change,
    sort_item_release_batch,
)
from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.parsers.gamedata import scan_gamedata_root


def test_priority_sorter_real_data() -> None:
    cfg = Config()
    db = Database(cfg.db_path)
    gd = scan_gamedata_root(cfg.gt_dir) if cfg.gt_dir else {}

    # 1. Immortal item with custom XML renderer & trade-lock notice
    eye = db.get_item(16578)
    assert eye is not None
    ob_eye = infer_how_to_obtain(eye, db, gd)
    assert any("Paid Store" in m or "Immortal" in m for m in ob_eye["methods"]), ob_eye
    assert any("March 18, 2027" in n for n in ob_eye["notes"]), ob_eye
    sc_eye = score_item_change({"id": 1, "item_id": 16578, "change_type": "ADDED", "item_name": eye["name"]}, eye, True)
    assert sc_eye["priority"] == "P0" and sc_eye["score"] == 100, sc_eye

    # 2. Seed should always be LOW (never ping on seeds!)
    seed = db.get_item(16579)
    assert seed is not None
    sc_seed = score_item_change({"id": 2, "item_id": 16579, "change_type": "ADDED", "item_name": seed["name"]}, seed, False)
    assert sc_seed["priority"] == "LOW", sc_seed

    # 3. Spliceable item should deduce exact splice recipe!
    spliced_hits = db.query_items(q="Grass", hide_seeds=True, limit=5)["items"]
    grass = next((x for x in spliced_hits if x.get("recipe_0") and x.get("recipe_1")), None)
    if grass:
        ob_g = infer_how_to_obtain(grass, db, gd)
        assert any("Splice" in m for m in ob_g["methods"]), ob_g

    # 4. Dungeon leaderboard item cross-reference!
    locksley = db.query_items(q="Hat of Locksley", hide_seeds=True, limit=5)["items"]
    if locksley:
        ob_l = infer_how_to_obtain(locksley[0], db, gd)
        assert any("Dungeon Leaderboard" in m for m in ob_l["methods"]), ob_l

    # 5. Event scoring (no double-ping on PRE_RELEASE_ITEM, no ping on meta/WotD, ping on BINARY diff & staging bucket)
    assert score_event({"severity": "LEAK", "category": "CDN_BUCKET", "title": "Discovered"})["should_ping"] is True
    assert score_event({"severity": "LEAK", "category": "PRE_RELEASE_ITEM", "title": "x"})["should_ping"] is False
    assert score_event({"severity": "UPDATE", "category": "SERVER", "title": "server_data.php `meta` Token Rotated"})["should_ping"] is False
    assert score_event({"severity": "FEATURE", "category": "BINARY", "title": "Diff", "payload": {"diff_text": "+ OnNew"}})["should_ping"] is True

    # 6. GameData scoring
    assert score_gamedata_diff({"asset_path": "GameData/ItemRenderers/NewSword.xml", "category": "ItemRenderers", "change_type": "ADDED"})["priority"] == "P0"
    assert score_gamedata_diff({"asset_path": "GameData/Configs/FeatureEnableFlags.yaml", "category": "Configs", "change_type": "MODIFIED"})["should_ping"] is True
    assert score_gamedata_diff({"asset_path": "GameData/Configs/Hints.yaml", "category": "Configs", "change_type": "MODIFIED"})["should_ping"] is False

    # 7. Batch sorting ranks Immortal / un-nulled / R999 above routine items and filters seeds
    fake_batch = [
        {"id": 10, "item_id": 16578, "change_type": "ADDED", "item_name": "Immortal Giant Eye Head"},
        {"id": 11, "item_id": 16579, "change_type": "ADDED", "item_name": "Immortal Giant Eye Head Seed"},
        {"id": 12, "item_id": 16088, "change_type": "UN_NULLED", "item_name": "Bandage Cannon"},
    ]
    ranked = sort_item_release_batch(fake_batch, db, gd)
    assert len(ranked) == 2
    assert ranked[0]["item_id"] == 16578
    assert ranked[1]["item_id"] == 16088
    assert ranked[0]["release_status"]["code"] == "RELEASED"

    # 8. Release status & projected date classification across all 4 states
    ref_day = date(2026, 12, 20)
    # Leak only (no items.dat record)
    assert infer_release_status(None, today=ref_day)["code"] == "LEAK_ONLY"
    # Reserved placeholder (null_item)
    null_it = db.get_item(16580)
    if null_it:
        assert infer_release_status(null_it, today=ref_day)["code"] == "PLACEHOLDER"
    # Projected / Pre-loaded (iCZE's Cryvern trade-lock May 1st, 2027 -> est. Jan 1, 2027!)
    cryvern = db.get_item(16608)
    if cryvern:
        st_c = infer_release_status(cryvern, today=ref_day)
        assert st_c["code"] == "PROJECTED", st_c
        assert "Jan 01, 2027" in st_c["projected"], st_c
    # Released / Live (Immortal Giant Eye Head trade-lock March 18th, 2027 -> est. Nov 18, 2026)
    st_eye = infer_release_status(eye, today=ref_day)
    assert st_eye["code"] == "RELEASED", st_eye
    # Explicit future month/year in text
    future_pass = {"id": 99999, "name": "Test Pass Item", "info": "Royal Grow Pass of February 2027!", "flag_names": []}
    st_fp = infer_release_status(future_pass, today=ref_day)
    assert st_fp["code"] == "PROJECTED" and "February 2027" in st_fp["projected"], st_fp

    db.close()
    print("PASS: priority sorter, release status projection, how-to-obtain & anti-noise filtering verified!")


if __name__ == "__main__":
    test_priority_sorter_real_data()
