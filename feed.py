"""Live market-data feed over Groww's websocket (GrowwFeed).

Runs in a background thread, subscribes to the configured symbols' LTP, and
keeps a {exchange_token: price} cache the engine reads with near-zero latency
(instead of a REST call every tick). Also subscribes to order updates so the
dashboard log can reflect fills as they happen.

Degrades silently: if the SDK/feed isn't available or no key is set, the engine
just falls back to broker.ltp() REST polling.
"""
from __future__ import annotations

import threading

import config as C
import groww_client as gc

_lock = threading.Lock()
_feed = None              # GrowwFeed instance
_thread: threading.Thread | None = None
_prices: dict[str, float] = {}     # exchange_token -> last price
_running = False
_err: str | None = None


def _scan_price(node) -> float | None:
    """Find a usable price inside a (possibly deeply nested) feed payload."""
    if isinstance(node, (int, float)):
        return float(node)
    if isinstance(node, dict):
        for k in ("ltp", "last_price", "lastPrice", "last_traded_price", "value", "price"):
            if k in node and isinstance(node[k], (int, float)):
                return float(node[k])
        for v in node.values():
            p = _scan_price(v)
            if p is not None:
                return p
    return None


def _harvest():
    """Pull the latest snapshot from the feed into our flat cache."""
    if _feed is None:
        return
    try:
        snap = _feed.get_ltp()
    except Exception:
        return
    if not isinstance(snap, dict):
        return
    # snap is nested: {exchange: {segment: {token: {...}}}}. Flatten by token.
    def walk(d):
        for key, val in d.items():
            if isinstance(val, dict):
                price = _scan_price(val)
                if price is not None and str(key).isalnum():
                    _prices[str(key)] = price
                walk(val)
    with _lock:
        walk(snap)


def start(symbols=None) -> bool:
    """Start (or restart) streaming LTP for the given symbols. Returns True on
    a successful subscription handshake."""
    global _feed, _thread, _running, _err
    if not (C.USE_LIVE_FEED and gc.is_configured()):
        return False
    symbols = symbols or C.SYMBOLS
    instruments = []
    for s in symbols:
        info = gc.resolve(s)
        instruments.append(info.feed_dict())
    try:
        from growwapi import GrowwFeed
        api = gc.get_api()
        with _lock:
            _feed = GrowwFeed(api)
            _feed.subscribe_ltp(instruments, on_data_received=_harvest)
            try:
                _feed.subscribe_equity_order_updates()
                _feed.subscribe_fno_order_updates()
            except Exception:
                pass  # order-update streams are best-effort
        if _thread is None or not _thread.is_alive():
            _running = True
            _thread = threading.Thread(target=_consume_loop, daemon=True)
            _thread.start()
        _err = None
        return True
    except Exception as e:
        _err = str(e)
        return False


def _consume_loop():
    global _running
    try:
        _feed.consume()  # blocking; fires _harvest on each message
    except Exception as e:
        globals()["_err"] = str(e)
    finally:
        _running = False


def latest(symbol: str) -> float | None:
    info = gc.resolve(symbol)
    token = str(info.exchange_token or info.trading_symbol)
    with _lock:
        return _prices.get(token)


def is_running() -> bool:
    return _running


def last_error() -> str | None:
    return _err


def stop():
    global _running
    _running = False
    if _feed is not None:
        try:
            instruments = [gc.resolve(s).feed_dict() for s in C.SYMBOLS]
            _feed.unsubscribe_ltp(instruments)
        except Exception:
            pass
