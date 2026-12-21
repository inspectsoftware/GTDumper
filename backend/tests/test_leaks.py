"""Tests that a leaked sprite is listed once, marked when it ships, and grouped with related leaks."""

from __future__ import annotations

import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts.leaks import (
    UNRELEASED,
    collect_leaks,
    count_leaks,
    filter_leaks,
    first_sightings,
    group_probable_items,
)
from gtdumper.db import Database
from gtdumper.parsers.gamedata import parse_renderer_xml

DAY_S = 86400
WINGS_XML = """<ItemRenderer><Data>
<Sprite name="s" fileName="game/player_cosmetics4.rttex" textureSize="32" frame="1,0"/>
<Sprite name="fx" fileName="game/particles_large19.rttex" textureSize="64" frame="0,0"/>
<Animations><SpriteAnimation name="a" sprite="s" animTime="200"><Frame>1,0</Frame><Frame>2,0</Frame></SpriteAnimation></Animations>
<Sounds><Sound file="audio/frost_howl.wav"/></Sounds>
</Data></ItemRenderer>"""


@contextmanager
def temp_db() -> Iterator[tuple[Database, Path]]:
    with tempfile.TemporaryDirectory() as td:
        db = Database(Path(td) / "t.db")
        try:
            yield db, Path(td)
        finally:
            db.close()


def cell(sheet: str, tx: int, ty: int = 0, pixels: int = 90, size: int = 32, cls: str = UNRELEASED) -> dict[str, Any]:
    return {
        "sheet_name": sheet, "tx": tx, "ty": ty, "cell_size": size, "classification": cls,
        "changed_pixels": pixels, "old_non_empty_pixels": 0, "new_non_empty_pixels": pixels, "new_png": f"{sheet}_{tx}.png",
    }


def record(db: Database, bucket: str, cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return db.record_sprite_diffs(bucket, {"changes": cells, "old_sha256": f"old-{bucket}", "new_sha256": f"new-{bucket}"})


def add_item(db: Database, iid: int, name: str, sheet: str, tx: int, renderer: str = "", is_null: int = 0) -> None:
    columns = [r[1] for r in db._conn.execute("PRAGMA table_info(items)")]
    values: dict[str, Any] = {c: 0 for c in columns} | {
        "id": iid, "name": name, "texture": sheet, "texture_x": tx, "texture_y": 0, "renderer_file": renderer,
        "extra_file": "", "info": "", "hit_fx_name": "", "tier": "", "is_null": is_null, "full_json": "{}",
    }
    db._conn.execute(f"INSERT INTO items VALUES({','.join('?' * len(columns))})", [values[c] for c in columns])


def test_duplicates_and_icons_are_one_leak() -> None:
    with temp_db() as (db, _):
        first = record(db, "b1", [cell("player_cosmetics4.rttex", 1), cell("player_cosmetics4_icon.rttex", 1)])
        second = record(db, "b2", [cell("player_cosmetics4.rttex", 1), cell("player_cosmetics4.rttex", 5)])
        redrawn = record(db, "b3", [cell("player_cosmetics4.rttex", 1, pixels=140)])
        merged = sorted((leak["tx"], leak["sightings"], leak["has_icon"]) for leak in collect_leaks(db))
        assert merged == [(1, 4, True), (5, 1, False)]
        assert [c["sheet_name"] for c in first_sightings(db, first)] == ["player_cosmetics4.rttex"]
        assert [c["tx"] for c in first_sightings(db, second)] == [5]
        assert len(first_sightings(db, redrawn)) == 1, "new art on a known cell is news"


def test_released_leaks_name_the_item_and_the_wait() -> None:
    with temp_db() as (db, td):
        record(db, "b1", [cell("tiles_page18.rttex", 3), cell("player_cosmetics4.rttex", 2),
                          cell("particles_large19.rttex", 0, size=64), cell("tiles_page18.rttex", 9)])
        add_item(db, 100, "Snow Globe", "tiles_page18.rttex", 3)
        add_item(db, 102, "Frost Wings", "player_cosmetics4.rttex", 30, renderer="FrostWings.xml")
        add_item(db, 104, "null_item104", "tiles_page18.rttex", 9, is_null=1)
        db.record_item_diffs(None, 1, {"added": [{"id": 100, "change_type": "ADDED", "name": "Snow Globe"}]})
        db._conn.execute("UPDATE sprite_diffs SET created_at = created_at - ?", (3 * DAY_S,))
        xml = td / "FrostWings.xml"
        xml.write_text(WINGS_XML, encoding="utf-8")
        leaks = {(leak["sheet_name"], leak["tx"]): leak for leak in collect_leaks(db, {"renderers": {"ItemRenderers": [parse_renderer_xml(xml)]}})}
        assert leaks["tiles_page18.rttex", 3]["status_label"] == "released as Snow Globe, 3 days later"
        assert leaks["player_cosmetics4.rttex", 2]["status_label"] == "used by Frost Wings", "animation frames ship with the item"
        assert leaks["particles_large19.rttex", 0]["status"] == "RELEASED"
        open_leak = leaks["tiles_page18.rttex", 9]
        assert open_leak["status"] == "UNRELEASED" and open_leak["reserved_id"] == 104
        counts = count_leaks(list(leaks.values()))
        assert (counts["unreleased"], counts["released"]) == (1, 3), counts


def check_tile_cells(scanned_days_ago: float) -> None:
    with temp_db() as (db, _):
        sheet = "tiles_page18.rttex"
        record(db, "b1", [cell(sheet, x, y) for y in (0, 1) for x in range(8)] + [cell(sheet, x) for x in (8, 9, 10, 20, 21)])
        db._conn.execute("UPDATE sprite_diffs SET created_at = created_at - ?", (scanned_days_ago * DAY_S,))
        record(db, "b2", [cell(sheet, 11)])
        for iid, name, tx, spread, action in ((100, "Snowy Wall", 0, 5, 17), (102, "Fireplace", 8, 1, 122), (104, "Star", 20, 1, 17)):
            add_item(db, iid, name, sheet, tx)
            db._conn.execute("UPDATE items SET spread_type = ?, action_type = ? WHERE id = ?", (spread, action, iid))
            db._conn.execute(
                "INSERT INTO item_diffs (item_id, change_type, item_name, changes_json, created_at) VALUES (?, 'ADDED', ?, '{}', strftime('%s','now') - 172800)",
                (iid, name),
            )
        used_by = {(leak["tx"], leak["ty"]): (leak["released_item"] or {}).get("name") for leak in collect_leaks(db)}
        assert {used_by[(x, y)] for y in (0, 1) for x in range(8)} == {"Snowy Wall"}
        assert {used_by[(x, 0)] for x in (8, 9, 10)} == {"Fireplace"}
        assert used_by[(20, 0)] == "Star"
        assert used_by[(21, 0)] is None, "a plain block has one cell, so its neighbour is a separate leak"
        assert used_by[(11, 0)] is None, "art that appeared long after the release is a new leak"


def test_wall_edges_and_frames_belong_to_the_released_tile() -> None:
    check_tile_cells(scanned_days_ago=3)


def test_art_scanned_just_after_the_items_arrive_still_counts() -> None:
    check_tile_cells(scanned_days_ago=1.9)


def test_particles_are_counted_apart() -> None:
    with temp_db() as (db, _):
        record(db, "b1", [cell("particles12.rttex", 1), cell("tiles_page18.rttex", 1)])
        leaks = collect_leaks(db)
        assert count_leaks(leaks)["unreleased"] == 1 and count_leaks(leaks)["particles"] == 1
        assert [leak["kind"] for leak in filter_leaks(leaks, kind="SPRITE")] == ["TILE"]


def test_related_leaks_become_one_probable_item() -> None:
    with temp_db() as (db, td):
        record(db, "b1", [cell("player_cosmetics4.rttex", 1), cell("player_cosmetics4_icon.rttex", 1),
                          cell("player_cosmetics4.rttex", 2), cell("particles_large19.rttex", 0, size=64),
                          cell("tiles_page18.rttex", 7)])
        xml = td / "FrostHowlWings.xml"
        xml.write_text(WINGS_XML, encoding="utf-8")
        parsed = parse_renderer_xml(xml)
        db.record_gamedata_diff("hotfix", "ItemRenderers", "GameData/ItemRenderers/FrostHowlWings.xml", "ADDED", "new", parsed, "+x")
        groups = group_probable_items(db, {"renderers": {"ItemRenderers": [parsed]}})
        assert [g["name"] for g in groups] == ["Frost Howl Wings", "Unnamed block or consumable (7,0)"], groups
        best = groups[0]
        assert (len(best["cells"]), len(best["effect_cells"])) == (2, 1)
        assert best["evidence"]["sound"] == ["audio/frost_howl.wav"]
        assert best["confidence_label"] == "high" and groups[1]["confidence_label"] == "low"


if __name__ == "__main__":
    test_duplicates_and_icons_are_one_leak()
    test_released_leaks_name_the_item_and_the_wait()
    test_wall_edges_and_frames_belong_to_the_released_tile()
    test_art_scanned_just_after_the_items_arrive_still_counts()
    test_particles_are_counted_apart()
    test_related_leaks_become_one_probable_item()
    print("PASS: leaks merge, resolve to released items and group into probable items")
