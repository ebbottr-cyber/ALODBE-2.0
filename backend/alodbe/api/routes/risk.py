from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from alodbe.api.deps import get_engine, get_services
from alodbe.risk.models import RiskLimits
from alodbe.services import Services

router = APIRouter(prefix="/api/risk", tags=["risk"])
Svc = Annotated[Services, Depends(get_services)]


class KillSwitchBody(BaseModel):
    active: bool


@router.get("")
def overview(services: Svc) -> dict:
    return {
        "kill_switch_active": services.risk.kill_switch_active(),
        "kill_switch_scope": "alodbe_internal_paper_only",
        "external_markets": ["binance_futures"],
        # The external ETRE worker's own ledger stays outside; ALODBE's Binance paper
        # worker (ETRE signal contract) is inside this risk manager.
        "external_risk_linked": False,
        "binance_alodbe_paper_worker_risk_linked": True,
        "limits": {
            e.id: services.risk.get_limits(e.id).model_dump(mode="json")
            for e in services.markets.all()
        },
    }


@router.get("/limits/{market_id}")
def get_limits(market_id: str, services: Svc) -> dict:
    engine = get_engine(services, market_id)
    return services.risk.get_limits(engine.id).model_dump(mode="json")


@router.put("/limits/{market_id}")
def put_limits(market_id: str, body: RiskLimits, services: Svc) -> dict:
    engine = get_engine(services, market_id)
    # Binance limits govern ALODBE's own Binance paper worker (ETRE signals executed in
    # the ALODBE ledger). The external ETRE worker's own ledger is not affected.
    try:
        return services.risk.set_limits(engine, body).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/kill-switch")
def kill_switch(body: KillSwitchBody, services: Svc) -> dict:
    services.risk.set_kill_switch(body.active)
    return {"kill_switch_active": services.risk.kill_switch_active()}
