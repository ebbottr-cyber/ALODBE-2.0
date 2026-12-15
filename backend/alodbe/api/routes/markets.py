from typing import Annotated

from fastapi import APIRouter, Depends

from alodbe.api.deps import get_engine, get_services
from alodbe.markets.etre_bridge import read_etre_status
from alodbe.services import Services

router = APIRouter(prefix="/api/markets", tags=["markets"])
Svc = Annotated[Services, Depends(get_services)]


@router.get("")
def list_markets(services: Svc) -> list[dict]:
    now = services.clock.now()
    return [
        {**e.describe(now), "execution_quote_configured": services.quotes.is_configured(e.id)}
        for e in services.markets.all()
    ]


@router.get("/{market_id}")
def get_market(market_id: str, services: Svc) -> dict:
    engine = get_engine(services, market_id)
    return {
        **engine.describe(services.clock.now()),
        "execution_quote_configured": services.quotes.is_configured(engine.id),
    }


@router.get("/binance_futures/etre")
def etre_status(services: Svc) -> dict:
    return read_etre_status(services.settings.etre_status_file, services.clock.now())


@router.get("/bealod_solana/shadow")
def bealod_shadow_status(services: Svc) -> dict:
    return services.bealod_shadow.status()
