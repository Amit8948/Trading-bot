"""Flask web app: dashboard + REST API for the trading bot.

Run locally:   ./venv/bin/python app.py
On a server:   ./venv/bin/gunicorn -w 1 -b 0.0.0.0:8000 app:app
               (use -w 1 — the engine is a single background thread/singleton)
"""
from __future__ import annotations

import datetime as dt
import re

from flask import Flask, jsonify, render_template, request

import account
import config as C
import data
import feed
import fno
import groww_client as gc
import store
from backtest import backtest_symbol, summarize  # reuse stage-1 engine
from broker import make_broker
from engine import engine, _today_str

app = Flask(__name__)
store.init()

# sensible defaults on first boot
if store.get_setting("mode") is None:
    store.set_setting("mode", "paper")
if store.get_setting("capital") is None:
    store.set_setting("capital", C.CAPITAL)
if store.get_setting("running") is None:
    store.set_setting("running", False)


# ---- live-tunable strategy knobs ---------------------------------------------
# These mirror names in config.py. Because every module reads `config.X` at call
# time, mutating the config module at runtime instantly re-tunes BOTH the live
# engine and the backtest. Overrides are persisted in the settings table, so
# they survive restarts.
TUNABLE = {
    "SYMBOLS":            {"type": "symbols"},
    "INTERVAL":           {"type": "choice", "choices": ["1m", "2m", "3m", "5m", "10m", "15m", "30m", "60m"]},
    "OPENING_RANGE_MIN":  {"type": "int",   "min": 5,   "max": 120},
    "ENTRY_CUTOFF":       {"type": "time"},
    "RR":                 {"type": "float", "min": 0.5, "max": 10},
    "USE_VWAP_FILTER":    {"type": "bool"},
    "MAX_TRADES_PER_DAY": {"type": "int",   "min": 1,   "max": 20},
    "MAX_DAILY_LOSS_PCT": {"type": "float", "min": 0.5, "max": 50},
    "PRODUCT":            {"type": "choice", "choices": ["MIS", "CNC", "NRML"]},
    "ENTRY_ORDER_TYPE":   {"type": "choice", "choices": ["MARKET", "LIMIT"]},
    "EXIT_ORDER_TYPE":    {"type": "choice", "choices": ["MARKET", "LIMIT"]},
}


def _coerce(key: str, raw):
    """Validate + normalise one knob value, or raise ValueError."""
    spec = TUNABLE[key]
    t = spec["type"]
    if t == "symbols":
        parts = (raw.replace(",", " ").split() if isinstance(raw, str)
                 else [str(p) for p in raw])
        syms = []
        for p in parts:
            p = p.strip().upper()
            if not p:
                continue
            syms.append(p if "." in p else p + ".NS")
        if not syms:
            raise ValueError("enter at least one stock symbol")
        return syms
    if t == "choice":
        v = str(raw)
        if v not in spec["choices"]:
            raise ValueError(f"{key} must be one of {spec['choices']}")
        return v
    if t == "bool":
        return raw is True or str(raw).lower() in ("1", "true", "yes", "on")
    if t == "time":
        v = str(raw)
        if not re.match(r"^\d{2}:\d{2}$", v):
            raise ValueError(f"{key} must look like HH:MM")
        return v
    if t == "int":
        v = int(float(raw))
        if not (spec["min"] <= v <= spec["max"]):
            raise ValueError(f"{key} must be {spec['min']}–{spec['max']}")
        return v
    if t == "float":
        v = round(float(raw), 4)
        if not (spec["min"] <= v <= spec["max"]):
            raise ValueError(f"{key} must be {spec['min']}–{spec['max']}")
        return v
    raise ValueError("unknown knob type")


def _apply_saved_knobs():
    for k, v in (store.get_setting("knobs", {}) or {}).items():
        if k in TUNABLE:
            try:
                setattr(C, k, _coerce(k, v))
            except Exception:
                pass  # ignore a stale/invalid saved knob, keep config default


_apply_saved_knobs()


@app.route("/api/config")
def api_config_get():
    return jsonify({k: getattr(C, k) for k in TUNABLE})


@app.route("/api/config", methods=["POST"])
def api_config_set():
    body = request.json or {}
    try:
        updated = {k: _coerce(k, body[k]) for k in TUNABLE if k in body}
    except (ValueError, TypeError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    for k, v in updated.items():
        setattr(C, k, v)
    store.set_setting("knobs", {k: getattr(C, k) for k in TUNABLE})
    if updated:
        engine._log("INFO", "strategy knobs updated: " + ", ".join(updated))
    return jsonify({"ok": True, "config": {k: getattr(C, k) for k in TUNABLE}})


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def api_status():
    today = _today_str()
    return jsonify({
        "mode": engine.mode,
        "running": engine.running,
        "status_msg": engine.status_msg,
        "capital": engine.capital,
        "leverage": C.MIS_LEVERAGE,
        "symbols": C.SYMBOLS,
        "today_net": round(store.todays_net(today), 2),
        "total_net": round(store.total_net(), 2),
        "today_trades": store.todays_trade_count(today),
        "max_trades": C.MAX_TRADES_PER_DAY,
        "max_daily_loss_pct": C.MAX_DAILY_LOSS_PCT,
        "open_trades": store.open_trades(),
        "product": C.PRODUCT,
        "groww_configured": gc.is_configured(),
        "groww_error": gc.last_error(),
        "feed_running": feed.is_running(),
        "server_time_ist": dt.datetime.now(
            dt.timezone(dt.timedelta(hours=5, minutes=30))
        ).strftime("%H:%M:%S"),
    })


@app.route("/api/mode", methods=["POST"])
def api_mode():
    mode = (request.json or {}).get("mode")
    if mode not in ("paper", "live"):
        return jsonify({"ok": False, "error": "mode must be 'paper' or 'live'"}), 400
    if engine.running:
        return jsonify({"ok": False, "error": "stop the engine before switching mode"}), 400
    try:
        engine.set_mode(mode)
        return jsonify({"ok": True, "mode": mode})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/capital", methods=["POST"])
def api_capital():
    amt = (request.json or {}).get("capital")
    try:
        amt = float(amt)
        assert amt > 0
    except Exception:
        return jsonify({"ok": False, "error": "capital must be a positive number"}), 400
    engine.set_capital(amt)
    return jsonify({"ok": True, "capital": amt})


@app.route("/api/test_connection", methods=["POST"])
def api_test_connection():
    """No-order health check for the CURRENT mode.

    PAPER -> verifies the data feed returns a price.
    LIVE  -> builds the Groww client (validates auth) and fetches a live LTP
             (validates subscription + connectivity). Places NO order.
    """
    mode = engine.mode
    try:
        broker = make_broker(mode, price_fn=data.last_price)
    except Exception as e:
        return jsonify({"ok": False, "mode": mode, "detail": str(e)}), 200
    try:
        h = broker.test()
        return jsonify({"ok": h.ok, "mode": mode, "detail": h.detail,
                        "sample_price": h.sample_price}), 200
    except Exception as e:
        return jsonify({"ok": False, "mode": mode, "detail": str(e)}), 200


@app.route("/api/start", methods=["POST"])
def api_start():
    try:
        engine.start()
        return jsonify({"ok": True})
    except Exception as e:  # e.g. LIVE mode without API key / SDK
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/stop", methods=["POST"])
def api_stop():
    engine.stop()
    return jsonify({"ok": True})


@app.route("/api/trades")
def api_trades():
    return jsonify(store.recent_trades(200))


@app.route("/api/logs")
def api_logs():
    return jsonify(store.recent_logs(60))


@app.route("/api/backtest", methods=["POST"])
def api_backtest():
    """Run the Stage-1 ORB backtest across configured symbols, return summary."""
    all_trades = []
    cap = engine.capital  # use the LIVE dashboard capital so changes show up
    for sym in C.SYMBOLS:
        all_trades += backtest_symbol(sym, capital=cap, leverage=C.MIS_LEVERAGE)
    if not all_trades:
        return jsonify({"ok": True, "trades": 0, "summary": {}, "capital": cap})
    import pandas as pd
    df = pd.DataFrame(all_trades)
    gross, cost, net = df["gross"].sum(), df["cost"].sum(), df["net"].sum()
    wins = int((df["net"] > 0).sum())
    by = (df.groupby("symbol")
            .agg(trades=("net", "size"), net=("net", "sum"), cost=("cost", "sum"))
            .round(2).reset_index().to_dict(orient="records"))
    return jsonify({
        "ok": True,
        "trades": len(df),
        "win_rate": round(100 * wins / len(df), 1),
        "gross": round(float(gross), 2),
        "cost": round(float(cost), 2),
        "net": round(float(net), 2),
        "net_pct": round(100 * float(net) / cap, 1),
        "capital": cap,
        "by_symbol": by,
    })


# ---- Groww account & portfolio (read-only, live data when key present) -------
@app.route("/api/profile")
def api_profile():
    return jsonify(account.profile())


@app.route("/api/margin")
def api_margin():
    return jsonify(account.margin())


@app.route("/api/positions")
def api_positions():
    return jsonify(account.positions(request.args.get("segment")))


@app.route("/api/holdings")
def api_holdings():
    return jsonify(account.holdings())


@app.route("/api/quote/<path:symbol>")
def api_quote(symbol):
    return jsonify(account.quote(symbol))


# ---- live order book (Groww) + actions --------------------------------------
@app.route("/api/orders")
def api_orders():
    return jsonify(account.order_list(request.args.get("segment")))


@app.route("/api/order/cancel", methods=["POST"])
def api_order_cancel():
    body = request.json or {}
    oid, seg = body.get("groww_order_id"), body.get("segment", "CASH")
    if not oid:
        return jsonify({"ok": False, "error": "groww_order_id required"}), 400
    try:
        return jsonify({"ok": True, "data": make_broker("live").cancel(oid, seg)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 200


@app.route("/api/order/modify", methods=["POST"])
def api_order_modify():
    b = request.json or {}
    try:
        res = make_broker("live").modify(
            b["groww_order_id"], b.get("segment", "CASH"),
            b.get("order_type", "LIMIT"), b["quantity"],
            price=b.get("price"), trigger_price=b.get("trigger_price"))
        return jsonify({"ok": True, "data": res})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 200


@app.route("/api/order/place", methods=["POST"])
def api_order_place():
    """Manual order placement from the dashboard (uses config product)."""
    b = request.json or {}
    try:
        r = make_broker("live").place(
            b["symbol"], int(b["quantity"]), b["transaction_type"],
            order_type=b.get("order_type", "MARKET"),
            price=b.get("price"), trigger_price=b.get("trigger_price"))
        return jsonify({"ok": r.ok, "order_id": r.order_id, "status": r.status,
                        "message": r.message})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 200


# ---- F&O / option chain ------------------------------------------------------
@app.route("/api/fno/underlyings")
def api_fno_underlyings():
    return jsonify({"ok": True, "underlyings": fno.underlyings()})


@app.route("/api/fno/expiries")
def api_fno_expiries():
    u = request.args.get("underlying", "NIFTY")
    return jsonify(fno.expiries(u, request.args.get("exchange", "NSE")))


@app.route("/api/fno/option_chain")
def api_fno_option_chain():
    u = request.args.get("underlying", "NIFTY")
    exp = request.args.get("expiry")
    if not exp:
        return jsonify({"ok": False, "error": "expiry (YYYY-MM-DD) required"}), 400
    return jsonify(fno.option_chain(u, exp, request.args.get("exchange", "NSE")))


@app.route("/api/fno/margin", methods=["POST"])
def api_fno_margin():
    b = request.json or {}
    return jsonify(fno.order_margin(b.get("orders", []), b.get("segment", "FNO")))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
