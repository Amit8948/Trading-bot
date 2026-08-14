"""F&O (futures & options) helpers via Groww.

Exposes the derivatives surface the dashboard needs: expiry dates, the option
chain (with Greeks/OI/LTP per strike), individual contract details, Greeks for
one contract, and the margin required for a basket of orders.

Like account.py, every call returns {"ok": bool, ...} and never raises.
"""
from __future__ import annotations

import config as C
import groww_client as gc


def _exch(api, exchange):
    return getattr(api, f"EXCHANGE_{exchange.upper()}", exchange)


def _seg(api, segment):
    return getattr(api, f"SEGMENT_{segment.upper()}", segment)


def _guard(fn):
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


def underlyings() -> list[str]:
    return list(C.FNO_UNDERLYINGS)


def expiries(underlying: str, exchange: str = "NSE", year=None, month=None) -> dict:
    return _guard(lambda api: api.get_expiries(
        exchange=_exch(api, exchange), underlying_symbol=underlying,
        year=year, month=month))


def option_chain(underlying: str, expiry_date: str, exchange: str = "NSE") -> dict:
    return _guard(lambda api: api.get_option_chain(
        exchange=_exch(api, exchange), underlying=underlying, expiry_date=expiry_date))


def contracts(underlying: str, expiry_date: str, exchange: str = "NSE") -> dict:
    return _guard(lambda api: api.get_contracts(
        exchange=_exch(api, exchange), underlying_symbol=underlying,
        expiry_date=expiry_date))


def greeks(underlying: str, trading_symbol: str, expiry: str, exchange: str = "NSE") -> dict:
    return _guard(lambda api: api.get_greeks(
        exchange=_exch(api, exchange), underlying=underlying,
        trading_symbol=trading_symbol, expiry=expiry))


def order_margin(orders: list, segment: str = "FNO") -> dict:
    """orders: list of {trading_symbol, transaction_type, quantity, order_type,
    product, exchange, price?}. Returns the margin Groww would block."""
    return _guard(lambda api: api.get_order_margin_details(
        segment=_seg(api, segment), orders=orders))
