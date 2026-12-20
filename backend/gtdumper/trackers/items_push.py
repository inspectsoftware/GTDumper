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
    state_file = config.data_dir / "last_pushed_items.sha"
    pushed = state_file.read_text(encoding="utf-8").strip() if state_file.exists() else ""

    log.info("items pusher started (watching %s -> %s, last=%s)", items_path, url, pushed[:12] or "none")

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        while True:
            try:
                if items_path.exists():
                    sha1 = sha256_file(items_path)
                    if sha1 != pushed:
                        # Wait briefly and re-hash so we never upload while Growtopia is mid-write
                        await asyncio.sleep(2)
                        data = items_path.read_bytes()
                        sha2 = sha256_file(items_path)
                        if sha2 != sha1 or len(data) < 6:
                            await asyncio.sleep(config.local_watch_interval_s)
                            continue
                        async with session.post(url, data=data, headers=headers) as resp:
                            body = await resp.text()
                            if resp.status == 200:
                                pushed = sha2
                                state_file.write_text(pushed, encoding="utf-8")
                                log.info("pushed items.dat %s: %s", sha2[:12], body)
                            else:
                                log.warning("push rejected (HTTP %s): %s", resp.status, body[:300])
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.warning("push failed: %s", e)
            except Exception as e:
                log.exception("unexpected error in push loop: %s", e)
            await asyncio.sleep(config.local_watch_interval_s)
