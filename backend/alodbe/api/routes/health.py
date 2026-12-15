import platform
import sys
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from alodbe import FOUNDATION_TAG, RELEASE_LABEL, __version__
from alodbe.ai.contracts import IntegrationStatus
from alodbe.api.deps import get_services
from alodbe.core.clock import utc_iso
from alodbe.core.safety import ACTIVE_TRADING_MODE, LIVE_TRADING_ENABLED
from alodbe.services import Services

router = APIRouter(prefix="/api", tags=["health"])
Svc = Annotated[Services, Depends(get_services)]


@router.get("/health")
def liveness() -> dict:
    """Liveness: process is up. Cheap; safe for frequent polling."""
    return {"status": "ok", "version": __version__}


@router.get("/health/ready")
def readiness(services: Svc, response: Response) -> dict:
    db = services.db.health()
    ready = bool(db["ok"])
    if not ready:
        response.status_code = 503
    return {"status": "ready" if ready else "not_ready", "database": db}


@router.get("/health/detailed")
def detailed(services: Svc, response: Response) -> dict:
    now = services.clock.now()
    db = services.db.health()
    engines = [
        {
            "id": e.id,
            "state": e.state().value,
            "session_open_now": e.is_session_open(now),
            "execution_quote_configured": services.quotes.is_configured(e.id),
        }
        for e in services.markets.all()
    ]
    integrations = [
        {"id": i.descriptor.id, "status": i.status().value} for i in services.integrations.all()
    ]
    adapters = [
        {"id": a.info.id, **{"state": a.health().state.value, "detail": a.health().detail}}
        for a in services.data_sources.all()
    ]
    checks = {
        "database": "ok" if db["ok"] else "fail",
        "trading_mode_paper": "ok" if ACTIVE_TRADING_MODE.value == "paper" else "fail",
        "live_trading_disabled": "ok" if not LIVE_TRADING_ENABLED else "fail",
    }
    overall = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    if overall != "ok":
        response.status_code = 503
    return {
        "status": overall,
        "foundation": FOUNDATION_TAG,
        "release": RELEASE_LABEL,
        "version": __version__,
        "time": utc_iso(now),
        "uptime_seconds": round(time.monotonic() - services.started_monotonic, 3),
        "checks": checks,
        "trading_mode": ACTIVE_TRADING_MODE.value,
        "live_trading_enabled": LIVE_TRADING_ENABLED,
        "kill_switch_active": services.risk.kill_switch_active(),
        "database": db,
        "markets": engines,
        "data_sources": adapters,
        "ai_integrations": integrations,
        "ai_integrations_ready": sum(
            1 for i in integrations if i["status"] == IntegrationStatus.READY.value
        ),
        "ai_office": services.office.state().value,
        "research_resources": services.research_gate.status(),
        "runtime": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "port": services.settings.port,
        },
    }
