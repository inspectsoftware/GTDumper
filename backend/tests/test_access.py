"""Tests that other websites cannot reach a server without an INGEST_KEY."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.server.app import create_app

KEY = "test-admin-key"
FOREIGN = {"Origin": "https://evil.test"}
SETTINGS = "/api/settings"


async def with_server(check, **overrides) -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None, **{"ingest_key": "", **overrides})
        async with TestClient(TestServer(create_app(cfg, start_monitors=False))) as client:
            await check(client)


async def status(client: TestClient, method: str, path: str, **kwargs) -> int:
    async with client.request(method, path, **kwargs) as resp:
        assert "Access-Control-Allow-Origin" not in resp.headers
        return resp.status


async def check_open_loopback_server(client: TestClient) -> None:
    own = {"Origin": str(client.make_url("/")).rstrip("/")}
    assert await status(client, "GET", SETTINGS) == 200
    assert await status(client, "POST", SETTINGS, json={}, headers=own) == 200
    assert await status(client, "POST", SETTINGS, data='{"watch_cdn_enabled": false}', headers=FOREIGN) == 403
    assert await status(client, "POST", SETTINGS, json={}, headers={"Origin": "null"}) == 403
    assert await status(client, "GET", "/ws/events", headers=FOREIGN) == 403
    assert await status(client, "OPTIONS", SETTINGS, headers=FOREIGN) == 403

    for rebound in ("evil.test", "evil.test:8787", "[bad"):
        assert await status(client, "GET", SETTINGS, headers={"Host": rebound}) == 403, rebound
    for local in ("localhost:8787", "127.0.0.1", "[::1]:8787"):
        assert await status(client, "GET", SETTINGS, headers={"Host": local}) == 200, local

    async with client.get(SETTINGS) as resp:
        assert (await resp.json())["settings"]["watch_cdn_enabled"] is True


async def check_open_network_server(client: TestClient) -> None:
    lan = {"Host": "192.168.1.5:8787"}
    assert await status(client, "GET", SETTINGS, headers=lan) == 200
    assert await status(client, "POST", SETTINGS, json={}, headers={**lan, "Origin": "http://192.168.1.5:8787"}) == 200
    assert await status(client, "POST", SETTINGS, json={}, headers={**lan, **FOREIGN}) == 403


async def check_hosted_server(client: TestClient) -> None:
    public = {"Host": "internal:8787", "Origin": "https://dash.test"}
    admin = {**public, "Authorization": f"Bearer {KEY}"}
    assert await status(client, "GET", SETTINGS, headers=public) == 200
    assert await status(client, "POST", SETTINGS, json={}, headers=public) == 403
    assert await status(client, "POST", SETTINGS, json={}, headers=admin) == 200


async def main() -> None:
    await with_server(check_open_loopback_server)
    await with_server(check_open_network_server, host="0.0.0.0")
    await with_server(check_hosted_server, host="0.0.0.0", ingest_key=KEY)


def test_other_websites_are_blocked() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    test_other_websites_are_blocked()
    print("PASS: other websites are blocked, the UI and hosted servers still work")
