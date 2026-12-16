from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from alodbe.ai.contracts import IntegrationUnavailableError
from alodbe.api.deps import get_services
from alodbe.core.resources import ResearchBlocked
from alodbe.data.base import DataSourceError
from alodbe.services import Services

router = APIRouter(prefix="/api/ai", tags=["ai-academy"])
Svc = Annotated[Services, Depends(get_services)]


class RegisterModelBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    integration: str
    market_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class TrainBody(BaseModel):
    adapter_id: str
    symbol: str
    timeframe: str
    start: str | None = None
    end: str | None = None


@router.get("/integrations")
def integrations(services: Svc) -> list[dict]:
    return [i.describe() for i in services.integrations.all()]


@router.get("/integrations/not-integrated")
def not_integrated() -> list[dict]:
    """Requested tools without an adapter: listed so the panel never implies they exist."""
    from alodbe.ai.integrations.catalog import NOT_INTEGRATED

    return [dict(item) for item in NOT_INTEGRATED]


@router.get("/models")
def list_models(services: Svc) -> list[dict]:
    return services.models.list()


@router.post("/models", status_code=201)
def register_model(body: RegisterModelBody, services: Svc) -> dict:
    if body.market_id is not None and body.market_id not in services.markets:
        raise HTTPException(status_code=404, detail=f"unknown market: {body.market_id}")
    try:
        return services.models.register(body.name, body.integration, body.market_id, body.params)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/models/{model_id}/train", status_code=202)
def train(model_id: int, body: TrainBody, services: Svc) -> dict:
    try:
        return services.training.submit(model_id, body.model_dump())
    except (IntegrationUnavailableError, ResearchBlocked) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(services: Svc, model_id: int | None = None) -> list[dict]:
    return services.training.list_jobs(model_id)


@router.get("/jobs/{job_id}/artifact")
def artifact_metadata(job_id: int, services: Svc) -> dict:
    try:
        return services.training.artifact_metadata(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@router.get("/jobs/{job_id}/evaluation")
def evaluate_artifact(job_id: int, services: Svc, compare_job_id: int | None = None) -> dict:
    try:
        return services.training.review_artifact(job_id, compare_job_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail="research_job_artifact_or_dataset_missing"
        ) from exc
    except (ValueError, DataSourceError, IntegrationUnavailableError, ResearchBlocked) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class PromoteBody(BaseModel):
    confirmation: str = Field(min_length=1, max_length=200)
    note: str = Field(min_length=1, max_length=500)


@router.get("/models/{model_id}/promotion-gate")
def promotion_gate(model_id: int, services: Svc) -> dict:
    try:
        gate = services.promotions.gate(model_id)
        model = services.models.get(model_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    return {**gate, "required_confirmation": services.promotions.promotion_phrase(model)}


@router.post("/models/{model_id}/promote")
def promote(model_id: int, body: PromoteBody, services: Svc) -> dict:
    try:
        return services.promotions.promote(model_id, body.confirmation, body.note)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/markets/{market_id}/rollback")
def rollback(market_id: str, body: PromoteBody, services: Svc) -> dict:
    if market_id not in services.markets:
        raise HTTPException(status_code=404, detail="unknown_market")
    try:
        champion = services.promotions.rollback(market_id, body.confirmation, body.note)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"market_id": market_id, "champion": champion, "execution_authorized": False}


@router.get("/promotions")
def promotions(services: Svc, market_id: str | None = None) -> list[dict]:
    return services.promotions.history(market_id)
