"""FastAPI application factory. One backend port (default 8710) serves API + built UI."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from alodbe import __version__
from alodbe.api.routes import (
    ai,
    auto,
    dashboard,
    data,
    health,
    markets,
    office,
    paper,
    research,
    risk,
    valuation,
)
from alodbe.config import Settings, get_settings
from alodbe.core.auth import install_auth, validate_auth_settings
from alodbe.core.headers import SecurityHeadersMiddleware
from alodbe.core.safety import LiveTradingForbiddenError
from alodbe.data.official_news import OfficialNews
from alodbe.services import Services, build_services

log = logging.getLogger("alodbe")


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or (services.settings if services else get_settings())
    if settings.live_trading_requested:
        # Refuse to start rather than silently ignoring the request.
        raise LiveTradingForbiddenError("ALODBE_LIVE_TRADING was set")

    validate_auth_settings(settings.host, settings.access_token, settings.office_read_token)
    assert settings.access_token is not None
    if services is not None and services.settings != settings:
        raise RuntimeError("service settings mismatch")
    svc = services or build_services(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            if svc.equity_sync is not None:
                svc.equity_sync.start()
            svc.bealod_shadow.start()
            if svc.bealod_watchlist is not None and svc.settings.bealod_auto_scan:
                svc.bealod_watchlist.start()
            if svc.settings.auto_paper_autostart:
                # Only workers an operator activated earlier; each re-checks its
                # account and reconciles positions before its first cycle.
                svc.auto.start_enabled()
            yield
        finally:
            svc.close()

    app = FastAPI(
        title="ALODBE 2.0",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.services = svc
    app.state.official_news = OfficialNews(settings.data_dir / "official-news-approvals.json")
    install_auth(app, settings.access_token, settings.office_read_token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "Authorization"],
    )
    # Outermost: also covers 401 responses from the auth layer.
    app.add_middleware(SecurityHeadersMiddleware)
    for module in (
        health,
        markets,
        risk,
        paper,
        ai,
        data,
        office,
        dashboard,
        auto,
        research,
        valuation,
    ):
        app.include_router(module.router)
    app.include_router(auto.academy_router)

    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.is_file():
        log.info("frontend build not found at %s; serving API only", dist)
        return
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        return FileResponse(index)
