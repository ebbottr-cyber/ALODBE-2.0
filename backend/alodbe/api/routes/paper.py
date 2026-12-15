from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from alodbe.api.deps import get_engine, get_services
from alodbe.core.safety import LiveTradingForbiddenError, TradingMode, assert_paper_mode
from alodbe.data.base import DataSourceError
from alodbe.markets.base import OrderRequest, OrderValidationError
from alodbe.paper.ledger import LedgerError
from alodbe.services import Services

router = APIRouter(prefix="/api/paper", tags=["paper"])
Svc = Annotated[Services, Depends(get_services)]


class CreateAccountBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    market_id: str
    initial_cash: Decimal = Field(gt=0, description="Paper balance chosen by the user")
    fee_bps: Decimal = Field(default=Decimal(0), ge=0, le=1000)


class OrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=64)
    side: Literal["buy", "sell"]
    quantity: Decimal = Field(gt=0)
    price: Decimal | None = Field(default=None, gt=0, description="Optional expected quote")
    price_source: str | None = Field(default=None, min_length=1, max_length=200)
    order_type: Literal["market"] = "market"
    mode: Literal["paper", "live"] = "paper"


@router.get("/accounts")
def list_accounts(services: Svc) -> list[dict]:
    return services.ledger.list_accounts()


@router.post("/accounts", status_code=201)
def create_account(body: CreateAccountBody, services: Svc) -> dict:
    engine = get_engine(services, body.market_id)
    try:
        return services.ledger.create_account(engine, body.name, body.initial_cash, body.fee_bps)
    except LedgerError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _account(services: Services, account_id: int) -> dict:
    try:
        return services.ledger.get_account(account_id)
    except LedgerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/accounts/{account_id}")
def get_account(account_id: int, services: Svc) -> dict:
    return _account(services, account_id)


@router.get("/accounts/{account_id}/positions")
def positions(account_id: int, services: Svc) -> list[dict]:
    _account(services, account_id)
    return services.ledger.positions(account_id)


@router.get("/accounts/{account_id}/orders")
def orders(account_id: int, services: Svc) -> list[dict]:
    _account(services, account_id)
    return services.ledger.orders(account_id)


@router.post("/accounts/{account_id}/orders", status_code=201)
def place_order(account_id: int, body: OrderBody, services: Svc) -> dict:
    account = _account(services, account_id)
    engine = get_engine(services, account["market_id"])
    try:
        mode = TradingMode(body.mode)
        assert_paper_mode(mode, context="paper API")
        if engine.id == "binance_futures":
            raise HTTPException(status_code=503, detail="binance_execution_managed_by_etre")
        if engine.id == "bealod_solana":
            raise HTTPException(status_code=503, detail="bealod_execution_requires_size_quote")
        symbol = engine.normalize_symbol(body.symbol)
        quote = services.quotes.resolve(engine.id, symbol, body.side, body.quantity)
        # Clients may assert a price/source, but never choose the execution price.
        if body.price is not None and body.price != quote.price:
            raise HTTPException(status_code=409, detail="expected_price_mismatch")
        if body.price_source is not None and body.price_source != quote.source_id:
            raise HTTPException(status_code=409, detail="expected_price_source_mismatch")
        req = OrderRequest(
            symbol=symbol,
            side=body.side,
            quantity=body.quantity,
            price=quote.price,
            price_source=quote.source_id,
            order_type=body.order_type,
            mode=mode,
        )
        result = services.ledger.place_order(account_id, engine, req, quote=quote)
    except LiveTradingForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DataSourceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (OrderValidationError, LedgerError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "order_id": result.order_id,
        "status": result.status,
        "approved": result.decision.approved,
        "reasons": list(result.decision.reasons),
        "fill_id": result.fill_id,
    }
