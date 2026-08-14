"""Singleton access to the Groww Trading API + instrument resolution.

Everything that talks to Groww goes through here, so auth and symbol→token
mapping live in exactly one place. The SDK (`growwapi`) is imported lazily so
the web app still boots and shows a friendly "add your API key" message when
no key is configured yet.

Auth precedence (all read from the environment, never hard-coded):
  1. GROWW_API_SECRET  -> get_access_token(api_key, secret=...)   (approved app)
  2. GROWW_TOTP_SECRET -> get_access_token(api_key, totp=...)     (TOTP flow)
  3. neither           -> treat GROWW_API_KEY as a ready-made access token
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

import config as C

_lock = threading.Lock()
_api = None          # cached GrowwAPI instance
_api_err = None      # last auth error message
_instr_cache: dict[str, "Instrument"] = {}


# --------------------------------------------------------------------------- #
#  candle-interval mapping (config "5m" -> SDK forms)
# --------------------------------------------------------------------------- #
_INTERVAL_MIN = {"1m": 1, "2m": 2, "3m": 3, "5m": 5, "10m": 10,
                 "15m": 15, "30m": 30, "60m": 60, "1h": 60}
_INTERVAL_CANDLE = {1: "1minute", 2: "2minute", 3: "3minute", 5: "5minute",
                    10: "10minute", 15: "15minute", 30: "30minute", 60: "1hour"}


def interval_minutes(interval: str | None = None) -> int:
    return _INTERVAL_MIN.get((interval or C.INTERVAL).lower(), 5)


def candle_interval(interval: str | None = None) -> str:
    return _INTERVAL_CANDLE.get(interval_minutes(interval), "5minute")


# --------------------------------------------------------------------------- #
#  instrument resolution
# --------------------------------------------------------------------------- #
@dataclass
class Instrument:
    user_symbol: str          # what the user typed, e.g. "IDEA"
    trading_symbol: str       # Groww trading symbol, e.g. "IDEA"
    exchange: str             # NSE | BSE | ...
    segment: str              # CASH | FNO | ...
    exchange_token: str | None = None   # numeric token, needed by the live feed
    groww_symbol: str | None = None     # canonical groww symbol (for historical API)

    @property
    def ex_sym(self) -> str:
        """'NSE_IDEA' style key used by get_ltp / get_ohlc."""
        return f"{self.exchange}_{self.trading_symbol}"

    def feed_dict(self) -> dict:
        return {"exchange": self.exchange, "segment": self.segment,
                "exchange_token": str(self.exchange_token or self.trading_symbol)}


def _clean(symbol: str) -> str:
    """Drop legacy yfinance suffixes so old configs keep working."""
    s = symbol.strip().upper()
    for suf in (".NS", ".BSE", ".BO"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s


def is_configured() -> bool:
    return bool(os.environ.get(C.GROWW_API_KEY_ENV, "").strip())


def last_error() -> str | None:
    return _api_err


def get_api():
    """Return an authenticated GrowwAPI, building (and caching) it on first use.

    Raises RuntimeError with a human-readable reason if it can't authenticate.
    """
    global _api, _api_err
    with _lock:
        if _api is not None:
            return _api
        api_key = os.environ.get(C.GROWW_API_KEY_ENV, "").strip()
        if not api_key:
            _api_err = (f"{C.GROWW_API_KEY_ENV} is not set. Add your Groww API key "
                        "to the environment to enable data and trading.")
            raise RuntimeError(_api_err)
        try:
            from growwapi import GrowwAPI
        except ImportError as e:
            _api_err = "growwapi SDK not installed. Run: pip install -r requirements.txt"
            raise RuntimeError(_api_err) from e

        secret = os.environ.get(C.GROWW_API_SECRET_ENV, "").strip()
        totp_seed = os.environ.get(C.GROWW_TOTP_SECRET_ENV, "").strip()
        try:
            if secret:
                tok = GrowwAPI.get_access_token(api_key=api_key, secret=secret)
                _api = GrowwAPI(_token(tok))
            elif totp_seed:
                import pyotp
                tok = GrowwAPI.get_access_token(
                    api_key=api_key, totp=pyotp.TOTP(totp_seed).now())
                _api = GrowwAPI(_token(tok))
            else:
                _api = GrowwAPI(api_key)  # api_key is already an access token
            _api_err = None
        except Exception as e:
            _api_err = f"Groww authentication failed: {e}"
            _api = None
            raise RuntimeError(_api_err) from e
        return _api


def _token(resp) -> str:
    """get_access_token may return a dict or a bare string depending on flow."""
    if isinstance(resp, dict):
        return resp.get("token") or resp.get("access_token") or next(iter(resp.values()))
    return str(resp)


def reset():
    """Drop cached client (e.g. after rotating the key)."""
    global _api, _api_err
    with _lock:
        _api, _api_err = None, None
        _instr_cache.clear()


def resolve(symbol: str) -> Instrument:
    """Map a user symbol to a full Instrument (exchange/segment/token).

    Falls back to config defaults if the instrument master is unreachable, so
    nothing hard-crashes — orders/quotes will still attempt with sane routing.
    """
    key = _clean(symbol)
    if key in _instr_cache:
        return _instr_cache[key]

    info = Instrument(user_symbol=symbol, trading_symbol=key,
                      exchange=C.DEFAULT_EXCHANGE, segment=C.DEFAULT_SEGMENT)
    try:
        api = get_api()
        row = api.get_instrument_by_exchange_and_trading_symbol(
            exchange=C.DEFAULT_EXCHANGE, trading_symbol=key)
        d = _as_dict(row)
        if d:
            info.exchange = d.get("exchange") or info.exchange
            info.segment = d.get("segment") or d.get("instrument_segment") or info.segment
            info.exchange_token = (d.get("exchange_token") or d.get("token")
                                   or d.get("exchange_token_str"))
            info.groww_symbol = (d.get("groww_symbol") or d.get("growwSymbol")
                                 or d.get("symbol"))
            info.trading_symbol = d.get("trading_symbol") or info.trading_symbol
    except Exception:
        pass  # keep the defaulted Instrument — caller still works

    if not info.groww_symbol:
        info.groww_symbol = f"{info.exchange}-{info.trading_symbol}"
    _instr_cache[key] = info
    return info


def _as_dict(row) -> dict:
    """Normalise an instrument lookup result (dict, pandas Series/Row) to dict."""
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    to_dict = getattr(row, "to_dict", None)
    if callable(to_dict):
        try:
            return to_dict()
        except Exception:
            return {}
    return {}
