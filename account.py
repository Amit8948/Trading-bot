"""Read-only account & portfolio views from Groww.

These query the live Groww account directly (positions, holdings, margins,
profile, quotes) and are independent of the engine's paper/live trading mode —
they always reflect your real Groww account when an API key is configured.

Every function degrades gracefully: if there's no key or the call fails, it
returns {"ok": False, "error": "..."} instead of raising, so dashboard
endpoints never 500.
"""
from __future__ import annotations

import groww_client as gc


def _seg(api, segment):
    return getattr(api, f"SEGMENT_{segment.upper()}", segment) if segment else None


def _guard(fn):
    """Run fn(api) and wrap the result/error in a uniform envelope."""
    if not gc.is_configured():
        return {"ok": False, "error": "No Groww API key configured."}
    try:
        api = gc.get_api()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    try:
        return {"ok": True, "data": fn(api)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def profile() -> dict:
    return _guard(lambda api: api.get_user_profile())


def margin() -> dict:
    return _guard(lambda api: api.get_available_margin_details())


def positions(segment: str | None = None) -> dict:
    return _guard(lambda api: api.get_positions_for_user(segment=_seg(api, segment)))


def position_for(symbol: str) -> dict:
    info = gc.resolve(symbol)
    return _guard(lambda api: api.get_position_for_trading_symbol(
        trading_symbol=info.trading_symbol, segment=_seg(api, info.segment)))


def holdings() -> dict:
    return _guard(lambda api: api.get_holdings_for_user())


def order_list(segment: str | None = None, page: int = 0, page_size: int = 25) -> dict:
    return _guard(lambda api: api.get_order_list(
        segment=_seg(api, segment), page=page, page_size=page_size))


def quote(symbol: str) -> dict:
    info = gc.resolve(symbol)
    return _guard(lambda api: api.get_quote(
        trading_symbol=info.trading_symbol,
        exchange=getattr(api, f"EXCHANGE_{info.exchange.upper()}", info.exchange),
        segment=_seg(api, info.segment)))


def ohlc(symbol: str) -> dict:
    info = gc.resolve(symbol)
    return _guard(lambda api: api.get_ohlc(
        exchange_trading_symbols=(info.ex_sym,), segment=_seg(api, info.segment)))
