"""Adaptive image & animated GIF watermarking for Growtopia Uncovered.

Applies a balanced, semi-transparent brand watermark:
- Title:  `Growtopia Uncovered`
- Invite: `https://discord.gg/8W6pjJd8as`

Designed so items and sprites remain completely clear and legible while every
PNG sprite, full sheet, and animated GIF is cleanly branded.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageSequence

WATERMARK_TITLE = "Growtopia Uncovered"
WATERMARK_INVITE = "https://discord.gg/8W6pjJd8as"

BOLD_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
]

REGULAR_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]


@lru_cache(maxsize=32)
def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = BOLD_FONT_CANDIDATES if bold else REGULAR_FONT_CANDIDATES
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _make_diagonal_stamp(
    width: int,
    height: int,
    title_size: int,
    invite_size: int,
    alpha: int = 34,
) -> Image.Image:
    """Create a subtle, semi-transparent tiled diagonal overlay so items stay crystal clear."""
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    f_title = _load_font(title_size, bold=True)
    f_inv = _load_font(invite_size, bold=False)

    # Render one stamp tile and rotate gently (-24 deg)
    tmp = Image.new("RGBA", (1, 1))
    d_tmp = ImageDraw.Draw(tmp)
    tw, th = _text_size(d_tmp, WATERMARK_TITLE, f_title)
    iw, ih = _text_size(d_tmp, WATERMARK_INVITE, f_inv)
    pad = 12
    sw = max(tw, iw) + pad * 2
    sh = th + ih + 6 + pad * 2

    stamp = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    tx, ty = (sw - tw) // 2, pad
    ix, iy = (sw - iw) // 2, pad + th + 4
    shadow_a = max(14, int(alpha * 0.65))
    sd.text((tx + 1, ty + 1), WATERMARK_TITLE, font=f_title, fill=(0, 0, 0, shadow_a))
    sd.text((tx, ty), WATERMARK_TITLE, font=f_title, fill=(255, 255, 255, alpha))
    sd.text((ix + 1, iy + 1), WATERMARK_INVITE, font=f_inv, fill=(0, 0, 0, shadow_a))
    sd.text((ix, iy), WATERMARK_INVITE, font=f_inv, fill=(220, 235, 245, max(20, alpha - 6)))
    rot = stamp.rotate(24, resample=Image.Resampling.BICUBIC, expand=True)

    step_x = int(rot.width * 1.15)
    step_y = int(rot.height * 1.35)
    for row, y in enumerate(range(-rot.height // 2, height + rot.height, max(80, step_y))):
        x_shift = (step_x // 2) if (row % 2 == 1) else 0
        for x in range(-rot.width // 2 + x_shift, width + rot.width, max(120, step_x)):
            overlay.alpha_composite(rot, (x, y))

    return overlay


def apply_watermark(
    img: Image.Image,
    *,
    is_gif_frame: bool = False,
) -> Image.Image:
    """Apply the Growtopia Uncovered watermark cleanly without obscuring the artwork."""
    src = img.convert("RGBA")
    w, h = src.size

    # Full sprite sheets (>= 512px): keep exact dimensions, subtle diagonal tiles + bottom-right stamp
    if w >= 512 and h >= 512:
        canvas = src.copy()
        diag = _make_diagonal_stamp(w, h, title_size=24, invite_size=14, alpha=42)
        canvas.alpha_composite(diag)

        f_title = _load_font(22, bold=True)
        f_inv = _load_font(14, bold=False)
        d = ImageDraw.Draw(canvas)
        tw, th = _text_size(d, WATERMARK_TITLE, f_title)
        iw, ih = _text_size(d, WATERMARK_INVITE, f_inv)
        box_w = max(tw, iw) + 28
        box_h = th + ih + 20
        bx = w - box_w - 16
        by = h - box_h - 16

        badge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(badge)
        bd.rounded_rectangle([bx, by, bx + box_w, by + box_h], radius=8, fill=(8, 12, 20, 165))
        bd.text((bx + (box_w - tw) // 2, by + 7), WATERMARK_TITLE, font=f_title, fill=(255, 255, 255, 215))
        bd.text((bx + (box_w - iw) // 2, by + 11 + th), WATERMARK_INVITE, font=f_inv, fill=(195, 215, 230, 190))
        canvas.alpha_composite(badge)
        return canvas

    # Small / medium sprites & animated GIFs: pad cleanly onto dark obsidian card so artwork is 100% unobstructed,
    # with subtle translucent diagonal backing + crisp footer brand & invite below!
    min_w = 260
    footer_h = 44
    top_pad = 12
    out_w = max(w + 24, min_w)
    out_h = h + top_pad + footer_h

    bg = (12, 16, 24, 255) if is_gif_frame else (12, 16, 24, 235)
    canvas = Image.new("RGBA", (out_w, out_h), bg)

    # 1. Very subtle diagonal watermark behind & gently across the sprite (low alpha=28 so item stays crisp)
    item_x = (out_w - w) // 2
    item_y = top_pad
    canvas.alpha_composite(src, (item_x, item_y))

    diag = _make_diagonal_stamp(out_w, out_h - footer_h, title_size=13, invite_size=9, alpha=26)
    canvas.alpha_composite(diag, (0, 0))

    # 2. Clean translucent footer band below the item (zero overlap on the item itself!)
    footer = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(footer)
    fy = out_h - footer_h
    fd.rectangle([0, fy, out_w, out_h], fill=(8, 11, 18, 195))
    fd.line([(10, fy), (out_w - 10, fy)], fill=(255, 255, 255, 32), width=1)

    f_title = _load_font(13, bold=True)
    f_inv = _load_font(10, bold=False)
    tw, th = _text_size(fd, WATERMARK_TITLE, f_title)
    iw, ih = _text_size(fd, WATERMARK_INVITE, f_inv)

    # Subtle drop shadow + clean semi-opaque text
    tx = (out_w - tw) // 2
    ty = fy + 6
    fd.text((tx + 1, ty + 1), WATERMARK_TITLE, font=f_title, fill=(0, 0, 0, 140))
    fd.text((tx, ty), WATERMARK_TITLE, font=f_title, fill=(240, 245, 250, 200))

    ix = (out_w - iw) // 2
    iy = ty + th + 4
    fd.text((ix + 1, iy + 1), WATERMARK_INVITE, font=f_inv, fill=(0, 0, 0, 130))
    fd.text((ix, iy), WATERMARK_INVITE, font=f_inv, fill=(180, 205, 225, 175))

    canvas.alpha_composite(footer)
    return canvas


def watermark_png_bytes(png_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(png_bytes))
    wm = apply_watermark(img, is_gif_frame=False)
    buf = io.BytesIO()
    wm.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def watermark_gif_bytes(gif_bytes: bytes) -> bytes:
    """Watermark every frame of an existing animated GIF while preserving timings & loop."""
    im = Image.open(io.BytesIO(gif_bytes))
    frames: list[Image.Image] = []
    durations: list[int] = []
    for frame in ImageSequence.Iterator(im):
        durations.append(int(frame.info.get("duration") or 180))
        wm = apply_watermark(frame.convert("RGBA"), is_gif_frame=True)
        frames.append(wm.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255))
    if not frames:
        return gif_bytes
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=False,
    )
    return buf.getvalue()
