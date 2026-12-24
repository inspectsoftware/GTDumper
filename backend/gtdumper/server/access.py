"""Keeps other websites away from a server that runs without an INGEST_KEY."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from aiohttp import web

from ..config import Config

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _hostname(netloc: str) -> str:
    try:
        return urlsplit(f"//{netloc}").hostname or ""
    except ValueError:
        return ""


def _is_same_origin(request: web.Request) -> bool:
    origin = request.headers.get("Origin")
    return origin is None or origin.lower() in (f"http://{request.host}".lower(), f"https://{request.host}".lower())


def build_access_middleware(cfg: Config) -> Any:
    serves_loopback_only = cfg.host in LOOPBACK_HOSTS

    @web.middleware
    async def block_foreign_sites(request: web.Request, handler: Any) -> web.StreamResponse:
        if not cfg.ingest_key:
            if serves_loopback_only and _hostname(request.host) not in LOOPBACK_HOSTS:
                raise web.HTTPForbidden(text="This server only answers on localhost. Set INGEST_KEY to use another host name.")
            if not _is_same_origin(request):
                raise web.HTTPForbidden(text="Requests from other websites are blocked. Set INGEST_KEY to host behind a proxy.")
        return await handler(request)

    return block_foreign_sites
