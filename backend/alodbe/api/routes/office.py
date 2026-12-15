"""Existing office integration: health observation and scoped coordination snapshot."""

from typing import Annotated

from fastapi import APIRouter, Depends

from alodbe.api.deps import get_services
from alodbe.core.clock import utc_iso
from alodbe.services import Services

router = APIRouter(prefix="/api/office", tags=["office"])
Svc = Annotated[Services, Depends(get_services)]


@router.get("/status")
def status(services: Svc) -> dict:
    return services.office.status(refresh=True)


@router.get("/snapshot")
def snapshot(services: Svc) -> dict:
    """Read-only coordination facts. No tokens, account names, holdings or prompts."""
    now = services.clock.now()
    with services.db.connection() as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        counts = dict(
            conn.execute(
                "SELECT market_id,COUNT(*) FROM paper_accounts GROUP BY market_id"
            ).fetchall()
        )
        jobs = dict(
            conn.execute(
                "SELECT status,COUNT(*) FROM ai_training_jobs GROUP BY status"
            ).fetchall()
        )
        kill = services.risk.kill_switch_active(conn)
        markets = [
            {
                "id": e.id,
                "currency": e.spec.quote_currency,
                "state": e.state().value,
                "session_open_now": e.is_session_open(now),
                "paper_accounts_internal": counts.get(e.id, 0),
                "execution_quote_configured": services.quotes.is_configured(e.id),
                "external_execution": e.id == "binance_futures",
                "internal_risk_limits": (
                    None
                    if e.id == "binance_futures"
                    else services.risk.get_limits(e.id, conn).model_dump(mode="json")
                ),
            }
            for e in services.markets.all()
        ]
    return {
        "schema": "alodbe.office_snapshot.v1",
        "observed_at": utc_iso(now),
        "scope": "read_only_coordination",
        "trading_mode": "paper",
        "real_orders_allowed": False,
        "office_execution_authorized": False,
        "decision_exchange_enabled": False,
        "internal_kill_switch_active": kill,
        "kill_switch_scope": "alodbe_internal_paper_only",
        "external_etre_risk_linked": False,
        "markets": markets,
        "training_job_counts": {
            k: jobs.get(k, 0) for k in ("queued", "running", "succeeded", "failed")
        },
        "integrations": [
            {"id": i.descriptor.id, "status": i.status().value}
            for i in services.integrations.all()
        ],
        "office_health": services.office.status(),
    }
