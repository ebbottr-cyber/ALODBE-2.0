"""Paper trading ledger (double-checked, append-only fills, SQLite WAL).

Accounting model (documented in docs/ARCHITECTURE.md):
* Cash ledger for every market: ``cash -= signed_qty * price + fee``.
  Shorts credit sale proceeds to cash; equity = cash + sum(signed_qty * last_price).
* Positions track signed quantity and average entry price; realized PnL is booked when a
  position is reduced, closed or flipped.
* Prices are never invented: every fill stores the server-resolved price and its
  ``price_source``. ``last_price`` is the most recent fill price or a validated
  server-owned quote mark (:meth:`PaperLedger.mark_position`); ``marked_at`` says when.
* Every fill, quote mark and worker cycle records an equity mark
  (``paper_equity_marks``). Daily loss is equity versus the *day-start equity*: the
  equity at the market's local midnight, derived from the last reliable equity mark
  before midnight (no fill after it, position marks fresh at that time; for equities a
  mark taken at or after the last session close). If it cannot be derived, the day
  start is unknown and new risk is blocked (``day_start_equity_unknown``); exits stay
  allowed. Drawdown is versus the recorded peak equity.
* Marks are side-correct: a long is marked at a sell (bid) quote, a short at a buy
  (ask) quote.
* Accounts start only with a balance the user explicitly enters.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.delayed_equity import MODE as DELAYED_MODE
from alodbe.data.delayed_equity import SLIPPAGE_BPS, DelayedObservation
from alodbe.data.quotes import ExecutionQuote, validate_quote
from alodbe.markets.base import MarketEngine, OrderRequest
from alodbe.markets.bealod_intents import BealodPaperIntent
from alodbe.markets.bealod_strategy import LEGACY_FEE, LEGACY_STOP_LOSS, LEGACY_TAKE_PROFIT
from alodbe.risk.manager import RiskManager
from alodbe.risk.models import (
    AccountSnapshot,
    MarketExposure,
    PositionView,
    RiskDecision,
    default_mark_age_seconds,
)

BPS = Decimal(10000)
#: A 24/7 market's equity mark must be at most this far before local midnight to
#: serve as the day start (the worker records marks every cycle).
DAY_BOUNDARY_TOLERANCE = timedelta(minutes=15)


class LedgerError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class OrderResult:
    order_id: int
    status: str  # "filled" | "rejected"
    decision: RiskDecision
    fill_id: int | None = None


#: Called inside the fill's write transaction (atomic bookkeeping such as trade
#: lifecycle and Academy feedback). Receives the connection and the fill facts.
AfterFill = Callable[[sqlite3.Connection, dict], None]


def _d(value: str | None) -> Decimal:
    return Decimal(value) if value is not None else Decimal(0)


def apply_fill(
    qty: Decimal, avg: Decimal, signed_trade: Decimal, price: Decimal
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (new_qty, new_avg, realized_pnl) for a fill on an existing position."""
    if qty == 0 or (qty > 0) == (signed_trade > 0):
        new_qty = qty + signed_trade
        new_avg = (abs(qty) * avg + abs(signed_trade) * price) / abs(new_qty)
        return new_qty, new_avg, Decimal(0)
    closing = min(abs(signed_trade), abs(qty))
    direction = Decimal(1) if qty > 0 else Decimal(-1)
    realized = closing * (price - avg) * direction
    new_qty = qty + signed_trade
    if new_qty == 0:
        new_avg = Decimal(0)
    elif (new_qty > 0) != (qty > 0):  # flipped
        new_avg = price
    else:
        new_avg = avg
    return new_qty, new_avg, realized


class PaperLedger:
    def __init__(self, db: Database, risk: RiskManager, clock: Clock) -> None:
        self._db = db
        self._risk = risk
        self._clock = clock

    # --- accounts -------------------------------------------------------------
    def create_account(
        self, engine: MarketEngine, name: str, initial_cash: Decimal, fee_bps: Decimal
    ) -> dict:
        if initial_cash <= 0:
            raise LedgerError("initial_cash must be positive")
        if fee_bps < 0 or fee_bps > 1000:
            raise LedgerError("fee_bps must be between 0 and 1000")
        if not name.strip():
            raise LedgerError("name is required")
        now = utc_iso(self._clock.now())
        with self._db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO paper_accounts(name,market_id,currency,initial_cash,cash,fee_bps,"
                "created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    name.strip(),
                    engine.id,
                    engine.spec.quote_currency,
                    str(initial_cash),
                    str(initial_cash),
                    str(fee_bps),
                    now,
                ),
            )
            account_id = cur.lastrowid
        return self.get_account(account_id)

    def _account_row(self, conn: sqlite3.Connection, account_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            raise LedgerError(f"paper account {account_id} not found")
        return row

    def list_accounts(self) -> list[dict]:
        with self._db.connection() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM paper_accounts ORDER BY id")]
        return [self.get_account(i) for i in ids]

    def get_account(self, account_id: int) -> dict:
        with self._db.connection() as conn:
            row = self._account_row(conn, account_id)
            tz = self._market_tz(row["market_id"])
            snap = self._snapshot(conn, row, tz)
        peak = max(snap.peak_equity or snap.equity, snap.equity)
        return {
            "id": row["id"],
            "name": row["name"],
            "market_id": row["market_id"],
            "currency": row["currency"],
            "initial_cash": row["initial_cash"],
            "cash": row["cash"],
            "fee_bps": row["fee_bps"],
            "equity": str(snap.equity),
            "gross_exposure": str(snap.gross_exposure),
            "open_positions": sum(1 for p in snap.positions if p.quantity != 0),
            "marking": "last_fill_or_server_quote_mark",
            "realized_today": str(snap.realized_today),
            "day_start_equity": (
                str(snap.day_start_equity) if snap.day_start_equity is not None else None
            ),
            "daily_pnl": str(snap.daily_pnl) if snap.daily_pnl is not None else None,
            "peak_equity": str(peak),
            "drawdown_pct": str(((peak - snap.equity) * 100 / peak).quantize(Decimal("0.01")))
            if peak > 0
            else None,
            "created_at": row["created_at"],
        }

    def positions(self, account_id: int) -> list[dict]:
        with self._db.connection() as conn:
            self._account_row(conn, account_id)
            rows = conn.execute(
                "SELECT * FROM paper_positions WHERE account_id=? ORDER BY symbol", (account_id,)
            ).fetchall()
        return [
            {
                "symbol": r["symbol"],
                "quantity": r["quantity"],
                "avg_price": r["avg_price"],
                "last_price": r["last_price"],
                "marked_at": r["marked_at"] or r["updated_at"],
                "mark_source": r["mark_source"] or "last_fill",
                "realized_pnl": r["realized_pnl"],
                "unrealized_pnl": str(
                    _d(r["quantity"]) * (_d(r["last_price"]) - _d(r["avg_price"]))
                ),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def orders(self, account_id: int, limit: int = 100) -> list[dict]:
        with self._db.connection() as conn:
            self._account_row(conn, account_id)
            rows = conn.execute(
                "SELECT o.*, f.price AS fill_price, f.fee AS fee, f.price_source AS price_source "
                "FROM paper_orders o LEFT JOIN paper_fills f ON f.order_id=o.id "
                "WHERE o.account_id=? ORDER BY o.id DESC LIMIT ?",
                (account_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- snapshot --------------------------------------------------------------
    @staticmethod
    def _market_tz(market_id: str) -> ZoneInfo:
        from alodbe.markets.registry import MarketRegistry

        try:
            return ZoneInfo(MarketRegistry().get(market_id).spec.timezone)
        except KeyError:
            return ZoneInfo("UTC")

    def _snapshot(
        self,
        conn: sqlite3.Connection,
        account: sqlite3.Row,
        tz: ZoneInfo,
        mark: tuple[str, Decimal] | None = None,
    ) -> AccountSnapshot:
        """Account state; ``mark`` re-marks one symbol at a fresh validated price."""
        positions = []
        oldest: datetime | None = None
        for r in conn.execute(
            "SELECT symbol, quantity, last_price, marked_at, updated_at FROM paper_positions "
            "WHERE account_id=?",
            (account["id"],),
        ):
            price = _d(r["last_price"])
            if mark is not None and r["symbol"] == mark[0]:
                price = mark[1]
            elif _d(r["quantity"]) != 0:
                marked = datetime.fromisoformat(r["marked_at"] or r["updated_at"])
                oldest = marked if oldest is None or marked < oldest else oldest
            positions.append(PositionView(r["symbol"], _d(r["quantity"]), price))
        local_now = self._clock.now().astimezone(tz)
        day_start = datetime.combine(local_now.date(), time(0), tzinfo=tz)
        realized_today = Decimal(0)
        for r in conn.execute(
            "SELECT realized_pnl, fee FROM paper_fills WHERE account_id=? AND filled_at>=?",
            (account["id"], utc_iso(day_start)),
        ):
            realized_today += _d(r["realized_pnl"]) - _d(r["fee"])
        start, _basis = self._day_start(conn, account, tz)
        peak = account["peak_equity"] if "peak_equity" in account.keys() else None
        return AccountSnapshot(
            account_id=account["id"],
            cash=_d(account["cash"]),
            positions=tuple(positions),
            realized_today=realized_today,
            day_start_equity=start,
            peak_equity=_d(peak) if peak is not None else _d(account["initial_cash"]),
            oldest_other_mark_at=oldest,
        )

    def _day_start(
        self, conn: sqlite3.Connection, account: sqlite3.Row, tz: ZoneInfo
    ) -> tuple[Decimal | None, str | None]:
        """Equity at the local midnight of today, or (None, None) if not reliable.

        Never "the first observation of the day": a loss between midnight and that
        observation would otherwise be hidden.
        """
        now = self._clock.now()
        local_date = now.astimezone(tz).date()
        midnight = datetime.combine(local_date, time(0), tzinfo=tz)
        account_id = account["id"]
        row = conn.execute(
            "SELECT start_equity, basis FROM paper_daily_equity WHERE account_id=? "
            "AND local_date=? AND basis IS NOT NULL",
            (account_id, local_date.isoformat()),
        ).fetchone()
        if row is not None:
            return _d(row["start_equity"]), row["basis"]
        if datetime.fromisoformat(account["created_at"]) >= midnight:
            return _d(account["initial_cash"]), "account_opened_today"
        cutoff = utc_iso(midnight)
        mark = conn.execute(
            "SELECT * FROM paper_equity_marks WHERE account_id=? AND recorded_at<=? "
            "ORDER BY recorded_at DESC LIMIT 1",
            (account_id, cutoff),
        ).fetchone()
        since = mark["recorded_at"] if mark is not None else ""
        activity = conn.execute(
            "SELECT 1 FROM paper_fills WHERE account_id=? AND filled_at>? AND filled_at<=? "
            "UNION ALL SELECT 1 FROM paper_funding WHERE account_id=? AND funding_time>? "
            "AND funding_time<=? LIMIT 1",
            (account_id, since, cutoff, account_id, since, cutoff),
        ).fetchone()
        if activity is not None:
            return None, None  # cash or positions changed after the last mark
        if mark is None:
            # Never traded before midnight: equity is still exactly the initial cash.
            return _d(account["initial_cash"]), "no_activity_before_day_start"
        if mark["open_positions"] == 0:
            return _d(mark["equity"]), "flat_equity_mark"
        recorded = datetime.fromisoformat(mark["recorded_at"])
        market_id = account["market_id"]
        max_age = timedelta(seconds=default_mark_age_seconds(market_id))
        oldest = mark["oldest_mark_at"]
        if oldest is None or recorded - datetime.fromisoformat(oldest) > max_age:
            return None, None
        engine = self._engine(market_id)
        session = engine.spec.session if engine is not None else None
        if session is None:
            if midnight - recorded > DAY_BOUNDARY_TOLERANCE:
                return None, None
            return _d(mark["equity"]), "overnight_mark_before_midnight"
        from alodbe.markets.calendars import last_close_before

        close = last_close_before(
            market_id, tz, midnight, session.open, session.close, session.weekdays
        )
        if close is None or recorded < close - max_age:
            return None, None
        return _d(mark["equity"]), "session_close_mark"

    @staticmethod
    def _engine(market_id: str) -> MarketEngine | None:
        from alodbe.markets.registry import MarketRegistry

        try:
            return MarketRegistry().get(market_id)
        except KeyError:
            return None

    def _observe_equity(
        self,
        conn: sqlite3.Connection,
        account: sqlite3.Row,
        snapshot: AccountSnapshot,
        tz: ZoneInfo,
    ) -> AccountSnapshot:
        """Persist a reliably derived day-start equity and the peak."""
        now = self._clock.now()
        local_date = now.astimezone(tz).date().isoformat()
        start, basis = self._day_start(conn, account, tz)
        if start is not None:
            conn.execute(
                "INSERT INTO paper_daily_equity(account_id,local_date,start_equity,recorded_at,"
                "basis) VALUES(?,?,?,?,?) ON CONFLICT(account_id,local_date) DO UPDATE SET "
                "start_equity=excluded.start_equity, recorded_at=excluded.recorded_at, "
                "basis=excluded.basis WHERE paper_daily_equity.basis IS NULL",
                (account["id"], local_date, str(start), utc_iso(now), basis),
            )
        equity = snapshot.equity
        peak = max(snapshot.peak_equity or equity, equity)
        conn.execute(
            "UPDATE paper_accounts SET peak_equity=? WHERE id=?", (str(peak), account["id"])
        )
        return replace(snapshot, day_start_equity=start, peak_equity=peak)

    def _record_equity_mark(
        self, conn: sqlite3.Connection, account_id: int, source: str
    ) -> AccountSnapshot:
        """Equity mark of the account as stored now (positions at their last marks)."""
        account = self._account_row(conn, account_id)
        tz = self._market_tz(account["market_id"])
        snapshot = self._snapshot(conn, account, tz)
        oldest = None
        open_count = 0
        for r in conn.execute(
            "SELECT quantity, marked_at, updated_at FROM paper_positions WHERE account_id=?",
            (account_id,),
        ):
            if _d(r["quantity"]) == 0:
                continue
            open_count += 1
            marked = r["marked_at"] or r["updated_at"]
            oldest = marked if oldest is None or marked < oldest else oldest
        conn.execute(
            "INSERT OR REPLACE INTO paper_equity_marks VALUES(?,?,?,?,?,?)",
            (
                account_id,
                utc_iso(self._clock.now()),
                str(snapshot.equity),
                open_count,
                oldest,
                source,
            ),
        )
        return self._observe_equity(conn, account, snapshot, tz)

    def observe_account(self, account_id: int, source: str = "worker_cycle") -> dict:
        """Record an equity mark (worker heartbeat); returns the account view."""
        with self._db.transaction() as conn:
            self._record_equity_mark(conn, account_id, source)
        return self.get_account(account_id)

    @staticmethod
    def _market_exposure(
        conn: sqlite3.Connection, market_id: str, account_id: int, symbol: str
    ) -> MarketExposure:
        """Every account of the market, read inside the caller's write transaction."""
        count = 0
        gross = Decimal(0)
        oldest: datetime | None = None
        for r in conn.execute(
            "SELECT p.account_id, p.symbol, p.quantity, p.last_price, p.marked_at, p.updated_at "
            "FROM paper_positions p JOIN paper_accounts a ON a.id=p.account_id "
            "WHERE a.market_id=?",
            (market_id,),
        ):
            qty = _d(r["quantity"])
            if qty == 0 or (r["account_id"], r["symbol"]) == (account_id, symbol):
                continue
            count += 1
            gross += abs(qty) * _d(r["last_price"])
            marked = datetime.fromisoformat(r["marked_at"] or r["updated_at"])
            oldest = marked if oldest is None or marked < oldest else oldest
        return MarketExposure(count, gross, oldest)

    def mark_position(self, engine: MarketEngine, quote: ExecutionQuote) -> int:
        """Mark the open positions of ``quote.symbol`` that ``quote.side`` would close.

        Longs are marked only at a sell (bid) quote and shorts only at a buy (ask)
        quote, so equity is what an exit would realistically receive. The quote must
        come from a server-owned provider and pass the execution-quote identity and
        freshness checks. Returns the number of positions marked.
        """
        if quote.market_id != engine.id:
            raise DataSourceError("quote_identity_mismatch")
        if quote.side not in ("buy", "sell"):
            raise DataSourceError("quote_identity_mismatch")
        with self._db.transaction() as conn:
            now = self._clock.now()
            validate_quote(quote, engine.id, quote.symbol, quote.side, Decimal(0), now)
            rows = conn.execute(
                "SELECT p.account_id, p.quantity FROM paper_positions p "
                "JOIN paper_accounts a ON a.id=p.account_id WHERE a.market_id=? AND p.symbol=? "
                "AND NOT EXISTS (SELECT 1 FROM auto_paper_trades t "
                "JOIN delayed_equity_executions d "
                "ON d.order_id=t.entry_order_id WHERE t.account_id=p.account_id "
                "AND t.symbol=p.symbol AND t.status='open')",
                (engine.id, quote.symbol),
            ).fetchall()
            marked = 0
            for row in rows:
                qty = _d(row["quantity"])
                if qty == 0 or (qty > 0) != (quote.side == "sell"):
                    continue
                conn.execute(
                    "UPDATE paper_positions SET last_price=?, marked_at=?, mark_source=? "
                    "WHERE account_id=? AND symbol=?",
                    (
                        str(quote.price),
                        utc_iso(now),
                        quote.source_id,
                        row["account_id"],
                        quote.symbol,
                    ),
                )
                self._record_equity_mark(conn, row["account_id"], "quote_mark")
                marked += 1
            return marked

    def apply_funding(
        self,
        account_id: int,
        engine: MarketEngine,
        symbol: str,
        rate: Decimal,
        mark_price: Decimal,
        funding_time: datetime,
        source_id: str,
    ) -> Decimal | None:
        """Book one perpetual funding settlement (idempotent per settlement time).

        Longs pay ``rate * notional`` when the rate is positive; shorts receive it.
        Returns the cash amount (negative = paid) or None if already applied / flat.
        """
        if engine.id != "binance_futures":
            raise LedgerError("funding_applies_to_perpetual_futures_only")
        if not rate.is_finite() or abs(rate) > Decimal("0.05"):
            raise DataSourceError("invalid_funding_rate")
        if not mark_price.is_finite() or mark_price <= 0 or not source_id.strip():
            raise DataSourceError("invalid_funding_mark")
        if funding_time.utcoffset() is None or funding_time > self._clock.now():
            raise DataSourceError("funding_time_invalid_or_future")
        with self._db.transaction() as conn:
            account = self._account_row(conn, account_id)
            if account["market_id"] != engine.id:
                raise LedgerError("account_market_mismatch")
            pos = conn.execute(
                "SELECT quantity FROM paper_positions WHERE account_id=? AND symbol=?",
                (account_id, symbol),
            ).fetchone()
            qty = _d(pos["quantity"]) if pos else Decimal(0)
            if qty == 0:
                return None
            amount = -qty * mark_price * rate
            cur = conn.execute(
                "INSERT OR IGNORE INTO paper_funding VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    account_id,
                    symbol,
                    utc_iso(funding_time),
                    str(rate),
                    str(mark_price),
                    str(qty),
                    str(amount),
                    source_id,
                    utc_iso(self._clock.now()),
                ),
            )
            if cur.rowcount == 0:
                return None
            conn.execute(
                "UPDATE paper_accounts SET cash=? WHERE id=?",
                (str(_d(account["cash"]) + amount), account_id),
            )
            self._record_equity_mark(conn, account_id, "funding")
            return amount

    def _validate_bealod_account(
        self, conn: sqlite3.Connection, account: sqlite3.Row, intent: BealodPaperIntent
    ) -> None:
        q = intent.quote
        account_id = account["id"]
        if _d(account["fee_bps"]) != LEGACY_FEE * BPS:
            raise LedgerError("bealod_account_requires_30_bps_fee")
        duplicate = conn.execute(
            "SELECT 1 FROM bealod_paper_intents WHERE account_id=? AND "
            "(intent_key=? OR (source_id=? AND quote_ref=?))",
            (account_id, intent.key(), q.source_id, q.quote_ref),
        ).fetchone()
        if duplicate is not None:
            raise DataSourceError("duplicate_bealod_paper_intent")
        pos = conn.execute(
            "SELECT quantity,avg_price FROM paper_positions WHERE account_id=? AND symbol=?",
            (account_id, q.mint),
        ).fetchone()
        current = _d(pos["quantity"]) if pos else Decimal(0)
        if current != intent.expected_quantity:
            raise DataSourceError("bealod_position_changed")
        if q.side == "sell":
            prior = conn.execute(
                "SELECT i.pair_address,i.quote_mint FROM bealod_paper_intents i "
                "JOIN paper_orders o ON o.id=i.order_id "
                "WHERE i.account_id=? AND i.mint=? AND o.side='buy' AND o.status='filled' "
                "ORDER BY o.id DESC LIMIT 1",
                (account_id, q.mint),
            ).fetchone()
            if prior is None or tuple(prior) != (q.pair_address, q.quote_mint):
                raise DataSourceError("bealod_position_pool_mismatch")
            change = q.paper_price() / _d(pos["avg_price"]) - 1
            if intent.reason == "TAKE_PROFIT" and change < LEGACY_TAKE_PROFIT:
                raise DataSourceError("bealod_take_profit_not_reached")
            if intent.reason == "STOP_LOSS" and change > -LEGACY_STOP_LOSS:
                raise DataSourceError("bealod_stop_loss_not_reached")

    # --- orders ------------------------------------------------------------------
    def place_order(
        self,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        *,
        quote: ExecutionQuote | None = None,
    ) -> OrderResult:
        if engine.id == "binance_futures":
            raise DataSourceError("binance_execution_managed_by_etre")
        if engine.id == "bealod_solana":
            raise DataSourceError("bealod_execution_requires_size_quote")
        if quote is None:
            raise DataSourceError("execution_quote_required")
        return self._record_order(account_id, engine, order, quote=quote)

    def place_automated_order(
        self,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        *,
        quote: ExecutionQuote,
        client_key: str,
        after_fill: AfterFill | None = None,
    ) -> OrderResult:
        """Auto-paper worker path: validated quote, central risk, idempotent by key.

        A repeated ``client_key`` (e.g. after a restart mid-cycle) returns the original
        order instead of creating a second one.
        """
        if engine.id == "bealod_solana":
            raise DataSourceError("bealod_execution_requires_size_quote")
        if not client_key or len(client_key) > 200:
            raise LedgerError("client_key_required")
        return self._record_order(
            account_id, engine, order, quote=quote, client_key=client_key, after_fill=after_fill
        )

    def place_delayed_order(
        self,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        observation: DelayedObservation,
        client_key: str,
        after_fill: AfterFill,
    ) -> OrderResult:
        if not client_key or len(client_key) > 200:
            raise LedgerError("client_key_required")
        return self._record_order(
            account_id,
            engine,
            order,
            client_key=client_key,
            after_fill=after_fill,
            delayed=observation,
        )

    def mark_delayed_position(
        self,
        account_id: int,
        engine: MarketEngine,
        observation: DelayedObservation,
    ) -> bool:
        with self._db.transaction() as conn:
            observation.validate(engine, observation.symbol, self._clock.now())
            pos = conn.execute(
                "SELECT p.marked_at FROM paper_positions p JOIN auto_paper_trades t "
                "ON p.account_id=t.account_id AND p.symbol=t.symbol "
                "JOIN delayed_equity_executions d ON d.order_id=t.entry_order_id "
                "WHERE p.account_id=? AND p.symbol=? AND t.market_id=? "
                "AND t.status='open' AND t.direction='long'",
                (account_id, observation.symbol, engine.id),
            ).fetchone()
            if pos is None or (
                pos["marked_at"]
                and datetime.fromisoformat(pos["marked_at"]) >= observation.observed_at
            ):
                return False
            conn.execute(
                "UPDATE paper_positions SET last_price=?,marked_at=?,mark_source=? "
                "WHERE account_id=? AND symbol=?",
                (
                    str(observation.close_price),
                    utc_iso(observation.observed_at),
                    f"{DELAYED_MODE}:{observation.source_id}",
                    account_id,
                    observation.symbol,
                ),
            )
            self._record_equity_mark(conn, account_id, DELAYED_MODE)
            return True

    @staticmethod
    def _validate_delayed_intent(
        conn: sqlite3.Connection,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        delayed: DelayedObservation,
        client_key: str,
        now: datetime,
    ) -> sqlite3.Row:
        delayed.validate(engine, order.symbol, now)
        pending = conn.execute(
            "SELECT * FROM delayed_equity_intents WHERE account_id=? AND symbol=? AND client_key=?",
            (account_id, order.symbol, client_key),
        ).fetchone()
        if (
            pending is None
            or pending["side"] != order.side
            or delayed.opened_at != datetime.fromisoformat(pending["target_open_at"])
            or delayed.observed_at <= datetime.fromisoformat(pending["generated_at"])
        ):
            raise DataSourceError("delayed_intent_timeline_mismatch")
        if (
            order.price != delayed.simulated_price(order.side)
            or order.price_source != f"{DELAYED_MODE}:{delayed.source_id}"
            or order.quantity > delayed.max_quantity
            or not engine.is_session_open(now)
        ):
            raise DataSourceError("delayed_execution_constraints")
        position = conn.execute(
            "SELECT quantity FROM paper_positions WHERE account_id=? AND symbol=?",
            (account_id, order.symbol),
        ).fetchone()
        quantity = _d(position["quantity"]) if position else Decimal(0)
        if order.side == "buy":
            if quantity != 0 or pending["trade_id"] is not None:
                raise DataSourceError("delayed_entry_requires_flat_position")
        else:
            trade = conn.execute(
                "SELECT 1 FROM auto_paper_trades t "
                "JOIN delayed_equity_executions d ON d.order_id=t.entry_order_id "
                "WHERE t.id=? AND t.account_id=? AND t.symbol=? AND t.status='open' "
                "AND t.direction='long' AND d.source_id=? AND d.permission_ref=?",
                (
                    pending["trade_id"],
                    account_id,
                    order.symbol,
                    delayed.source_id,
                    delayed.permission_ref,
                ),
            ).fetchone()
            if trade is None or quantity <= 0 or quantity != order.quantity:
                raise DataSourceError("delayed_exit_requires_matching_long")
        return pending

    def order_by_client_key(self, account_id: int, client_key: str) -> dict | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT o.*, f.id AS fill_id, f.price AS fill_price, f.fee AS fee, "
                "f.realized_pnl AS realized_pnl FROM paper_orders o "
                "LEFT JOIN paper_fills f ON f.order_id=o.id "
                "WHERE o.account_id=? AND o.client_key=?",
                (account_id, client_key),
            ).fetchone()
        return dict(row) if row is not None else None

    def place_bealod_order(
        self,
        account_id: int,
        engine: MarketEngine,
        intent: BealodPaperIntent,
        after_fill: AfterFill | None = None,
    ) -> OrderResult:
        if engine.id != "bealod_solana" or engine.spec.quote_currency != "USD":
            raise DataSourceError("bealod_engine_identity_mismatch")
        order, quote = intent.validate(self._clock.now())
        return self._record_order(
            account_id, engine, order, quote=quote, bealod=intent, after_fill=after_fill
        )

    def _record_order(
        self,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        *,
        quote: ExecutionQuote | None = None,
        bealod: BealodPaperIntent | None = None,
        client_key: str | None = None,
        after_fill: AfterFill | None = None,
        delayed: DelayedObservation | None = None,
    ) -> OrderResult:
        # Private accounting primitive. Only isolated offline tests may omit a quote.
        order = engine.validate_order(order)  # raises LiveTradingForbiddenError / validation
        with self._db.transaction() as conn:
            # Read the clock, risk configuration and account inside one write lock.
            now = self._clock.now()
            now_iso = utc_iso(now)
            if client_key is not None:
                prior = conn.execute(
                    "SELECT o.id, o.status, o.reject_reason, f.id AS fill_id FROM paper_orders o "
                    "LEFT JOIN paper_fills f ON f.order_id=o.id "
                    "WHERE o.account_id=? AND o.client_key=?",
                    (account_id, client_key),
                ).fetchone()
                if prior is not None:
                    reasons = tuple(filter(None, (prior["reject_reason"] or "").split(",")))
                    return OrderResult(
                        prior["id"],
                        prior["status"],
                        RiskDecision(prior["status"] == "filled", reasons + ("duplicate_key",)),
                        fill_id=prior["fill_id"],
                    )
            if quote is not None:
                validate_quote(quote, engine.id, order.symbol, order.side, order.quantity, now)
                if order.price != quote.price or order.price_source != quote.source_id:
                    raise DataSourceError("execution_quote_mismatch")
            pending = None
            if delayed is not None:
                assert client_key is not None
                pending = self._validate_delayed_intent(
                    conn, account_id, engine, order, delayed, client_key, now
                )
            elif (
                engine.spec.session is not None
                and conn.execute(
                    "SELECT 1 FROM auto_paper_trades t JOIN delayed_equity_executions d "
                    "ON d.order_id=t.entry_order_id WHERE t.account_id=? AND t.symbol=? "
                    "AND t.status='open'",
                    (account_id, order.symbol),
                ).fetchone()
            ):
                raise DataSourceError("delayed_position_requires_delayed_execution")
            limits = self._risk.get_limits(engine.id, conn=conn)
            kill_switch = self._risk.kill_switch_active(conn=conn)
            account = self._account_row(conn, account_id)
            if account["market_id"] != engine.id:
                raise LedgerError(
                    f"account {account_id} belongs to {account['market_id']}, not {engine.id}"
                )
            if account["currency"] != engine.spec.quote_currency:
                raise LedgerError("account_currency_mismatch_explicit_migration_required")
            if bealod is not None:
                checked_order, checked_quote = bealod.validate(now)
                if order != checked_order or quote != checked_quote:
                    raise DataSourceError("bealod_intent_quote_mismatch")
                self._validate_bealod_account(conn, account, bealod)
            tz = ZoneInfo(engine.spec.timezone)
            snapshot = self._snapshot(conn, account, tz, mark=(order.symbol, order.price))
            snapshot = self._observe_equity(conn, account, snapshot, tz)
            market = self._market_exposure(conn, engine.id, account_id, order.symbol)
            fee = order.quantity * order.price * _d(account["fee_bps"]) / BPS
            decision = self._risk.check(
                engine,
                order,
                snapshot,
                at=now,
                limits=limits,
                kill_switch=kill_switch,
                market=market,
                fee=fee,
            )
            signed = order.quantity if order.side == "buy" else -order.quantity
            new_cash = _d(account["cash"]) - signed * order.price - fee
            # Spot-style markets (max leverage 1) cannot borrow cash. Margin markets are
            # bounded by the leverage check instead of the cash balance.
            if decision.approved and new_cash < 0 and engine.spec.max_leverage <= 1:
                decision = RiskDecision(False, ("insufficient_cash",))

            status = "filled" if decision.approved else "rejected"
            cur = conn.execute(
                "INSERT INTO paper_orders(account_id,market_id,symbol,side,order_type,quantity,"
                "status,reject_reason,created_at,client_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    account_id,
                    engine.id,
                    order.symbol,
                    order.side,
                    order.order_type,
                    str(order.quantity),
                    status,
                    ",".join(decision.reasons) or None,
                    now_iso,
                    # Only a fill consumes the idempotency key: a rejected attempt may
                    # be retried once the blocking condition clears.
                    client_key if decision.approved else None,
                ),
            )
            order_id = cur.lastrowid
            if bealod is not None:
                q = bealod.quote
                conn.execute(
                    "INSERT INTO bealod_paper_intents VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        account_id,
                        bealod.key(),
                        order_id,
                        q.mint,
                        q.pair_address,
                        q.quote_mint,
                        q.source_id,
                        q.quote_ref,
                        utc_iso(q.observed_at),
                        utc_iso(bealod.signal_at) if bealod.signal_at is not None else None,
                        str(q.average_price_usd),
                        bealod.reason,
                    ),
                )
            if not decision.approved:
                return OrderResult(order_id, status, decision)

            pos = conn.execute(
                "SELECT quantity, avg_price, realized_pnl FROM paper_positions "
                "WHERE account_id=? AND symbol=?",
                (account_id, order.symbol),
            ).fetchone()
            qty, avg, realized_total = (
                (_d(pos["quantity"]), _d(pos["avg_price"]), _d(pos["realized_pnl"]))
                if pos
                else (Decimal(0), Decimal(0), Decimal(0))
            )
            new_qty, new_avg, realized = apply_fill(qty, avg, signed, order.price)
            fill = conn.execute(
                "INSERT INTO paper_fills(order_id,account_id,symbol,side,quantity,price,fee,"
                "realized_pnl,price_source,filled_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    order_id,
                    account_id,
                    order.symbol,
                    order.side,
                    str(order.quantity),
                    str(order.price),
                    str(fee),
                    str(realized),
                    order.price_source,
                    now_iso,
                ),
            )
            conn.execute(
                "INSERT INTO paper_positions(account_id,symbol,quantity,avg_price,last_price,"
                "realized_pnl,updated_at,marked_at,mark_source) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(account_id,symbol) DO UPDATE SET quantity=excluded.quantity, "
                "avg_price=excluded.avg_price, last_price=excluded.last_price, "
                "realized_pnl=excluded.realized_pnl, updated_at=excluded.updated_at, "
                "marked_at=excluded.marked_at, mark_source=excluded.mark_source",
                (
                    account_id,
                    order.symbol,
                    str(new_qty),
                    str(new_avg),
                    str(order.price),
                    str(realized_total + realized),
                    now_iso,
                    utc_iso(delayed.observed_at) if delayed is not None else now_iso,
                    DELAYED_MODE if delayed is not None else "last_fill",
                ),
            )
            conn.execute("UPDATE paper_accounts SET cash=? WHERE id=?", (str(new_cash), account_id))
            if delayed is not None:
                conn.execute(
                    "INSERT INTO delayed_equity_executions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        order_id,
                        "OBSERVED_BAR_CLOSE",
                        delayed.source_id,
                        delayed.permission_ref,
                        pending["generated_at"],
                        utc_iso(delayed.opened_at),
                        utc_iso(delayed.closed_at),
                        utc_iso(delayed.observed_at),
                        utc_iso(delayed.available_at),
                        utc_iso(delayed.received_at),
                        now_iso,
                        str(delayed.close_price),
                        str(SLIPPAGE_BPS),
                    ),
                )
                conn.execute(
                    "DELETE FROM delayed_equity_intents WHERE account_id=? AND symbol=?",
                    (account_id, order.symbol),
                )
            if after_fill is not None:
                after_fill(
                    conn,
                    {
                        "order_id": order_id,
                        "fill_id": fill.lastrowid,
                        "account_id": account_id,
                        "market_id": engine.id,
                        "symbol": order.symbol,
                        "side": order.side,
                        "quantity": order.quantity,
                        "price": order.price,
                        "price_source": order.price_source,
                        "fee": fee,
                        "realized_pnl": realized,
                        "previous_quantity": qty,
                        "new_quantity": new_qty,
                        "filled_at": now_iso,
                    },
                )
            self._record_equity_mark(conn, account_id, "fill")
            return OrderResult(order_id, status, decision, fill_id=fill.lastrowid)
