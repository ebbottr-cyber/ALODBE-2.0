"""Operator-only terminal overview. Local accounting uses one read transaction."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends

from alodbe.api.deps import get_services
from alodbe.core.clock import utc_iso
from alodbe.data.news_snapshot import read_news
from alodbe.markets.automation import market_automation
from alodbe.markets.etre_bridge import read_etre_status
from alodbe.paper.ledger import LedgerError
from alodbe.services import Services

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
Svc = Annotated[Services, Depends(get_services)]
ZERO = Decimal(0)
POSITION_LIMIT = 100


def _auto_account(services: Services, market_id: str) -> dict | None:
    account_id = services.auto.get(market_id).status()["account_id"]
    if account_id is None:
        return None
    try:
        return services.ledger.get_account(account_id)
    except LedgerError:
        return None


@router.get("")
def overview(services: Svc) -> dict:
    now = services.clock.now()
    with services.db.connection() as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        accounts = {
            row["id"]: {
                "id": row["id"],
                "name": row["name"],
                "market_id": row["market_id"],
                "currency": row["currency"],
                "initial_cash": Decimal(row["initial_cash"]),
                "cash": Decimal(row["cash"]),
                "equity": Decimal(row["cash"]),
                "unrealized_pnl_last_fill": ZERO,
                "open_positions": 0,
            }
            for row in conn.execute("SELECT * FROM paper_accounts ORDER BY id")
        }
        positions = []
        position_count = 0
        for row in conn.execute(
            "SELECT * FROM paper_positions ORDER BY updated_at DESC,account_id,symbol"
        ):
            qty = Decimal(row["quantity"])
            if qty == 0:
                continue
            account = accounts[row["account_id"]]
            mark = Decimal(row["last_price"])
            avg = Decimal(row["avg_price"])
            pnl = qty * (mark - avg)
            account["equity"] += qty * mark
            account["unrealized_pnl_last_fill"] += pnl
            account["open_positions"] += 1
            position_count += 1
            if len(positions) < POSITION_LIMIT:
                positions.append(
                    {
                        "account_id": account["id"],
                        "market_id": account["market_id"],
                        "currency": account["currency"],
                        "symbol": row["symbol"],
                        "quantity": str(qty),
                        "avg_price": str(avg),
                        "last_fill_price": str(mark),
                        "unrealized_pnl_last_fill": str(pnl),
                        "updated_at": row["updated_at"],
                    }
                )
        jobs = dict(
            conn.execute("SELECT status,COUNT(*) FROM ai_training_jobs GROUP BY status").fetchall()
        )
        kill = services.risk.kill_switch_active(conn)
        last_fills = dict(
            conn.execute(
                "SELECT a.market_id, MAX(f.filled_at) FROM paper_fills f "
                "JOIN paper_accounts a ON a.id=f.account_id GROUP BY a.market_id"
            ).fetchall()
        )
        limits = {e.id: services.risk.get_limits(e.id, conn) for e in services.markets.all()}
    totals = defaultdict(
        lambda: {
            "initial_cash": ZERO,
            "cash": ZERO,
            "equity": ZERO,
            "net_pnl_last_fill": ZERO,
            "open_positions": 0,
        }
    )
    rows = []
    for account in accounts.values():
        account["net_pnl_last_fill"] = account["equity"] - account["initial_cash"]
        for key in totals[account["currency"]]:
            totals[account["currency"]][key] += account[key]
        rows.append({k: str(v) if isinstance(v, Decimal) else v for k, v in account.items()})
    bealod_status = services.bealod_shadow.status()
    per_market: dict[str, dict] = defaultdict(lambda: {"accounts": 0, "open_positions": 0})
    for account in accounts.values():
        per_market[account["market_id"]]["accounts"] += 1
        per_market[account["market_id"]]["open_positions"] += account["open_positions"]
    integrations = [
        {"id": i.descriptor.id, "status": i.status().value} for i in services.integrations.all()
    ]
    return {
        "observed_at": utc_iso(now),
        "trading_mode": "paper",
        "real_orders_allowed": False,
        "internal_kill_switch_active": kill,
        # ETRE's own worker stays outside ALODBE risk; ETRE *signals* executed by the
        # ALODBE Binance worker do pass central risk (see markets/etre_signals.py).
        "external_etre_risk_linked": False,
        "portfolio": {
            "scope": "internal_paper_only",
            "marking": "last_fill_or_server_quote_mark_not_streaming",
            "totals_by_currency": [
                {
                    "currency": currency,
                    **{k: str(v) if isinstance(v, Decimal) else v for k, v in values.items()},
                }
                for currency, values in sorted(totals.items())
            ],
            "accounts": rows,
            "positions": positions,
            "position_count": position_count,
            "positions_truncated": position_count > POSITION_LIMIT,
            "daily_equity_change": None,
        },
        "markets": [
            {
                "id": e.id,
                "name": e.spec.name,
                "state": e.state().value,
                "session_open_now": e.is_session_open(now),
                "execution_quote_configured": services.quotes.is_configured(e.id),
                "paper_accounts": per_market[e.id]["accounts"],
                "open_positions": per_market[e.id]["open_positions"],
                "last_paper_fill_at": last_fills.get(e.id),
                "risk": {
                    "trading_enabled": limits[e.id].trading_enabled,
                    "kill_switch_active": kill,
                    "max_daily_loss": str(limits[e.id].max_daily_loss),
                    "max_drawdown_pct": str(limits[e.id].max_drawdown_pct),
                    "max_open_positions": limits[e.id].max_open_positions,
                },
                **market_automation(
                    e,
                    worker=services.auto.get(e.id),
                    champion=services.promotions.champion(e.id),
                    account=_auto_account(services, e.id),
                ),
            }
            for e in services.markets.all()
        ],
        "etre": read_etre_status(services.settings.etre_status_file, now),
        "bealod": bealod_status,
        "research_resources": services.research_gate.status(),
        "academy": {
            "integrations": integrations,
            "jobs": {k: jobs.get(k, 0) for k in ("queued", "running", "succeeded", "failed")},
            "model_execution_authorized": False,
        },
        "office": services.office.status(refresh=True, wait=False),
        "news": read_news(services.settings.data_dir / "news-snapshot.json", now),
    }
