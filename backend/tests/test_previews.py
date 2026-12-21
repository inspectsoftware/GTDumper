"""Tests that weather renderers animate and that still renderers fall back to a picture."""

from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts import previews
from gtdumper.config import Config
from gtdumper.parsers.visual_studio import render_showcase_card_png
from gtdumper.parsers.weather_renderer import parse_weather, render_weather_gif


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
    test_recap_title_and_date_do_not_touch()
    print("PASS: weather previews, missing artwork and recap image layout")
