"""Live/paper trading engine.

Runs in a background thread. Each tick (POLL_SECONDS) it:
  1. Checks guardrails (kill switch, daily max-loss, trade cap).
  2. For each symbol: builds the opening range, watches for an ORB breakout,
     manages the open position (stop / target / square-off).
  3. Executes through whichever broker the current MODE selects.

PAPER and LIVE share 100% of this logic — only the broker differs.
"""
from __future__ import annotations

import datetime as dt
import threading
import time

import pandas as pd

import config as C
import costs
import data
import feed
import groww_client as gc
import store
from broker import make_broker
from strategy import _vwap

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def _today_str() -> str:
    return _now_ist().strftime("%Y-%m-%d")


def _hhmm(t: dt.datetime) -> str:
    return t.strftime("%H:%M")


class Engine:
    def __init__(self):
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        # per-symbol, per-day live state
        self._daystate: dict[str, dict] = {}
        self._daykey = ""
        self.status_msg = "idle"

    # ---------- public control ----------
    @property
    def mode(self) -> str:
        return store.get_setting("mode", "paper")

    @property
    def running(self) -> bool:
        return bool(store.get_setting("running", False))

    @property
    def capital(self) -> float:
        return float(store.get_setting("capital", C.CAPITAL))

    def set_mode(self, mode: str):
        assert mode in ("paper", "live")
        store.set_setting("mode", mode)
        self._log("INFO", f"mode set to {mode.upper()}")

    def set_capital(self, amount: float):
        store.set_setting("capital", float(amount))

    def start(self):
        if self.running and self._thread and self._thread.is_alive():
            return
        # Validate broker can be constructed for the selected mode (esp. LIVE).
        make_broker(self.mode, price_fn=data.last_price)
        # In LIVE mode, start the websocket price feed (falls back to REST if it
        # can't connect). Paper mode polls candles via REST.
        if self.mode == "live" and C.USE_LIVE_FEED:
            if feed.start(C.SYMBOLS):
                self._log("INFO", "live websocket feed started")
            else:
                self._log("WARN", f"live feed unavailable ({feed.last_error()}); using REST polling")
        store.set_setting("running", True)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._log("INFO", f"engine STARTED in {self.mode.upper()} mode")

    def stop(self):
        store.set_setting("running", False)
        self._stop.set()
        try:
            feed.stop()
        except Exception:
            pass
        self._log("WARN", "engine STOP requested (kill switch)")

    # ---------- guardrails ----------
    def _guardrails_ok(self) -> tuple[bool, str]:
        today = _today_str()
        day_net = store.todays_net(today)
        max_loss = -abs(C.MAX_DAILY_LOSS_PCT) / 100.0 * self.capital
        if day_net <= max_loss:
            return False, f"daily max-loss hit ({day_net:.0f} <= {max_loss:.0f})"
        if store.todays_trade_count(today) >= C.MAX_TRADES_PER_DAY:
            return False, "daily trade cap reached"
        return True, ""

    # ---------- main loop ----------
    def _loop(self):
        broker = make_broker(self.mode, price_fn=data.last_price)
        while not self._stop.is_set() and self.running:
            try:
                self._tick(broker)
            except Exception as e:  # never let one bad tick kill the engine
                self._log("ERROR", f"tick error: {e}")
            self._stop.wait(C.POLL_SECONDS)
        self.status_msg = "stopped"

    def _reset_day_if_needed(self):
        key = _today_str()
        if key != self._daykey:
            self._daykey = key
            self._daystate = {}

    def _tick(self, broker):
        now = _now_ist()
        hhmm = _hhmm(now)
        self._reset_day_if_needed()

        # Outside market hours: square nothing (already done at close), just idle.
        if hhmm < C.MARKET_OPEN or hhmm > C.MARKET_CLOSE:
            self.status_msg = f"market closed ({hhmm} IST)"
            return

        ok, why = self._guardrails_ok()
        if not ok:
            self.status_msg = f"paused: {why}"
            # still need to square off any open position at squareoff time
            if hhmm < C.SQUAREOFF:
                return

        self.status_msg = f"running ({self.mode}) {hhmm} IST"
        for sym in C.SYMBOLS:
            try:
                self._handle_symbol(broker, sym, now)
            except Exception as e:
                self._log("ERROR", f"{sym}: {e}")

    # ---------- per-symbol ORB logic ----------
    def _live_price(self, broker, sym: str) -> float | None:
        """Prefer the websocket feed (LIVE); fall back to broker REST LTP."""
        if self.mode == "live" and feed.is_running():
            p = feed.latest(sym)
            if p:
                return p
        return broker.ltp(sym)

    def _state(self, sym: str) -> dict:
        return self._daystate.setdefault(
            sym, {"or_high": None, "or_low": None, "pos": None, "done": False}
        )

    def _handle_symbol(self, broker, sym: str, now: dt.datetime):
        st = self._state(sym)
        df = data.today(sym)
        if df.empty:
            return
        hhmm = _hhmm(now)

        # Build opening range once the OR window has passed.
        if st["or_high"] is None:
            first_ts = df.index[0]
            or_cutoff = first_ts + pd.Timedelta(minutes=C.OPENING_RANGE_MIN)
            orc = df[df.index < or_cutoff]
            if len(orc) and now >= or_cutoff.to_pydatetime():
                st["or_high"] = float(orc["high"].max())
                st["or_low"] = float(orc["low"].min())
                self._log("INFO", f"{sym} OR set H={st['or_high']:.2f} L={st['or_low']:.2f}")
            else:
                return  # OR not ready yet

        price = self._live_price(broker, sym) or float(df["close"].iloc[-1])

        # ---- manage open position ----
        if st["pos"] is not None:
            self._manage_position(broker, sym, st, price, hhmm)
            return

        # ---- look for entry ----
        if st["done"] or hhmm >= C.ENTRY_CUTOFF:
            return
        ok, _ = self._guardrails_ok()
        if not ok:
            return

        vwap = _vwap(df)
        vw = float(vwap.iloc[-1]) if not pd.isna(vwap.iloc[-1]) else price
        long_ok = price > st["or_high"] and (not C.USE_VWAP_FILTER or price > vw)
        short_ok = price < st["or_low"] and (not C.USE_VWAP_FILTER or price < vw)

        if long_ok:
            self._enter(broker, sym, st, "LONG", price, stop=st["or_low"])
        elif short_ok:
            self._enter(broker, sym, st, "SHORT", price, stop=st["or_high"])

    def _enter(self, broker, sym, st, side, price, stop):
        risk = (price - stop) if side == "LONG" else (stop - price)
        if risk <= 0:
            return
        qty = int((self.capital * C.MIS_LEVERAGE) // price)
        if qty < 1:
            self._log("WARN", f"{sym} too expensive for capital, skip")
            st["done"] = True
            return
        target = price + C.RR * risk if side == "LONG" else price - C.RR * risk

        ot = C.ENTRY_ORDER_TYPE
        res = (broker.buy(sym, qty, price, ot) if side == "LONG"
               else broker.sell(sym, qty, price, ot))
        if not res.ok:
            self._log("ERROR", f"{sym} entry order failed: {res.message}")
            return
        fill = res.fill_price or price
        tid = store.insert_open_trade({
            "ts": _now_ist().strftime("%Y-%m-%d %H:%M:%S"),
            "mode": self.mode, "symbol": sym, "side": side, "qty": qty,
            "entry": round(fill, 2), "stop": round(stop, 2), "target": round(target, 2),
            "broker_order_id": res.order_id,
        })
        st["pos"] = {"id": tid, "side": side, "qty": qty, "entry": fill,
                     "stop": stop, "target": target,
                     "stop_oid": self._place_broker_stop(broker, sym, side, qty, stop)}
        st["done"] = True
        self._log("TRADE", f"{self.mode.upper()} ENTER {side} {qty} {sym} @ {fill:.2f} "
                           f"stop {stop:.2f} target {target:.2f}")

    def _place_broker_stop(self, broker, sym, side, qty, stop):
        """Optionally rest a real SL-M protective order at the stop (live only).

        Off by default (config.USE_BROKER_STOP). When on, the broker holds the
        stop leg; the engine then only acts on target/square-off and cancels
        this resting order before exiting for those reasons.
        """
        if not (C.USE_BROKER_STOP and getattr(broker, "is_live", False)):
            return None
        try:
            exit_side = "SELL" if side == "LONG" else "BUY"
            res = broker.place(sym, qty, exit_side, order_type="SL_M", trigger_price=stop)
            if res.ok:
                self._log("INFO", f"{sym} protective SL-M resting @ {stop:.2f} ({res.order_id})")
                return res.order_id
        except Exception as e:
            self._log("WARN", f"{sym} could not place protective stop: {e}")
        return None

    def _cancel_broker_stop(self, broker, sym, stop_oid):
        try:
            info = gc.resolve(sym)
            broker.cancel(stop_oid, info.segment)
        except Exception as e:
            self._log("WARN", f"{sym} could not cancel protective stop {stop_oid}: {e}")

    def _manage_position(self, broker, sym, st, price, hhmm):
        pos = st["pos"]
        side, stop, target = pos["side"], pos["stop"], pos["target"]
        exit_reason = None
        if hhmm >= C.SQUAREOFF:
            exit_reason = "squareoff"
        elif side == "LONG":
            if price <= stop:
                exit_reason = "stop"
            elif price >= target:
                exit_reason = "target"
        else:
            if price >= stop:
                exit_reason = "stop"
            elif price <= target:
                exit_reason = "target"
        if not exit_reason:
            return

        qty = pos["qty"]
        stop_oid = pos.get("stop_oid")
        if exit_reason == "stop" and stop_oid:
            # The resting broker SL-M handles the actual exit fill; don't send a
            # duplicate order — just book it at the stop price.
            exit_px = stop
        else:
            # Cancel any resting protective stop before exiting on target/squareoff.
            if stop_oid:
                self._cancel_broker_stop(broker, sym, stop_oid)
            ot = C.EXIT_ORDER_TYPE
            res = (broker.sell(sym, qty, price, ot) if side == "LONG"
                   else broker.buy(sym, qty, price, ot))
            exit_px = res.fill_price or price
        entry = pos["entry"]
        gross = (exit_px - entry) * qty if side == "LONG" else (entry - exit_px) * qty
        buy_val = entry * qty if side == "LONG" else exit_px * qty
        sell_val = exit_px * qty if side == "LONG" else entry * qty
        cost = costs.round_trip_costs(buy_val, sell_val)
        net = gross - cost
        store.close_trade(pos["id"], round(exit_px, 2), round(gross, 2),
                          round(cost, 2), round(net, 2), exit_reason)
        st["pos"] = None
        self._log("TRADE", f"{self.mode.upper()} EXIT {side} {qty} {sym} @ {exit_px:.2f} "
                           f"({exit_reason}) net Rs {net:+.2f}")

    def _log(self, level, msg):
        store.add_log(_now_ist().strftime("%Y-%m-%d %H:%M:%S"), level, msg)


# module-level singleton used by the web app
engine = Engine()
