"""Verification tests for Growtopia Item Effects Extractor & Animated GIF Renderer."""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.parsers.item_animator import (
    parse_item_renderer_full,
    render_renderer_gif,
    render_standard_item_gif,
    summarize_item_effects,
)
from gtdumper.parsers.rttex import decode_rttex_file
from gtdumper.trackers.local_watcher import LocalGrowtopiaEngine


def test_real_xml_gifs_and_effects() -> None:
    cfg = Config()
    assert cfg.gt_dir and cfg.gt_dir.exists()
    db = Database(cfg.db_path)
    local = LocalGrowtopiaEngine(cfg, db)

    def load_sheet(name: str) -> Image.Image | None:
        p = local.resolve_sheet_path(name)
        if not p:
            return None
        img, _ = decode_rttex_file(p)
        return img

    # 1. ImmortalGiantEyeHead.xml (Blink + Punch Laser + Shrapnel Break FX)
    eye_xml = cfg.gt_dir / "cache" / "GameData" / "ItemRenderers" / "ImmortalGiantEyeHead.xml"
    eye_data = parse_item_renderer_full(eye_xml)
    eye_item = db.get_item(16578)
    eye_eff = summarize_item_effects(eye_item, eye_data)
    assert eye_eff["has_effects"]
    assert any("Punch FX" in e for e in eye_eff["effects"]), eye_eff
    assert any("Tile-Break FX" in e for e in eye_eff["effects"]), eye_eff

    eye_gif = render_renderer_gif(eye_data, load_sheet, scale=4)
    assert eye_gif is not None
    gif_bytes, fcnt = eye_gif
    assert gif_bytes[:6] in (b"GIF89a", b"GIF87a") and fcnt >= 6
    im = Image.open(io.BytesIO(gif_bytes))
    assert getattr(im, "is_animated", False) and im.n_frames >= 3, f"n_frames={im.n_frames}"
    print(f"  ImmortalGiantEyeHead.xml -> {len(gif_bytes):,}B animated GIF ({im.n_frames} frames, {im.size})")
    print("  Effects:", eye_eff["tags"])

    # 2. ImmortalRazorWings.xml (Dual mirrored wings + Jump & Punch beam FX)
    wings_xml = cfg.gt_dir / "cache" / "GameData" / "ItemRenderers" / "ImmortalRazorWings.xml"
    wings_data = parse_item_renderer_full(wings_xml)
    wings_eff = summarize_item_effects(db.get_item(16576), wings_data)
    assert any("Jump" in e for e in wings_eff["effects"]), wings_eff
    wings_gif = render_renderer_gif(wings_data, load_sheet, scale=4)
    assert wings_gif is not None and wings_gif[1] >= 4
    wim = Image.open(io.BytesIO(wings_gif[0]))
    assert getattr(wim, "is_animated", False)
    print(f"  ImmortalRazorWings.xml   -> {len(wings_gif[0]):,}B animated GIF ({wings_gif[1]} frames, {wim.size})")

    # 3. FlaminHotRod.xml (64x64 Vehicle/Car mount)
    car_xml = cfg.gt_dir / "cache" / "GameData" / "ItemRenderers" / "FlaminHotRod.xml"
    car_data = parse_item_renderer_full(car_xml)
    car_eff = summarize_item_effects(None, car_data)
    assert any("Vehicle" in e for e in car_eff["effects"]), car_eff
    car_gif = render_renderer_gif(car_data, load_sheet, scale=3)
    assert car_gif is not None and car_gif[1] >= 2
    print(f"  FlaminHotRod.xml         -> {len(car_gif[0]):,}B animated GIF ({car_gif[1]} frames)")

    # 4. Bandage Cannon (v25 Hit FX)
    bc = db.get_item(16088)
    bc_eff = summarize_item_effects(bc, None)
    assert any("BandageCannonPlayerHitFx" in e for e in bc_eff["effects"]), bc_eff

    # 5. Standard animated block (action_type=21) fallback GIF
    anim_blocks = [it for it in db.query_items(hide_seeds=True, limit=200)["items"] if it.get("action_type") == 21]
    if anim_blocks:
        std_gif = render_standard_item_gif(anim_blocks[0], load_sheet, scale=4)
        print(f"  Standard animated block #{anim_blocks[0]['id']} {anim_blocks[0]['name']}: gif={'yes' if std_gif else 'no'}")

    db.close()
    print("PASS: All real Growtopia XML effects & animated GIF renders verified!")


if __name__ == "__main__":
    test_real_xml_gifs_and_effects()
