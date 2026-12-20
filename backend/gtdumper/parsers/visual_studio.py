"""Growtopia Visual Studio: Avatar Try-On GIF Builder (/wear), Leak Showcase Cards (/showcase) & 24h Player Graph."""

from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .item_animator import (
    LAYER_ORDER,
    _aligned_top_left,
    _crop_rect,
    _is_non_empty,
    _layer_matches_mode,
    _tint_alpha,
    parse_item_renderer_full,
)
from .rttex import crop_sprite_cell, guess_cell_size
from .watermark import (
    WATERMARK_INVITE,
    WATERMARK_TITLE,
    _load_font,
    _make_diagonal_stamp,
    _text_size,
)

# Growtopia clothing_type -> (layer_order, default_offset_xy) relative to 32x32 avatar center (0, 0)
# Standard Growtopia avatar occupies roughly x=[-11..11], y=[-16..16] around center (0, 0)
CLOTHING_SLOT_LAYOUT: dict[int, tuple[int, tuple[int, int], str]] = {
    6: (20, (0, -2), "Back / Wings"),       # Wings / Cape behind body
    3: (40, (0, 6), "Feet / Shoes"),        # Shoes / Hoverboards
    2: (45, (0, 4), "Pants"),               # Pants
    1: (52, (0, 2), "Shirt"),               # Shirt
    8: (55, (0, 1), "Neck / Aura"),         # Neck / Ances / Chest
    4: (58, (0, -4), "Face"),               # Face / Eyes / Mask
    7: (60, (0, -8), "Hair"),               # Hair
    0: (65, (0, -10), "Hat"),               # Hat
    5: (70, (8, 2), "Hand"),                # Hand item
}


def _tint_skin(img: Image.Image, rgb: tuple[int, int, int] = (242, 202, 166)) -> Image.Image:
    """Multiply grayscale Growtopia base avatar sprites with warm default skin tone."""
    arr = np.array(img).astype(np.float32)
    arr[:, :, 0] = arr[:, :, 0] * (rgb[0] / 255.0)
    arr[:, :, 1] = arr[:, :, 1] * (rgb[1] / 255.0)
    arr[:, :, 2] = arr[:, :, 2] * (rgb[2] / 255.0)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _build_base_avatar(load_sheet: Callable[[str], Image.Image | None]) -> Image.Image:
    """Build a crisp 32x32 classic Growtopia character silhouette using game/player_head + player_eyes + player_arm."""
    canvas = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    head_sh = load_sheet("game/player_head.rttex")
    eyes_sh = load_sheet("game/player_eyes.rttex")
    arm_sh = load_sheet("game/player_arm.rttex")

    if head_sh is not None:
        head = _tint_skin(_crop_rect(head_sh, 0, 0, 32, 32))
        canvas.alpha_composite(head, (0, 0))
        if eyes_sh is not None:
            eyes = _crop_rect(eyes_sh, 0, 0, 32, 32)
            canvas.alpha_composite(eyes, (0, 0))
        if arm_sh is not None:
            arm = _tint_skin(arm_sh.crop((0, 0, min(8, arm_sh.width), min(12, arm_sh.height))))
            canvas.alpha_composite(arm, (12, 16))
        return canvas

    # Clean procedural Growtopia-proportioned fallback silhouette if base sheets aren't extracted yet
    d = ImageDraw.Draw(canvas)
    skin = (238, 198, 162, 255)
    outline = (62, 46, 36, 255)
    # Head (classic square Growtopian head)
    d.rectangle([7, 2, 25, 18], fill=skin, outline=outline, width=1)
    # Eyes
    d.rectangle([15, 7, 17, 11], fill=(255, 255, 255, 255))
    d.rectangle([16, 8, 17, 11], fill=(28, 32, 42, 255))
    d.rectangle([21, 7, 23, 11], fill=(255, 255, 255, 255))
    d.rectangle([22, 8, 23, 11], fill=(28, 32, 42, 255))
    # Torso + legs
    d.rectangle([10, 18, 22, 26], fill=(100, 130, 165, 255), outline=outline, width=1)
    d.rectangle([10, 26, 15, 31], fill=skin, outline=outline, width=1)
    d.rectangle([17, 26, 22, 31], fill=skin, outline=outline, width=1)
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

    base_avatar = _build_base_avatar(get_sheet)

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

        static_img: Image.Image | None = None
        if it.get("texture"):
            sh = get_sheet(str(it["texture"]))
            if sh is not None:
                cs = guess_cell_size(str(it["texture"]), sh.width, sh.height)
                static_img = _crop_rect(sh, int(it.get("texture_x") or 0), int(it.get("texture_y") or 0), cs, cs)

        ct = int(it.get("clothing_type") or 0)
        slot_order, slot_off, slot_name = CLOTHING_SLOT_LAYOUT.get(ct, (65, (0, -2), "Cosmetic"))
        equipped_entries.append({
            "item": it,
            "rdata": rdata,
            "static": static_img,
            "slot_order": slot_order,
            "slot_offset": slot_off,
            "slot_name": slot_name,
        })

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
    # Subtle ground horizon inside studio box
    ground_y = vy + int((origin_y + 16) * stage_scale)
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
        bob_y = int(round(math.sin(phase * math.tau) * 1.5))

        # Collect all drawables: (z_order, img, dest_x, dest_y) in native pixels
        drawables: list[tuple[int, Image.Image, int, int]] = []
        # Base Growtopia character sits at z=48 (after wings/shoes/pants, before shirts/chest/hair/hat/hand/pet!)
        drawables.append((48, base_avatar, origin_x - 16, origin_y - 16 + bob_y))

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

                active_layers = [ly for ly in rdata["render_layers"] if _layer_matches_mode(ly, "IDLE")]
                if not active_layers:
                    active_layers = rdata["render_layers"][:3]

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

                    ox, oy = ly["offset"]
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

                    x0, y0 = _aligned_top_left(ox, oy, sp_img.width, sp_img.height, align)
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
) -> bytes:
    """Render a branded watermarked Growtopia Uncovered showcase infographic grid PNG (up to 12 items/leaks).

    Each card dict expects: `{"label": str, "sub": str, "badge": str, "image": PIL.Image.Image | None}`.
    """
    items = cards[:12]
    n = max(1, len(items))
    cols = 4 if n >= 7 else (3 if n >= 3 else n)
    rows = math.ceil(n / cols)

    card_w, card_h = 172, 168
    gap = 12
    pad_x = 18
    header_h = 62
    footer_h = 46

    board_w = max(440, pad_x * 2 + cols * card_w + (cols - 1) * gap)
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
    tw, th = _text_size(d, title[:52], f_title)
    d.text(((board_w - tw) // 2, 12), title[:52], font=f_title, fill=(244, 248, 252, 245))
    if subtitle:
        sw, _ = _text_size(d, subtitle[:74], f_sub)
        d.text(((board_w - sw) // 2, 16 + th), subtitle[:74], font=f_sub, fill=(148, 168, 194, 220))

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
    latest: dict[str, Any] | None = None,
) -> bytes:
    """Render a crisp dark-terminal 24h online players sparkline/area chart PNG (pure Pillow, zero matplotlib)."""
    w, h = 680, 250
    footer_h = 36
    img = Image.new("RGBA", (w, h), (10, 14, 22, 255))
    d = ImageDraw.Draw(img)

    f_hdr = _load_font(14, bold=True)
    f_sub = _load_font(11, bold=False)
    f_ax = _load_font(10, bold=False)
    f_wm = _load_font(10, bold=True)

    # Sort chronologically oldest -> newest, keep valid player counts
    pts = [r for r in reversed(history) if int(r.get("online_users") or 0) > 0]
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
        stats_txt = f"Peak: {hi:,}   Low: {lo:,}   Samples: {len(vals)}"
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
        n = len(vals)
        for idx, v in enumerate(vals):
            x = px0 + int((idx / max(1, n - 1)) * (px1 - px0 - 6)) + 3 if n > 1 else (px0 + px1) // 2
            y = py1 - int(((v - y_min) / max(1, y_max - y_min)) * (py1 - py0 - 10)) - 5
            coords.append((x, y))

        # Translucent area fill
        if len(coords) >= 2:
            poly = [(coords[0][0], py1 - 1)] + coords + [(coords[-1][0], py1 - 1)]
            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.polygon(poly, fill=(180, 215, 250, 42))
            img.alpha_composite(overlay, (0, 0))
            d = ImageDraw.Draw(img)
            d.line(coords, fill=(225, 238, 252, 245), width=2)

        # Highlight maintenance points in coral + latest point bright dot
        for idx, r in enumerate(pts):
            if r.get("maint_active"):
                mx, my = coords[idx]
                d.line([(mx, py0 + 2), (mx, py1 - 2)], fill=(244, 114, 130, 160), width=2)
        lx, ly = coords[-1]
        d.ellipse([lx - 4, ly - 4, lx + 4, ly + 4], fill=(255, 255, 255, 255))

        # X-axis start/end timestamps (UTC)
        t_start = datetime.fromtimestamp(float(pts[0]["created_at"]), timezone.utc).strftime("%H:%M UTC")
        t_end = datetime.fromtimestamp(float(pts[-1]["created_at"]), timezone.utc).strftime("%H:%M UTC")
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
