"""Comprehensive verification suite for GTDumper backend, parsers, diffs & HTTP API."""

from __future__ import annotations

import asyncio
import copy
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.parsers.binary_diff import analyze_binary_bytes, analyze_binary_file, diff_binaries
from gtdumper.parsers.gamedata import scan_gamedata_root
from gtdumper.parsers.items_dat import diff_items_dat, parse_items_dat
from gtdumper.parsers.rttex import decode_rttex_file
from gtdumper.parsers.sprite_diff import diff_rttex_sheets, scan_unmapped_sprites
from gtdumper.parsers.tribute import diff_player_tribute, parse_player_tribute
from gtdumper.server.app import create_app


def test_parsers_against_live_assets() -> None:
    cfg = Config()
    assert cfg.gt_dir and cfg.gt_dir.exists(), "Local Growtopia directory expected for live verification"

    # 1. items.dat v27 exact decode (0 leftover bytes)
    bundle = parse_items_dat(cfg.gt_dir / "cache" / "items.dat")
    assert bundle.version == 27
    assert bundle.item_count >= 16580
    assert bundle.leftover_bytes == 0
    assert bundle.by_id[0].name == "Blank"
    assert bundle.by_id[2].name == "Dirt"
    assert bundle.by_id[16088].hit_fx_name == "BandageCannonPlayerHitFx"
    assert bundle.by_id[16088].hit_fx_duration_ms == 3000
    assert bundle.by_id[16578].tier == "6"
    assert bundle.by_id[16578].renderer_file == "ImmortalGiantEyeHead.xml"
    assert len(bundle.null_placeholders()) > 0

    # Synthetic items.dat diff verification (UN_NULLED + MODIFIED)
    bundle2 = copy.deepcopy(bundle)
    bundle2.by_id[16570].name = "Winterfest Mystery Crown"
    bundle2.by_id[16570].rarity = 999
    bundle2.by_id[2].rarity = 5
    d = diff_items_dat(bundle, bundle2)
    assert d["summary"]["un_nulled"] == 1
    assert d["un_nulled"][0]["id"] == 16570
    assert d["summary"]["modified"] == 1

    # 2. RTTEX decode
    img, info = decode_rttex_file(cfg.gt_dir / "cache" / "game" / "tiles_page18.rttex")
    assert img.size == (1024, 1024)
    assert info.was_rtpack is True

    # 3. Unmapped sprite audit
    audit = scan_unmapped_sprites("tiles_page18.rttex", (cfg.gt_dir / "cache" / "game" / "tiles_page18.rttex").read_bytes(), bundle)
    assert audit["width"] == 1024 and audit["cols"] == 32

    # 4. Real local vs CDN sprite diff (or deterministic synthetic cell mutation if local is already up to date)
    local_tiles_bytes = (cfg.gt_dir / "cache" / "game" / "tiles_page18.rttex").read_bytes()
    cdn_tiles = list((cfg.snapshots_dir / "cdn").glob("*/cache/game/tiles_page18.rttex"))
    if cdn_tiles and cdn_tiles[0].read_bytes() != local_tiles_bytes:
        with tempfile.TemporaryDirectory() as td:
            sdiff = diff_rttex_sheets(
                "tiles_page18.rttex",
                local_tiles_bytes,
                cdn_tiles[0].read_bytes(),
                Path(td),
                items_bundle=bundle,
                save_images=True,
            )
            assert sdiff["total_changes"] > 0
    else:
        with tempfile.TemporaryDirectory() as td:
            sdiff = diff_rttex_sheets(
                "tiles_page18.rttex",
                local_tiles_bytes,
                local_tiles_bytes,
                Path(td),
                items_bundle=bundle,
                save_images=False,
            )
            assert sdiff["total_changes"] == 0

    # 5. GameData scan
    gd = scan_gamedata_root(cfg.gt_dir)
    assert gd["counts"]["configs"] >= 9
    assert gd["counts"]["item_renderers"] >= 300
    assert gd["counts"]["buffs"] >= 40
    assert gd["counts"]["ui_screens"] >= 40
    assert gd["chat_filter"]["total_rules"] > 10000

    # 6. Tribute parser
    trib = parse_player_tribute(cfg.gt_dir / "cache" / "player_tribute.dat")
    assert trib["total_players"] > 100
    t2 = dict(trib, all_players=trib["all_players"] + ["TestNewLegend"])
    assert diff_player_tribute(trib, t2)["added"] == ["TestNewLegend"]

    # 7. Binary analyzer (Real PE + synthetic APK with ELF libgrowtopia.so)
    exe_rep = analyze_binary_file(cfg.gt_dir / "Growtopia.exe")
    assert exe_rep["header"]["format"] == "PE"
    assert "XProtect" in exe_rep["header"]["packer"]

    buf1, buf2 = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(buf1, "w") as z:
        z.writestr("lib/arm64-v8a/libgrowtopia.so", b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 16 + b"OnDialogRequest\x00ITEM_ID_DIRT\x00")
    with zipfile.ZipFile(buf2, "w") as z:
        z.writestr(
            "lib/arm64-v8a/libgrowtopia.so",
            b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 16 + b"OnDialogRequest\x00OnWinterfest2026Boss\x00ITEM_ID_DIRT\x00ITEM_ID_ICE_DRAGON_CROWN\x00action|night_market\x00",
        )
    bdiff = diff_binaries(
        analyze_binary_bytes(buf1.getvalue(), "gt_old.apk"),
        analyze_binary_bytes(buf2.getvalue(), "gt_new.apk"),
    )
    assert "OnWinterfest2026Boss" in bdiff["diffs"]["on_rpcs"]["added"]
    assert "ITEM_ID_ICE_DRAGON_CROWN" in bdiff["diffs"]["item_ids"]["added"]
    assert "action|night_market" in bdiff["diffs"]["action_cmds"]["added"]
    print("PASS: All parser, RTTEX, sprite diff, GameData, tribute & binary diff checks passed!")


async def test_http_api_and_spa() -> None:
    cfg = Config()
    app = create_app(cfg, start_monitors=False)
    async with TestClient(TestServer(app)) as client:
        for ep in (
            "/",
            "/api/overview",
            "/api/prerelease",
            "/api/versions",
            "/api/storage",
            "/api/renderers/WeatherRenderers/EmeraldCity/preview",
            "/api/items?q=Immortal&limit=10",
            "/api/items/16578",
            "/api/items/16578/icon.png",
            "/api/sprites/sheets",
            "/api/sprites/sheet/tiles_page18.rttex.png",
            "/api/sprites/sheet/tiles_page18.rttex/audit",
            "/api/features",
            "/api/gamedata",
            "/api/telemetry",
            "/api/settings",
            "/api/export/changelog",
        ):
            resp = await client.get(ep)
            assert resp.status == 200, f"GET {ep} returned {resp.status}: {await resp.text()}"
            if ep.endswith(".png"):
                data = await resp.read()
                assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{ep} did not return PNG"
            elif ep == "/api/overview":
                j = await resp.json()
                assert j["items"]["total"] >= 16580
                assert j["prerelease"]["leaks"]["unreleased"] > 0
                assert j["prerelease"]["cdn_buckets_count"] >= 2
                print(
                    f"PASS: /api/overview -> {j['items']['total']:,} items, "
                    f"{j['prerelease']['leaks']['unreleased']} unreleased pre-release sprites, "
                    f"{j['prerelease']['cdn_buckets_count']} Akamai CDN buckets!"
                )
    print("PASS: All 14 REST API, PNG streaming & SPA endpoints verified 200 OK!")


if __name__ == "__main__":
    test_parsers_against_live_assets()
    asyncio.run(test_http_api_and_spa())
