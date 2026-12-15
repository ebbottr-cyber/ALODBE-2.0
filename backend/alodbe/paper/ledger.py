"""Paper trading ledger (double-checked, append-only fills, SQLite WAL).

Accounting model (documented in docs/ARCHITECTURE.md):
* Cash ledger for every market: ``cash -= signed_qty * price + fee``.
  Shorts credit sale proceeds to cash; equity = cash + sum(signed_qty * last_price).
* Positions track signed quantity and average entry price; realized PnL is booked when a
  position is reduced, closed or flipped.
* Prices are never invented: every fill stores the server-resolved price and its
  ``price_source``. ``last_price`` is the most recent fill price or a validated
  server-owned quote mark (:meth:`PaperLedger.mark_position`); ``marked_at`` says when.
* Risk uses equity marked this way: daily loss is equity versus the equity recorded at
  the first risk observation of the market's local day (unrealized PnL and fees
  included); drawdown is versus the recorded peak equity.
* Accounts start only with a balance the user explicitly enters.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote, validate_quote
from alodbe.markets.base import MarketEngine, OrderRequest
from alodbe.markets.bealod_intents import BealodPaperIntent
from alodbe.markets.bealod_strategy import LEGACY_FEE, LEGACY_STOP_LOSS, LEGACY_TAKE_PROFIT
from alodbe.risk.manager import RiskManager
from alodbe.risk.models import AccountSnapshot, MarketExposure, PositionView, RiskDecision

BPS = Decimal(10000)


class LedgerError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class OrderResult:
    order_id: int
    status: str  # "filled" | "rejected"
    decision: RiskDecision
    fill_id: int | None = None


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
            "daily_pnl": str(snap.daily_pnl),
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
        start = conn.execute(
            "SELECT start_equity FROM paper_daily_equity WHERE account_id=? AND local_date=?",
            (account["id"], local_now.date().isoformat()),
        ).fetchone()
        peak = account["peak_equity"] if "peak_equity" in account.keys() else None
        return AccountSnapshot(
            account_id=account["id"],
            cash=_d(account["cash"]),
            positions=tuple(positions),
            realized_today=realized_today,
            day_start_equity=_d(start["start_equity"]) if start else None,
            peak_equity=_d(peak) if peak is not None else _d(account["initial_cash"]),
            oldest_other_mark_at=oldest,
        )

    def _observe_equity(
        self,
        conn: sqlite3.Connection,
        account: sqlite3.Row,
        snapshot: AccountSnapshot,
        tz: ZoneInfo,
    ) -> AccountSnapshot:
        """Record day-start equity (first observation of the local day) and the peak."""
        now = self._clock.now()
        local_date = now.astimezone(tz).date().isoformat()
        equity = snapshot.equity
        conn.execute(
            "INSERT OR IGNORE INTO paper_daily_equity VALUES(?,?,?,?)",
            (account["id"], local_date, str(equity), utc_iso(now)),
        )
        peak = max(snapshot.peak_equity or equity, equity)
        conn.execute(
            "UPDATE paper_accounts SET peak_equity=? WHERE id=?", (str(peak), account["id"])
        )
        start = conn.execute(
            "SELECT start_equity FROM paper_daily_equity WHERE account_id=? AND local_date=?",
            (account["id"], local_date),
        ).fetchone()
        return replace(snapshot, day_start_equity=_d(start["start_equity"]), peak_equity=peak)

    @staticmethod
    def _market_exposure(
        conn: sqlite3.Connection, market_id: str, account_id: int, symbol: str
    ) -> MarketExposure:
        """Every account of the market, read inside the caller's write transaction."""
        count = 0
        gross = Decimal(0)
        for r in conn.execute(
            "SELECT p.account_id, p.symbol, p.quantity, p.last_price FROM paper_positions p "
            "JOIN paper_accounts a ON a.id=p.account_id WHERE a.market_id=?",
            (market_id,),
        ):
            qty = _d(r["quantity"])
            if qty == 0 or (r["account_id"], r["symbol"]) == (account_id, symbol):
                continue
            count += 1
            gross += abs(qty) * _d(r["last_price"])
        return MarketExposure(count, gross)

    def mark_position(self, engine: MarketEngine, quote: ExecutionQuote) -> int:
        """Mark every open position of ``quote.symbol`` in this market at a validated quote.

        The quote must come from a server-owned provider and pass the same identity and
        freshness checks as an execution quote. Returns the number of positions marked.
        """
        if quote.market_id != engine.id:
            raise DataSourceError("quote_identity_mismatch")
        with self._db.transaction() as conn:
            now = self._clock.now()
            validate_quote(quote, engine.id, quote.symbol, quote.side, Decimal(0), now)
            tz = ZoneInfo(engine.spec.timezone)
            accounts = conn.execute(
                "SELECT a.* FROM paper_accounts a JOIN paper_positions p ON p.account_id=a.id "
                "WHERE a.market_id=? AND p.symbol=?",
                (engine.id, quote.symbol),
            ).fetchall()
            marked = 0
            for account in accounts:
                pos = conn.execute(
                    "SELECT quantity FROM paper_positions WHERE account_id=? AND symbol=?",
                    (account["id"], quote.symbol),
                ).fetchone()
                if _d(pos["quantity"]) == 0:
                    continue
                conn.execute(
                    "UPDATE paper_positions SET last_price=?, marked_at=?, mark_source=? "
                    "WHERE account_id=? AND symbol=?",
                    (str(quote.price), utc_iso(now), quote.source_id, account["id"], quote.symbol),
                )
                self._observe_equity(conn, account, self._snapshot(conn, account, tz), tz)
                marked += 1
            return marked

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

    def place_bealod_order(
        self, account_id: int, engine: MarketEngine, intent: BealodPaperIntent
    ) -> OrderResult:
        if engine.id != "bealod_solana" or engine.spec.quote_currency != "USD":
            raise DataSourceError("bealod_engine_identity_mismatch")
        order, quote = intent.validate(self._clock.now())
        return self._record_order(account_id, engine, order, quote=quote, bealod=intent)

    def _record_order(
        self,
        account_id: int,
        engine: MarketEngine,
        order: OrderRequest,
        *,
        quote: ExecutionQuote | None = None,
        bealod: BealodPaperIntent | None = None,
    ) -> OrderResult:
        # Private accounting primitive. Only isolated offline tests may omit a quote.
        order = engine.validate_order(order)  # raises LiveTradingForbiddenError / validation
        with self._db.transaction() as conn:
            # Read the clock, risk configuration and account inside one write lock.
            now = self._clock.now()
            now_iso = utc_iso(now)
            if quote is not None:
                validate_quote(quote, engine.id, order.symbol, order.side, order.quantity, now)
                if order.price != quote.price or order.price_source != quote.source_id:
                    raise DataSourceError("execution_quote_mismatch")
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
            decision = self._risk.check(
                engine,
                order,
                snapshot,
                at=now,
                limits=limits,
                kill_switch=kill_switch,
                market=market,
            )
            fee = order.quantity * order.price * _d(account["fee_bps"]) / BPS
            signed = order.quantity if order.side == "buy" else -order.quantity
            new_cash = _d(account["cash"]) - signed * order.price - fee
            # Spot-style markets (max leverage 1) cannot borrow cash. Margin markets are
            # bounded by the leverage check instead of the cash balance.
            if decision.approved and new_cash < 0 and engine.spec.max_leverage <= 1:
                decision = RiskDecision(False, ("insufficient_cash",))

            status = "filled" if decision.approved else "rejected"
            cur = conn.execute(
                "INSERT INTO paper_orders(account_id,market_id,symbol,side,order_type,quantity,"
                "status,reject_reason,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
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
                    now_iso,
                    "last_fill",
                ),
            )
            conn.execute("UPDATE paper_accounts SET cash=? WHERE id=?", (str(new_cash), account_id))
            return OrderResult(order_id, status, decision, fill_id=fill.lastrowid)
