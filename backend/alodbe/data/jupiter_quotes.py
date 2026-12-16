"""Exact-size, pool-pinned Solana quotes for BEALOD paper fills (read-only).

Source: the public Jupiter swap *quote* endpoint (no swap transaction is built,
signed or sent; no wallet or key exists) restricted to a single direct route, plus
the public Solana JSON-RPC ``getBlockTime`` / ``getTokenSupply`` methods.

Price time: the quote's ``contextSlot`` is converted to the chain's block time
(``getBlockTime``). The HTTP response time is never used as the market time. A slot
without a block time yet is rejected (``slot_time_unavailable``).

Stablecoin pools (USDC, USDT) are quoted directly. SOL pools (WSOL quote mint) are
quoted as the two legs a USD account would really trade: USDC->SOL (best route, at
most 0.5 % impact) then SOL->token on the pinned pool (and the reverse for a sale).
Both legs must come from slots at most ``MAX_SLOT_SKEW`` apart; the combined price
impact is limited to 2 %; the older slot's block time is the quote time. Other quote
mints are rejected (``bealod_unsupported_quote_mint``). Disabled unless the operator
approves the source (``ALODBE_BEALOD_SIZE_QUOTES_APPROVED``) after checking its terms
(lite-api.jup.ag: free tier, about 60 requests/minute; requests are spaced 1 s).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from http.client import HTTPException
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
WSOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL_DECIMALS = 9
MAX_PRICE_IMPACT = Decimal("0.02")
MAX_CONVERSION_IMPACT = Decimal("0.005")
MAX_SLOT_SKEW = 8
MAX_RESPONSE_BYTES = 256 * 1024
SOURCE_ID = "jupiter_direct_route_quote"
_RPC_LOCK = threading.Lock()
_RPC_NEXT = float("-inf")
_RPC_SPACING = 0.25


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
    global _RPC_NEXT
    with _RPC_LOCK:
        wait = _RPC_NEXT - time.monotonic()
        if wait > _RPC_SPACING:
            raise DataSourceError("solana_rpc_rate_limited")
        if wait > 0:
            time.sleep(wait)
        _RPC_NEXT = time.monotonic() + _RPC_SPACING
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    try:
        payload = _http_json(RPC_URL, body.encode())
    except HTTPError as exc:
        with exc:
            if exc.code in (403, 418, 429):
                raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                with _RPC_LOCK:
                    _RPC_NEXT = max(_RPC_NEXT, time.monotonic() + _retry_delay(raw))
            raise DataSourceError(f"solana_rpc_http_{exc.code}") from exc
    except (OSError, ValueError, HTTPException) as exc:
        raise DataSourceError("solana_rpc_unavailable") from exc
    if not isinstance(payload, dict) or "error" in payload:
        raise DataSourceError(f"solana_rpc_{method}_error")
    return payload.get("result")


def _retry_delay(raw: str) -> float:
    try:
        if raw.isascii() and raw.isdigit():
            return max(600, float(raw))
        return max(600, (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 600


def _integer_amount(raw: object) -> int:
    if type(raw) is not int and not (
        isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 24
    ):
        raise ValueError("invalid_integer_amount")
    amount = int(raw)
    if not 0 < amount <= 2**64 - 1:
        raise ValueError("invalid_integer_amount")
    return amount


class JupiterSizedQuotes:
    source_id = SOURCE_ID

    def __init__(
        self,
        get_quote: Callable[[dict], object] = _get_quote,
        rpc: Callable[[str, list], object] = _rpc,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._sleep = sleep
        self._get_quote = get_quote
        self._rpc = rpc
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._next_request = float("-inf")
        self._decimals: dict[str, int] = {}

    def _throttle(self) -> None:
        """Space requests 1 s apart (waits); refuses only during a 418/429 pause."""
        with self._lock:
            wait = self._next_request - self._monotonic()
            if wait > 1:
                raise DataSourceError("jupiter_quote_rate_limited")
            if wait > 0:
                self._sleep(wait)
            self._next_request = self._monotonic() + 1  # read after any sleep

    def _call(self, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except HTTPError as exc:
            if exc.code in (403, 418, 429):
                raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                wait = _retry_delay(raw)
                with self._lock:
                    self._next_request = max(self._next_request, self._monotonic() + wait)
            raise DataSourceError(f"jupiter_http_{exc.code}") from exc
        except (OSError, ValueError, HTTPException) as exc:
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
            if type(decimals) is not int or not 0 <= decimals <= 18:
                raise DataSourceError("token_decimals_unavailable")
            if len(self._decimals) >= 256:
                self._decimals.pop(next(iter(self._decimals)))
            self._decimals[mint] = decimals
        return self._decimals[mint]

    def _slot_time(self, slot: int) -> datetime:
        result = self._call(lambda: self._rpc("getBlockTime", [slot]))
        if type(result) is not int or not 0 < result < 10_000_000_000:
            raise DataSourceError("slot_time_unavailable")
        return datetime.fromtimestamp(result, tz=UTC)

    def _leg(
        self, input_mint: str, output_mint: str, amount: int, pool: str | None
    ) -> tuple[int, int, int, Decimal, str]:
        """(in, out, slot, impact, digest) of one ExactIn quote; ``pool`` pins one hop."""
        if amount <= 0:
            raise DataSourceError("bealod_invalid_size_or_price")
        self._throttle()
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": "50",
            "swapMode": "ExactIn",
        }
        if pool is not None:
            params["onlyDirectRoutes"] = "true"
        payload = self._call(lambda: self._get_quote(params))
        try:
            assert isinstance(payload, dict)
            route = payload["routePlan"]
            if pool is not None:
                if not isinstance(route, list) or len(route) != 1:
                    raise DataSourceError("bealod_quote_not_single_pool")
                leg = route[0]["swapInfo"]
                if leg["ammKey"] != pool:
                    raise DataSourceError("bealod_quote_pool_mismatch")
                if (leg["inputMint"], leg["outputMint"]) != (input_mint, output_mint):
                    raise DataSourceError("bealod_quote_route_mint_mismatch")
            if (payload["inputMint"], payload["outputMint"]) != (input_mint, output_mint):
                raise DataSourceError("bealod_quote_identity_mismatch")
            in_amount = _integer_amount(payload["inAmount"])
            out_amount = _integer_amount(payload["outAmount"])
            if pool is not None and (
                _integer_amount(leg["inAmount"]),
                _integer_amount(leg["outAmount"]),
            ) != (in_amount, out_amount):
                raise DataSourceError("bealod_quote_route_size_mismatch")
            slot = payload["contextSlot"]
            impact = abs(Decimal(str(payload["priceImpactPct"])))
        except DataSourceError:
            raise
        except (AssertionError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise DataSourceError("invalid_jupiter_quote_payload") from exc
        if in_amount != amount or type(slot) is not int or slot <= 0:
            raise DataSourceError("invalid_jupiter_quote_payload")
        if not impact.is_finite():
            raise DataSourceError("invalid_jupiter_quote_payload")
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
        return in_amount, out_amount, slot, impact, digest

    def _quote(self, watch: Watch, side: str, amount: int) -> SizedPoolQuote:
        token_dec = self._token_decimals(watch.mint)
        if watch.quote_mint in STABLE_MINTS:
            stable_dec = STABLE_MINTS[watch.quote_mint]
            pool = watch.pair_address
            pair = (
                (watch.quote_mint, watch.mint) if side == "buy" else (watch.mint, watch.quote_mint)
            )
            in_amt, out_amt, slot, impact, digest = self._leg(*pair, amount, pool)
            if impact > MAX_PRICE_IMPACT:
                raise DataSourceError("bealod_price_impact_too_high")
            if side == "buy":
                usd, qty = Decimal(in_amt).scaleb(-stable_dec), Decimal(out_amt).scaleb(-token_dec)
            else:
                qty, usd = Decimal(in_amt).scaleb(-token_dec), Decimal(out_amt).scaleb(-stable_dec)
            slots, ref = (slot,), f"slot:{slot}:{digest}"
        elif watch.quote_mint == WSOL_MINT:
            usdc_dec, pool = STABLE_MINTS[USDC_MINT], watch.pair_address
            if side == "buy":  # USDC -> SOL (any route), then SOL -> token on the pool
                usd_in, sol, slot_a, imp_a, dig_a = self._leg(USDC_MINT, WSOL_MINT, amount, None)
                _, tok, slot_b, imp_b, dig_b = self._leg(WSOL_MINT, watch.mint, sol, pool)
                usd, qty = Decimal(usd_in).scaleb(-usdc_dec), Decimal(tok).scaleb(-token_dec)
            else:  # token -> SOL on the pool, then SOL -> USDC
                tok, sol, slot_b, imp_b, dig_b = self._leg(watch.mint, WSOL_MINT, amount, pool)
                _, usd_out, slot_a, imp_a, dig_a = self._leg(WSOL_MINT, USDC_MINT, sol, None)
                qty, usd = Decimal(tok).scaleb(-token_dec), Decimal(usd_out).scaleb(-usdc_dec)
            if imp_a > MAX_CONVERSION_IMPACT:
                raise DataSourceError("bealod_sol_conversion_impact_too_high")
            if imp_a + imp_b > MAX_PRICE_IMPACT:
                raise DataSourceError("bealod_price_impact_too_high")
            if abs(slot_a - slot_b) > MAX_SLOT_SKEW:
                raise DataSourceError("bealod_quote_legs_not_simultaneous")
            slots, ref = (slot_a, slot_b), f"slots:{slot_a}/{slot_b}:{dig_a}{dig_b}"
        else:
            raise DataSourceError("bealod_unsupported_quote_mint")
        if qty <= 0 or usd <= 0:
            raise DataSourceError("bealod_invalid_size_or_price")
        observed = self._slot_time(min(slots))  # the older leg dates the quote
        return SizedPoolQuote(
            mint=watch.mint,
            pair_address=watch.pair_address,
            quote_mint=watch.quote_mint,
            side=side,
            quantity=qty,
            average_price_usd=usd / qty,
            observed_at=observed,
            source_id=self.source_id,
            quote_ref=ref,
        )

    def buy_quote(self, watch: Watch, max_notional_usd: Decimal) -> SizedPoolQuote:
        if watch.quote_mint in STABLE_MINTS:
            dec = STABLE_MINTS[watch.quote_mint]
        elif watch.quote_mint == WSOL_MINT:
            dec = STABLE_MINTS[USDC_MINT]  # the USD budget enters as USDC
        else:
            raise DataSourceError("bealod_unsupported_quote_mint")
        amount = int((max_notional_usd.scaleb(dec)).to_integral_value(rounding=ROUND_DOWN))
        return self._quote(watch, "buy", amount)

    def sell_quote(self, watch: Watch, quantity: Decimal) -> SizedPoolQuote:
        dec = self._token_decimals(watch.mint)
        amount = quantity.scaleb(dec)
        if amount != amount.to_integral_value():
            raise DataSourceError("bealod_quantity_precision_mismatch")
        return self._quote(watch, "sell", int(amount))


__all__ = ["JupiterSizedQuotes", "STABLE_MINTS", "WSOL_MINT"]
