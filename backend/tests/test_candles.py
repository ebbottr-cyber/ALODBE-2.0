"""Central candle store and incremental updater (fixture payloads, no network)."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from urllib.error import HTTPError

import pytest

from alodbe.data.base import DataSourceError
from alodbe.data.candles import (
    Bar,
    BinanceKlines,
    CandleStore,
    GeckoTerminalOhlcv,
    IncrementalUpdater,
    validate_bar,
)

H = 3600
POOL = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"


def _bar(t, close="10", high=None):
    c = Decimal(close)
    return Bar(t, c, Decimal(high) if high else c + 1, c - 1, c, Decimal(5), t + H)


class FakeSource:
    source_id, market_id, attribution = "fx", "binance_futures", None

    def __init__(self, bars):
        self.bars = bars
        self.calls = []
        self.fail = None

    def fetch(self, symbol, timeframe, since, limit):
        self.calls.append(since)
        if self.fail:
            raise DataSourceError(self.fail)
        return [b for b in self.bars if since is None or b.open_time >= since][:limit]


@pytest.fixture
def store(services):
    return CandleStore(services.db)


def test_invalid_bars_are_refused_whole(store, clock):
    bad = Bar(0, Decimal(10), Decimal(9), Decimal(8), Decimal(10), Decimal(1), H)
    assert validate_bar(bad, "1h") == "ohlc_inconsistent"
    assert validate_bar(_bar(1800), "1h") == "open_time_not_aligned"
    with pytest.raises(DataSourceError, match="ohlc_inconsistent"):
        store.store("fx", "binance_futures", "BTCUSDT", "1h", [_bar(0), bad], clock.now())
    assert store.latest_open_time("fx", "binance_futures", "BTCUSDT", "1h") is None


def test_duplicates_are_ignored_and_conflicts_never_overwrite(store, clock):
    key = ("fx", "binance_futures", "BTCUSDT", "1h")
    assert store.store(*key, [_bar(0), _bar(H)], clock.now()) == (2, 0, 0)
    assert store.store(*key, [_bar(H), _bar(2 * H, "11")], clock.now()) == (1, 1, 0)
    assert store.store(*key, [_bar(H, "99", "100")], clock.now()) == (0, 0, 1)
    assert store.bars(*key)[1].close == Decimal(10)


def test_updater_stores_only_closed_bars_and_resumes(services, store, clock):
    now = int(clock.now().timestamp()) // H * H
    source = FakeSource([_bar(now - 3 * H), _bar(now - 2 * H), _bar(now - H), _bar(now)])
    updater = IncrementalUpdater(store, clock)
    state = updater.sync(source, "BTCUSDT", "1h")
    # The bar opened at `now` is still forming, so it is not stored.
    assert state["inserted"] == 3 and state["last_open_time"] == now - H
    clock.set(clock.now() + timedelta(hours=1, seconds=1))
    state = IncrementalUpdater(store, clock).sync(source, "BTCUSDT", "1h")  # after restart
    assert source.calls[-1] == now and state["inserted"] == 1 and state["bars_stored"] == 4


def test_errors_back_off_exponentially_and_recover(services, store, clock):
    source = FakeSource([])
    source.fail = "binance_klines_unavailable"
    updater = IncrementalUpdater(store, clock)
    first = updater.sync(source, "BTCUSDT", "1h")
    assert first["consecutive_errors"] == 1 and first["last_error"] == "binance_klines_unavailable"
    assert updater.sync(source, "BTCUSDT", "1h")["skipped"] == "backoff"
    clock.set(clock.now() + timedelta(seconds=16))
    assert updater.sync(source, "BTCUSDT", "1h")["consecutive_errors"] == 2
    clock.set(clock.now() + timedelta(seconds=31))
    source.fail = None
    ok = updater.sync(source, "BTCUSDT", "1h")
    assert ok["consecutive_errors"] == 0 and ok["last_error"] is None and ok["last_success_at"]


def test_gaps_and_freshness_are_reported(services, store, clock):
    now = int(clock.now().timestamp()) // H * H
    key = ("fx", "binance_futures", "ETHUSDT", "1h")
    store.store(*key, [_bar(now - 6 * H), _bar(now - 5 * H), _bar(now - 2 * H)], clock.now())
    assert store.gaps(*key) == [(now - 4 * H, now - 3 * H)]
    source = FakeSource([])
    IncrementalUpdater(store, clock).sync(source, "ETHUSDT", "1h")
    health = {r["symbol"]: r for r in IncrementalUpdater(store, clock).health()}
    assert health["ETHUSDT"]["fresh"] is True  # last closed bar ended an hour ago


def test_binance_klines_parsing_and_rate_limit():
    url_seen = []

    def fetch(url):
        url_seen.append(url)
        return [[0, "1", "2", "0.5", "1.5", "10", 3_599_999, "x", 1, "0", "0", "0"]]

    slept = []
    source = BinanceKlines(fetch, monotonic=lambda: 0.0, sleep=slept.append)
    bars = source.fetch("BTCUSDT", "1h", 0, 2000)
    assert bars == [Bar(0, Decimal(1), Decimal(2), Decimal("0.5"), Decimal("1.5"), Decimal(10), H)]
    assert "limit=1500" in url_seen[0] and "startTime=0" in url_seen[0]
    source.fetch("BTCUSDT", "1h", 0, 10)  # second request waits its turn instead of failing
    assert slept == [1.0]
    with pytest.raises(DataSourceError, match="invalid_binance_symbol"):
        BinanceKlines(fetch).fetch("BTC/USDT", "1h", None, 10)


def test_binance_429_pauses_requests():
    clock = [0.0]

    def fetch(url):
        raise HTTPError(url, 429, "slow down", {"Retry-After": "30"}, BytesIO())

    source = BinanceKlines(fetch, monotonic=lambda: clock[0], sleep=lambda s: None)
    with pytest.raises(DataSourceError, match="http_429"):
        source.fetch("BTCUSDT", "1h", None, 10)
    clock[0] = 300
    with pytest.raises(DataSourceError, match="rate_limited"):
        source.fetch("BTCUSDT", "1h", None, 10)


def test_geckoterminal_ohlcv_parsing():
    payload = {
        "data": {
            "attributes": {
                "ohlcv_list": [
                    [600, 1.2, 1.3, 1.1, 1.25, 1000.5],
                    [300, 1.0, 1.25, 0.9, 1.2, 800],
                ]
            }
        }
    }
    source = GeckoTerminalOhlcv(lambda url: payload, monotonic=lambda: 0.0, sleep=lambda s: None)
    bars = source.fetch(POOL, "5m", 600, 100)
    assert [b.open_time for b in bars] == [600] and bars[0].close_time == 900
    assert source.attribution == "Source: GeckoTerminal"
    with pytest.raises(DataSourceError, match="invalid_solana_pool"):
        source.fetch("../x", "5m", None, 10)
