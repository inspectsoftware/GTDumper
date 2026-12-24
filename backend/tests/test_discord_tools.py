"""Tests watchlists, autocomplete, paging, compare, recaps and health routing in the Discord bot."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import fields
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from test_discord_feed import INFO, PRIORITY, STATUS, feed_bot
from test_leaks import add_item, cell, record

from gtdumper.alerts.discord_bot import COMMANDS, MAX_CUSTOM_ID, add_pager, page_of, read_page_id
from gtdumper.alerts.recap import SETTLE_S, STALE_S, due_recap
from gtdumper.alerts.watches import WatchError, add_watch
from gtdumper.parsers.items_dat import ItemRecord, ItemsDatBundle
from gtdumper.trackers import versions


class Recorder:
    """Stands in for Discord and keeps every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, Any]] = []

    async def __call__(self, method: str, path: str, payload: Any = None, files: Any = None) -> Any:
        self.calls.append((method, path, payload, files))
        return {"id": "1", "channel_id": "c"}


def interaction(kind: int, data: dict[str, Any], user: str = "7") -> dict[str, Any]:
    return {"id": "i", "token": "t", "type": kind, "data": data, "channel_id": "chan", "member": {"user": {"id": user}}}


def test_watch_pings_only_that_person_once() -> None:
    with feed_bot() as (bot, discord, db):
        asyncio.run(bot.setup())
        db.record_item_diffs(None, 1, {"added": [{"id": 1, "change_type": "ADDED", "name": "Old Wings", "item": {"id": 1, "name": "Old Wings"}}]})
        asyncio.run(bot.flush())
        add_watch(db, "7", "chan", "Wings")
        add_watch(db, "8", "chan", "#502")
        add_watch(db, "9", "other", "tiles_page18.rttex")
        discord.sent.clear()
        db.record_item_diffs(None, 2, {"added": [
            {"id": 500, "change_type": "ADDED", "name": "Frost Wings", "item": {"id": 500, "name": "Frost Wings"}},
            {"id": 502, "change_type": "ADDED", "name": "Hat", "item": {"id": 502, "name": "Hat"}},
        ]})
        record(db, "b1", [cell("tiles_page18.rttex", 3), cell("tiles_page17.rttex", 3)])
        asyncio.run(bot.flush())
        asyncio.run(bot.flush())
        pings = {p["allowed_mentions"]["users"][0]: (c, p) for c, p, _ in discord.sent if "watchlist" in p.get("content", "")}
        assert set(pings) == {"7", "8", "9"} and pings["9"][0] == "other", discord.sent
        assert "Frost Wings" in pings["7"][1]["content"] and "Old Wings" not in pings["7"][1]["content"]
        assert "Hat" in pings["8"][1]["content"] and "tiles_page17" not in pings["9"][1]["content"]
        assert all(p["allowed_mentions"]["parse"] == [] for _, p in pings.values())
        assert sum("watchlist" in p.get("content", "") for _, p, _ in discord.sent) == 3


def test_watch_commands_are_private_and_validated() -> None:
    with feed_bot() as (bot, _discord, db):
        calls = Recorder()
        bot.api, bot.app_id = calls, "app"

        def run(name: str, **opts: str) -> str:
            calls.calls.clear()
            data = {"name": name, "options": [{"name": k, "value": v} for k, v in opts.items()]}
            asyncio.run(bot.on_interaction(interaction(2, data)))
            assert calls.calls[0][2] == {"type": 5, "data": {"flags": 64}}
            return calls.calls[-1][2]["content"]

        assert "Watching `frost wings`" in run("watch", term="Frost  Wings")
        assert "3 characters" in run("watch", term="a")
        assert "frost wings" in run("watches")
        assert "Stopped" in run("unwatch", term="frost wings") and "not watching" in run("unwatch", term="frost wings")
        for n in range(25):
            add_watch(db, "7", "c", f"term{n}")
        try:
            add_watch(db, "7", "c", "one more")
        except WatchError:
            pass
        else:
            raise AssertionError("the watch limit was ignored")


def test_autocomplete_answers_in_discord_limits() -> None:
    with feed_bot() as (bot, _discord, db):
        for i in range(40):
            add_item(db, 1000 + i * 2, f"Frost Item {i}", "tiles_page18.rttex", i)
        add_item(db, 9, "100% Wool_Hat", "player_hat.rttex", 1)
        calls = Recorder()
        bot.api = calls

        def suggest(command: str, option: str, typed: str) -> list[dict[str, str]]:
            data = {"name": command, "options": [{"name": option, "value": typed, "focused": True}]}
            asyncio.run(bot.on_interaction(interaction(4, data)))
            reply = calls.calls[-1][2]
            assert reply["type"] == 8 and len(reply["data"]["choices"]) <= 25
            assert all(len(c["name"]) <= 100 and len(c["value"]) <= 100 for c in reply["data"]["choices"])
            return reply["data"]["choices"]

        assert len(suggest("item", "query", "frost")) == 25
        assert suggest("item", "query", "1004")[0]["value"] == "1004"
        assert [c["value"] for c in suggest("item", "query", "0% wool_h")] == ["9"]
        assert suggest("item", "query", "%%") == []
        assert suggest("wear", "items", "1000, wool")[0]["value"] == "1000, 9"
        assert [c["value"] for c in suggest("sheet", "name", "page18")] == ["tiles_page18"]
        add_watch(db, "7", "c", "mine")
        add_watch(db, "8", "c", "minecart")
        assert [c["value"] for c in suggest("unwatch", "term", "mi")] == ["mine"]


def test_pages_travel_in_the_button_id() -> None:
    assert page_of(list(range(7)), 9, 3) == ([6], 3, 3) and page_of([], 1, 3) == ([], 1, 1)
    payload = add_pager({}, "leaks", {"sheet": "tiles_page18", "show": "released", "count": 6}, 2, 3)
    row = payload["components"][0]["components"]
    assert [b["disabled"] for b in row] == [False, True, False]
    assert len({b["custom_id"] for b in row}) == 3 and all(len(b["custom_id"]) <= MAX_CUSTOM_ID for b in row)
    command, opts = read_page_id(row[2]["custom_id"])
    assert command == "leaks" and opts["page"] == "3" and opts["sheet"] == "tiles_page18"


def test_leaks_page_through_by_button() -> None:
    with feed_bot() as (bot, _discord, db):
        folder = bot.config.renders_dir / "diffs"
        folder.mkdir(parents=True, exist_ok=True)
        cells = []
        for i in range(8):
            Image.new("RGBA", (32, 32), (i * 20, 0, 0, 255)).save(folder / f"{i}.png")
            cells.append(cell("tiles_page18.rttex", i) | {"new_png": f"diffs/{i}.png"})
        record(db, "b1", cells)
        record(db, "b2", cells)
        calls = Recorder()
        bot.api, bot.app_id = calls, "app"
        asyncio.run(bot.on_interaction(interaction(2, {"name": "leaks", "options": []})))
        first = calls.calls[-1][2]
        assert "**8 unreleased" in first["content"] and len(first["embeds"]) == 6
        next_id = first["components"][0]["components"][2]["custom_id"]
        calls.calls.clear()
        asyncio.run(bot.on_interaction(interaction(3, {"custom_id": next_id})))
        assert calls.calls[0][2] == {"type": 6}
        method, _path, second, files = calls.calls[-1]
        assert method == "PATCH" and len(second["embeds"]) == 2
        assert [a["filename"] for a in second["attachments"]] == [f[0] for f in files], "old pictures must be dropped"
        grouped, _files = asyncio.run(bot.run_command("leaks", {"show": "items"}, {}))
        assert "8 probable" in grouped["content"] and grouped["components"]


def test_health_alerts_ping_only_the_owner() -> None:
    with feed_bot() as (bot, discord, db):
        bot.config.discord_ping_user_id = "42"
        asyncio.run(bot.setup())
        db.add_event("CRITICAL", "TRACKER_HEALTH", "PC pusher Went Quiet", "No data for 20 min", {})
        asyncio.run(bot.flush())
        assert discord.count(PRIORITY) == 0 and discord.count(STATUS) == 1 and discord.count(INFO) == 0
        assert discord.sent[0][1]["allowed_mentions"] == {"parse": [], "users": ["42"]}


def test_every_command_fits_discord_limits() -> None:
    assert len({c["name"] for c in COMMANDS}) == len(COMMANDS) <= 100
    for command in COMMANDS:
        assert len(command["description"]) <= 100, command["name"]
        required = [bool(o.get("required")) for o in command.get("options", [])]
        assert required == sorted(required, reverse=True), command["name"]
        for option in command.get("options", []):
            assert len(option["description"]) <= 100 and not ("choices" in option and option.get("autocomplete"))


def _bundle(path: Path) -> ItemsDatBundle:
    """Reads `id=name` lines, so a test version is a readable text file."""
    by_id = {}
    for line in path.read_text().splitlines():
        iid, name = line.split("=")
        blank = {f.name: "" if f.type == "str" else 0 for f in fields(ItemRecord)}
        by_id[int(iid)] = ItemRecord(**blank | {"id": int(iid), "name": name})
    return ItemsDatBundle(27, len(by_id), path.name, 0, 0, 0, list(by_id.values()), by_id)


def _archive_two_versions(bot: Any, db: Any) -> None:
    for label, names, age in (("old", {0: "Dirt", 2: "Rock"}, 9000), ("new", {0: "Dirt", 2: "Big Rock", 4: "Frost Wings"}, 4000)):
        path = bot.config.snapshots_dir / "items" / f"{label}.dat"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(f"{iid}={name}" for iid, name in names.items()))
        db._conn.execute(
            "INSERT INTO snapshots(kind, label, source, sha256, item_count, version, file_path, created_at) VALUES('items_dat',?,'t',?,?,27,?,?)",
            (label, label, len(names), f"C:\\moved\\{label}.dat", time.time() - age),
        )


def test_compare_and_recap_two_versions() -> None:
    real_parse = versions.parse_items_dat
    versions.parse_items_dat = _bundle
    try:
        with feed_bot() as (bot, _discord, db):
            assert "nothing to compare" in asyncio.run(bot.run_command("compare", {}, {}))[0]["content"]
            _archive_two_versions(bot, db)
            payload, _files = asyncio.run(bot.run_command("compare", {}, {}))
            text = payload["embeds"][0]["description"]
            assert "`+` #4 **Frost Wings**" in text and "Rock → **Big Rock**" in text, text
            backwards = asyncio.run(bot.run_command("compare", {"old": "2", "new": "1"}, {}))[0]["embeds"][0]["description"]
            assert "`-` #4 **Frost Wings**" in backwards

            payload, files = asyncio.run(bot.run_command("recap", {}, {}))
            assert payload["embeds"][0]["fields"][0]["name"] == "New items (2)", payload
            assert files[0][1].startswith(b"\x89PNG")

            newest = versions.list_versions(bot.config, db)[0]["created_at"]
            assert due_recap(bot.config, db, newest + SETTLE_S - 1) is None
            assert due_recap(bot.config, db, newest + SETTLE_S + 1) == (2, 1)
            assert asyncio.run(bot.hub.post_due_recap()) and not asyncio.run(bot.hub.post_due_recap())
            event = db.rows_after("events", 0)[-1]
            assert event["category"] == "UPDATE_RECAP"
            assert asyncio.run(bot.event_files(event))[0][0].startswith("showcase_")
            db.set_setting("recap_posted_snapshot", 0)
            assert due_recap(bot.config, db, newest + STALE_S + 1) is None, "an old update is not announced after an upgrade"
            assert due_recap(bot.config, db, newest + SETTLE_S + 1) is None
    finally:
        versions.parse_items_dat = real_parse
        versions._diff_files.cache_clear()


def test_showitem_draws_an_item_with_a_splice_recipe() -> None:
    with feed_bot() as (bot, _discord, db):
        async def no_download(_name: str) -> None:
            return None

        bot.download_sheet = no_download
        bot.hub.ensure_cdn_sheet = no_download
        for iid, name, recipe in ((10, "Rock", (0, 0)), (11, "Rock Seed", (0, 0)), (12, "Lava", (0, 0)), (13, "Lava Seed", (0, 0)), (14, "Comet", (11, 13))):
            add_item(db, iid, name, "tiles_page1.rttex", 1)
            record_json = json.dumps({
                "id": iid, "name": name, "texture": "tiles_page1.rttex", "is_seed": name.endswith("Seed"),
                "recipe_0": recipe[0], "recipe_1": recipe[1],
            })
            db._conn.execute("UPDATE items SET full_json = ? WHERE id = ?", (record_json, iid))
        _payload, files = asyncio.run(bot.cmd_showitem("Comet"))
        assert files and files[0][1].startswith(b"GIF8")


if __name__ == "__main__":
    test_watch_pings_only_that_person_once()
    test_watch_commands_are_private_and_validated()
    test_autocomplete_answers_in_discord_limits()
    test_pages_travel_in_the_button_id()
    test_leaks_page_through_by_button()
    test_health_alerts_ping_only_the_owner()
    test_every_command_fits_discord_limits()
    test_compare_and_recap_two_versions()
    test_showitem_draws_an_item_with_a_splice_recipe()
    print("PASS: watches, autocomplete, paging, compare, recap and health routing")
