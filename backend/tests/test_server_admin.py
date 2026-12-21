"""Tests for admin-only routes, settings safety, query limits and webhook delivery."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.alerts.webhooks import send_generic_webhook
from gtdumper.config import Config
from gtdumper.db import Database
from gtdumper.server.routes import register_routes
from gtdumper.trackers.scheduler import IntelligenceHub

ADMIN_KEY = "test-admin-key"
ADMIN = {"Authorization": f"Bearer {ADMIN_KEY}"}


async def check_routes(client: TestClient, db: Database) -> None:
    for path in ("items", "rttex", "binary"):
        resp = await client.post(f"/api/diff/{path}", data=b"x")
        assert resp.status == 403, (path, resp.status)
    assert (await client.post("/api/settings", json={})).status == 403

    db.set_setting("discord_webhook_url", "https://hooks.test/real")
    db.set_setting("discord_cursor_events", 10)
    shown = (await (await client.get("/api/settings")).json())["settings"]
    assert shown["discord_webhook_url"] == "***" and "discord_cursor_events" not in shown, shown
    edited = {**shown, "watch_cdn_enabled": False, "discord_cursor_events": 1}
    resp = await client.post("/api/settings", json=edited, headers=ADMIN)
    assert resp.status == 200, await resp.text()
    assert db.get_setting("watch_cdn_enabled", True) is False
    assert db.get_setting("discord_webhook_url", "") == "https://hooks.test/real"
    assert db.get_setting("discord_cursor_events", 0) == 10

    for i in range(3):
        db.add_event("INFO", "WOTD", f"event {i}", "")
    events = await (await client.get("/api/events?limit=-1")).json()
    assert len(events["events"]) == 1, events


async def check_webhook_retries_when_rate_limited() -> None:
    statuses = [429, 200]

    async def hook(_request: web.Request) -> web.Response:
        return web.Response(status=statuses.pop(0), headers={"Retry-After": "0"})

    app = web.Application()
    app.router.add_post("/hook", hook)
    async with TestServer(app) as server:
        ok, message = await send_generic_webhook(str(server.make_url("/hook")), {"title": "x"})
    assert ok and not statuses, message


async def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None, ingest_key=ADMIN_KEY)
        cfg.ensure_dirs()
        db = Database(cfg.db_path)
        app = web.Application()
        register_routes(app, IntelligenceHub(cfg, db))
        async with TestClient(TestServer(app)) as client:
            await check_routes(client, db)
        db.close()
    await check_webhook_retries_when_rate_limited()


def test_admin_routes_and_webhooks() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    test_admin_routes_and_webhooks()
    print("PASS: admin routes, settings, limits and webhook retries")
