from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import islice
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from alodbe.api.deps import get_services
from alodbe.core.resources import ResearchBlocked
from alodbe.data.base import Candle, DataSourceError, Timeframe
from alodbe.data.candles import BinanceKlines, CandleStore, GeckoTerminalOhlcv
from alodbe.data.csv_adapter import CsvFileAdapter
from alodbe.data.equity_updates import EQUITY_MARKETS
from alodbe.data.quality import assess_candles
from alodbe.data.quotes import check_quote_source, validate_quote
from alodbe.data.v131_archive import V131_MARKETS
from alodbe.markets.base import OrderValidationError
from alodbe.services import Services

router = APIRouter(prefix="/api/data", tags=["data"])
Svc = Annotated[Services, Depends(get_services)]


@router.get("/sources")
def sources(services: Svc) -> list[dict]:
    out = []
    for a in services.data_sources.all():
        h = a.health()
        out.append(
            {
                "id": a.info.id,
                "name": a.info.name,
                "markets": list(a.info.markets),
                "is_free": a.info.is_free,
                "requires_network": a.info.requires_network,
                "state": h.state.value,
                "detail": h.detail,
            }
        )
    return out


@router.get("/equity-sync")
def equity_sync(services: Svc) -> dict:
    return {
        market: (
            services.equity_sync.status(market)
            if services.equity_sync is not None
            else {
                "status": "BLOCKED",
                "reason": services.equity_sync_blocker,
                "execution_allowed": False,
            }
        )
        for market in EQUITY_MARKETS
    }


def _binance_stream_status(services) -> dict:
    """Stream health/freshness metrics; NOT_APPROVED unless the operator approved it."""
    transport = getattr(services, "binance_transport", None)
    if transport is None:
        return {"state": "NOT_APPROVED"}
    book = transport.book.status()
    hybrid = services.binance_observations
    return {
        "state": "CONNECTED" if book["connected"] else "DISCONNECTED",
        "book": book,
        "transport": transport.status(),
        "quotes": hybrid.status() if hasattr(hybrid, "status") else None,
    }


@router.get("/observations")
def observation_sources(services: Svc) -> dict:
    return {
        "binance_futures": {
            "configured": services.binance_observations is not None,
            "execution_enabled": False,
            "stream": _binance_stream_status(services),
        },
        "bealod_solana": {
            "configured": services.solana_observations is not None,
            "execution_enabled": False,
        },
    }


@router.get("/observations/binance/{symbol}")
def observe_binance(symbol: str, side: Literal["buy", "sell"], services: Svc) -> dict:
    provider = services.binance_observations
    if provider is None:
        raise HTTPException(status_code=503, detail="binance_observation_source_not_approved")
    try:
        engine = services.markets.get("binance_futures")
        symbol = engine.normalize_symbol(symbol)
        quote = provider.quote(symbol, side)
        check_quote_source(provider, quote)
        validate_quote(quote, engine.id, symbol, side, Decimal(0), services.clock.now())
    except OrderValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DataSourceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "symbol": quote.symbol,
        "side": quote.side,
        "price": str(quote.price),
        "currency": "USDT",
        "available_quantity": str(quote.available_quantity),
        "observed_at": quote.observed_at.isoformat(),
        "source_id": quote.source_id,
        "executable": False,
    }


@router.get("/observations/solana/{mint}")
def observe_solana(mint: str, services: Svc) -> dict:
    provider = services.solana_observations
    if provider is None:
        raise HTTPException(status_code=503, detail="solana_observation_source_not_approved")
    try:
        mint = services.markets.get("bealod_solana").normalize_symbol(mint)
        pools = provider.observe(mint)
    except OrderValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DataSourceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "mint": mint,
        "executable": False,
        "market_timestamp_verified": False,
        "pools": [
            {
                "pair_address": p.pair_address,
                "quote_mint": p.quote_mint,
                "price_usd": str(p.price_usd) if p.price_usd is not None else None,
                "price_sol": str(p.price_sol) if p.price_sol is not None else None,
                "liquidity_usd": str(p.liquidity_usd) if p.liquidity_usd is not None else None,
                "retrieved_at": p.retrieved_at.isoformat(),
                "source_id": p.source_id,
            }
            for p in pools
        ],
    }


@router.get("/quality")
def data_quality(
    services: Svc,
    market_id: str,
    adapter_id: str,
    symbol: Annotated[str, Query(min_length=1, max_length=200)],
    timeframe: Timeframe,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 1000,
) -> dict:
    if market_id not in services.markets:
        raise HTTPException(status_code=404, detail="unknown_market")
    try:
        adapter = services.data_sources.get(adapter_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown_adapter") from exc
    if market_id not in adapter.info.markets or adapter.info.requires_network:
        raise HTTPException(status_code=422, detail="market_or_local_adapter_mismatch")
    try:
        # Large history scans share the single research lease and its memory admission.
        with services.research_gate.reserve("data_quality"):
            bars = adapter.fetch_candles(symbol, timeframe, limit=limit)
            report = assess_candles(
                bars, symbol, timeframe, services.clock.now(), services.markets.get(market_id)
            )
    except ResearchBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (DataSourceError, ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail="dataset_read_or_validation_failed") from exc
    if not report.structurally_valid:
        status = "rejected"
    elif report.candidate_missing_bars or report.irregular_intervals:
        status = "gap_review_required"
    else:
        status = "structural_checks_passed"
    return {
        "market_id": market_id,
        "adapter_id": adapter_id,
        "symbol": symbol,
        "timeframe": timeframe.value,
        "sample_limit": limit,
        "sample_only": True,
        "status": status,
        "quality": asdict(report),
        "execution_allowed": False,
    }


@router.get("/instruments")
def instruments(
    services: Svc,
    market_id: str,
    q: Annotated[str, Query(max_length=200)] = "",
    after: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict:
    """Paginate the indexed V131 universe without scanning the source archive."""
    if market_id not in services.markets:
        raise HTTPException(status_code=404, detail="unknown_market")
    catalog = services.history_catalog
    venue = V131_MARKETS.get(market_id)
    rows = catalog.search_series(*venue, q.strip(), after, limit + 1) if catalog and venue else None
    entries: dict[str, list[str]] = {}
    for symbol, interval in rows or ():
        if interval in Timeframe._value2member_map_:
            entries.setdefault(symbol, []).append(interval)
        else:
            entries.setdefault(symbol, [])
    symbols = list(entries)[:limit]
    return {
        "market_id": market_id,
        "adapter_id": f"v131_{market_id}" if venue else None,
        "currency": services.markets.get(market_id).spec.quote_currency,
        "status": "HISTORICAL" if rows is not None else "UNAVAILABLE",
        "items": [{"symbol": symbol, "timeframes": entries[symbol]} for symbol in symbols],
        "next_cursor": symbols[-1] if len(entries) > limit else None,
    }


STORED_CHART_SOURCES = {
    BinanceKlines.market_id: BinanceKlines.source_id,
    GeckoTerminalOhlcv.market_id: GeckoTerminalOhlcv.source_id,
}


@router.get("/chart-series")
def chart_series(services: Svc, market_id: str) -> dict:
    """Market-specific discovery from existing metadata, without fetching remote prices."""
    if market_id not in services.markets:
        raise HTTPException(status_code=404, detail="unknown_market")
    known = {adapter.info.id: adapter for adapter in services.data_sources.for_market(market_id)}
    updates = f"updates_{market_id}"
    stored = STORED_CHART_SOURCES.get(market_id)
    rows: list[tuple[str, str, str]] = []
    with services.db.connection() as conn:
        conn.execute("PRAGMA query_only=ON")
        if updates in known:
            rows.extend(
                conn.execute(
                    "SELECT ?, s.instrument_id, s.timeframe FROM equity_history_series s "
                    "WHERE s.market_id=? AND EXISTS (SELECT 1 FROM equity_history_bars b "
                    "WHERE b.series_id=s.id LIMIT 1 OFFSET 1) "
                    "ORDER BY s.instrument_id, s.timeframe LIMIT 20",
                    (updates, market_id),
                )
            )
        if stored:
            rows.extend(
                conn.execute(
                    "SELECT source_id, symbol, timeframe FROM data_sync_state WHERE source_id=? "
                    "AND market_id=? AND bars_stored>=2 ORDER BY symbol,timeframe LIMIT 20",
                    (stored, market_id),
                )
            )

    catalog = services.history_catalog
    venue = V131_MARKETS.get(market_id)
    adapter_id = f"v131_{market_id}"
    if catalog and venue and adapter_id in known:
        indexed = catalog.search_series(*venue, "", "", 20, min_bars=2) or []
        rows.extend((adapter_id, symbol, interval) for symbol, interval in indexed)
    csv = known.get(f"csv_{market_id}")
    if isinstance(csv, CsvFileAdapter):
        for path in islice(csv.root.glob("*_*.csv"), 100):
            symbol, interval = path.stem.rsplit("_", 1)
            if path.is_file():
                rows.append((csv.info.id, symbol, interval))
    ranking = {updates: 0, stored: 1, adapter_id: 2}
    choices = sorted(
        set(tuple(row) for row in rows),
        key=lambda row: (ranking.get(row[0], 3), row[2] != "1d", row[1], row[2]),
    )
    return {
        "market_id": market_id,
        "items": [
            {"market_id": market_id, "adapter_id": source, "symbol": symbol, "timeframe": tf}
            for source, symbol, tf in choices
            if symbol and tf in Timeframe._value2member_map_
        ][:80],
    }


def read_history(
    services: Services,
    market_id: str,
    adapter_id: str,
    symbol: str,
    timeframe: Timeframe,
    limit: int,
    *,
    end: datetime | None = None,
    indexed_only: bool = False,
) -> list[Candle]:
    if market_id not in services.markets:
        raise HTTPException(status_code=404, detail="unknown_market")
    try:
        adapter = services.data_sources.get(adapter_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown_adapter") from exc
    if market_id not in adapter.info.markets or adapter.info.requires_network:
        raise HTTPException(status_code=422, detail="market_or_local_adapter_mismatch")
    if (
        indexed_only
        and adapter_id.startswith("v131_")
        and (services.history_catalog is None or not services.history_catalog.ready())
    ):
        raise HTTPException(status_code=409, detail="history_catalog_unavailable")
    try:
        return adapter.fetch_candles(symbol, timeframe, limit=limit, end=end)
    except (DataSourceError, ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail="dataset_read_failed") from exc


@router.get("/chart")
def chart_bars(
    services: Svc,
    market_id: str,
    adapter_id: str,
    symbol: Annotated[str, Query(min_length=1, max_length=200)],
    timeframe: Timeframe = Timeframe.D1,
    limit: Annotated[int, Query(ge=10, le=500)] = 200,
) -> dict:
    """Recent stored bars for the market chart: history only, never a live price."""
    now = services.clock.now()
    attribution = None
    if adapter_id == STORED_CHART_SOURCES.get(market_id):
        cached = CandleStore(services.db).bars(
            adapter_id, market_id, symbol, timeframe.value, limit
        )
        bars = [
            Candle(
                symbol,
                timeframe,
                datetime.fromtimestamp(bar.open_time, UTC),
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
            )
            for bar in cached
            if bar.close_time <= int(now.timestamp())
        ]
        if adapter_id == GeckoTerminalOhlcv.source_id:
            attribution = GeckoTerminalOhlcv.attribution
    else:
        bars = read_history(services, market_id, adapter_id, symbol, timeframe, limit)
    duration = {
        Timeframe.M1: 1,
        Timeframe.M5: 5,
        Timeframe.M15: 15,
        Timeframe.H1: 60,
        Timeframe.H4: 240,
        Timeframe.D1: 1440,
    }[timeframe]
    last_bar = bars[-1].open_time.astimezone(UTC) if bars else None
    age = (
        max(0, int((now - last_bar - timedelta(minutes=duration)).total_seconds()))
        if last_bar
        else None
    )
    return {
        "market_id": market_id,
        "adapter_id": adapter_id,
        "symbol": symbol,
        "timeframe": timeframe.value,
        "bars": [
            {
                "t": b.open_time.isoformat(),
                "o": str(b.open),
                "h": str(b.high),
                "l": str(b.low),
                "c": str(b.close),
                "v": str(b.volume),
            }
            for b in bars[-limit:]
        ],
        "price_kind": "HISTORY",
        "attribution": attribution,
        "data_status": "HISTORICAL" if bars else "UNAVAILABLE",
        "currency": services.markets.get(market_id).spec.quote_currency,
        "observed_at": now.isoformat(),
        "last_bar_at": last_bar.isoformat() if last_bar else None,
        "bar_age_seconds": age,
        "execution_price_source": False,
    }


@router.get("/history")
def history_catalog(services: Svc) -> dict:
    """Per-market coverage of the read-only V131 snapshot, from the derived catalog."""
    catalog = services.history_catalog
    if catalog is None:
        return {"catalog": None, "markets": None, "execution_price_source": False}
    return {
        "catalog": catalog.status(),
        "markets": catalog.market_summary(),
        # Historical bars feed research, backtests and indicator warmup only.
        "execution_price_source": False,
    }


@router.get("/bealod/candidates")
def bealod_candidates(services: Svc) -> dict:
    service = services.bealod_watchlist
    if service is None:
        return {"enabled": False, "reason": "bealod_dynamic_watchlist_not_approved"}
    return {
        "enabled": True,
        "last_scan": service.last,
        "watches": [w.key for w in services.bealod_shadow.watches()],
        "candidates": service.scanner.candidates(),
        "sources": service.scanner.sources(),
        "execution_allowed": False,
    }


@router.post("/bealod/scan")
def bealod_scan(services: Svc) -> dict:
    service = services.bealod_watchlist
    if service is None:
        raise HTTPException(status_code=409, detail="bealod_dynamic_watchlist_not_approved")
    return service.refresh()


@router.get("/candles/health")
def candle_health(services: Svc) -> dict:
    from alodbe.data.candles import CandleStore, IncrementalUpdater

    return {
        "series": IncrementalUpdater(CandleStore(services.db), services.clock).health(),
        "execution_price_source": False,
    }
