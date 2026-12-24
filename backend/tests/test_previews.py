"""Tests that weather renderers animate and that still renderers fall back to a picture."""

from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts import previews
from gtdumper.config import Config
from gtdumper.parsers.showitem_renderer import render_showitem_sheet_gif
from gtdumper.parsers.visual_studio import render_showcase_card_png
from gtdumper.parsers.weather_renderer import FRAMES, parse_weather, render_weather_frames, render_weather_gif
from gtdumper.parsers.weather_scenes import SCENES, built_in_weather, weather_renderer_file


class _Local:
    def resolve_sheet_path(self, name: str) -> None:
        return None


class _Hub:
    local = _Local()

    async def ensure_cdn_sheet(self, name: str) -> None:
        return None


def test_weather_animates() -> None:
    folder = Path(Config().gt_dir) / "GameData" / "WeatherRenderers"
    paths = sorted(folder.glob("*.xml"))
    if not paths:
        print("SKIP: no game install with weather renderers")
        return
    picture = Image.effect_noise((512, 256), 90).convert("RGBA")
    rendered = render_weather_gif(parse_weather(paths[0]), lambda _name: picture)
    assert rendered, paths[0].name
    with Image.open(io.BytesIO(rendered[0])) as gif:
        assert gif.format == "GIF" and gif.size == (480, 270) and gif.n_frames > 1


async def test_missing_artwork_gives_no_preview() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "TileRenderers" / "Ghost.xml"
        path.parent.mkdir()
        path.write_text(
            '<TileRenderer><Data><Sprite name="s" fileName="game/none.rttex" textureSize="32" frame="1,0"/></Data></TileRenderer>'
        )
        assert await previews.renderer_preview(_Hub(), path, 4) is None


def machine(item_id: int, extra_file: str = "") -> dict[str, Any]:
    return {
        "id": item_id, "name": "Weather Machine - Test", "action_type": 41, "extra_file": extra_file,
        "texture": "tiles_page16.rttex", "texture_x": 3, "texture_y": 2,
    }


def test_weather_file_is_never_a_same_named_tile_file() -> None:
    assert weather_renderer_file(machine(15240, "GameData/WeatherRenderers/EmeraldCity.xml")).endswith("WeatherRenderers/EmeraldCity.xml")
    assert weather_renderer_file(machine(14598)) == "WeatherRenderers/NeptunesAtlantis.xml"
    assert weather_renderer_file(machine(4486, "game/city2_skyline.rttex")) == ""


def test_every_built_in_scene_has_its_artwork() -> None:
    game = Path(Config().gt_dir) / "game"
    if not game.is_dir():
        print("SKIP: no game install")
        return
    shipped = {f"game/{path.name}" for path in game.iterdir()}
    for item_id in SCENES:
        for sprite in built_in_weather(machine(item_id)).sprites.values():
            assert sprite["file"] in shipped, (item_id, sprite["file"])


def test_built_in_scene_moves_and_loops() -> None:
    picture = Image.effect_noise((256, 128), 90).convert("RGBA")
    frames = render_weather_frames(built_in_weather(machine(14094)), lambda _name: picture)
    assert len(frames) == FRAMES and frames[0].tobytes() != frames[FRAMES // 4].tobytes()
    assert built_in_weather(machine(1)) is None
    assert render_weather_frames(built_in_weather(machine(14094)), lambda _name: None) == []


def test_weather_machine_card_shows_the_weather() -> None:
    sheet = Image.effect_noise((1024, 1024), 90).convert("RGBA")
    blue, green = (Image.new("RGB", (480, 270), color) for color in ((10, 40, 220), (20, 200, 60)))

    def card(frames: list[Image.Image]) -> Image.Image:
        blob, _ = render_showitem_sheet_gif(machine(14094), {}, {}, lambda _name: sheet, weather_frames=frames)
        return Image.open(io.BytesIO(blob))

    with card([blue] * 4 + [green] * 4) as shown, card([]) as plain:
        assert shown.width > plain.width
        shown.seek(0)
        counts = dict((color, n) for n, color in shown.convert("RGB").getcolors(shown.width * shown.height))
        assert max(n for (red, _, b), n in counts.items() if b > 180 and red < 60) > 480 * 270 * 0.9


def test_recap_title_and_date_do_not_touch() -> None:
    plain = Image.open(io.BytesIO(render_showcase_card_png("TITLE", "", [], stats=[("1", "new")]))).convert("L")
    dated = Image.open(io.BytesIO(render_showcase_card_png("TITLE", "Dec 20, 2026", [], stats=[("1", "new")]))).convert("L")
    title_rows = [y for y in range(8, 57) if max(plain.crop((0, y, plain.width, y + 1)).getdata()) > 200]
    date_rows = [
        y for y in range(8, 57)
        if plain.crop((0, y, plain.width, y + 1)).tobytes() != dated.crop((0, y, dated.width, y + 1)).tobytes()
    ]
    assert min(date_rows) - max(title_rows) >= 3, (max(title_rows), min(date_rows))


if __name__ == "__main__":
    import asyncio

    test_weather_animates()
    asyncio.run(test_missing_artwork_gives_no_preview())
    test_weather_file_is_never_a_same_named_tile_file()
    test_every_built_in_scene_has_its_artwork()
    test_built_in_scene_moves_and_loops()
    test_weather_machine_card_shows_the_weather()
    test_recap_title_and_date_do_not_touch()
    print("PASS: weather previews, missing artwork and recap image layout")
