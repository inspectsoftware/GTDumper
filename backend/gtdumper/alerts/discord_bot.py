"""Discord bot: posts every find into a Discord category and answers slash commands over the gateway."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import aiohttp
from PIL import Image

from ..parsers.item_animator import (
    parse_item_renderer_full,
    render_renderer_gif,
    render_standard_item_gif,
    summarize_item_effects,
)
from ..parsers.rttex import crop_sprite_cell, decode_rttex_file, guess_cell_size, image_to_png_bytes
from ..parsers.watermark import watermark_png_bytes
from .priority_sorter import (
    infer_how_to_obtain,
    infer_release_status,
    score_event,
    score_gamedata_diff,
    sort_item_release_batch,
    strip_gt_colors,
)

if TYPE_CHECKING:
    from ..trackers.scheduler import IntelligenceHub

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
AKAMAI_BASE = "https://ubistatic-a.akamaihd.net/0098"
LEAKS, SPRITES, CODE, INFO = "item-leaks", "sprites", "code-diffs", "items-info"
GAMEDATA, STATUS = "gamedata", "servers-status"
FALLBACK = {GAMEDATA: CODE, STATUS: INFO}
STATUS_CATEGORIES = {"SERVER", "WOTD"}
UNRELEASED = "UNRELEASED_PRE_RELEASE"
SHADE = {"LEAK": 0xF0F0F0, "CRITICAL": 0xD0D0D0, "FEATURE": 0xB9B9B9, "UPDATE": 0x6F6F6F, "INFO": 0x3A3A3A}
POSTED_FROM_OWN_TABLE = {"GAMEDATA", "SPRITE_UPDATE"}
NOISE_TITLES = ("`meta` Token Rotated",)
LEAK_ITEM_CHANGES = {"ADDED", "UN_NULLED", "RENAMED"}
ITEM_SIGN = {"ADDED": "+", "REMOVED": "-", "UN_NULLED": "!", "RENAMED": "~", "MODIFIED": "~"}
MAX_CONTENT = 1990
MANAGE_GUILD = "32"

STRING, INTEGER, ATTACHMENT = 3, 4, 11
COMMANDS: list[dict[str, Any]] = [
    {"name": "status", "description": "Servers, maintenance, players, client version, CDN bucket, world of the day"},
    {
        "name": "leaks",
        "description": "Latest unreleased sprites found on the CDN",
        "options": [
            {"type": STRING, "name": "sheet", "description": "Only this sheet, e.g. tiles_page18"},
            {"type": INTEGER, "name": "count", "description": "How many (1-10)", "min_value": 1, "max_value": 10},
        ],
    },
    {
        "name": "sprite",
        "description": "Render one sprite cell from a sheet",
        "options": [
            {"type": STRING, "name": "sheet", "description": "Sheet name, e.g. tiles_page18", "required": True},
            {"type": INTEGER, "name": "x", "description": "Cell column", "required": True, "min_value": 0},
            {"type": INTEGER, "name": "y", "description": "Cell row", "required": True, "min_value": 0},
            {"type": INTEGER, "name": "scale", "description": "Upscale 1-8 (default 6)", "min_value": 1, "max_value": 8},
        ],
    },
    {
        "name": "sheet",
        "description": "Render a whole .rttex sprite sheet",
        "options": [{"type": STRING, "name": "name", "description": "Sheet name, e.g. player_cosmetics4", "required": True}],
    },
    {
        "name": "item",
        "description": "Look up an item in items.dat by id or name",
        "options": [{"type": STRING, "name": "query", "description": "Item id or part of its name", "required": True}],
    },
    {"name": "buckets", "description": "Known Akamai CDN buckets, live and staging"},
    {"name": "priority", "description": "Latest high-priority item releases (with how to get), leaks & code diffs"},
    {
        "name": "howtoget",
        "description": "Deduce how to obtain any Growtopia item (recipe, event, pass, store, dungeon)",
        "options": [{"type": STRING, "name": "query", "description": "Item id or name", "required": True}],
    },
    {
        "name": "animate",
        "description": "Render an animated GIF and full visual/particle effects breakdown for an item",
        "options": [{"type": STRING, "name": "query", "description": "Item name, id, or ItemRenderer XML name", "required": True}],
    },
    {"name": "hunt", "description": "Run a CDN hunt now", "default_member_permissions": MANAGE_GUILD},
    {
        "name": "items-upload",
        "description": "Load a newer items.dat (diffs against the current one and posts the changes)",
        "default_member_permissions": MANAGE_GUILD,
        "options": [{"type": ATTACHMENT, "name": "file", "description": "items.dat", "required": True}],
    },
]

log = logging.getLogger("gtdumper.discord")

Files = list[tuple[str, bytes, str]]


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
    if ev["category"] in STATUS_CATEGORIES:
        return STATUS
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


def sheet_file_name(name: str) -> str:
    clean = Path(name.strip()).name
    return clean if clean.endswith(".rttex") else f"{clean}.rttex"


def matched_items(cell: dict[str, Any]) -> list[dict[str, Any]]:
    return cell.get("matched_items") or json.loads(cell.get("matched_items_json") or "[]")


class DiscordBot:
    def __init__(self, hub: IntelligenceHub) -> None:
        self.hub = hub
        self.config = hub.config
        self.db = hub.db
        self.channels: dict[str, str] = {}
        self.app_id = ""
        self.guild_id = ""
        self.session: aiohttp.ClientSession | None = None
        self.web: aiohttp.ClientSession | None = None

    async def run(self) -> None:
        headers = {
            "Authorization": f"Bot {self.config.discord_bot_token}",
            "User-Agent": "DiscordBot (https://github.com, 1.0) uncoverbot",
        }
        timeout = aiohttp.ClientTimeout(total=120)
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session, aiohttp.ClientSession(timeout=timeout) as web:
            self.session = session
            self.web = web
            await asyncio.gather(self.feed_loop(), self.gateway_loop())

    async def api(self, method: str, path: str, payload: Any = None, files: Files | None = None) -> Any:
        assert self.session is not None
        # Watermark every PNG attachment automatically (GIFs are natively watermarked per-frame in item_animator)
        wm_files: Files | None = None
        if files:
            wm_files = []
            for name, blob, ctype in files:
                if ctype == "image/png":
                    try:
                        blob = await asyncio.to_thread(watermark_png_bytes, blob)
                    except Exception as exc:
                        log.warning("watermark failed for %s: %s", name, exc)
                wm_files.append((name, blob, ctype))
        for _ in range(8):
            kwargs: dict[str, Any] = {}
            if wm_files:
                form = aiohttp.FormData()
                form.add_field("payload_json", json.dumps(payload), content_type="application/json")
                for i, (name, blob, ctype) in enumerate(wm_files):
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

    async def setup(self) -> None:
        me = await self.api("GET", "/users/@me")
        self.app_id = me["id"]
        category_id = self.config.discord_category_id
        category = await self.api("GET", f"/channels/{category_id}")
        self.guild_id = category["guild_id"]
        channels = await self.api("GET", f"/guilds/{self.guild_id}/channels")
        self.channels = {c["name"]: c["id"] for c in channels if c.get("parent_id") == category_id and c["type"] in (0, 5)}
        missing = [n for n in (LEAKS, SPRITES, CODE, INFO, GAMEDATA, STATUS) if n not in self.channels]
        if missing:
            log.warning("discord category %s has no channel named %s; posting those to %s", category_id, missing, INFO)
        await self.api("PUT", f"/applications/{self.app_id}/guilds/{self.guild_id}/commands", COMMANDS)

    async def feed_loop(self) -> None:
        while True:
            try:
                if not self.app_id:
                    await self.setup()
                await self.flush()
            except DiscordError as exc:
                log.warning("discord feed paused: %s", exc)
            except Exception:
                log.exception("discord feed error")
            await asyncio.sleep(self.config.discord_poll_interval_s)

    async def gateway_loop(self) -> None:
        assert self.session is not None
        while True:
            try:
                async with self.session.ws_connect(GATEWAY, max_msg_size=0, heartbeat=None) as ws:
                    await self.gateway_session(ws)
            except Exception:
                log.exception("discord gateway error")
            await asyncio.sleep(5)

    async def gateway_session(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        hello = await ws.receive_json()
        interval = hello["d"]["heartbeat_interval"] / 1000
        seq: int | None = None

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(interval)
                await ws.send_json({"op": 1, "d": seq})

        beat = asyncio.create_task(heartbeat())
        try:
            await ws.send_json({
                "op": 2,
                "d": {
                    "token": self.config.discord_bot_token,
                    "intents": 0,
                    "properties": {"os": "linux", "browser": "uncoverbot", "device": "uncoverbot"},
                    "presence": {"status": "online", "afk": False, "since": None, "activities": [{"name": "the Growtopia CDN", "type": 3}]},
                },
            })
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                data = msg.json()
                seq = data.get("s") or seq
                if data["op"] == 1:
                    await ws.send_json({"op": 1, "d": seq})
                elif data["op"] in (7, 9):
                    break
                elif data["op"] == 0 and data["t"] == "INTERACTION_CREATE":
                    asyncio.create_task(self.on_interaction(data["d"]))
        finally:
            beat.cancel()

    async def post_to_id(
        self,
        channel_id: str,
        payload: dict[str, Any],
        files: Files | None = None,
        allow_user_ping: str = "",
        allow_everyone: bool = False,
    ) -> None:
        if not channel_id:
            return
        if allow_everyone or allow_user_ping:
            am: dict[str, Any] = {"parse": ["everyone"] if allow_everyone else []}
            if allow_user_ping:
                am["users"] = [allow_user_ping]
            payload["allowed_mentions"] = am
        else:
            payload.setdefault("allowed_mentions", {"parse": []})
        try:
            await self.api("POST", f"/channels/{channel_id}/messages", payload, files)
        except DiscordError as exc:
            if exc.status in (400, 413):
                log.warning("discord rejected a message to %s, skipping it: %s", channel_id, exc)
                return
            raise

    async def post(self, channel: str, payload: dict[str, Any], files: Files | None = None) -> None:
        channel_id = self.channels.get(channel) or self.channels.get(FALLBACK.get(channel, INFO)) or self.channels.get(INFO)
        if not channel_id:
            return
        await self.post_to_id(channel_id, payload, files)

    def priority_channel_id(self) -> str:
        return (
            self.config.discord_priority_channel_id
            or self.channels.get("priority-alerts")
            or self.channels.get("priority")
            or self.channels.get(LEAKS, "")
        )

    def ping_prefix(self, priority: str) -> str:
        uid = self.config.discord_ping_user_id
        mentions = ["@everyone"] + ([f"<@{uid}>"] if uid else [])
        return f"{' '.join(mentions)} **[{priority} PRIORITY]** "

    async def post_priority(self, payload: dict[str, Any], files: Files | None = None) -> None:
        cid = self.priority_channel_id()
        if not cid:
            return
        await self.post_to_id(
            cid,
            payload,
            files,
            allow_user_ping=self.config.discord_ping_user_id,
            allow_everyone=True,
        )

    async def crop_item_icon(self, item: dict[str, Any], scale: int = 4) -> bytes | None:
        tex = item.get("texture") or ""
        if not tex:
            return None
        img = await self.sheet_image(sheet_file_name(tex))
        if img is None:
            return None
        cell = guess_cell_size(tex, img.width, img.height)
        tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
        return await asyncio.to_thread(lambda: image_to_png_bytes(crop_sprite_cell(img, tx, ty, cell_size=cell, scale=scale)))

    def find_renderer_xml(self, filename: str) -> Path | None:
        if not filename:
            return None
        clean = Path(filename).name
        if not clean.lower().endswith(".xml"):
            clean += ".xml"
        # Check CDN snapshots first, then effective Growtopia/extracted baseline
        cdn_root = self.config.snapshots_dir / "cdn"
        if cdn_root.exists():
            hits = sorted(cdn_root.glob(f"*/cache/GameData/ItemRenderers/{clean}"), key=lambda p: p.stat().st_mtime, reverse=True)
            if hits:
                return hits[0]
        gt = self.hub.local.effective_gt_dir()
        if gt:
            for sub in (gt / "cache" / "GameData" / "ItemRenderers" / clean, gt / "GameData" / "ItemRenderers" / clean):
                if sub.is_file():
                    return sub
        return None

    def _sync_load_sheet(self, name: str) -> Image.Image | None:
        path = self.hub.local.resolve_sheet_path(sheet_file_name(name))
        if path is None:
            return None
        try:
            img, _ = decode_rttex_file(path)
            return img
        except Exception:
            return None

    async def render_item_visual(
        self,
        item: dict[str, Any],
        scale: int = 4,
    ) -> tuple[bytes | None, str, str, dict[str, Any], int]:
        """Return `(blob, filename, content_type, effects_info, frame_count)`. Prefers animated GIF!"""
        rfile = item.get("renderer_file") or ""
        rpath = self.find_renderer_xml(rfile) if rfile else None
        rdata: dict[str, Any] | None = None
        if rpath:
            try:
                rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
            except Exception:
                rdata = None

        effects = summarize_item_effects(item, rdata)

        # 1. Try XML ItemRenderer animated GIF
        if rdata:
            # Ensure referenced sheets exist locally or download if missing
            for sp in (rdata.get("sprites") or {}).values():
                if sp.get("file") and self.hub.local.resolve_sheet_path(sheet_file_name(sp["file"])) is None:
                    await self.download_sheet(sheet_file_name(sp["file"]))
            try:
                gif_res = await asyncio.to_thread(
                    render_renderer_gif, rdata, self._sync_load_sheet, scale, item.get("name", "")
                )
                if gif_res:
                    return gif_res[0], f"item_{item['id']}.gif", "image/gif", effects, gif_res[1]
            except Exception as exc:
                log.warning("XML GIF render failed for %s: %s", rfile, exc)

        # 2. Try standard multi-frame animated GIF (animated foregrounds / wearables)
        if item.get("texture"):
            if self.hub.local.resolve_sheet_path(sheet_file_name(item["texture"])) is None:
                await self.download_sheet(sheet_file_name(item["texture"]))
            try:
                std_res = await asyncio.to_thread(render_standard_item_gif, item, self._sync_load_sheet, scale)
                if std_res:
                    return std_res[0], f"item_{item['id']}.gif", "image/gif", effects, std_res[1]
            except Exception:
                pass

        # 3. Static 4x PNG fallback
        png = await self.crop_item_icon(item, scale=scale)
        return png, f"item_{item['id']}.png", "image/png", effects, 1 if png else 0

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
            files: Files | None = None
            diff_text = ""
            if channel:
                payload = json.loads(ev.get("payload_json") or "{}")
                diff_text = payload.get("diff_text") or ""
                if diff_text and channel == CODE:
                    header = f"**{ev['title']}**\n{ev['summary'][:300]}\n"
                    block, truncated = code_block("diff", diff_text, MAX_CONTENT - len(header))
                    files = [("code_diff.diff", diff_text.encode("utf-8"), "text/plain")] if truncated else None
                    await self.post(channel, {"content": (header + block)[:MAX_CONTENT]}, files)
                else:
                    files = await self.event_files(ev)
                    embed = self.event_embed(ev)
                    if files:
                        embed["image"] = {"url": f"attachment://{files[0][0]}"}
                    await self.post(channel, {"embeds": [embed]}, files)

            # Priority Sorter: ping owner in priority channel for P0/P1 events!
            scored = score_event(ev)
            if scored["should_ping"] and self.priority_channel_id():
                prefix = self.ping_prefix(scored["priority"])
                if diff_text:
                    header = f"{prefix}**{ev['title']}**\n{ev['summary'][:260]}\n"
                    block, truncated = code_block("diff", diff_text, MAX_CONTENT - len(header))
                    pfiles = [("code_diff.diff", diff_text.encode("utf-8"), "text/plain")] if truncated else None
                    await self.post_priority({"content": (header + block)[:MAX_CONTENT]}, pfiles)
                else:
                    pembed = self.event_embed(ev)
                    pembed["footer"] = {"text": f"{scored['priority']} · {scored['reason']}"}
                    if files:
                        pembed["image"] = {"url": f"attachment://{files[0][0]}"}
                    await self.post_priority({"content": prefix + ev["title"][:200], "embeds": [pembed]}, files)

            self.db.set_setting("discord_cursor_events", ev["id"])

    async def event_files(self, ev: dict[str, Any]) -> Files | None:
        if ev["category"] != "PRE_RELEASE_SHEET":
            return None
        payload = json.loads(ev.get("payload_json") or "{}")
        name = sheet_file_name(payload.get("asset_path", ""))
        img = await self.sheet_image(name, payload.get("bucket_id", ""))
        if img is None:
            return None
        png = await asyncio.to_thread(image_to_png_bytes, img)
        return [(name.replace(".rttex", ".png"), png, "image/png")]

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

        unreleased_batch: list[dict[str, Any]] = []
        for (bucket, sheet, cls), group in groupby(rows, key=group_key):
            cells = list(group)
            if cls == UNRELEASED:
                unreleased_batch.extend(cells)
            for i in range(0, len(cells), 10):
                chunk = cells[i : i + 10]
                label = "unreleased" if cls == UNRELEASED else cls.lower().replace("_", " ")
                header = f"**{sheet}** · bucket `{bucket or 'local'}` · {len(chunk)} {label} cell(s)"
                message = self.sprite_message(chunk, header)
                if message:
                    await self.post(SPRITES, *message)
                self.db.set_setting("discord_cursor_sprite_diffs", chunk[-1]["id"])

        # Send ONE consolidated P0 priority ping with top 6 unreleased sprites attached!
        if unreleased_batch and self.priority_channel_id():
            sheets = sorted({c["sheet_name"] for c in unreleased_batch})
            buckets = sorted({c["bucket_id"] or "local" for c in unreleased_batch})
            header = (
                f"{self.ping_prefix('P0')}**{len(unreleased_batch)} Unreleased Pre-Release Sprite(s) Leaked!**\n"
                f"Status: `LEAK ONLY (Pre-Release)` · Projected: `TBA (not in items.dat yet)`\n"
                f"Sheets: `{', '.join(sheets[:6])}` · Bucket: `{', '.join(buckets[:3])}`"
            )
            msg = self.sprite_message(unreleased_batch[:6], header)
            if msg:
                await self.post_priority(*msg)

    def sprite_message(self, cells: list[dict[str, Any]], header: str) -> tuple[dict[str, Any], Files] | None:
        embeds: list[dict[str, Any]] = []
        files: Files = []
        for c in cells:
            unreleased = c["classification"] == UNRELEASED
            rel = (c.get("side_by_side_png") if not unreleased else "") or c.get("new_png") or c.get("old_png")
            path = self.config.renders_dir / rel if rel else None
            if not path or not path.exists():
                continue
            name = f"cell_{c['id']}.png"
            owner = ", ".join(f"#{it['id']} {it['name']}" for it in matched_items(c)[:3]) or "not in items.dat"
            embeds.append({
                "title": f"{c['sheet_name']} ({c['tx']},{c['ty']})",
                "description": f"{owner}\n{c['changed_pixels']} px changed",
                "color": SHADE["LEAK"] if unreleased else SHADE["UPDATE"],
                "image": {"url": f"attachment://{name}"},
            })
            files.append((name, path.read_bytes(), "image/png"))
        if not embeds:
            return None
        return {"content": header, "embeds": embeds}, files

    async def post_gamedata(self, rows: list[dict[str, Any]]) -> None:
        priority_hits: list[tuple[dict[str, Any], dict[str, Any]]] = []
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
            await self.post(GAMEDATA, {"content": content[:MAX_CONTENT]}, files)
            scored = score_gamedata_diff(r)
            if scored["should_ping"]:
                priority_hits.append((r, scored))
            self.db.set_setting("discord_cursor_gamedata_diffs", r["id"])

        # Send ONE consolidated priority ping for important GameData/Renderer/IAP/Feature leaks
        if priority_hits and self.priority_channel_id():
            top_prio = "P0" if any(s["priority"] == "P0" for _, s in priority_hits) else "P1"
            lines: list[str] = []
            embeds: list[dict[str, Any]] = []
            pfiles: Files = []
            for r, s in priority_hits[:12]:
                fname = Path(r["asset_path"]).name
                lines.append(f"• **[{s['priority']}]** `{fname}` ({r['category']}) — {r['summary'][:140]}")
                # If new XML renderer, try rendering its full animated GIF + effects (fallback to static sprite)!
                if len(pfiles) < 4 and r.get("change_type") == "ADDED" and "Renderers" in r["asset_path"]:
                    rpath = self.find_renderer_xml(fname)
                    rendered_gif = False
                    if rpath:
                        try:
                            rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
                            eff = summarize_item_effects(None, rdata)
                            gif_res = await asyncio.to_thread(
                                render_renderer_gif, rdata, self._sync_load_sheet, 4, Path(fname).stem
                            )
                            if gif_res:
                                att = f"rend_{r['id']}.gif"
                                pfiles.append((att, gif_res[0], "image/gif"))
                                embeds.append({
                                    "title": f"New {r['category']}: {Path(fname).stem} ({gif_res[1]}f animated)",
                                    "description": (
                                        f"**Status:** `LEAK ONLY (Pre-Release)` · **Projected:** TBA\n"
                                        f"{eff['summary'][:500]}"
                                    ),
                                    "color": SHADE["LEAK"],
                                    "image": {"url": f"attachment://{att}"},
                                })
                                rendered_gif = True
                        except Exception:
                            pass
                    if not rendered_gif:
                        sem = json.loads(r.get("semantic_json") or "{}")
                        sprites = sem.get("sprites") or []
                        if sprites and sprites[0].get("file") and "," in str(sprites[0].get("frame", "")):
                            try:
                                fx, fy = (int(v.strip()) for v in str(sprites[0]["frame"]).split(",")[:2])
                                simg = await self.sheet_image(sheet_file_name(sprites[0]["file"]))
                                if simg is not None:
                                    cell = guess_cell_size(sprites[0]["file"], simg.width, simg.height)
                                    png = await asyncio.to_thread(
                                        lambda si=simg, x=fx, y=fy, c=cell: image_to_png_bytes(crop_sprite_cell(si, x, y, cell_size=c, scale=4))
                                    )
                                    att = f"rend_{r['id']}.png"
                                    pfiles.append((att, png, "image/png"))
                                    embeds.append({
                                        "title": f"New {r['category']}: {Path(fname).stem}",
                                        "description": f"**Status:** `LEAK ONLY (Pre-Release)` · **Projected:** TBA (not in items.dat yet)\n{r['summary'][:260]}",
                                        "color": SHADE["LEAK"],
                                        "image": {"url": f"attachment://{att}"},
                                    })
                            except Exception:
                                pass

            summary_embed = {
                "title": f"Priority GameData / Feature Leaks ({len(priority_hits)})",
                "description": "\n".join(lines)[:4000],
                "color": SHADE["LEAK"] if top_prio == "P0" else SHADE["FEATURE"],
            }
            await self.post_priority(
                {
                    "content": f"{self.ping_prefix(top_prio)}**{len(priority_hits)} Important GameData / Feature Change(s)**",
                    "embeds": [summary_embed] + embeds[:5],
                },
                pfiles or None,
            )

    async def build_priority_item_release_payload(
        self,
        ranked: list[dict[str, Any]],
        heading: str,
        include_ping: bool = True,
    ) -> tuple[dict[str, Any], Files | None]:
        top_prio = "P0" if any(r["priority"] == "P0" for r in ranked) else "P1"
        lines: list[str] = []
        embeds: list[dict[str, Any]] = []
        files: Files = []

        for entry in ranked[:15]:
            rel_st = entry.get("release_status") or infer_release_status(entry.get("item"), entry["was_previously_leaked"])
            reasons = ", ".join(entry["reasons"][:3])
            obtain_str = entry["obtain"]["summary"]
            price_str = entry["obtain"].get("price") or ""
            price_line = f"  ↳ Price: {price_str}\n" if price_str else ""
            lines.append(
                f"**#{entry['item_id']} {entry['name']}** `[{entry['priority']} · {rel_st['label']}]`\n"
                f"  ↳ Projected: `{rel_st['projected']}`\n"
                f"  ↳ How to get: {obtain_str}\n"
                f"{price_line}"
                f"  ↳ Signals: `{reasons}`"
            )

            # Attach animated GIF (or cropped 4x PNG fallback) + effects for the top 6 most important items!
            if len(files) < 6 and entry.get("item"):
                blob, fname_att, ctype, eff, fcnt = await self.render_item_visual(entry["item"], scale=4)
                if blob:
                    files.append((fname_att, blob, ctype))
                    fx_line = f"\n**Effects:** {', '.join(eff['tags'][:4])}" if eff.get("tags") else ""
                    p_desc = f"\n**Price:** {price_str}" if price_str else ""
                    anim_badge = f" · {fcnt}f GIF" if ctype == "image/gif" else ""
                    embed_item: dict[str, Any] = {
                        "title": f"#{entry['item_id']} {entry['name']} ({entry['priority']}{anim_badge})",
                        "description": (
                            f"**Status:** `{rel_st['label']}`\n"
                            f"**Projected:** {rel_st['projected']}\n"
                            f"**How to get:** {obtain_str}{p_desc}{fx_line}"
                        ),
                        "color": SHADE["LEAK"] if entry["priority"] == "P0" else SHADE["FEATURE"],
                    }
                    # Show animated GIFs as full image so Discord plays them cleanly; static icons as thumbnail
                    if ctype == "image/gif":
                        embed_item["image"] = {"url": f"attachment://{fname_att}"}
                    else:
                        embed_item["thumbnail"] = {"url": f"attachment://{fname_att}"}
                    embeds.append(embed_item)

        main_embed = {
            "title": heading,
            "description": "\n".join(lines)[:4000],
            "color": SHADE["LEAK"] if top_prio == "P0" else SHADE["FEATURE"],
            "footer": {"text": f"Priority Sorter · showing top {min(15, len(ranked))} of {len(ranked)} important items"},
        }
        content = (f"{self.ping_prefix(top_prio)}**{heading}**" if include_ping else f"**{heading}**")
        return {"content": content[:MAX_CONTENT], "embeds": [main_embed] + embeds[:6]}, (files or None)

    async def post_items(self, rows: list[dict[str, Any]]) -> None:
        for _, group in groupby(rows, key=lambda r: r["new_snapshot_id"]):
            changes = list(group)
            for channel, wanted in ((LEAKS, True), (INFO, False)):
                lines = [self.item_line(r) for r in changes if (r["change_type"] in LEAK_ITEM_CHANGES) == wanted]
                header = "**items.dat changes**\n" if wanted else "**items.dat modified items**\n"
                for chunk in chunk_lines(lines, MAX_CONTENT - len(header) - 20):
                    block, _ = code_block("diff", "\n".join(chunk), MAX_CONTENT - len(header))
                    await self.post(channel, {"content": header + block})

            # Priority Sorter: send ONE high-signal release digest with how-to-get + sprites!
            ranked = sort_item_release_batch(changes, self.db, self.hub.local.gamedata_snapshot)
            if ranked and self.priority_channel_id():
                leaked_rel = sum(1 for r in ranked if r["was_previously_leaked"])
                heading = f"{len(ranked)} Important Item(s) Released" + (
                    f" ({leaked_rel} previously leaked!)" if leaked_rel else ""
                )
                payload, files = await self.build_priority_item_release_payload(ranked, heading, include_ping=True)
                await self.post_priority(payload, files)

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

    async def sheet_image(self, name: str, bucket_id: str = "") -> Image.Image | None:
        path = self.hub.local.resolve_sheet_path(name)
        if path is None:
            path = await self.download_sheet(name, bucket_id)
        if path is None:
            return None
        img, _ = await asyncio.to_thread(decode_rttex_file, path)
        return img

    async def download_sheet(self, name: str, bucket_id: str = "") -> Path | None:
        assert self.web is not None
        buckets = [bucket_id] if bucket_id else [b["bucket_id"] for b in self.db.list_cdn_buckets()]
        for bucket in buckets:
            async with self.web.get(f"{AKAMAI_BASE}/{bucket}/cache/game/{name}", headers={"User-Agent": self.config.user_agent}) as resp:
                if resp.status != 200:
                    continue
                target = self.config.snapshots_dir / "cdn" / bucket / "cache" / "game" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(await resp.read())
                return target
        return None

    async def on_interaction(self, it: dict[str, Any]) -> None:
        if it.get("type") != 2:
            return
        try:
            await self.api("POST", f"/interactions/{it['id']}/{it['token']}/callback", {"type": 5})
        except DiscordError:
            log.exception("could not acknowledge /%s", it["data"]["name"])
            return
        data = it["data"]
        opts = {o["name"]: o["value"] for o in data.get("options", [])}
        try:
            payload, files = await self.run_command(data["name"], opts, data.get("resolved", {}))
        except Exception as exc:
            log.exception("/%s failed", data["name"])
            payload, files = {"content": f"! {exc}"[:MAX_CONTENT]}, None
        payload.setdefault("allowed_mentions", {"parse": []})
        await self.api("PATCH", f"/webhooks/{self.app_id}/{it['token']}/messages/@original", payload, files)

    async def run_command(self, name: str, opts: dict[str, Any], resolved: dict[str, Any]) -> tuple[dict[str, Any], Files | None]:
        if name == "status":
            return self.cmd_status(), None
        if name == "leaks":
            return self.cmd_leaks(opts.get("sheet"), int(opts.get("count", 10)))
        if name == "sprite":
            return await self.cmd_sprite(opts["sheet"], int(opts["x"]), int(opts["y"]), int(opts.get("scale", 6)))
        if name == "sheet":
            return await self.cmd_sheet(opts["name"])
        if name == "item":
            return await self.cmd_item(str(opts["query"]))
        if name == "buckets":
            return self.cmd_buckets(), None
        if name == "priority":
            return await self.cmd_priority()
        if name == "howtoget":
            return await self.cmd_howtoget(str(opts["query"]))
        if name == "animate":
            return await self.cmd_animate(str(opts["query"]))
        if name == "hunt":
            return await self.cmd_hunt(), None
        if name == "items-upload":
            attachment = resolved.get("attachments", {}).get(str(opts["file"]), {})
            return await self.cmd_items_upload(attachment), None
        return {"content": f"unknown command /{name}"}, None

    def cmd_status(self) -> dict[str, Any]:
        tel = self.db.get_latest_telemetry() or {}
        gt1 = tel.get("server_data", {}).get("growtopia1", {})
        detail = tel.get("detail", {})
        stores = tel.get("stores", {})
        maint = gt1.get("maint_active")
        ext_snap = self.db.get_latest_snapshot("client_extract")
        ext_label = ext_snap["label"] if ext_snap else "none"
        embed: dict[str, Any] = {
            "title": "MAINTENANCE" if maint else "servers up",
            "description": (gt1.get("maint_message") or "")[:1000] if maint else "",
            "color": SHADE["CRITICAL"] if maint else SHADE["UPDATE"],
            "fields": [
                {"name": "players", "value": f"{detail.get('online_user', 0):,}", "inline": True},
                {"name": "client", "value": f"v{stores.get('ios', {}).get('version', '—')}", "inline": True},
                {"name": "live bucket", "value": f"`{stores.get('windows', {}).get('cdn_bucket', '—')}`", "inline": True},
                {"name": "gateway", "value": f"`{gt1.get('server', '—')}:{gt1.get('port', '—')}`", "inline": True},
                {"name": "betas", "value": ", ".join(b["label"] for b in gt1.get("betas", [])) or "—", "inline": True},
                {"name": "world of the day", "value": detail.get("wotd_name") or "—", "inline": True},
                {"name": "extracted build", "value": f"`{ext_label}`", "inline": True},
            ],
        }
        if tel.get("captured_at") or tel.get("created_at"):
            embed["timestamp"] = iso(tel.get("captured_at") or tel["created_at"])
        if detail.get("wotd_url"):
            embed["image"] = {"url": detail["wotd_url"]}
        return {"embeds": [embed]}

    def cmd_leaks(self, sheet: str | None, count: int) -> tuple[dict[str, Any], Files | None]:
        cells = self.db.list_sprite_diffs(classification=UNRELEASED, sheet_name=sheet_file_name(sheet) if sheet else None, limit=count)
        message = self.sprite_message(cells, f"{len(cells)} latest unreleased sprite(s)" + (f" on {sheet}" if sheet else ""))
        return message if message else ({"content": "no unreleased sprites found yet"}, None)

    async def cmd_sprite(self, sheet: str, x: int, y: int, scale: int) -> tuple[dict[str, Any], Files | None]:
        name = sheet_file_name(sheet)
        img = await self.sheet_image(name)
        if img is None:
            return {"content": f"sheet {name} not found locally or on any known bucket"}, None
        cell = guess_cell_size(name, img.width, img.height)
        png = await asyncio.to_thread(lambda: image_to_png_bytes(crop_sprite_cell(img, x, y, cell_size=cell, scale=scale)))
        owners = [it for it in self.items_on(name) if it.get("texture_x") == x and it.get("texture_y") == y]
        owner = ", ".join(f"#{it['id']} {it['name']}" for it in owners[:5]) or "no item in items.dat uses this cell"
        file_name = f"{name[:-6]}_{x}_{y}.png"
        embed = {"title": f"{name} ({x},{y})", "description": owner, "color": SHADE["FEATURE"], "image": {"url": f"attachment://{file_name}"}}
        return {"embeds": [embed]}, [(file_name, png, "image/png")]

    async def cmd_sheet(self, sheet: str) -> tuple[dict[str, Any], Files | None]:
        name = sheet_file_name(sheet)
        img = await self.sheet_image(name)
        if img is None:
            return {"content": f"sheet {name} not found locally or on any known bucket"}, None
        png = await asyncio.to_thread(image_to_png_bytes, img)
        file_name = name.replace(".rttex", ".png")
        cell = guess_cell_size(name, img.width, img.height)
        embed = {
            "title": name,
            "description": f"{img.width}×{img.height} · {cell}px cells · {len(self.items_on(name))} items use it",
            "color": SHADE["FEATURE"],
            "image": {"url": f"attachment://{file_name}"},
        }
        return {"embeds": [embed]}, [(file_name, png, "image/png")]

    def items_on(self, sheet_name: str) -> list[dict[str, Any]]:
        return self.db.query_items(texture=sheet_name, limit=2000)["items"]

    async def cmd_item(self, query: str) -> tuple[dict[str, Any], Files | None]:
        hits = self.db.query_items(q=query.strip(), limit=8)["items"]
        if not hits:
            loaded = self.db.get_items_stats().get("total", 0)
            hint = "" if loaded else " (no items.dat loaded on this instance; use /items-upload)"
            return {"content": f"no item matches `{query}`{hint}"}, None
        it = next((h for h in hits if h["name"].lower() == query.strip().lower() or str(h["id"]) == query.strip()), hits[0])
        obtain = infer_how_to_obtain(it, self.db, self.hub.local.gamedata_snapshot)
        rel_st = infer_release_status(it)
        fields = [
            {"name": "release status", "value": f"`{rel_st['label']}`", "inline": True},
            {"name": "projected / window", "value": rel_st["projected"][:200], "inline": True},
            {"name": "how to get", "value": obtain["summary"][:1000], "inline": False},
            {"name": "price", "value": obtain.get("price", "—")[:500], "inline": False},
            {"name": "rarity", "value": str(it.get("rarity", "—")), "inline": True},
            {"name": "type", "value": str(it.get("action_name") or it.get("action_type", "—")), "inline": True},
            {"name": "slot", "value": str(it.get("clothing_name") or "—"), "inline": True},
            {"name": "texture", "value": f"`{it.get('texture')} ({it.get('texture_x')},{it.get('texture_y')})`", "inline": True},
            {"name": "max", "value": str(it.get("max_amount", "—")), "inline": True},
            {"name": "grow", "value": f"{it.get('grow_time', 0)}s", "inline": True},
        ]
        if obtain.get("notes"):
            fields.append({"name": "notes", "value": " · ".join(obtain["notes"])[:1000], "inline": False})
        if it.get("flag_names"):
            fields.append({"name": "flags", "value": ", ".join(it["flag_names"])[:1000], "inline": False})
        others = [h for h in hits if h["id"] != it["id"]][:6]
        if others:
            fields.append({"name": "also", "value": "\n".join(f"#{h['id']} {h['name']}" for h in others), "inline": False})
        blob, fname_att, ctype, eff, fcnt = await self.render_item_visual(it, scale=4)
        if eff.get("has_effects"):
            fields.append({"name": "effects & animation", "value": eff["summary"][:1000], "inline": False})
        embed: dict[str, Any] = {
            "title": f"#{it['id']} {it['name']}" + (f" ({fcnt}f GIF)" if ctype == "image/gif" else ""),
            "description": strip_gt_colors(it.get("info") or "")[:1000],
            "color": SHADE["LEAK"] if it.get("is_null_placeholder") else SHADE["FEATURE"],
            "fields": fields,
        }
        files: Files | None = None
        if blob:
            files = [(fname_att, blob, ctype)]
            if ctype == "image/gif":
                embed["image"] = {"url": f"attachment://{fname_att}"}
            else:
                embed["thumbnail"] = {"url": f"attachment://{fname_att}"}
        return {"embeds": [embed]}, files

    def cmd_buckets(self) -> dict[str, Any]:
        rows = self.db.list_cdn_buckets()
        if not rows:
            return {"content": "no buckets found yet"}
        lines = [
            f"{b['bucket_id']}  {'live   ' if b['is_live_installer'] else 'STAGING'}  {b['asset_count']:>4} assets  {b.get('anchor_last_modified') or b.get('installer_last_modified') or ''}"
            for b in rows
        ]
        block, _ = code_block("", "\n".join(lines), MAX_CONTENT)
        return {"content": block}

    async def cmd_priority(self) -> tuple[dict[str, Any], Files | None]:
        recent_diffs = self.db.list_item_diffs(limit=150)
        ranked = sort_item_release_batch(recent_diffs, self.db, self.hub.local.gamedata_snapshot)
        if ranked:
            return await self.build_priority_item_release_payload(
                ranked, f"Latest Priority Released Items ({len(ranked)})", include_ping=False
            )
        cells = self.db.list_sprite_diffs(classification=UNRELEASED, limit=6)
        if cells:
            msg = self.sprite_message(cells, f"Latest {len(cells)} Priority Unreleased Pre-Release Sprite(s)")
            if msg:
                return msg
        return {"content": "No priority item releases or unreleased sprite leaks recorded yet."}, None

    async def cmd_howtoget(self, query: str) -> tuple[dict[str, Any], Files | None]:
        hits = self.db.query_items(q=query.strip(), limit=8)["items"]
        if not hits:
            return {"content": f"no item matches `{query}`"}, None
        it = next((h for h in hits if h["name"].lower() == query.strip().lower() or str(h["id"]) == query.strip()), hits[0])
        obtain = infer_how_to_obtain(it, self.db, self.hub.local.gamedata_snapshot)
        rel_st = infer_release_status(it)
        desc = strip_gt_colors(it.get("info") or "")
        fields = [
            {"name": "release status", "value": f"`{rel_st['label']}`", "inline": True},
            {"name": "projected / window", "value": rel_st["projected"][:200], "inline": True},
            {"name": "how to obtain", "value": "\n".join(f"• {m}" for m in obtain["methods"])[:1000], "inline": False},
            {"name": "price", "value": obtain.get("price", "—")[:500], "inline": False},
            {"name": "rarity / tier", "value": f"R{it.get('rarity', 0)} · {it.get('tier_name') or 'Standard'}", "inline": True},
            {"name": "type", "value": str(it.get("clothing_name") or it.get("action_name") or "—"), "inline": True},
        ]
        if it.get("renderer_file"):
            fields.append({"name": "custom renderer", "value": f"`{it['renderer_file']}`", "inline": True})
        if it.get("hit_fx_name"):
            fields.append({"name": "hit fx", "value": f"`{it['hit_fx_name']}` ({it.get('hit_fx_duration_ms', 0)}ms)", "inline": True})
        if obtain.get("notes"):
            fields.append({"name": "extra notes", "value": "\n".join(obtain["notes"])[:1000], "inline": False})
        embed: dict[str, Any] = {
            "title": f"How to get #{it['id']} {it['name']}",
            "description": desc[:1000] if desc and desc != "No info." else "",
            "color": SHADE["LEAK"] if it.get("tier") == "6" else SHADE["FEATURE"],
            "fields": fields,
        }
        files: Files | None = None
        blob, fname_att, ctype, eff, fcnt = await self.render_item_visual(it, scale=5)
        if eff.get("has_effects"):
            fields.append({"name": "effects & animation", "value": eff["summary"][:1000], "inline": False})
        if blob:
            files = [(fname_att, blob, ctype)]
            if ctype == "image/gif":
                embed["image"] = {"url": f"attachment://{fname_att}"}
            else:
                embed["thumbnail"] = {"url": f"attachment://{fname_att}"}
        return {"embeds": [embed]}, files

    async def cmd_animate(self, query: str) -> tuple[dict[str, Any], Files | None]:
        q = query.strip()
        hits = self.db.query_items(q=q, hide_seeds=True, limit=8)["items"]
        it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0] if hits else None)

        if it is not None:
            blob, fname_att, ctype, eff, fcnt = await self.render_item_visual(it, scale=5)
            rel_st = infer_release_status(it)
            obtain = infer_how_to_obtain(it, self.db, self.hub.local.gamedata_snapshot)
            fields = [
                {"name": "release status", "value": f"`{rel_st['label']}` · {rel_st['projected']}", "inline": False},
                {"name": "effects & animations", "value": eff["summary"][:1000], "inline": False},
                {"name": "how to get", "value": obtain["summary"][:500], "inline": False},
                {"name": "price", "value": obtain.get("price", "—")[:500], "inline": False},
            ]
            embed: dict[str, Any] = {
                "title": f"#{it['id']} {it['name']} — {'Animated GIF (' + str(fcnt) + ' frames)' if ctype == 'image/gif' else 'Static Sprite'}",
                "description": strip_gt_colors(it.get("info") or "")[:600],
                "color": SHADE["LEAK"] if ctype == "image/gif" else SHADE["FEATURE"],
                "fields": fields,
            }
            files: Files | None = None
            if blob:
                files = [(fname_att, blob, ctype)]
                embed["image"] = {"url": f"attachment://{fname_att}"}
            return {"embeds": [embed]}, files

        # Fallback: direct ItemRenderer XML lookup by filename (works even for unreleased leaks not in items.dat!)
        rpath = self.find_renderer_xml(q)
        if rpath:
            rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
            eff = summarize_item_effects(None, rdata)
            gif_res = await asyncio.to_thread(render_renderer_gif, rdata, self._sync_load_sheet, 5, rpath.stem)
            embed = {
                "title": f"Renderer Leak: {rpath.stem}" + (f" ({gif_res[1]}f GIF)" if gif_res else ""),
                "description": "**Status:** `LEAK ONLY (Pre-Release)` · **Projected:** TBA (XML renderer)\n\n" + eff["summary"][:1000],
                "color": SHADE["LEAK"],
            }
            if gif_res:
                att = f"{rpath.stem}.gif"
                embed["image"] = {"url": f"attachment://{att}"}
                return {"embeds": [embed]}, [(att, gif_res[0], "image/gif")]
            return {"embeds": [embed]}, None

        return {"content": f"no item or ItemRenderer XML matches `{q}`"}, None

    async def cmd_hunt(self) -> dict[str, Any]:
        result = await self.hub.run_cdn_hunt()
        if result.get("skipped"):
            return {"content": "a hunt is already running"}
        hunt = result.get("hunt", {})
        reports = result.get("asset_reports", [])
        sprites = sum(len(r.get("new_sprite_diffs", [])) for r in reports)
        gamedata = sum(len(r.get("new_gamedata_diffs", [])) for r in reports)
        sheets = sum(len(r.get("new_n_plus_1_sheets", [])) for r in reports)
        return {
            "content": (
                f"hunt done · {len(hunt.get('discovered', []))} buckets live · {len(hunt.get('new_buckets', []))} new · "
                f"{sprites} sprite diffs · {gamedata} gamedata diffs · {sheets} new sheets"
            )
        }

    async def cmd_items_upload(self, attachment: dict[str, Any]) -> dict[str, Any]:
        assert self.web is not None
        if not attachment.get("url"):
            return {"content": "attach an items.dat file"}
        if attachment.get("size", 0) > 64 * 1024 * 1024:
            return {"content": "file too large for an items.dat"}
        async with self.web.get(attachment["url"]) as resp:
            if resp.status != 200:
                return {"content": f"could not download the attachment (HTTP {resp.status})"}
            data = await resp.read()
        alerts = await self.hub.ingest_items_upload(data)
        if not alerts:
            return {"content": "same items.dat as the current one, nothing changed"}
        return {"content": "\n".join(f"**{a['title']}** · {a['summary']}" for a in alerts)[:MAX_CONTENT]}
