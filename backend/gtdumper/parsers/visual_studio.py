"""Growtopia Visual Studio: Avatar Try-On GIF Builder (/wear), Leak Showcase Cards (/showcase) & 24h Player Graph."""

from __future__ import annotations

import io
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .item_animator import (
    LAYER_ORDER,
    layer_placement,
    _crop_rect,
    _is_non_empty,
    _tint_alpha,
    parse_item_renderer_full,
    place_sprite,
    select_active_layers,
)
from .rttex import crop_sprite_cell, guess_cell_size
from .watermark import (
    WATERMARK_INVITE,
    WATERMARK_TITLE,
    _load_font,
    _make_diagonal_stamp,
    _text_size,
)

# Growtopia clothing_type -> (layer_order, default_offset_xy, label) relative to 32x32 avatar center (0, 0).
# Measured directly against Growtopia's player_head (2,0), player_eyes (0,0), player_arm (8x16),
# player_feet (0,0)+(0,1), player_shirt, player_pants, player_hair, player_hairhair & player_handitem sheets.
# Base avatar z-layers: Back Arm=42, Bare Feet=46, Head+Torso+Eyes=48, Front Arm=68.
CLOTHING_SLOT_LAYOUT: dict[int, tuple[int, tuple[int, int], str]] = {
    6: (20, (0, 0), "Back / Wings"),       # Wings / Cape behind body & back arm
    3: (49, (0, -1), "Feet / Shoes"),      # Paired left+right shoes aligned directly over ankles/feet
    2: (50, (0, 0), "Pants"),              # Pants aligned over legs/waist (y=24..30)
    1: (52, (0, 0), "Shirt"),              # Shirt aligned over torso (y=15..24, behind front arm)
    8: (55, (0, 0), "Neck / Aura"),        # Chest / Neck accessory (y=16..32)
    4: (58, (0, 0), "Face"),               # Face / Shades / Mask aligned over eyes (y=3..8)
    7: (60, (0, -14), "Hair"),             # Hair hugging the Growtopian head (y=0..15)
    0: (64, (0, -14), "Hat"),              # Hat resting on forehead / crown
    5: (72, (-6, 16), "Hand"),             # Hand item grip gap (15,8) centered over front fist (9,25)
}

DEFAULT_SKIN_RGB: tuple[int, int, int] = (218, 174, 144)


def _tint_skin(img: Image.Image, rgb: tuple[int, int, int] = DEFAULT_SKIN_RGB) -> Image.Image:
    """Multiply grayscale Growtopia base avatar sprites with default skin tone."""
    arr = np.array(img).astype(np.float32)
    arr[:, :, 0] = arr[:, :, 0] * (rgb[0] / 255.0)
    arr[:, :, 1] = arr[:, :, 1] * (rgb[1] / 255.0)
    arr[:, :, 2] = arr[:, :, 2] * (rgb[2] / 255.0)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _shade_player_eyes(eyes_cell: Image.Image, skin: tuple[int, int, int] = DEFAULT_SKIN_RGB) -> Image.Image:
    """Apply authentic Growtopia eyelid, sclera-rim & dark mouth shading to player_eyes (0,0)."""
    arr = np.array(eyes_cell).copy()
    mask_gray = (arr[:, :, 3] > 20) & (arr[:, :, 0] == 230) & (arr[:, :, 1] == 230) & (arr[:, :, 2] == 230)
    h, w = mask_gray.shape
    ys = np.arange(h)[:, None]
    # Top eyelids (y <= 4) -> shaded skin tone
    lid_m = mask_gray & (ys <= 4)
    arr[lid_m, 0] = int(skin[0] * 0.82)
    arr[lid_m, 1] = int(skin[1] * 0.82)
    arr[lid_m, 2] = int(skin[2] * 0.82)
    # Eye rim shadow (5 <= y <= 10) -> soft recessed skin shadow
    rim_m = mask_gray & (ys >= 5) & (ys <= 10)
    arr[rim_m, 0] = int(skin[0] * 0.68)
    arr[rim_m, 1] = int(skin[1] * 0.68)
    arr[rim_m, 2] = int(skin[2] * 0.68)
    # Mouth / smile (y >= 11) -> dark skin outline
    mouth_m = mask_gray & (ys >= 11)
    arr[mouth_m, 0] = int(skin[0] * 0.38)
    arr[mouth_m, 1] = int(skin[1] * 0.38)
    arr[mouth_m, 2] = int(skin[2] * 0.38)
    return Image.fromarray(arr, mode="RGBA")


def _extract_static_wearable(
    item: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
) -> Image.Image | None:
    """Extract a wearable's sprite cell, auto-pairing Left+Right foot cells on player_feet sheets."""
    tex = str(item.get("texture") or "")
    if not tex:
        return None
    sh = load_sheet(tex)
    if sh is None:
        return None
    cs = guess_cell_size(tex, sh.width, sh.height)
    tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    cell = _crop_rect(sh, tx, ty, cs, cs)
    if int(item.get("clothing_type") or 0) == 3 and cs == 32:
        bb = cell.getbbox()
        if bb and bb[1] >= 20:
            # Right-foot-only cell (x0 >= 15) pairs with left foot one row above (ty - 1)
            if bb[0] >= 15 and ty > 0:
                pair = _crop_rect(sh, tx, ty - 1, cs, cs)
                pbb = pair.getbbox()
                if pbb and pbb[1] >= 20 and pbb[2] <= 21:
                    merged = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
                    merged.alpha_composite(pair, (0, 0))
                    merged.alpha_composite(cell, (0, 0))
                    return merged
            # Left-foot-only cell (x1 <= 21) pairs with right foot one row below (ty + 1)
            elif bb[2] <= 21 and (ty + 1) * cs < sh.height:
                pair = _crop_rect(sh, tx, ty + 1, cs, cs)
                pbb = pair.getbbox()
                if pbb and pbb[1] >= 20 and pbb[0] >= 15:
                    merged = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
                    merged.alpha_composite(cell, (0, 0))
                    merged.alpha_composite(pair, (0, 0))
                    return merged
    return cell


ARM_SPRITE_SHOULDER = (3, 1)


def _turn_arm(arm: Image.Image, dx: int, dy: int, angle: float) -> tuple[Image.Image, int, int]:
    """Swing an arm sprite clockwise around its shoulder."""
    if not angle:
        return arm, dx, dy
    reach = max(arm.size)
    around_shoulder = Image.new("RGBA", (2 * reach + 1, 2 * reach + 1), (0, 0, 0, 0))
    around_shoulder.paste(arm, (reach - ARM_SPRITE_SHOULDER[0], reach - ARM_SPRITE_SHOULDER[1]))
    turned = around_shoulder.rotate(-angle, resample=Image.Resampling.NEAREST)
    return turned, dx + ARM_SPRITE_SHOULDER[0] - reach, dy + ARM_SPRITE_SHOULDER[1] - reach


def _build_avatar_layers(
    load_sheet: Callable[[str], Image.Image | None],
    has_shirt: bool = False,
    has_shoes: bool = False,
    skin: tuple[int, int, int] = DEFAULT_SKIN_RGB,
    arm_pose: dict[str, Any] | None = None,
) -> list[tuple[int, Image.Image, int, int]]:
    """Build pixel-accurate layered Growtopia character parts as `(z_order, img, dx_rel, dy_rel)`
    relative to the 32x32 avatar top-left so Shirts/Pants/Shoes/Wings/Hand items interleave accurately!"""
    arm_pose = arm_pose or {}
    head_sh = load_sheet("game/player_head.rttex")
    eyes_sh = load_sheet("game/player_eyes.rttex")
    arm_sh = load_sheet("game/player_arm.rttex")
    feet_sh = load_sheet("game/player_feet.rttex")

    if head_sh is not None:
        layers: list[tuple[int, Image.Image, int, int]] = []
        # 1. Back arm (right side behind torso, slightly darkened for depth)
        if arm_sh is not None:
            arm_raw = arm_sh.crop((0, 0, min(8, arm_sh.width), min(12, arm_sh.height)))
            back_rgb = (int(skin[0] * 0.92), int(skin[1] * 0.92), int(skin[2] * 0.92))
            back_arm = _turn_arm(_tint_skin(arm_raw, back_rgb), 21, 17, arm_pose.get("arm1Angle", 0.0))
            layers.append((72 if arm_pose.get("back_arm_covers_item") else 42, *back_arm))

        # 2. Bare left + right feet at y=-1 so ankles (y=28) join legs (y=27) seamlessly
        if not has_shoes and feet_sh is not None:
            feet_layer = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
            feet_layer.alpha_composite(_tint_skin(_crop_rect(feet_sh, 0, 0, 32, 32), skin), (0, 0))
            if feet_sh.height >= 64:
                feet_layer.alpha_composite(_tint_skin(_crop_rect(feet_sh, 0, 1, 32, 32), skin), (0, 0))
            layers.append((46, feet_layer, 0, -1))

        # 3. Head + Torso + Bare Legs: col 2 = overalls+bare legs, col 3 = bare chest+bare legs (for shirts)
        col = 3 if (has_shirt and head_sh.width >= 128) else (2 if head_sh.width >= 96 else 0)
        body = _tint_skin(_crop_rect(head_sh, col, 0, 32, 32), skin)
        if eyes_sh is not None:
            body.alpha_composite(_shade_player_eyes(_crop_rect(eyes_sh, 0, 0, 32, 32), skin), (0, 0))
        layers.append((48, body, 0, 0))

        # 4. Front arm (left side IN FRONT of shirts/pants, directly behind held hand items!)
        if arm_sh is not None:
            arm_raw = arm_sh.crop((0, 0, min(8, arm_sh.width), min(12, arm_sh.height)))
            front_arm = _turn_arm(_tint_skin(arm_raw, skin), 6, 17, arm_pose.get("arm2Angle", 0.0))
            layers.append((71 if arm_pose.get("front_arm_covers_item") else 68, *front_arm))
        return layers

    # Clean procedural Growtopia-proportioned fallback silhouette if base sheets aren't extracted yet
    canvas = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    skin_rgba = (*skin, 255)
    outline = (62, 46, 36, 255)
    d.rectangle([5, 0, 26, 15], fill=skin_rgba, outline=outline, width=1)
    d.rectangle([13, 5, 17, 7], fill=(255, 255, 255, 255))
    d.rectangle([16, 5, 17, 6], fill=(20, 24, 30, 255))
    d.rectangle([21, 5, 25, 7], fill=(255, 255, 255, 255))
    d.rectangle([24, 5, 25, 6], fill=(20, 24, 30, 255))
    d.rectangle([8, 16, 23, 25], fill=(186, 148, 122, 255), outline=outline, width=1)
    d.rectangle([8, 25, 13, 30], fill=skin_rgba, outline=outline, width=1)
    d.rectangle([20, 25, 24, 30], fill=skin_rgba, outline=outline, width=1)
    return [(48, canvas, 0, 0)]


def _build_base_avatar(load_sheet: Callable[[str], Image.Image | None]) -> Image.Image:
    """Build a flattened crisp 32x32 classic Growtopia character silhouette."""
    canvas = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for _, part, dx, dy in sorted(_build_avatar_layers(load_sheet), key=lambda x: x[0]):
        sx0, sy0 = max(0, -dx), max(0, -dy)
        sx1, sy1 = min(part.width, 32 - dx), min(part.height, 32 - dy)
        if sx1 > sx0 and sy1 > sy0:
            canvas.alpha_composite(part.crop((sx0, sy0, sx1, sy1)), (max(0, dx), max(0, dy)))
    return canvas


def render_avatar_tryon_gif(
    items: list[dict[str, Any]],
    load_sheet: Callable[[str], Image.Image | None],
    find_renderer_xml: Callable[[str], Path | None],
    scale: int = 4,
    num_frames: int = 12,
) -> tuple[bytes, int]:
    """Compose a Growtopia character wearing ANY combo of items (XML animated or static) into a watermarked GIF."""
    sheet_cache: dict[str, Image.Image | None] = {}

    def get_sheet(ref: str) -> Image.Image | None:
        clean = ref.strip().replace("\\", "/").lstrip("/")
        key = clean.lower()
        if key not in sheet_cache:
            sheet_cache[key] = load_sheet(clean)
        return sheet_cache[key]

    # Pre-parse XML renderers & static sprites for every equipped item
    equipped_entries: list[dict[str, Any]] = []
    for it in items[:8]:
        rfile = it.get("renderer_file") or ""
        rpath = find_renderer_xml(rfile) if rfile else None
        rdata: dict[str, Any] | None = None
        if rpath:
            try:
                rdata = parse_item_renderer_full(rpath)
            except Exception:
                rdata = None

        static_img = _extract_static_wearable(it, get_sheet)

        ct = int(it.get("clothing_type") or 0)
        slot_order, slot_off, slot_name = CLOTHING_SLOT_LAYOUT.get(ct, (65, (0, 0), "Cosmetic"))
        equipped_entries.append({
            "item": it,
            "rdata": rdata,
            "static": static_img,
            "slot_order": slot_order,
            "slot_offset": slot_off,
            "slot_name": slot_name,
        })

    has_shirt = any(int(e["item"].get("clothing_type") or 0) == 1 for e in equipped_entries)
    has_shoes = any(int(e["item"].get("clothing_type") or 0) == 3 and not e["rdata"] for e in equipped_entries)
    hand_renderer = next((e["rdata"] for e in equipped_entries if e["rdata"] and e["slot_name"] == "Hand"), None)
    avatar_layers = _build_avatar_layers(
        get_sheet,
        has_shirt=has_shirt,
        has_shoes=has_shoes,
        arm_pose=hand_renderer["arm_poses"]["IDLE"] if hand_renderer else None,
    )

    # Native virtual stage: 160x120 around avatar origin (72, 72) so large wings + companion pets fit effortlessly!
    nat_w, nat_h = 160, 120
    origin_x, origin_y = 66, 70
    stage_scale = max(2, min(3, scale - 1))
    view_w, view_h = nat_w * stage_scale, nat_h * stage_scale

    # Layout card chrome
    header_h = 34
    roster_lines = [f"• {e['item']['name']}" for e in equipped_entries[:6]]
    roster_h = 16 + len(roster_lines) * 15
    footer_h = 44
    board_w = max(360, view_w + 28)
    board_h = header_h + view_h + 10 + roster_h + footer_h

    f_hdr = _load_font(14, bold=True)
    f_item = _load_font(11, bold=False)
    f_wm_t = _load_font(13, bold=True)
    f_wm_i = _load_font(10, bold=False)

    base_bg = Image.new("RGBA", (board_w, board_h), (11, 15, 23, 255))
    base_bg.alpha_composite(_make_diagonal_stamp(board_w, board_h - footer_h, 14, 9, alpha=20), (0, 0))
    dbg = ImageDraw.Draw(base_bg)

    hdr_text = f"AVATAR TRY-ON ({len(equipped_entries)} ITEM{'S' if len(equipped_entries) != 1 else ''})"
    htw, hth = _text_size(dbg, hdr_text, f_hdr)
    dbg.text(((board_w - htw) // 2, (header_h - hth) // 2 + 1), hdr_text, font=f_hdr, fill=(238, 244, 250, 235))

    vx = (board_w - view_w) // 2
    vy = header_h
    dbg.rounded_rectangle(
        [vx - 4, vy - 4, vx + view_w + 4, vy + view_h + 4],
        radius=8,
        fill=(16, 22, 34, 225),
        outline=(48, 62, 84, 195),
        width=1,
    )
    # Subtle ground horizon touching exact soles of avatar feet (origin_y - 16 + 31 = origin_y + 15)
    ground_y = vy + int((origin_y + 15) * stage_scale)
    dbg.line([(vx + 10, ground_y), (vx + view_w - 10, ground_y)], fill=(70, 90, 120, 95), width=2)

    # Equipped item list below stage
    ry = vy + view_h + 12
    for line in roster_lines:
        dbg.text((vx + 4, ry), line[:54], font=f_item, fill=(195, 212, 232, 225))
        ry += 15

    # Footer watermark bar
    fy = board_h - footer_h
    dbg.rectangle([0, fy, board_w, board_h], fill=(8, 11, 18, 238))
    dbg.line([(12, fy), (board_w - 12, fy)], fill=(255, 255, 255, 34), width=1)
    wtw, wth = _text_size(dbg, WATERMARK_TITLE, f_wm_t)
    wiw, _ = _text_size(dbg, WATERMARK_INVITE, f_wm_i)
    dbg.text(((board_w - wtw) // 2, fy + 6), WATERMARK_TITLE, font=f_wm_t, fill=(240, 245, 250, 205))
    dbg.text(((board_w - wiw) // 2, fy + 10 + wth), WATERMARK_INVITE, font=f_wm_i, fill=(180, 205, 225, 180))

    gif_frames: list[Image.Image] = []
    for f_idx in range(num_frames):
        phase = f_idx / max(1, num_frames)
        bob_y = 0

        # Collect all drawables: (z_order, img, dest_x, dest_y) in native pixels
        drawables: list[tuple[int, Image.Image, int, int]] = []
        # Layered pixel-accurate Growtopia avatar (back arm, bare feet, head+torso+eyes, front arm!)
        for av_z, av_im, av_dx, av_dy in avatar_layers:
            drawables.append((av_z, av_im, origin_x - 16 + av_dx, origin_y - 16 + av_dy + bob_y))

        pet_slot_idx = 0
        for ent in equipped_entries:
            rdata = ent["rdata"]
            if rdata and rdata.get("render_layers"):
                sprites = rdata["sprites"]
                pulse_set = set(rdata.get("pulse_sprites") or [])
                # Build idle animation override per sprite
                ov: dict[str, tuple[int, int]] = {}
                for a in rdata.get("animations") or []:
                    low = (a["name"] + a["play_on_state"]).lower()
                    if any(k in low for k in ("idle", "equip", "blink", "punch.no")) or a["sprite"] not in ov:
                        if a["frames"]:
                            ov[a["sprite"]] = a["frames"][f_idx % len(a["frames"])]

                active_layers = select_active_layers(rdata["render_layers"], "IDLE")

                # Deduplicate pet vs chest copies of same sprite
                seen_sp: set[str] = set()
                for ly in active_layers:
                    spn = ly["sprite"]
                    sp = sprites.get(spn)
                    if not sp:
                        continue
                    fref = sp.get("file") or ""
                    if not fref:
                        sp_img = ent["static"]
                    else:
                        sh = get_sheet(fref)
                        if sh is None:
                            continue
                        fx, fy_ = ov.get(spn, sp["frame"])
                        sp_img = _crop_rect(sh, fx, fy_, sp["tw"], sp["th"])
                    if sp_img is None or not _is_non_empty(sp_img, 4):
                        continue
                    if ly["flip_x"]:
                        sp_img = sp_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                    if ly["flip_y"]:
                        sp_img = sp_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                    sx, sy = ly.get("scale", (1.0, 1.0))
                    if abs(sx - 1.0) > 0.05 or abs(sy - 1.0) > 0.05:
                        sp_img = sp_img.resize(
                            (max(4, int(sp_img.width * sx)), max(4, int(sp_img.height * sy))),
                            Image.Resampling.NEAREST,
                        )
                    if spn in pulse_set:
                        sp_img = _tint_alpha(sp_img, 0.45 + 0.55 * (0.5 + 0.5 * math.sin(phase * math.tau)))

                    ox, oy, angle = layer_placement(ly, "IDLE")
                    align = ly.get("alignment") or "CENTER"
                    if ly["rule"] == "RenderPet":
                        if spn in seen_sp:
                            continue
                        seen_sp.add(spn)
                        pet_bob = int(round(math.sin((phase + 0.25) * math.tau) * 3))
                        ox = 54 + pet_slot_idx * 24
                        oy = -18 + pet_bob
                        pet_slot_idx += 1
                    else:
                        oy += bob_y
                        if ly["rule"] == "RenderShoes":
                            oy += 10
                        elif ly["rule"] == "RenderBackpack":
                            oy += 12
                        elif ly["rule"] == "RenderHat" and sp_img.height >= 28:
                            oy += 6

                    sp_img, x0, y0 = place_sprite(sp_img, ox, oy, align, angle)
                    drawables.append((LAYER_ORDER.get(ly["rule"], ent["slot_order"]), sp_img, origin_x + x0, origin_y + y0))
            elif ent["static"] is not None and _is_non_empty(ent["static"], 4):
                im = ent["static"]
                ox, oy = ent["slot_offset"]
                drawables.append((
                    ent["slot_order"],
                    im,
                    origin_x + ox - im.width // 2,
                    origin_y + oy - im.height // 2 + bob_y,
                ))

        drawables.sort(key=lambda x: x[0])
        stage = Image.new("RGBA", (nat_w, nat_h), (0, 0, 0, 0))
        for _, im, dx, dy in drawables:
            # Safe paste allowing partial clipping at edges
            if dx + im.width <= 0 or dy + im.height <= 0 or dx >= nat_w or dy >= nat_h:
                continue
            sx0 = max(0, -dx)
            sy0 = max(0, -dy)
            sx1 = min(im.width, nat_w - dx)
            sy1 = min(im.height, nat_h - dy)
            cropped = im.crop((sx0, sy0, sx1, sy1))
            stage.alpha_composite(cropped, (max(0, dx), max(0, dy)))

        stage_up = stage.resize((view_w, view_h), Image.Resampling.NEAREST)
        frame = base_bg.copy()
        frame.alpha_composite(stage_up, (vx, vy))
        gif_frames.append(frame.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255))

    buf = io.BytesIO()
    gif_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=[130] * num_frames,
        loop=0,
        optimize=False,
    )
    return buf.getvalue(), num_frames


def render_showcase_card_png(
    title: str,
    subtitle: str,
    cards: list[dict[str, Any]],
    stats: list[tuple[str, str]] | None = None,
) -> bytes:
    """Render a branded watermarked Growtopia Uncovered showcase infographic grid PNG (up to 12 items/leaks).

    Each card dict expects: `{"label": str, "sub": str, "badge": str, "image": PIL.Image.Image | None}`.
    `stats` are `(number, caption)` pairs drawn in one row under the title.
    """
    items = cards[:12]
    stats_h = 54 if stats else 0
    n = max(1, len(items))
    cols = 4 if n >= 7 else (3 if n >= 3 else n)
    rows = math.ceil(n / cols)

    card_w, card_h = 172, 168
    gap = 12
    pad_x = 18
    header_h = 62 + stats_h
    footer_h = 46

    board_w = max(560 if stats else 440, pad_x * 2 + cols * card_w + (cols - 1) * gap)
    board_h = header_h + rows * card_h + (rows - 1) * gap + 18 + footer_h

    canvas = Image.new("RGBA", (board_w, board_h), (10, 14, 22, 255))
    canvas.alpha_composite(_make_diagonal_stamp(board_w, board_h - footer_h, 16, 10, alpha=22), (0, 0))
    d = ImageDraw.Draw(canvas)

    f_title = _load_font(18, bold=True)
    f_sub = _load_font(11, bold=False)
    f_lbl = _load_font(11, bold=True)
    f_meta = _load_font(10, bold=False)
    f_badge = _load_font(9, bold=True)
    f_wm_t = _load_font(13, bold=True)
    f_wm_i = _load_font(10, bold=False)

    # Header
    tw, _ = _text_size(d, title[:52], f_title)
    d.text(((board_w - tw) // 2, 10), title[:52], font=f_title, fill=(244, 248, 252, 245))
    if subtitle:
        sw, _ = _text_size(d, subtitle[:74], f_sub)
        d.text(((board_w - sw) // 2, 37), subtitle[:74], font=f_sub, fill=(148, 168, 194, 220))
    for idx, (number, caption) in enumerate(stats or []):
        slot_w = (board_w - 2 * pad_x) / len(stats or [])
        center = pad_x + slot_w * (idx + 0.5)
        nw, _ = _text_size(d, number, f_title)
        cw, _ = _text_size(d, caption, f_meta)
        d.text((center - nw / 2, 58), number, font=f_title, fill=(244, 248, 252, 245))
        d.text((center - cw / 2, 84), caption, font=f_meta, fill=(148, 168, 194, 220))

    # Cards grid
    for idx, c in enumerate(items):
        r, col = divmod(idx, cols)
        row_items = min(cols, n - r * cols)
        row_w = row_items * card_w + (row_items - 1) * gap
        x0 = (board_w - row_w) // 2 + col * (card_w + gap)
        y0 = header_h + r * (card_h + gap)

        d.rounded_rectangle(
            [x0, y0, x0 + card_w, y0 + card_h],
            radius=8,
            fill=(16, 22, 34, 228),
            outline=(50, 66, 90, 200),
            width=1,
        )

        # Badge pill in top-right (pixel-exact vertical & horizontal centering using actual glyph bbox!)
        badge = str(c.get("badge") or "")[:14]
        if badge:
            bb = d.textbbox((0, 0), badge, font=f_badge)
            bw, bh = bb[2] - bb[0], bb[3] - bb[1]
            pad_x_p, pad_y_p = 6, 4
            pill_w, pill_h = bw + pad_x_p * 2, bh + pad_y_p * 2
            bx0 = x0 + card_w - pill_w - 8
            by0 = y0 + 7
            pill_col = (240, 245, 252, 235) if any(k in badge.upper() for k in ("LEAK", "IMMORTAL", "P0", "STORE")) else (40, 52, 72, 225)
            txt_col = (12, 16, 24, 255) if pill_col[0] > 200 else (210, 224, 240, 235)
            d.rounded_rectangle([bx0, by0, bx0 + pill_w, by0 + pill_h], radius=4, fill=pill_col)
            d.text((bx0 + pad_x_p - bb[0], by0 + pad_y_p - bb[1]), badge, font=f_badge, fill=txt_col)

        # Sprite image centered inside top 116px
        im: Image.Image | None = c.get("image")
        if im is not None:
            box_w, box_h = card_w - 20, 102
            vis = im.getbbox()
            if vis:
                im = im.crop(vis)
            scale_f = min(box_w / max(1, im.width), box_h / max(1, im.height))
            if scale_f >= 1.0:
                int_s = max(1, min(4, int(scale_f)))
                nw, nh = im.width * int_s, im.height * int_s
            else:
                nw, nh = max(8, int(im.width * scale_f)), max(8, int(im.height * scale_f))
            scaled = im.resize((nw, nh), Image.Resampling.NEAREST)
            canvas.alpha_composite(scaled, (x0 + (card_w - nw) // 2, y0 + 22 + (box_h - nh) // 2))

        # Divider + text footer inside card
        d.line([(x0 + 8, y0 + 128), (x0 + card_w - 8, y0 + 128)], fill=(46, 58, 78, 130), width=1)
        raw_lbl = str(c.get("label") or "")
        lbl = raw_lbl if len(raw_lbl) <= 24 else raw_lbl[:23] + "…"
        sub = str(c.get("sub") or "")[:26]
        lw, _ = _text_size(d, lbl, f_lbl)
        d.text((x0 + (card_w - lw) // 2, y0 + 133), lbl, font=f_lbl, fill=(235, 242, 250, 240))
        if sub:
            sw2, _ = _text_size(d, sub, f_meta)
            d.text((x0 + (card_w - sw2) // 2, y0 + 149), sub, font=f_meta, fill=(145, 165, 190, 210))

    # Branded footer
    fy = board_h - footer_h
    d.rectangle([0, fy, board_w, board_h], fill=(8, 11, 18, 240))
    d.line([(14, fy), (board_w - 14, fy)], fill=(255, 255, 255, 38), width=1)
    wtw, wth = _text_size(d, WATERMARK_TITLE, f_wm_t)
    wiw, _ = _text_size(d, WATERMARK_INVITE, f_wm_i)
    d.text(((board_w - wtw) // 2, fy + 6), WATERMARK_TITLE, font=f_wm_t, fill=(242, 246, 252, 215))
    d.text(((board_w - wiw) // 2, fy + 10 + wth), WATERMARK_INVITE, font=f_wm_i, fill=(180, 205, 225, 185))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def render_player_chart_png(
    history: list[dict[str, Any]],
    hours: float = 24,
    now: float | None = None,
) -> bytes:
    """Player chart PNG whose x axis spans exactly the last `hours`; gaps in the data stay gaps."""
    end_ts = now or time.time()
    start_ts = end_ts - hours * 3600
    gap_s = max(900.0, hours * 3600 / 48)
    w, h = 680, 250
    footer_h = 36
    img = Image.new("RGBA", (w, h), (10, 14, 22, 255))
    d = ImageDraw.Draw(img)

    f_hdr = _load_font(14, bold=True)
    f_sub = _load_font(11, bold=False)
    f_ax = _load_font(10, bold=False)
    f_wm = _load_font(10, bold=True)

    # Sort chronologically oldest -> newest, keep valid player counts
    pts = [r for r in reversed(history) if int(r.get("online_users") or 0) > 0 and float(r["created_at"]) >= start_ts]
    if not pts:
        d.text((24, 90), "Waiting for online player telemetry samples...", font=f_hdr, fill=(180, 195, 215, 220))
    else:
        vals = [int(r["online_users"]) for r in pts]
        curr = vals[-1]
        lo, hi = min(vals), max(vals)
        span = max(100, hi - lo)
        y_min = max(0, lo - int(span * 0.15))
        y_max = hi + int(span * 0.15)

        d.text((18, 12), f"GROWTOPIA LIVE PLAYERS: {curr:,}", font=f_hdr, fill=(242, 246, 252, 245))
        stats_txt = f"Last {hours:g}h   Peak: {hi:,}   Low: {lo:,}"
        sw, _ = _text_size(d, stats_txt, f_sub)
        d.text((w - sw - 18, 14), stats_txt, font=f_sub, fill=(155, 175, 200, 220))

        # Plot box
        px0, py0, px1, py1 = 68, 42, w - 20, h - footer_h - 24
        d.rounded_rectangle([px0, py0, px1, py1], radius=4, fill=(15, 21, 32, 255), outline=(42, 54, 74, 200), width=1)

        # Horizontal gridlines & Y-axis labels
        for i in range(4):
            frac = i / 3.0
            gy = int(py1 - frac * (py1 - py0))
            gval = int(y_min + frac * (y_max - y_min))
            d.line([(px0 + 1, gy), (px1 - 1, gy)], fill=(38, 48, 66, 150), width=1)
            lbl = f"{gval // 1000}k" if gval >= 1000 else str(gval)
            lw, lh = _text_size(d, lbl, f_ax)
            d.text((px0 - lw - 8, gy - lh // 2), lbl, font=f_ax, fill=(140, 160, 185, 210))

        # Plot coordinates
        coords: list[tuple[int, int]] = []
        for r, v in zip(pts, vals):
            elapsed = min(1.0, (float(r["created_at"]) - start_ts) / (end_ts - start_ts))
            x = px0 + int(elapsed * (px1 - px0 - 6)) + 3
            y = py1 - int(((v - y_min) / max(1, y_max - y_min)) * (py1 - py0 - 10)) - 5
            coords.append((x, y))

        # Translucent area fill
        runs: list[list[tuple[int, int]]] = []
        for idx, point in enumerate(coords):
            if idx == 0 or float(pts[idx]["created_at"]) - float(pts[idx - 1]["created_at"]) > gap_s:
                runs.append([])
            runs[-1].append(point)
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for run in runs:
            if len(run) >= 2:
                od.polygon([(run[0][0], py1 - 1)] + run + [(run[-1][0], py1 - 1)], fill=(180, 215, 250, 42))
        img.alpha_composite(overlay, (0, 0))
        d = ImageDraw.Draw(img)
        for run in runs:
            if len(run) >= 2:
                d.line(run, fill=(225, 238, 252, 245), width=2)
            else:
                x, y = run[0]
                d.ellipse([x - 1, y - 1, x + 1, y + 1], fill=(225, 238, 252, 245))

        # Highlight maintenance points in coral + latest point bright dot
        for idx, r in enumerate(pts):
            if r.get("maint_active"):
                mx, my = coords[idx]
                d.line([(mx, py0 + 2), (mx, py1 - 2)], fill=(244, 114, 130, 160), width=2)
        lx, ly = coords[-1]
        d.ellipse([lx - 4, ly - 4, lx + 4, ly + 4], fill=(255, 255, 255, 255))

        # X-axis start/end timestamps (UTC)
        axis_format = "%b %d %H:%M UTC"
        t_start = datetime.fromtimestamp(start_ts, timezone.utc).strftime(axis_format)
        t_end = datetime.fromtimestamp(end_ts, timezone.utc).strftime(axis_format)
        d.text((px0, py1 + 5), t_start, font=f_ax, fill=(140, 160, 185, 200))
        ew, _ = _text_size(d, t_end, f_ax)
        d.text((px1 - ew, py1 + 5), t_end, font=f_ax, fill=(140, 160, 185, 200))

    # Footer watermark bar
    fy = h - footer_h
    d.rectangle([0, fy, w, h], fill=(8, 11, 18, 240))
    d.line([(12, fy), (w - 12, fy)], fill=(255, 255, 255, 32), width=1)
    wm = f"{WATERMARK_TITLE}  ·  {WATERMARK_INVITE}"
    ww, wh = _text_size(d, wm, f_wm)
    d.text(((w - ww) // 2, fy + (footer_h - wh) // 2), wm, font=f_wm, fill=(195, 215, 235, 195))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
