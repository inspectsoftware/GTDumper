"""Full Animated Growtopia Item Showcase Sheet Renderer (`/showitem`).

Produces ONE single dark-studio animated looping GIF containing everything about ANY
Growtopia item (all 16,600+ items — XML multi-form wearables/pets/transforms, standard
wearables, blocks/furniture, spliceable items, and unreleased XML leaks):
- Top Hero Dossier: Official Inventory Icon (`*_icon.rttex` fallback to sheet), Item Name,
  pixel-centered Tier/Status/Rarity pills, wrapped in-game description, How to Get, Price,
  Release/Trade-Lock window, and core specs (ID, Slot/Type, Break Hits, Grow Time, Stack, Flags).
- Middle Animated Showcase Grid:
  - Wearables rendered directly ON a real Growtopian avatar (`player_head` + `player_eyes` + `player_arm`)
    across all forms/stages (Equipped on Avatar, Move/Jump, Pet Form, Wings & Pet Combined,
    Transform Form, Alternate Dark/Light or Ground/Hover forms, Style Variants, Punch FX,
    VFX/Trail, Break/Hit FX) with locked union world bounds (zero scale pumping or jitter!).
  - Non-XML wearables: Official Inventory Icon + Animated On-Avatar Preview.
  - Blocks/Furniture/Tools: Tile/Block Preview (animated if multi-frame) + Visual Splice Recipe
    (`Ingredient A + Ingredient B -> Result`) when spliceable + 3x3 Placed World Preview!
- Bottom Effects & Specs Strip + `Growtopia Uncovered` watermark footer.
"""

from __future__ import annotations

import io
import math
import textwrap
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from .item_animator import (
    ALT_FORM_KEYWORDS,
    LAYER_ORDER,
    _aligned_top_left,
    _compose_layers_onto_tile,
    _compute_locked_bounds,
    _crop_rect,
    _is_non_empty,
    _scale_sprite,
    _tint_alpha,
    is_punch_anim,
    layer_placement,
    make_punch_renderer,
    move_label,
    place_sprite,
    plan_punch_fx,
    select_active_layers,
    select_state_anims,
    split_particles,
    summarize_item_effects,
)
from .rttex import crop_sprite_cell, guess_cell_size
from .visual_studio import CLOTHING_SLOT_LAYOUT, _build_avatar_layers, _extract_static_wearable
from .watermark import (
    WATERMARK_INVITE,
    WATERMARK_TITLE,
    _load_font,
    _make_diagonal_stamp,
    _text_size,
)
from .weather_renderer import FRAME_MS as WEATHER_FRAME_MS
from .weather_renderer import HEIGHT as WEATHER_HEIGHT
from .weather_renderer import WIDTH as WEATHER_WIDTH
from .weather_renderer import encode_shared_palette_gif
from .weather_scenes import is_weather_machine


def _fmt_grow(seconds: int) -> str:
    if seconds <= 0:
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h >= 24:
        d, h2 = divmod(h, 24)
        return f"{d}d {h2}h" if h2 else f"{d}d"
    if h:
        return f"{h}h {m}m" if m else f"{h}h"
    if m:
        return f"{m}m {s}s" if s else f"{m}m"
    return f"{s}s"


def _draw_pill(
    d: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: Any,
    bg: tuple[int, int, int, int],
    fg: tuple[int, int, int, int],
    pad_x: int = 7,
    pad_y: int = 4,
) -> int:
    """Draw a pixel-centered pill badge and return its total width."""
    bb = d.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    pw, ph = tw + pad_x * 2, th + pad_y * 2
    d.rounded_rectangle([x, y, x + pw, y + ph], radius=4, fill=bg)
    d.text((x + pad_x - bb[0], y + pad_y - bb[1]), text, font=font, fill=fg)
    return pw


def _load_official_icon(
    item: dict[str, Any],
    get_sheet: Callable[[str], Image.Image | None],
) -> Image.Image | None:
    """Prefer `<sheet>_icon.rttex` (Growtopia's official backpack icon) before falling back to main sheet."""
    tex = str(item.get("texture") or "")
    if not tex:
        return None
    tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    stem = Path(tex).stem
    if not stem.lower().endswith("_icon"):
        icon_sh = get_sheet(f"game/{stem}_icon.rttex")
        if icon_sh is not None:
            cs = guess_cell_size(f"{stem}_icon.rttex", icon_sh.width, icon_sh.height)
            if (tx + 1) * cs <= icon_sh.width and (ty + 1) * cs <= icon_sh.height:
                crop = _crop_rect(icon_sh, tx, ty, cs, cs)
                if _is_non_empty(crop, 6):
                    return crop
    sh = get_sheet(tex)
    if sh is None:
        return None
    cs = guess_cell_size(tex, sh.width, sh.height)
    crop = _crop_rect(sh, tx, ty, cs, cs)
    return crop if _is_non_empty(crop, 4) else None


def _switched_on_cells(item: dict[str, Any], get_sheet: Callable[[str], Image.Image | None]) -> list[Image.Image]:
    """The two blinking cells that follow a weather machine's switched-off cell."""
    texture = str(item.get("texture") or "")
    sheet = get_sheet(texture) if texture else None
    if sheet is None:
        return []
    size = guess_cell_size(texture, sheet.width, sheet.height)
    x, y = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    cells = [_crop_rect(sheet, x + step, y, size, size) for step in (1, 2) if (x + step + 1) * size <= sheet.width]
    return [cell for cell in cells if _is_non_empty(cell, 4)]


def _compose_on_avatar(
    avatar_layers: list[tuple[int, Image.Image, int, int]],
    layers: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
    grab: Callable[[str, tuple[int, int] | None], Image.Image | None],
    overrides: dict[str, tuple[int, int]],
    pulse_sprites: set[str],
    phase: float,
    mode: str,
    tile_w: int,
    tile_h: int,
    include_pet: bool = False,
    pet_layers: list[dict[str, Any]] | None = None,
    pet_overrides: dict[str, tuple[int, int]] | None = None,
    static_wearable: Image.Image | None = None,
    clothing_type: int = 0,
    bob_px: int = 0,
    locked_canvas: tuple[int, int] = (102, 68),
) -> Image.Image:
    """Render wearable item layers cleanly ON a real layered Growtopian avatar inside a locked-scale stage!"""
    nat_w, nat_h = locked_canvas
    cx = (nat_w // 2 - 14) if include_pet else (nat_w // 2)
    cy = nat_h // 2 + 8

    drawables: list[tuple[int, Image.Image, int, int]] = []
    # Layered pixel-accurate Growtopia character (back arm=42, bare feet=46, head+body+eyes=48, front arm=68)
    for av_z, av_im, av_dx, av_dy in avatar_layers:
        drawables.append((av_z, av_im, cx - 16 + av_dx, cy - 16 + av_dy + bob_px))

    active = select_active_layers(layers, mode)

    sprite_flips: dict[str, set[bool]] = {}
    for ly in active:
        sprite_flips.setdefault(ly["sprite"], set()).add(bool(ly["flip_x"]))

    for ly in active:
        spn = ly["sprite"]
        sp_img = grab(spn, overrides.get(spn))
        if sp_img is None or not _is_non_empty(sp_img, 4):
            continue
        if ly["flip_x"]:
            sp_img = sp_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if ly["flip_y"]:
            sp_img = sp_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        sx, sy = ly.get("scale", (1.0, 1.0))
        if abs(sx - 1.0) > 0.05 or abs(sy - 1.0) > 0.05:
            sp_img = sp_img.resize(
                (max(4, int(round(sp_img.width * sx))), max(4, int(round(sp_img.height * sy)))),
                Image.Resampling.NEAREST,
            )
        if spn in pulse_sprites:
            sp_img = _tint_alpha(sp_img, 0.45 + 0.55 * (0.5 + 0.5 * math.sin(phase * math.tau)))

        ox, oy, angle = layer_placement(ly, mode)
        align = ly.get("alignment") or "CENTER"
        if len(sprite_flips.get(spn, set())) == 2 and align == "CENTER" and ox == 0:
            ox = (-sp_img.width // 2 + 2) if not ly["flip_x"] else (sp_img.width // 2 - 2)
        oy += bob_px
        if ly["rule"] == "RenderShoes":
            oy += 10
        elif ly["rule"] == "RenderBackpack":
            oy += 12
        elif ly["rule"] == "RenderHat" and sp_img.height >= 28:
            oy += 6

        sp_img, x0, y0 = place_sprite(sp_img, ox, oy, align, angle)
        drawables.append((LAYER_ORDER.get(ly["rule"], 55), sp_img, cx + x0, cy + y0))

    # Optional floating companion pet alongside the avatar (e.g. "WINGS & PET" combined panel!)
    if include_pet and pet_layers:
        pet_bob = int(round(math.sin((phase + 0.25) * math.tau) * 3))
        for ly in pet_layers[:2]:
            spn = ly["sprite"]
            sp_img = grab(spn, (pet_overrides or {}).get(spn))
            if sp_img is None or not _is_non_empty(sp_img, 4):
                continue
            x0, y0 = _aligned_top_left(38, -16 + pet_bob, sp_img.width, sp_img.height, "CENTER")
            drawables.append((85, sp_img, cx + x0, cy + y0))

    # Non-XML wearable fallback
    if not active and static_wearable is not None and _is_non_empty(static_wearable, 4):
        slot_order, (sox, soy), _ = CLOTHING_SLOT_LAYOUT.get(clothing_type, (65, (0, -2), "Cosmetic"))
        drawables.append((
            slot_order,
            static_wearable,
            cx + sox - static_wearable.width // 2,
            cy + soy - static_wearable.height // 2 + bob_px,
        ))

    drawables.sort(key=lambda x: x[0])
    stage = Image.new("RGBA", (nat_w, nat_h), (0, 0, 0, 0))
    for _, im, dx, dy in drawables:
        if dx + im.width <= 0 or dy + im.height <= 0 or dx >= nat_w or dy >= nat_h:
            continue
        sx0 = max(0, -dx)
        sy0 = max(0, -dy)
        sx1 = min(im.width, nat_w - dx)
        sy1 = min(im.height, nat_h - dy)
        if sx1 > sx0 and sy1 > sy0:
            stage.alpha_composite(im.crop((sx0, sy0, sx1, sy1)), (max(0, dx), max(0, dy)))

    # Crisp integer scale that ALWAYS fits nat_w x nat_h cleanly inside tile_w x tile_h (constant every frame!)
    fit = max(1, min(3, (tile_w - 8) // nat_w, (tile_h - 8) // nat_h))
    scaled = stage.resize((nat_w * fit, nat_h * fit), Image.Resampling.NEAREST)
    out = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    # Subtle ground line touching exact soles of avatar feet (y = cy - 16 + 31 = cy + 15)
    d = ImageDraw.Draw(out)
    gy = (tile_h - scaled.height) // 2 + int((cy + 15) * fit)
    if 10 < gy < tile_h - 6:
        d.line([(16, gy), (tile_w - 16, gy)], fill=(64, 82, 110, 95), width=1)
    out.alpha_composite(scaled, ((tile_w - scaled.width) // 2, (tile_h - scaled.height) // 2))
    return out


def render_showitem_sheet_gif(
    item: dict[str, Any],
    obtain: dict[str, Any],
    release_status: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
    renderer_data: dict[str, Any] | None = None,
    recipe_ingredients: list[tuple[str, Image.Image | None]] | None = None,
    num_frames: int = 12,
    frame_ms: int = 130,
    weather_frames: list[Image.Image] | None = None,
) -> tuple[bytes, int]:
    """Render a complete, studio-grade animated `/showitem` dossier sheet GIF for ANY Growtopia item."""
    if weather_frames:
        num_frames, frame_ms = len(weather_frames), WEATHER_FRAME_MS
    sheet_cache: dict[str, Image.Image | None] = {}

    def get_sheet(ref: str) -> Image.Image | None:
        clean = ref.strip().replace("\\", "/").lstrip("/")
        k = clean.lower()
        if k not in sheet_cache:
            sheet_cache[k] = load_sheet(clean)
        return sheet_cache[k]

    is_wearable = int(item.get("action_type") or 0) == 20
    clothing_type = int(item.get("clothing_type") or 0)
    has_xml = bool(renderer_data and (renderer_data.get("sprites") or {}))
    arm_poses = (renderer_data or {}).get("arm_poses") or {}
    base_avatar, moving_avatar = (
        _build_avatar_layers(
            get_sheet,
            has_shirt=(is_wearable and clothing_type == 1),
            has_shoes=(is_wearable and clothing_type == 3 and not has_xml),
            arm_pose=arm_poses.get(mode),
        )
        for mode in ("IDLE", "MOVE")
    )
    icon_img = _load_official_icon(item, get_sheet)
    raw_cell = _extract_static_wearable(item, get_sheet) if is_wearable else None
    if raw_cell is None and item.get("texture"):
        sh = get_sheet(str(item["texture"]))
        if sh is not None:
            cs = guess_cell_size(str(item["texture"]), sh.width, sh.height)
            raw_cell = _crop_rect(sh, int(item.get("texture_x") or 0), int(item.get("texture_y") or 0), cs, cs)

    effects = summarize_item_effects(item, renderer_data)

    # ---------------- Build Sorted Animated Stages ----------------
    stages: list[dict[str, Any]] = []

    if renderer_data and (renderer_data.get("sprites") or {}):
        sprites = renderer_data["sprites"]
        animations = renderer_data.get("animations") or []
        render_layers = renderer_data.get("render_layers") or []
        particles = renderer_data.get("particles") or []
        pulse_sprites = set(renderer_data.get("pulse_sprites") or [])

        primary_layers = [ly for ly in render_layers if ly["sprite"] in sprites]
        if not primary_layers:
            first_name = next(iter(sprites))
            primary_layers = [{
                "rule": "Default",
                "order": 50,
                "sprite": first_name,
                "offset": (0, 0),
                "flip_x": False,
                "flip_y": False,
                "scale": (1.0, 1.0),
                "on_state": "",
                "alignment": "CENTER",
                "variant": "",
            }]
        primary_names = {ly["sprite"] for ly in primary_layers}
        wearable_layers = [ly for ly in primary_layers if ly["rule"] not in ("RenderPet", "RenderTransform")]
        pet_layers = [ly for ly in primary_layers if ly["rule"] == "RenderPet"]
        transform_layers = [ly for ly in primary_layers if ly["rule"] == "RenderTransform"]
        if pet_layers and wearable_layers and {ly["sprite"] for ly in pet_layers} == {ly["sprite"] for ly in wearable_layers}:
            pet_layers = []

        has_dual_pet = bool(wearable_layers and pet_layers)
        has_transform = bool(transform_layers)
        base_layers = wearable_layers or primary_layers
        variant_names = list(dict.fromkeys(ly.get("variant", "") for ly in base_layers if ly.get("variant")))
        has_variants = len(variant_names) >= 2

        def grab(sp_name: str, frame_xy: tuple[int, int] | None = None) -> Image.Image | None:
            sp = sprites.get(sp_name)
            if not sp:
                return None
            fref = sp.get("file") or ""
            if not fref:
                return raw_cell
            sh = get_sheet(fref)
            if sh is None:
                return None
            fx, fy = frame_xy if frame_xy is not None else sp["frame"]
            return _crop_rect(sh, fx, fy, sp["tw"], sp["th"])

        anim_by_sprite: dict[str, list[dict[str, Any]]] = {}
        for a in animations:
            anim_by_sprite.setdefault(a["sprite"], []).append(a)

        idle_anims = [
            a for a in animations
            if a["sprite"] in primary_names
            and any(k in (a["name"] + a["play_on_state"]).lower() for k in ("idle", "equip", "blink", "sleep", "punch.no"))
        ]
        move_anims = [
            a for a in animations
            if a["sprite"] in primary_names
            and any(k in (a["name"] + a["play_on_state"]).lower() for k in ("move", "walk", "jump", "fall", "dance", "fly"))
        ]
        punch_anims = [
            a for a in animations
            if a["sprite"] in primary_names
            and is_punch_anim(a)
        ]
        other_p = [a for a in animations if a["sprite"] in primary_names and a not in idle_anims and a not in move_anims and a not in punch_anims]
        if not idle_anims and other_p:
            idle_anims = other_p

        move_anims = select_state_anims(move_anims, base_layers, "MOVE")

        alt_form_anims: dict[str, list[dict[str, Any]]] = {}
        for a in animations:
            if a["sprite"] not in primary_names:
                continue
            ps_low = (a["play_on_state"] or "").lower()
            for kw, lbl in ALT_FORM_KEYWORDS:
                if kw in ps_low:
                    alt_form_anims.setdefault(lbl, []).append(a)
                    break
        has_alt_forms = len(alt_form_anims) >= 2 and not has_variants

        idle_by_sp: dict[str, list[tuple[int, int]]] = {}
        for a in idle_anims:
            for fxy in a["frames"]:
                idle_by_sp.setdefault(a["sprite"], []).append(fxy)

        punch_ps, vfx_ps, break_ps = split_particles(particles, sprites)

        # 1. Primary Wearable / Style / Form Panels (ON AVATAR when wearable!)
        if has_variants:
            shared_ly = [ly for ly in base_layers if not ly.get("variant")]
            for vname in variant_names[:3]:
                v_ly = shared_ly + [ly for ly in base_layers if ly.get("variant") == vname]
                def _mk_var(vl: list[dict[str, Any]], vn: str):
                    def _r(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                        ph_t = fi / max(1, tot)
                        ov = {spn: seq[fi % len(seq)] for spn, seq in idle_by_sp.items()}
                        im = _compose_on_avatar(base_avatar, vl, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, bob_px=0)
                        return im, f"STYLE · {vn}"
                    return _r
                stages.append({"label": f"STYLE · {vname}", "accent": (160, 225, 255, 235), "render": _mk_var(v_ly, vname)})
        elif has_alt_forms:
            for flbl, fanims in list(alt_form_anims.items())[:3]:
                f_by_sp: dict[str, list[tuple[int, int]]] = {}
                for a in fanims:
                    for fxy in a["frames"]:
                        f_by_sp.setdefault(a["sprite"], []).append(fxy)
                f_st = {a["play_on_state"].lower() for a in fanims if a["play_on_state"]}
                f_ly = [ly for ly in base_layers if not ly.get("on_state") or any(s in ly["on_state"].lower() or ly["on_state"].lower() in s for s in f_st)] or base_layers
                def _mk_form(fl: list[dict[str, Any]], fsp: dict[str, list[tuple[int, int]]], lb: str):
                    def _r(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                        ph_t = fi / max(1, tot)
                        ov = {spn: seq[fi % len(seq)] for spn, seq in fsp.items()}
                        im = _compose_on_avatar(base_avatar, fl, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, bob_px=0)
                        return im, f"FORM · {lb}"
                    return _r
                stages.append({"label": f"FORM · {flbl}", "accent": (160, 225, 255, 235), "render": _mk_form(f_ly, f_by_sp, flbl)})
        else:
            lbl1 = "EQUIPPED (AVATAR)" if (is_wearable and wearable_layers) else "IDLE"
            idle_ovs = [{spn: seq[i % len(seq)] for spn, seq in idle_by_sp.items()} for i in range(num_frames)]
            idle_lb = _compute_locked_bounds(base_layers, sprites, grab, idle_ovs, "IDLE", fallback_img=raw_cell)
            def _r_idle(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                ov = {spn: seq[fi % len(seq)] for spn, seq in idle_by_sp.items()}
                if is_wearable and wearable_layers:
                    im = _compose_on_avatar(base_avatar, base_layers, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, bob_px=0)
                else:
                    im = _compose_layers_onto_tile(base_layers, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, 3, fallback_img=raw_cell, locked_bounds=idle_lb)
                return im, lbl1
            stages.append({"label": lbl1, "accent": (160, 225, 255, 235), "render": _r_idle})

        # 2. Dedicated PET FORM + WINGS & PET COMBINED (just like the reference sheet!)
        if has_dual_pet:
            pet_sps = {ly["sprite"] for ly in pet_layers}
            pet_anims = [a for a in idle_anims if a["sprite"] in pet_sps] or [a for a in animations if a["sprite"] in pet_sps]
            pet_seq: dict[str, list[tuple[int, int]]] = {}
            for a in pet_anims:
                if "punch.yes" in (a["play_on_state"] or "").lower() and len(pet_anims) > 1:
                    continue
                for fxy in a["frames"]:
                    pet_seq.setdefault(a["sprite"], []).append(fxy)
            pet_ovs = [{spn: seq[i % len(seq)] for spn, seq in pet_seq.items()} for i in range(num_frames)]
            pet_lb = _compute_locked_bounds(pet_layers, sprites, grab, pet_ovs, "IDLE")

            def _r_pet(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                ov = {spn: seq[fi % len(seq)] for spn, seq in pet_seq.items()}
                im = _compose_layers_onto_tile(pet_layers, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, 3, locked_bounds=pet_lb)
                bob = int(round(math.sin(ph_t * math.tau) * 3))
                out = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                out.alpha_composite(im, (0, max(-6, min(6, bob))))
                return out, "PET FORM"
            stages.append({"label": "PET FORM", "accent": (125, 211, 252, 235), "render": _r_pet})

            def _r_combo(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                ov = {spn: seq[fi % len(seq)] for spn, seq in idle_by_sp.items()}
                pov = {spn: seq[fi % len(seq)] for spn, seq in pet_seq.items()}
                im = _compose_on_avatar(
                    base_avatar, base_layers, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph,
                    include_pet=True, pet_layers=pet_layers, pet_overrides=pov, bob_px=0, locked_canvas=(128, 70),
                )
                return im, "WEARABLE & PET"
            stages.append({"label": "WEARABLE & PET", "accent": (165, 180, 252, 235), "render": _r_combo})

        # 3. Dedicated TRANSFORM FORM
        if has_transform:
            tf_sps = {ly["sprite"] for ly in transform_layers}
            tf_seq: dict[str, list[tuple[int, int]]] = {}
            for a in animations:
                if a["sprite"] in tf_sps:
                    for fxy in a["frames"]:
                        tf_seq.setdefault(a["sprite"], []).append(fxy)
            tf_ovs = [{spn: seq[i % len(seq)] for spn, seq in tf_seq.items()} for i in range(num_frames)]
            tf_lb = _compute_locked_bounds(transform_layers, sprites, grab, tf_ovs, "IDLE")

            def _r_tf(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                ov = {spn: seq[fi % len(seq)] for spn, seq in tf_seq.items()}
                return _compose_layers_onto_tile(transform_layers, sprites, grab, ov, pulse_sprites, ph_t, "IDLE", pw, ph, 3, locked_bounds=tf_lb), "TRANSFORM FORM"
            stages.append({"label": "TRANSFORM FORM", "accent": (216, 180, 254, 235), "render": _r_tf})

        # 4. MOVE / JUMP / DANCE (ON AVATAR with locked canvas — zero size popping!)
        if move_anims:
            mv_by_sp: dict[str, list[tuple[tuple[int, int], str]]] = {}
            for a in move_anims:
                lbl = move_label(a)[:12]
                for fxy in a["frames"]:
                    mv_by_sp.setdefault(a["sprite"], []).append((fxy, lbl))
            mv_sps = set(mv_by_sp.keys())
            mv_ly = [ly for ly in base_layers if ly["sprite"] in mv_sps] or base_layers
            if has_variants and variant_names:
                mv_ly = [ly for ly in mv_ly if not ly.get("variant") or ly.get("variant") == variant_names[0]]
            mv_ovs = [{**{s: q[i % len(q)] for s, q in idle_by_sp.items()}, **{s: q[i % len(q)][0] for s, q in mv_by_sp.items()}} for i in range(num_frames)]
            mv_lb = _compute_locked_bounds(mv_ly, sprites, grab, mv_ovs, "MOVE", fallback_img=raw_cell)

            def _r_mv(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                ov = {spn: seq[fi % len(seq)] for spn, seq in idle_by_sp.items()}
                sub = "MOVE"
                for spn, seq in mv_by_sp.items():
                    fxy, sl = seq[fi % len(seq)]
                    ov[spn] = fxy
                    sub = sl
                # Keep walking/moving characters planted on the ground; jump/fly arcs lift cleanly UP from ground and land back at 0
                is_air = any(k in sub.lower() for k in ("jump", "fly", "fall"))
                hop = -int(round(math.sin(ph_t * math.pi) * 3)) if is_air else 0
                if is_wearable and wearable_layers:
                    im = _compose_on_avatar(moving_avatar, mv_ly, sprites, grab, ov, pulse_sprites, ph_t, "MOVE", pw, ph, bob_px=hop)
                else:
                    im = _compose_layers_onto_tile(mv_ly, sprites, grab, ov, pulse_sprites, ph_t, "MOVE", pw, ph, 3, fallback_img=raw_cell, locked_bounds=mv_lb)
                return im, "MOVE" if sub == "MOVE" else f"MOVE · {sub}"
            stages.append({"label": "MOVE / JUMP", "accent": (134, 239, 172, 235), "render": _r_mv})

        # 5. PUNCH FX (pet or item firing beam/projectile!)
        if punch_anims or punch_ps:
            pu_by_sp: dict[str, list[tuple[int, int]]] = {}
            for a in punch_anims:
                for fxy in a["frames"]:
                    pu_by_sp.setdefault(a["sprite"], []).append(fxy)
            pu_actor = pet_layers if (has_dual_pet and any(ly["sprite"] in pu_by_sp for ly in pet_layers)) else base_layers
            if has_variants and variant_names:
                pu_actor = [ly for ly in pu_actor if not ly.get("variant") or ly.get("variant") == variant_names[0]]
            pu_ovs = [{**{s: q[i % len(q)] for s, q in idle_by_sp.items()}, **{s: q[i % len(q)] for s, q in pu_by_sp.items()}} for i in range(num_frames)]
            pu_lb = _compute_locked_bounds(pu_actor, sprites, grab, pu_ovs, "PUNCH", fallback_img=raw_cell)

            def _draw_pu_actor(fi: int, w: int, h: int) -> Image.Image:
                return _compose_layers_onto_tile(
                    pu_actor, sprites, grab, pu_ovs[fi], pulse_sprites, fi / num_frames, "PUNCH", w, h, 3,
                    fallback_img=raw_cell, locked_bounds=pu_lb,
                )

            _r_pu = make_punch_renderer(
                _draw_pu_actor, plan_punch_fx(punch_ps, particles, sprites), grab, anim_by_sprite
            )
            stages.append({"label": "PUNCH FX", "accent": (253, 186, 116, 235), "render": _r_pu})

        # 6. VFX / TRAIL & BREAK / HIT FX
        if vfx_ps:
            def _r_vfx(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                tile = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                cx, cy = pw // 2, ph // 2
                for idx_p, ps in enumerate(vfx_ps[:3]):
                    spn = ps["sprite"]
                    pa = anim_by_sprite.get(spn)
                    fxy = pa[0]["frames"][fi % len(pa[0]["frames"])] if pa else None
                    pi = grab(spn, fxy)
                    if pi is None or not _is_non_empty(pi, 4):
                        continue
                    psc = _scale_sprite(pi, 2, 72)
                    for k in range(3):
                        t = ((fi / max(1, tot)) + k / 3.0 + idx_p * 0.17) % 1.0
                        part = _tint_alpha(psc, 0.25 + 0.75 * math.sin(t * math.pi))
                        ang = idx_p * 1.4 + k * 2.1 + t * 2.4
                        rad = 14 + int(t * 26)
                        px = max(0, min(pw - part.width, cx + int(math.cos(ang) * rad) - part.width // 2))
                        py = max(0, min(ph - part.height, cy + int(math.sin(ang) * rad * 0.7) - part.height // 2))
                        tile.alpha_composite(part, (px, py))
                return tile, "VFX / TRAIL"
            stages.append({"label": "VFX / TRAIL", "accent": (196, 181, 253, 235), "render": _r_vfx})

        if break_ps:
            b_sp = break_ps[0]["sprite"]
            b_grav = break_ps[0].get("use_gravity", False)
            def _r_brk(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                tile = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                cx, cy = pw // 2, ph // 2
                t = (fi % tot) / max(1, tot - 1)
                pa = anim_by_sprite.get(b_sp)
                for k in range(6):
                    fxy = pa[0]["frames"][(fi + k) % len(pa[0]["frames"])] if pa else None
                    pi = grab(b_sp, fxy)
                    if pi is None or not _is_non_empty(pi, 4):
                        continue
                    psc = _tint_alpha(_scale_sprite(pi, 2, 56), max(0.0, 1.0 - max(0.0, (t - 0.6) / 0.4)))
                    ang = (k / 6.0) * math.tau + 0.3
                    dist = 8 + t * 44
                    px = cx + int(math.cos(ang) * dist) - psc.width // 2
                    py = cy + int(math.sin(ang) * dist + (t * t * 24 if b_grav else 0)) - psc.height // 2
                    if 0 <= px <= pw - psc.width and 0 <= py <= ph - psc.height:
                        tile.alpha_composite(psc, (px, py))
                return tile, "BREAK / HIT FX"
            stages.append({"label": "BREAK / HIT FX", "accent": (251, 113, 133, 235), "render": _r_brk})

    else:
        # ---------------- Non-XML Item (ANY of the other 16,200+ Growtopia items!) ----------------
        if is_wearable:
            def _r_wear_av(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                ph_t = fi / max(1, tot)
                im = _compose_on_avatar(
                    base_avatar, [], {}, lambda _s, _f=None: None, {}, set(), ph_t, "IDLE", pw, ph,
                    static_wearable=raw_cell or icon_img, clothing_type=clothing_type, bob_px=0, locked_canvas=(68, 56),
                )
                return im, "EQUIPPED (AVATAR)"
            stages.append({"label": "EQUIPPED (AVATAR)", "accent": (160, 225, 255, 235), "render": _r_wear_av})

        # Check multi-frame block / foreground / wearable frames on sheet
        anim_cells: list[Image.Image] = []
        if item.get("texture"):
            sh = get_sheet(str(item["texture"]))
            if sh is not None:
                cs = guess_cell_size(str(item["texture"]), sh.width, sh.height)
                tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
                span = 4 if int(item.get("action_type") or 0) == 21 else ({5: 2, 7: 3, 9: 4}.get(int(item.get("spread_type") or 0), 1))
                for dx in range(span):
                    if (tx + dx + 1) * cs <= sh.width:
                        c = _crop_rect(sh, tx + dx, ty, cs, cs)
                        if _is_non_empty(c, 4):
                            anim_cells.append(c)

        preview_src = anim_cells if len(anim_cells) > 1 else ([raw_cell] if raw_cell is not None else (anim_cells or ([icon_img] if icon_img is not None else [])))
        if preview_src and not weather_frames:
            def _r_tile(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                src = preview_src[(fi // 3) % len(preview_src)]
                s = max(1, min(3, (pw - 24) // max(1, src.width), (ph - 24) // max(1, src.height)))
                up = src.resize((src.width * s, src.height * s), Image.Resampling.NEAREST)
                out = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                out.alpha_composite(up, ((pw - up.width) // 2, (ph - up.height) // 2))
                return out, ("ANIMATED SPRITE" if len(preview_src) > 1 else "SPRITE PREVIEW")
            stages.append({"label": "SPRITE PREVIEW", "accent": (134, 239, 172, 235), "render": _r_tile})

        lit_cells = _switched_on_cells(item, get_sheet) if is_weather_machine(item) else []
        if lit_cells:
            def _r_lit(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                src = lit_cells[(fi // 4) % len(lit_cells)]
                s = max(1, min(4, (pw - 16) // src.width, (ph - 16) // src.height))
                up = src.resize((src.width * s, src.height * s), Image.Resampling.NEAREST)
                out = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                out.alpha_composite(up, ((pw - up.width) // 2, (ph - up.height) // 2))
                return out, "SWITCHED ON"
            stages.append({"label": "SWITCHED ON", "accent": (253, 224, 71, 235), "render": _r_lit})

        # Placed 3x3 world wall/block tiling preview for non-wearable blocks!
        if not is_weather_machine(item) and not is_wearable and raw_cell is not None and _is_non_empty(raw_cell, 4):
            def _r_world(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                src = preview_src[(fi // 3) % len(preview_src)] if preview_src else raw_cell
                tile_px = 36
                sq = src.resize((tile_px, tile_px), Image.Resampling.NEAREST)
                out = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                gx0 = (pw - tile_px * 3) // 2
                gy0 = (ph - tile_px * 3) // 2
                for r_i in range(3):
                    for c_i in range(3):
                        out.alpha_composite(sq, (gx0 + c_i * tile_px, gy0 + r_i * tile_px))
                return out, "WORLD TILED (3×3)"
            stages.append({"label": "WORLD TILED (3×3)", "accent": (125, 211, 252, 235), "render": _r_world})

    # Add visual SPLICE RECIPE panel whenever the item has a splice recipe!
    if recipe_ingredients and len(recipe_ingredients) == 2:
        (n0, im0), (n1, im1) = recipe_ingredients
        f_rec = _load_font(10, bold=True)
        def _r_recipe(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            out = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            d = ImageDraw.Draw(out)
            cy = ph // 2 - 10
            boxes = [(22, im0, n0), (pw - 70, im1, n1)]
            for bx, bim, bname in boxes:
                d.rounded_rectangle([bx, cy - 24, bx + 48, cy + 24], radius=6, fill=(22, 30, 46, 235), outline=(64, 82, 110, 200), width=1)
                if bim is not None:
                    sc = bim.resize((36, 36), Image.Resampling.NEAREST)
                    out.alpha_composite(sc, (bx + 6, cy - 18))
                short = bname if len(bname) <= 13 else bname[:12] + "…"
                sw, _ = _text_size(d, short, f_rec)
                d.text((bx + 24 - sw // 2, cy + 30), short, font=f_rec, fill=(210, 224, 240, 235))
            pw_plus, ph_plus = _text_size(d, "+", _load_font(18, bold=True))
            d.text((pw // 2 - pw_plus // 2, cy - ph_plus // 2), "+", font=_load_font(18, bold=True), fill=(134, 239, 172, 240))
            return out, "SPLICE RECIPE"
        stages.append({"label": "SPLICE RECIPE", "accent": (253, 186, 116, 235), "render": _r_recipe})

    stages = stages[:6]
    n_st = max(1, len(stages))
    cols = 3 if n_st >= 3 and n_st != 4 else (2 if n_st in (2, 4) else 1)
    rows = math.ceil(n_st / cols)

    # ---------------- Full Dossier Canvas Geometry ----------------
    panel_w = 216
    panel_h = 148
    label_h = 22
    cell_w = panel_w
    cell_h = panel_h + label_h
    gap = 10
    pad_x = 18

    board_w = max(690, pad_x * 2 + cols * cell_w + (cols - 1) * gap)
    if weather_frames:
        board_w = max(690, pad_x * 2 + (cell_w + gap if stages else 0) + WEATHER_WIDTH)

    f_title = _load_font(20, bold=True)
    f_pill = _load_font(10, bold=True)
    f_body = _load_font(11, bold=False)
    f_bold = _load_font(11, bold=True)
    f_lbl = _load_font(11, bold=True)
    f_wm_t = _load_font(13, bold=True)
    f_wm_i = _load_font(10, bold=False)

    # Wrap description + compute exact header height dynamically
    raw_info = str(item.get("info") or "").strip()
    import re
    clean_info = re.sub(r"`[0-9a-zA-Z!@#$^&`]", "", raw_info).strip()
    if clean_info == "No info.":
        clean_info = ""
    wrapped_desc = textwrap.wrap(clean_info, width=82) if clean_info else []
    if len(wrapped_desc) > 5:
        desc_lines = wrapped_desc[:4] + [wrapped_desc[4][:79].rstrip(" ,;:-") + "…"]
    else:
        desc_lines = wrapped_desc

    specs_parts = [
        f"ID #{item['id']}",
        f"Rarity {item.get('rarity', 0)}",
        str(item.get("clothing_name") or item.get("action_name") or "Item"),
        f"Max {item.get('max_amount', 200)}",
    ]
    bhits = int(item.get("break_hits") or 0)
    if bhits > 0:
        specs_parts.append(f"{max(1, round(bhits / 6))} Hits")
    gtime = int(item.get("grow_time") or 0)
    if gtime > 0:
        specs_parts.append(f"Grow {_fmt_grow(gtime)}")
    specs_line = "  ·  ".join(specs_parts)

    flags_list = (item.get("flag_names") or [])[:6]
    flags_line = ("Flags: " + ", ".join(flags_list)) if flags_list else ""

    def _clip(s: str, limit: int = 84) -> str:
        clean_s = re.sub(r"\*\*|`", "", s or "").strip()
        return clean_s if len(clean_s) <= limit else clean_s[: limit - 1] + "…"

    obtain_line = _clip(f"How to get: {obtain.get('summary', 'Unknown')}", 84)
    price_line = _clip(f"Price: {obtain.get('price', '—')}", 84)
    proj_line = _clip(f"Release: {release_status.get('projected', '—')}", 84)

    header_h = 158 + len(desc_lines) * 14 + (15 if flags_line else 0)
    fx_lines = [re.sub(r"\*\*|`", "", e) for e in (effects.get("effects") or [])[:3]]
    fx_strip_h = (22 + len(fx_lines) * 15) if fx_lines else 0
    footer_h = 44

    grid_h = WEATHER_HEIGHT + label_h if weather_frames else rows * cell_h + (rows - 1) * gap
    board_h = header_h + grid_h + (10 + fx_strip_h if fx_strip_h else 0) + 14 + footer_h

    # ---------------- Pre-render Static Chrome + Watermark ----------------
    base_bg = Image.new("RGBA", (board_w, board_h), (10, 14, 22, 255))
    base_bg.alpha_composite(_make_diagonal_stamp(board_w, board_h - footer_h, 15, 10, alpha=20), (0, 0))
    d = ImageDraw.Draw(base_bg)

    # Top Hero Card
    hero_x0, hero_y0, hero_x1, hero_y1 = pad_x, 12, board_w - pad_x, header_h - 10
    d.rounded_rectangle([hero_x0, hero_y0, hero_x1, hero_y1], radius=10, fill=(15, 22, 35, 232), outline=(48, 64, 90, 200), width=1)

    # Official Item Icon box on left
    ic_box = 88
    ic_x0, ic_y0 = hero_x0 + 14, hero_y0 + 16
    d.rounded_rectangle([ic_x0, ic_y0, ic_x0 + ic_box, ic_y0 + ic_box], radius=8, fill=(21, 30, 48, 240), outline=(66, 86, 118, 210), width=1)
    if icon_img is not None:
        vis = icon_img.getbbox()
        ic_crop = icon_img.crop(vis) if vis else icon_img
        sc_ic = max(1, min(3, (ic_box - 16) // max(1, ic_crop.width), (ic_box - 16) // max(1, ic_crop.height)))
        ic_up = ic_crop.resize((ic_crop.width * sc_ic, ic_crop.height * sc_ic), Image.Resampling.NEAREST)
        base_bg.alpha_composite(ic_up, (ic_x0 + (ic_box - ic_up.width) // 2, ic_y0 + (ic_box - ic_up.height) // 2))
    ib_lbl = "ITEM ICON"
    ibw, _ = _text_size(d, ib_lbl, f_pill)
    d.text((ic_x0 + (ic_box - ibw) // 2, ic_y0 + ic_box + 5), ib_lbl, font=f_pill, fill=(140, 162, 190, 210))

    # Right text column inside hero card
    tx0 = ic_x0 + ic_box + 16
    ty = hero_y0 + 14
    name_txt = str(item.get("name") or "Unknown Item")[:34]
    d.text((tx0, ty), name_txt, font=f_title, fill=(244, 248, 252, 248))

    # Pixel-centered pills next to title (Tier / Release Status)
    ntw, _ = _text_size(d, name_txt, f_title)
    px_pill = tx0 + ntw + 12
    st_code = str(release_status.get("code") or "RELEASED")
    st_bg = (240, 245, 252, 238) if st_code in ("LEAK_ONLY", "PROJECTED") else (42, 56, 78, 235)
    st_fg = (10, 14, 22, 255) if st_code in ("LEAK_ONLY", "PROJECTED") else (215, 230, 246, 240)
    st_short = "PROJECTED" if st_code == "PROJECTED" else ("LEAK ONLY" if st_code == "LEAK_ONLY" else "LIVE")
    if px_pill + 90 < hero_x1:
        w1 = _draw_pill(d, px_pill, ty + 3, st_short, f_pill, st_bg, st_fg)
        px_pill += w1 + 6
    if str(item.get("tier") or "") == "6" and px_pill + 80 < hero_x1:
        _draw_pill(d, px_pill, ty + 3, "IMMORTAL", f_pill, (240, 245, 252, 242), (10, 14, 22, 255))

    ty += 28
    d.text((tx0, ty), specs_line[:92], font=f_bold, fill=(160, 215, 250, 235))
    ty += 17

    for dl in desc_lines:
        d.text((tx0, ty), dl, font=f_body, fill=(205, 218, 234, 225))
        ty += 14
    if desc_lines:
        ty += 4

    d.text((tx0, ty), obtain_line[:90], font=f_body, fill=(224, 234, 246, 235))
    ty += 15
    d.text((tx0, ty), price_line[:90], font=f_body, fill=(253, 210, 140, 235))
    ty += 15
    d.text((tx0, ty), proj_line[:90], font=f_body, fill=(155, 180, 210, 225))
    ty += 15
    if flags_line:
        d.text((tx0, ty), flags_line[:92], font=f_body, fill=(135, 155, 182, 210))

    # Draw Showcase Panel Boxes
    panel_rects: list[tuple[int, int, int, int]] = []
    if weather_frames:
        side_h = (grid_h - (len(stages) - 1) * gap) // max(1, len(stages))
        side_x = (board_w - WEATHER_WIDTH - (gap + cell_w if stages else 0)) // 2
        panel_rects = [(side_x, header_h + i * (side_h + gap), cell_w, side_h - label_h) for i in range(len(stages))]
        panel_rects.append((side_x + (cell_w + gap if stages else 0), header_h, WEATHER_WIDTH, WEATHER_HEIGHT))

        def _r_weather(fi: int, tot: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            return weather_frames[fi].convert("RGBA"), "WEATHER IN WORLD"
        stages.append({"label": "WEATHER IN WORLD", "accent": (125, 211, 252, 235), "render": _r_weather})
    else:
        for idx in range(len(stages)):
            r, c = divmod(idx, cols)
            items_in_row = min(cols, len(stages) - r * cols)
            row_w = items_in_row * cell_w + (items_in_row - 1) * gap
            row_x0 = (board_w - row_w) // 2
            panel_rects.append((row_x0 + c * (cell_w + gap), header_h + r * (cell_h + gap), panel_w, panel_h))
    for px, py, w, h in panel_rects:
        d.rounded_rectangle([px, py, px + w, py + h + label_h], radius=8, fill=(16, 22, 34, 225), outline=(46, 60, 82, 195), width=1)
        d.line([(px + 8, py + h), (px + w - 8, py + h)], fill=(46, 58, 78, 130), width=1)

    # Optional Special Effects Strip below Grid
    if fx_strip_h:
        fxy0 = header_h + grid_h + 10
        d.rounded_rectangle([pad_x, fxy0, board_w - pad_x, fxy0 + fx_strip_h], radius=8, fill=(15, 21, 33, 225), outline=(46, 60, 82, 180), width=1)
        ly_fx = fxy0 + 8
        for fl in fx_lines:
            d.text((pad_x + 12, ly_fx), f"• {fl[:96]}", font=f_body, fill=(192, 212, 234, 228))
            ly_fx += 15

    # Branded Watermark Footer
    fy = board_h - footer_h
    d.rectangle([0, fy, board_w, board_h], fill=(8, 11, 18, 240))
    d.line([(14, fy), (board_w - 14, fy)], fill=(255, 255, 255, 36), width=1)
    wtw, wth = _text_size(d, WATERMARK_TITLE, f_wm_t)
    wiw, _ = _text_size(d, WATERMARK_INVITE, f_wm_i)
    d.text(((board_w - wtw) // 2, fy + 6), WATERMARK_TITLE, font=f_wm_t, fill=(242, 246, 252, 215))
    d.text(((board_w - wiw) // 2, fy + 10 + wth), WATERMARK_INVITE, font=f_wm_i, fill=(180, 205, 225, 185))

    # ---------------- Render Synchronized Animated GIF Frames ----------------
    gif_frames: list[Image.Image] = []
    for f_idx in range(num_frames):
        frame = base_bg.copy()
        df = ImageDraw.Draw(frame)
        for s_idx, st in enumerate(stages):
            px, py, w, h = panel_rects[s_idx]
            img_frame, sub_label = st["render"](f_idx, num_frames, w, h)
            frame.alpha_composite(img_frame, (px, py))
            lbl = sub_label or st["label"]
            bb = df.textbbox((0, 0), lbl, font=f_lbl)
            lw, lh = bb[2] - bb[0], bb[3] - bb[1]
            accent = st.get("accent", (195, 210, 228, 228))
            df.text((px + (w - lw) // 2 - bb[0], py + h + (label_h - lh) // 2 - bb[1]), lbl, font=f_lbl, fill=accent)
        rgb = frame.convert("RGB")
        gif_frames.append(rgb if weather_frames else rgb.convert("P", palette=Image.Palette.ADAPTIVE, colors=255))

    if weather_frames:
        return encode_shared_palette_gif(gif_frames, frame_ms), num_frames

    buf = io.BytesIO()
    gif_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=[frame_ms] * num_frames,
        loop=0,
        optimize=False,
    )
    return buf.getvalue(), num_frames
