"""Opening Range Breakout (ORB) strategy with optional VWAP trend filter.

Logic (per trading day):
  1. Define the opening range (OR) = high/low of the first N minutes (09:15..).
  2. After the OR forms, take the FIRST breakout (close beyond OR high/low).
     - Long  if close > OR_high  (and, if filter on, close > VWAP)
     - Short if close < OR_low   (and, if filter on, close < VWAP)
  3. Stop = opposite end of the OR. Target = entry +/- RR * stop-distance.
  4. Exit on stop, target, or forced square-off time — whichever comes first.
  5. At most ONE trade per day (small capital => trade rarely, keep costs low).
"""
from __future__ import annotations

import math
import pandas as pd
import config as C


def _vwap(day: pd.DataFrame) -> pd.Series:
    typical = (day["high"] + day["low"] + day["close"]) / 3.0
    cum_vol = day["volume"].cumsum()
    cum_pv = (typical * day["volume"]).cumsum()
    return cum_pv / cum_vol.replace(0, pd.NA)


def run_day(day: pd.DataFrame, capital: float | None = None,
            leverage: float | None = None) -> dict | None:
    """Return one trade dict for this day, or None if no valid setup/trade.

    `capital`/`leverage` size the position. They default to config so the CLI
    backtest is unchanged, but the web app passes the LIVE dashboard capital so
    that changing "Money in play" actually changes backtest results.
    """
    day = day.sort_index()
    or_end_idx = None

    # Build the opening range from the first OPENING_RANGE_MIN minutes.
    first_ts = day.index[0]
    or_cutoff = first_ts + pd.Timedelta(minutes=C.OPENING_RANGE_MIN)
    or_candles = day[day.index < or_cutoff]
    if len(or_candles) == 0:
        return None
    or_high = float(or_candles["high"].max())
    or_low = float(or_candles["low"].min())

    vwap = _vwap(day)
    post = day[day.index >= or_cutoff]

    entry = None
    for ts, row in post.iterrows():
        if row["time"] >= C.ENTRY_CUTOFF:
            break
        close = float(row["close"])
        vw = float(vwap.loc[ts]) if not pd.isna(vwap.loc[ts]) else close

        long_ok = close > or_high and (not C.USE_VWAP_FILTER or close > vw)
        short_ok = close < or_low and (not C.USE_VWAP_FILTER or close < vw)

        if long_ok:
            side, stop = "LONG", or_low
            entry = (ts, close, side, stop, close + C.RR * (close - stop))
            break
        if short_ok:
            side, stop = "SHORT", or_high
            entry = (ts, close, side, stop, close - C.RR * (stop - close))
            break

    if entry is None:
        return None

    entry_ts, entry_px, side, stop_px, target_px = entry
    if (side == "LONG" and entry_px - stop_px <= 0) or (
        side == "SHORT" and stop_px - entry_px <= 0
    ):
        return None  # degenerate range, skip

    # Position size: max qty the leveraged capital can afford.
    cap = C.CAPITAL if capital is None else float(capital)
    lev = C.MIS_LEVERAGE if leverage is None else float(leverage)
    buying_power = cap * lev
    qty = int(math.floor(buying_power / entry_px))
    if qty < 1:
        return None  # stock too expensive for the capital

    # Walk forward to find the exit.
    hold = day[day.index > entry_ts]
    exit_px, exit_reason, exit_ts = None, None, None
    for ts, row in hold.iterrows():
        hi, lo = float(row["high"]), float(row["low"])
        if row["time"] >= C.SQUAREOFF:
            exit_px, exit_reason, exit_ts = float(row["close"]), "squareoff", ts
            break
        if side == "LONG":
            if lo <= stop_px:  # stop checked first (conservative)
                exit_px, exit_reason, exit_ts = stop_px, "stop", ts
                break
            if hi >= target_px:
                exit_px, exit_reason, exit_ts = target_px, "target", ts
                break
        else:
            if hi >= stop_px:
                exit_px, exit_reason, exit_ts = stop_px, "stop", ts
                break
            if lo <= target_px:
                exit_px, exit_reason, exit_ts = target_px, "target", ts
                break

    if exit_px is None:  # never exited intraday -> exit on last candle
        last = hold.iloc[-1] if len(hold) else day.iloc[-1]
        exit_px, exit_reason, exit_ts = float(last["close"]), "eod", hold.index[-1] if len(hold) else entry_ts

    gross = (exit_px - entry_px) * qty if side == "LONG" else (entry_px - exit_px) * qty
    buy_value = entry_px * qty if side == "LONG" else exit_px * qty
    sell_value = exit_px * qty if side == "LONG" else entry_px * qty

    return {
        "date": str(entry_ts.date()),
        "side": side,
        "qty": qty,
        "entry": round(entry_px, 2),
        "stop": round(stop_px, 2),
        "target": round(target_px, 2),
        "exit": round(exit_px, 2),
        "reason": exit_reason,
        "gross": gross,
        "buy_value": buy_value,
        "sell_value": sell_value,
    }
