"""Child-process research simulators. Inputs are plans, never live exchange data.

The Nautilus quote ticks are explicit synthetic execution assumptions derived
from observed daily opens and requested slippage. Neither simulator submits
orders to a real venue or accesses the application's paper ledger.
"""

from __future__ import annotations

import json
import math
import sys
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from importlib.metadata import version
from typing import Any


def vectorbt_replay(plan: dict[str, Any]) -> dict:
    import numpy as np
    import pandas as pd
    import vectorbt as vbt

    close = pd.Series([float(x) for x in plan["closes"]])
    opens = np.asarray([float(x) for x in plan["opens"]])
    sizes = np.full(len(close), np.nan)
    for order in plan["orders"]:
        sizes[order["index"]] = float(order["quantity"]) * (1 if order["side"] == "buy" else -1)
    pf = vbt.Portfolio.from_orders(
        close=close,
        size=sizes,
        size_type="amount",
        direction="longonly",
        price=opens,
        fees=float(plan["fee_rate"]),
        slippage=float(plan["slippage_rate"]),
        init_cash=float(plan["initial_cash"]),
        size_granularity=1.0,
        allow_partial=False,
        raise_reject=False,
        log=False,
    )
    fills = [
        {
            "index": int(row["idx"]),
            "side": "buy" if row["side"] == 0 else "sell",
            "quantity": str(row["size"]),
            "price": str(row["price"]),
            "fee": str(row["fees"]),
        }
        for row in pf.orders.records_arr
    ]
    return {
        "library_version": version("vectorbt"),
        "fills": fills,
        "engine_ending_equity": str(float(pf.value().iloc[-1])),
        "execution_assumption": "daily_open_with_configured_costs",
    }


def nautilus_replay(plan: dict[str, Any]) -> dict:
    import pandas as pd
    from nautilus_trader.backtest.engine import BacktestEngine
    from nautilus_trader.backtest.models import MakerTakerFeeModel
    from nautilus_trader.config import BacktestEngineConfig, LoggingConfig
    from nautilus_trader.model.data import QuoteTick
    from nautilus_trader.model.enums import AccountType, OmsType, OrderSide
    from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
    from nautilus_trader.model.instruments import Equity
    from nautilus_trader.model.objects import Currency, Money, Price, Quantity
    from nautilus_trader.trading.strategy import Strategy

    currency = Currency.from_str(plan["currency"])
    venue = Venue("RESEARCH")
    # Internal instrument alias avoids treating unverified symbol/tick metadata as fact.
    instrument_id = InstrumentId(Symbol("EQUITY"), venue)
    precision = 6
    tick = Decimal("0.000001")
    fee = Decimal(plan["fee_rate"])
    slip = Decimal(plan["slippage_rate"])
    initial_cash = Decimal(plan["initial_cash"])
    if initial_cash != initial_cash.quantize(Decimal("0.01")):
        raise ValueError("nautilus_initial_cash_requires_two_decimal_places")
    instrument = Equity(
        instrument_id=instrument_id,
        raw_symbol=Symbol("EQUITY"),
        currency=currency,
        price_precision=precision,
        price_increment=Price.from_str(str(tick)),
        lot_size=Quantity.from_int(1),
        maker_fee=fee,
        taker_fee=fee,
        ts_event=0,
        ts_init=0,
    )
    stamps = [pd.Timestamp(v).value for v in plan["timestamps"]]
    index_by_stamp = {t: i for i, t in enumerate(stamps)}
    orders = {stamps[o["index"]]: o for o in plan["orders"]}
    ticks = []
    for i, stamp in enumerate(stamps):
        opening = Decimal(plan["opens"][i])
        bid = (opening * (1 - slip)).quantize(tick, rounding=ROUND_FLOOR)
        ask = (opening * (1 + slip)).quantize(tick, rounding=ROUND_CEILING)
        if not 0 < bid <= ask <= Decimal("100000000"):
            raise ValueError("nautilus_price_outside_research_bounds")
        planned = orders.get(stamp)
        size = int(Decimal(planned["quantity"])) if planned else 1
        # Assumed depth, not recorded market liquidity.
        qty = Quantity.from_int(size)
        ticks.append(
            QuoteTick(
                instrument_id,
                Price.from_str(format(bid, ".6f")),
                Price.from_str(format(ask, ".6f")),
                qty,
                qty,
                stamp,
                stamp,
            )
        )

    class ReplayStrategy(Strategy):
        def __init__(self):
            super().__init__()
            self.fills = []

        def on_start(self):
            self.subscribe_quote_ticks(instrument_id)

        def on_quote_tick(self, quote):
            order = orders.get(quote.ts_event)
            if order is None:
                return
            side = OrderSide.BUY if order["side"] == "buy" else OrderSide.SELL
            self.submit_order(
                self.order_factory.market(
                    instrument_id=instrument_id,
                    order_side=side,
                    quantity=Quantity.from_int(int(Decimal(order["quantity"]))),
                )
            )

        def on_order_filled(self, event):
            self.fills.append(
                {
                    "index": index_by_stamp[event.ts_event],
                    "side": "buy" if event.order_side == OrderSide.BUY else "sell",
                    "quantity": str(event.last_qty.as_decimal()),
                    "price": str(event.last_px.as_decimal()),
                    "fee": str(event.commission.as_decimal()),
                }
            )

    engine = BacktestEngine(
        config=BacktestEngineConfig(
            logging=LoggingConfig(log_level="ERROR", bypass_logging=True),
            run_analysis=False,
        )
    )
    strategy = ReplayStrategy()
    try:
        engine.add_venue(
            venue=venue,
            oms_type=OmsType.NETTING,
            account_type=AccountType.CASH,
            base_currency=currency,
            starting_balances=[Money(float(initial_cash), currency)],
            fee_model=MakerTakerFeeModel(),
            bar_execution=False,
            allow_cash_borrowing=False,
        )
        engine.add_instrument(instrument)
        engine.add_data(ticks)
        engine.add_strategy(strategy)
        engine.run()
        fills = list(strategy.fills)
    finally:
        engine.dispose()
    return {
        "library_version": version("nautilus-trader"),
        "fills": fills,
        "engine_ending_equity": None,
        "execution_assumption": "modeled_open_quotes_with_assumed_depth_and_currency_rounding",
    }


def main() -> None:
    raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("simulation_input_limit")
    plan = json.loads(raw)
    n = len(plan["opens"])
    if not 51 <= n <= 5000 or len(plan["closes"]) != n or len(plan["timestamps"]) != n:
        raise ValueError("simulation_bar_limit")
    if len(plan["orders"]) > n or not all(
        math.isfinite(float(x)) and float(x) > 0 for x in plan["opens"] + plan["closes"]
    ):
        raise ValueError("invalid_simulation_plan")
    runner = {"vectorbt": vectorbt_replay, "nautilus": nautilus_replay}[plan["engine"]]
    result = runner(plan)
    print("ALODBE_SIMULATION_RESULT:" + json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
