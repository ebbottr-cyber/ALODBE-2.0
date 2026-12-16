from decimal import Decimal

from alodbe.markets.base import AssetClass, MarketEngine, MarketSpec, OrderValidationError


class BealodSolanaEngine(MarketEngine):
    """BEALOD - Solana meme coin engine (DEX spot, paper only)."""

    spec = MarketSpec(
        id="bealod_solana",
        name="BEALOD Solana Meme Coin",
        asset_class=AssetClass.CRYPTO_SPOT_DEX,
        quote_currency="USD",
        timezone="UTC",
        session=None,
        supports_short=False,
        max_leverage=Decimal("1"),
        min_quantity=Decimal("0.000001"),
        # Exact quote quantities can use all SPL decimal places validated by Jupiter.
        quantity_step=Decimal("0.000000000000000001"),
        allow_fractional=True,
        notes=(
            "Paper only. No wallet, no private key, no on-chain transaction.",
            "Symbols are SPL token mint addresses (base58, case-sensitive).",
            "New paper accounts use USD; existing SOL accounts require explicit migration.",
        ),
    )

    _B58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")

    def normalize_symbol(self, symbol: str) -> str:
        sym = symbol.strip()
        if not (32 <= len(sym) <= 44) or not set(sym) <= self._B58:
            raise OrderValidationError("symbol must be a base58 SPL token mint address")
        return sym  # case-sensitive: do not upper-case
