# Groww Intraday Bot

A self-hostable intraday trading bot for NSE stocks with a **web dashboard** and
a **Paper ⇄ Live switch**. It runs an **Opening Range Breakout (ORB)** strategy,
applies the **full Indian intraday cost stack** (brokerage, STT, exchange, SEBI,
stamp, GST), and ships with hard safety guardrails.

- **Paper mode** — simulated fills, no real money, no subscription. Default.
- **Live mode** — real intraday (MIS) orders via the Groww Trading API.
- **Backtest** — prove a strategy on ~60 days of history before risking a rupee.

## Run the web app

```bash
cd groww-trading-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./venv/bin/python app.py          # http://localhost:8000
```

Open the dashboard, keep the switch on **PAPER**, click **Start**. Use **Run
backtest** any time to see net P&L over history.

## Host it on a server

```bash
./venv/bin/pip install -r requirements.txt
./venv/bin/gunicorn -w 1 -b 0.0.0.0:8000 app:app
```

> Use **`-w 1`** (one worker). The engine is a single background thread + DB
> singleton; multiple workers would each run their own engine. Put nginx +
> HTTPS in front, and protect the page with basic-auth / a firewall rule —
> anyone who reaches it can place live orders.

## Going LIVE (real money)

1. Subscribe to the Groww Trading API (~₹590/mo) and generate an API key.
2. Install the live SDK: `./venv/bin/pip install -r requirements-live.txt`
3. Export credentials before launching:
   ```bash
   export GROWW_API_KEY=your_key
   export GROWW_API_SECRET=your_totp_secret   # only if using the TOTP flow
   ```
4. In the dashboard: **Stop** the engine → flip switch to **LIVE** → **Start**.
   (Mode can only be changed while stopped.)

5. Click **🔌 Test connection** (top-right). In LIVE it validates your auth and
   pulls a live LTP **without placing any order**. Green ✅ = safe to Start.

`GrowwBroker` is written against the documented growwapi SDK:
`get_access_token(api_key=, secret=)` (or `totp=`), `get_ltp(segment, exchange_trading_symbols="NSE_SYM")`,
and `place_order(... product=PRODUCT_MIS, order_type=ORDER_TYPE_MARKET ...)`.
Auth env vars: `GROWW_API_KEY` + `GROWW_API_SECRET` (API secret) or
`GROWW_TOTP_SECRET` (TOTP). Still **smoke-test with the Test button against your
installed `growwapi` version** before trusting live orders — the SDK surface can
change between releases.

## Guardrails (always on, both modes)

| Guard | Config key | Default |
|-------|-----------|---------|
| Daily max-loss → halt for the day | `MAX_DAILY_LOSS_PCT` | 5% of capital |
| Max trades per day | `MAX_TRADES_PER_DAY` | 3 |
| Forced square-off time | `SQUAREOFF` | 15:15 |
| Kill switch | **Stop** button | — |

## Architecture

| File | Purpose |
|------|---------|
| `app.py`      | Flask web server + REST API + serves the dashboard |
| `engine.py`   | Background trading loop; live ORB; guardrails; mode-aware |
| `broker.py`   | `PaperBroker` / `GrowwBroker` behind one interface |
| `store.py`    | SQLite (trades, settings, logs) → `trading.db` |
| `strategy.py` | ORB + VWAP signal logic (shared by backtest + live) |
| `costs.py`    | Indian intraday cost model (the truth-teller) |
| `data.py`     | yfinance candles (history + today) |
| `backtest.py` | Stage-1 backtester (CLI: `./venv/bin/python backtest.py`) |
| `config.py`   | All knobs |
| `templates/index.html` | The dashboard UI |

> Built as Stage 1→2 of a 3-stage plan. We do NOT touch real money until a
> strategy proves a net edge in backtest/paper.

## Why this stage exists

Starting capital is ₹1,000. The Groww Trading API costs ~₹590/month. Before
spending a rupee on subscription or risking capital, prove the strategy makes
money *after costs*. This engine does that in seconds on ~60 days of data.

## Setup

```bash
cd groww-trading-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

## Run

```bash
./venv/bin/python backtest.py
```

Prints a summary and writes a full trade log to `trades.csv`.

## Files

| File | Purpose |
|------|---------|
| `config.py`   | All knobs: capital, leverage, symbols, strategy params, cost rates |
| `data.py`     | Free historical candles via yfinance (`SYMBOL.NS`, ~60d of 5m bars) |
| `costs.py`    | Indian intraday equity cost model (the truth-teller) |
| `strategy.py` | ORB + VWAP filter, one trade/day, stop+target+squareoff |
| `backtest.py` | Runs strategy across symbols, reports NET P&L |

## How to experiment

Edit `config.py` and re-run. Things worth testing:
- `SYMBOLS` — different stocks
- `OPENING_RANGE_MIN` — 15 vs 30 min range
- `RR` — reward:risk ratio
- `USE_VWAP_FILTER` — on/off
- `INTERVAL` — `5m` vs `15m` (15m = fewer, cleaner signals, lower costs)

## The hard truth (from the first run)

On 4 liquid low-price stocks over ~59 days, the strategy lost money — but the
killer wasn't the strategy, it was **costs = 645% of gross P&L**. At ₹1,000
with full MIS leverage, each round-trip's fixed-ish charges are a huge % of a
tiny position. **This is structural, not strategy-specific.**

Takeaways:
1. ₹1,000 intraday is fighting a cost headwind almost no strategy beats.
2. Fewer trades + bigger capital is the only thing that changes the math.
3. Use this engine to find a strategy with a *real* net edge BEFORE going live.

## Roadmap

- **Stage 1 (this):** backtest + paper. Find a net-positive strategy.
- **Stage 2:** live signals via `groww-mcp-server`, you execute manually.
- **Stage 3:** auto-execution with hard guardrails (daily max-loss, kill switch)
  — only with a proven edge and realistically ₹15–25k capital.
