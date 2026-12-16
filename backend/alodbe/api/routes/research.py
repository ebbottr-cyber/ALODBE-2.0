"""Read-only analytics over explicitly selected historical sources."""

from datetime import timedelta
from decimal import Decimal, DecimalException
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from alodbe.api.deps import get_services
from alodbe.api.routes.data import instruments, read_history
from alodbe.core.resources import ResearchBlocked
from alodbe.data.base import Candle, Timeframe
from alodbe.data.news_snapshot import read_news
from alodbe.data.official_news import Region, merge_news
from alodbe.data.technical import summarize
from alodbe.services import Services

router = APIRouter(prefix="/api/research", tags=["research"])
Svc = Annotated[Services, Depends(get_services)]
Identifier = Annotated[str, Query(min_length=1, max_length=200)]


def aligned_returns(left: list[Candle], right: list[Candle]) -> tuple[list[Decimal], list[Decimal]]:
    """Pair only returns covering identical, consecutive observed endpoints."""

    def returns(bars: list[Candle]) -> dict:
        return {
            (previous.open_time, current.open_time): current.close / previous.close - 1
            for previous, current in zip(bars, bars[1:], strict=False)
            if current.open_time > previous.open_time
        }

    a, b = returns(left), returns(right)
    common = sorted(a.keys() & b.keys())
    return [a[key] for key in common], [b[key] for key in common]


@router.get("/cross-asset")
def cross_asset(
    services: Svc,
    market_id: Identifier,
    adapter_id: Identifier,
    symbol: Identifier,
    other_market_id: Identifier,
    other_adapter_id: Identifier,
    other_symbol: Identifier,
    limit: Annotated[int, Query(ge=31, le=500)] = 180,
    lag: Annotated[int, Query(ge=-5, le=5)] = 0,
) -> dict:
    now = services.clock.now()
    end = now - timedelta(days=1)
    try:
        with services.research_gate.reserve("cross_asset"):
            left = read_history(
                services,
                market_id,
                adapter_id,
                symbol,
                Timeframe.D1,
                limit,
                end=end,
                indexed_only=True,
            )
            right = read_history(
                services,
                other_market_id,
                other_adapter_id,
                other_symbol,
                Timeframe.D1,
                limit,
                end=end,
                indexed_only=True,
            )
    except ResearchBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if any(len({bar.open_time for bar in bars}) != len(bars) for bars in (left, right)):
        raise HTTPException(status_code=422, detail="duplicate_bar_timestamps")
    a, b = aligned_returns(left, right)
    if lag > 0:
        a, b = a[:-lag], b[lag:]
    elif lag < 0:
        a, b = a[-lag:], b[:lag]
    result = None
    beta = None
    reason = "insufficient_aligned_returns"
    if len(a) >= 30:
        mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
        da = [value - mean_a for value in a]
        db = [value - mean_b for value in b]
        var_a, var_b = sum(value * value for value in da), sum(value * value for value in db)
        if var_a and var_b:
            cov = sum(x * y for x, y in zip(da, db, strict=True))
            result = float(max(Decimal(-1), min(Decimal(1), cov / (var_a * var_b).sqrt())))
            beta = str(cov / var_b)
            reason = None
        else:
            reason = "constant_return_series"
    return {
        "status": "HISTORICAL" if result is not None else "UNAVAILABLE",
        "observed_at": now.isoformat(),
        "timeframe": Timeframe.D1.value,
        "method": "pearson_simple_returns_exact_consecutive_timestamp_pairs",
        "source_a": {"market_id": market_id, "adapter_id": adapter_id, "symbol": symbol},
        "source_b": {
            "market_id": other_market_id,
            "adapter_id": other_adapter_id,
            "symbol": other_symbol,
        },
        "observations": len(a),
        "lag_observations": lag,
        "beta_a_vs_b": beta,
        "minimum_observations": 30,
        "correlation": result,
        "reason": reason,
        "execution_allowed": False,
    }


@router.get("/news")
def news_snapshot(services: Svc) -> dict:
    return read_news(services.settings.data_dir / "news-snapshot.json", services.clock.now())


@router.get("/news/feed")
def news(request: Request, services: Svc, region: Region | None = None) -> dict:
    now = services.clock.now()
    local = read_news(services.settings.data_dir / "news-snapshot.json", now)
    return merge_news(local, request.app.state.official_news, now, region)


@router.get("/technical-scan")
def technical_scan(
    services: Svc,
    market_id: Identifier,
    q: Annotated[str, Query(max_length=200)] = "",
    after: Annotated[str, Query(max_length=200)] = "",
    profile: Literal["all", "trend", "breakout", "volume_spike", "oversold"] = "all",
) -> dict:
    """Scan one bounded page from one market. Ranks are local to the selected page."""
    page = instruments(services, market_id, q, after, 16)
    adapter = page["adapter_id"]
    now = services.clock.now()
    rows = []
    unreadable = 0
    if page["status"] == "HISTORICAL":
        try:
            with services.research_gate.reserve("technical_scan"):
                for entry in page["items"]:
                    if Timeframe.D1 not in entry["timeframes"]:
                        continue
                    symbol = entry["symbol"]
                    try:
                        bars = read_history(
                            services,
                            market_id,
                            adapter,
                            symbol,
                            Timeframe.D1,
                            65,
                            end=now - timedelta(days=1),
                            indexed_only=True,
                        )
                        metrics = summarize(bars)
                    except (HTTPException, DecimalException) as exc:
                        if isinstance(exc, HTTPException) and exc.status_code != 422:
                            raise
                        unreadable += 1
                        continue
                    if not metrics:
                        continue
                    relative_volume = metrics["relative_volume20"]
                    rsi = metrics["rsi14_simple"]
                    flags = {
                        "trend": metrics["above_sma20"]
                        and Decimal(metrics["return_20_pct"] or "0") > 0,
                        "breakout": metrics["breakout20"],
                        "volume_spike": relative_volume is not None
                        and Decimal(relative_volume) >= 2,
                        "oversold": rsi is not None and Decimal(rsi) < 30,
                    }
                    if profile != "all" and not flags[profile]:
                        continue
                    rows.append(
                        {
                            "symbol": symbol,
                            "sample_rows": len(bars),
                            "last_bar_at": bars[-1].open_time.isoformat(),
                            "reasons": [key for key, value in flags.items() if value],
                            "metrics": metrics,
                        }
                    )
        except ResearchBlocked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        **{key: value for key, value in page.items() if key != "items"},
        "profile": profile,
        "timeframe": Timeframe.D1.value,
        "observed_at": now.isoformat(),
        "source_universe_page_size": len(page["items"]),
        "unreadable_series": unreadable,
        "items": sorted(
            rows, key=lambda row: Decimal(row["metrics"]["return_1_pct"]), reverse=True
        ),
    }


@router.get("/paper-fills/{account_id}")
def paper_fills(
    services: Svc,
    account_id: int,
    before_at: Annotated[str | None, Query(max_length=50)] = None,
    before_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    """Bounded account-level history from the existing paper ledger."""
    if (before_at is None) != (before_id is None):
        raise HTTPException(status_code=422, detail="incomplete_fill_cursor")
    with services.db.connection() as conn:
        conn.execute("PRAGMA query_only = ON")
        account = conn.execute(
            "SELECT market_id,currency FROM paper_accounts WHERE id=?", (account_id,)
        ).fetchone()
        if account is None:
            raise HTTPException(status_code=404, detail="unknown_paper_account")
        query = (
            "SELECT id, symbol, side, quantity, price, fee, realized_pnl, "
            "price_source, filled_at FROM paper_fills WHERE account_id=?"
        )
        params: list[int | str] = [account_id]
        if before_at is not None and before_id is not None:
            query += " AND (filled_at,id) < (?,?)"
            params.extend([before_at, before_id])
        query += " ORDER BY filled_at DESC, id DESC LIMIT ?"
        rows = conn.execute(query, [*params, limit + 1]).fetchall()
    fills = [dict(row) for row in rows[:limit]]
    last = fills[-1] if len(rows) > limit else None
    return {
        "account_id": account_id,
        "market_id": account["market_id"],
        "currency": account["currency"],
        "mode": "PAPER_LEDGER",
        "items": fills,
        "next_cursor": {"at": last["filled_at"], "id": last["id"]} if last else None,
    }
