from decimal import Decimal

from alodbe.markets.base import AssetClass, MarketEngine, MarketSpec


class BinanceFuturesEngine(MarketEngine):
    spec = MarketSpec(
        id="binance_futures",
        name="Binance Futures (USD-M)",
        asset_class=AssetClass.CRYPTO_PERPETUAL,
        quote_currency="USDT",
        timezone="UTC",
        session=None,
        supports_short=True,
        max_leverage=Decimal("20"),
        min_quantity=Decimal("0.001"),
        quantity_step=Decimal("0.001"),
        allow_fractional=True,
        notes=(
            "Paper only. No order is ever sent to Binance.",
            "Selected strategy: ETRE_LEVERAGED_TREND (external worker integration pending).",
            "Per-symbol filters (tick/lot size) will come from the free public "
            "exchangeInfo endpoint in a later phase.",
        ),
    )

    def normalize_symbol(self, symbol: str) -> str:
        return super().normalize_symbol(symbol).replace("/", "").replace("-", "")
