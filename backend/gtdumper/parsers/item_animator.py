"""Growtopia Item Effects Extractor & Animated Pixel-Art GIF Renderer.

Parses Growtopia `ItemRenderers/*.xml` files (sprites, `<SpriteAnimation>` frame lists,
`<RenderRules>` mirrored layers such as wings/front+back cars, `<ParticleSystems>` punch,
jump, tile-break & aura effects, and `<RenderOptions>`) plus `items.dat` animation/FX
fields to:
1. Produce a clean, human-readable **Item Effects** summary (punch beams, jump trails,
   tile-break explosions, mounts/vehicles, hit FX, sounds, animation states).
2. Render a crisp, nearest-neighbor looping **animated `.gif`** showcasing the item's
   real animation cycles & particle effects for Discord!
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .rttex import crop_sprite_cell, guess_cell_size
from .watermark import apply_watermark

STAGE_LABELS: dict[str, str] = {
    "OnPunchStart": "Punch FX",
    "OnPunchUpdate": "Punch Hold FX",
    "OnPunchEnd": "Punch End FX",
    "OnDestroyedTile": "Tile-Break FX",
    "AddClothingParticles": "Wearable Particle FX",
    "OnEquip": "Equip FX",
    "OnJump": "Jump FX",
    "OnDeath": "Death FX",
    "OnMove": "Move Trail FX",
}


def _parse_pair(text: str | None, default: tuple[int, int] = (0, 0)) -> tuple[int, int]:
    if not text or "," not in text:
        return default
    parts = text.split(",")
    try:
        return int(float(parts[0].strip())), int(float(parts[1].strip()))
    except ValueError:
        return default


def parse_item_renderer_full(xml_path: Path) -> dict[str, Any]:
    """Deep-parse an `ItemRenderer` XML for sprites, animations, render layers, particle FX & options."""
    raw = xml_path.read_text(encoding="utf-8", errors="replace")
    root = ET.fromstring(raw)

    # 1. Sprites map: name -> {file, size, frame}
    sprites: dict[str, dict[str, Any]] = {}
    for sp in root.iter("Sprite"):
        sname = sp.attrib.get("name", "")
        if not sname:
            continue
        sprites[sname] = {
            "name": sname,
            "file": sp.attrib.get("fileName", ""),
            "size": int(sp.attrib.get("textureSize") or 32),
            "frame": _parse_pair(sp.attrib.get("frame"), (0, 0)),
        }

    # 2. Animations list
    animations: list[dict[str, Any]] = []
    for anim in root.iter("SpriteAnimation"):
        frames = [_parse_pair(f.text, (0, 0)) for f in anim.findall("Frame") if f.text and "," in f.text]
        if not frames:
            continue
        anim_time = int(float(anim.attrib.get("animTime") or 600))
        animations.append({
            "name": anim.attrib.get("name", ""),
            "sprite": anim.attrib.get("sprite", ""),
            "play_on_state": anim.attrib.get("playOnState", ""),
            "anim_time_ms": max(150, anim_time),
            "is_loop": anim.attrib.get("isLoop", "true").lower() == "true",
            "frames": frames,
        })

    # 3. RenderOptions
    render_options: dict[str, str] = {}
    for ro in root.iter("RenderOptions"):
        for s in ro.iter("Set"):
            k = s.attrib.get("name", "")
            if k:
                render_options[k] = (s.text or "").strip()

    # 4. ParticleSystems
    particles: list[dict[str, Any]] = []
    for ps in root.iter("ParticleSystem"):
        pname = ps.attrib.get("name", "")
        stage = ps.attrib.get("updateStage", "")
        state = ps.attrib.get("updateState", "")
        secondary = ps.attrib.get("secondary", "")
        p_sets: dict[str, str] = {}
        e_sets: dict[str, str] = {}
        p_elem = ps.find("Particle")
        if p_elem is not None:
            for s in p_elem.findall("Set"):
                if "name" in s.attrib:
                    p_sets[s.attrib["name"]] = (s.text or "").strip()
        e_elem = ps.find("Emitter")
        if e_elem is not None:
            for s in e_elem.findall("Set"):
                if "name" in s.attrib:
                    e_sets[s.attrib["name"]] = (s.text or "").strip()
        particles.append({
            "name": pname,
            "stage": stage,
            "state": state,
            "secondary": secondary,
            "sprite": p_sets.get("sprite", ""),
            "is_beam": p_sets.get("isBeamParticle", "").lower() == "true",
            "blending": p_sets.get("blendingMode", ""),
            "use_gravity": p_sets.get("useGravity", "").lower() == "true",
            "offset": _parse_pair(e_sets.get("offset"), (0, 0)),
            "count": e_sets.get("particlesPerEmission", "1"),
        })

    # 5. RenderRules (captures sprite layers, offsets, and flip="1,0" for mirrored wings!)
    render_layers: list[dict[str, Any]] = []
    rr = root.find("RenderRules")
    if rr is not None:
        for rule in rr:
            for sr in rule.iter("SpriteRender"):
                sname = sr.attrib.get("name", "")
                if not sname:
                    continue
                fx, fy = _parse_pair(sr.attrib.get("flip"), (0, 0))
                ox, oy = _parse_pair(sr.attrib.get("offset"), (0, 0))
                render_layers.append({
                    "rule": rule.tag,
                    "sprite": sname,
                    "offset": (ox, oy),
                    "flip_x": fx != 0,
                    "flip_y": fy != 0,
                })

    # 6. StateMachines
    states: list[str] = []
    for st in root.iter("State"):
        if st.attrib.get("name") and st.attrib["name"] not in states:
            states.append(st.attrib["name"])

    return {
        "filename": xml_path.name,
        "sprites": sprites,
        "animations": animations,
        "render_options": render_options,
        "particles": particles,
        "render_layers": render_layers,
        "states": states,
    }


def summarize_item_effects(
    item: dict[str, Any] | None,
    renderer_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a crisp, human-readable list of all visual/gameplay effects an item has."""
    effects: list[str] = []
    tags: list[str] = []

    if item:
        if item.get("hit_fx_name"):
            dur = int(item.get("hit_fx_duration_ms") or 0)
            effects.append(f"**Hit FX:** `{item['hit_fx_name']}`" + (f" ({dur / 1000:.1f}s)" if dur else ""))
            tags.append("Hit FX")
        if item.get("extra_file") and (".wav" in item["extra_file"].lower() or ".ogg" in item["extra_file"].lower()):
            effects.append(f"**Custom Audio:** `{Path(item['extra_file']).name}`")
            tags.append("Custom SFX")
        if int(item.get("light_range") or 0) > 0:
            effects.append(f"**Light Source:** emits light (range {item['light_range']})")
            tags.append("Light")
        if int(item.get("is_rayman") or 0) > 0:
            effects.append("**Multi-Tile Punch (Rayman-style)**")
            tags.append("Multi-Punch")
        if int(item.get("can_sit") or 0) > 0:
            effects.append("**Sittable / Chair**")
        if item.get("punch_options"):
            effects.append(f"**Punch Options:** `{item['punch_options'][:100]}`")
        if item.get("extra_options"):
            effects.append(f"**Extra Options:** `{item['extra_options'][:100]}`")

    if renderer_data:
        opts = renderer_data.get("render_options") or {}
        if opts.get("IsCar", "").lower() == "true" or opts.get("IsRv", "").lower() == "true":
            effects.append("**Vehicle / Car Mount** (custom driving animation)")
            tags.append("Vehicle")
        elif opts.get("IsRidingBird", "").lower() == "true":
            effects.append("**Mount / Riding Effect**")
            tags.append("Mount")
        if opts.get("HasDeathParticles", "").lower() == "true" or opts.get("HideAngelOnDeath", "").lower() == "true":
            effects.append("**Custom Death Effect**")
            tags.append("Death FX")
        if opts.get("IgnoreDefaultDestroyedTileEffect", "").lower() == "true":
            effects.append("**Custom Tile-Break Effect**")
            tags.append("Break FX")

        # Group particle systems cleanly by trigger stage/state
        ps_groups: dict[str, list[str]] = {}
        for ps in renderer_data.get("particles") or []:
            stage = ps.get("stage") or ""
            state = ps.get("state") or ""
            if state:
                short_state = state.split(".")[-1]
                label = f"{short_state} Particle FX"
            else:
                label = STAGE_LABELS.get(stage, stage or "Secondary FX")
            desc_parts = [ps["name"].replace("ps_", "")]
            if ps.get("is_beam"):
                desc_parts.append("beam")
            if ps.get("use_gravity"):
                desc_parts.append("burst/shrapnel")
            if ps.get("blending") == "ADDITIVE":
                desc_parts.append("glow")
            ps_groups.setdefault(label, []).append(" · ".join(desc_parts))

        for label, items_desc in list(ps_groups.items())[:6]:
            effects.append(f"**{label}:** {', '.join(items_desc[:3])}")
            tags.append(label)

        states = renderer_data.get("states") or []
        if states:
            effects.append(f"**Animation States:** `{'`, `'.join(states[:8])}`")

    return {
        "has_effects": bool(effects),
        "effects": effects[:10],
        "tags": list(dict.fromkeys(tags))[:8],
        "summary": "\n".join(f"• {e}" for e in effects[:8]) if effects else "Standard item (no custom renderer or special FX).",
    }


def _is_non_empty(img: Image.Image, min_pixels: int = 10) -> bool:
    arr = np.array(img)
    return int(np.count_nonzero(arr[:, :, 3] > 8)) >= min_pixels


def _encode_gif(frames: list[Image.Image], durations_ms: list[int], watermark: bool = True) -> bytes:
    """Encode a list of RGBA PIL frames onto a crisp dark canvas as an infinite-loop GIF."""
    if not frames:
        raise ValueError("No frames to encode")
    bg_color = (12, 16, 24, 255)
    prepared: list[Image.Image] = []
    for fr in frames:
        if watermark:
            canvas = apply_watermark(fr, is_gif_frame=True)
        else:
            canvas = Image.new("RGBA", fr.size, bg_color)
            canvas.alpha_composite(fr)
        prepared.append(canvas.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255))

    buf = io.BytesIO()
    prepared[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=prepared[1:],
        duration=durations_ms,
        loop=0,
        optimize=False,
    )
    return buf.getvalue()


def render_renderer_gif(
    renderer_data: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
    scale: int = 4,
) -> tuple[bytes, int] | None:
    """Render an animated looping GIF directly from a Growtopia `ItemRenderer` XML.

    Showcases the item's main sprite animations (including mirrored wings / multi-layer
    render rules) and overlays active punch/jump particle sprites on action frames!
    Returns `(gif_bytes, frame_count)` or `None` if fewer than 2 distinct frames exist.
    """
    sprites = renderer_data.get("sprites") or {}
    animations = renderer_data.get("animations") or []
    render_layers = renderer_data.get("render_layers") or []
    particles = renderer_data.get("particles") or []

    if not sprites:
        return None

    # Identify the primary body/item sprite(s) referenced in RenderRules (fallback: first sprite)
    primary_layers = [
        ly for ly in render_layers if ly["sprite"] in sprites
    ]
    if not primary_layers:
        first_name = next(iter(sprites))
        primary_layers = [{"rule": "Default", "sprite": first_name, "offset": (0, 0), "flip_x": False, "flip_y": False}]

    primary_sprite_names = {ly["sprite"] for ly in primary_layers}

    # Cache loaded sheets locally
    sheet_cache: dict[str, Image.Image | None] = {}

    def get_sheet(file_ref: str) -> Image.Image | None:
        key = Path(file_ref).name.lower()
        if key not in sheet_cache:
            sheet_cache[key] = load_sheet(Path(file_ref).name)
        return sheet_cache[key]

    def grab(sp_name: str, frame_xy: tuple[int, int] | None = None) -> Image.Image | None:
        sp = sprites.get(sp_name)
        if not sp or not sp.get("file"):
            return None
        sh = get_sheet(sp["file"])
        if sh is None:
            return None
        cs = sp.get("size") or guess_cell_size(sp["file"], sh.width, sh.height)
        fx, fy = frame_xy if frame_xy is not None else sp["frame"]
        return crop_sprite_cell(sh, fx, fy, cell_size=cs, scale=1)

    # Collect timeline of (sprite_frame_overrides, particle_overlays, duration_ms, label)
    timeline: list[tuple[dict[str, tuple[int, int]], list[str], int]] = []

    # Gather animations targeting primary sprites (ordered: Idle -> Blink/Move/Jump/Dance -> Punch)
    primary_anims = [a for a in animations if a["sprite"] in primary_sprite_names]
    order_weight = lambda a: (
        0 if "idle" in a["name"].lower() or "equip" in a["name"].lower()
        else 1 if any(k in a["name"].lower() for k in ("blink", "walk", "move", "dance", "jump", "fall"))
        else 2 if "punch" in a["name"].lower()
        else 3
    )
    primary_anims.sort(key=order_weight)

    # Identify punch & jump particle sprites so we can showcase them during Punch / Jump states!
    punch_ps_sprites = [
        ps["sprite"] for ps in particles
        if ps.get("sprite") in sprites and ("punch" in (ps.get("stage", "") + ps.get("state", "") + ps.get("name", "")).lower())
    ]
    other_ps_sprites = [
        ps["sprite"] for ps in particles
        if ps.get("sprite") in sprites and ps["sprite"] not in punch_ps_sprites
    ]

    for anim in primary_anims:
        frames = anim["frames"]
        per_frame = max(90, min(450, anim["anim_time_ms"] // max(1, len(frames))))
        is_punch = "punch" in (anim["name"] + anim["play_on_state"]).lower()
        is_jump = any(k in (anim["name"] + anim["play_on_state"]).lower() for k in ("jump", "fall", "move", "dance"))
        fx_list = punch_ps_sprites[:2] if is_punch else (other_ps_sprites[:1] if is_jump else [])
        for fxy in frames:
            timeline.append(({anim["sprite"]: fxy}, fx_list, per_frame))
            if is_punch and fx_list:
                # Hold a second beat with particle pulse so punch FX is clearly visible!
                timeline.append(({anim["sprite"]: fxy}, fx_list, per_frame))

    # Also showcase any animated secondary/particle sprites (e.g. a_shrapnel or trail animations)
    if len(timeline) < 3:
        for anim in animations:
            if anim["sprite"] not in primary_sprite_names and len(anim["frames"]) > 1:
                per_frame = max(100, min(350, anim["anim_time_ms"] // len(anim["frames"])))
                for fxy in anim["frames"]:
                    timeline.append(({anim["sprite"]: fxy}, [anim["sprite"]], per_frame))

    # If still only 1 frame but we have particle FX sprites, create an Idle -> FX Pulse showcase!
    if len(timeline) < 2 and (punch_ps_sprites or other_ps_sprites):
        fx = (punch_ps_sprites or other_ps_sprites)[:2]
        timeline = [
            ({}, [], 420),
            ({}, fx, 260),
            ({}, fx, 260),
        ]

    if len(timeline) < 2:
        return None

    # Determine bounding box canvas size in native pixels
    max_sp_size = max((sprites[ly["sprite"]]["size"] for ly in primary_layers), default=32)
    is_dual_wing = len(primary_layers) >= 2 and any(ly["flip_x"] for ly in primary_layers)
    has_fx = any(fx for _, fx, _ in timeline)
    base_w = max_sp_size * (2 if is_dual_wing else 1) + (36 if has_fx else 16)
    base_h = max_sp_size + (20 if has_fx else 16)
    cx = base_w // 2
    cy = base_h // 2

    pil_frames: list[Image.Image] = []
    durations: list[int] = []

    for idx, (overrides, fx_sprites, dur) in enumerate(timeline[:28]):
        canvas = Image.new("RGBA", (base_w, base_h), (0, 0, 0, 0))

        # 1. Draw primary item layers (honoring flip_x & relative offsets for mirrored wings / car front+back)
        ref_ox, ref_oy = primary_layers[0]["offset"]
        for ly in primary_layers:
            sname = ly["sprite"]
            fxy = overrides.get(sname)
            sp_img = grab(sname, fxy)
            if sp_img is None:
                continue
            if ly["flip_x"]:
                sp_img = sp_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if ly["flip_y"]:
                sp_img = sp_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

            dx = ly["offset"][0] - ref_ox
            dy = ly["offset"][1] - ref_oy
            # Spread mirrored wing halves cleanly apart so both wings are clearly visible
            if is_dual_wing:
                dx = -sp_img.width // 2 + 2 if not ly["flip_x"] else sp_img.width // 2 - 2
                dy = 0
            px = cx - sp_img.width // 2 + dx
            py = cy - sp_img.height // 2 + dy
            canvas.alpha_composite(sp_img, (max(0, min(base_w - sp_img.width, px)), max(0, min(base_h - sp_img.height, py))))

        # 2. Overlay active particle / punch / beam effect sprites
        for f_i, fx_name in enumerate(fx_sprites):
            fx_img = grab(fx_name, overrides.get(fx_name))
            if fx_img is None:
                continue
            # Slight motion pulse across consecutive frames
            nudge = 4 if (idx % 2 == 1) else 0
            fx_x = min(base_w - fx_img.width, cx + (8 + nudge if f_i == 0 else -fx_img.width - 8 - nudge))
            fx_y = max(0, min(base_h - fx_img.height, cy - fx_img.height // 2))
            canvas.alpha_composite(fx_img, (max(0, fx_x), fx_y))

        upscaled = canvas.resize((base_w * scale, base_h * scale), Image.Resampling.NEAREST)
        pil_frames.append(upscaled)
        durations.append(dur)

    if len(pil_frames) < 2:
        return None

    return _encode_gif(pil_frames, durations), len(pil_frames)


def render_standard_item_gif(
    item: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
    scale: int = 4,
) -> tuple[bytes, int] | None:
    """Fallback GIF animator for non-XML multi-frame items (animated foregrounds, toggleables, wearables)."""
    tex = item.get("texture") or ""
    if not tex:
        return None
    sh = load_sheet(Path(tex).name)
    if sh is None:
        return None
    cs = guess_cell_size(tex, sh.width, sh.height)
    tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    spread = int(item.get("spread_type") or 0)
    action = int(item.get("action_type") or 0)

    # Determine candidate animation frame count
    span = 1
    if action == 21:  # Animated Foreground
        span = 4
    elif spread in (5, 7, 9):
        span = {5: 2, 7: 3, 9: 4}[spread]
    elif action == 20 and Path(tex).name.lower().startswith("player_") and "_icon" not in tex.lower():
        span = 2

    if span <= 1:
        return None

    raw_frames: list[Image.Image] = []
    for dx in range(span):
        if (tx + dx + 1) * cs > sh.width:
            break
        crop = crop_sprite_cell(sh, tx + dx, ty, cell_size=cs, scale=1)
        if _is_non_empty(crop):
            raw_frames.append(crop)

    # Ensure frames actually differ pixel-wise (don't animate identical static copies)
    if len(raw_frames) < 2:
        return None
    first_arr = np.array(raw_frames[0])
    if not any(np.any(np.array(fr) != first_arr) for fr in raw_frames[1:]):
        return None

    pad = 8
    w, h = cs + pad * 2, cs + pad * 2
    upscaled: list[Image.Image] = []
    for fr in raw_frames:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(fr, (pad, pad))
        upscaled.append(canvas.resize((w * scale, h * scale), Image.Resampling.NEAREST))

    return _encode_gif(upscaled, [260] * len(upscaled)), len(upscaled)
