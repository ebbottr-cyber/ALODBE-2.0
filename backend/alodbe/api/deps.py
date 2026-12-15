from fastapi import HTTPException, Request

from alodbe.markets.base import MarketEngine
from alodbe.services import Services


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_engine(services: Services, market_id: str) -> MarketEngine:
    try:
        return services.markets.get(market_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
