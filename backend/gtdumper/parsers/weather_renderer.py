"""Animated previews of `WeatherRenderers`: layered, parallax-scrolling full-screen backgrounds."""

from __future__ import annotations

import io
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .item_animator import _parse_float_pair, _parse_int_pair, _parse_xml_lenient, _safe_float

SheetLoader = Callable[[str], "Image.Image | None"]

STAGES = ("RenderBackground", "RenderForeground")
WIDTH, HEIGHT = 480, 270
FRAMES, FRAME_MS = 48, 125
CAMERA_SWING = 0.12


@dataclass(frozen=True)
class Context:
    fit_sprite: str = ""
    fit_padding: float = 0.0
    stretch: bool = False
    parallax: float = 0.0
    wrap: bool = True
    flip: tuple[int, int] = (0, 0)
    tint: tuple[float, ...] = (1.0, 1.0, 1.0)


@dataclass(frozen=True)
class Layer:
    sprite: str
    offset: tuple[float, float]
    scale: tuple[float, float]
    flip: tuple[int, int]
    alignment: str
    additive: bool
    rotation: float
    tint: tuple[float, ...]
    context: Context
    screen_width: float = 0.0


@dataclass(frozen=True)
class Swarm:
    """Many small sprites that drift or twinkle. `fall` and `drift` count whole screens per loop, so the loop has no jump."""

    sprite: str
    cell_px: int
    cells: tuple[tuple[int, int], ...]
    count: int
    size: float
    fall: int = 0
    drift: int = 0
    reach: float = 1.0
    turn: float = 0.0
    twinkle: bool = False


@dataclass
class Weather:
    name: str
    sprites: dict[str, dict[str, Any]] = field(default_factory=dict)
    motions: dict[str, list[tuple[str, float, Callable[[float], float]]]] = field(default_factory=dict)
    frames: dict[str, tuple[float, list[tuple[int, int]]]] = field(default_factory=dict)
    layers: list[Layer | Swarm] = field(default_factory=list)


def _floats(text: str | None) -> tuple[float, ...]:
    return tuple(_safe_float(part) for part in (text or "").replace("f", "").split(",") if part.strip())


def _color(text: str) -> tuple[float, ...]:
    return tuple(v / 255 for v in _floats(text))


def _settings(node: ET.Element) -> dict[str, str]:
    return {s.attrib.get("name", ""): (s.text or "").strip() for s in node.findall("Set")}


def _curve(node: ET.Element) -> Callable[[float], float]:
    keys = sorted(pair[:2] for pair in (_floats(k.text) for k in node.findall("KeyFrame")) if len(pair) >= 2)
    times, values = [k[0] for k in keys], [k[1] for k in keys]
    return lambda phase: float(np.interp(phase, times, values)) if keys else 0.0


def _pulse(settings: dict[str, str]) -> Callable[[float], float]:
    scale, offset = _safe_float(settings.get("scale"), 0.5), _safe_float(settings.get("offset"), 0.5)
    return lambda phase: offset + scale * math.sin(2 * math.pi * phase)


def _next_context(context: Context, node: ET.Element, variables: dict[str, str]) -> Context:
    values, kind = _settings(node), node.attrib.get("type", "")
    if kind in ("ScaleScreenHeight", "ScaleScreenSize"):
        return replace(context, fit_sprite=values.get("sprite", ""), fit_padding=_safe_float(values.get("padding")),
                       stretch=kind == "ScaleScreenSize")
    if kind == "PositionParallax":
        return replace(context, parallax=_safe_float(values.get("scale")), wrap=values.get("wrapHorizontal", "true") != "false")
    if kind == "SetFlip":
        return replace(context, flip=_parse_int_pair(values.get("flip")))
    if kind == "SetTint":
        tint = values.get("tint", "")
        return replace(context, tint=_color(variables.get(tint, tint)) or context.tint)
    return context


def parse_weather(xml_path: Path) -> Weather:
    root = _parse_xml_lenient(xml_path.read_text(encoding="utf-8", errors="replace"))
    weather = Weather(name=root.attrib.get("name") or xml_path.stem)
    variables: dict[str, str] = {}
    for group in root.iter("VariableMap"):
        variables.update(_settings(group))
    for sprite in root.iter("Sprite"):
        if sprite.attrib.get("name"):
            size = _parse_int_pair(sprite.attrib["textureSize"]) if "textureSize" in sprite.attrib else None
            weather.sprites[sprite.attrib["name"]] = {
                "file": sprite.attrib.get("fileName", ""), "size": size, "frame": _parse_int_pair(sprite.attrib.get("frame")),
            }
    for anim in root.iter():
        target, period = anim.attrib.get("sprite", ""), _safe_float(anim.attrib.get("animTime"), 1000.0)
        if anim.tag == "SpriteCurveAnimation":
            for curve in anim.findall("Curve"):
                weather.motions.setdefault(target, []).append((curve.attrib.get("name", ""), period, _curve(curve)))
        elif anim.tag == "SpriteSinPulseAnimation":
            for parameter in anim.findall("Parameter"):
                values = _settings(parameter)
                weather.motions.setdefault(target, []).append(
                    (parameter.attrib.get("name", ""), _safe_float(values.get("period"), 1000.0), _pulse(values))
                )
        elif anim.tag == "SpriteAnimation":
            cells = [_parse_int_pair(f.text) for f in anim.findall("Frame") if f.text]
            if cells:
                weather.frames.setdefault(target, (period, cells))

    for stage in STAGES:
        context = Context()
        for node in root.iterfind(f"RenderRules/{stage}//*"):
            if node.tag == "ContextUpdate":
                context = _next_context(context, node, variables)
            elif node.tag == "SpriteRender" and node.attrib.get("name") in weather.sprites:
                fixed = node.attrib.get("useFixedRotation") == "true"
                weather.layers.append(Layer(
                    sprite=node.attrib["name"],
                    offset=_parse_float_pair(node.attrib.get("offset"), (0.0, 0.0)),
                    scale=_parse_float_pair(node.attrib.get("scale"), (1.0, 1.0)),
                    flip=_parse_int_pair(node.attrib.get("flip")),
                    alignment=node.attrib.get("alignment", "CENTER"),
                    additive=node.attrib.get("blend") == "ADDITIVE",
                    rotation=_safe_float(node.attrib.get("fixedRotation")) if fixed else 0.0,
                    tint=_color(node.attrib.get("tintOverride", "")),
                    context=context,
                ))
    return weather


def _loop_phase(elapsed_ms: float, period_ms: float) -> float:
    """Phase of an animation inside the looping preview; slow ones swing back so the loop has no jump."""
    length = FRAMES * FRAME_MS
    if period_ms <= length * 1.5:
        cycles = max(1, round(length / max(1.0, period_ms)))
        return (elapsed_ms / length * cycles) % 1.0
    return (1 - math.cos(2 * math.pi * elapsed_ms / length)) / 2 * (length / 2) / period_ms


class WeatherCanvas:
    def __init__(self, weather: Weather, load_sheet: SheetLoader) -> None:
        self.weather = weather
        self._load_sheet = load_sheet
        self._sheets: dict[str, Image.Image | None] = {}
        self._resized: dict[tuple[Any, ...], Image.Image] = {}

    def _source(self, name: str, elapsed_ms: float = 0.0) -> tuple[Image.Image | None, tuple[int, int]]:
        sprite = self.weather.sprites.get(name)
        if not sprite:
            return None, (0, 0)
        if sprite["file"] not in self._sheets:
            self._sheets[sprite["file"]] = self._load_sheet(sprite["file"])
        sheet = self._sheets[sprite["file"]]
        if sheet is None or not sprite["size"]:
            return sheet, (0, 0)
        frame = sprite["frame"]
        if name in self.weather.frames:
            period, cells = self.weather.frames[name]
            frame = cells[int(_loop_phase(elapsed_ms, period) * len(cells)) % len(cells)]
        (w, h), (fx, fy) = sprite["size"], frame
        return sheet.crop((fx * w, fy * h, fx * w + w, fy * h + h)), frame

    def has_art(self) -> bool:
        return any(self._source(layer.sprite)[0] is not None for layer in self.weather.layers)

    def _fit(self, layer: Layer, image: Image.Image) -> tuple[float, float, float]:
        """`(x scale, y scale, wrap width)` for a layer, following the sprite that fills the screen height."""
        if layer.screen_width:
            scale = layer.screen_width * WIDTH / image.width
            return scale, scale, image.width * scale
        fit = self._source(layer.context.fit_sprite)[0] or image
        sy = HEIGHT / (fit.height + layer.context.fit_padding)
        sx = WIDTH / fit.width if layer.context.stretch else sy
        return sx * layer.scale[0], sy * layer.scale[1], max(fit.width * sx, image.width * sx * layer.scale[0])

    def _pixels(self, layer: Layer, image: Image.Image, frame: tuple[int, int], size: tuple[int, int], turn: float) -> np.ndarray:
        flip = (layer.flip[0] ^ layer.context.flip[0], layer.flip[1]) if any(layer.flip) else (0, 0)
        key = (layer.sprite, frame, size, flip)
        if key not in self._resized:
            resized = image.convert("RGBA").resize(size, Image.Resampling.BILINEAR, reducing_gap=2.0)
            if flip[0]:
                resized = resized.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if flip[1]:
                resized = resized.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            self._resized[key] = resized
        picture = self._resized[key]
        if turn % 360:
            picture = picture.rotate(-turn, resample=Image.Resampling.BILINEAR)
        return np.asarray(picture, dtype=np.float32) / 255

    def frame(self, index: int) -> Image.Image:
        elapsed = index * FRAME_MS
        camera = CAMERA_SWING * WIDTH * math.sin(2 * math.pi * index / FRAMES)
        canvas = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32)
        for layer in self.weather.layers:
            if isinstance(layer, Swarm):
                self._draw_swarm(canvas, layer, index / FRAMES)
                continue
            image, cell = self._source(layer.sprite, elapsed)
            if image is None:
                continue
            sx, sy, period = self._fit(layer, image)
            size = (max(1, round(image.width * sx)), max(1, round(image.height * sy)))
            alpha, turn, slide = 1.0, layer.rotation, 0.0
            for name, duration, value_at in self.weather.motions.get(layer.sprite, []):
                value = value_at(_loop_phase(elapsed, duration))
                if name == "alpha":
                    alpha = max(0.0, min(1.0, value))
                elif name == "rotation":
                    turn += value
                elif name == "pos.x":
                    slide = value * period
            if alpha <= 0:
                continue
            left = layer.offset[0] * WIDTH + slide - camera * layer.context.parallax
            top = layer.offset[1] * HEIGHT
            if not layer.alignment.endswith("LEFT") and not layer.alignment.startswith("LEFT"):
                left -= size[0] / 2
            if layer.alignment.startswith("DOWN"):
                top -= size[1]
            elif not layer.alignment.startswith("UPPER"):
                top -= size[1] / 2
            tint = layer.tint or layer.context.tint
            pixels = self._pixels(layer, image, cell, size, turn)
            self._draw(canvas, pixels, round(left), round(top), round(period) if layer.context.wrap else 0,
                       layer.additive, alpha * (tint[3] if len(tint) > 3 else 1.0), tint[:3])
        return Image.fromarray((canvas.clip(0, 1) * 255).astype(np.uint8), "RGB")

    def _draw_swarm(self, canvas: np.ndarray, swarm: Swarm, phase: float) -> None:
        sheet = self._source(swarm.sprite)[0]
        if sheet is None:
            return
        rng = np.random.default_rng([swarm.count, *swarm.sprite.encode()])
        for x, y, scale, beat in rng.random((swarm.count, 4)):
            cx, cy = swarm.cells[int(beat * len(swarm.cells))]
            edge = max(2, round(swarm.size * WIDTH * (0.6 + 0.4 * scale)))
            key = (swarm.sprite, (cx, cy), edge)
            if key not in self._resized:
                px = swarm.cell_px
                cell = sheet.crop((cx * px, cy * px, cx * px + px, cy * px + px)).convert("RGBA")
                self._resized[key] = cell.rotate(swarm.turn).resize((edge, edge), Image.Resampling.BILINEAR)
            pixels = np.asarray(self._resized[key], dtype=np.float32) / 255
            left = (x + swarm.drift * phase) % 1.0 * (WIDTH + edge) - edge
            top = (y + swarm.fall * phase) % 1.0 * (HEIGHT * swarm.reach + edge) - edge
            alpha = 0.6 + 0.4 * math.sin(2 * math.pi * (phase * 2 + beat)) if swarm.twinkle else 1.0
            self._draw(canvas, pixels, round(left), round(top), 0, False, alpha, (1.0, 1.0, 1.0))

    @staticmethod
    def _draw(
        canvas: np.ndarray, pixels: np.ndarray, left: int, top: int, period: int,
        additive: bool, alpha: float, tint: tuple[float, ...],
    ) -> None:
        height, width = pixels.shape[:2]
        y0, y1 = max(0, top), min(HEIGHT, top + height)
        if y0 >= y1:
            return
        columns = np.arange(WIDTH) - left
        if period:
            columns %= period
        shown = np.flatnonzero((columns >= 0) & (columns < width))
        if not shown.size:
            return
        part = pixels[y0 - top:y1 - top][:, columns[shown]]
        coverage = part[..., 3:] * alpha
        light = part[..., :3] * coverage * np.asarray(tint, dtype=np.float32)
        behind = canvas[y0:y1][:, shown]
        canvas[y0:y1, shown] = np.minimum(behind + light, 1.0) if additive else light + behind * (1 - coverage)


def render_weather_frames(weather: Weather, load_sheet: SheetLoader) -> list[Image.Image]:
    """One loop of `FRAMES` pictures, or an empty list when none of the artwork is available. XML particles are not drawn."""
    canvas = WeatherCanvas(weather, load_sheet)
    if not canvas.has_art():
        return []
    return [canvas.frame(i) for i in range(FRAMES)]


def encode_shared_palette_gif(frames: list[Image.Image], frame_ms: int) -> bytes:
    width, height = frames[0].size
    sample = Image.new("RGB", (width, height * 4))
    for row in range(4):
        sample.paste(frames[row * len(frames) // 4], (0, row * height))
    palette = sample.quantize(255, method=Image.Quantize.MEDIANCUT)
    packed = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    out = io.BytesIO()
    packed[0].save(out, "GIF", save_all=True, append_images=packed[1:], duration=frame_ms, loop=0, optimize=False)
    return out.getvalue()


def render_weather_gif(weather: Weather, load_sheet: SheetLoader) -> tuple[bytes, int] | None:
    """`(gif bytes, frame count)`, or None when none of the artwork is available."""
    frames = render_weather_frames(weather, load_sheet)
    return (encode_shared_palette_gif(frames, FRAME_MS), len(frames)) if frames else None
