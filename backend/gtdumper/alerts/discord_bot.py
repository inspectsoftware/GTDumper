"""Discord bot: posts every find into a Discord category and answers slash commands over the gateway."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from functools import partial
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from urllib.parse import parse_qsl, urlencode

import aiohttp
from PIL import Image

from ..db import FEED_TABLES
from ..parsers.item_animator import (
    parse_item_renderer_full,
    render_renderer_gif,
    render_standard_item_gif,
    summarize_item_effects,
)
from ..parsers.rttex import crop_sprite_cell, decode_rttex_file, guess_cell_size, image_to_png_bytes
from ..parsers.showitem_renderer import render_showitem_sheet_gif
from ..parsers.visual_studio import (
    render_avatar_tryon_gif,
    render_player_chart_png,
    render_showcase_card_png,
)
from ..parsers.watermark import watermark_png_bytes
from ..trackers.versions import UnknownVersion, compare_versions, list_versions
from .autocomplete import suggest
from .intelligence_tools import (
    build_feature_dossiers,
    build_item_lifecycle,
    build_splice_tree,
    scan_trade_lock_calendar,
)
from .leaks import (
    LEAK_CLASSES,
    STORE_BANNER,
    UNRELEASED,
    collect_leaks,
    filter_leaks,
    first_sightings,
    group_probable_items,
    leak_kind,
)
from .previews import item_preview, recap_image, renderer_preview, weather_machine_frames
from .priority_sorter import (
    infer_how_to_obtain,
    infer_release_status,
    score_event,
    score_gamedata_diff,
    sort_item_release_batch,
    strip_gt_colors,
)

from .recap import build_recap, recap_sections, recap_summary
from .watches import WatchError, add_watch, match_rows, normalize_term

if TYPE_CHECKING:
    from ..trackers.scheduler import IntelligenceHub

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
AKAMAI_BASE = "https://ubistatic-a.akamaihd.net/0098"
LEAKS, SPRITES, CODE, INFO = "item-leaks", "sprites", "code-diffs", "items-info"
GAMEDATA, STATUS = "gamedata", "servers-status"
FALLBACK = {GAMEDATA: CODE, STATUS: INFO}
STATUS_CATEGORIES = {"SERVER", "WOTD", "TRACKER_HEALTH"}
SHADE = {"LEAK": 0xF0F0F0, "CRITICAL": 0xD0D0D0, "FEATURE": 0xB9B9B9, "UPDATE": 0x6F6F6F, "INFO": 0x3A3A3A}
POSTED_FROM_OWN_TABLE = {"GAMEDATA", "SPRITE_UPDATE"}
NOISE_TITLES = ("`meta` Token Rotated",)
LEAK_ITEM_CHANGES = {"ADDED", "UN_NULLED", "RENAMED"}
ITEM_SIGN = {"ADDED": "+", "REMOVED": "-", "UN_NULLED": "!", "RENAMED": "~", "MODIFIED": "~"}
MAX_CONTENT = 1990
MANAGE_GUILD = "32"
PRE_WATERMARKED_PREFIXES = ("showcase_", "chart_", "wear_")

ROLE_SPECS: list[tuple[str, str, str, int]] = [
    ("item_leaks", "GT Item Leaks", "Pre-release sprites, new items & renderers", 0xE6E6E6),
    ("store_iap", "GT Store & IAP", "Store banners, IAP packs & Grow Passes", 0xCCCCCC),
    ("code_diffs", "GT Code Diffs", "GameData, RmlUi & client binary diffs", 0xB0B0B0),
    ("maintenance", "GT Maintenance", "Server maintenance & client updates", 0x949494),
    ("trade_unlocks", "GT Trade Unlocks", "Immortal & IAP trade-lock unlock alerts", 0xDCDCDC),
]

STRING, INTEGER, ATTACHMENT = 3, 4, 11
COMMANDS: list[dict[str, Any]] = [
    {"name": "status", "description": "Servers, maintenance, players + 24h chart, client version, CDN bucket & WOTD"},
    {
        "name": "leaks",
        "description": "Leaked sprites: still unreleased, already released, particles, or grouped into probable items",
        "options": [
            {
                "type": STRING,
                "name": "show",
                "description": "Which leaks (default: still unreleased)",
                "choices": [
                    {"name": "Still unreleased", "value": "unreleased"},
                    {"name": "Probable items", "value": "items"},
                    {"name": "Already released", "value": "released"},
                    {"name": "Particles", "value": "particles"},
                ],
            },
            {"type": STRING, "name": "sheet", "description": "Only this sheet, e.g. tiles_page18 or store_buttons44"},
            {"type": INTEGER, "name": "count", "description": "How many per page (1-10)", "min_value": 1, "max_value": 10},
        ],
    },
    {
        "name": "sprite",
        "description": "Render one sprite cell from a sheet (including pets & store_buttons)",
        "options": [
            {"type": STRING, "name": "sheet", "description": "Sheet name or path, e.g. tiles_page18 or game/pets/p_cryvern", "required": True},
            {"type": INTEGER, "name": "x", "description": "Cell column", "required": True, "min_value": 0},
            {"type": INTEGER, "name": "y", "description": "Cell row", "required": True, "min_value": 0},
            {"type": INTEGER, "name": "scale", "description": "Upscale 1-8 (default 6)", "min_value": 1, "max_value": 8},
        ],
    },
    {
        "name": "sheet",
        "description": "Render a whole .rttex sprite sheet (including pets & store banners)",
        "options": [{"type": STRING, "name": "name", "description": "Sheet name, e.g. player_cosmetics4 or store_buttons44", "required": True}],
    },
    {
        "name": "item",
        "description": "Look up an item in items.dat by id or name (with price, status & GIF)",
        "options": [{"type": STRING, "name": "query", "description": "Item id or part of its name", "required": True}],
    },
    {"name": "buckets", "description": "Known Akamai CDN buckets, live and staging"},
    {"name": "priority", "description": "Latest high-priority item releases (with how to get & price), leaks & code diffs"},
    {
        "name": "howtoget",
        "description": "Deduce how to obtain any Growtopia item (recipe, event, pass, store, price)",
        "options": [{"type": STRING, "name": "query", "description": "Item id or name", "required": True}],
    },
    {
        "name": "animate",
        "description": "Render a sorted multi-stage animated GIF & full visual/particle FX breakdown",
        "options": [{"type": STRING, "name": "query", "description": "Item name, id, or ItemRenderer XML name", "required": True}],
    },
    {
        "name": "showitem",
        "description": "Full animated visual dossier GIF for ANY item (icon, stats, price, avatar preview, all forms & FX)",
        "options": [{"type": STRING, "name": "query", "description": "Any Growtopia item name or id", "required": True}],
    },
    {
        "name": "wear",
        "description": "Render an animated GIF of a Growtopia avatar wearing ANY leaked or live item combo",
        "options": [
            {
                "type": STRING,
                "name": "items",
                "description": "Comma-separated item names/IDs (e.g. Immortal Giant Eye Head, Immortal Razor Wings)",
                "required": True,
            }
        ],
    },
    {
        "name": "unlocks",
        "description": "Trade-lock unlock calendar for Immortal & paid IAP items (exact dates & countdowns)",
        "options": [
            {"type": INTEGER, "name": "days", "description": "Days ahead to show (default 180)", "min_value": 7, "max_value": 365}
        ],
    },
    {
        "name": "recipe",
        "description": "Full recursive splice tree down to base seeds, grow times & what it splices into",
        "options": [{"type": STRING, "name": "query", "description": "Item name or id", "required": True}],
    },
    {
        "name": "sound",
        "description": "Play/download sound effects (.wav/.ogg) linked to an item, XML renderer, or audio name",
        "options": [{"type": STRING, "name": "query", "description": "Item name, id, or audio filename", "required": True}],
    },
    {
        "name": "showcase",
        "description": "Generate a branded Growtopia Uncovered watermarked showcase infographic grid PNG",
        "options": [
            {
                "type": STRING,
                "name": "mode",
                "description": "items (latest top items), leaks (unreleased sprites), or store (store banners)",
                "choices": [
                    {"name": "Latest Top Items", "value": "items"},
                    {"name": "Unreleased Sprite Leaks", "value": "leaks"},
                    {"name": "Store Banner Leaks", "value": "store"},
                ],
            }
        ],
    },
    {"name": "dossiers", "description": "Unified feature dossiers correlating RmlUi models, feature flags, Localization & RPCs"},
    {
        "name": "lifecycle",
        "description": "Trace an item's full Leak -> XML -> items.dat -> Trade Unlock timeline",
        "options": [{"type": STRING, "name": "query", "description": "Item name or id", "required": True}],
    },
    {
        "name": "roles",
        "description": "Post an interactive notification role-picker panel in this channel",
        "default_member_permissions": MANAGE_GUILD,
    },
    {
        "name": "compare",
        "description": "Compare any two archived items.dat versions",
        "options": [
            {"type": STRING, "name": "old", "description": "Older version (default: the one before the newest)"},
            {"type": STRING, "name": "new", "description": "Newer version (default: the newest)"},
        ],
    },
    {
        "name": "recap",
        "description": "Everything one game update brought: new items, leaks, data and code changes, prices",
        "options": [{"type": STRING, "name": "version", "description": "items.dat version (default: the newest)"}],
    },
    {
        "name": "watch",
        "description": "Get pinged when an item, sheet or keyword shows up in anything new",
        "options": [{"type": STRING, "name": "term", "description": "Item name or id, sheet name, or any word", "required": True}],
    },
    {
        "name": "unwatch",
        "description": "Stop watching something",
        "options": [{"type": STRING, "name": "term", "description": "What to stop watching", "required": True}],
    },
    {"name": "watches", "description": "Show your watchlist"},
    {"name": "hunt", "description": "Run a CDN hunt now", "default_member_permissions": MANAGE_GUILD},
    {
        "name": "items-upload",
        "description": "Load a newer items.dat (diffs against the current one and posts the changes)",
        "default_member_permissions": MANAGE_GUILD,
        "options": [{"type": ATTACHMENT, "name": "file", "description": "items.dat", "required": True}],
    },
]

AUTOCOMPLETED = {"sheet", "query", "items", "old", "new", "version", "term"}
for _command in COMMANDS:
    for _option in _command.get("options", []):
        if _option["type"] == STRING and "choices" not in _option:
            if _option["name"] in AUTOCOMPLETED or (_command["name"], _option["name"]) == ("sheet", "name"):
                _option["autocomplete"] = True

INTERACTION_COMMAND, INTERACTION_BUTTON, INTERACTION_AUTOCOMPLETE = 2, 3, 4
EPHEMERAL = 64
PRIVATE_COMMANDS = {"watch", "unwatch", "watches"}
PAGED_COMMANDS = {"leaks", "compare", "unlocks", "dossiers"}
PAGE_PREFIX = "gt_page:"
MAX_CUSTOM_ID = 100
LEAK_VIEWS = {"unreleased": ("UNRELEASED", "SPRITE"), "released": ("RELEASED", ""), "particles": ("UNRELEASED", "PARTICLE")}

log = logging.getLogger("gtdumper.discord")

Files = list[tuple[str, bytes, str]]
CommandResult = tuple[dict[str, Any], Files | None]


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


def sheet_rel_path(name: str) -> str:
    """Normalize a sheet reference preserving subdirectories like `game/pets/p_cryvern.rttex`."""
    rel = name.strip().replace("\\", "/").lstrip("/")
    if rel.lower().startswith("cache/"):
        rel = rel[6:]
    if not rel.lower().endswith(".rttex"):
        rel += ".rttex"
    return rel


def matched_items(cell: dict[str, Any]) -> list[dict[str, Any]]:
    return cell.get("matched_items") or json.loads(cell.get("matched_items_json") or "[]")


def page_of(entries: list[Any], page: int, size: int) -> tuple[list[Any], int, int]:
    """`(entries on the page, page, page count)`, with an out-of-range page moved to the nearest one."""
    pages = max(1, -(-len(entries) // size))
    page = min(max(1, page), pages)
    return entries[(page - 1) * size : page * size], page, pages


def add_pager(payload: dict[str, Any], command: str, opts: dict[str, Any], page: int, pages: int) -> dict[str, Any]:
    """Buttons that run the same command again on another page; everything they need is in their id."""
    if pages < 2:
        payload["components"] = []
        return payload
    kept = {k: v for k, v in opts.items() if v not in ("", None)}

    def button(label: str, target: int, role: str) -> dict[str, Any]:
        custom_id = f"{PAGE_PREFIX}{command}?{urlencode({**kept, 'page': target, 'b': role})}"
        return {
            "type": 2, "style": 2, "label": label, "custom_id": custom_id[:MAX_CUSTOM_ID],
            "disabled": role == "here" or not 1 <= target <= pages or len(custom_id) > MAX_CUSTOM_ID,
        }

    row = [button("Previous", page - 1, "prev"), button(f"{page} / {pages}", page, "here"), button("Next", page + 1, "next")]
    payload["components"] = [{"type": 1, "components": row}]
    return payload


def read_page_id(custom_id: str) -> tuple[str, dict[str, str]]:
    command, _, query = custom_id.removeprefix(PAGE_PREFIX).partition("?")
    return command, dict(parse_qsl(query))


def interaction_user(it: dict[str, Any]) -> str:
    user = (it.get("member") or {}).get("user") or it.get("user") or {}
    return str(user.get("id") or "")


def version_id(typed: str, default: int | None) -> int | None:
    clean = typed.strip().lstrip("#")
    if not clean:
        return default
    if not clean.isdigit():
        raise UnknownVersion("Pick a version from the suggestions.")
    return int(clean)


def evidence_text(evidence: dict[str, Any]) -> str:
    parts = [
        "sprite" if evidence["sprite"] else "",
        "icon" if evidence["icon"] else "",
        f"renderer `{evidence['renderer']}`" if evidence["renderer"] else "",
        f"reserved id #{evidence['reserved_id']}" if evidence["reserved_id"] else "",
        f"{len(evidence['sound'])} sound(s)" if evidence["sound"] else "",
        "text: " + ", ".join(str(v) for v in evidence["text"].values())[:200] if evidence["text"] else "",
        f"{evidence['effects']} effect cell(s)" if evidence["effects"] else "",
        "store art from the same days" if evidence["store_art"] else "",
    ]
    return "Found: " + ", ".join(p for p in parts if p)


def compare_lines(diff: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for key in ("added", "un_nulled", "renamed", "removed", "modified"):
        for entry in diff[key]:
            item = entry["item"]
            if item["is_seed"]:
                continue
            sign = ITEM_SIGN[entry["change_type"]]
            before = f"{entry['old_name']} → " if entry.get("old_name") else ""
            changed = f" · {', '.join(entry['changes'])}" if key == "modified" else ""
            lines.append(f"`{sign}` #{entry['id']} {before}**{item['name']}**{changed}")
    return lines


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
        self._last_status_board_at: float = 0.0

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
                if ctype == "image/png" and not name.startswith(PRE_WATERMARKED_PREFIXES):
                    try:
                        blob = await asyncio.to_thread(watermark_png_bytes, blob)
                    except Exception as exc:
                        log.warning("watermark failed for %s: %s", name, exc)
                wm_files.append((name, blob, ctype))
        for attempt in range(8):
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
                if resp.status >= 500 and attempt < 3:
                    await asyncio.sleep(2**attempt)
                    continue
                if resp.status >= 400:
                    raise DiscordError(resp.status, (await resp.text())[:300])
                return None if resp.status == 204 else await resp.json(content_type=None)
        raise DiscordError(429, "still rate limited after 8 retries")

    async def setup(self) -> None:
        me = await self.api("GET", "/users/@me")
        category_id = self.config.discord_category_id
        category = await self.api("GET", f"/channels/{category_id}")
        self.guild_id = category["guild_id"]
        channels = await self.api("GET", f"/guilds/{self.guild_id}/channels")
        self.channels = {c["name"]: c["id"] for c in channels if c.get("parent_id") == category_id and c["type"] in (0, 5)}
        self.app_id = me["id"]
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
                if time.time() - self._last_status_board_at >= 180:
                    await self.update_live_status_board()
                    self._last_status_board_at = time.time()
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
        allow_roles: list[str] | None = None,
    ) -> dict[str, Any] | None:
        if not channel_id:
            return None
        if allow_everyone or allow_user_ping or allow_roles:
            am: dict[str, Any] = {"parse": ["everyone"] if allow_everyone else []}
            if allow_user_ping:
                am["users"] = [allow_user_ping]
            if allow_roles:
                am["roles"] = allow_roles
            payload["allowed_mentions"] = am
        else:
            payload.setdefault("allowed_mentions", {"parse": []})
        try:
            res = await self.api("POST", f"/channels/{channel_id}/messages", payload, files)
            return res if isinstance(res, dict) else None
        except DiscordError as exc:
            if exc.status in (400, 413):
                log.warning("discord rejected a message to %s, skipping it: %s", channel_id, exc)
                return None
            if exc.status == 404:
                self.app_id = ""
            raise

    async def post(self, channel: str, payload: dict[str, Any], files: Files | None = None) -> dict[str, Any] | None:
        channel_id = self.channels.get(channel) or self.channels.get(FALLBACK.get(channel, INFO)) or self.channels.get(INFO)
        if not channel_id:
            return None
        return await self.post_to_id(channel_id, payload, files)

    def priority_channel_id(self) -> str:
        return (
            self.config.discord_priority_channel_id
            or self.channels.get("priority-alerts")
            or self.channels.get("priority")
            or self.channels.get(LEAKS, "")
        )

    def optin_role_id(self, role_key: str) -> str:
        roles = self.db.get_setting("optin_roles", {}) or {}
        return str(roles.get(role_key) or "")

    def ping_prefix(self, priority: str, role_key: str = "") -> str:
        uid = self.config.discord_ping_user_id
        rid = self.optin_role_id(role_key) if role_key else ""
        mentions = ["@everyone"]
        if uid:
            mentions.append(f"<@{uid}>")
        if rid:
            mentions.append(f"<@&{rid}>")
        return f"{' '.join(mentions)} **[{priority} PRIORITY]** "

    async def post_priority(
        self,
        payload: dict[str, Any],
        files: Files | None = None,
        role_key: str = "",
    ) -> dict[str, Any] | None:
        cid = self.priority_channel_id()
        if not cid:
            return None
        rid = self.optin_role_id(role_key) if role_key else ""
        try:
            return await self.post_to_id(
                cid,
                payload,
                files,
                allow_user_ping=self.config.discord_ping_user_id,
                allow_everyone=True,
                allow_roles=[rid] if rid else None,
            )
        except (DiscordError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.warning("priority ping to %s failed: %s", cid, exc)
            return None

    async def crop_item_icon(self, item: dict[str, Any], scale: int = 4) -> bytes | None:
        tex = item.get("texture") or ""
        if not tex:
            return None
        img = await self.sheet_image(sheet_rel_path(tex))
        if img is None:
            return None
        cell = guess_cell_size(tex, img.width, img.height)
        tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
        return await asyncio.to_thread(lambda: image_to_png_bytes(crop_sprite_cell(img, tx, ty, cell_size=cell, scale=scale)))

    def find_renderer_xml(self, filename: str) -> Path | None:
        return self.hub.local.find_renderer_xml(filename)

    def _sync_load_sheet(self, name: str) -> Image.Image | None:
        # Preserve relative path (`game/pets/p_cryvern.rttex`, `interface/large/store_buttons/...`)!
        path = self.hub.local.resolve_sheet_path(sheet_rel_path(name))
        if path is None:
            return None
        try:
            img, _ = decode_rttex_file(path)
            return img
        except Exception:
            return None

    async def ensure_renderer_sheets(self, rdata: dict[str, Any]) -> None:
        """Ensure every sprite sheet referenced by an ItemRenderer XML (including `game/pets/*`) is downloaded."""
        for sp in (rdata.get("sprites") or {}).values():
            fref = sp.get("file") or ""
            if not fref:
                continue
            rel = sheet_rel_path(fref)
            if self.hub.local.resolve_sheet_path(rel) is None:
                await self.download_sheet(rel)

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

        # Ensure item's own base texture is present for fallback
        if item.get("texture") and self.hub.local.resolve_sheet_path(sheet_rel_path(item["texture"])) is None:
            await self.download_sheet(sheet_rel_path(item["texture"]))

        # 1. Try XML ItemRenderer animated GIF (ensuring `game/pets/*` & all sheets are downloaded first!)
        if rdata:
            await self.ensure_renderer_sheets(rdata)
            try:
                gif_res = await asyncio.to_thread(
                    render_renderer_gif, rdata, self._sync_load_sheet, scale, item.get("name", ""), item
                )
                if gif_res:
                    return gif_res[0], f"item_{item['id']}.gif", "image/gif", effects, gif_res[1]
            except Exception as exc:
                log.warning("XML GIF render failed for %s: %s", rfile, exc)

        # 2. Try standard multi-frame animated GIF (animated foregrounds / wearables)
        if item.get("texture"):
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
        feeds: dict[str, Callable[[], Awaitable[None]]] = {
            "events": lambda: self.drain("events", self.post_events),
            "sprites": self.feed_sprites,
            "gamedata": self.feed_gamedata,
            "items": lambda: self.drain("item_diffs", self.post_items, batch=500),
            "watches": self.feed_watches,
        }
        for name, feed in feeds.items():
            try:
                await feed()
            except DiscordError as exc:
                log.warning("discord %s feed paused: %s", name, exc)
            except Exception:
                log.exception("discord %s feed error", name)

    async def feed_watches(self) -> None:
        """One message per watching person and round, so a big update never floods anybody."""
        watches = self.db.list_watches()
        hits: dict[tuple[str, str], list[str]] = {}
        cursors: dict[str, int] = {}
        for table in FEED_TABLES:
            key = f"discord_cursor_watch_{table}"
            newest = self.db.last_row_id(table)
            cursor = int(self.db.get_setting(key, newest))
            cursors[key] = newest
            while watches and cursor < newest and (rows := self.db.rows_after(table, cursor, 500)):
                for watch, line in await asyncio.to_thread(match_rows, self.db, table, rows, watches):
                    hits.setdefault((watch["user_id"], watch["channel_id"]), []).append(f"• {line}")
                cursor = rows[-1]["id"]
                cursors[key] = max(newest, cursor)
        for key, cursor in cursors.items():
            self.db.set_setting(key, cursor)
        for (user_id, channel_id), lines in hits.items():
            unique = list(dict.fromkeys(lines))
            shown = chunk_lines(unique, 1700)[0]
            more = f"\n… and {len(unique) - len(shown)} more" if len(unique) > len(shown) else ""
            content = f"<@{user_id}> from your watchlist:\n" + "\n".join(shown) + more
            try:
                await self.post_to_id(channel_id, {"content": content}, allow_user_ping=user_id)
            except DiscordError as exc:
                log.warning("watch ping to channel %s failed: %s", channel_id, exc)

    async def feed_sprites(self) -> None:
        leaked: list[dict[str, Any]] = []
        try:
            await self.drain("sprite_diffs", partial(self.post_sprites, leaked=leaked), batch=200)
        finally:
            await self.ping_sprites(leaked)

    async def feed_gamedata(self) -> None:
        priority_hits: list[tuple[dict[str, Any], dict[str, Any]]] = []
        try:
            await self.drain("gamedata_diffs", partial(self.post_gamedata, priority_hits=priority_hits), batch=20)
        finally:
            await self.ping_gamedata(priority_hits)

    async def post_events(self, rows: list[dict[str, Any]]) -> None:
        for ev in rows:
            channel = event_channel(ev)
            if ev["category"] == "TRACKER_HEALTH":
                await self.post_health_alert(ev)
                channel = None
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
                    embed = await asyncio.to_thread(self.event_embed, ev)
                    if files and files[0][2].startswith("image/"):
                        embed["image"] = {"url": f"attachment://{files[0][0]}"}
                    await self.post(channel, {"embeds": [embed]}, files)

            # Priority Sorter: ping owner + @everyone + opt-in role in priority channel for P0/P1 events!
            scored = score_event(ev)
            if scored["should_ping"] and self.priority_channel_id():
                ev_role = (
                    "maintenance" if ev["category"] in ("SERVER", "STORE_RELEASE", "CLIENT_UPDATE")
                    else "trade_unlocks" if ev["category"] == "TRADE_UNLOCK"
                    else "code_diffs" if ev["category"] in ("BINARY", "BETA_SERVER")
                    else "item_leaks"
                )
                prefix = self.ping_prefix(scored["priority"], role_key=ev_role)
                if diff_text:
                    header = f"{prefix}**{ev['title']}**\n{ev['summary'][:260]}\n"
                    block, truncated = code_block("diff", diff_text, MAX_CONTENT - len(header))
                    pfiles = [("code_diff.diff", diff_text.encode("utf-8"), "text/plain")] if truncated else None
                    await self.post_priority({"content": (header + block)[:MAX_CONTENT]}, pfiles, role_key=ev_role)
                else:
                    pembed = self.event_embed(ev)
                    pembed["footer"] = {"text": f"{scored['priority']} · {scored['reason']}"}
                    if files and files[0][2].startswith("image/"):
                        pembed["image"] = {"url": f"attachment://{files[0][0]}"}
                    await self.post_priority({"content": prefix + ev["title"][:200], "embeds": [pembed]}, files, role_key=ev_role)

            self.db.set_setting("discord_cursor_events", ev["id"])

    async def post_health_alert(self, ev: dict[str, Any]) -> None:
        owner = self.config.discord_ping_user_id
        payload: dict[str, Any] = {"embeds": [self.event_embed(ev)]}
        if owner:
            payload |= {"content": f"<@{owner}>", "allowed_mentions": {"parse": [], "users": [owner]}}
        await self.post(STATUS, payload)

    async def event_files(self, ev: dict[str, Any]) -> Files | None:
        payload = json.loads(ev.get("payload_json") or "{}")
        cat = ev["category"]
        if cat == "PRE_RELEASE_SHEET":
            rel = sheet_rel_path(payload.get("asset_path", ""))
            img = await self.sheet_image(rel, payload.get("bucket_id", ""))
            if img is None:
                return None
            png = await asyncio.to_thread(image_to_png_bytes, img)
            return [(Path(rel).name.replace(".rttex", ".png"), png, "image/png")]
        if cat == "AUDIO_LEAK":
            out_files: Files = []
            for af in (payload.get("files") or [])[:5]:
                apath = self.hub.local.resolve_audio_path(af.get("rel_path") or af.get("name") or "")
                if apath and apath.is_file() and apath.stat().st_size <= 8 * 1024 * 1024:
                    ctype = "audio/ogg" if apath.suffix.lower() == ".ogg" else "audio/wav"
                    out_files.append((apath.name, apath.read_bytes(), ctype))
            return out_files or None
        if cat == "UPDATE_RECAP" and payload.get("image"):
            image = self.config.renders_dir / payload["image"]
            return [(f"showcase_{image.name}", image.read_bytes(), "image/png")] if image.is_file() else None
        if cat == "TRADE_UNLOCK":
            iid = int(payload.get("item_id") or 0)
            if iid:
                it = self.db.get_item(iid)
                if it:
                    blob, fname, ctype, _, _ = await self.render_item_visual(it, scale=4)
                    if blob:
                        return [(fname, blob, ctype)]
        return None

    def event_embed(self, ev: dict[str, Any]) -> dict[str, Any]:
        payload = json.loads(ev.get("payload_json") or "{}")
        if ev["category"] == "UPDATE_RECAP":
            try:
                recap = build_recap(
                    self.config, self.db, self.hub.local.gamedata_snapshot, payload["snapshot_id"], payload["previous_snapshot_id"]
                )
                return self.recap_embed(recap)
            except UnknownVersion:
                pass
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

    @staticmethod
    def recap_embed(recap: dict[str, Any]) -> dict[str, Any]:
        fields = []
        for title, lines in recap_sections(recap):
            shown = chunk_lines(lines, 900)[0]
            more = f"\n… and {len(lines) - len(shown)} more" if len(lines) > len(shown) else ""
            fields.append({"name": f"{title} ({len(lines)})", "value": "\n".join(shown) + more, "inline": False})
        return {
            "title": recap["title"][:256],
            "description": recap_summary(recap),
            "color": SHADE["LEAK"],
            "timestamp": iso(recap["to"]),
            "footer": {"text": "Growtopia Uncovered"},
            "fields": fields,
        }

    async def post_sprites(self, rows: list[dict[str, Any]], leaked: list[dict[str, Any]]) -> None:
        def group_key(r: dict[str, Any]) -> tuple[str, str, str]:
            return r["bucket_id"], r["sheet_name"], r["classification"]

        leak_map: dict[str, Any] = self.db.get_setting("leak_msg_map", {}) or {}
        leak_map_dirty = False

        for (bucket, sheet, cls), group in groupby(first_sightings(self.db, rows), key=group_key):
            cells = list(group)
            for i in range(0, len(cells), 10):
                chunk = cells[i : i + 10]
                is_particle = leak_kind(sheet) == "PARTICLE"
                label = "store banner" if cls == STORE_BANNER else ("unreleased" if cls == UNRELEASED else cls.lower().replace("_", " "))
                if is_particle:
                    label += " particle"
                header = f"**{sheet}** · bucket `{bucket or 'local'}` · {len(chunk)} {label} cell(s)"
                message = self.sprite_message(chunk, header)
                if message:
                    posted = await self.post(SPRITES, *message)
                    if posted and cls == UNRELEASED and posted.get("id") and posted.get("channel_id"):
                        for c in chunk:
                            lk = f"{Path(c['sheet_name']).name.lower()}:{int(c['tx'])}:{int(c['ty'])}"
                            leak_map[lk] = {
                                "guild_id": self.guild_id,
                                "channel_id": posted["channel_id"],
                                "message_id": posted["id"],
                            }
                            leak_map_dirty = True
                self.db.set_setting("discord_cursor_sprite_diffs", chunk[-1]["id"])
                if cls in LEAK_CLASSES and not is_particle:
                    leaked.extend(chunk)
        self.db.set_setting("discord_cursor_sprite_diffs", rows[-1]["id"])

        if leak_map_dirty:
            if len(leak_map) > 2000:
                leak_map = dict(list(leak_map.items())[-1500:])
            self.db.set_setting("leak_msg_map", leak_map)

    async def ping_sprites(self, leaked: list[dict[str, Any]]) -> None:
        unreleased_batch = [c for c in leaked if c["classification"] == UNRELEASED]
        banner_batch = [c for c in leaked if c["classification"] == STORE_BANNER]

        # Send ONE consolidated P0 priority ping for Unreleased Pre-Release Sprites (+ branded showcase PNG!)
        if unreleased_batch and self.priority_channel_id():
            sheets = sorted({c["sheet_name"] for c in unreleased_batch})
            buckets = sorted({c["bucket_id"] or "local" for c in unreleased_batch})
            header = (
                f"{self.ping_prefix('P0', role_key='item_leaks')}**{len(unreleased_batch)} Unreleased Pre-Release Sprite(s) Leaked!**\n"
                f"Status: `LEAK ONLY (Pre-Release)` · Projected: `TBA (not in items.dat yet)`\n"
                f"Sheets: `{', '.join(sheets[:6])}` · Bucket: `{', '.join(buckets[:3])}`"
            )
            msg = self.sprite_message(unreleased_batch[:6], header)
            if msg:
                payload, files = msg
                if len(unreleased_batch) >= 2:
                    sc_bytes = await self._build_leak_showcase_png(unreleased_batch[:12], "UNRELEASED PRE-RELEASE SPRITES")
                    if sc_bytes:
                        files = [("showcase_leaks.png", sc_bytes, "image/png")] + files
                        payload["embeds"].insert(0, {
                            "title": f"Leak Showcase Sheet ({len(unreleased_batch)} cells)",
                            "color": SHADE["LEAK"],
                            "image": {"url": "attachment://showcase_leaks.png"},
                        })
                await self.post_priority(payload, files, role_key="item_leaks")

        # Dedicated P0 alert for Store Banner / IAP Pack Leaks (`store_buttons*` / `gui_shop_buybanner*`)!
        if banner_batch and self.priority_channel_id():
            sheets = sorted({c["sheet_name"] for c in banner_batch})
            buckets = sorted({c["bucket_id"] or "local" for c in banner_batch})
            header = (
                f"{self.ping_prefix('P0', role_key='store_iap')}**{len(banner_batch)} New Store Banner / IAP Pack Graphic(s) Leaked!**\n"
                f"Status: `LEAK ONLY (Store Art)` · Sheets: `{', '.join(sheets[:4])}` · Bucket: `{', '.join(buckets[:3])}`"
            )
            msg = self.sprite_message(banner_batch[:6], header)
            if msg:
                await self.post_priority(*msg, role_key="store_iap")

    def sprite_message(self, cells: list[dict[str, Any]], header: str) -> tuple[dict[str, Any], Files] | None:
        embeds: list[dict[str, Any]] = []
        files: Files = []
        for c in cells:
            is_leak = c["classification"] in (UNRELEASED, STORE_BANNER)
            rel = (c.get("side_by_side_png") if not is_leak else "") or c.get("new_png") or c.get("old_png")
            path = self.config.renders_dir / rel if rel else None
            if not path or not path.exists():
                continue
            name = f"cell_{c['id']}.png"
            if c["classification"] == STORE_BANNER:
                owner = "Store IAP Pack / Buy Banner Artwork"
            else:
                owner = ", ".join(f"#{it['id']} {it['name']}" for it in matched_items(c)[:3]) or "not in items.dat"
            if c.get("status") == "RELEASED":
                owner = c["status_label"]
            embeds.append({
                "title": f"{c['sheet_name']} ({c['tx']},{c['ty']})",
                "description": f"{owner}\n{c['changed_pixels']} px changed",
                "color": SHADE["LEAK"] if is_leak else SHADE["UPDATE"],
                "image": {"url": f"attachment://{name}"},
            })
            files.append((name, path.read_bytes(), "image/png"))
        if not embeds:
            return None
        return {"content": header, "embeds": embeds}, files

    async def post_gamedata(
        self, rows: list[dict[str, Any]], priority_hits: list[tuple[dict[str, Any], dict[str, Any]]]
    ) -> None:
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

    async def ping_gamedata(self, priority_hits: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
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
                    rpath = self.find_renderer_xml(r["asset_path"])
                    rendered_gif = False
                    if rpath:
                        try:
                            preview = await renderer_preview(self.hub, rpath)
                            if preview:
                                blob, mime, frames = preview
                                att = f"rend_{r['id']}.{mime.split('/')[1]}"
                                pfiles.append((att, blob, mime))
                                eff = summarize_item_effects(None, await asyncio.to_thread(parse_item_renderer_full, rpath))
                                moving = f" ({frames}f animated)" if frames > 1 else ""
                                embeds.append({
                                    "title": f"New {r['category']}: {Path(fname).stem}{moving}",
                                    "description": (
                                        f"**Status:** `LEAK ONLY (Pre-Release)` · **Projected:** TBA\n"
                                        f"{eff['summary'][:500]}"
                                    ),
                                    "color": SHADE["LEAK"],
                                    "image": {"url": f"attachment://{att}"},
                                })
                                rendered_gif = True
                        except Exception as exc:
                            log.warning("renderer preview failed for %s: %s", fname, exc)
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
                    "content": f"{self.ping_prefix(top_prio, role_key='code_diffs')}**{len(priority_hits)} Important GameData / Feature Change(s)**",
                    "embeds": [summary_embed] + embeds[:5],
                },
                pfiles or None,
                role_key="code_diffs",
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
        leak_map: dict[str, Any] = self.db.get_setting("leak_msg_map", {}) or {}

        for entry in ranked[:15]:
            rel_st = entry.get("release_status") or infer_release_status(entry.get("item"), entry["was_previously_leaked"])
            reasons = ", ".join(entry["reasons"][:3])
            obtain_str = entry["obtain"]["summary"]
            price_str = entry["obtain"].get("price") or ""
            price_line = f"  ↳ Price: {price_str}\n" if price_str else ""
            orig_jump = ""
            it_obj = entry.get("item")
            if it_obj and it_obj.get("texture"):
                lk = f"{Path(it_obj['texture']).name.lower()}:{int(it_obj.get('texture_x') or 0)}:{int(it_obj.get('texture_y') or 0)}"
                om = leak_map.get(lk)
                if om and om.get("guild_id") and om.get("channel_id") and om.get("message_id"):
                    orig_jump = f"  ↳ Original leak: https://discord.com/channels/{om['guild_id']}/{om['channel_id']}/{om['message_id']}\n"
            lines.append(
                f"**#{entry['item_id']} {entry['name']}** `[{entry['priority']} · {rel_st['label']}]`\n"
                f"  ↳ Projected: `{rel_st['projected']}`\n"
                f"  ↳ How to get: {obtain_str}\n"
                f"{price_line}"
                f"{orig_jump}"
                f"  ↳ Signals: `{reasons}`"
            )

            # Attach animated GIF (or cropped 4x PNG fallback) + effects for the top 5 most important items!
            if len(files) < 5 and it_obj:
                blob, fname_att, ctype, eff, fcnt = await self.render_item_visual(it_obj, scale=4)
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
                    if ctype == "image/gif":
                        embed_item["image"] = {"url": f"attachment://{fname_att}"}
                    else:
                        embed_item["thumbnail"] = {"url": f"attachment://{fname_att}"}
                    embeds.append(embed_item)

        main_embed: dict[str, Any] = {
            "title": heading,
            "description": "\n".join(lines)[:4000],
            "color": SHADE["LEAK"] if top_prio == "P0" else SHADE["FEATURE"],
            "footer": {"text": f"Priority Sorter · showing top {min(15, len(ranked))} of {len(ranked)} important items"},
        }
        # Auto-attach a branded Growtopia Uncovered showcase grid PNG when >= 2 priority items release together!
        if len(ranked) >= 2:
            sc_items = [e["item"] for e in ranked[:12] if e.get("item")]
            sc_bytes = await self._build_item_showcase_png(sc_items, heading[:46])
            if sc_bytes:
                files.insert(0, ("showcase_release.png", sc_bytes, "image/png"))
                main_embed["image"] = {"url": "attachment://showcase_release.png"}

        content = (
            f"{self.ping_prefix(top_prio, role_key='item_leaks')}**{heading}**"
            if include_ping
            else f"**{heading}**"
        )
        return {"content": content[:MAX_CONTENT], "embeds": [main_embed] + embeds[:5]}, (files or None)

    async def post_items(self, rows: list[dict[str, Any]]) -> None:
        for _, group in groupby(rows, key=lambda r: r["new_snapshot_id"]):
            changes = list(group)
            messages: list[tuple[str, str]] = []
            for channel, wanted in ((LEAKS, True), (INFO, False)):
                lines = [self.item_line(r) for r in changes if (r["change_type"] in LEAK_ITEM_CHANGES) == wanted]
                header = "**items.dat changes**\n" if wanted else "**items.dat modified items**\n"
                for chunk in chunk_lines(lines, MAX_CONTENT - len(header) - 20):
                    block, _ = code_block("diff", "\n".join(chunk), MAX_CONTENT - len(header))
                    messages.append((channel, header + block))

            progress = self.db.get_setting("discord_item_progress", {}) or {}
            sent = progress.get("sent", 0) if progress.get("first_id") == changes[0]["id"] else 0
            for index, (channel, content) in enumerate(messages[sent:], sent + 1):
                await self.post(channel, {"content": content})
                self.db.set_setting("discord_item_progress", {"first_id": changes[0]["id"], "sent": index})

            # Priority Sorter: send ONE high-signal release digest with how-to-get + sprites!
            ranked = sort_item_release_batch(changes, self.db, self.hub.local.gamedata_snapshot)
            if ranked and self.priority_channel_id():
                leaked_rel = sum(1 for r in ranked if r["was_previously_leaked"])
                heading = f"{len(ranked)} Important Item(s) Released" + (
                    f" ({leaked_rel} previously leaked!)" if leaked_rel else ""
                )
                payload, files = await self.build_priority_item_release_payload(ranked, heading, include_ping=True)
                await self.post_priority(payload, files, role_key="item_leaks")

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
        rel = sheet_rel_path(name)
        path = self.hub.local.resolve_sheet_path(rel)
        if path is None:
            path = await self.download_sheet(rel, bucket_id)
        if path is None:
            return None
        img, _ = await asyncio.to_thread(decode_rttex_file, path)
        return img

    async def download_sheet(self, name: str, bucket_id: str = "") -> Path | None:
        assert self.web is not None
        rel = sheet_rel_path(name)
        clean = Path(rel).name
        candidates: list[str] = []
        if "/" in rel:
            candidates.append(f"cache/{rel}")
        candidates.append(f"cache/game/{clean}")
        if clean.startswith("p_"):
            candidates.append(f"cache/game/pets/{clean}")
        if "store_buttons" in clean.lower():
            candidates.append(f"cache/interface/large/store_buttons/{clean}")
        elif "buybanner" in clean.lower():
            candidates.append(f"cache/interface/large/{clean}")
        candidates = list(dict.fromkeys(candidates))

        buckets = [bucket_id] if bucket_id else [b["bucket_id"] for b in self.db.list_cdn_buckets()]
        for bucket in buckets:
            for cpath in candidates:
                async with self.web.get(f"{AKAMAI_BASE}/{bucket}/{cpath}", headers={"User-Agent": self.config.user_agent}) as resp:
                    if resp.status != 200:
                        continue
                    target = self.config.snapshots_dir / "cdn" / bucket / cpath
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(await resp.read())
                    return target
        return None

    async def download_audio(self, audio_ref: str) -> Path | None:
        assert self.web is not None
        rel = audio_ref.strip().replace("\\", "/").lstrip("/")
        if rel.lower().startswith("cache/"):
            rel = rel[6:]
        clean = Path(rel).name
        cands = list(dict.fromkeys(([f"cache/{rel}"] if "/" in rel else []) + [f"cache/audio/{clean}"]))
        for b in self.db.list_cdn_buckets():
            bucket = b["bucket_id"]
            for cpath in cands:
                async with self.web.get(f"{AKAMAI_BASE}/{bucket}/{cpath}", headers={"User-Agent": self.config.user_agent}) as resp:
                    if resp.status != 200:
                        continue
                    target = self.config.snapshots_dir / "cdn" / bucket / cpath
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(await resp.read())
                    return target
        return None

    @staticmethod
    def client_versions(stores: dict[str, Any]) -> str:
        labels = (("iOS", "ios"), ("Android", "android"))
        known = [f"{label} v{stores[key]['version']}" for label, key in labels if (stores.get(key) or {}).get("version")]
        return " · ".join(known) or "—"

    async def _build_status_payload(self, live_board: bool = False) -> tuple[dict[str, Any], Files | None]:
        tel = self.db.get_latest_telemetry() or {}
        sd = tel.get("server_data") or {}
        gt1 = sd.get("growtopia1") or {}
        gt2 = sd.get("growtopia2") or {}
        gt = gt1 if (gt1.get("ok") and gt1.get("server")) else (gt2 if gt2.get("server") else gt1)
        detail = tel.get("detail") or {}
        stores = tel.get("stores") or {}
        maint = bool(gt.get("maint_active"))
        ext_snap = self.db.get_latest_snapshot("client_extract")
        ext_label = ext_snap["label"] if ext_snap else "none"
        cal = await asyncio.to_thread(scan_trade_lock_calendar, self.db, None, 180, 0)
        next_unlock = f"{cal[0]['name']} ({cal[0]['unlock_date']} · {cal[0]['days_left']}d)" if cal else "—"
        online = int(detail.get("online_user") or 0)
        gw = f"`{gt['server']}:{gt.get('port', 0)}`" if gt.get("server") else "—"
        live_b = stores.get("windows", {}).get("cdn_bucket") or (
            next((b["bucket_id"] for b in self.db.list_cdn_buckets() if b.get("is_live_installer")), "")
        ) or "—"
        title = ("LIVE STATUS · MAINTENANCE" if maint else "LIVE STATUS · SERVERS UP") if live_board else ("MAINTENANCE" if maint else "servers up")
        embed: dict[str, Any] = {
            "title": title,
            "description": (gt.get("maint_message") or "")[:1000] if maint else "",
            "color": SHADE["CRITICAL"] if maint else SHADE["UPDATE"],
            "fields": [
                {"name": "players online", "value": f"**{online:,}**" if online > 0 else "syncing…", "inline": True},
                {"name": "client", "value": self.client_versions(stores), "inline": True},
                {"name": "live bucket", "value": f"`{live_b}`", "inline": True},
                {"name": "gateway", "value": gw, "inline": True},
                {"name": "betas", "value": ", ".join(b["label"] for b in gt.get("betas", [])) or "—", "inline": True},
                {"name": "world of the day", "value": detail.get("wotd_name") or "—", "inline": True},
                {"name": "extracted build", "value": f"`{ext_label}`", "inline": True},
                {"name": "next trade unlock", "value": next_unlock[:180], "inline": False},
            ],
            "footer": {"text": "Auto-updated live board · Growtopia Uncovered" if live_board else "Growtopia Uncovered"},
        }
        if tel.get("captured_at") or tel.get("created_at"):
            embed["timestamp"] = iso(tel.get("captured_at") or tel["created_at"])
        if detail.get("wotd_url"):
            embed["thumbnail"] = {"url": detail["wotd_url"]}

        files: Files | None = None
        hist = self.db.telemetry_series(hours=24)
        if hist:
            chart_png = await asyncio.to_thread(render_player_chart_png, hist)
            embed["image"] = {"url": "attachment://chart_players.png"}
            files = [("chart_players.png", chart_png, "image/png")]
        elif detail.get("wotd_url"):
            embed["image"] = {"url": detail["wotd_url"]}
        return {"embeds": [embed]}, files

    async def update_live_status_board(self) -> None:
        """Keep ONE live self-editing status embed + 24h player chart updated in `#servers-status`."""
        cid = self.channels.get(STATUS)
        if not cid:
            return
        if not self.db.get_latest_telemetry():
            return
        payload, files = await self._build_status_payload(live_board=True)
        payload["allowed_mentions"] = {"parse": []}
        saved = self.db.get_setting("live_status_msg", {}) or {}
        mid = saved.get("message_id") if saved.get("channel_id") == cid else ""

        # If not saved yet, reuse an existing bot LIVE STATUS message in `#servers-status` so we never duplicate!
        if not mid:
            try:
                recent = await self.api("GET", f"/channels/{cid}/messages?limit=8")
                for m in recent or []:
                    if (m.get("author") or {}).get("id") == self.app_id:
                        embs = m.get("embeds") or []
                        if embs and str(embs[0].get("title", "")).startswith("LIVE STATUS"):
                            mid = m["id"]
                            self.db.set_setting("live_status_msg", {"channel_id": cid, "message_id": mid})
                            break
            except Exception:
                pass

        if mid:
            patch_payload = {**payload, "attachments": []}
            try:
                await self.api("PATCH", f"/channels/{cid}/messages/{mid}", patch_payload, files)
                return
            except DiscordError as exc:
                if exc.status not in (404, 403):
                    raise
        posted = await self.post_to_id(cid, payload, files)
        if posted and posted.get("id"):
            self.db.set_setting("live_status_msg", {"channel_id": cid, "message_id": posted["id"]})

    async def _build_leak_showcase_png(self, cells: list[dict[str, Any]], title: str) -> bytes | None:
        cards: list[dict[str, Any]] = []
        for c in cells[:12]:
            rel = c.get("new_png") or c.get("side_by_side_png") or ""
            p = self.config.renders_dir / rel if rel else None
            if not p or not p.is_file():
                continue
            try:
                im = await asyncio.to_thread(lambda path=p: Image.open(path).convert("RGBA"))
            except Exception:
                continue
            is_store = c.get("classification") == STORE_BANNER
            cards.append({
                "label": Path(c["sheet_name"]).stem,
                "sub": f"({c['tx']},{c['ty']}) · {c['changed_pixels']}px",
                "badge": "STORE LEAK" if is_store else "LEAK",
                "image": im,
            })
        if not cards:
            return None
        sub = f"{datetime.now(timezone.utc).strftime('%b %d, %Y UTC')} · {len(cards)} flagged cell(s)"
        return await asyncio.to_thread(render_showcase_card_png, title, sub, cards)

    async def _build_item_showcase_png(self, items: list[dict[str, Any]], title: str) -> bytes | None:
        cards: list[dict[str, Any]] = []
        for it in items[:12]:
            im = await item_preview(self.hub, it)
            badge = "IMMORTAL" if str(it.get("tier") or "") == "6" else ("RENDERER" if it.get("renderer_file") else "ITEM")
            cards.append({
                "label": it["name"],
                "sub": f"#{it['id']} · R{it.get('rarity', 0)}",
                "badge": badge,
                "image": im,
            })
        if not cards:
            return None
        sub = f"{datetime.now(timezone.utc).strftime('%b %d, %Y UTC')} · {len(cards)} featured item(s)"
        return await asyncio.to_thread(render_showcase_card_png, title, sub, cards)

    async def on_component_interaction(self, it: dict[str, Any]) -> None:
        """Toggle opt-in notification roles when a user clicks a `/roles` button."""
        cid = str((it.get("data") or {}).get("custom_id") or "")
        if not cid.startswith("gt_role:"):
            return
        parts = cid.split(":")
        if len(parts) < 3:
            return
        role_key, role_id = parts[1], parts[2]
        member = it.get("member") or {}
        user_id = str((member.get("user") or {}).get("id") or "")
        member_roles = set(str(r) for r in (member.get("roles") or []))
        if not user_id or not self.guild_id:
            return
        has_role = role_id in member_roles
        try:
            if has_role:
                await self.api("DELETE", f"/guilds/{self.guild_id}/members/{user_id}/roles/{role_id}")
                msg = f"Removed <@&{role_id}> notifications."
            else:
                await self.api("PUT", f"/guilds/{self.guild_id}/members/{user_id}/roles/{role_id}")
                msg = f"Enabled <@&{role_id}> notifications!"
        except DiscordError as exc:
            msg = f"Could not update role (make sure the bot has **Manage Roles** above the opt-in roles): `{exc.status}`"
        await self.api(
            "POST",
            f"/interactions/{it['id']}/{it['token']}/callback",
            {"type": 4, "data": {"content": msg, "flags": 64, "allowed_mentions": {"parse": []}}},
        )

    async def on_interaction(self, it: dict[str, Any]) -> None:
        itype = it.get("type")
        if itype == INTERACTION_BUTTON:
            if str((it.get("data") or {}).get("custom_id") or "").startswith(PAGE_PREFIX):
                await self.on_page_button(it)
            else:
                await self.on_component_interaction(it)
            return
        if itype == INTERACTION_AUTOCOMPLETE:
            await self.on_autocomplete(it)
            return
        if itype != INTERACTION_COMMAND:
            return
        data = it["data"]
        private = data["name"] in PRIVATE_COMMANDS
        try:
            ack = {"type": 5, "data": {"flags": EPHEMERAL}} if private else {"type": 5}
            await self.api("POST", f"/interactions/{it['id']}/{it['token']}/callback", ack)
        except DiscordError:
            log.exception("could not acknowledge /%s", data["name"])
            return
        opts = {o["name"]: o["value"] for o in data.get("options", [])}
        await self.answer(it, data["name"], opts, data.get("resolved", {}))

    async def on_page_button(self, it: dict[str, Any]) -> None:
        name, opts = read_page_id(it["data"]["custom_id"])
        if name not in PAGED_COMMANDS:
            return
        await self.api("POST", f"/interactions/{it['id']}/{it['token']}/callback", {"type": 6})
        await self.answer(it, name, opts, {})

    async def answer(self, it: dict[str, Any], name: str, opts: dict[str, Any], resolved: dict[str, Any]) -> None:
        caller = {"user_id": interaction_user(it), "channel_id": str(it.get("channel_id") or "")}
        try:
            payload, files = await self.run_command(name, opts, resolved, caller)
        except (WatchError, UnknownVersion) as exc:
            payload, files = {"content": str(exc)}, None
        except Exception as exc:
            log.exception("/%s failed", name)
            payload, files = {"content": f"! {exc}"[:MAX_CONTENT]}, None
        payload.setdefault("allowed_mentions", {"parse": []})
        payload["attachments"] = [{"id": i, "filename": f[0]} for i, f in enumerate(files or [])]
        await self.api("PATCH", f"/webhooks/{self.app_id}/{it['token']}/messages/@original", payload, files)

    async def on_autocomplete(self, it: dict[str, Any]) -> None:
        data = it["data"]
        focused = next((o for o in data.get("options", []) if o.get("focused")), None)
        choices: list[dict[str, str]] = []
        if focused:
            try:
                choices = await asyncio.to_thread(
                    suggest, self.config, self.db, self.hub.local.gamedata_snapshot,
                    data["name"], focused["name"], str(focused.get("value") or ""), interaction_user(it),
                )
            except Exception:
                log.exception("autocomplete for /%s failed", data["name"])
        try:
            await self.api("POST", f"/interactions/{it['id']}/{it['token']}/callback", {"type": 8, "data": {"choices": choices}})
        except DiscordError as exc:
            log.debug("autocomplete answer for /%s was too late: %s", data["name"], exc)

    async def run_command(
        self, name: str, opts: dict[str, Any], resolved: dict[str, Any], caller: dict[str, str] | None = None
    ) -> CommandResult:
        user_id, channel_id = (caller or {}).get("user_id", ""), (caller or {}).get("channel_id", "")
        page = int(opts.get("page", 1))
        if name == "compare":
            return await self.cmd_compare(str(opts.get("old", "")), str(opts.get("new", "")), page)
        if name == "recap":
            return await self.cmd_recap(str(opts.get("version", "")))
        if name == "watch":
            return self.cmd_watch(str(opts["term"]), user_id, channel_id)
        if name == "unwatch":
            return self.cmd_unwatch(str(opts["term"]), user_id)
        if name == "watches":
            return self.cmd_watches(user_id)
        if name == "status":
            return await self.cmd_status()
        if name == "leaks":
            return await self.cmd_leaks(
                str(opts.get("sheet") or ""), str(opts.get("show") or "unreleased"), page, int(opts.get("count", 6))
            )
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
        if name == "showitem":
            return await self.cmd_showitem(str(opts["query"]))
        if name == "wear":
            return await self.cmd_wear(str(opts["items"]))
        if name == "unlocks":
            return await self.cmd_unlocks(int(opts.get("days", 180)), page)
        if name == "recipe":
            return await self.cmd_recipe(str(opts["query"]))
        if name == "sound":
            return await self.cmd_sound(str(opts["query"]))
        if name == "showcase":
            return await self.cmd_showcase(str(opts.get("mode", "items")))
        if name == "dossiers":
            return await self.cmd_dossiers(page), None
        if name == "lifecycle":
            return await self.cmd_lifecycle(str(opts["query"]))
        if name == "roles":
            return await self.cmd_roles(), None
        if name == "hunt":
            return await self.cmd_hunt(), None
        if name == "items-upload":
            attachment = resolved.get("attachments", {}).get(str(opts["file"]), {})
            return await self.cmd_items_upload(attachment), None
        return {"content": f"unknown command /{name}"}, None

    async def cmd_status(self) -> tuple[dict[str, Any], Files | None]:
        return await self._build_status_payload(live_board=False)

    async def cmd_leaks(self, sheet: str, show: str, page: int, count: int) -> CommandResult:
        gamedata = self.hub.local.gamedata_snapshot
        if show == "items":
            return await self._leaked_items_page(page)
        leaks = await asyncio.to_thread(collect_leaks, self.db, gamedata)
        status, kind = LEAK_VIEWS.get(show, LEAK_VIEWS["unreleased"])
        found = filter_leaks(leaks, status=status, kind=kind, sheet=sheet_file_name(sheet) if sheet else "")
        shown, page, pages = page_of(found, page, count)
        label = {"released": "released leak(s)", "particles": "leaked particle(s)"}.get(show, "unreleased sprite(s)")
        message = self.sprite_message(shown, f"**{len(found)} {label}**" + (f" on {sheet}" if sheet else ""))
        if not message:
            return {"content": f"no {label} found" + (f" on {sheet}" if sheet else "")}, None
        payload, files = message
        return add_pager(payload, "leaks", {"sheet": sheet, "show": show, "count": count}, page, pages), files

    async def _leaked_items_page(self, page: int) -> CommandResult:
        groups = await asyncio.to_thread(group_probable_items, self.db, self.hub.local.gamedata_snapshot)
        shown, page, pages = page_of(groups, page, 5)
        if not shown:
            return {"content": "no probable items yet"}, None
        embeds: list[dict[str, Any]] = []
        files: Files = []
        for index, group in enumerate(shown):
            embed: dict[str, Any] = {
                "title": f"{group['name']} · {group['confidence']}% ({group['confidence_label']})"[:256],
                "description": f"{group['guess']}\n{evidence_text(group['evidence'])}"[:1500],
                "color": SHADE["LEAK"],
            }
            preview = self.config.renders_dir / group["preview_png"] if group["preview_png"] else None
            if preview and preview.is_file():
                name = f"group_{index}.png"
                files.append((name, preview.read_bytes(), "image/png"))
                embed["thumbnail"] = {"url": f"attachment://{name}"}
            embeds.append(embed)
        payload = {"content": f"**{len(groups)} probable unreleased item(s)**, best supported first", "embeds": embeds}
        return add_pager(payload, "leaks", {"show": "items"}, page, pages), files or None

    async def cmd_compare(self, old: str, new: str, page: int) -> CommandResult:
        versions = list_versions(self.config, self.db)
        if len(versions) < 2:
            return {"content": "Only one items.dat version is archived so far; there is nothing to compare."}, None
        old_id, new_id = version_id(old, versions[1]["id"]), version_id(new, versions[0]["id"])
        diff = await asyncio.to_thread(compare_versions, self.config, self.db, old_id, new_id)
        lines = compare_lines(diff)
        chunks = chunk_lines(lines, 3500) or [["no differences"]]
        shown, page, pages = page_of(chunks, page, 1)
        counts = diff["summary"]
        embed = {
            "title": f"{diff['old_meta']['label']} → {diff['new_meta']['label']}"[:256],
            "description": "\n".join(shown[0]),
            "color": SHADE["UPDATE"],
            "footer": {"text": f"{counts['added']} added · {counts['removed']} removed · {counts['modified']} changed, seeds included"},
        }
        return add_pager({"embeds": [embed]}, "compare", {"old": old_id, "new": new_id}, page, pages), None

    async def cmd_recap(self, version: str) -> CommandResult:
        try:
            recap = await asyncio.to_thread(
                build_recap, self.config, self.db, self.hub.local.gamedata_snapshot, version_id(version, None)
            )
        except UnknownVersion:
            return {"content": "A recap needs two archived items.dat versions; pick a newer one."}, None
        embed = self.recap_embed(recap)
        embed["image"] = {"url": "attachment://showcase_recap.png"}
        return {"embeds": [embed]}, [("showcase_recap.png", await recap_image(self.hub, recap), "image/png")]

    def cmd_watch(self, term: str, user_id: str, channel_id: str) -> CommandResult:
        clean = add_watch(self.db, user_id, channel_id, term)
        return {"content": f"Watching `{clean}`. I will ping only you, in this channel, when something new matches."}, None

    def cmd_unwatch(self, term: str, user_id: str) -> CommandResult:
        clean = normalize_term(term)
        removed = self.db.remove_watch(user_id, clean)
        return {"content": f"Stopped watching `{clean}`." if removed else f"You are not watching `{clean}`."}, None

    def cmd_watches(self, user_id: str) -> CommandResult:
        terms = [f"• `{w['term']}`" for w in self.db.list_watches(user_id)]
        return {"content": "\n".join(["**Your watchlist**", *terms]) if terms else "Your watchlist is empty. Add to it with /watch."}, None

    async def cmd_sprite(self, sheet: str, x: int, y: int, scale: int) -> tuple[dict[str, Any], Files | None]:
        rel = sheet_rel_path(sheet)
        name = Path(rel).name
        img = await self.sheet_image(rel)
        if img is None:
            return {"content": f"sheet {rel} not found locally or on any known bucket"}, None
        cell = 256 if ("store_buttons" in name.lower() or "buybanner" in name.lower()) else guess_cell_size(name, img.width, img.height)
        eff_scale = 1 if cell >= 256 else scale
        png = await asyncio.to_thread(lambda: image_to_png_bytes(crop_sprite_cell(img, x, y, cell_size=cell, scale=eff_scale)))
        owners = [it for it in self.items_on(name) if it.get("texture_x") == x and it.get("texture_y") == y]
        owner = ", ".join(f"#{it['id']} {it['name']}" for it in owners[:5]) or "no item in items.dat uses this cell"
        file_name = f"{name[:-6]}_{x}_{y}.png"
        embed = {"title": f"{name} ({x},{y})", "description": owner, "color": SHADE["FEATURE"], "image": {"url": f"attachment://{file_name}"}}
        return {"embeds": [embed]}, [(file_name, png, "image/png")]

    async def cmd_sheet(self, sheet: str) -> tuple[dict[str, Any], Files | None]:
        rel = sheet_rel_path(sheet)
        name = Path(rel).name
        img = await self.sheet_image(rel)
        if img is None:
            return {"content": f"sheet {rel} not found locally or on any known bucket"}, None
        png = await asyncio.to_thread(image_to_png_bytes, img)
        file_name = name.replace(".rttex", ".png")
        cell = 256 if ("store_buttons" in name.lower() or "buybanner" in name.lower()) else guess_cell_size(name, img.width, img.height)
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
        leaks = await asyncio.to_thread(collect_leaks, self.db, self.hub.local.gamedata_snapshot)
        cells = filter_leaks(leaks, status="UNRELEASED", kind="SPRITE")[:6]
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
            preview = await renderer_preview(self.hub, rpath, scale=5)
            embed = {
                "title": f"Renderer Leak: {rpath.stem}" + (f" ({preview[2]}f GIF)" if preview and preview[2] > 1 else ""),
                "description": "**Status:** `LEAK ONLY (Pre-Release)` · **Projected:** TBA (XML renderer)\n\n" + eff["summary"][:1000],
                "color": SHADE["LEAK"],
            }
            if preview:
                att = f"{rpath.stem}.{preview[1].split('/')[1]}"
                embed["image"] = {"url": f"attachment://{att}"}
                return {"embeds": [embed]}, [(att, preview[0], preview[1])]
            return {"embeds": [embed]}, None

        return {"content": f"no item or renderer XML matches `{q}`"}, None

    async def cmd_showitem(self, query: str) -> tuple[dict[str, Any], Files | None]:
        """Render the all-in-one animated visual dossier sheet GIF for ANY item in Growtopia."""
        q = query.strip()
        hits = self.db.query_items(q=q, hide_seeds=True, limit=8)["items"] or self.db.query_items(q=q, limit=8)["items"]
        if not hits:
            return {"content": f"no item matches `{query}`"}, None
        it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0])

        # Ensure base avatar sheets, official _icon sheet, main sheet, and all XML renderer sheets are present!
        for base_ref in ("game/player_head.rttex", "game/player_eyes.rttex", "game/player_arm.rttex", "game/player_feet.rttex"):
            if self.hub.local.resolve_sheet_path(base_ref) is None:
                await self.download_sheet(base_ref)
        tex = it.get("texture") or ""
        if tex:
            if self.hub.local.resolve_sheet_path(sheet_rel_path(tex)) is None:
                await self.download_sheet(sheet_rel_path(tex))
            stem = Path(tex).stem
            if stem.lower().startswith("player_") and not stem.lower().endswith("_icon"):
                ic_ref = f"game/{stem}_icon.rttex"
                if self.hub.local.resolve_sheet_path(ic_ref) is None:
                    await self.download_sheet(ic_ref)

        rdata: dict[str, Any] | None = None
        rfile = it.get("renderer_file") or ""
        rpath = self.find_renderer_xml(rfile) if rfile else None
        if rpath:
            try:
                rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
                await self.ensure_renderer_sheets(rdata)
            except Exception:
                rdata = None

        # Resolve paired-seed splice recipe icons if spliceable!
        recipe_ings: list[tuple[str, Image.Image | None]] | None = None
        r0, r1 = int(it.get("recipe_0") or 0), int(it.get("recipe_1") or 0)
        if not (r0 and r1) and not it.get("is_seed"):
            seed_it = self.db.get_item(int(it["id"]) + 1)
            if seed_it and seed_it.get("is_seed"):
                r0, r1 = int(seed_it.get("recipe_0") or 0), int(seed_it.get("recipe_1") or 0)
        if r0 and r1:
            recipe_ings = []
            for rid in (r0, r1):
                ing = self.db.get_item(rid)
                if ing and ing.get("is_seed") and ing["name"].endswith(" Seed") and rid > 0:
                    parent = self.db.get_item(rid - 1)
                    if parent and parent["name"].lower() == ing["name"][:-5].lower():
                        ing = parent
                if ing:
                    im_ing = await item_preview(self.hub, ing)
                    recipe_ings.append((ing["name"], im_ing))
                else:
                    recipe_ings.append((f"#{rid}", None))

        obtain = infer_how_to_obtain(it, self.db, self.hub.local.gamedata_snapshot)
        rel_st = infer_release_status(it)
        gif_bytes, fcnt = await asyncio.to_thread(
            render_showitem_sheet_gif,
            it,
            obtain,
            rel_st,
            self._sync_load_sheet,
            rdata,
            recipe_ings,
            12,
            130,
            await weather_machine_frames(self.hub, it),
        )
        att_name = f"showitem_{it['id']}.gif"
        embed = {
            "title": f"#{it['id']} {it['name']} · Full Animated Dossier ({fcnt}f)",
            "color": SHADE["LEAK"] if str(it.get("tier") or "") == "6" else SHADE["FEATURE"],
            "image": {"url": f"attachment://{att_name}"},
        }
        return {"embeds": [embed]}, [(att_name, gif_bytes, "image/gif")]

    async def cmd_wear(self, raw_items: str) -> tuple[dict[str, Any], Files | None]:
        parts = [p.strip() for p in raw_items.split(",") if p.strip()][:8]
        if not parts:
            return {"content": "provide comma-separated item names or IDs, e.g. `/wear Immortal Giant Eye Head, Immortal Razor Wings`"}, None

        resolved_items: list[dict[str, Any]] = []
        missing: list[str] = []
        for q in parts:
            hits = self.db.query_items(q=q, hide_seeds=True, limit=6)["items"]
            if not hits:
                missing.append(q)
                continue
            it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0])
            resolved_items.append(it)

        if not resolved_items:
            return {"content": f"could not find any of: `{', '.join(missing)}`"}, None

        # Pre-download base avatar sheets + every referenced item/renderer sheet (including `game/pets/*`)!
        for base_ref in ("game/player_head.rttex", "game/player_eyes.rttex", "game/player_arm.rttex", "game/player_feet.rttex"):
            if self.hub.local.resolve_sheet_path(base_ref) is None:
                await self.download_sheet(base_ref)
        for it in resolved_items:
            if it.get("texture") and self.hub.local.resolve_sheet_path(sheet_rel_path(it["texture"])) is None:
                await self.download_sheet(sheet_rel_path(it["texture"]))
            rfile = it.get("renderer_file") or ""
            rpath = self.find_renderer_xml(rfile) if rfile else None
            if rpath:
                try:
                    rd = await asyncio.to_thread(parse_item_renderer_full, rpath)
                    await self.ensure_renderer_sheets(rd)
                except Exception:
                    pass

        gif_bytes, fcnt = await asyncio.to_thread(
            render_avatar_tryon_gif, resolved_items, self._sync_load_sheet, self.find_renderer_xml, 4, 12
        )
        desc_lines = [f"• **#{it['id']} {it['name']}** (`{it.get('clothing_name') or 'Item'}`)" for it in resolved_items]
        if missing:
            desc_lines.append(f"\n*Not found:* `{', '.join(missing)}`")
        embed = {
            "title": f"Avatar Try-On ({len(resolved_items)} items · {fcnt}f GIF)",
            "description": "\n".join(desc_lines)[:3800],
            "color": SHADE["LEAK"],
            "image": {"url": "attachment://wear_tryon.gif"},
        }
        return {"embeds": [embed]}, [("wear_tryon.gif", gif_bytes, "image/gif")]

    async def cmd_unlocks(self, days: int = 180, page: int = 1) -> tuple[dict[str, Any], Files | None]:
        cal = await asyncio.to_thread(scan_trade_lock_calendar, self.db, None, days, 7)
        if not cal:
            return {"content": f"No trade-locked items unlocking within the next {days} days."}, None
        lines: list[str] = []
        shown, page, pages = page_of(cal, page, 25)
        for c in shown:
            badge = "IMMORTAL" if c["is_immortal"] else "IAP"
            dl = c["days_left"]
            when = "**TODAY!**" if dl == 0 else (f"**in {dl}d**" if dl > 0 else f"unlocked {-dl}d ago")
            lines.append(f"• `{c['unlock_date']}` ({when}) — **#{c['item_id']} {c['name']}** `[{badge}]`")
        embed = {
            "title": f"Trade-Lock Unlock Calendar ({len(cal)} items · next {days}d)",
            "description": "\n".join(lines)[:4000],
            "color": SHADE["FEATURE"],
            "footer": {"text": "Auto-alerts fire at 7d, 24h & NOW TRADEABLE · Growtopia Uncovered"},
        }
        return add_pager({"embeds": [embed]}, "unlocks", {"days": days}, page, pages), None

    async def cmd_recipe(self, query: str) -> tuple[dict[str, Any], Files | None]:
        q = query.strip()
        hits = self.db.query_items(q=q, hide_seeds=True, limit=8)["items"] or self.db.query_items(q=q, limit=8)["items"]
        if not hits:
            return {"content": f"no item matches `{query}`"}, None
        it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0])
        res = await asyncio.to_thread(build_splice_tree, self.db, int(it["id"]))
        root = res["item"]
        fields: list[dict[str, Any]] = []
        if res["is_spliceable"]:
            block, _ = code_block("", res["tree_text"], 1000)
            fields.append({"name": f"splice tree ({res['total_steps']} steps)", "value": block, "inline": False})
            base_txt = ", ".join(f"{b['count']}× **{b['name']}**" for b in res["base_ingredients"][:10])
            if base_txt:
                fields.append({"name": "base seeds needed", "value": base_txt[:1000], "inline": False})
        else:
            ob = infer_how_to_obtain(root, self.db, self.hub.local.gamedata_snapshot)
            fields.append({"name": "splice recipe", "value": "Not spliceable in `items.dat`.", "inline": False})
            fields.append({"name": "how to obtain", "value": ob["summary"][:600], "inline": False})
            fields.append({"name": "price", "value": ob.get("price", "—")[:400], "inline": False})
        if res["used_in"]:
            used_txt = ", ".join(f"**{u['name']}** (R{u['rarity']})" for u in res["used_in"][:12])
            fields.append({"name": f"splices into ({len(res['used_in'])})", "value": used_txt[:1000], "inline": False})
        embed: dict[str, Any] = {
            "title": f"Recipe: #{root['id']} {root['name']} (R{root.get('rarity', 0)})",
            "color": SHADE["FEATURE"],
            "fields": fields,
        }
        png = await self.crop_item_icon(root, scale=4)
        files: Files | None = None
        if png:
            fname = f"recipe_{root['id']}.png"
            embed["thumbnail"] = {"url": f"attachment://{fname}"}
            files = [(fname, png, "image/png")]
        return {"embeds": [embed]}, files

    async def cmd_sound(self, query: str) -> tuple[dict[str, Any], Files | None]:
        q = query.strip()
        audio_refs: list[str] = []
        title = f"Audio SFX: {q}"

        # 1. Check matching item in items.dat (extra_file + linked XML renderer sounds)
        hits = self.db.query_items(q=q, hide_seeds=True, limit=6)["items"]
        it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0] if hits else None)
        if it:
            title = f"Audio SFX · #{it['id']} {it['name']}"
            ef = it.get("extra_file") or ""
            if ef.lower().endswith((".wav", ".ogg", ".mp3")):
                audio_refs.append(ef)
            rfile = it.get("renderer_file") or ""
            if rfile:
                for r in (self.hub.local.gamedata_snapshot.get("renderers") or {}).get("ItemRenderers", []):
                    if r["filename"].lower() == Path(rfile).name.lower():
                        audio_refs.extend(r.get("sounds") or [])
                        break

        # 2. Direct filename search inside extracted/local `audio/` folder
        if not audio_refs:
            gt = self.hub.local.effective_gt_dir()
            if gt:
                for sub in (gt / "cache" / "audio", gt / "audio"):
                    if sub.is_dir():
                        for p in sorted(sub.rglob("*")):
                            if p.is_file() and p.suffix.lower() in (".wav", ".ogg", ".mp3") and q.lower() in p.name.lower():
                                audio_refs.append(f"audio/{p.name}")
                                if len(audio_refs) >= 5:
                                    break

        audio_refs = list(dict.fromkeys(audio_refs))[:5]
        if not audio_refs:
            return {"content": f"No `.wav`/`.ogg` sound effects found for `{q}`."}, None

        files: Files = []
        found_names: list[str] = []
        for ref in audio_refs:
            ap = self.hub.local.resolve_audio_path(ref) or await self.download_audio(ref)
            if ap and ap.is_file() and ap.stat().st_size <= 8 * 1024 * 1024:
                ctype = "audio/ogg" if ap.suffix.lower() == ".ogg" else ("audio/mpeg" if ap.suffix.lower() == ".mp3" else "audio/wav")
                files.append((ap.name, ap.read_bytes(), ctype))
                found_names.append(f"`{ap.name}` ({ap.stat().st_size // 1024 or 1} KB)")

        if not files:
            return {"content": f"Sound references found (`{', '.join(audio_refs)}`), but files are not cached locally/on CDN yet."}, None
        return {"content": f"**{title}**\n" + " · ".join(found_names)}, files

    async def cmd_showcase(self, mode: str = "items") -> tuple[dict[str, Any], Files | None]:
        m = mode.lower().strip()
        leaks = await asyncio.to_thread(collect_leaks, self.db, self.hub.local.gamedata_snapshot) if m in ("store", "leaks") else []
        if m == "store":
            cells = filter_leaks(leaks, classification=STORE_BANNER)[:12]
            if not cells:
                return {"content": "No store banner leaks recorded yet."}, None
            png = await self._build_leak_showcase_png(cells, "GROWTOPIA STORE BANNER LEAKS")
            fname = "showcase_store.png"
        elif m == "leaks":
            cells = filter_leaks(leaks, status="UNRELEASED", kind="SPRITE", classification=UNRELEASED)[:12]
            if not cells:
                return {"content": "No unreleased pre-release sprites recorded yet."}, None
            png = await self._build_leak_showcase_png(cells, "UNRELEASED PRE-RELEASE SPRITE LEAKS")
            fname = "showcase_leaks.png"
        else:
            # Latest high-priority items (from recent item_diffs or newest Immortal/renderer items in items.dat!)
            recent_diffs = self.db.list_item_diffs(limit=150)
            ranked = sort_item_release_batch(recent_diffs, self.db, self.hub.local.gamedata_snapshot)
            items = [r["item"] for r in ranked[:12] if r.get("item")]
            if len(items) < 4:
                with self.db._lock:
                    rows = self.db._conn.execute(
                        "SELECT id FROM items WHERE is_null = 0 AND is_seed = 0 AND (tier = '6' OR renderer_file != '') "
                        "ORDER BY id DESC LIMIT 12"
                    ).fetchall()
                items = [it for r in rows if (it := self.db.get_item(int(r["id"]))) is not None]
            if not items:
                return {"content": "No items loaded yet."}, None
            png = await self._build_item_showcase_png(items, "LATEST GROWTOPIA FEATURED ITEMS")
            fname = "showcase_items.png"

        if not png:
            return {"content": "Could not render showcase card (missing sprite assets)."}, None
        embed = {"title": f"Growtopia Uncovered Showcase ({m})", "color": SHADE["LEAK"], "image": {"url": f"attachment://{fname}"}}
        return {"embeds": [embed]}, [(fname, png, "image/png")]

    async def cmd_dossiers(self, page: int = 1) -> dict[str, Any]:
        dossiers = await asyncio.to_thread(build_feature_dossiers, self.db, self.hub.local.gamedata_snapshot, 30)
        if not dossiers:
            return {"content": "No correlated feature dossiers indexed yet (waiting for client GameData baseline)."}
        fields: list[dict[str, Any]] = []
        shown, page, pages = page_of(dossiers, page, 8)
        for d in shown:
            parts: list[str] = []
            if d["flags"]:
                parts.append(f"**Flags:** `{'`, `'.join(d['flags'][:3])}`")
            if d["cpp_models"]:
                parts.append(f"**RmlUi C++:** `{'`, `'.join(d['cpp_models'][:3])}`")
            if d["rpcs"]:
                parts.append(f"**RPCs:** `{'`, `'.join(d['rpcs'][:3])}`")
            if d["localization_keys"]:
                parts.append(f"**Loc Keys:** `{'`, `'.join(d['localization_keys'][:3])}`")
            if d["recent_diffs"]:
                parts.append(f"**Recent Diffs:** {d['recent_diffs'][0]}")
            fields.append({"name": f"{d['title']} (score {d['score']})", "value": "\n".join(parts)[:1000] or "—", "inline": False})
        embed = {
            "title": f"Unified Feature Intelligence Dossiers ({len(dossiers)})",
            "description": "Correlates `FeatureEnableFlags.yaml`, RmlUi C++ models, `Localization.xml`, recent diffs & Mach-O `On*` RPCs.",
            "color": SHADE["FEATURE"],
            "fields": fields,
        }
        return add_pager({"embeds": [embed]}, "dossiers", {}, page, pages)

    async def cmd_lifecycle(self, query: str) -> tuple[dict[str, Any], Files | None]:
        q = query.strip()
        hits = self.db.query_items(q=q, hide_seeds=True, limit=8)["items"]
        if not hits:
            return {"content": f"no item matches `{query}`"}, None
        it = next((h for h in hits if h["name"].lower() == q.lower() or str(h["id"]) == q), hits[0])
        lc = await asyncio.to_thread(build_item_lifecycle, self.db, it)
        rel_st = infer_release_status(it, was_previously_leaked=lc["was_leaked_before_release"])
        lines = [f"`{ev['date']}` · **[{ev['stage']}]** {ev['detail']}" for ev in lc["timeline"]]
        if not lines:
            lines = ["No historical diff milestones recorded yet (item was already in the initial baseline)."]
        om = lc.get("original_leak_message")
        if om and om.get("guild_id") and om.get("channel_id") and om.get("message_id"):
            lines.append(f"\n🔗 **Original Leak Post:** https://discord.com/channels/{om['guild_id']}/{om['channel_id']}/{om['message_id']}")
        embed: dict[str, Any] = {
            "title": f"Lifecycle: #{it['id']} {it['name']}",
            "description": f"**Current Status:** `{rel_st['label']}` ({rel_st['projected']})\n\n" + "\n".join(lines)[:3500],
            "color": SHADE["LEAK"] if lc["was_leaked_before_release"] else SHADE["FEATURE"],
        }
        png = await self.crop_item_icon(it, scale=4)
        files: Files | None = None
        if png:
            fn = f"lc_{it['id']}.png"
            embed["thumbnail"] = {"url": f"attachment://{fn}"}
            files = [(fn, png, "image/png")]
        return {"embeds": [embed]}, files

    async def cmd_roles(self) -> dict[str, Any]:
        """Create/reuse opt-in ping roles and post an interactive Discord button toggle panel."""
        existing = await self.api("GET", f"/guilds/{self.guild_id}/roles")
        by_name = {r["name"].lower(): r["id"] for r in (existing or [])}
        saved: dict[str, str] = self.db.get_setting("optin_roles", {}) or {}
        buttons: list[dict[str, Any]] = []
        lines: list[str] = []

        for key, rname, desc, color in ROLE_SPECS:
            rid = saved.get(key)
            if not rid or rid not in set(by_name.values()):
                rid = by_name.get(rname.lower())
            if not rid:
                try:
                    created = await self.api(
                        "POST",
                        f"/guilds/{self.guild_id}/roles",
                        {"name": rname, "color": color, "mentionable": False, "hoist": False},
                    )
                    rid = created["id"]
                except DiscordError as exc:
                    return {"content": f"Need **Manage Roles** permission to create `{rname}` (HTTP {exc.status})."}
            saved[key] = rid
            lines.append(f"• <@&{rid}> — {desc}")
            buttons.append({
                "type": 2,
                "style": 2,
                "label": rname.replace("GT ", ""),
                "custom_id": f"gt_role:{key}:{rid}",
            })

        self.db.set_setting("optin_roles", saved)
        return {
            "embeds": [{
                "title": "Growtopia Uncovered · Notification Roles",
                "description": "Click any button below to toggle instant ping notifications for that category:\n\n" + "\n".join(lines),
                "color": SHADE["LEAK"],
                "footer": {"text": "Click a button again anytime to opt out"},
            }],
            "components": [{"type": 1, "components": buttons[:5]}],
            "allowed_mentions": {"parse": []},
        }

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
