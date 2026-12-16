"""Automatic Paper workers: operator activation, start/stop, status, Academy metrics."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from alodbe.api.deps import get_engine, get_services
from alodbe.auto import academy, learning
from alodbe.auto.trades import recent_trades
from alodbe.data.delayed_equity import LIVE_MODE
from alodbe.data.delayed_equity import MODE as DELAYED_MODE
from alodbe.paper.ledger import LedgerError
from alodbe.services import Services

router = APIRouter(prefix="/api/auto-paper", tags=["auto-paper"])
Svc = Annotated[Services, Depends(get_services)]


class ActivateBody(BaseModel):
    account_id: int
    confirmation: str = Field(max_length=200)
    note: str = Field(max_length=500)


class StopBody(BaseModel):
    note: str = Field(default="", max_length=500)


def _worker(services: Services, market_id: str):
    engine = get_engine(services, market_id)
    return services.auto.get(engine.id)


@router.get("")
def overview(services: Svc) -> dict:
    return {
        "mode": "paper",
        "real_orders_allowed": False,
        "workers": services.auto.status(),
        "blockers": {m: w.automation.preflight() for m, w in services.auto.workers.items()},
    }


@router.get("/universe")
def universe(services: Svc) -> dict:
    """Configured symbols per equity market and where their daily history comes from."""
    from alodbe.auto.signals import universe_report

    out = {}
    for market_id, worker in services.auto.workers.items():
        signals = getattr(worker.automation, "signals", None)
        if signals is None or not market_id.startswith(("bist", "nasdaq", "nyse", "xetra")):
            continue
        out[market_id] = universe_report(market_id, signals.universe(), services.data_sources)
    return {"markets": out, "execution_price_source": False}


@router.get("/{market_id}")
def detail(market_id: str, services: Svc) -> dict:
    worker = _worker(services, market_id)
    return {
        "status": worker.status(),
        "blocker": worker.automation.preflight(),
        "events": worker.events(50),
        "trades": recent_trades(services.db, worker.market_id),
        "academy": academy.metrics(
            services.db, worker.market_id, execution_mode=worker.execution_mode
        ),
    }


@router.post("/{market_id}/activate")
def activate(market_id: str, body: ActivateBody, services: Svc) -> dict:
    worker = _worker(services, market_id)
    try:
        status = worker.activate(body.account_id, body.confirmation, body.note)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, LedgerError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {**status, "required_confirmation": worker.activation_phrase(body.account_id)}


@router.post("/{market_id}/start")
def start(market_id: str, services: Svc) -> dict:
    worker = _worker(services, market_id)
    if not worker.start():
        raise HTTPException(status_code=409, detail="operator_activation_required")
    return worker.status()


@router.post("/{market_id}/stop")
def stop(market_id: str, body: StopBody, services: Svc) -> dict:
    return _worker(services, market_id).deactivate(body.note)


@router.post("/{market_id}/cycle")
def cycle(market_id: str, services: Svc) -> dict:
    """Run one cycle now (same code path as the scheduler)."""
    worker = _worker(services, market_id)
    return {"cycle": worker.run_cycle(), "status": worker.status()}


academy_router = APIRouter(prefix="/api/academy", tags=["academy"])


@academy_router.get("/feedback")
def feedback(
    services: Svc,
    market_id: str | None = None,
    execution_mode: Literal["LIVE_QUOTE_PAPER", "DELAYED_AUTO_PAPER"] = LIVE_MODE,
) -> dict:
    if market_id is not None:
        get_engine(services, market_id)
    return academy.metrics(services.db, market_id, execution_mode=execution_mode)


class ResolveBody(BaseModel):
    status: str = Field(max_length=20)
    note: str = Field(max_length=500)


@academy_router.get("/learning")
def learning_report(services: Svc, market_id: str | None = None) -> dict:
    """Winners vs losers, faulty signals, drift and degradation evidence (read-only)."""
    if market_id is not None:
        get_engine(services, market_id)
    return learning.analysis(services.db, market_id)


@academy_router.get("/requests")
def learning_requests(services: Svc, market_id: str | None = None) -> list[dict]:
    if market_id is not None:
        get_engine(services, market_id)
    return learning.requests(services.db, market_id)


@academy_router.post("/requests/refresh")
def refresh_learning_requests(services: Svc, market_id: str | None = None) -> list[dict]:
    """Record retrain/quarantine requests from current evidence; no model is changed."""
    if market_id is not None:
        get_engine(services, market_id)
    return learning.refresh_queue(services.db, services.clock, market_id)


@academy_router.post("/requests/{request_id}")
def resolve_learning_request(services: Svc, request_id: int, body: ResolveBody) -> dict:
    try:
        return learning.resolve(services.db, services.clock, request_id, body.status, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class OptimizeBody(BaseModel):
    market_id: str = Field(max_length=40)
    symbol: str = Field(min_length=1, max_length=64)
    adapter_id: str = Field(max_length=80)
    timeframe: str = Field(default="1d", max_length=4)
    families: list[str] | None = Field(default=None, max_length=10)


@academy_router.post("/optimizations", status_code=202)
def start_optimization(services: Svc, body: OptimizeBody) -> dict:
    """Walk-forward strategy search on stored history; the report never activates anything."""
    get_engine(services, body.market_id)
    try:
        return services.optimizations.submit(
            body.market_id, body.symbol, body.adapter_id, body.timeframe, body.families
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown_data_source") from exc
    except ValueError as exc:  # includes ResearchBlocked (busy / memory)
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@academy_router.get("/optimizations")
def list_optimizations(services: Svc, market_id: str | None = None) -> list[dict]:
    return services.optimizations.list(market_id)


@academy_router.get("/optimizations/{run_id}")
def get_optimization(services: Svc, run_id: int) -> dict:
    try:
        return services.optimizations.get(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="optimization_not_found") from exc


class ReplayBody(BaseModel):
    market_id: str = Field(max_length=40)
    symbol: str = Field(min_length=1, max_length=64)
    adapter_id: str = Field(max_length=80)
    timeframe: str = Field(default="1d", max_length=4)
    start: datetime | None = None
    end: datetime | None = None
    initial_cash: Decimal | None = Field(default=None, gt=0, le=10**9)
    fee_bps: Decimal | None = Field(default=None, ge=0, lt=1000)
    slippage_bps: Decimal | None = Field(default=None, ge=0, lt=1000)


@academy_router.post("/replays")
def run_replay(services: Svc, body: ReplayBody) -> dict:
    """Equity REPLAY research run (BIST/NASDAQ/NYSE/XETRA); never touches the paper ledger."""
    get_engine(services, body.market_id)
    try:
        return services.replays.run(
            body.market_id,
            body.symbol,
            body.adapter_id,
            body.timeframe,
            body.start,
            body.end,
            body.initial_cash,
            body.fee_bps,
            body.slippage_bps,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown_data_source") from exc
    except ValueError as exc:  # includes ResearchBlocked and invalid parameters
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@academy_router.get("/replays")
def list_replays(services: Svc, market_id: str | None = None) -> list[dict]:
    return services.replays.list(market_id)


@academy_router.get("/replays/{run_id}")
def get_replay(services: Svc, run_id: int) -> dict:
    try:
        return services.replays.get(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="replay_not_found") from exc


@academy_router.get("/v2")
def academy_v2(
    services: Svc, mode: Literal["all", "live", "delayed", "replay"] = "all", limit: int = 100
) -> dict:
    """Expose distinct evidence streams. Fixture fills stay out of production reports."""
    limit = max(1, min(limit, 500))
    with services.db.connection() as conn:
        live = (
            [
                {**dict(row), "execution_mode": LIVE_MODE}
                for row in conn.execute(
                    "SELECT * FROM academy_feedback WHERE fixture=0 "
                    "AND (execution_mode IN (?, 'LIVE_PAPER') OR execution_mode IS NULL) "
                    "ORDER BY id DESC LIMIT ?",
                    (LIVE_MODE, limit),
                )
            ]
            if mode in ("all", "live")
            else []
        )
        delayed = (
            [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM academy_feedback WHERE fixture=0 AND execution_mode=? "
                    "ORDER BY id DESC LIMIT ?",
                    (DELAYED_MODE, limit),
                )
            ]
            if mode in ("all", "delayed")
            else []
        )
    return {
        "live_paper": live,
        "delayed_paper": delayed,
        "replay": services.replays.academy_rows(limit) if mode in ("all", "replay") else [],
    }
