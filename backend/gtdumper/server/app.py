"""aiohttp Web Application factory with CORS, lifecycle hooks & SPA hosting."""

from __future__ import annotations

from typing import Any

from aiohttp import web

from ..config import Config, DEFAULT_CONFIG
from ..db import Database
from ..trackers.scheduler import IntelligenceHub
from .routes import register_routes


@web.middleware
async def cors_middleware(request: web.Request, handler: Any) -> web.StreamResponse:  # type: ignore[name-defined]
    if request.method == "OPTIONS":
        resp: web.StreamResponse = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return resp


def create_app(config: Config | None = None, start_monitors: bool = True) -> web.Application:
    cfg = config or DEFAULT_CONFIG
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    hub = IntelligenceHub(cfg, db)

    app = web.Application(client_max_size=256 * 1024 * 1024, middlewares=[cors_middleware])
    app["config"] = cfg
    app["db"] = db
    app["hub"] = hub

    register_routes(app, hub)

    # Serve built React frontend if present
    dist = cfg.frontend_dist_dir
    if dist.exists() and (dist / "index.html").exists():
        assets_dir = dist / "assets"
        if assets_dir.exists():
            app.router.add_static("/assets", path=str(assets_dir), name="frontend_assets")

        async def spa_index(request: web.Request) -> web.FileResponse:
            return web.FileResponse(dist / "index.html")

        app.router.add_get("/", spa_index)
        app.router.add_get("/{tail:(?!api/|ws/|renders/|assets/).*}", spa_index)

    async def on_startup(_app: web.Application) -> None:
        # Immediately hydrate local Growtopia snapshot synchronously in thread so API is warm immediately
        await hub.run_local_sync()
        if start_monitors:
            await hub.start_background_monitors()

    async def on_cleanup(_app: web.Application) -> None:
        await hub.stop_background_monitors()
        for ws in list(hub.ws_clients):
            await ws.close()
        db.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
