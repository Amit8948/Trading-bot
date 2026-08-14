"""Market data via the Groww Trading API (historical candles + live LTP).

Produces the exact DataFrame shape the strategy/engine expect:
  columns: open, high, low, close, volume, date, time
  index:   tz-aware timestamps in Asia/Kolkata (IST)

Groww caps how much history one request can return per interval, so `load()`
chunks the lookback window into allowed slices and concatenates them.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd

import config as C
import groww_client as gc

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_FMT = "%Y-%m-%d %H:%M:%S"

# Max days of history Groww returns in a single request, per interval (minutes).
_MAX_DAYS = {1: 7, 2: 7, 3: 7, 5: 15, 10: 30, 15: 30, 30: 30, 60: 150}


def _now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def _candles_to_df(candles: list) -> pd.DataFrame:
    """Groww candle = [epoch_seconds, open, high, low, close, volume]."""
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles, columns=["ts", "open", "high", "low", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
    df = df.set_index("ts").sort_index()
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["date"] = df.index.date
    df["time"] = df.index.strftime("%H:%M")
    return df[["open", "high", "low", "close", "volume", "date", "time"]]


def _extract_candles(resp) -> list:
    """The historical API returns {'candles': [...]} (or just the list)."""
    if isinstance(resp, dict):
        return resp.get("candles") or resp.get("data") or []
    return resp or []


def _fetch(info: gc.Instrument, start: dt.datetime, end: dt.datetime,
           minutes: int) -> list:
    api = gc.get_api()
    resp = api.get_historical_candle_data(
        trading_symbol=info.trading_symbol,
        exchange=info.exchange,
        segment=info.segment,
        start_time=start.strftime(_FMT),
        end_time=end.strftime(_FMT),
        interval_in_minutes=minutes,
    )
    return _extract_candles(resp)


def load(symbol: str) -> pd.DataFrame:
    """Return ~HISTORY_DAYS of intraday candles for the backtest."""
    info = gc.resolve(symbol)
    minutes = gc.interval_minutes()
    chunk_days = _MAX_DAYS.get(minutes, 15)

    end = _now_ist()
    start_all = end - dt.timedelta(days=C.HISTORY_DAYS)
    frames, cursor = [], start_all
    while cursor < end:
        slice_end = min(cursor + dt.timedelta(days=chunk_days), end)
        try:
            frames.append(_candles_to_df(_fetch(info, cursor, slice_end, minutes)))
        except Exception:
            pass  # skip a bad slice rather than abort the whole backtest
        cursor = slice_end
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames)
    return df[~df.index.duplicated(keep="first")].sort_index()


def today(symbol: str) -> pd.DataFrame:
    """Today's intraday candles only (for the live/paper engine)."""
    info = gc.resolve(symbol)
    minutes = gc.interval_minutes()
    now = _now_ist()
    start = now.replace(hour=9, minute=0, second=0, microsecond=0)
    try:
        return _candles_to_df(_fetch(info, start, now, minutes))
    except Exception:
        return pd.DataFrame()


def last_price(symbol: str) -> float | None:
    """Live last-traded price via Groww get_ltp."""
    info = gc.resolve(symbol)
    try:
        api = gc.get_api()
        resp = api.get_ltp(exchange_trading_symbols=(info.ex_sym,), segment=info.segment)
        if isinstance(resp, dict) and resp:
            val = resp.get(info.ex_sym)
            if val is None:
                val = next(iter(resp.values()))
            return float(val)
        return float(resp)
    except Exception:
        return None
