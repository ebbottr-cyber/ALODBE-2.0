"""V2.0.025 Binance public bookTicker stream: parser, freshness, lifecycle, approvals.

Every test here is a FIXTURE test: the websocket connector is a local fake. No test in
this file opens a network connection, so none of them is a real-connection test.
"""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from alodbe import services as services_module
from alodbe.data.base import DataSourceError
from alodbe.data.binance_hybrid_quotes import BinanceHybridQuotes
from alodbe.data.binance_quotes import BinancePublicQuotes
from alodbe.data.binance_stream import STREAM_SOURCE_ID, BinanceBookStream
from alodbe.data.binance_stream_transport import BinanceStreamTransport, _retry_after
from alodbe.data.quotes import QuoteRegistry
from alodbe.services import build_services


def event(clock, symbol="BTCUSDT", bid="100", ask="101", bq="2", aq="3", ms=0):
    return {
        "e": "bookTicker",
        "s": symbol,
        "b": bid,
        "a": ask,
        "B": bq,
        "A": aq,
        "T": int(clock.now().timestamp() * 1000) + ms,
    }


def test_stream_parser_uses_exchange_time_and_correct_side(clock):
    book = BinanceBookStream(clock)
    book.set_connected(True)
    assert book.ingest(event(clock, ms=-1000))
    buy, sell = book.quote("BTCUSDT", "buy"), book.quote("BTCUSDT", "sell")
    assert (buy.price, buy.available_quantity) == (D("101"), D("3"))
    assert (sell.price, sell.available_quantity) == (D("100"), D("2"))
    assert buy.observed_at == clock.now() - timedelta(seconds=1)
    assert buy.source_id == STREAM_SOURCE_ID != BinancePublicQuotes.source_id


@pytest.mark.parametrize(
    "bad",
    [
        {"bid": "102"},  # crossed
        {"bid": "0"},
        {"aq": "NaN"},
        {"ms": 10_000},  # future beyond skew
        {"ms": -6_000},  # already stale
        {"symbol": "btc-usdt"},
    ],
)
def test_stream_rejects_bad_or_stale_prices(clock, bad):
    book = BinanceBookStream(clock)
    book.set_connected(True)
    assert not book.ingest(event(clock, **bad))
    assert book.status()["rejected_events"] == 1
    with pytest.raises(DataSourceError):
        book.quote(bad.get("symbol", "BTCUSDT"), "buy")


def test_stream_rejects_malformed_events(clock):
    book = BinanceBookStream(clock)
    book.set_connected(True)
    for raw in (None, [], {"e": "trade"}, {**event(clock), "T": "1"}, {**event(clock), "T": True}):
        assert not book.ingest(raw)


def test_stream_price_goes_stale_and_disconnect_invalidates(clock):
    book = BinanceBookStream(clock)
    book.set_connected(True)
    book.ingest(event(clock))
    clock.set(clock.now() + timedelta(seconds=6))
    with pytest.raises(DataSourceError, match="binance_stream_stale"):
        book.quote("BTCUSDT", "buy")
    book.ingest(event(clock))
    book.set_connected(False)
    with pytest.raises(DataSourceError, match="binance_stream_unavailable"):
        book.quote("BTCUSDT", "buy")
    assert not book.ingest(event(clock))  # nothing is accepted while disconnected


def test_stream_ignores_out_of_order_event(clock):
    book = BinanceBookStream(clock)
    book.set_connected(True)
    assert book.ingest(event(clock, bid="100"))
    assert not book.ingest(event(clock, bid="99", ms=-500))
    assert book.quote("BTCUSDT", "sell").price == D("100")


class FakeWS:
    """Plain object: no __enter__/__exit__, like websocket-client's WebSocket."""

    def __init__(self, messages, block: threading.Event | None = None):
        self.messages = list(messages)
        self.block = block
        self.closed = threading.Event()

    def recv(self):
        if self.messages:
            item = self.messages.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        if self.block is not None:
            self.closed.wait(5)  # a real socket blocks until closed
            return ""
        return ""

    def close(self):
        self.closed.set()


def test_transport_does_not_require_context_manager_and_closes_socket(clock):
    book = BinanceBookStream(clock)
    seen = []
    sockets = []

    def connect(url, timeout):
        ws = FakeWS(
            [json.dumps({"data": event(clock)}), TimeoutError(), "x" * 70000],
            block=threading.Event(),
        )
        sockets.append(ws)
        seen.append((url, timeout))
        return ws

    transport = BinanceStreamTransport(book, ["BTCUSDT"], connect)
    transport.start()
    for _ in range(200):
        if book.status()["books"]:
            break
        threading.Event().wait(0.01)
    assert book.quote("BTCUSDT", "buy").price == D("101")  # timeout did not reconnect
    assert len(sockets) == 1 and transport.status()["connects"] == 1
    transport.stop()
    assert transport.join(3.0), "stream thread must terminate after stop()"
    assert sockets[0].closed.is_set()
    assert seen == [("wss://fstream.binance.com/stream?streams=btcusdt@bookTicker", 5)]
    with pytest.raises(DataSourceError, match="binance_stream_unavailable"):
        book.quote("BTCUSDT", "buy")


def test_transport_reconnects_with_exponential_backoff_and_clears_book(clock):
    book = BinanceBookStream(clock)
    waits = []
    sockets = []

    def connect(url, timeout):
        ws = FakeWS([json.dumps({"data": event(clock)})])  # then server closes ("")
        sockets.append(ws)
        return ws

    transport = BinanceStreamTransport(book, ["BTCUSDT"], connect)

    def wait(seconds):
        waits.append(seconds)
        assert book.status()["books"] == 0  # a dropped stream serves no price
        return len(waits) >= 3

    transport.stop_event.wait = wait  # type: ignore[method-assign]
    transport.run()
    assert waits == [2.0, 2.0, 2.0]  # each successful message resets the backoff
    assert all(ws.closed.is_set() for ws in sockets)

    failures = []

    def refuse(url, timeout):
        failures.append(1)
        raise OSError("down")

    t2 = BinanceStreamTransport(BinanceBookStream(clock), ["BTCUSDT"], refuse)
    waits.clear()
    t2.stop_event.wait = lambda s: waits.append(s) or len(waits) >= 6  # type: ignore
    t2.run()
    assert waits == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0]
    assert t2.status()["last_error"] == "OSError"


class Refused(Exception):
    def __init__(self, status, headers):
        super().__init__("handshake")
        self.status_code = status
        self.resp_headers = headers


def test_transport_honours_rate_limit_with_retry_after(clock):
    assert _retry_after(Refused(429, {"Retry-After": "1200"})) == 1200
    assert _retry_after(Refused(418, {})) == 600
    assert _retry_after(Refused(429, {"retry-after": "5"})) == 600  # never shorter than 10 min
    assert _retry_after(Refused(500, {})) is None
    waits = []
    t = BinanceStreamTransport(
        BinanceBookStream(clock),
        ["BTCUSDT"],
        lambda url, timeout: (_ for _ in ()).throw(Refused(429, {"Retry-After": "900"})),
    )
    t.stop_event.wait = lambda s: waits.append(s) or True  # type: ignore
    t.run()
    assert waits == [900]


def test_transport_stop_unblocks_a_waiting_recv(clock):
    book = BinanceBookStream(clock)
    ws = FakeWS([], block=threading.Event())
    transport = BinanceStreamTransport(book, ["ETHUSDT"], lambda url, timeout: ws)
    transport.start()
    for _ in range(200):
        if book.status()["connected"]:
            break
        threading.Event().wait(0.01)
    transport.stop()
    assert transport.join(2.0)
    assert ws.closed.is_set() and not transport.alive


def test_transport_rejects_bad_symbols(clock):
    for symbols in ([], ["btc"], ["A" * 30 + "USDT"]):
        with pytest.raises(ValueError, match="invalid_stream_symbols"):
            BinanceStreamTransport(BinanceBookStream(clock), symbols, lambda *a, **k: None)


def rest_payload(clock, symbol="BTCUSDT"):
    return {
        "symbol": symbol,
        "bidPrice": "200",
        "askPrice": "201",
        "bidQty": "4",
        "askQty": "5",
        "time": int(clock.now().timestamp() * 1000),
    }


def test_hybrid_prefers_stream_falls_back_to_rest_and_keeps_identity(clock):
    book = BinanceBookStream(clock)
    rest = BinancePublicQuotes(clock=clock, fetch=lambda s: rest_payload(clock, s))
    hybrid = BinanceHybridQuotes(book, rest)
    registry = QuoteRegistry(clock)
    registry.register("binance_futures", hybrid)
    fallback = registry.resolve("binance_futures", "BTCUSDT", "buy", D("1"))
    assert (fallback.price, fallback.source_id) == (D("201"), BinancePublicQuotes.source_id)
    book.set_connected(True)
    book.ingest(event(clock))
    live = registry.resolve("binance_futures", "BTCUSDT", "buy", D("1"))
    assert (live.price, live.source_id) == (D("101"), STREAM_SOURCE_ID)
    assert hybrid.status()["rest_fallbacks"] == 1 and hybrid.status()["stream_quotes"] == 1


def test_hybrid_does_not_fall_back_on_other_stream_errors(clock):
    book = BinanceBookStream(clock)
    hybrid = BinanceHybridQuotes(book, BinancePublicQuotes(fetch=lambda s: {}))
    with pytest.raises(DataSourceError, match="invalid_stream_side"):
        hybrid.quote("BTCUSDT", "hold")


def test_hybrid_rejects_unexpected_sources_and_foreign_quotes(clock):
    class Other:
        source_id = "somebody_else"

    with pytest.raises(ValueError, match="unexpected_binance_source"):
        BinanceHybridQuotes(Other(), BinancePublicQuotes())

    class Liar(BinanceBookStream):
        def quote(self, symbol, side):
            return replace(super().quote(symbol, side), source_id="unapproved_feed")

    liar = Liar(clock)
    liar.set_connected(True)
    liar.ingest(event(clock))
    registry = QuoteRegistry(clock)
    registry.register("binance_futures", BinanceHybridQuotes(liar, BinancePublicQuotes()))
    with pytest.raises(DataSourceError, match="quote_source_mismatch"):
        registry.resolve("binance_futures", "BTCUSDT", "buy", D("1"))


@pytest.fixture
def no_network_stream(monkeypatch):
    built = []

    def fake(clock, symbols):
        transport = BinanceStreamTransport(
            BinanceBookStream(clock), symbols, lambda url, timeout: FakeWS([])
        )
        transport.stop_event.wait = lambda s: True  # type: ignore[method-assign]
        built.append(transport)
        return transport

    monkeypatch.setattr(services_module, "_binance_stream", fake)
    return built


def test_stream_approval_is_separate_from_rest_approval(settings, clock, no_network_stream):
    rest_only = replace(
        settings,
        binance_observations_approved=True,
        auto_paper_universe=("binance_futures=BTCUSDT",),
    )
    svc = build_services(rest_only, clock=clock)
    try:
        assert isinstance(svc.binance_observations, BinancePublicQuotes)
        assert svc.binance_transport is None and no_network_stream == []
    finally:
        svc.close()


def test_stream_without_rest_approval_is_not_built(settings, clock, no_network_stream):
    svc = build_services(
        replace(
            settings,
            binance_stream_approved=True,
            auto_paper_universe=("binance_futures=BTCUSDT",),
        ),
        clock=clock,
    )
    try:
        assert svc.binance_observations is None and svc.binance_transport is None
    finally:
        svc.close()


def test_approved_stream_lifecycle_stops_thread_on_close(settings, clock, no_network_stream):
    svc = build_services(
        replace(
            settings,
            binance_observations_approved=True,
            binance_stream_approved=True,
            auto_paper_universe=("binance_futures=BTCUSDT,ETHUSDT",),
        ),
        clock=clock,
    )
    transport = svc.binance_transport
    assert isinstance(svc.binance_observations, BinanceHybridQuotes)
    assert transport is no_network_stream[0]
    assert transport.symbols == {"BTCUSDT", "ETHUSDT"}
    svc.close()
    assert transport.join(1.0) and not transport.alive
