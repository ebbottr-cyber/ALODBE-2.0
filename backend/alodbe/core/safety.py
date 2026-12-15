"""Safety guards. Live (real money) order routing is forbidden in ALODBE 2.0 FOUNDATION.

There is deliberately no code path that can send an order to a real exchange or broker.
Anything that would require it must raise :class:`LiveTradingForbiddenError`.
"""

from __future__ import annotations

from enum import StrEnum


class TradingMode(StrEnum):
    PAPER = "paper"
    LIVE = "live"


class LiveTradingForbiddenError(RuntimeError):
    def __init__(self, context: str = "") -> None:
        msg = "Live order routing is forbidden in ALODBE 2.0 (paper trading only)."
        if context:
            msg = f"{msg} Context: {context}"
        super().__init__(msg)


#: The only mode the system can run in.
ACTIVE_TRADING_MODE = TradingMode.PAPER
LIVE_TRADING_ENABLED = False


def assert_paper_mode(mode: TradingMode | str, context: str = "") -> None:
    if TradingMode(mode) is not TradingMode.PAPER:
        raise LiveTradingForbiddenError(context)
