"""Exact-size, pool-pinned Solana quotes for BEALOD paper fills (read-only).

Source: the public Jupiter swap *quote* endpoint (no swap transaction is built,
signed or sent; no wallet or key exists) restricted to a single direct route, plus
the public Solana JSON-RPC ``getBlockTime`` / ``getTokenSupply`` methods.

Price time: the quote's ``contextSlot`` is converted to the chain's block time
(``getBlockTime``). The HTTP response time is never used as the market time. A slot
without a block time yet is rejected (``slot_time_unavailable``).

Only stablecoin quote mints (USDC, USDT) are supported, so the USD price needs no
second, differently timed conversion; other pools are rejected
(``bealod_non_stable_quote_mint``). Disabled unless the operator approves the
source (``ALODBE_BEALOD_SIZE_QUOTES_APPROVED``) after checking its terms.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from alodbe.data.base import DataSourceError
from alodbe.markets.bealod_intents import SizedPoolQuote
from alodbe.markets.bealod_shadow import Watch

QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"
RPC_URL = "https://api.mainnet-beta.solana.com"
STABLE_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 6,  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": 6,  # USDT
}
MAX_PRICE_IMPACT = Decimal("0.02")
MAX_RESPONSE_BYTES = 256 * 1024
SOURCE_ID = "jupiter_direct_route_quote"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_json(url: str, body: bytes | None = None) -> object:
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method="POST" if body else "GET")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=5) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DataSourceError("jupiter_response_too_large")
    return json.loads(raw)


def _get_quote(params: dict) -> object:
    return _http_json(QUOTE_URL + "?" + urlencode(params))


def _rpc(method: str, params: list) -> object:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    payload = _http_json(RPC_URL, body.encode())
    if not isinstance(payload, dict) or "error" in payload:
        raise DataSourceError(f"solana_rpc_{method}_error")
    return payload.get("result")


class JupiterSizedQuotes:
    source_id = SOURCE_ID

    def __init__(
        self,
        get_quote: Callable[[dict], object] = _get_quote,
        rpc: Callable[[str, list], object] = _rpc,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._get_quote = get_quote
        self._rpc = rpc
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._next_request = float("-inf")
        self._decimals: dict[str, int] = {}

    def _throttle(self) -> None:
        with self._lock:
            if self._monotonic() < self._next_request:
                raise DataSourceError("jupiter_quote_rate_limited")
            self._next_request = self._monotonic() + 1

    def _call(self, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except HTTPError as exc:
            if exc.code in (418, 429):
                raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                wait = int(raw) if raw.isdigit() else 0
                with self._lock:
                    self._next_request = self._monotonic() + max(600, wait)
            raise DataSourceError(f"jupiter_http_{exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise DataSourceError("jupiter_quote_unavailable") from exc

    def _token_decimals(self, mint: str) -> int:
        if mint in STABLE_MINTS:
            return STABLE_MINTS[mint]
        if mint not in self._decimals:
            result = self._call(lambda: self._rpc("getTokenSupply", [mint]))
            try:
                decimals = result["value"]["decimals"]  # type: ignore[index]
            except (KeyError, TypeError) as exc:
                raise DataSourceError("token_decimals_unavailable") from exc
            if not isinstance(decimals, int) or not 0 <= decimals <= 18:
                raise DataSourceError("token_decimals_unavailable")
            self._decimals[mint] = decimals
        return self._decimals[mint]

    def _slot_time(self, slot: int) -> datetime:
        result = self._call(lambda: self._rpc("getBlockTime", [slot]))
        if not isinstance(result, int) or isinstance(result, bool) or result <= 0:
            raise DataSourceError("slot_time_unavailable")
        return datetime.fromtimestamp(result, tz=UTC)

    def _quote(self, watch: Watch, side: str, amount: int) -> SizedPoolQuote:
        if watch.quote_mint not in STABLE_MINTS:
            raise DataSourceError("bealod_non_stable_quote_mint")
        if amount <= 0:
            raise DataSourceError("bealod_invalid_size_or_price")
        token_dec = self._token_decimals(watch.mint)
        input_mint, output_mint = (
            (watch.quote_mint, watch.mint) if side == "buy" else (watch.mint, watch.quote_mint)
        )
        self._throttle()
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": "50",
            "onlyDirectRoutes": "true",
            "swapMode": "ExactIn",
        }
        payload = self._call(lambda: self._get_quote(params))
        try:
            assert isinstance(payload, dict)
            route = payload["routePlan"]
            if not isinstance(route, list) or len(route) != 1:
                raise DataSourceError("bealod_quote_not_single_pool")
            info = route[0]["swapInfo"]
            if info["ammKey"] != watch.pair_address:
                raise DataSourceError("bealod_quote_pool_mismatch")
            if (payload["inputMint"], payload["outputMint"]) != (input_mint, output_mint):
                raise DataSourceError("bealod_quote_identity_mismatch")
            in_amount = int(payload["inAmount"])
            out_amount = int(payload["outAmount"])
            slot = payload["contextSlot"]
            impact = Decimal(str(payload.get("priceImpactPct", "0")))
        except DataSourceError:
            raise
        except (AssertionError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise DataSourceError("invalid_jupiter_quote_payload") from exc
        if in_amount != amount or out_amount <= 0 or not isinstance(slot, int):
            raise DataSourceError("invalid_jupiter_quote_payload")
        if not impact.is_finite() or abs(impact) > MAX_PRICE_IMPACT:
            raise DataSourceError("bealod_price_impact_too_high")
        stable_dec = STABLE_MINTS[watch.quote_mint]
        if side == "buy":
            usd = Decimal(in_amount).scaleb(-stable_dec)
            qty = Decimal(out_amount).scaleb(-token_dec)
        else:
            qty = Decimal(in_amount).scaleb(-token_dec)
            usd = Decimal(out_amount).scaleb(-stable_dec)
        observed = self._slot_time(slot)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]
        return SizedPoolQuote(
            mint=watch.mint,
            pair_address=watch.pair_address,
            quote_mint=watch.quote_mint,
            side=side,
            quantity=qty,
            average_price_usd=usd / qty,
            observed_at=observed,
            source_id=self.source_id,
            quote_ref=f"slot:{slot}:{digest}",
        )

    def buy_quote(self, watch: Watch, max_notional_usd: Decimal) -> SizedPoolQuote:
        dec = STABLE_MINTS.get(watch.quote_mint)
        if dec is None:
            raise DataSourceError("bealod_non_stable_quote_mint")
        amount = int((max_notional_usd.scaleb(dec)).to_integral_value(rounding=ROUND_DOWN))
        return self._quote(watch, "buy", amount)

    def sell_quote(self, watch: Watch, quantity: Decimal) -> SizedPoolQuote:
        dec = self._token_decimals(watch.mint)
        amount = quantity.scaleb(dec)
        if amount != amount.to_integral_value():
            raise DataSourceError("bealod_quantity_precision_mismatch")
        return self._quote(watch, "sell", int(amount))


__all__ = ["JupiterSizedQuotes", "STABLE_MINTS"]
