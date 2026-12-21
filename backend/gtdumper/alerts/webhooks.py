"""Discord Rich Embed & Generic Webhook dispatcher for GTDumper."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import aiohttp

MAX_RATE_LIMIT_RETRIES = 5

SEVERITY_COLORS: dict[str, int] = {
    "LEAK": 0x10B981,      # Emerald — Unreleased / Pre-Release Leak!
    "CRITICAL": 0xF43F5E,  # Rose — Maintenance / Major Version / Breaking Change
    "FEATURE": 0x8B5CF6,   # Violet — New Feature Flag / RmlUi / Code Change
    "UPDATE": 0x38BDF8,    # Sky — CDN Asset / Sprite / GameData Update
    "INFO": 0x64748B,      # Slate
}


async def _post(session: aiohttp.ClientSession, url: str, make_request: Callable[[], dict[str, Any]]) -> tuple[bool, str]:
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        async with session.post(url, **make_request()) as resp:
            if resp.status == 429 and attempt < MAX_RATE_LIMIT_RETRIES:
                await asyncio.sleep(_retry_delay(resp.headers.get("Retry-After")))
                continue
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    return False, "HTTP 429"


def _retry_delay(header: str | None) -> float:
    try:
        return min(max(float(header or 1), 0.0), 60.0) + 0.25
    except ValueError:
        return 1.0


async def send_discord_webhook(
    webhook_url: str,
    event: dict[str, Any],
    image_path: Path | None = None,
) -> tuple[bool, str]:
    """Send a rich Discord embed (optionally attaching a cropped PNG sprite)."""
    if not webhook_url:
        return False, "No webhook URL configured"

    sev = event.get("severity", "INFO")
    embed: dict[str, Any] = {
        "title": f"[{sev}] {event.get('title', 'GTDumper Alert')}",
        "description": event.get("summary", ""),
        "color": SEVERITY_COLORS.get(sev, 0x38BDF8),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": f"GTDumper Intelligence • {event.get('category', 'SYSTEM')}"},
    }

    payload = event.get("payload") or {}
    fields = []
    for k, v in list(payload.items())[:6]:
        if isinstance(v, (str, int, float, bool)) and str(v):
            fields.append({"name": k.replace("_", " ").title(), "value": f"`{str(v)[:200]}`", "inline": True})
    if fields:
        embed["fields"] = fields

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(sock_connect=10, sock_read=12)) as session:
            if image_path and image_path.exists():
                embed["image"] = {"url": f"attachment://{image_path.name}"}
                image = image_path.read_bytes()

                def multipart() -> dict[str, Any]:
                    form = aiohttp.FormData()
                    form.add_field("payload_json", json.dumps({"username": "GTDumper Radar", "embeds": [embed]}))
                    form.add_field("files[0]", image, filename=image_path.name, content_type="image/png")
                    return {"data": form}

                return await _post(session, webhook_url, multipart)
            body = {"username": "GTDumper Radar", "embeds": [embed]}
            return await _post(session, webhook_url, lambda: {"json": body})
    except Exception as exc:
        return False, str(exc)


async def send_generic_webhook(webhook_url: str, event: dict[str, Any]) -> tuple[bool, str]:
    if not webhook_url:
        return False, "No webhook URL configured"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(sock_connect=10, sock_read=10)) as session:
            return await _post(session, webhook_url, lambda: {"json": event})
    except Exception as exc:
        return False, str(exc)
