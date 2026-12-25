"""Automatic background pusher: syncs `cache/items.dat` AND live hotfix `cache/` files to a hosted server."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import zipfile
from pathlib import Path

import aiohttp

from ..config import Config
from ..parsers.gamedata import sha256_file
from .telemetry import collect_full_telemetry

log = logging.getLogger("gtdumper.push")

HOTFIX_ALLOWED_ROOTS = ("GameData/", "game/", "interface/", "audio/")
MAX_HOTFIX_FILE_BYTES = 12 * 1024 * 1024
MIN_ITEMS_DAT_BYTES = 6
SETTLE_S = 2


def _collect_hotfix_files(cache_dir: Path) -> dict[str, Path]:
    """Find all syncable hotfix assets inside Growtopia's `cache/` directory."""
    found: dict[str, Path] = {}
    if not cache_dir.is_dir():
        return found
    for p in sorted(cache_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(cache_dir).as_posix()
        if not rel.startswith(HOTFIX_ALLOWED_ROOTS):
            continue
        if p.stat().st_size > MAX_HOTFIX_FILE_BYTES:
            continue
        found[rel] = p
    return found


def _build_cache_delta_zip(cache_dir: Path, prev_hashes: dict[str, str]) -> tuple[bytes | None, dict[str, str]]:
    """Zip ONLY new or modified hotfix cache files compared to `prev_hashes`."""
    files = _collect_hotfix_files(cache_dir)
    new_hashes = dict(prev_hashes)
    changed: list[tuple[str, Path, str]] = []
    for rel, path in files.items():
        try:
            h = sha256_file(path)
        except OSError:
            continue
        if prev_hashes.get(rel) != h:
            changed.append((rel, path, h))
            new_hashes[rel] = h

    if not changed:
        return None, new_hashes

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel, path, _ in changed:
            try:
                zf.write(path, arcname=rel)
            except OSError:
                continue
    return buf.getvalue(), new_hashes


async def push_cache_once(config: Config, cache_dir: Path, session: aiohttp.ClientSession | None = None) -> dict[str, object]:
    """Push any new/changed live hotfix files from `cache/` to Railway `/api/ingest/cache-bundle`."""
    url = config.push_url.rstrip("/") + "/api/ingest/cache-bundle"
    headers = {"Authorization": f"Bearer {config.ingest_key}"}
    state_file = config.data_dir / "last_pushed_cache.json"
    prev_hashes: dict[str, str] = {}
    if state_file.exists():
        try:
            prev_hashes = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev_hashes = {}

    zip_bytes, new_hashes = _build_cache_delta_zip(cache_dir, prev_hashes)
    if not zip_bytes:
        return {"ok": True, "skipped": True}

    own_sess = session is None
    sess = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180))
    try:
        async with sess.post(url, data=zip_bytes, headers=headers) as resp:
            body = await resp.text()
            if resp.status == 200:
                state_file.write_text(json.dumps(new_hashes, indent=2), encoding="utf-8")
                log.info("pushed hotfix cache bundle (%d B): %s", len(zip_bytes), body[:200])
                return {"ok": True, "bytes": len(zip_bytes), "response": body}
            log.warning("cache bundle push rejected (HTTP %s): %s", resp.status, body[:300])
            return {"ok": False, "status": resp.status, "body": body[:300]}
    finally:
        if own_sess:
            await sess.close()


async def push_telemetry_once(config: Config, session: aiohttp.ClientSession | None = None) -> dict[str, object]:
    """Collect live Growtopia telemetry from residential IP and push to Railway `/api/ingest/telemetry`."""
    url = config.push_url.rstrip("/") + "/api/ingest/telemetry"
    headers = {"Authorization": f"Bearer {config.ingest_key}"}
    snap = await collect_full_telemetry(config)
    own_sess = session is None
    sess = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
    try:
        async with sess.post(url, json=snap, headers=headers) as resp:
            body = await resp.text()
            if resp.status == 200:
                log.info("pushed live telemetry (players=%s): %s", (snap.get("detail") or {}).get("online_user"), body[:160])
                return {"ok": True, "players": (snap.get("detail") or {}).get("online_user", 0), "response": body}
            log.warning("telemetry push rejected (HTTP %s): %s", resp.status, body[:200])
            return {"ok": False, "status": resp.status, "body": body[:200]}
    finally:
        if own_sess:
            await sess.close()


async def push_items_dat(config: Config, items_path: Path, session: aiohttp.ClientSession) -> bool:
    state_file = config.data_dir / "last_pushed_items.sha"
    pushed = state_file.read_text(encoding="utf-8").strip() if state_file.exists() else ""
    if not items_path.exists() or sha256_file(items_path) == pushed:
        return True
    before = sha256_file(items_path)
    await asyncio.sleep(SETTLE_S)
    data = items_path.read_bytes()
    if len(data) < MIN_ITEMS_DAT_BYTES or hashlib.sha256(data).hexdigest() != before:
        return False
    url = config.push_url.rstrip("/") + "/api/ingest/items-dat"
    async with session.post(url, data=data, headers={"Authorization": f"Bearer {config.ingest_key}"}) as resp:
        body = await resp.text()
        if resp.status != 200:
            log.warning("push rejected (HTTP %s): %s", resp.status, body[:300])
            return False
    state_file.write_text(before, encoding="utf-8")
    log.info("pushed items.dat %s: %s", before[:12], body)
    return True


async def push_changed_files(config: Config, items_path: Path, session: aiohttp.ClientSession) -> bool:
    items_ok = await push_items_dat(config, items_path, session)
    cache = await push_cache_once(config, items_path.parent, session=session) if items_path.parent.is_dir() else {"ok": True}
    return items_ok and bool(cache["ok"])


async def push_once(config: Config, items_path: Path) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
            return await push_changed_files(config, items_path, session)
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        log.warning("push failed: %s", e)
        return False


async def push_items_forever(config: Config, items_path: Path) -> None:
    last_tel_push = 0.0
    log.info("items + hotfix + telemetry pusher started (watching %s -> %s)", items_path.parent, config.push_url)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
        while True:
            try:
                await push_changed_files(config, items_path, session)

                # Push live residential telemetry every 120s (gives Railway real players, WOTD, live CDN bucket & 24h chart!)
                now = asyncio.get_running_loop().time()
                if now - last_tel_push >= 120.0:
                    await push_telemetry_once(config, session=session)
                    last_tel_push = now
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.warning("push failed: %s", e)
            except Exception:
                log.exception("unexpected error in push loop")
            await asyncio.sleep(config.local_watch_interval_s)
