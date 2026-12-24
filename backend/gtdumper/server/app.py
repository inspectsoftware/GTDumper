"""aiohttp Web Application factory with access checks, lifecycle hooks & SPA hosting."""

from __future__ import annotations

from aiohttp import web

from ..config import Config, DEFAULT_CONFIG
from ..db import Database
from ..trackers.scheduler import IntelligenceHub
from .access import build_access_middleware
from .routes import register_routes


def create_app(config: Config | None = None, start_monitors: bool = True) -> web.Application:
    cfg = config or DEFAULT_CONFIG
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    hub = IntelligenceHub(cfg, db)

    app = web.Application(client_max_size=256 * 1024 * 1024, middlewares=[build_access_middleware(cfg)])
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
