"""Still previews of items and leaks, fetching missing sprite sheets from the CDN."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from ..parsers.item_animator import _compose_layers_onto_tile, _crop_rect, parse_item_renderer_full, render_renderer_gif
from ..parsers.rttex import crop_sprite_cell, decode_rttex_file, guess_cell_size, image_to_png_bytes
from ..parsers.visual_studio import render_showcase_card_png
from ..parsers.weather_renderer import parse_weather, render_weather_frames, render_weather_gif
from ..parsers.weather_scenes import built_in_weather, is_weather_machine, weather_renderer_file

if TYPE_CHECKING:
    from ..trackers.scheduler import IntelligenceHub


def load_sheet(hub: IntelligenceHub, name: str) -> Image.Image | None:
    path = hub.local.resolve_sheet_path(name)
    if path is None:
        return None
    try:
        return decode_rttex_file(path)[0]
    except Exception:
        return None


def load_picture(hub: IntelligenceHub, name: str) -> Image.Image | None:
    """A full-screen picture without the padding that rounds its texture up to a power of two."""
    path = hub.local.resolve_sheet_path(name)
    if path is None:
        return None
    try:
        image, info = decode_rttex_file(path)
    except Exception:
        return None
    return image.crop((0, 0, info.orig_width, info.orig_height))


async def ensure_renderer_sheets(hub: IntelligenceHub, rdata: dict[str, Any]) -> None:
    for sprite in (rdata.get("sprites") or {}).values():
        if sprite.get("file"):
            await hub.ensure_cdn_sheet(sprite["file"])


def _render_idle(hub: IntelligenceHub, rdata: dict[str, Any]) -> Image.Image | None:
    sprites = rdata.get("sprites") or {}
    layers = [ly for ly in rdata.get("render_layers") or [] if ly["sprite"] in sprites]
    if not layers:
        return None
    sheets: dict[str, Image.Image | None] = {}

    def grab(name: str, frame: tuple[int, int] | None = None) -> Image.Image | None:
        sprite = sprites.get(name)
        if not sprite or not sprite.get("file"):
            return None
        key = sprite["file"].lower()
        if key not in sheets:
            sheets[key] = load_sheet(hub, sprite["file"])
        x, y = frame if frame is not None else sprite["frame"]
        return _crop_rect(sheets[key], x, y, sprite["tw"], sprite["th"]) if sheets[key] else None

    image = _compose_layers_onto_tile(layers, sprites, grab, {}, set(), 0.0, "IDLE", 128, 128, 2)
    return image if image.getbbox() else None


async def item_preview(hub: IntelligenceHub, item: dict[str, Any]) -> Image.Image | None:
    """The composed renderer art when there is one, otherwise the item's icon cell."""
    path = hub.local.find_renderer_xml(item.get("renderer_file") or "")
    if path:
        try:
            rdata = await asyncio.to_thread(parse_item_renderer_full, path)
            await ensure_renderer_sheets(hub, rdata)
            image = await asyncio.to_thread(_render_idle, hub, rdata)
            if image is not None:
                return image
        except Exception:
            pass
    texture = item.get("texture") or ""
    if not texture or await hub.ensure_cdn_sheet(texture) is None:
        return None
    sheet = await asyncio.to_thread(load_sheet, hub, texture)
    if sheet is None:
        return None
    x, y = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    return crop_sprite_cell(sheet, x, y, cell_size=guess_cell_size(texture, sheet.width, sheet.height), scale=1)


async def weather_machine_frames(hub: IntelligenceHub, item: dict[str, Any]) -> list[Image.Image]:
    """One loop of the background a weather machine switches on, or an empty list when its look is not known."""
    if not is_weather_machine(item):
        return []
    path = hub.local.find_renderer_xml(weather_renderer_file(item))
    weather = await asyncio.to_thread(parse_weather, path) if path else built_in_weather(item)
    if weather is None:
        return []
    for sprite in weather.sprites.values():
        await hub.ensure_cdn_sheet(sprite["file"])
    return await asyncio.to_thread(render_weather_frames, weather, partial(load_picture, hub))


async def renderer_preview(hub: IntelligenceHub, path: Path, scale: int = 4) -> tuple[bytes, str, int] | None:
    """`(image bytes, mime type, frame count)` of any renderer XML: a GIF when it moves, otherwise a still PNG."""
    if path.parent.name == "WeatherRenderers":
        weather = await asyncio.to_thread(parse_weather, path)
        for sprite in weather.sprites.values():
            await hub.ensure_cdn_sheet(sprite["file"])
        gif = await asyncio.to_thread(render_weather_gif, weather, partial(load_picture, hub))
        return (gif[0], "image/gif", gif[1]) if gif else None
    rdata = await asyncio.to_thread(parse_item_renderer_full, path)
    await ensure_renderer_sheets(hub, rdata)
    gif = await asyncio.to_thread(render_renderer_gif, rdata, partial(load_sheet, hub), scale, path.stem)
    if gif:
        return gif[0], "image/gif", gif[1]
    still = await asyncio.to_thread(_render_idle, hub, rdata)
    return (image_to_png_bytes(still), "image/png", 1) if still else None


async def recap_image(hub: IntelligenceHub, recap: dict[str, Any]) -> bytes:
    """Shareable card: headline numbers, then new items, then leaks that are still unreleased."""
    cards: list[dict[str, Any]] = []
    for entry in recap["items"][:12]:
        leaked = entry["leaked_days_before"]
        cards.append({
            "label": entry["name"],
            "sub": f"leaked {leaked}d earlier" if leaked is not None else entry["type"],
            "badge": "NEW" if entry["change"] != "renamed" else "RENAMED",
            "image": await item_preview(hub, entry["item"]),
        })
    for leak in recap["leaks"][: 12 - len(cards)]:
        path = hub.config.renders_dir / leak["new_png"]
        cards.append({
            "label": Path(leak["sheet_name"]).stem,
            "sub": f"({leak['tx']},{leak['ty']})",
            "badge": "LEAK",
            "image": Image.open(path).convert("RGBA") if leak["new_png"] and path.is_file() else None,
        })
    c = recap["counts"]
    stats = [
        (f"{c['new_items']}", "new items"),
        (f"{c['modified_items']}", "changed"),
        (f"{c['new_leaks']}", "still unreleased"),
        (f"{len(recap['gamedata'])}", "data files"),
        (f"{len(recap['packs'])}", "store packs"),
    ]
    day = datetime.fromtimestamp(recap["to"], timezone.utc).strftime("%b %d, %Y")
    return await asyncio.to_thread(render_showcase_card_png, "GROWTOPIA UPDATE RECAP", day, cards, stats)
