from typing import Annotated

from fastapi import APIRouter, Depends

from alodbe.api.deps import get_services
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
