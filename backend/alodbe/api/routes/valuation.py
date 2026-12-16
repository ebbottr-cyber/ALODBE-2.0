"""Operator-supplied cash-flow scenarios. No financial data is inferred."""

from decimal import Decimal, localcontext
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/research/valuation", tags=["research"])

Cash = Annotated[Decimal, Field(gt=0, le=10**15, max_digits=20, decimal_places=8)]
Growth = Annotated[Decimal, Field(ge=Decimal("-0.95"), le=Decimal("2"), decimal_places=6)]


class DcfAssumptions(BaseModel):
    currency: Literal["TRY", "USD", "EUR"]
    base_free_cash_flow: Cash
    annual_growth: Growth
    discount_rate: Annotated[Decimal, Field(gt=0, le=1, decimal_places=6)]
    terminal_growth: Annotated[Decimal, Field(ge=Decimal("-0.2"), lt=1, decimal_places=6)]
    years: Annotated[int, Field(ge=1, le=15)]
    reference_enterprise_value: Cash | None = None


def _enterprise_value(
    cash_flow: Decimal, growth: Decimal, discount: Decimal, terminal: Decimal, years: int
) -> Decimal:
    flow = cash_flow
    total = Decimal(0)
    for year in range(1, years + 1):
        flow *= 1 + growth
        total += flow / (1 + discount) ** year
    terminal_value = flow * (1 + terminal) / (discount - terminal)
    return total + terminal_value / (1 + discount) ** years


def _implied_growth(body: DcfAssumptions) -> Decimal | None:
    reference = body.reference_enterprise_value
    if reference is None:
        return None
    low, high = Decimal("-0.95"), Decimal("2")

    def at(growth: Decimal) -> Decimal:
        return _enterprise_value(
            body.base_free_cash_flow, growth, body.discount_rate, body.terminal_growth, body.years
        )

    if not at(low) <= reference <= at(high):
        return None
    for _ in range(48):
        center = (high + low) / 2
        if at(center) < reference:
            low = center
        else:
            high = center
    return ((high + low) / 2).quantize(Decimal("0.000001"))


@router.post("/dcf")
def dcf(body: DcfAssumptions) -> dict:
    # Projected cash flows can grow beyond the precision of the default context.
    with localcontext() as context:
        context.prec = 42
        return evaluate(body)


def evaluate(body: DcfAssumptions) -> dict:
    if body.discount_rate <= body.terminal_growth:
        raise HTTPException(status_code=422, detail="discount_rate_must_exceed_terminal_growth")
    sensitivity = []
    step = Decimal("0.01")
    for discount in (body.discount_rate - step, body.discount_rate, body.discount_rate + step):
        for terminal in (
            body.terminal_growth - step,
            body.terminal_growth,
            body.terminal_growth + step,
        ):
            if discount <= 0 or discount <= terminal:
                value = None
            else:
                value = _enterprise_value(
                    body.base_free_cash_flow, body.annual_growth, discount, terminal, body.years
                )
            sensitivity.append(
                {
                    "discount_rate": str(discount),
                    "terminal_growth": str(terminal),
                    "enterprise_value": str(value.quantize(Decimal("0.01")))
                    if value is not None
                    else None,
                }
            )
    implied = _implied_growth(body)
    return {
        "source": "operator_assumptions",
        "method": "discounted_unlevered_cash_flows_gordon_terminal",
        "currency": body.currency,
        "enterprise_value": sensitivity[4]["enterprise_value"],
        "implied_annual_growth": str(implied) if implied is not None else None,
        "reference_enterprise_value": str(body.reference_enterprise_value)
        if body.reference_enterprise_value is not None
        else None,
        "sensitivity": sensitivity,
        "execution_allowed": False,
    }
