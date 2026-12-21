"""Tests that the Discord feed neither loses nor repeats alerts when Discord calls fail."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts.discord_bot import CODE, GAMEDATA, INFO, LEAKS, SPRITES, STATUS, UNRELEASED, DiscordBot, DiscordError
from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.trackers.scheduler import IntelligenceHub

CATEGORY = "category"
PRIORITY = "priority-alerts"


class FakeDiscord:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], list[str]]] = []
        self.failures: dict[str, int] = {}

    async def __call__(self, method: str, path: str, payload: Any = None, files: Any = None) -> Any:
        for fragment, status in self.failures.items():
            if fragment in path:
                raise DiscordError(status, "injected")
        if path == "/users/@me":
            return {"id": "bot"}
        if path == f"/channels/{CATEGORY}":
            return {"guild_id": "guild"}
        if path == "/guilds/guild/channels":
            names = (LEAKS, SPRITES, CODE, INFO, GAMEDATA, STATUS, PRIORITY)
            return [{"name": n, "id": n, "parent_id": CATEGORY, "type": 0} for n in names]
        if method == "POST" and path.endswith("/messages"):
            channel = path.split("/")[2]
            self.sent.append((channel, payload, [name for name, _, _ in files or []]))
            return {"id": str(len(self.sent)), "channel_id": channel}
        return None

    def count(self, channel: str) -> int:
        return sum(1 for sent_to, _, _ in self.sent if sent_to == channel)


@contextmanager
def feed_bot() -> Iterator[tuple[DiscordBot, FakeDiscord, Database]]:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None, discord_category_id=CATEGORY, discord_priority_channel_id="", discord_ping_user_id="")
        cfg.ensure_dirs()
        db = Database(cfg.db_path)
        bot = DiscordBot(IntelligenceHub(cfg, db))
        discord = FakeDiscord()
        bot.api = discord
        try:
            yield bot, discord, db
        finally:
            db.close()


def test_failed_setup_is_retried() -> None:
    with feed_bot() as (bot, discord, _db):
        discord.failures = {"/guilds/guild/channels": 500}
        try:
            asyncio.run(bot.setup())
        except DiscordError:
            pass
        assert not bot.app_id, "the feed would run without channels and discard every alert"


def test_dead_priority_channel_does_not_repeat_item_posts() -> None:
    with feed_bot() as (bot, discord, db):
        asyncio.run(bot.setup())
        added = [{"id": 99001, "change_type": "ADDED", "name": "Sample Wings", "item": {"id": 99001, "name": "Sample Wings"}}]
        db.record_item_diffs(None, 1, {"added": added})
        discord.failures = {f"/channels/{PRIORITY}/": 403}
        asyncio.run(bot.flush())
        asyncio.run(bot.flush())
        assert discord.count(LEAKS) == 1, discord.sent


def test_interrupted_item_posts_resume() -> None:
    with feed_bot() as (bot, discord, db):
        asyncio.run(bot.setup())
        db.record_item_diffs(None, 1, {
            "added": [{"id": 99001, "change_type": "ADDED", "name": "Sample"}],
            "modified": [{"id": 2, "change_type": "MODIFIED", "name": "Dirt"}],
        })
        discord.failures = {f"/channels/{INFO}/": 503}
        asyncio.run(bot.flush())
        asyncio.run(bot.flush())
        discord.failures = {}
        asyncio.run(bot.flush())
        assert (discord.count(LEAKS), discord.count(INFO)) == (1, 1), discord.sent


def test_one_broken_feed_does_not_block_the_others() -> None:
    with feed_bot() as (bot, discord, db):
        asyncio.run(bot.setup())
        db.add_event("INFO", "WOTD", "World of the day", "SAMPLE")
        db.record_gamedata_diff("cdn:b1", "GameData", "GameData/Other.yaml", "MODIFIED", "changed", unified_diff="+a")
        discord.failures = {f"/channels/{STATUS}/": 404}
        asyncio.run(bot.flush())
        assert discord.count(GAMEDATA) == 1, discord.sent
        assert not bot.app_id, "a deleted channel must trigger a fresh channel lookup"
        discord.failures = {}
        asyncio.run(bot.flush())
        assert discord.count(STATUS) == 1, discord.sent


def test_bursts_ping_once_with_every_image() -> None:
    with feed_bot() as (bot, discord, db):
        asyncio.run(bot.setup())
        Image.new("RGBA", (32, 32), "red").save(bot.config.renders_dir / "cell.png")
        cells = [
            {
                "sheet_name": "game/a.rttex", "tx": i, "ty": 0, "cell_size": 32, "classification": UNRELEASED,
                "changed_pixels": 9, "old_non_empty_pixels": 0, "new_non_empty_pixels": 9, "new_png": "cell.png",
            }
            for i in range(230)
        ]
        db.record_sprite_diffs("b1", {"changes": cells})
        for i in range(45):
            db.record_gamedata_diff("cdn:b1", "UI", f"GameData/UI/Screen{i}.rml", "ADDED", "new screen", unified_diff=f"+{i}")
        asyncio.run(bot.flush())
        pings = [(payload, files) for channel, payload, files in discord.sent if channel == PRIORITY]
        assert len(pings) == 2, [p["content"] for p, _ in pings]
        assert "230 Unreleased" in pings[0][0]["content"] and "45 Important" in pings[1][0]["content"]
        for payload, files in pings:
            wanted = {e["image"]["url"].removeprefix("attachment://") for e in payload["embeds"] if "image" in e}
            assert wanted <= set(files), (wanted, files)


if __name__ == "__main__":
    test_failed_setup_is_retried()
    test_dead_priority_channel_does_not_repeat_item_posts()
    test_interrupted_item_posts_resume()
    test_one_broken_feed_does_not_block_the_others()
    test_bursts_ping_once_with_every_image()
    print("PASS: discord feed survives failures without losing or repeating alerts")
