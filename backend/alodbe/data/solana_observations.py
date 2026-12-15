"""Read-only DEX Screener pool observations, never executable order quotes."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from alodbe.core.clock import Clock
from alodbe.data.base import DataSourceError

BASE_URL = "https://api.dexscreener.com/token-pairs/v1/solana/"
WSOL_MINT = "So11111111111111111111111111111111111111112"
_MINT = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
MAX_RESPONSE_BYTES = 512 * 1024
MAX_POOLS = 100


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_pools(mint: str) -> object:
    request = Request(BASE_URL + mint, headers={"Accept": "application/json"}, method="GET")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=5) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DataSourceError("solana_response_too_large")
    return json.loads(raw, parse_float=Decimal)


def _positive(value: object) -> Decimal | None:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        return None
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result > 0 else None


@dataclass(frozen=True, slots=True)
class PoolObservation:
    mint: str
    pair_address: str
    quote_mint: str
    price_usd: Decimal | None
    price_sol: Decimal | None
    liquidity_usd: Decimal | None
    retrieved_at: datetime
    source_id: str = "dexscreener_solana_pools"
    executable: bool = False


class SolanaPoolObservations:
    def __init__(
        self,
        clock: Clock,
        fetch: Callable[[str], object] = _get_pools,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._fetch = fetch
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._next_request = float("-inf")

    def observe(self, mint: str) -> list[PoolObservation]:
        if not _MINT.fullmatch(mint):
            raise DataSourceError("invalid_solana_mint")
        if not self._lock.acquire(blocking=False):
            raise DataSourceError("solana_observation_busy")
        try:
            if self._monotonic() < self._next_request:
                raise DataSourceError("solana_observation_rate_limited")
            self._next_request = self._monotonic() + 2
            try:
                payload = self._fetch(mint)
            except HTTPError as exc:
                if exc.code in (418, 429):
                    raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                    wait = int(raw) if raw.isdigit() else 0
                    self._next_request = self._monotonic() + max(600, wait)
                raise DataSourceError(f"solana_http_{exc.code}") from exc
            except (OSError, ValueError) as exc:
                raise DataSourceError("solana_observation_unavailable") from exc
        finally:
            self._lock.release()

        if not isinstance(payload, list) or len(payload) > MAX_POOLS:
            raise DataSourceError("invalid_or_overlarge_solana_pool_response")
        retrieved_at = self._clock.now()
        observations = []
        seen = set()
        for pair in payload:
            if not isinstance(pair, dict) or pair.get("chainId") != "solana":
                continue
            base = pair.get("baseToken")
            quote = pair.get("quoteToken")
            address = pair.get("pairAddress")
            if not isinstance(base, dict) or base.get("address") != mint:
                continue
            if not isinstance(quote, dict):
                continue
            quote_mint = quote.get("address")
            if (
                not isinstance(address, str)
                or not _MINT.fullmatch(address)
                or address in seen
                or not isinstance(quote_mint, str)
                or not _MINT.fullmatch(quote_mint)
                or quote_mint == mint
            ):
                continue
            seen.add(address)
            liquidity = pair.get("liquidity")
            usd = _positive(pair.get("priceUsd"))
            sol = _positive(pair.get("priceNative")) if quote_mint == WSOL_MINT else None
            if usd is None and sol is None:
                continue
            observations.append(
                PoolObservation(
                    mint=mint,
                    pair_address=address,
                    quote_mint=quote_mint,
                    price_usd=usd,
                    price_sol=sol,
                    liquidity_usd=_positive(liquidity.get("usd"))
                    if isinstance(liquidity, dict)
                    else None,
                    retrieved_at=retrieved_at,
                )
            )
        return observations
