"""Backtest engine: run the ORB strategy across symbols and report NET P&L.

Run:  python3 backtest.py
"""
from __future__ import annotations

import pandas as pd

import config as C
import costs
import data
from strategy import run_day


def backtest_symbol(symbol: str, capital: float | None = None,
                    leverage: float | None = None) -> list[dict]:
    df = data.load(symbol)
    if df.empty:
        print(f"  ! no data for {symbol}")
        return []

    trades = []
    for _, day in df.groupby("date"):
        t = run_day(day, capital=capital, leverage=leverage)
        if t is None:
            continue
        t["symbol"] = symbol
        t["cost"] = costs.round_trip_costs(t["buy_value"], t["sell_value"])
        t["net"] = t["gross"] - t["cost"]
        trades.append(t)
    return trades


def summarize(trades: list[dict]) -> None:
    if not trades:
        print("\nNo trades taken. Try other symbols or loosen filters.")
        return

    df = pd.DataFrame(trades)
    gross = df["gross"].sum()
    cost = df["cost"].sum()
    net = df["net"].sum()
    wins = (df["net"] > 0).sum()
    n = len(df)

    print("\n" + "=" * 60)
    print("BACKTEST RESULT  (ORB intraday, after real Indian costs)")
    print("=" * 60)
    print(f"Capital base ............ Rs {C.CAPITAL:,.0f}  (x{C.MIS_LEVERAGE:.0f} MIS leverage)")
    print(f"Trades taken ............ {n}")
    print(f"Win rate ................ {wins}/{n} = {100*wins/n:.0f}%")
    print(f"Gross P&L ............... Rs {gross:,.2f}")
    print(f"Total costs ............. Rs {cost:,.2f}   <-- the silent killer")
    print(f"NET P&L ................. Rs {net:,.2f}")
    print(f"Net return on capital ... {100*net/C.CAPITAL:+.1f}%  over ~{C.HISTORY_DAYS}d")
    print(f"Avg net per trade ....... Rs {net/n:+.2f}")
    print(f"Costs as % of gross ..... {100*cost/abs(gross):.0f}%" if gross else "Costs as % of gross ..... n/a")
    print("=" * 60)

    # Per-symbol breakdown.
    print("\nPer symbol:")
    by = df.groupby("symbol").agg(trades=("net", "size"),
                                  net=("net", "sum"),
                                  cost=("cost", "sum")).round(2)
    print(by.to_string())

    df.to_csv("trades.csv", index=False)
    print("\nFull trade log written to trades.csv")


def main():
    all_trades = []
    for sym in C.SYMBOLS:
        print(f"Backtesting {sym} ...")
        all_trades += backtest_symbol(sym)
    summarize(all_trades)


if __name__ == "__main__":
    main()
