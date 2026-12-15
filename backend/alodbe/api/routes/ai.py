from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from alodbe.ai.contracts import IntegrationUnavailableError
from alodbe.api.deps import get_services
from alodbe.core.resources import ResearchBlocked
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
