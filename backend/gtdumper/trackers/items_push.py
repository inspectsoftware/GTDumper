from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiohttp

from ..config import Config
from ..parsers.gamedata import sha256_file

log = logging.getLogger("gtdumper.push")


async def push_items_forever(config: Config, items_path: Path) -> None:
    url = config.push_url.rstrip("/") + "/api/ingest/items-dat"
    headers = {"Authorization": f"Bearer {config.ingest_key}"}
    pushed = ""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        while True:
            if items_path.exists() and (sha := sha256_file(items_path)) != pushed:
                try:
                    async with session.post(url, data=items_path.read_bytes(), headers=headers) as resp:
                        body = await resp.text()
                        if resp.status == 200:
                            pushed = sha
                            log.info("pushed items.dat %s: %s", sha[:12], body)
                        else:
                            log.warning("push rejected (HTTP %s): %s", resp.status, body[:300])
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    log.warning("push failed: %s", e)
            await asyncio.sleep(config.local_watch_interval_s)
