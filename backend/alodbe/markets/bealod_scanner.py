"""BEALOD meme-coin scanner, token risk checks and the dynamic watchlist.

Sources (free, keyless, read-only; each needs the operator's Solana source approval):
* DEX Screener ``/token-profiles/latest/v1`` (60 req/min) for newly listed Solana
  tokens and ``/tokens/v1/solana/<mints>`` (300 req/min) for their pools;
* Solana JSON-RPC ``getAccountInfo`` (jsonParsed) for mint and freeze authorities,
  the token program and Token-2022 extensions;
* Jupiter quotes (the sized-quote provider) for a buy-then-sell round trip.

Checks that pass are stated as passed; checks that cannot be performed with these
sources are always listed in ``unverified`` (never hidden): a round-trip *quote* is
not a signed sell simulation, and holder concentration / LP lock are not checked.
A token is ``eligible`` only when every performed check passes. Nothing here can
trade; the watchlist only decides which pools the observation service samples.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.candles import _get_json
from alodbe.data.jupiter_quotes import STABLE_MINTS, WSOL_MINT, _rpc
from alodbe.markets.gecko_discovery import TRENDING_URL, NEW_POOLS_URL, normalize_pools
from alodbe.markets.bealod_shadow import _ADDRESS, MAX_WATCHES, Watch

log = logging.getLogger(__name__)

PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS_URL = "https://api.dexscreener.com/tokens/v1/solana/"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
RISKY_EXTENSIONS = {
    "permanentDelegate",
    "transferHook",
    "nonTransferable",
    "pausableConfig",
    "defaultAccountState",
    "transferFeeConfig",
}
ALWAYS_UNVERIFIED = (
    "sell_transaction_not_simulated",
    "holder_concentration_not_checked",
    "liquidity_lock_not_checked",
)


@dataclass(frozen=True)
class ScanLimits:
    min_liquidity_usd: Decimal = Decimal(50_000)
    min_volume_h24_usd: Decimal = Decimal(100_000)
    min_txns_h24: int = 200
    min_age: timedelta = timedelta(hours=24)
    max_round_trip_loss: Decimal = Decimal("0.05")
    round_trip_usd: Decimal = Decimal(50)
    max_profiles: int = 30
    max_risk_checks: int = 5


@dataclass
class Candidate:
    mint: str
    pair_address: str
    quote_mint: str
    dex_id: str | None
    symbol: str | None
    price_usd: Decimal | None
    liquidity_usd: Decimal | None
    volume_h24_usd: Decimal | None
    txns_h24: int | None
    pair_created_at: datetime | None
    reasons: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    mint_authority: str | None = None
    freeze_authority: str | None = None
    token_program: str | None = None
    risky_extensions: list[str] = field(default_factory=list)
    round_trip_loss: Decimal | None = None
    checked: bool = False

    @property
    def status(self) -> str:
        if self.reasons:
            return "rejected"
        return "eligible" if self.checked else "unverified"


def _dec(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        out = Decimal(str(value))
    except ArithmeticError:
        return None
    return out if out.is_finite() and out >= 0 else None


def parse_pairs(payload: object, now: datetime) -> dict[str, Candidate]:
    """Best pool per mint (highest liquidity) among USDC/USDT/SOL-quoted Solana pools."""
    if not isinstance(payload, list):
        raise DataSourceError("invalid_dexscreener_tokens_payload")
    best: dict[str, Candidate] = {}
    for pair in payload[:500]:
        if not isinstance(pair, dict) or pair.get("chainId") != "solana":
            continue
        base, quote = pair.get("baseToken"), pair.get("quoteToken")
        address = pair.get("pairAddress")
        if not (isinstance(base, dict) and isinstance(quote, dict) and isinstance(address, str)):
            continue
        mint, quote_mint = base.get("address"), quote.get("address")
        ids = (mint, quote_mint, address)
        if not all(isinstance(v, str) and _ADDRESS.fullmatch(v) for v in ids):
            continue
        if quote_mint not in STABLE_MINTS and quote_mint != WSOL_MINT:
            continue
        txns = pair.get("txns", {}).get("h24", {}) if isinstance(pair.get("txns"), dict) else {}
        created = pair.get("pairCreatedAt")
        candidate = Candidate(
            mint=mint,
            pair_address=address,
            quote_mint=quote_mint,
            dex_id=pair.get("dexId") if isinstance(pair.get("dexId"), str) else None,
            symbol=str(base.get("symbol"))[:32] if base.get("symbol") else None,
            price_usd=_dec(pair.get("priceUsd")),
            liquidity_usd=_dec((pair.get("liquidity") or {}).get("usd")),
            volume_h24_usd=_dec((pair.get("volume") or {}).get("h24")),
            txns_h24=(
                int(txns.get("buys", 0)) + int(txns.get("sells", 0))
                if isinstance(txns, dict)
                and all(isinstance(txns.get(k, 0), int) for k in ("buys", "sells"))
                else None
            ),
            pair_created_at=(
                datetime.fromtimestamp(created / 1000, UTC)
                if isinstance(created, int) and 0 < created / 1000 <= now.timestamp()
                else None
            ),
        )
        current = best.get(mint)
        if current is None or (candidate.liquidity_usd or 0) > (current.liquidity_usd or 0):
            best[mint] = candidate
    return best


def market_checks(c: Candidate, now: datetime, limits: ScanLimits) -> None:
    if c.liquidity_usd is None or c.liquidity_usd < limits.min_liquidity_usd:
        c.reasons.append("liquidity_below_minimum")
    if c.volume_h24_usd is None or c.volume_h24_usd < limits.min_volume_h24_usd:
        c.reasons.append("volume_below_minimum")
    if c.txns_h24 is None or c.txns_h24 < limits.min_txns_h24:
        c.reasons.append("too_few_trades")
    if c.pair_created_at is None:
        c.reasons.append("pool_age_unknown")
    elif now - c.pair_created_at < limits.min_age:
        c.reasons.append("pool_too_new")
    if c.price_usd is None or c.price_usd <= 0:
        c.reasons.append("price_missing")


def mint_checks(c: Candidate, account: object) -> None:
    """Authorities and Token-2022 extensions from getAccountInfo(jsonParsed)."""
    try:
        value = account["value"]  # type: ignore[index]
        owner = value["owner"]
        info = value["data"]["parsed"]["info"]
    except (KeyError, TypeError) as exc:
        raise DataSourceError("mint_account_unavailable") from exc
    c.token_program = owner if isinstance(owner, str) else None
    if owner not in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
        c.reasons.append("unknown_token_program")
        return
    c.mint_authority = info.get("mintAuthority")
    c.freeze_authority = info.get("freezeAuthority")
    if c.mint_authority:
        c.reasons.append("mint_authority_active")
    if c.freeze_authority:
        c.reasons.append("freeze_authority_active")
    for ext in info.get("extensions", []) or []:
        name = ext.get("extension") if isinstance(ext, dict) else None
        if name in RISKY_EXTENSIONS:
            if name == "transferFeeConfig":
                state = ext.get("state", {}) if isinstance(ext.get("state"), dict) else {}
                fee = (state.get("newerTransferFee") or {}).get("transferFeeBasisPoints", 1)
                if fee == 0:
                    continue
            c.risky_extensions.append(name)
    if c.risky_extensions:
        c.reasons.append("risky_token_extension")


class BealodScanner:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        quotes: Any | None,
        *,
        get_json: Callable[[str], object] = _get_json,
        rpc: Callable[[str, list], object] = _rpc,
        limits: ScanLimits | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db = db
        self.clock = clock
        self.quotes = quotes
        self._get = get_json
        self._rpc = rpc
        self.limits = limits or ScanLimits()
        self._sleep = sleep
        self._lock = threading.Lock()

    def _round_trip(self, c: Candidate) -> None:
        watch = Watch(c.mint, c.pair_address, c.quote_mint)
        buy = self.quotes.buy_quote(watch, self.limits.round_trip_usd)
        sell = self.quotes.sell_quote(watch, buy.quantity)
        spent = buy.quantity * buy.average_price_usd
        back = sell.quantity * sell.average_price_usd
        c.round_trip_loss = (1 - back / spent).quantize(Decimal("0.0001"))
        if c.round_trip_loss > self.limits.max_round_trip_loss:
            c.reasons.append("round_trip_loss_too_high")

    def scan(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"status": "BUSY"}
        try:
            return self._scan()
        finally:
            self._lock.release()

    def _scan(self) -> dict[str, Any]:
        now = self.clock.now()
        source = "geckoterminal"
        errors = []
        pools = []
        for url in (TRENDING_URL, NEW_POOLS_URL):
            try:
                pools.extend(normalize_pools(self._get(url)))
            except (OSError, ValueError, DataSourceError) as exc:
                errors.append(f"{type(exc).__name__}:{getattr(exc, 'code', '')}")
            if url == TRENDING_URL:
                self._sleep(2.1)
        candidates = parse_pairs(pools, now)
        if not candidates:
            source = "dexscreener"
            try:
                profiles = self._get(PROFILES_URL)
            except (OSError, ValueError, DataSourceError) as exc:
                return {"status": "SOURCE_UNAVAILABLE", "reason": type(exc).__name__}
            mints: list[str] = []
            for p in profiles if isinstance(profiles, list) else []:
                if isinstance(p, dict) and p.get("chainId") == "solana":
                    mint = p.get("tokenAddress")
                    if isinstance(mint, str) and _ADDRESS.fullmatch(mint) and mint not in mints:
                        mints.append(mint)
            mints = mints[: self.limits.max_profiles]
            if not mints:
                return {"status": "NO_SOLANA_PROFILES", "candidates": 0}
            self._sleep(1.0)  # respect DEX Screener's per-endpoint limits
            try:
                candidates = parse_pairs(self._get(TOKENS_URL + ",".join(mints)), now)
            except (OSError, ValueError, DataSourceError) as exc:
                return {"status": "SOURCE_UNAVAILABLE", "reason": type(exc).__name__}
        for c in candidates.values():
            market_checks(c, now, self.limits)
            c.unverified.extend(ALWAYS_UNVERIFIED)
        passing = sorted(
            (c for c in candidates.values() if not c.reasons),
            key=lambda c: c.liquidity_usd or 0,
            reverse=True,
        )
        for c in passing[: self.limits.max_risk_checks]:
            try:
                mint_checks(c, self._rpc("getAccountInfo", [c.mint, {"encoding": "jsonParsed"}]))
                if not c.reasons:
                    if self.quotes is None:
                        c.unverified.append("round_trip_quote_source_not_approved")
                    else:
                        self._round_trip(c)
                        c.checked = not c.reasons
            except DataSourceError as exc:
                c.unverified.append(f"risk_check_failed:{exc}")
        for c in passing[self.limits.max_risk_checks :]:
            c.unverified.append("risk_check_deferred_to_next_scan")
        self._persist(candidates.values(), now)
        counts: dict[str, int] = {}
        for c in candidates.values():
            counts[c.status] = counts.get(c.status, 0) + 1
        return {"status": "SCANNED", "source": source, "source_errors": errors, "candidates": len(candidates), "by_status": counts}

    def _persist(self, candidates, now: datetime) -> None:
        stamp = utc_iso(now)
        with self.db.transaction() as conn:
            for c in candidates:
                conn.execute(
                    "INSERT INTO bealod_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(mint) DO UPDATE SET pair_address=excluded.pair_address,"
                    "quote_mint=excluded.quote_mint,dex_id=excluded.dex_id,symbol=excluded.symbol,"
                    "price_usd=excluded.price_usd,liquidity_usd=excluded.liquidity_usd,"
                    "volume_h24_usd=excluded.volume_h24_usd,txns_h24=excluded.txns_h24,"
                    "pair_created_at=excluded.pair_created_at,"
                    "mint_authority=excluded.mint_authority,"
                    "freeze_authority=excluded.freeze_authority,"
                    "token_program=excluded.token_program,"
                    "risky_extensions=excluded.risky_extensions,"
                    "round_trip_loss=excluded.round_trip_loss,status=excluded.status,"
                    "reasons=excluded.reasons,unverified=excluded.unverified,"
                    "observed_at=excluded.observed_at,checked_at=excluded.checked_at",
                    (
                        c.mint,
                        c.pair_address,
                        c.quote_mint,
                        c.dex_id,
                        c.symbol,
                        str(c.price_usd) if c.price_usd is not None else None,
                        str(c.liquidity_usd) if c.liquidity_usd is not None else None,
                        str(c.volume_h24_usd) if c.volume_h24_usd is not None else None,
                        c.txns_h24,
                        utc_iso(c.pair_created_at) if c.pair_created_at else None,
                        c.mint_authority,
                        c.freeze_authority,
                        c.token_program,
                        json.dumps(c.risky_extensions),
                        str(c.round_trip_loss) if c.round_trip_loss is not None else None,
                        c.status,
                        json.dumps(c.reasons),
                        json.dumps(c.unverified),
                        stamp,
                        stamp if c.checked else None,
                    ),
                )

    def candidates(self, limit: int = 50) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM bealod_candidates ORDER BY status='eligible' DESC, "
                "CAST(liquidity_usd AS REAL) DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            for key in ("reasons", "unverified", "risky_extensions"):
                item[key] = json.loads(item[key]) if item[key] else []
            out.append(item)
        return out

    def eligible_watches(self, max_age: timedelta = timedelta(hours=6)) -> list[Watch]:
        cutoff = utc_iso(self.clock.now() - max_age)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT mint,pair_address,quote_mint FROM bealod_candidates "
                "WHERE status='eligible' AND checked_at>=? ORDER BY CAST(liquidity_usd AS REAL) "
                "DESC LIMIT ?",
                (cutoff, MAX_WATCHES),
            ).fetchall()
        return [Watch(r[0], r[1], r[2]) for r in rows]


def merge_watchlist(
    static: tuple[Watch, ...], current: tuple[Watch, ...], held_mints: set[str], eligible
) -> tuple[Watch, ...]:
    """Held positions first (their pool never changes), then static, then eligible."""
    out: list[Watch] = [w for w in current if w.mint in held_mints]
    for w in (*static, *eligible):
        if len(out) >= MAX_WATCHES:
            break
        if all(w.mint != o.mint for o in out):
            out.append(w)
    return tuple(out)


class BealodWatchlistService:
    """Periodic scan -> dynamic watchlist (operator-approved), never dropping a held mint."""

    def __init__(
        self,
        scanner: BealodScanner,
        shadow,
        static: tuple[Watch, ...],
        held_mints: Callable[[], set[str]],
        interval_seconds: float = 600.0,
    ) -> None:
        self.scanner = scanner
        self.shadow = shadow
        self.static = static
        self._held = held_mints
        self.interval = interval_seconds
        self.last: dict[str, Any] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def refresh(self) -> dict[str, Any]:
        result = self.scanner.scan()
        watches = merge_watchlist(
            self.static, self.shadow.watches(), self._held(), self.scanner.eligible_watches()
        )
        self.shadow.set_watches(watches)
        self.last = {**result, "watches": len(watches), "at": utc_iso(self.scanner.clock.now())}
        return self.last

    def start(self) -> None:
        if self._thread is not None:
            return

        def run() -> None:
            while not self._stop.is_set():
                try:
                    self.refresh()
                except Exception:
                    log.exception("BEALOD scan failed")
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=run, name="bealod-scanner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=8)


__all__ = [
    "BealodScanner",
    "BealodWatchlistService",
    "Candidate",
    "ScanLimits",
    "merge_watchlist",
    "parse_pairs",
]
