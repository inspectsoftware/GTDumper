"""Discord bot feed: posts every new event, sprite diff, GameData diff and items.dat change into a Discord category."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from ..config import Config
from ..db import Database

API = "https://discord.com/api/v10"
LEAKS, SPRITES, CODE, INFO = "item-leaks", "sprites", "code-diffs", "items-info"
UNRELEASED = "UNRELEASED_PRE_RELEASE"
SHADE = {"LEAK": 0xF0F0F0, "CRITICAL": 0xD0D0D0, "FEATURE": 0xB9B9B9, "UPDATE": 0x6F6F6F, "INFO": 0x3A3A3A}
POSTED_FROM_OWN_TABLE = {"GAMEDATA", "SPRITE_UPDATE"}
NOISE_TITLES = ("`meta` Token Rotated",)
LEAK_ITEM_CHANGES = {"ADDED", "UN_NULLED", "RENAMED"}
ITEM_SIGN = {"ADDED": "+", "REMOVED": "-", "UN_NULLED": "!", "RENAMED": "~", "MODIFIED": "~"}
MAX_CONTENT = 1990

log = logging.getLogger("gtdumper.discord")


class DiscordError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"Discord HTTP {status}: {body}")
        self.status = status


def event_channel(ev: dict[str, Any]) -> str | None:
    if ev["category"] in POSTED_FROM_OWN_TABLE or any(n in ev["title"] for n in NOISE_TITLES):
        return None
    if ev["severity"] == "LEAK":
        return LEAKS
    if ev["category"] in ("BINARY", "BETA_SERVER"):
        return CODE
    return INFO


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def code_block(lang: str, text: str, budget: int) -> tuple[str, bool]:
    body = text.replace("```", "`​``")
    room = budget - len(lang) - 9
    truncated = len(body) > room
    if truncated:
        body = body[: max(0, room - 2)] + "\n…"
    return f"```{lang}\n{body}\n```", truncated


def chunk_lines(lines: list[str], limit: int) -> list[list[str]]:
    chunks: list[list[str]] = [[]]
    size = 0
    for line in lines:
        if chunks[-1] and size + len(line) + 1 > limit:
            chunks.append([])
            size = 0
        chunks[-1].append(line[:limit])
        size += len(line) + 1
    return [c for c in chunks if c]


class DiscordFeed:
    def __init__(self, config: Config, db: Database) -> None:
        self.config = config
        self.db = db
        self.channels: dict[str, str] = {}
        self.session: aiohttp.ClientSession | None = None

    async def run(self) -> None:
        headers = {
            "Authorization": f"Bot {self.config.discord_bot_token}",
            "User-Agent": "DiscordBot (https://github.com, 1.0) uncoverbot",
        }
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=60)) as session:
            self.session = session
            while True:
                try:
                    if not self.channels:
                        self.channels = await self.resolve_channels()
                    await self.flush()
                except DiscordError as exc:
                    log.warning("discord feed paused: %s", exc)
                except Exception:
                    log.exception("discord feed error")
                await asyncio.sleep(self.config.discord_poll_interval_s)

    async def api(self, method: str, path: str, payload: Any = None, files: list[tuple[str, bytes, str]] | None = None) -> Any:
        assert self.session is not None
        for _ in range(8):
            kwargs: dict[str, Any] = {}
            if files:
                form = aiohttp.FormData()
                form.add_field("payload_json", json.dumps(payload), content_type="application/json")
                for i, (name, blob, ctype) in enumerate(files):
                    form.add_field(f"files[{i}]", blob, filename=name, content_type=ctype)
                kwargs["data"] = form
            elif payload is not None:
                kwargs["json"] = payload
            async with self.session.request(method, API + path, **kwargs) as resp:
                if resp.status == 429:
                    body = await resp.json(content_type=None)
                    await asyncio.sleep(float(body.get("retry_after", 1)) + 0.25)
                    continue
                if resp.status >= 400:
                    raise DiscordError(resp.status, (await resp.text())[:300])
                return None if resp.status == 204 else await resp.json(content_type=None)
        raise DiscordError(429, "still rate limited after 8 retries")

    async def resolve_channels(self) -> dict[str, str]:
        category_id = self.config.discord_category_id
        category = await self.api("GET", f"/channels/{category_id}")
        channels = await self.api("GET", f"/guilds/{category['guild_id']}/channels")
        found = {c["name"]: c["id"] for c in channels if c.get("parent_id") == category_id and c["type"] in (0, 5)}
        missing = [n for n in (LEAKS, SPRITES, CODE, INFO) if n not in found]
        if missing:
            log.warning("discord category %s has no channel named %s; posting those to %s", category_id, missing, INFO)
        return found

    async def post(self, channel: str, payload: dict[str, Any], files: list[tuple[str, bytes, str]] | None = None) -> None:
        channel_id = self.channels.get(channel) or self.channels.get(INFO)
        if not channel_id:
            return
        payload.setdefault("allowed_mentions", {"parse": []})
        try:
            await self.api("POST", f"/channels/{channel_id}/messages", payload, files)
        except DiscordError as exc:
            if exc.status in (400, 413):
                log.warning("discord rejected a %s message, skipping it: %s", channel, exc)
                return
            raise

    async def drain(self, table: str, handle: Callable[[list[dict[str, Any]]], Awaitable[None]], batch: int = 100) -> None:
        key = f"discord_cursor_{table}"
        while rows := self.db.rows_after(table, int(self.db.get_setting(key, 0)), batch):
            await handle(rows)

    async def flush(self) -> None:
        await self.drain("events", self.post_events)
        await self.drain("sprite_diffs", self.post_sprites, batch=200)
        await self.drain("gamedata_diffs", self.post_gamedata, batch=20)
        await self.drain("item_diffs", self.post_items, batch=500)

    async def post_events(self, rows: list[dict[str, Any]]) -> None:
        for ev in rows:
            channel = event_channel(ev)
            if channel:
                await self.post(channel, {"embeds": [self.event_embed(ev)]})
            self.db.set_setting("discord_cursor_events", ev["id"])

    def event_embed(self, ev: dict[str, Any]) -> dict[str, Any]:
        payload = json.loads(ev.get("payload_json") or "{}")
        fields = [
            {"name": k.replace("_", " "), "value": f"`{str(v)[:200]}`", "inline": True}
            for k, v in list(payload.items())[:6]
            if isinstance(v, (str, int, float, bool)) and str(v)
        ]
        description = ev["summary"]
        if ev["category"] == "PRE_RELEASE_ITEM" and self.channels.get(SPRITES):
            description += f"\n\ncells → <#{self.channels[SPRITES]}>"
        return {
            "title": ev["title"][:256],
            "description": description[:4000],
            "color": SHADE.get(ev["severity"], SHADE["INFO"]),
            "timestamp": iso(ev["created_at"]),
            "footer": {"text": f"{ev['severity']} · {ev['category'].lower()}"},
            "fields": fields,
        }

    async def post_sprites(self, rows: list[dict[str, Any]]) -> None:
        def group_key(r: dict[str, Any]) -> tuple[str, str, str]:
            return r["bucket_id"], r["sheet_name"], r["classification"]

        for (bucket, sheet, cls), group in groupby(rows, key=group_key):
            cells = list(group)
            for i in range(0, len(cells), 10):
                chunk = cells[i : i + 10]
                await self.post_sprite_chunk(bucket, sheet, cls, chunk)
                self.db.set_setting("discord_cursor_sprite_diffs", chunk[-1]["id"])

    async def post_sprite_chunk(self, bucket: str, sheet: str, cls: str, cells: list[dict[str, Any]]) -> None:
        label = "unreleased" if cls == UNRELEASED else cls.lower().replace("_", " ")
        embeds: list[dict[str, Any]] = []
        files: list[tuple[str, bytes, str]] = []
        for c in cells:
            rel = (c["side_by_side_png"] if cls != UNRELEASED else "") or c["new_png"] or c["old_png"]
            path = self.config.renders_dir / rel if rel else None
            if not path or not path.exists():
                continue
            name = f"cell_{c['id']}.png"
            items = json.loads(c.get("matched_items_json") or "[]")
            owner = ", ".join(f"#{it['id']} {it['name']}" for it in items[:3]) or "not in items.dat"
            embeds.append({
                "title": f"{sheet} ({c['tx']},{c['ty']})",
                "description": f"{owner}\n{c['changed_pixels']} px changed",
                "color": SHADE["LEAK"] if cls == UNRELEASED else SHADE["UPDATE"],
                "image": {"url": f"attachment://{name}"},
            })
            files.append((name, path.read_bytes(), "image/png"))
        if not embeds:
            return
        content = f"**{sheet}** · bucket `{bucket or 'local'}` · {len(embeds)} {label} cell(s)"
        await self.post(SPRITES, {"content": content, "embeds": embeds}, files)

    async def post_gamedata(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            name = Path(r["asset_path"]).name
            header = f"**{name}** · `{r['source']}` · {r['category'].lower()} · {r['change_type'].lower()}\n{r['summary'][:300]}\n"
            diff = r.get("unified_diff") or ""
            files = None
            content = header
            if diff:
                block, truncated = code_block("diff", diff, MAX_CONTENT - len(header))
                content += block
                if truncated:
                    files = [(f"{Path(name).stem}.diff", diff.encode("utf-8"), "text/plain")]
            await self.post(CODE, {"content": content[:MAX_CONTENT]}, files)
            self.db.set_setting("discord_cursor_gamedata_diffs", r["id"])

    async def post_items(self, rows: list[dict[str, Any]]) -> None:
        for _, group in groupby(rows, key=lambda r: r["new_snapshot_id"]):
            changes = list(group)
            for channel, wanted in ((LEAKS, True), (INFO, False)):
                lines = [self.item_line(r) for r in changes if (r["change_type"] in LEAK_ITEM_CHANGES) == wanted]
                header = "**items.dat changes**\n" if wanted else "**items.dat modified items**\n"
                for chunk in chunk_lines(lines, MAX_CONTENT - len(header) - 20):
                    block, _ = code_block("diff", "\n".join(chunk), MAX_CONTENT - len(header))
                    await self.post(channel, {"content": header + block})
            self.db.set_setting("discord_cursor_item_diffs", changes[-1]["id"])

    @staticmethod
    def item_line(r: dict[str, Any]) -> str:
        sign = ITEM_SIGN.get(r["change_type"], "~")
        if r["change_type"] == "RENAMED" and r.get("old_name"):
            return f"{sign} #{r['item_id']} {r['old_name']} → {r['item_name']}"
        details = json.loads(r.get("changes_json") or "{}")
        changed = details.get("changes") if isinstance(details.get("changes"), dict) else None
        suffix = f"  ({', '.join(list(changed)[:6])})" if changed else ""
        return f"{sign} #{r['item_id']} {r['item_name']}{suffix}"
