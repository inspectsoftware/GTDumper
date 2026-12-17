"""Discord Rich Embed & Generic Webhook dispatcher for GTDumper."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp

SEVERITY_COLORS: dict[str, int] = {
    "LEAK": 0x10B981,      # Emerald — Unreleased / Pre-Release Leak!
    "CRITICAL": 0xF43F5E,  # Rose — Maintenance / Major Version / Breaking Change
    "FEATURE": 0x8B5CF6,   # Violet — New Feature Flag / RmlUi / Code Change
    "UPDATE": 0x38BDF8,    # Sky — CDN Asset / Sprite / GameData Update
    "INFO": 0x64748B,      # Slate
}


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
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            if image_path and image_path.exists():
                embed["image"] = {"url": f"attachment://{image_path.name}"}
                form = aiohttp.FormData()
                form.add_field("payload_json", json.dumps({"username": "GTDumper Radar", "embeds": [embed]}))
                form.add_field(
                    "files[0]",
                    image_path.read_bytes(),
                    filename=image_path.name,
                    content_type="image/png",
                )
                async with session.post(webhook_url, data=form) as resp:
                    ok = 200 <= resp.status < 300
                    return ok, f"HTTP {resp.status}"
            else:
                body = {"username": "GTDumper Radar", "embeds": [embed]}
                async with session.post(webhook_url, json=body) as resp:
                    ok = 200 <= resp.status < 300
                    return ok, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


async def send_generic_webhook(webhook_url: str, event: dict[str, Any]) -> tuple[bool, str]:
    if not webhook_url:
        return False, "No webhook URL configured"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(webhook_url, json=event) as resp:
                return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)
