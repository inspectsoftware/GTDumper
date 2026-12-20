"""Pixel-level sprite sheet diff engine & Pre-Release Unmapped Sprite Radar.

Compares two versions of any Growtopia `.rttex` sprite sheet cell-by-cell on the
32x32 (or 64x64) grid, detects brand-new sprites added BEFORE `items.dat` links them,
and generates crisp 4x nearest-neighbor previews & diff heatmaps.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .items_dat import ItemsDatBundle
from .rttex import crop_sprite_cell, decode_rttex_bytes, guess_cell_size


@dataclass
class SpriteCellChange:
    sheet_name: str
    tx: int
    ty: int
    cell_size: int
    classification: str  # UNRELEASED_PRE_RELEASE | NEW_SPRITE | MODIFIED_SPRITE | REMOVED_SPRITE | UNMAPPED_HIDDEN
    changed_pixels: int
    old_non_empty_pixels: int
    new_non_empty_pixels: int
    matched_items: list[dict[str, Any]] = field(default_factory=list)
    old_png: str = ""
    new_png: str = ""
    diff_png: str = ""
    side_by_side_png: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet_name": self.sheet_name,
            "tx": self.tx,
            "ty": self.ty,
            "cell_size": self.cell_size,
            "classification": self.classification,
            "changed_pixels": self.changed_pixels,
            "old_non_empty_pixels": self.old_non_empty_pixels,
            "new_non_empty_pixels": self.new_non_empty_pixels,
            "matched_items": self.matched_items,
            "old_png": self.old_png,
            "new_png": self.new_png,
            "diff_png": self.diff_png,
            "side_by_side_png": self.side_by_side_png,
        }


def _non_empty_count(cell: np.ndarray) -> int:
    # Pixels with alpha > 8 are considered visible artwork
    return int(np.count_nonzero(cell[:, :, 3] > 8))


def _render_diff_heatmap(old_cell: np.ndarray, new_cell: np.ndarray, scale: int = 4) -> Image.Image:
    """Create a visual diff heatmap (emerald = added pixels, rose = removed, amber = modified)."""
    h, w, _ = new_cell.shape
    out = np.zeros((h, w, 4), dtype=np.uint8)

    old_vis = old_cell[:, :, 3] > 8
    new_vis = new_cell[:, :, 3] > 8
    diff_mask = np.any(np.abs(old_cell.astype(np.int16) - new_cell.astype(np.int16)) > 4, axis=-1)

    # Dim unchanged pixels for spatial context
    unchanged = new_vis & ~diff_mask
    out[unchanged, :3] = (new_cell[unchanged, :3] * 0.35).astype(np.uint8)
    out[unchanged, 3] = 160

    added = new_vis & ~old_vis
    removed = old_vis & ~new_vis
    changed = new_vis & old_vis & diff_mask

    out[added] = [16, 235, 160, 255]     # vibrant emerald
    out[removed] = [244, 63, 94, 255]    # vibrant rose
    out[changed] = [251, 191, 36, 255]   # bright amber

    img = Image.fromarray(out, mode="RGBA")
    if scale > 1:
        img = img.resize((w * scale, h * scale), Image.Resampling.NEAREST)
    return img


def _render_side_by_side(old_img: Image.Image, new_img: Image.Image, diff_img: Image.Image) -> Image.Image:
    gap = 8
    w = old_img.width + new_img.width + diff_img.width + gap * 4
    h = max(old_img.height, new_img.height) + gap * 2
    canvas = Image.new("RGBA", (w, h), (15, 23, 42, 255))
    canvas.paste(old_img, (gap, gap), old_img)
    canvas.paste(new_img, (gap * 2 + old_img.width, gap), new_img)
    canvas.paste(diff_img, (gap * 3 + old_img.width + new_img.width, gap), diff_img)
    return canvas


def diff_rttex_sheets(
    sheet_name: str,
    old_bytes: bytes,
    new_bytes: bytes,
    renders_dir: Path,
    items_bundle: ItemsDatBundle | None = None,
    cell_size: int | None = None,
    scale: int = 4,
    save_images: bool = True,
) -> dict[str, Any]:
    """Compare two `.rttex` sprite sheets and detect every added/modified/unreleased sprite cell."""
    old_img, old_info = decode_rttex_bytes(old_bytes)
    new_img, new_info = decode_rttex_bytes(new_bytes)

    sheet_low = Path(sheet_name).name.lower()
    is_store_banner = "store_buttons" in sheet_low or "buybanner" in sheet_low
    cs = cell_size or (256 if is_store_banner else guess_cell_size(sheet_name, new_img.width, new_img.height))
    if is_store_banner and scale > 1:
        scale = 1
    max_w = max(old_img.width, new_img.width)
    max_h = max(old_img.height, new_img.height)

    old_canvas = np.zeros((max_h, max_w, 4), dtype=np.uint8)
    new_canvas = np.zeros((max_h, max_w, 4), dtype=np.uint8)
    old_canvas[: old_img.height, : old_img.width] = np.array(old_img)
    new_canvas[: new_img.height, : new_img.width] = np.array(new_img)

    usage = items_bundle.sprite_usage_map() if items_bundle else {}
    sheet_key = Path(sheet_name).name.lower()
    sheet_items = usage.get(sheet_key, {})

    cols = max_w // cs
    rows = max_h // cs
    diff_tag = hashlib.sha256((old_info.sha256 + new_info.sha256).encode()).hexdigest()[:12]
    out_dir = renders_dir / "diffs" / f"{Path(sheet_name).stem}_{diff_tag}"
    if save_images:
        out_dir.mkdir(parents=True, exist_ok=True)

    changes: list[SpriteCellChange] = []
    counts = {
        "UNRELEASED_PRE_RELEASE": 0,
        "STORE_BANNER_LEAK": 0,
        "NEW_SPRITE": 0,
        "MODIFIED_SPRITE": 0,
        "REMOVED_SPRITE": 0,
    }

    for ty in range(rows):
        for tx in range(cols):
            y0, y1 = ty * cs, (ty + 1) * cs
            x0, x1 = tx * cs, (tx + 1) * cs
            oc = old_canvas[y0:y1, x0:x1]
            nc = new_canvas[y0:y1, x0:x1]

            delta = np.any(np.abs(oc.astype(np.int16) - nc.astype(np.int16)) > 4, axis=-1)
            changed_px = int(np.count_nonzero(delta))
            if changed_px == 0:
                continue

            old_vis = _non_empty_count(oc)
            new_vis = _non_empty_count(nc)
            if old_vis == 0 and new_vis == 0:
                continue

            linked = sheet_items.get((tx, ty), [])
            matched_dicts = [
                {"id": it.id, "name": it.name, "rarity": it.rarity, "is_null": it.is_null_placeholder}
                for it in linked
                if not it.is_seed
            ] or [
                {"id": it.id, "name": it.name, "rarity": it.rarity, "is_null": it.is_null_placeholder}
                for it in linked
            ]

            if is_store_banner and new_vis > 0:
                cls = "STORE_BANNER_LEAK"
            elif old_vis == 0 and new_vis > 0:
                if not matched_dicts or all(m["is_null"] for m in matched_dicts):
                    cls = "UNRELEASED_PRE_RELEASE"
                else:
                    cls = "NEW_SPRITE"
            elif old_vis > 0 and new_vis == 0:
                cls = "REMOVED_SPRITE"
            else:
                cls = "MODIFIED_SPRITE"

            counts[cls] += 1

            old_rel = new_rel = diff_rel = sbs_rel = ""
            if save_images:
                o_pil = Image.fromarray(oc, mode="RGBA").resize((cs * scale, cs * scale), Image.Resampling.NEAREST)
                n_pil = Image.fromarray(nc, mode="RGBA").resize((cs * scale, cs * scale), Image.Resampling.NEAREST)
                d_pil = _render_diff_heatmap(oc, nc, scale=scale)
                s_pil = _render_side_by_side(o_pil, n_pil, d_pil)

                prefix = f"cell_{tx}_{ty}"
                o_path = out_dir / f"{prefix}_old.png"
                n_path = out_dir / f"{prefix}_new.png"
                d_path = out_dir / f"{prefix}_diff.png"
                s_path = out_dir / f"{prefix}_sbs.png"
                o_pil.save(o_path, "PNG")
                n_pil.save(n_path, "PNG")
                d_pil.save(d_path, "PNG")
                s_pil.save(s_path, "PNG")
                old_rel = o_path.relative_to(renders_dir).as_posix()
                new_rel = n_path.relative_to(renders_dir).as_posix()
                diff_rel = d_path.relative_to(renders_dir).as_posix()
                sbs_rel = s_path.relative_to(renders_dir).as_posix()

            changes.append(
                SpriteCellChange(
                    sheet_name=Path(sheet_name).name,
                    tx=tx,
                    ty=ty,
                    cell_size=cs,
                    classification=cls,
                    changed_pixels=changed_px,
                    old_non_empty_pixels=old_vis,
                    new_non_empty_pixels=new_vis,
                    matched_items=matched_dicts,
                    old_png=old_rel,
                    new_png=new_rel,
                    diff_png=diff_rel,
                    side_by_side_png=sbs_rel,
                )
            )

    # Save full sheet PNGs as well for interactive sheet diffing
    old_sheet_rel = new_sheet_rel = ""
    if save_images:
        os_path = out_dir / "sheet_old.png"
        ns_path = out_dir / "sheet_new.png"
        old_img.save(os_path, "PNG")
        new_img.save(ns_path, "PNG")
        old_sheet_rel = os_path.relative_to(renders_dir).as_posix()
        new_sheet_rel = ns_path.relative_to(renders_dir).as_posix()

    return {
        "sheet_name": Path(sheet_name).name,
        "cell_size": cs,
        "old_sha256": old_info.sha256,
        "new_sha256": new_info.sha256,
        "dimensions": {"width": max_w, "height": max_h, "cols": cols, "rows": rows},
        "old_sheet_png": old_sheet_rel,
        "new_sheet_png": new_sheet_rel,
        "counts": counts,
        "total_changes": len(changes),
        "changes": [c.to_dict() for c in changes],
    }


def scan_unmapped_sprites(
    sheet_name: str,
    rttex_bytes: bytes,
    items_bundle: ItemsDatBundle,
    renders_dir: Path | None = None,
    cell_size: int | None = None,
    min_visible_pixels: int = 12,
    save_previews: bool = False,
) -> dict[str, Any]:
    """Audit a single `.rttex` sheet to uncover non-empty sprite cells NOT mapped in `items.dat`.

    Note: Growtopia multi-frame tiles/wearables often occupy neighboring cells around an item's
    anchor (tx, ty) depending on `spread_type` or `ItemRenderer` XML frames. We mark cells
    as `mapped_direct`, `mapped_neighbor` (adjacent to an item anchor), or `unmapped_orphan`
    (completely unreferenced — prime pre-release / hidden asset candidates!).
    """
    img, info = decode_rttex_bytes(rttex_bytes)
    cs = cell_size or guess_cell_size(sheet_name, img.width, img.height)
    arr = np.array(img)
    cols = img.width // cs
    rows = img.height // cs

    usage = items_bundle.sprite_usage_map()
    sheet_key = Path(sheet_name).name.lower()
    direct_map = usage.get(sheet_key, {})

    # Compute neighbor coverage for spread_type animations / auto-tiling
    neighbor_coords: set[tuple[int, int]] = set()
    for (ax, ay), it_list in direct_map.items():
        spread = max((it.spread_type for it in it_list), default=1)
        span_x = 1
        span_y = 1
        if spread == 2:  # 16-way auto-tile (4x2 or 8x2)
            span_x, span_y = 8, 2
        elif spread == 3:  # horizontal 4-tile
            span_x, span_y = 4, 1
        elif spread == 4:  # pillar / 4-way
            span_x, span_y = 4, 1
        elif spread == 5:  # 2-frame toggle / animated
            span_x, span_y = 2, 1
        elif spread == 7:  # 3-frame
            span_x, span_y = 3, 1
        elif spread == 9:  # 4-frame
            span_x, span_y = 4, 1
        # Player wearable sheets frequently store 2-4 frames per row
        if sheet_key.startswith("player_") and "_icon" not in sheet_key:
            span_x = max(span_x, 2)
        for dy in range(span_y):
            for dx in range(span_x):
                if dx == 0 and dy == 0:
                    continue
                neighbor_coords.add((ax + dx, ay + dy))

    out_dir = None
    if save_previews and renders_dir is not None:
        out_dir = renders_dir / "diffs" / f"unmapped_{Path(sheet_name).stem}_{info.sha256[:10]}"
        out_dir.mkdir(parents=True, exist_ok=True)

    populated = 0
    mapped_direct = 0
    mapped_neighbor = 0
    unmapped_cells: list[dict[str, Any]] = []
    grid_cells: list[dict[str, Any]] = []

    for ty in range(rows):
        for tx in range(cols):
            cell = arr[ty * cs : (ty + 1) * cs, tx * cs : (tx + 1) * cs]
            vis = _non_empty_count(cell)
            if vis < min_visible_pixels:
                continue
            populated += 1
            linked = direct_map.get((tx, ty), [])
            if linked:
                mapped_direct += 1
                status = "mapped"
                items_brief = [{"id": it.id, "name": it.name, "rarity": it.rarity} for it in linked if not it.is_seed] or [
                    {"id": it.id, "name": it.name, "rarity": it.rarity} for it in linked
                ]
            elif (tx, ty) in neighbor_coords:
                mapped_neighbor += 1
                status = "neighbor"
                items_brief = []
            else:
                status = "unmapped"
                items_brief = []
                preview_rel = ""
                if out_dir is not None and renders_dir is not None:
                    crop = crop_sprite_cell(img, tx, ty, cell_size=cs, scale=4)
                    p = out_dir / f"orphan_{tx}_{ty}.png"
                    crop.save(p, "PNG")
                    preview_rel = p.relative_to(renders_dir).as_posix()
                unmapped_cells.append({
                    "sheet_name": Path(sheet_name).name,
                    "tx": tx,
                    "ty": ty,
                    "visible_pixels": vis,
                    "preview_png": preview_rel,
                })

            grid_cells.append({
                "tx": tx,
                "ty": ty,
                "status": status,
                "visible_pixels": vis,
                "items": items_brief[:4],
            })

    return {
        "sheet_name": Path(sheet_name).name,
        "sha256": info.sha256,
        "width": img.width,
        "height": img.height,
        "cell_size": cs,
        "cols": cols,
        "rows": rows,
        "stats": {
            "populated": populated,
            "mapped_direct": mapped_direct,
            "mapped_neighbor": mapped_neighbor,
            "unmapped_orphans": len(unmapped_cells),
        },
        "unmapped_cells": unmapped_cells,
        "grid_cells": grid_cells,
    }
