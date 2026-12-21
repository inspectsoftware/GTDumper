"""Multi-channel live Growtopia telemetry tracker.

Monitors:
- `growtopia1.com` & `growtopia2.com` `server_data.php` (live IP/port, maintenance flips, meta hash,
  and all 3 staging/beta servers: `grow-main-test`, `grow-release-test`, `grow-live-test`)
- `growtopiagame.com/detail` (online player count + World of the Day map)
- `growtopiagame.com/Growtopia-Installer.exe` & `Growtopia-mac.dmg` (302 redirect -> Akamai CDN ID + metadata)
- Apple iOS App Store API (`id=590495115`: version, release date, file size, release notes)
- Google Play Store (`com.rtsoft.growtopia`: Android metadata)
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..config import Config

RE_CDN_BUCKET = re.compile(r"ubistatic-a\.akamaihd\.net/0098/([A-Za-z0-9_-]+)/")
RE_WOTD_NAME = re.compile(r"/worlds/([^/.]+)\.(?:png|jpg)", re.IGNORECASE)


def parse_server_data_text(raw: str) -> dict[str, Any]:
    """Parse Growtopia `server_data.php` pipe-delimited response."""
    kv: dict[str, str] = {}
    commented: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line == "RTENDMARKERBS1001":
            continue
        if line.startswith("#") and "|" in line:
            k, v = line[1:].split("|", 1)
            commented[k.strip()] = v.strip()
        elif "|" in line:
            k, v = line.split("|", 1)
            kv[k.strip()] = v.strip()

    maint_active = "maint" in kv and bool(kv["maint"])
    maint_msg = kv.get("maint") or commented.get("maint", "")

    betas = []
    for prefix, label in (
        ("beta", "Main Test"),
        ("beta2", "Release Test"),
        ("beta3", "Live Test"),
    ):
        srv = kv.get(f"{prefix}_server", "")
        if srv:
            betas.append({
                "channel": prefix,
                "label": label,
                "server": srv,
                "port": int(kv.get(f"{prefix}_port", "0") or 0),
                "loginurl": kv.get(f"{prefix}_loginurl", ""),
                "type": kv.get(f"{prefix}_type", ""),
            })

    return {
        "server": kv.get("server", ""),
        "port": int(kv.get("port", "0") or 0),
        "loginurl": kv.get("loginurl", ""),
        "type": kv.get("type", ""),
        "meta": kv.get("meta", ""),
        "maint_active": maint_active,
        "maint_message": maint_msg,
        "betas": betas,
        "raw": raw,
        "fields": kv,
    }


async def fetch_server_data(session: aiohttp.ClientSession, url: str, config: Config) -> dict[str, Any]:
    headers = {
        "User-Agent": config.user_agent,
        "Content-Type": "application/x-www-form-urlencoded",
    }
    try:
        async with session.post(url, data="version=5.63&platform=0&protocol=215", headers=headers) as resp:
            txt = await resp.text(errors="replace")
            parsed = parse_server_data_text(txt)
            parsed["http_status"] = resp.status
            parsed["ok"] = resp.status == 200 and bool(parsed["server"])
            return parsed
    except Exception as exc:
        return {"ok": False, "error": str(exc), "server": "", "port": 0, "maint_active": False, "betas": []}


async def fetch_detail(session: aiohttp.ClientSession, config: Config) -> dict[str, Any]:
    try:
        async with session.get(
            "https://www.growtopiagame.com/detail",
            headers={"User-Agent": config.browser_ua},
        ) as resp:
            txt = await resp.text(errors="replace")
            data = json.loads(txt)
            wotd_url = (data.get("world_day_images") or {}).get("full_size", "")
            m = RE_WOTD_NAME.search(wotd_url)
            wotd_name = m.group(1).upper() if m else ""
            return {
                "ok": True,
                "online_user": int(data.get("online_user") or 0),
                "wotd_name": wotd_name,
                "wotd_url": wotd_url,
                "shop_link": data.get("shopLink"),
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "online_user": 0, "wotd_name": "", "wotd_url": ""}


async def fetch_installer_channel(
    session: aiohttp.ClientSession,
    redirect_url: str,
    config: Config,
) -> dict[str, Any]:
    """Resolve `growtopiagame.com/Growtopia-Installer.exe` 302 redirect and HEAD the Akamai target."""
    try:
        async with session.get(
            redirect_url,
            allow_redirects=False,
            headers={"User-Agent": config.browser_ua, "Range": "bytes=0-0"},
        ) as resp:
            loc = resp.headers.get("Location", "")
            if not loc:
                return {"ok": False, "status": resp.status, "redirect_url": redirect_url}

        m = RE_CDN_BUCKET.search(loc)
        bucket_id = m.group(1) if m else ""
        base_url = f"https://ubistatic-a.akamaihd.net/0098/{bucket_id}/" if bucket_id else ""

        # HEAD the Akamai target to obtain exact Content-Length, Last-Modified, ETag
        meta: dict[str, Any] = {
            "ok": True,
            "redirect_url": redirect_url,
            "target_url": loc,
            "filename": urlparse(loc).path.rsplit("/", 1)[-1],
            "cdn_bucket": bucket_id,
            "cdn_base_url": base_url,
            "content_length": 0,
            "last_modified": "",
            "etag": "",
        }
        async with session.head(loc, headers={"User-Agent": config.user_agent}) as hresp:
            meta["cdn_http_status"] = hresp.status
            meta["content_length"] = int(hresp.headers.get("Content-Length") or 0)
            meta["last_modified"] = hresp.headers.get("Last-Modified", "")
            meta["etag"] = hresp.headers.get("ETag", "").strip('"')
        return meta
    except Exception as exc:
        return {"ok": False, "error": str(exc), "redirect_url": redirect_url}


async def fetch_ios_app_store(session: aiohttp.ClientSession, config: Config) -> dict[str, Any]:
    try:
        async with session.get(
            "https://itunes.apple.com/lookup?id=590495115&country=us",
            headers={"User-Agent": config.browser_ua},
        ) as resp:
            txt = await resp.text(errors="replace")
            res = (json.loads(txt).get("results") or [None])[0]
            if not res:
                return {"ok": False, "error": "Empty iTunes result"}
            return {
                "ok": True,
                "version": res.get("version", ""),
                "release_date": res.get("currentVersionReleaseDate", ""),
                "file_size_bytes": int(res.get("fileSizeBytes") or 0),
                "release_notes": res.get("releaseNotes", ""),
                "minimum_os": res.get("minimumOsVersion", ""),
                "track_view_url": res.get("trackViewUrl", ""),
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def fetch_google_play(session: aiohttp.ClientSession, config: Config) -> dict[str, Any]:
    try:
        async with session.get(
            "https://play.google.com/store/apps/details?id=com.rtsoft.growtopia&hl=en&gl=US",
            headers={"User-Agent": config.browser_ua},
        ) as resp:
            html = await resp.text(errors="replace")
            # Best-effort extraction of Android version & updated date from Play Store JSON-LD/AF_initDataCallback
            ver_m = re.search(r'\[\[\["(\d+\.\d+(?:\.\d+)?)"\]\]', html)
            upd_m = re.search(r"Updated on</div><div[^>]*>([^<]+)<", html)
            return {
                "ok": resp.status == 200,
                "version": ver_m.group(1) if ver_m else "",
                "updated_on": upd_m.group(1) if upd_m else "",
                "store_url": "https://play.google.com/store/apps/details?id=com.rtsoft.growtopia",
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def collect_full_telemetry(config: Config) -> dict[str, Any]:
    """Collect a full concurrent telemetry snapshot across all official Growtopia channels."""
    timeout = aiohttp.ClientTimeout(total=config.http_timeout_s)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        gt1, gt2, detail, win, mac, ios, android = await asyncio.gather(
            fetch_server_data(session, "https://www.growtopia1.com/growtopia/server_data.php", config),
            fetch_server_data(session, "https://www.growtopia2.com/growtopia/server_data.php", config),
            fetch_detail(session, config),
            fetch_installer_channel(session, "https://growtopiagame.com/Growtopia-Installer.exe", config),
            fetch_installer_channel(session, "https://growtopiagame.com/Growtopia-mac.dmg", config),
            fetch_ios_app_store(session, config),
            fetch_google_play(session, config),
        )

    return {
        "captured_at": time.time(),
        "server_data": {
            "growtopia1": gt1,
            "growtopia2": gt2,
        },
        "detail": detail,
        "stores": {
            "windows": win,
            "macos": mac,
            "ios": ios,
            "android": android,
        },
    }


def _active_server_data(snap: dict[str, Any] | None) -> dict[str, Any]:
    """Return healthy growtopia1 or fallback to growtopia2 so single-host timeouts never blank gateway/betas."""
    sd = (snap or {}).get("server_data") or {}
    g1 = sd.get("growtopia1") or {}
    g2 = sd.get("growtopia2") or {}
    if g1.get("ok") and g1.get("server"):
        return g1
    if g2.get("ok") and g2.get("server"):
        return g2
    return g1 if g1.get("server") else g2


def merge_telemetry_fallback(prev: dict[str, Any] | None, curr: dict[str, Any]) -> dict[str, Any]:
    """Preserve last-known-good fields (players, WOTD, live bucket, server_data) when Cloudflare blocks datacenter polls."""
    if not prev:
        return curr
    merged = {
        **curr,
        "server_data": dict(curr.get("server_data") or {}),
        "detail": dict(curr.get("detail") or {}),
        "stores": dict(curr.get("stores") or {}),
    }

    # Preserve growtopia1/2 if one timed out
    for ch in ("growtopia1", "growtopia2"):
        c_sd = merged["server_data"].get(ch) or {}
        p_sd = (prev.get("server_data") or {}).get(ch) or {}
        if not c_sd.get("server") and p_sd.get("server"):
            merged["server_data"][ch] = p_sd

    # Preserve detail (online_user, WOTD) when Cloudflare blocks datacenter `/detail`
    c_det = merged["detail"]
    p_det = prev.get("detail") or {}
    if not c_det.get("ok") and p_det.get("ok"):
        merged["detail"] = {**p_det, "carried_from_prev": True}

    # Preserve store channels (Windows/macOS redirect bucket, iOS, Android) if a single fetch fails
    for st_k in ("windows", "macos", "ios", "android"):
        c_st = merged["stores"].get(st_k) or {}
        p_st = (prev.get("stores") or {}).get(st_k) or {}
        if not c_st.get("ok") and p_st.get("ok"):
            merged["stores"][st_k] = p_st
        elif not c_st.get("version") and p_st.get("version"):
            merged["stores"][st_k] = {**c_st, "version": p_st["version"]}

    return merged


def diff_telemetry(prev: dict[str, Any] | None, curr: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect high-signal infrastructure, maintenance, version, WotD, and CDN bucket transitions."""
    if not prev:
        return []
    alerts: list[dict[str, Any]] = []

    p_gt1 = _active_server_data(prev)
    c_gt1 = _active_server_data(curr)
    if p_gt1.get("server") and c_gt1.get("server") and p_gt1.get("maint_active") != c_gt1.get("maint_active"):
        if c_gt1.get("maint_active"):
            alerts.append({
                "severity": "CRITICAL",
                "category": "SERVER",
                "title": "Growtopia Maintenance STARTED",
                "summary": c_gt1.get("maint_message") or "Server entered maintenance mode!",
                "payload": {"server": c_gt1.get("server"), "port": c_gt1.get("port")},
            })
        else:
            alerts.append({
                "severity": "UPDATE",
                "category": "SERVER",
                "title": "Growtopia Maintenance ENDED — Servers Back Online",
                "summary": f"Live endpoint {c_gt1.get('server')}:{c_gt1.get('port')} is accepting connections.",
                "payload": {"server": c_gt1.get("server"), "port": c_gt1.get("port")},
            })

    if p_gt1.get("meta") and c_gt1.get("meta") and p_gt1["meta"] != c_gt1["meta"]:
        alerts.append({
            "severity": "INFO",
            "category": "SERVER",
            "title": "server_data.php `meta` Token Rotated",
            "summary": f"Meta changed from `{p_gt1['meta'][:18]}...` to `{c_gt1['meta'][:18]}...`",
            "payload": {"old_meta": p_gt1["meta"], "new_meta": c_gt1["meta"]},
        })

    # Check beta servers changes (only when both snapshots had live server_data!)
    p_betas = {b["channel"]: f"{b['server']}:{b['port']}" for b in p_gt1.get("betas", [])}
    c_betas = {b["channel"]: f"{b['server']}:{b['port']}" for b in c_gt1.get("betas", [])}
    if p_betas and c_betas and p_betas != c_betas:
        alerts.append({
            "severity": "FEATURE",
            "category": "BETA_SERVER",
            "title": "Beta / Test Server Routing Updated",
            "summary": f"Beta routing changed: {c_betas}",
            "payload": {"old": p_betas, "new": c_betas},
        })

    # Check Windows CDN bucket / installer update
    p_win = prev.get("stores", {}).get("windows", {})
    c_win = curr.get("stores", {}).get("windows", {})
    if p_win.get("cdn_bucket") and c_win.get("cdn_bucket") and p_win["cdn_bucket"] != c_win["cdn_bucket"]:
        alerts.append({
            "severity": "CRITICAL",
            "category": "CLIENT_UPDATE",
            "title": f"New Windows Installer CDN Bucket: {c_win['cdn_bucket']}",
            "summary": f"Growtopia-Installer.exe switched from {p_win['cdn_bucket']} -> {c_win['cdn_bucket']} ({c_win.get('last_modified', '')})",
            "payload": {"old_bucket": p_win["cdn_bucket"], "new_bucket": c_win["cdn_bucket"], "size": c_win.get("content_length", 0)},
        })

    # Check iOS App Store update
    p_ios = prev.get("stores", {}).get("ios", {})
    c_ios = curr.get("stores", {}).get("ios", {})
    if p_ios.get("version") and c_ios.get("version") and p_ios["version"] != c_ios["version"]:
        alerts.append({
            "severity": "CRITICAL",
            "category": "STORE_RELEASE",
            "title": f"New iOS Client Released: v{c_ios['version']}",
            "summary": (c_ios.get("release_notes") or f"Updated from v{p_ios['version']} to v{c_ios['version']}")[:240],
            "payload": {"old_version": p_ios["version"], "new_version": c_ios["version"]},
        })

    p_and = prev.get("stores", {}).get("android", {})
    c_and = curr.get("stores", {}).get("android", {})
    new_version = bool(p_and.get("version") and c_and.get("version") and p_and["version"] != c_and["version"])
    new_date = bool(p_and.get("updated_on") and c_and.get("updated_on") and p_and["updated_on"] != c_and["updated_on"])
    if new_version or new_date:
        version = c_and.get("version", "")
        alerts.append({
            "severity": "CRITICAL",
            "category": "STORE_RELEASE",
            "title": f"New Android Client Released: v{version}" if new_version else "Android Client Updated on Google Play",
            "summary": (
                f"Updated from v{p_and['version']} to v{version}" if new_version else f"Google Play now shows v{version or '?'}"
            ) + (f" ({c_and['updated_on']})" if c_and.get("updated_on") else ""),
            "payload": {"old_version": p_and.get("version", ""), "new_version": version},
        })

    p_mac = prev.get("stores", {}).get("macos", {})
    c_mac = curr.get("stores", {}).get("macos", {})
    if p_mac.get("cdn_bucket") and c_mac.get("cdn_bucket") and p_mac["cdn_bucket"] != c_mac["cdn_bucket"]:
        known_from_windows = c_mac["cdn_bucket"] in (p_win.get("cdn_bucket"), c_win.get("cdn_bucket"))
        alerts.append({
            "severity": "UPDATE" if known_from_windows else "CRITICAL",
            "category": "CLIENT_UPDATE",
            "title": f"New macOS Installer CDN Bucket: {c_mac['cdn_bucket']}",
            "summary": f"Growtopia-mac.dmg switched from {p_mac['cdn_bucket']} -> {c_mac['cdn_bucket']} ({c_mac.get('last_modified', '')})",
            "payload": {"old_bucket": p_mac["cdn_bucket"], "new_bucket": c_mac["cdn_bucket"], "size": c_mac.get("content_length", 0)},
        })

    # Check WotD flip
    p_wotd = prev.get("detail", {}).get("wotd_name", "")
    c_wotd = curr.get("detail", {}).get("wotd_name", "")
    if p_wotd and c_wotd and p_wotd != c_wotd:
        alerts.append({
            "severity": "INFO",
            "category": "WOTD",
            "title": f"New World of the Day: {c_wotd}",
            "summary": f"World of the Day rotated from {p_wotd} to {c_wotd}.",
            "payload": {"wotd": c_wotd, "url": curr.get("detail", {}).get("wotd_url", "")},
        })

    return alerts
