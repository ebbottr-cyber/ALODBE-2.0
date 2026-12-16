"""Read-only stream transport. Requires an explicitly supplied websocket connector."""
import json
import threading

from alodbe.data.binance_quotes import _SYMBOL

class BinanceStreamTransport:
    def __init__(self, book, symbols, connect):
        symbols = tuple(sorted(set(symbols)))
        if not symbols or len(symbols) > 256 or not all(_SYMBOL.fullmatch(s) for s in symbols):
            raise ValueError("invalid_stream_symbols")
        self.book = book
        self.connect = connect
        self.url = "wss://fstream.binance.com/stream?streams=" + "/".join(
            s.lower() + "@bookTicker" for s in symbols)
        self.stop_event = threading.Event()
        self.symbols = frozenset(symbols)

    def stop(self):
        self.stop_event.set()
        self.book.set_connected(False)

    def run(self):
        delay = 2
        while not self.stop_event.is_set():
            self.book.set_connected(False)
            try:
                with self.connect(self.url, timeout=5) as ws:
                    if self.stop_event.is_set():
                        return
                    self.book.set_connected(True)
                    while not self.stop_event.is_set():
                        raw = ws.recv()
                        if not raw:
                            break
                        if len(raw) > 65536:
                            continue
                        try:
                            msg = json.loads(raw)
                            event = msg.get("data", {})
                            if event.get("s") in self.symbols and self.book.ingest(event):
                                delay = 2
                        except (ValueError, TypeError, AttributeError):
                            continue
            except Exception:
                # Transport failures cannot authorize a price or an order.
                pass
            finally:
                self.book.set_connected(False)
            if self.stop_event.wait(delay):
                break
            delay = min(60, delay * 2)
