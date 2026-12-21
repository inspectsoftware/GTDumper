"""Central Intelligence Coordinator: background monitors, event bus, WebSocket fan-out & webhooks."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Coroutine

from aiohttp import ClientSession, ClientTimeout, web

from ..alerts.discord_bot import DiscordBot
from ..alerts.intelligence_tools import check_due_unlock_alerts
from ..alerts.leaks import LEAK_CLASSES, first_sightings, leak_kind
from ..alerts.previews import recap_image
from ..alerts.recap import POSTED_SETTING, build_recap, due_recap, recap_summary
from ..alerts.webhooks import send_discord_webhook, send_generic_webhook
from ..config import Config
from ..db import Database
from ..maintenance import is_due, run_maintenance
from .cdn_hunter import hunt_cdn_buckets, scan_bucket_assets_and_diff
from .client_extractor import sync_bucket_client_baseline
from .health import HealthMonitor, telemetry_succeeded
from .local_watcher import LocalGrowtopiaEngine
from .telemetry import collect_full_telemetry, diff_telemetry, merge_telemetry_fallback

log = logging.getLogger("gtdumper.scheduler")


class IntelligenceHub:
    """Orchestrates all trackers, manages live WebSocket subscribers, and fires alerts."""

    def __init__(self, config: Config, db: Database) -> None:
        self.config = config
        self.db = db
        self.local = LocalGrowtopiaEngine(config, db)
        self.health = HealthMonitor(db)
        self._cache_lock = asyncio.Lock()
        self.ws_clients: set[web.WebSocketResponse] = set()
        self._tasks: list[asyncio.Task[Any]] = []
        self._webhook_locks = {"discord": asyncio.Lock(), "generic": asyncio.Lock()}
        self._webhook_tasks: set[asyncio.Task[None]] = set()
        self._running = False
        self.scan_status: dict[str, Any] = {
            "telemetry_running": False,
            "cdn_hunt_running": False,
            "local_sync_running": False,
            "client_extract_running": False,
            "last_telemetry_at": 0.0,
            "last_cdn_hunt_at": 0.0,
            "last_local_sync_at": 0.0,
            "last_client_extract_at": 0.0,
        }

    # ---------------- Event Bus & Webhooks ----------------
    async def emit_event(
        self,
        severity: str,
        category: str,
        title: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        image_path: Path | None = None,
        notify_webhooks: bool = True,
    ) -> dict[str, Any]:
        evt = self.db.add_event(severity, category, title, summary, payload)
        await self.broadcast({"type": "event", "data": evt})

        if notify_webhooks:
            allowed_sevs = self.db.get_setting("webhook_severities", ["LEAK", "CRITICAL", "FEATURE", "UPDATE"])
            if severity in allowed_sevs:
                discord_url = self.db.get_setting("discord_webhook_url", "")
                if discord_url:
                    self._deliver_in_order("discord", send_discord_webhook(discord_url, evt, image_path=image_path))
                generic_url = self.db.get_setting("generic_webhook_url", "")
                if generic_url:
                    self._deliver_in_order("generic", send_generic_webhook(generic_url, evt))
        return evt

    def _deliver_in_order(self, target: str, delivery: Coroutine[Any, Any, tuple[bool, str]]) -> None:
        async def run() -> None:
            async with self._webhook_locks[target]:
                ok, message = await delivery
            if not ok:
                log.warning("%s webhook delivery failed: %s", target, message)

        task = asyncio.create_task(run())
        self._webhook_tasks.add(task)
        task.add_done_callback(self._webhook_tasks.discard)

    async def broadcast(self, message: dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        raw = json.dumps(message)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_str(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    # ---------------- Scan Actions ----------------
    async def run_local_sync(self) -> dict[str, Any]:
        if self.scan_status["local_sync_running"]:
            return {"ok": True, "skipped": True}
        self.scan_status["local_sync_running"] = True
        try:
            res = await asyncio.to_thread(self.local.sync_local)
            self.scan_status["last_local_sync_at"] = time.time()
            for a in res.get("alerts", []):
                await self.emit_event(
                    a["severity"], a["category"], a["title"], a["summary"], a.get("payload")
                )
            await self.broadcast({"type": "status", "data": self.scan_status})
            return res
        finally:
            self.scan_status["local_sync_running"] = False

    async def ensure_cdn_sheet(self, sheet_ref: str) -> Path | None:
        """Resolve a `.rttex` sheet locally or fetch it on-demand from known Akamai CDN buckets (preserving subdirs)."""
        rel = sheet_ref.strip().replace("\\", "/").lstrip("/")
        if rel.lower().startswith("cache/"):
            rel = rel[6:]
        if not rel.lower().endswith(".rttex"):
            rel += ".rttex"
        found = self.local.resolve_sheet_path(rel)
        if found is not None:
            return found
        clean = Path(rel).name
        cands = list(dict.fromkeys(([f"cache/{rel}"] if "/" in rel else []) + [f"cache/game/{clean}"] + ([f"cache/game/pets/{clean}"] if clean.startswith("p_") else [])))
        buckets = [b["bucket_id"] for b in self.db.list_cdn_buckets()]
        if not buckets:
            return None
        async with ClientSession(timeout=ClientTimeout(total=20)) as sess:
            for bid in buckets:
                for cpath in cands:
                    url = f"https://ubistatic-a.akamaihd.net/0098/{bid}/{cpath}"
                    try:
                        async with sess.get(url, headers={"User-Agent": self.config.user_agent}) as resp:
                            if resp.status != 200:
                                continue
                            target = self.config.snapshots_dir / "cdn" / bid / cpath
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(await resp.read())
                            return target
                    except Exception:
                        continue
        return None

    async def ingest_items_upload(self, data: bytes) -> list[dict[str, Any]]:
        path = self.config.snapshots_dir / "uploads" / "items_upload.dat"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        alerts = await asyncio.to_thread(self.local.ingest_items_dat, path, "discord_upload")
        for a in alerts:
            await self.emit_event(a["severity"], a["category"], a["title"], a["summary"], a.get("payload"))
        return alerts

    async def emit_alerts(self, alerts: list[dict[str, Any]]) -> None:
        for a in alerts:
            await self.emit_event(a["severity"], a["category"], a["title"], a["summary"], a.get("payload"))

    async def ingest_cache_upload(self, zip_bytes: bytes) -> dict[str, Any]:
        self.health.mark_ok("pusher")
        async with self._cache_lock:
            res = await asyncio.to_thread(self.local.ingest_cache_bundle, zip_bytes)
        await self.emit_alerts(res["alerts"])
        return {**res, "alerts": [a["title"] for a in res["alerts"]]}

    async def post_due_recap(self) -> bool:
        due = await asyncio.to_thread(due_recap, self.config, self.db)
        if not due:
            return False
        recap = await asyncio.to_thread(build_recap, self.config, self.db, self.local.gamedata_snapshot, *due)
        image = Path("recaps") / f"update_{recap['snapshot_id']}.png"
        target = self.config.renders_dir / image
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(await recap_image(self, recap))
        payload = {
            "snapshot_id": recap["snapshot_id"],
            "previous_snapshot_id": recap["previous_snapshot_id"],
            "image": image.as_posix(),
        }
        self.db.set_setting(POSTED_SETTING, recap["snapshot_id"])
        await self.emit_event("UPDATE", "UPDATE_RECAP", recap["title"], recap_summary(recap), payload, image_path=target)
        return True

    def disabled_sources(self) -> set[str]:
        toggles = {"telemetry": "watch_telemetry_enabled", "cdn": "watch_cdn_enabled"}
        return {source for source, setting in toggles.items() if not self.db.get_setting(setting, True)}

    async def check_health(self) -> None:
        await self.emit_alerts(self.health.check(self.disabled_sources()))

    async def ingest_telemetry_push(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Ingest a live telemetry snapshot pushed from a residential client (bypasses Cloudflare datacenter blocks)."""
        self.health.mark_ok("pusher")
        if telemetry_succeeded(snapshot):
            self.health.mark_ok("telemetry")
        prev = self.db.get_latest_telemetry()
        curr = merge_telemetry_fallback(prev, snapshot)
        curr["captured_at"] = float(curr.get("captured_at") or time.time())
        self.db.record_telemetry(curr)
        self.scan_status["last_telemetry_at"] = time.time()

        win = curr.get("stores", {}).get("windows", {})
        if win.get("cdn_bucket"):
            self.db.upsert_cdn_bucket(
                bucket_id=win["cdn_bucket"],
                base_url=win.get("cdn_base_url", ""),
                status="LIVE_INSTALLER",
                is_live_installer=True,
                installer_size=win.get("content_length", 0),
                installer_last_modified=win.get("last_modified", ""),
            )

        alerts = diff_telemetry(prev, curr)
        for a in alerts:
            await self.emit_event(a["severity"], a["category"], a["title"], a["summary"], a.get("payload"))
        await self.broadcast({"type": "telemetry", "data": curr})
        return {"ok": True, "online_user": (curr.get("detail") or {}).get("online_user", 0), "alerts": len(alerts)}

    async def run_telemetry_poll(self) -> dict[str, Any]:
        if self.scan_status["telemetry_running"]:
            return {"ok": True, "skipped": True}
        self.scan_status["telemetry_running"] = True
        try:
            prev = self.db.get_latest_telemetry()
            raw_curr = await collect_full_telemetry(self.config)
            if telemetry_succeeded(raw_curr):
                self.health.mark_ok("telemetry")
            curr = merge_telemetry_fallback(prev, raw_curr)
            alerts = diff_telemetry(prev, curr)
            got_fresh_players = bool((raw_curr.get("detail") or {}).get("ok")) and int((raw_curr.get("detail") or {}).get("online_user") or 0) > 0
            if got_fresh_players or alerts or not prev or not (prev.get("detail") or {}).get("online_user"):
                self.db.record_telemetry(curr)
            self.scan_status["last_telemetry_at"] = time.time()

            # Ensure live installer CDN bucket is registered
            win = curr.get("stores", {}).get("windows", {})
            if win.get("cdn_bucket"):
                self.db.upsert_cdn_bucket(
                    bucket_id=win["cdn_bucket"],
                    base_url=win.get("cdn_base_url", ""),
                    status="LIVE_INSTALLER",
                    is_live_installer=True,
                    installer_size=win.get("content_length", 0),
                    installer_last_modified=win.get("last_modified", ""),
                )

            for a in alerts:
                await self.emit_event(
                    a["severity"], a["category"], a["title"], a["summary"], a.get("payload")
                )
            await self.broadcast({"type": "telemetry", "data": curr})
            return curr
        finally:
            self.scan_status["telemetry_running"] = False

    async def run_cdn_hunt(
        self,
        days_back: int = 2,
        days_forward: int = 1,
        extra_ids: list[str] | None = None,
        scan_assets: bool = True,
    ) -> dict[str, Any]:
        if self.scan_status["cdn_hunt_running"]:
            return {"ok": True, "skipped": True}
        self.scan_status["cdn_hunt_running"] = True
        try:
            tel = self.db.get_latest_telemetry()
            live_bucket = (tel or {}).get("stores", {}).get("windows", {}).get("cdn_bucket", "")
            saved_extra = self.db.get_setting("custom_cdn_buckets", [])
            known_buckets = [b["bucket_id"] for b in self.db.list_cdn_buckets()[:4]]
            merged_extra = list(
                dict.fromkeys((extra_ids or []) + (saved_extra if isinstance(saved_extra, list) else []) + known_buckets)
            )

            hunt = await hunt_cdn_buckets(
                self.config,
                self.db,
                live_bucket=live_bucket,
                days_back=days_back,
                days_forward=days_forward,
                extra_ids=merged_extra,
            )

            if hunt.get("discovered"):
                self.health.mark_ok("cdn")

            for nb in hunt.get("new_buckets", []):
                sev = "LEAK" if nb["status"] == "UNANNOUNCED_STAGING" else "UPDATE"
                await self.emit_event(
                    sev,
                    "CDN_BUCKET",
                    f"Discovered CDN Bucket {nb['bucket_id']} ({nb['status']})",
                    f"Anchor Last-Modified: {nb.get('anchor_last_modified', 'unknown')} | URL: {nb['base_url']}",
                    nb,
                )

            asset_reports: list[dict[str, Any]] = []
            if scan_assets:
                for b in hunt.get("discovered", []):
                    rep = await scan_bucket_assets_and_diff(
                        self.config,
                        self.db,
                        bucket_id=b["bucket_id"],
                        items_bundle=self.local.items_bundle,
                    )
                    asset_reports.append(rep)

                    # Emit alerts for N+1 brand new sprite sheets!
                    for nsheet in rep.get("new_n_plus_1_sheets", []):
                        await self.emit_event(
                            "LEAK",
                            "PRE_RELEASE_SHEET",
                            f"New Unseen Sprite Sheet on CDN: {Path(nsheet['asset_path']).name}",
                            f"Bucket {b['bucket_id']} hosts {nsheet['asset_path']} ({nsheet['content_length']:,} bytes)!",
                            nsheet,
                        )

                    # Emit consolidated or individual leak alerts for pre-release sprite & store banner diffs!
                    new_cells = first_sightings(self.db, rep.get("new_sprite_diffs", []))
                    unreleased = [
                        c for c in new_cells if c["classification"] in LEAK_CLASSES and leak_kind(c["sheet_name"]) != "PARTICLE"
                    ]
                    other_sprites = [c for c in new_cells if c["classification"] not in LEAK_CLASSES]
                    if unreleased:
                        sample = unreleased[0]
                        img_p = (self.config.renders_dir / sample["side_by_side_png"]) if sample.get("side_by_side_png") else None
                        sheets_str = ", ".join(sorted({c["sheet_name"] for c in unreleased}))
                        banner_cnt = sum(1 for c in unreleased if c["classification"] == "STORE_BANNER_LEAK")
                        lbl = "Store Banner / Unreleased Sprite(s)" if banner_cnt else "Unreleased Pre-Release Sprite(s)"
                        await self.emit_event(
                            "LEAK",
                            "PRE_RELEASE_ITEM",
                            f"{len(unreleased)} {lbl} Detected!",
                            f"Detected on CDN bucket {b['bucket_id']} across {sheets_str}.",
                            {"bucket_id": b["bucket_id"], "count": len(unreleased), "sheets": sheets_str, "store_banners": banner_cnt},
                            image_path=img_p,
                        )
                    if other_sprites:
                        sheets_str = ", ".join(sorted({c["sheet_name"] for c in other_sprites}))
                        await self.emit_event(
                            "UPDATE",
                            "SPRITE_UPDATE",
                            f"{len(other_sprites)} Sprite Cell(s) Modified on CDN",
                            f"Bucket {b['bucket_id']} updated sprite cells in {sheets_str}.",
                            {"bucket_id": b["bucket_id"], "count": len(other_sprites), "sheets": sheets_str},
                        )

                    for gd in rep.get("new_gamedata_diffs", []):
                        await self.emit_event(
                            "FEATURE",
                            "GAMEDATA",
                            f"CDN GameData Changed: {Path(gd['asset_path']).name}",
                            gd["summary"],
                            {"bucket_id": b["bucket_id"], "category": gd["category"], "path": gd["asset_path"]},
                        )

            self.scan_status["last_cdn_hunt_at"] = time.time()
            result = {"hunt": hunt, "asset_reports": asset_reports}
            await self.broadcast({"type": "cdn_hunt", "data": result})

            # On Railway Pro (AUTO_EXTRACT_CLIENTS=1), extract full client DMG/NSIS baselines asynchronously
            if self.config.auto_extract_clients and not self.scan_status["client_extract_running"]:
                buckets_for_extract = [b["bucket_id"] for b in hunt.get("discovered", [])]
                if live_bucket and live_bucket not in buckets_for_extract:
                    buckets_for_extract.insert(0, live_bucket)
                for b in self.db.list_cdn_buckets()[:3]:
                    if b["bucket_id"] not in buckets_for_extract:
                        buckets_for_extract.append(b["bucket_id"])
                if buckets_for_extract:
                    asyncio.create_task(self.run_client_extract_batch(buckets_for_extract))

            return result
        finally:
            self.scan_status["cdn_hunt_running"] = False

    async def run_client_extract_batch(self, bucket_ids: list[str]) -> list[dict[str, Any]]:
        if self.scan_status["client_extract_running"]:
            return []
        self.scan_status["client_extract_running"] = True
        results: list[dict[str, Any]] = []
        try:
            for bid in bucket_ids:
                res = await sync_bucket_client_baseline(
                    self.config,
                    self.db,
                    bid,
                    items_bundle=self.local.items_bundle,
                )
                results.append(res)
                if res.get("ok") and not res.get("skipped"):
                    self.scan_status["last_client_extract_at"] = time.time()
                    await self.run_local_sync()
                    for a in res.get("alerts") or []:
                        await self.emit_event(
                            a["severity"], a["category"], a["title"], a["summary"], a.get("payload")
                        )
            return results
        finally:
            self.scan_status["client_extract_running"] = False

    # ---------------- Background Loops ----------------
    async def start_background_monitors(self) -> None:
        if self._running:
            return
        self._running = True

        async def loop_local() -> None:
            while self._running:
                if self.db.get_setting("watch_local_enabled", True):
                    try:
                        await self.run_local_sync()
                    except Exception:
                        log.exception("local sync failed")
                interval = int(self.db.get_setting("local_watch_interval_s", self.config.local_watch_interval_s))
                await asyncio.sleep(max(10, interval))

        async def loop_telemetry() -> None:
            while self._running:
                if self.db.get_setting("watch_telemetry_enabled", True):
                    try:
                        await self.run_telemetry_poll()
                    except Exception:
                        log.exception("telemetry poll failed")
                interval = int(self.db.get_setting("telemetry_interval_s", self.config.telemetry_interval_s))
                await asyncio.sleep(max(30, interval))

        async def loop_cdn() -> None:
            await asyncio.sleep(3)  # let initial local sync + telemetry populate first
            while self._running:
                if self.db.get_setting("watch_cdn_enabled", True):
                    try:
                        await self.run_cdn_hunt()
                    except Exception:
                        log.exception("CDN hunt failed")
                interval = int(self.db.get_setting("cdn_hunt_interval_s", self.config.cdn_hunt_interval_s))
                await asyncio.sleep(max(60, interval))

        async def loop_unlocks() -> None:
            await asyncio.sleep(15)
            while self._running:
                try:
                    due = await asyncio.to_thread(check_due_unlock_alerts, self.db)
                    for entry in due:
                        ms = entry["milestone"]
                        if ms == "LIVE":
                            title = f"TRADE-LOCK EXPIRED: {entry['name']} is NOW TRADEABLE!"
                            summary = f"#{entry['item_id']} {entry['name']} unlocked today ({entry['unlock_date']})."
                        elif ms == "24H":
                            title = f"24h Trade Unlock: {entry['name']} unlocks TOMORROW!"
                            summary = f"#{entry['item_id']} {entry['name']} becomes tradeable on {entry['unlock_date']}."
                        else:
                            title = f"7-Day Trade Unlock: {entry['name']} unlocks in 7 days"
                            summary = f"#{entry['item_id']} {entry['name']} becomes tradeable on {entry['unlock_date']}."
                        await self.emit_event("UPDATE", "TRADE_UNLOCK", title, summary, entry)
                except Exception:
                    log.exception("unlock check failed")
                await asyncio.sleep(900)  # Check every 15 minutes

        async def loop_health() -> None:
            while self._running:
                await asyncio.sleep(60)
                try:
                    await self.check_health()
                except Exception:
                    log.exception("health check failed")

        async def loop_recap() -> None:
            while self._running:
                await asyncio.sleep(300)
                try:
                    await self.post_due_recap()
                except Exception:
                    log.exception("update recap failed")

        async def loop_maintenance() -> None:
            await asyncio.sleep(600)
            while self._running:
                try:
                    if is_due(self.db):
                        await asyncio.to_thread(run_maintenance, self.config, self.db)
                except Exception:
                    log.exception("maintenance failed")
                await asyncio.sleep(3600)

        self._tasks = [
            asyncio.create_task(loop_health()),
            asyncio.create_task(loop_maintenance()),
            asyncio.create_task(loop_recap()),
            asyncio.create_task(loop_local()),
            asyncio.create_task(loop_telemetry()),
            asyncio.create_task(loop_cdn()),
            asyncio.create_task(loop_unlocks()),
        ]
        if self.config.discord_bot_token and self.config.discord_category_id:
            self._tasks.append(asyncio.create_task(DiscordBot(self).run()))

    async def stop_background_monitors(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        self._tasks.clear()
