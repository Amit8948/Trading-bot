"""Realistic Indian intraday equity transaction costs.

This is the whole point of the backtest: a strategy can look great on gross
price moves and still LOSE money once these charges are applied. Always judge
the strategy on net P&L returned here.
"""
import config as C


def brokerage(order_value: float) -> float:
    """Per-order brokerage: 0.1% or Rs 20, whichever is lower."""
    return min(C.BROKERAGE_PCT * order_value, C.BROKERAGE_CAP)


def round_trip_costs(buy_value: float, sell_value: float) -> float:
    """Total charges for one full intraday trade (one buy + one sell).

    Works for both long (buy then sell) and short (sell then buy) — pass the
    actual rupee value transacted on each leg; STT/stamp are side-specific.
    """
    broker = brokerage(buy_value) + brokerage(sell_value)
    turnover = buy_value + sell_value

    stt = C.STT_SELL_PCT * sell_value          # intraday STT is on the SELL leg only
    exch = C.EXCH_TXN_PCT * turnover
    sebi = C.SEBI_PCT * turnover
    stamp = C.STAMP_BUY_PCT * buy_value        # stamp duty on the BUY leg only
    gst = C.GST_PCT * (broker + exch + sebi)

    return broker + stt + exch + sebi + stamp + gst
