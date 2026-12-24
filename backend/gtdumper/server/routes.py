"""All REST API, WebSocket, PNG sprite streaming & Diff Studio routes for GTDumper."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web
from PIL import Image

from ..alerts.intelligence_tools import (
    build_feature_dossiers,
    build_item_lifecycle,
    build_splice_tree,
    scan_trade_lock_calendar,
)
from ..alerts.leaks import collect_leaks, count_leaks, filter_leaks, group_probable_items
from ..alerts.previews import recap_image, renderer_preview, weather_machine_frames
from ..alerts.priority_sorter import infer_how_to_obtain, infer_release_status
from ..alerts.recap import build_recap, recap_markdown, recap_summary
from ..alerts.webhooks import send_discord_webhook
from ..maintenance import DEFAULTS as MAINTENANCE_DEFAULTS
from ..maintenance import run_maintenance, storage_report
from ..parsers.binary_diff import analyze_binary_bytes, diff_binaries
from ..parsers.gamedata import RENDERER_CATEGORIES, diff_gamedata_dirs
from ..parsers.item_animator import parse_item_renderer_full, render_renderer_gif, render_standard_item_gif
from ..parsers.items_dat import diff_items_dat, parse_items_dat_bytes
from ..parsers.rttex import crop_sprite_cell, decode_rttex_file, guess_cell_size, image_to_png_bytes
from ..parsers.showitem_renderer import _load_official_icon, render_showitem_sheet_gif
from ..parsers.sprite_diff import diff_rttex_sheets, scan_unmapped_sprites
from ..parsers.visual_studio import render_player_chart_png
from ..trackers.scheduler import IntelligenceHub
from ..trackers.versions import UnknownVersion, compare_versions, list_versions

log = logging.getLogger("gtdumper.server")

# Lightweight LRU-style sheet cache (sheet_path + mtime -> decoded PIL Image)
_SHEET_CACHE: dict[tuple[str, float], Image.Image] = {}

MASKED_SECRET = "***"


def _load_decoded_sheet(path: Path) -> Image.Image:
    mtime = path.stat().st_mtime
    key = (str(path), mtime)
    if key in _SHEET_CACHE:
        return _SHEET_CACHE[key]
    if len(_SHEET_CACHE) > 28:
        _SHEET_CACHE.pop(next(iter(_SHEET_CACHE)))
    img, _ = decode_rttex_file(path)
    _SHEET_CACHE[key] = img
    return img


def _query_limit(request: web.Request, default: int, maximum: int) -> int:
    return min(max(int(request.query.get("limit", default)), 1), maximum)


def register_routes(app: web.Application, hub: IntelligenceHub) -> None:
    cfg = hub.config
    db = hub.db

    def _require_admin(request: web.Request) -> None:
        """Protect mutating admin routes on public cloud deployments when INGEST_KEY is configured."""
        if not cfg.ingest_key:
            return
        expected = f"Bearer {cfg.ingest_key}".encode()
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            raise web.HTTPForbidden(text="Read-only public dashboard (admin Bearer token required)")

    async def api_ingest_items_dat(request: web.Request) -> web.Response:
        expected = f"Bearer {cfg.ingest_key}".encode()
        if not cfg.ingest_key or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            raise web.HTTPForbidden()
        data = await request.read()
        hub.health.mark_ok("pusher")
        try:
            alerts = await hub.ingest_items_upload(data)
        except Exception as e:
            raise web.HTTPBadRequest(text=f"not a valid items.dat: {e}")
        return web.json_response({"ok": True, "alerts": [a["title"] for a in alerts]})

    async def api_ingest_cache_bundle(request: web.Request) -> web.Response:
        expected = f"Bearer {cfg.ingest_key}".encode()
        if not cfg.ingest_key or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            raise web.HTTPForbidden()
        data = await request.read()
        try:
            res = await hub.ingest_cache_upload(data)
        except Exception as e:
            raise web.HTTPBadRequest(text=f"invalid cache bundle zip: {e}")
        return web.json_response(res)

    async def api_ingest_telemetry(request: web.Request) -> web.Response:
        expected = f"Bearer {cfg.ingest_key}".encode()
        if not cfg.ingest_key or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            raise web.HTTPForbidden()
        try:
            snap = await request.json()
            res = await hub.ingest_telemetry_push(snap)
        except Exception as e:
            raise web.HTTPBadRequest(text=f"invalid telemetry payload: {e}")
        return web.json_response(res)

    # ---------------- Overview ----------------
    async def api_overview(request: web.Request) -> web.Response:
        telemetry = db.get_latest_telemetry()
        item_stats = db.get_items_stats()
        buckets = db.list_cdn_buckets()
        leaks = await asyncio.to_thread(collect_leaks, db, hub.local.gamedata_snapshot)
        leak_counts = count_leaks(leaks)
        gd_diffs = db.list_gamedata_diffs(limit=20)
        events = db.list_events(limit=35)
        snaps = db.list_snapshots(kind="items_dat", limit=5)

        staging_buckets = [b for b in buckets if not b["is_live_installer"]]

        return web.json_response({
            "version": "2.0.0",
            "gt_dir": str(cfg.gt_dir) if cfg.gt_dir else None,
            "scan_status": hub.scan_status,
            "telemetry": telemetry,
            "items": {
                **item_stats,
                "latest_snapshot": snaps[0] if snaps else None,
            },
            "prerelease": {
                "leaks": leak_counts,
                "cdn_buckets_count": len(buckets),
                "staging_buckets_count": len(staging_buckets),
                "gamedata_diffs_count": len(gd_diffs),
                "recent_unreleased": filter_leaks(leaks, status="UNRELEASED", kind="SPRITE")[:12],
                "buckets": buckets,
            },
            "gamedata_counts": hub.local.gamedata_snapshot.get("counts", {}),
            "health": hub.health.report(hub.disabled_sources()),
            "events": events,
            "ws_clients": len(hub.ws_clients),
        })

    # ---------------- Events & WebSocket ----------------
    async def api_events(request: web.Request) -> web.Response:
        limit = _query_limit(request, 100, 500)
        severity = request.query.get("severity") or None
        category = request.query.get("category") or None
        return web.json_response({"events": db.list_events(limit=limit, severity=severity, category=category)})

    async def ws_events(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        hub.ws_clients.add(ws)
        await ws.send_str(json.dumps({"type": "hello", "data": {"status": hub.scan_status}}))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT and msg.data == "ping":
                    await ws.send_str(json.dumps({"type": "pong", "ts": time.time()}))
        finally:
            hub.ws_clients.discard(ws)
        return ws

    # ---------------- Manual Scan Actions (admin-guarded on public cloud) ----------------
    async def api_sync_local(request: web.Request) -> web.Response:
        _require_admin(request)
        res = await hub.run_local_sync()
        return web.json_response(res)

    async def api_poll_telemetry(request: web.Request) -> web.Response:
        _require_admin(request)
        res = await hub.run_telemetry_poll()
        return web.json_response(res)

    async def api_hunt_cdn(request: web.Request) -> web.Response:
        _require_admin(request)
        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            pass
        days_back = int(body.get("days_back", 2))
        days_forward = int(body.get("days_forward", 1))
        extra_ids = body.get("extra_ids") or []
        if isinstance(extra_ids, str):
            extra_ids = [x.strip() for x in extra_ids.split(",") if x.strip()]
        res = await hub.run_cdn_hunt(days_back=days_back, days_forward=days_forward, extra_ids=extra_ids)
        return web.json_response(res)

    async def api_full_scan(request: web.Request) -> web.Response:
        _require_admin(request)
        loc = await hub.run_local_sync()
        tel = await hub.run_telemetry_poll()
        cdn = await hub.run_cdn_hunt()
        return web.json_response({"local": loc, "telemetry": tel, "cdn": cdn})

    async def api_extract_client(request: web.Request) -> web.Response:
        _require_admin(request)
        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            pass
        bid = str(body.get("bucket_id") or "").strip()
        buckets = [bid] if bid else [b["bucket_id"] for b in db.list_cdn_buckets()[:2]]
        res = await hub.run_client_extract_batch(buckets)
        return web.json_response({"results": res})

    # ---------------- Pre-Release Leak Radar ----------------
    async def api_prerelease(request: web.Request) -> web.Response:
        buckets = db.list_cdn_buckets()
        gamedata = hub.local.gamedata_snapshot
        leaks = await asyncio.to_thread(collect_leaks, db, gamedata)
        groups = await asyncio.to_thread(group_probable_items, db, gamedata)
        gd_diffs = db.list_gamedata_diffs(limit=100)
        null_items = db.query_items(filter_mode="null", limit=200)["items"]
        cdn_assets = db.list_cdn_assets(only_200=True)
        return web.json_response({
            "buckets": buckets,
            "leaks": leaks,
            "leak_counts": count_leaks(leaks),
            "groups": groups,
            "gamedata_diffs": gd_diffs,
            "null_placeholders": null_items,
            "cdn_assets": cdn_assets[:200],
        })

    # ---------------- Items Explorer & Icon Streaming ----------------
    async def api_items(request: web.Request) -> web.Response:
        q = request.query.get("q", "").strip()
        filter_mode = request.query.get("filter", "all")
        texture = request.query.get("texture", "").strip()
        hide_seeds = request.query.get("hide_seeds", "0") in ("1", "true", "yes")
        limit = _query_limit(request, 60, 200)
        offset = max(int(request.query.get("offset", "0")), 0)
        res = db.query_items(
            q=q, filter_mode=filter_mode, texture=texture, limit=limit, offset=offset, hide_seeds=hide_seeds
        )
        res["stats"] = db.get_items_stats()
        return web.json_response(res)

    async def api_item_detail(request: web.Request) -> web.Response:
        iid = int(request.match_info["id"])
        item = db.get_item(iid)
        if not item:
            raise web.HTTPNotFound(text="Item not found")
        # Resolve recipe ingredients & linked ItemRenderer XML if present
        recipe_items = []
        for rid in (item.get("recipe_0", 0), item.get("recipe_1", 0)):
            if rid:
                ri = db.get_item(rid)
                if ri:
                    recipe_items.append({"id": ri["id"], "name": ri["name"], "rarity": ri["rarity"]})
        renderer_info = None
        rfile = item.get("renderer_file", "")
        if rfile:
            for r in hub.local.gamedata_snapshot.get("renderers", {}).get("ItemRenderers", []):
                if r["filename"].lower() == Path(rfile).name.lower():
                    renderer_info = r
                    break
        return web.json_response({
            "item": item,
            "recipe_items": recipe_items,
            "renderer_info": renderer_info,
            "obtain": infer_how_to_obtain(item, db, hub.local.gamedata_snapshot),
            "release_status": infer_release_status(item),
            "lifecycle": build_item_lifecycle(db, item),
        })

    async def api_item_recipe(request: web.Request) -> web.Response:
        iid = int(request.match_info["id"])
        res = await asyncio.to_thread(build_splice_tree, db, iid)
        if not res.get("ok"):
            raise web.HTTPNotFound(text="Item not found")
        return web.json_response(res)

    async def api_item_animate_gif(request: web.Request) -> web.Response:
        iid = int(request.match_info["id"])
        item = db.get_item(iid)
        if not item:
            raise web.HTTPNotFound(text="Item not found")

        def _load_sh(ref: str) -> Image.Image | None:
            p = hub.local.resolve_sheet_path(ref)
            return _load_decoded_sheet(p) if p else None

        rfile = item.get("renderer_file") or ""
        if rfile:
            rpath = hub.local.find_renderer_xml(rfile)
            if rpath:
                rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
                for sp in (rdata.get("sprites") or {}).values():
                    if sp.get("file"):
                        await hub.ensure_cdn_sheet(sp["file"])
                gif_res = await asyncio.to_thread(render_renderer_gif, rdata, _load_sh, 4, item.get("name", ""), item)
                if gif_res:
                    return web.Response(body=gif_res[0], content_type="image/gif", headers={"Cache-Control": "public, max-age=3600"})

        std = await asyncio.to_thread(render_standard_item_gif, item, _load_sh, 4)
        if std:
            return web.Response(body=std[0], content_type="image/gif", headers={"Cache-Control": "public, max-age=3600"})
        raise web.HTTPNotFound(text="No animation available for this item")

    async def api_item_showitem_gif(request: web.Request) -> web.Response:
        iid = int(request.match_info["id"])
        item = db.get_item(iid)
        if not item:
            raise web.HTTPNotFound(text="Item not found")

        def _load_sh(ref: str) -> Image.Image | None:
            p = hub.local.resolve_sheet_path(ref)
            return _load_decoded_sheet(p) if p else None

        # Ensure base avatar sheets + item texture + official player_*_icon sheet are available
        for base_ref in ("game/player_head.rttex", "game/player_eyes.rttex", "game/player_arm.rttex", "game/player_feet.rttex"):
            if hub.local.resolve_sheet_path(base_ref) is None:
                await hub.ensure_cdn_sheet(base_ref)
        tex = item.get("texture") or ""
        if tex:
            if hub.local.resolve_sheet_path(tex) is None:
                await hub.ensure_cdn_sheet(tex)
            stem = Path(tex).stem
            if stem.lower().startswith("player_") and not stem.lower().endswith("_icon"):
                ic_ref = f"game/{stem}_icon.rttex"
                if hub.local.resolve_sheet_path(ic_ref) is None:
                    await hub.ensure_cdn_sheet(ic_ref)

        rdata = None
        rfile = item.get("renderer_file") or ""
        if rfile:
            rpath = hub.local.find_renderer_xml(rfile)
            if rpath:
                rdata = await asyncio.to_thread(parse_item_renderer_full, rpath)
                for sp in (rdata.get("sprites") or {}).values():
                    if sp.get("file"):
                        await hub.ensure_cdn_sheet(sp["file"])

        # Resolve paired-seed splice recipe ingredients for blocks/items
        recipe_ings: list[tuple[str, Image.Image | None]] | None = None
        r0, r1 = int(item.get("recipe_0") or 0), int(item.get("recipe_1") or 0)
        if not (r0 and r1) and not item.get("is_seed"):
            seed_it = db.get_item(int(item["id"]) + 1)
            if seed_it and seed_it.get("is_seed"):
                r0, r1 = int(seed_it.get("recipe_0") or 0), int(seed_it.get("recipe_1") or 0)
        if r0 and r1:
            recipe_ings = []
            for rid in (r0, r1):
                ing = db.get_item(rid)
                if ing and ing.get("is_seed") and ing["name"].endswith(" Seed") and rid > 0:
                    parent = db.get_item(rid - 1)
                    if parent and parent["name"].lower() == ing["name"][:-5].lower():
                        ing = parent
                if ing:
                    if ing.get("texture") and hub.local.resolve_sheet_path(ing["texture"]) is None:
                        await hub.ensure_cdn_sheet(ing["texture"])
                    im_ing = await asyncio.to_thread(_load_official_icon, ing, _load_sh)
                    recipe_ings.append((ing["name"], im_ing))
                else:
                    recipe_ings.append((f"#{rid}", None))

        obtain = infer_how_to_obtain(item, db, hub.local.gamedata_snapshot)
        rel_st = infer_release_status(item)
        gif_bytes, _ = await asyncio.to_thread(
            render_showitem_sheet_gif, item, obtain, rel_st, _load_sh, rdata, recipe_ings, 12, 130,
            await weather_machine_frames(hub, item),
        )
        return web.Response(body=gif_bytes, content_type="image/gif", headers={"Cache-Control": "public, max-age=3600"})

    async def api_unlocks(request: web.Request) -> web.Response:
        days = min(max(int(request.query.get("days", "180")), 7), 365)
        cal = await asyncio.to_thread(scan_trade_lock_calendar, db, None, days, 7)
        return web.json_response({"unlocks": cal, "count": len(cal)})

    async def api_dossiers(request: web.Request) -> web.Response:
        limit = _query_limit(request, 12, 30)
        dos = await asyncio.to_thread(build_feature_dossiers, db, hub.local.gamedata_snapshot, limit)
        return web.json_response({"dossiers": dos, "count": len(dos)})

    async def api_telemetry_chart(request: web.Request) -> web.Response:
        png = await asyncio.to_thread(render_player_chart_png, db.telemetry_series(hours=24))
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "public, max-age=60"})

    async def api_item_icon(request: web.Request) -> web.Response:
        iid = int(request.match_info["id"])
        scale = min(max(int(request.query.get("scale", "3")), 1), 8)
        item = db.get_item(iid)
        if not item or not item.get("texture"):
            raise web.HTTPNotFound(text="No texture for item")
        tex_name = Path(item["texture"]).name
        tx, ty = int(item["texture_x"]), int(item["texture_y"])
        sheet_path = hub.local.resolve_sheet_path(tex_name)
        if not sheet_path:
            raise web.HTTPNotFound(text=f"Texture sheet not found: {tex_name}")

        def render() -> bytes:
            sheet_img = _load_decoded_sheet(sheet_path)
            cs = guess_cell_size(tex_name, sheet_img.width, sheet_img.height)
            crop = crop_sprite_cell(sheet_img, tx, ty, cell_size=cs, scale=scale)
            return image_to_png_bytes(crop)

        png = await asyncio.to_thread(render)
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    async def api_item_diffs(request: web.Request) -> web.Response:
        limit = _query_limit(request, 150, 500)
        return web.json_response({
            "diffs": db.list_item_diffs(limit=limit),
            "snapshots": db.list_snapshots(kind="items_dat", limit=20),
        })

    # ---------------- Sprite Sheets & Unmapped Radar ----------------
    async def api_sprite_sheets(request: web.Request) -> web.Response:
        return web.json_response({"sheets": hub.local.list_available_sheets()})

    async def api_sprite_sheet_png(request: web.Request) -> web.Response:
        name = Path(request.match_info["name"]).name
        if not name.endswith(".rttex"):
            name = name + ".rttex"
        prefer_cdn = request.query.get("source", "cdn") != "local"
        sheet_path = hub.local.resolve_sheet_path(name, prefer_cdn=prefer_cdn)
        if not sheet_path:
            raise web.HTTPNotFound(text=f"Sheet not found: {name}")

        def render() -> bytes:
            img = _load_decoded_sheet(sheet_path)
            return image_to_png_bytes(img)

        png = await asyncio.to_thread(render)
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "public, max-age=300"})

    async def api_sprite_cell_png(request: web.Request) -> web.Response:
        name = Path(request.match_info["name"]).name
        if not name.endswith(".rttex"):
            name = name + ".rttex"
        tx = int(request.match_info["tx"])
        ty = int(request.match_info["ty"])
        scale = min(max(int(request.query.get("scale", "4")), 1), 8)
        prefer_cdn = request.query.get("source", "cdn") != "local"
        sheet_path = hub.local.resolve_sheet_path(name, prefer_cdn=prefer_cdn)
        if not sheet_path:
            raise web.HTTPNotFound(text=f"Sheet not found: {name}")

        def render() -> bytes:
            img = _load_decoded_sheet(sheet_path)
            cs = guess_cell_size(name, img.width, img.height)
            crop = crop_sprite_cell(img, tx, ty, cell_size=cs, scale=scale)
            return image_to_png_bytes(crop)

        png = await asyncio.to_thread(render)
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "public, max-age=300"})

    async def api_sprite_sheet_audit(request: web.Request) -> web.Response:
        name = Path(request.match_info["name"]).name
        if not name.endswith(".rttex"):
            name = name + ".rttex"
        prefer_cdn = request.query.get("source", "cdn") != "local"
        sheet_path = hub.local.resolve_sheet_path(name, prefer_cdn=prefer_cdn)
        if not sheet_path:
            raise web.HTTPNotFound(text=f"Sheet not found: {name}")
        if not hub.local.items_bundle:
            raise web.HTTPBadRequest(text="items.dat not indexed yet")

        rep = await asyncio.to_thread(
            scan_unmapped_sprites,
            name,
            sheet_path.read_bytes(),
            hub.local.items_bundle,
            cfg.renders_dir,
            None,
            12,
            False,
        )
        rep["source_path"] = str(sheet_path)
        return web.json_response(rep)

    async def api_sprite_diffs(request: web.Request) -> web.Response:
        cls = request.query.get("classification") or None
        sheet = request.query.get("sheet") or None
        return web.json_response({"diffs": db.list_sprite_diffs(classification=cls, sheet_name=sheet, limit=300)})

    # ---------------- GameData & Features / Code ----------------
    async def api_gamedata(request: web.Request) -> web.Response:
        gd = hub.local.gamedata_snapshot
        tribute = db.get_latest_tribute()
        return web.json_response({
            "counts": gd.get("counts", {}),
            "configs": gd.get("configs", {}),
            "renderers": gd.get("renderers", {}),
            "buffs": gd.get("buffs", []),
            "battle_pets": gd.get("battle_pets", []),
            "localization": gd.get("localization", {}),
            "chat_filter": gd.get("chat_filter", {}),
            "ui_screens": gd.get("ui_screens", []),
            "iap_packs": gd.get("iap_packs", []),
            "currencies": gd.get("currencies"),
            "tribute": tribute,
            "diffs": db.list_gamedata_diffs(limit=100),
        })

    async def api_features(request: web.Request) -> web.Response:
        gd = hub.local.gamedata_snapshot
        configs = gd.get("configs", {})
        ui_screens = gd.get("ui_screens", [])
        # Aggregate unique C++ RmlUi data-models across all screens
        model_map: dict[str, dict[str, Any]] = {}
        for sc in ui_screens:
            for m in sc.get("data_models", []):
                entry = model_map.setdefault(
                    m, {"model": m, "screens": [], "events": set(), "bindings": set(), "loc_keys": set()}
                )
                entry["screens"].append(sc["path"])
                entry["events"].update(sc.get("event_handlers", []))
                entry["bindings"].update(sc.get("bindings", []))
                entry["loc_keys"].update(sc.get("localization_keys", []))

        models_list = [
            {
                "model": v["model"],
                "screens": sorted(set(v["screens"])),
                "events": sorted(v["events"]),
                "bindings": sorted(v["bindings"])[:40],
                "loc_keys": sorted(v["loc_keys"]),
            }
            for v in sorted(model_map.values(), key=lambda x: x["model"])
        ]

        return web.json_response({
            "configs": configs,
            "ui_screens": ui_screens,
            "cpp_models": models_list,
            "binary_reports": db.list_binary_reports(limit=15),
            "gamedata_diffs": db.list_gamedata_diffs(limit=60),
        })

    # ---------------- Telemetry ----------------
    async def api_telemetry(request: web.Request) -> web.Response:
        return web.json_response({
            "latest": db.get_latest_telemetry(),
            "history": db.telemetry_series(hours=24),
            "health": hub.health.report(hub.disabled_sources()),
        })

    def _version_param(request: web.Request, name: str) -> int | None:
        raw = request.query.get(name, "")
        if raw and not raw.isdigit():
            raise web.HTTPBadRequest(text=f"{name} must be a version id")
        return int(raw) if raw else None

    async def api_versions(request: web.Request) -> web.Response:
        return web.json_response({"versions": await asyncio.to_thread(list_versions, cfg, db)})

    async def api_compare_versions(request: web.Request) -> web.Response:
        old, new = _version_param(request, "old"), _version_param(request, "new")
        if old is None or new is None:
            raise web.HTTPBadRequest(text="Pass both old and new version ids")
        try:
            return web.json_response(await asyncio.to_thread(compare_versions, cfg, db, old, new))
        except UnknownVersion as exc:
            raise web.HTTPNotFound(text=str(exc))

    async def _recap(request: web.Request) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(build_recap, cfg, db, hub.local.gamedata_snapshot, _version_param(request, "version"))
        except UnknownVersion as exc:
            raise web.HTTPNotFound(text=str(exc))

    async def api_recap(request: web.Request) -> web.Response:
        recap = await _recap(request)
        items = [{k: v for k, v in item.items() if k != "item"} for item in recap["items"]]
        return web.json_response({**recap, "items": items, "summary": recap_summary(recap)})

    async def api_recap_image(request: web.Request) -> web.Response:
        png = await recap_image(hub, await _recap(request))
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "public, max-age=300"})

    async def api_recap_markdown(request: web.Request) -> web.Response:
        return web.Response(text=recap_markdown(await _recap(request)), content_type="text/markdown")

    preview_lock = asyncio.Lock()

    async def api_renderer_preview(request: web.Request) -> web.Response:
        category, name = request.match_info["category"], request.match_info["name"]
        path = hub.local.find_renderer_xml(f"{category}/{name}") if category in RENDERER_CATEGORIES else None
        if path is None:
            raise web.HTTPNotFound(text="Unknown renderer")
        folder = cfg.renders_dir / "previews"
        stem = f"{category}_{path.stem}"
        fresh = f"{stem}_{path.stat().st_mtime_ns}"
        async with preview_lock:
            cached = next(folder.glob(f"{fresh}.*"), None)
            if cached is None:
                try:
                    preview = await renderer_preview(hub, path)
                except Exception:
                    log.exception("renderer preview failed for %s", path)
                    preview = None
                if preview is None:
                    raise web.HTTPNotFound(text="This renderer has no drawable artwork")
                folder.mkdir(parents=True, exist_ok=True)
                for outdated in folder.glob(f"{stem}_[0-9]*.*"):
                    outdated.unlink(missing_ok=True)
                cached = folder / f"{fresh}.{preview[1].split('/')[1]}"
                cached.write_bytes(preview[0])
        return web.Response(
            body=await asyncio.to_thread(cached.read_bytes),
            content_type=f"image/{cached.suffix[1:]}",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    async def api_storage(request: web.Request) -> web.Response:
        return web.json_response(await asyncio.to_thread(storage_report, cfg, db))

    async def api_run_maintenance(request: web.Request) -> web.Response:
        _require_admin(request)
        return web.json_response(await asyncio.to_thread(run_maintenance, cfg, db))

    # ---------------- Diff Studio (Upload & Compare Anything!) ----------------
    async def api_diff_items_upload(request: web.Request) -> web.Response:
        _require_admin(request)
        reader = await request.multipart()
        files: dict[str, bytes] = {}
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name in ("old", "new"):
                files[part.name] = await part.read(decode=False)
        if "old" not in files or "new" not in files:
            raise web.HTTPBadRequest(text="Provide both 'old' and 'new' items.dat multipart fields")
        old_b = await asyncio.to_thread(parse_items_dat_bytes, files["old"])
        new_b = await asyncio.to_thread(parse_items_dat_bytes, files["new"])
        diff = await asyncio.to_thread(diff_items_dat, old_b, new_b)
        return web.json_response(diff)

    async def api_diff_rttex_upload(request: web.Request) -> web.Response:
        _require_admin(request)
        reader = await request.multipart()
        files: dict[str, bytes] = {}
        sheet_name = "uploaded_sheet.rttex"
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name in ("old", "new"):
                files[part.name] = await part.read(decode=False)
                if part.name == "new" and part.filename:
                    sheet_name = part.filename
            elif part.name == "sheet_name":
                sheet_name = (await part.text()).strip() or sheet_name
        if "old" not in files or "new" not in files:
            raise web.HTTPBadRequest(text="Provide both 'old' and 'new' .rttex multipart fields")
        diff = await asyncio.to_thread(
            diff_rttex_sheets,
            sheet_name,
            files["old"],
            files["new"],
            cfg.renders_dir,
            hub.local.items_bundle,
            None,
            4,
            True,
        )
        return web.json_response(diff)

    async def api_diff_binary_upload(request: web.Request) -> web.Response:
        _require_admin(request)
        reader = await request.multipart()
        files: dict[str, tuple[str, bytes]] = {}
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name in ("old", "new"):
                files[part.name] = (part.filename or f"{part.name}.bin", await part.read(decode=False))
        if "old" not in files or "new" not in files:
            raise web.HTTPBadRequest(text="Provide both 'old' and 'new' binary/APK multipart fields")
        old_rep = await asyncio.to_thread(analyze_binary_bytes, files["old"][1], files["old"][0])
        new_rep = await asyncio.to_thread(analyze_binary_bytes, files["new"][1], files["new"][0])
        diff = await asyncio.to_thread(diff_binaries, old_rep, new_rep)
        return web.json_response({"old": old_rep, "new": new_rep, "diff": diff})

    async def api_diff_gamedata_paths(request: web.Request) -> web.Response:
        _require_admin(request)
        body = await request.json()
        old_p = Path(body.get("old_dir", ""))
        new_p = Path(body.get("new_dir", ""))
        if not old_p.is_dir() or not new_p.is_dir():
            raise web.HTTPBadRequest(text="Both old_dir and new_dir must be existing directories")
        diff = await asyncio.to_thread(diff_gamedata_dirs, old_p, new_p)
        return web.json_response(diff)

    # ---------------- Settings, Webhooks & Changelog Export ----------------
    editable_defaults: dict[str, Any] = {
        "watch_local_enabled": True,
        "watch_telemetry_enabled": True,
        "watch_cdn_enabled": True,
        "local_watch_interval_s": cfg.local_watch_interval_s,
        "telemetry_interval_s": cfg.telemetry_interval_s,
        "cdn_hunt_interval_s": cfg.cdn_hunt_interval_s,
        "discord_webhook_url": "",
        "generic_webhook_url": "",
        "webhook_severities": ["LEAK", "CRITICAL", "FEATURE", "UPDATE"],
        "custom_cdn_buckets": [],
        **MAINTENANCE_DEFAULTS,
    }

    async def api_get_settings(request: web.Request) -> web.Response:
        saved = db.get_all_settings()
        settings = {k: saved.get(k, default) for k, default in editable_defaults.items()}
        if cfg.ingest_key:
            for secret in ("discord_webhook_url", "generic_webhook_url"):
                settings[secret] = MASKED_SECRET if settings[secret] else ""
        return web.json_response({"settings": settings, "scan_status": hub.scan_status, "read_only": bool(cfg.ingest_key)})

    async def api_set_settings(request: web.Request) -> web.Response:
        _require_admin(request)
        body = await request.json()
        for k, v in body.items():
            if k in editable_defaults and v != MASKED_SECRET:
                db.set_setting(k, v)
        return await api_get_settings(request)

    async def api_test_webhook(request: web.Request) -> web.Response:
        _require_admin(request)
        body = await request.json()
        url = body.get("discord_webhook_url")
        if not url or url == MASKED_SECRET:
            url = db.get_setting("discord_webhook_url", "")
        test_evt = {
            "severity": "LEAK",
            "category": "TEST",
            "title": "GTDumper Radar Connected!",
            "summary": "Live pre-release item alerts, Akamai CDN discoveries & feature diffs will arrive here.",
            "payload": {"status": "online", "items_indexed": db.get_items_stats()["total"]},
        }
        ok, msg = await send_discord_webhook(url, test_evt)
        return web.json_response({"ok": ok, "message": msg})

    async def api_export_changelog(request: web.Request) -> web.Response:
        tel = db.get_latest_telemetry() or {}
        ios_v = tel.get("stores", {}).get("ios", {}).get("version", "?")
        win_b = tel.get("stores", {}).get("windows", {}).get("cdn_bucket", "?")
        buckets = db.list_cdn_buckets()
        leaks = await asyncio.to_thread(collect_leaks, db, hub.local.gamedata_snapshot)
        unrel = filter_leaks(leaks, status="UNRELEASED", kind="SPRITE")
        gd_diffs = db.list_gamedata_diffs(limit=50)
        item_diffs = db.list_item_diffs(limit=50)

        lines = [
            f"# GTDumper Intelligence Report ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})",
            "",
            f"- **iOS App Store Version:** `v{ios_v}`",
            f"- **Live Windows CDN Bucket:** `{win_b}`",
            f"- **Discovered CDN Buckets:** `{len(buckets)}` ({', '.join(b['bucket_id'] for b in buckets)})",
            f"- **Indexed `items.dat`:** `{db.get_items_stats()['total']:,}` items (`{db.get_items_stats()['null_placeholders']}` reserved `null_item` slots)",
            "",
            f"## Unreleased Pre-Release Sprites Detected ({len(unrel)})",
        ]
        for u in unrel[:60]:
            lines.append(
                f"- `{u['sheet_name']}` cell `({u['tx']}, {u['ty']})` — {u['new_pixels']} px artwork (bucket `{u['bucket_id']}`)"
            )
        lines.append("")
        lines.append(f"## GameData & Feature Changes ({len(gd_diffs)})")
        for g in gd_diffs[:40]:
            lines.append(f"- **[{g['category']}]** `{g['asset_path']}` — {g['summary']}")
        lines.append("")
        lines.append(f"## Item Database Mutations ({len(item_diffs)})")
        for it in item_diffs[:40]:
            lines.append(f"- **[{it['change_type']}]** `#{it['item_id']}` **{it['item_name']}**")

        return web.Response(text="\n".join(lines), content_type="text/markdown")

    # Register all routes
    app.router.add_get("/api/overview", api_overview)
    app.router.add_get("/api/events", api_events)
    app.router.add_get("/ws/events", ws_events)

    app.router.add_post("/api/actions/sync-local", api_sync_local)
    app.router.add_post("/api/actions/poll-telemetry", api_poll_telemetry)
    app.router.add_post("/api/actions/hunt-cdn", api_hunt_cdn)
    app.router.add_post("/api/actions/full-scan", api_full_scan)
    app.router.add_post("/api/actions/extract-client", api_extract_client)

    app.router.add_get("/api/prerelease", api_prerelease)
    app.router.add_get("/api/items", api_items)
    app.router.add_get("/api/items/{id:\\d+}", api_item_detail)
    app.router.add_get("/api/items/{id:\\d+}/recipe", api_item_recipe)
    app.router.add_get("/api/items/{id:\\d+}/icon.png", api_item_icon)
    app.router.add_get("/api/items/{id:\\d+}/animate.gif", api_item_animate_gif)
    app.router.add_get("/api/items/{id:\\d+}/showitem.gif", api_item_showitem_gif)
    app.router.add_get("/api/item-diffs", api_item_diffs)
    app.router.add_get("/api/unlocks", api_unlocks)
    app.router.add_get("/api/dossiers", api_dossiers)
    app.router.add_get("/api/telemetry/chart.png", api_telemetry_chart)

    app.router.add_get("/api/sprites/sheets", api_sprite_sheets)
    app.router.add_get("/api/sprites/sheet/{name}.png", api_sprite_sheet_png)
    app.router.add_get("/api/sprites/sheet/{name}/audit", api_sprite_sheet_audit)
    app.router.add_get("/api/sprites/cell/{name}/{tx:\\d+}/{ty:\\d+}.png", api_sprite_cell_png)
    app.router.add_get("/api/sprites/diffs", api_sprite_diffs)

    app.router.add_get("/api/gamedata", api_gamedata)
    app.router.add_get("/api/features", api_features)
    app.router.add_get("/api/telemetry", api_telemetry)
    app.router.add_get("/api/versions", api_versions)
    app.router.add_get("/api/versions/compare", api_compare_versions)
    app.router.add_get("/api/recap", api_recap)
    app.router.add_get("/api/recap.png", api_recap_image)
    app.router.add_get("/api/recap.md", api_recap_markdown)
    app.router.add_get("/api/renderers/{category}/{name}/preview", api_renderer_preview)
    app.router.add_get("/api/storage", api_storage)
    app.router.add_post("/api/actions/maintenance", api_run_maintenance)

    app.router.add_post("/api/ingest/items-dat", api_ingest_items_dat)
    app.router.add_post("/api/ingest/cache-bundle", api_ingest_cache_bundle)
    app.router.add_post("/api/ingest/telemetry", api_ingest_telemetry)
    app.router.add_post("/api/diff/items", api_diff_items_upload)
    app.router.add_post("/api/diff/rttex", api_diff_rttex_upload)
    app.router.add_post("/api/diff/binary", api_diff_binary_upload)
    app.router.add_post("/api/diff/gamedata-paths", api_diff_gamedata_paths)

    app.router.add_get("/api/settings", api_get_settings)
    app.router.add_post("/api/settings", api_set_settings)
    app.router.add_post("/api/webhooks/test", api_test_webhook)
    app.router.add_get("/api/export/changelog", api_export_changelog)

    # Serve rendered PNGs (diffs, heatmaps, side-by-sides)
    cfg.ensure_dirs()
    app.router.add_static("/renders", path=str(cfg.renders_dir), name="renders")
