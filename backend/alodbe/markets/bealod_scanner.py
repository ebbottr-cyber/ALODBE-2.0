"""BEALOD meme-coin scanner, token risk checks and the dynamic watchlist.

Sources (free, keyless, read-only; each needs the operator's Solana source approval):
* GeckoTerminal ``/networks/solana/trending_pools`` and ``/new_pools`` (about 30
  req/min), only when the operator separately approved GeckoTerminal discovery;
  DEX Screener is an independently approved fallback when discovery yields no candidates;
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
from email.utils import parsedate_to_datetime
from typing import Any

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.candles import _get_json
from alodbe.data.jupiter_quotes import STABLE_MINTS, WSOL_MINT, _rpc
from alodbe.markets.bealod_shadow import _ADDRESS, MAX_WATCHES, Watch
from alodbe.markets.bealod_strategy import LEGACY_BUDGET_USD
from alodbe.markets.gecko_discovery import NEW_POOLS_URL, TRENDING_URL, normalize_pools

log = logging.getLogger(__name__)

SOURCE_PAUSE_SECONDS = 600

PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS_URL = "https://api.dexscreener.com/tokens/v1/solana/"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SAFE_MINT_EXTENSIONS = {"metadataPointer", "tokenMetadata"}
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
    #: Probe size; the service passes the real paper trade size (``REAL_TRADE_LIMITS``).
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
    risk_attempted_at: str | None = None
    checked_at: str | None = None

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


def parse_pairs(payload: object, now: datetime) -> dict[str, list[Candidate]]:
    """Keep distinct supported Solana pools so a pinned route can be verified."""
    if not isinstance(payload, list):
        raise DataSourceError("invalid_dexscreener_tokens_payload")
    groups: dict[str, list[Candidate]] = {}
    seen: set[str] = set()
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
        if mint == quote_mint or (quote_mint not in STABLE_MINTS and quote_mint != WSOL_MINT):
            continue
        if address in seen:
            continue
        seen.add(address)
        txns = pair.get("txns", {}).get("h24", {}) if isinstance(pair.get("txns"), dict) else {}
        created = pair.get("pairCreatedAt")
        liquidity, volume = pair.get("liquidity"), pair.get("volume")
        candidate = Candidate(
            mint=mint,
            pair_address=address,
            quote_mint=quote_mint,
            dex_id=pair.get("dexId") if isinstance(pair.get("dexId"), str) else None,
            symbol=str(base.get("symbol"))[:32] if base.get("symbol") else None,
            price_usd=_dec(pair.get("priceUsd")),
            liquidity_usd=_dec(liquidity.get("usd")) if isinstance(liquidity, dict) else None,
            volume_h24_usd=_dec(volume.get("h24")) if isinstance(volume, dict) else None,
            txns_h24=(
                int(txns.get("buys", 0)) + int(txns.get("sells", 0))
                if isinstance(txns, dict)
                and all(type(txns.get(k)) is int and txns[k] >= 0 for k in ("buys", "sells"))
                else None
            ),
            pair_created_at=(
                datetime.fromtimestamp(created / 1000, UTC)
                if type(created) is int and 0 < created <= int(now.timestamp() * 1000)
                else None
            ),
        )
        groups.setdefault(mint, []).append(candidate)
    for pools in groups.values():
        pools.sort(key=lambda candidate: candidate.liquidity_usd or 0, reverse=True)
    return groups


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
    if not isinstance(info, dict) or not {"mintAuthority", "freezeAuthority"} <= info.keys():
        raise DataSourceError("mint_authority_evidence_missing")
    c.mint_authority = info.get("mintAuthority")
    c.freeze_authority = info.get("freezeAuthority")
    if c.mint_authority:
        c.reasons.append("mint_authority_active")
    if c.freeze_authority:
        c.reasons.append("freeze_authority_active")
    extensions = info.get("extensions", [])
    if not isinstance(extensions, list):
        raise DataSourceError("mint_extension_evidence_invalid")
    for ext in extensions:
        name = ext.get("extension") if isinstance(ext, dict) else None
        if not isinstance(name, str) or name not in SAFE_MINT_EXTENSIONS:
            c.risky_extensions.append(str(name or "unknown_extension"))
    if c.risky_extensions:
        c.reasons.append("risky_token_extension")


#: Round-trip quote at the real BEALOD paper trade size (stricter than a small probe).
REAL_TRADE_LIMITS = ScanLimits(round_trip_usd=LEGACY_BUDGET_USD)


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
        gecko_approved: bool = False,
        dex_approved: bool = False,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.db = db
        self.gecko_approved = gecko_approved
        self.dex_approved = dex_approved
        self._monotonic = monotonic
        #: Per-source pause after 403/418/429 (monotonic deadline) and health record.
        self._paused_until: dict[str, float] = {}
        self.source_health: dict[str, dict[str, Any]] = {}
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
        for quote, side in ((buy, "buy"), (sell, "sell")):
            if (
                (quote.mint, quote.pair_address, quote.quote_mint) != watch.key
                or quote.currency != "USD"
                or quote.side != side
                or not quote.quantity.is_finite()
                or quote.quantity <= 0
                or not quote.average_price_usd.is_finite()
                or quote.average_price_usd <= 0
            ):
                raise DataSourceError("bealod_round_trip_identity_mismatch")
        if sell.quantity != buy.quantity:
            raise DataSourceError("bealod_round_trip_size_mismatch")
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

    # -- sources -----------------------------------------------------------------

    def _fetch(self, source: str, url: str) -> object:
        """One request, honouring a previous refusal; records the source's health."""
        now = self._monotonic()
        if now < self._paused_until.get(source, float("-inf")):
            raise DataSourceError(f"{source}_paused_after_refusal")
        health = self.source_health.setdefault(source, {"ok": 0, "errors": 0})
        try:
            payload = self._get(url)
        except (OSError, ValueError, DataSourceError) as exc:
            code = getattr(exc, "code", None)
            health["errors"] += 1
            health["last_error"] = f"{type(exc).__name__}:{code or ''}"
            health["last_error_at"] = utc_iso(self.clock.now())
            health["last_ok"] = False
            if code in (403, 418, 429):
                headers = getattr(exc, "headers", None)
                raw = headers.get("Retry-After", "") if headers else ""
                pause = SOURCE_PAUSE_SECONDS
                try:
                    server_pause = (
                        int(raw)
                        if str(raw).isascii() and str(raw).isdigit()
                        else (parsedate_to_datetime(raw) - self.clock.now()).total_seconds()
                    )
                    pause = max(SOURCE_PAUSE_SECONDS, server_pause)
                except (ValueError, TypeError, OverflowError):
                    pass
                self._paused_until[source] = self._monotonic() + pause
                health["paused_seconds"] = pause
            raise
        health["ok"] += 1
        health["last_ok_at"] = utc_iso(self.clock.now())
        health["last_ok"] = True
        health.pop("paused_seconds", None)
        return payload

    def _mark_malformed(self, source: str) -> None:
        health = self.source_health.setdefault(source, {"ok": 0, "errors": 0})
        health["ok"] -= 1  # the response arrived but was unusable
        health["errors"] += 1
        health["last_error"] = "MalformedPayload:"
        health["last_error_at"] = utc_iso(self.clock.now())
        health["last_ok"] = False

    def _gecko(self, now: datetime, errors: list[str]) -> dict[str, list[Candidate]]:
        pools: list[dict] = []
        for url in (TRENDING_URL, NEW_POOLS_URL):
            try:
                payload = self._fetch("geckoterminal", url)
                try:
                    pools.extend(normalize_pools(payload))
                except ValueError:
                    self._mark_malformed("geckoterminal")
                    raise
            except (OSError, ValueError, DataSourceError) as exc:
                errors.append(f"geckoterminal:{type(exc).__name__}:{getattr(exc, 'code', '')}")
                if str(exc).endswith("_paused_after_refusal") or getattr(exc, "code", 0) in (
                    403,
                    418,
                    429,
                ):
                    break  # never hammer a refusing source
            if url == TRENDING_URL:
                self._sleep(2.1)  # stay under GeckoTerminal's public rate limit
        seen: set[str] = set()
        unique = []
        for pool in pools:  # trending and new lists can repeat a pool
            if pool["pairAddress"] not in seen:
                seen.add(pool["pairAddress"])
                unique.append(pool)
        return parse_pairs(unique, now)

    def _dexscreener(
        self, now: datetime, errors: list[str]
    ) -> dict[str, list[Candidate]] | dict[str, Any]:
        try:
            profiles = self._fetch("dexscreener", PROFILES_URL)
        except (OSError, ValueError, DataSourceError) as exc:
            errors.append(f"dexscreener:{type(exc).__name__}:{getattr(exc, 'code', '')}")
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
            return parse_pairs(self._fetch("dexscreener", TOKENS_URL + ",".join(mints)), now)
        except (OSError, ValueError, DataSourceError) as exc:
            errors.append(f"dexscreener:{type(exc).__name__}:{getattr(exc, 'code', '')}")
            return {"status": "SOURCE_UNAVAILABLE", "reason": type(exc).__name__}

    def _scan(self) -> dict[str, Any]:
        now = self.clock.now()
        errors: list[str] = []
        grouped: dict[str, list[Candidate]] = {}
        source = "geckoterminal"
        if self.gecko_approved:
            grouped = self._gecko(now, errors)
        if not grouped:
            if not self.dex_approved:
                status = "SOURCE_UNAVAILABLE" if self.gecko_approved else "SOURCE_NOT_APPROVED"
                return {"status": status, "source_errors": errors, "sources": self.sources()}
            source = "dexscreener"
            found = self._dexscreener(now, errors)
            if "status" in found:
                return {**found, "source_errors": errors, "sources": self.sources()}
            grouped = found
        candidates = self._check_candidates(grouped, now)
        self._persist(candidates.values(), now)
        counts: dict[str, int] = {}
        for c in candidates.values():
            counts[c.status] = counts.get(c.status, 0) + 1
        return {
            "status": "SCANNED",
            "source": source,
            "source_errors": errors,
            "sources": self.sources(),
            "candidates": len(candidates),
            "by_status": counts,
        }

    def _check_candidates(
        self,
        grouped: dict[str, list[Candidate]],
        now: datetime,
    ) -> dict[str, Candidate]:
        prior = self._prior_candidates(tuple(grouped))
        candidates = {}
        viable = {}
        for mint, pools in grouped.items():
            for candidate in pools:
                market_checks(candidate, now, self.limits)
                candidate.unverified.extend(ALWAYS_UNVERIFIED)
            passing = [candidate for candidate in pools if not candidate.reasons]
            candidates[mint] = passing[0] if passing else pools[0]
            if passing:
                viable[mint] = passing
        ordered = sorted(
            viable,
            key=lambda mint: (
                prior.get(mint, {}).get("risk_attempted_at") or "",
                -(viable[mint][0].liquidity_usd or 0),
                mint,
            ),
        )
        checked_mints = set(ordered[: self.limits.max_risk_checks])
        for mint in ordered:
            c = candidates[mint]
            previous = prior.get(mint, {})
            c.risk_attempted_at = previous.get("risk_attempted_at")
            if mint not in checked_mints:
                self._reuse_recent(c, viable[mint], previous, now, candidates)
                continue
            stamp = utc_iso(now)
            c.risk_attempted_at = stamp
            try:
                account = self._rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
                mint_checks(c, account)
                if c.reasons:
                    continue
                if self.quotes is None:
                    c.unverified.append("round_trip_quote_source_not_approved")
                    continue
                for pool in viable[mint][:2]:
                    if pool is not c:
                        mint_checks(pool, account)
                    pool.risk_attempted_at = stamp
                    try:
                        self._round_trip(pool)
                    except DataSourceError as exc:
                        if str(exc) == "bealod_quote_pool_mismatch":
                            pool.unverified.append("risk_check_failed:bealod_quote_pool_mismatch")
                            continue
                        raise
                    candidates[mint] = pool
                    pool.checked = not pool.reasons
                    pool.checked_at = utc_iso(self.clock.now()) if pool.checked else None
                    break
            except DataSourceError as exc:
                c.unverified.append(f"risk_check_failed:{exc}")
            except (OSError, ValueError):
                c.unverified.append("risk_check_failed:provider_unavailable")
        return candidates

    def _prior_candidates(self, mints: tuple[str, ...]) -> dict[str, dict]:
        if not mints:
            return {}
        placeholders = ",".join("?" for _ in mints)
        with self.db.connection() as conn:
            return {
                row["mint"]: dict(row)
                for row in conn.execute(
                    f"SELECT * FROM bealod_candidates WHERE mint IN ({placeholders})", mints
                )
            }

    def _reuse_recent(
        self,
        candidate: Candidate,
        pools: list[Candidate],
        previous: dict,
        now: datetime,
        candidates: dict[str, Candidate],
    ) -> None:
        if (
            self.quotes is not None
            and previous.get("status") == "eligible"
            and (previous.get("checked_at") or "") >= utc_iso(now - timedelta(hours=6))
        ):
            for pool in pools:
                if (pool.pair_address, pool.quote_mint) != (
                    previous["pair_address"],
                    previous["quote_mint"],
                ):
                    continue
                pool.risk_attempted_at = candidate.risk_attempted_at
                pool.checked_at = previous["checked_at"]
                pool.token_program = previous["token_program"]
                pool.round_trip_loss = Decimal(previous["round_trip_loss"])
                pool.checked = True
                pool.unverified.append("risk_recheck_deferred")
                candidates[pool.mint] = pool
                return
        candidate.unverified.append("risk_check_deferred_to_next_scan")

    def check_entry(self, watch: Watch) -> None:
        now = self.clock.now()
        with self.db.connection() as conn:
            known = conn.execute(
                "SELECT 1 FROM bealod_candidates WHERE mint=? AND pair_address=? AND quote_mint=? "
                "AND status='eligible' AND observed_at>=? AND checked_at>=?",
                (
                    *watch.key,
                    utc_iso(now - timedelta(minutes=20)),
                    utc_iso(now - timedelta(hours=6)),
                ),
            ).fetchone()
        if known is None:
            raise DataSourceError("bealod_entry_risk_evidence_missing")
        candidate = Candidate(
            watch.mint,
            watch.pair_address,
            watch.quote_mint,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )
        try:
            mint_checks(
                candidate, self._rpc("getAccountInfo", [watch.mint, {"encoding": "jsonParsed"}])
            )
        except (OSError, ValueError) as exc:
            raise DataSourceError("bealod_entry_mint_check_unavailable") from exc
        if candidate.reasons:
            raise DataSourceError("bealod_entry_mint_check_rejected:" + ",".join(candidate.reasons))

    def sources(self) -> dict[str, Any]:
        """Per-source health; GeckoTerminal shows NOT_APPROVED unless approved."""
        now = self._monotonic()
        out: dict[str, Any] = {}
        for name in ("geckoterminal", "dexscreener"):
            if not (self.gecko_approved if name == "geckoterminal" else self.dex_approved):
                out[name] = {"state": "NOT_APPROVED"}
                continue
            health = dict(self.source_health.get(name, {"ok": 0, "errors": 0}))
            paused = self._paused_until.get(name, float("-inf")) - now
            if paused > 0:
                state = "PAUSED_RATE_LIMIT"
                health["pause_remaining_seconds"] = round(paused)
            elif not health["ok"] and not health["errors"]:
                state = "NOT_RUN"
            elif health.get("last_ok") is False:
                state = "DEGRADED"
            else:
                state = "OK"
            out[name] = {"state": state, **health}
        return out

    def _persist(self, candidates, now: datetime) -> None:
        stamp = utc_iso(now)
        with self.db.transaction() as conn:
            for c in candidates:
                conn.execute(
                    "INSERT INTO bealod_candidates "
                    "(mint,pair_address,quote_mint,dex_id,symbol,price_usd,liquidity_usd,"
                    "volume_h24_usd,txns_h24,pair_created_at,mint_authority,freeze_authority,"
                    "token_program,risky_extensions,round_trip_loss,status,reasons,unverified,"
                    "observed_at,checked_at,risk_attempted_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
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
                    "observed_at=excluded.observed_at,checked_at=excluded.checked_at,"
                    "risk_attempted_at=COALESCE(excluded.risk_attempted_at,risk_attempted_at)",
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
                        c.checked_at,
                        c.risk_attempted_at,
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


def held_watches(db: Database) -> tuple[Watch, ...]:
    """Recover the actual entry pool for each nonzero position after a process restart."""
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT p.symbol, i.pair_address, i.quote_mint FROM paper_positions p "
            "JOIN paper_accounts a ON a.id=p.account_id "
            "JOIN bealod_paper_intents i ON i.order_id=("
            "SELECT o.id FROM paper_orders o JOIN bealod_paper_intents buy ON buy.order_id=o.id "
            "WHERE o.account_id=p.account_id AND o.symbol=p.symbol "
            "AND o.side='buy' AND o.status='filled' ORDER BY o.id DESC LIMIT 1) "
            "WHERE a.market_id='bealod_solana' AND CAST(p.quantity AS REAL)!=0"
        )
        by_mint: dict[str, set[Watch]] = {}
        for row in rows:
            watch = Watch(*row)
            by_mint.setdefault(watch.mint, set()).add(watch)
    return tuple(next(iter(group)) for _, group in sorted(by_mint.items()) if len(group) == 1)[
        :MAX_WATCHES
    ]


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
