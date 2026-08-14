"""Central configuration. Edit values here, not in the code.

Data + execution are powered entirely by the official Groww Trading API
(growwapi). A valid API key is required even for PAPER mode, because prices,
candles and the live feed all come from Groww now.
"""

# ---- Capital & risk ----
CAPITAL = 1000.0          # starting capital in rupees
MIS_LEVERAGE = 5.0        # intraday MIS leverage Groww gives on equity (approx, varies)
RISK_PER_TRADE_PCT = 1.0  # max % of CAPITAL you're willing to lose on one trade (sizing input)

# ---- Universe ----
# Groww trading symbols (NOT yfinance ".NS" format). The instrument master is
# used to resolve each symbol's exchange / segment / token automatically.
#   Equity (CASH):  "RELIANCE", "IDEA", "PNB"
#   F&O   (FNO):    "NIFTY25JUN24500CE", "BANKNIFTY25JUN52000PE", futures, etc.
SYMBOLS = [
    "IDEA",       # Vodafone Idea — very low price, high liquidity
    "YESBANK",    # low price, liquid
    "PNB",        # PSU bank, liquid, low price
    "SUZLON",     # low price, liquid
]

# Default routing for a symbol when the instrument master can't be reached.
DEFAULT_EXCHANGE = "NSE"     # NSE | BSE | MCX | ...
DEFAULT_SEGMENT = "CASH"     # CASH | FNO | COMMODITY | CURRENCY

# ---- Order routing ----
PRODUCT = "MIS"              # MIS (intraday) | CNC (delivery) | NRML (F&O carry)
ENTRY_ORDER_TYPE = "MARKET"  # MARKET | LIMIT — how the engine enters
EXIT_ORDER_TYPE = "MARKET"   # MARKET | LIMIT — how the engine exits
LIMIT_SLIPPAGE_PCT = 0.05    # for LIMIT entries, how far through the price to place (%)
USE_BROKER_STOP = False      # if True, also place a real SL-M order at the stop (live only)

# ---- Data ----
INTERVAL = "5m"      # candle size: 1m/2m/3m/5m/10m/15m/30m/60m
HISTORY_DAYS = 60    # how many days of candles to pull for the backtest

# ---- Strategy: Opening Range Breakout ----
OPENING_RANGE_MIN = 15    # minutes used to define the opening range (e.g. 15 = 09:15-09:30)
ENTRY_CUTOFF = "14:00"    # don't open new trades after this (no time left to work)
SQUAREOFF = "15:15"       # force-exit any open position by this time (intraday rule)
RR = 1.5                  # reward:risk -> target distance = RR * stop distance
USE_VWAP_FILTER = True    # only go long above VWAP / short below VWAP

# ---- Live engine / guardrails ----
POLL_SECONDS = 30          # how often the engine wakes up during market hours
MARKET_OPEN = "09:15"
MARKET_CLOSE = "15:30"
MAX_DAILY_LOSS_PCT = 5.0   # stop ALL trading for the day if net day P&L <= -this% of capital
MAX_TRADES_PER_DAY = 3     # hard cap on trades/day (cost control)
USE_LIVE_FEED = True       # in LIVE mode, stream prices over the websocket feed

# ---- F&O / option-chain viewer ----
FNO_UNDERLYINGS = ["NIFTY", "BANKNIFTY"]   # underlyings offered in the option-chain panel

# ---- Groww API auth (read from environment, never hard-code) ----
#   export GROWW_API_KEY=...        (required)
#   export GROWW_API_SECRET=...     (API secret — for the approved-app flow)
#   export GROWW_TOTP_SECRET=...    (TOTP seed — alternative to API secret)
GROWW_API_KEY_ENV = "GROWW_API_KEY"
GROWW_API_SECRET_ENV = "GROWW_API_SECRET"
GROWW_TOTP_SECRET_ENV = "GROWW_TOTP_SECRET"

# ---- Indian intraday equity cost model (Groww-style) ----
# Brokerage: 0.1% of order value or Rs 20, whichever is LOWER, per executed order.
BROKERAGE_PCT = 0.001
BROKERAGE_CAP = 20.0
STT_SELL_PCT = 0.00025        # 0.025% on sell side (intraday)
EXCH_TXN_PCT = 0.0000297      # NSE ~0.00297% on turnover
SEBI_PCT = 0.000001           # Rs 10 per crore
STAMP_BUY_PCT = 0.00003       # 0.003% on buy side
GST_PCT = 0.18                # 18% on (brokerage + exch txn + sebi)
