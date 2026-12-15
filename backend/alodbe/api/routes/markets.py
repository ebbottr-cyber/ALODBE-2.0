from datetime import timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from alodbe.api.deps import get_engine, get_services
from alodbe.data.base import DataSourceError, Timeframe
from alodbe.markets.base import AssetClass
from alodbe.markets.equity_research import MAX_BARS, ReplayConfig, research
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


@router.get("/{market_id}/equity-research")
def equity_research(
    market_id: str,
    services: Svc,
    adapter_id: str,
    symbol: Annotated[str, Query(min_length=1, max_length=200)],
    initial_cash: Annotated[Decimal, Query(gt=0, le=1_000_000_000)],
    entry_budget: Annotated[Decimal, Query(gt=0, le=1_000_000_000)],
    fee_bps: Annotated[Decimal, Query(ge=0, le=1000)],
    slippage_bps: Annotated[Decimal, Query(ge=0, le=1000)],
    limit: Annotated[int, Query(ge=51, le=MAX_BARS)] = 500,
) -> dict:
    engine = get_engine(services, market_id)
    if engine.spec.asset_class is not AssetClass.EQUITY:
        raise HTTPException(status_code=422, detail="equity_market_required")
    try:
        adapter = services.data_sources.get(adapter_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown_adapter") from exc
    if market_id not in adapter.info.markets or adapter.info.requires_network:
        raise HTTPException(status_code=422, detail="market_or_local_adapter_mismatch")
    try:
        config = ReplayConfig(initial_cash, entry_budget, fee_bps, slippage_bps)
        now = services.clock.now()
        # Do not include a potentially open daily candle.
        bars = adapter.fetch_candles(symbol, Timeframe.D1, end=now - timedelta(days=1), limit=limit)
        report = research(engine, adapter.info.id, symbol, bars, now, config)
    except (DataSourceError, ValueError, OSError, ArithmeticError) as exc:
        detail = "research_dataset_or_parameters_invalid"
        raise HTTPException(status_code=422, detail=detail) from exc
    return {**report, "sample_limit": limit, "sample_only": True}
