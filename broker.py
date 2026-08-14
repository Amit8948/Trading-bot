"""Broker abstraction: one interface, two implementations.

  PaperBroker  -> simulates fills at a reference price, no real money.
  GrowwBroker  -> places REAL orders via the growwapi SDK (any order type /
                  product / segment) and exposes the full order lifecycle:
                  place, modify, cancel, status, detail, list.

The engine talks only to buy()/sell()/ltp(), so flipping PAPER<->LIVE changes
nothing in the strategy logic. The richer methods (modify/cancel/status/...)
are used by the dashboard's order-book panel.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import config as C
import groww_client as gc


@dataclass
class OrderResult:
    ok: bool
    fill_price: float
    order_id: str
    status: str = ""
    message: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class HealthResult:
    ok: bool
    detail: str
    sample_price: float | None = None


class BaseBroker:
    name = "base"
    is_live = False

    def ltp(self, symbol: str) -> float | None:
        raise NotImplementedError

    def buy(self, symbol: str, qty: int, price: float, order_type: str = "MARKET") -> OrderResult:
        raise NotImplementedError

    def sell(self, symbol: str, qty: int, price: float, order_type: str = "MARKET") -> OrderResult:
        raise NotImplementedError

    def test(self) -> HealthResult:
        raise NotImplementedError


# ----------------------------------------------------------------------------
class PaperBroker(BaseBroker):
    """Fills instantly at the reference price. Uses a pluggable price function
    (Groww LTP by default) only for ltp lookups."""

    name = "paper"
    is_live = False

    def __init__(self, price_fn=None):
        self._price_fn = price_fn

    def ltp(self, symbol: str) -> float | None:
        if self._price_fn:
            try:
                return self._price_fn(symbol)
            except Exception:
                return None
        return None

    def buy(self, symbol, qty, price, order_type="MARKET"):
        return OrderResult(True, price, f"PAPER-BUY-{symbol}", "FILLED", "simulated")

    def sell(self, symbol, qty, price, order_type="MARKET"):
        return OrderResult(True, price, f"PAPER-SELL-{symbol}", "FILLED", "simulated")

    def test(self) -> HealthResult:
        sym = C.SYMBOLS[0] if C.SYMBOLS else "RELIANCE"
        if not gc.is_configured():
            return HealthResult(False, "No Groww API key set — data feed unavailable. "
                                       "Add GROWW_API_KEY to enable paper trading.")
        px = self.ltp(sym)
        if px is None:
            return HealthResult(False, f"Data feed returned no price for {sym} "
                                       "(market closed / key invalid).")
        return HealthResult(True, f"Paper feed OK — {sym} last {px:.2f}", px)


# ----------------------------------------------------------------------------
_ORDER_TYPES = {
    "MARKET": "ORDER_TYPE_MARKET", "LIMIT": "ORDER_TYPE_LIMIT",
    "SL": "ORDER_TYPE_STOP_LOSS", "SL_M": "ORDER_TYPE_STOP_LOSS_MARKET",
}
_PRODUCTS = {"MIS": "PRODUCT_MIS", "CNC": "PRODUCT_CNC", "NRML": "PRODUCT_NRML",
             "MTF": "PRODUCT_MTF"}


class GrowwBroker(BaseBroker):
    """LIVE orders via the official `growwapi` SDK. All orders are intraday or
    delivery depending on config.PRODUCT; order type per call."""

    name = "live"
    is_live = True

    def __init__(self):
        self.api = gc.get_api()  # raises a clear RuntimeError if unconfigured

    # ---- constant helpers (resolve string -> SDK constant) ----
    def _const(self, name: str, default=None):
        return getattr(self.api, name, default)

    def _order_type(self, ot: str):
        return self._const(_ORDER_TYPES.get((ot or "MARKET").upper(), "ORDER_TYPE_MARKET"))

    def _product(self):
        return self._const(_PRODUCTS.get((C.PRODUCT or "MIS").upper(), "PRODUCT_MIS"))

    def _segment_const(self, segment: str):
        return self._const(f"SEGMENT_{(segment or 'CASH').upper()}", segment)

    def _exchange_const(self, exchange: str):
        return self._const(f"EXCHANGE_{(exchange or 'NSE').upper()}", exchange)

    # ---- prices ----
    def ltp(self, symbol: str) -> float | None:
        info = gc.resolve(symbol)
        try:
            resp = self.api.get_ltp(exchange_trading_symbols=(info.ex_sym,),
                                    segment=self._segment_const(info.segment))
            if isinstance(resp, dict) and resp:
                v = resp.get(info.ex_sym, next(iter(resp.values())))
                return float(v)
            return float(resp)
        except Exception:
            return None

    def quote(self, symbol: str) -> dict:
        info = gc.resolve(symbol)
        return self.api.get_quote(trading_symbol=info.trading_symbol,
                                  exchange=self._exchange_const(info.exchange),
                                  segment=self._segment_const(info.segment))

    # ---- order placement ----
    def place(self, symbol, qty, transaction_type, order_type="MARKET",
              price=None, trigger_price=None) -> OrderResult:
        info = gc.resolve(symbol)
        tt = self._const(f"TRANSACTION_TYPE_{transaction_type.upper()}", transaction_type)
        kwargs = dict(
            trading_symbol=info.trading_symbol,
            quantity=int(qty),
            validity=self._const("VALIDITY_DAY", "DAY"),
            exchange=self._exchange_const(info.exchange),
            segment=self._segment_const(info.segment),
            product=self._product(),
            order_type=self._order_type(order_type),
            transaction_type=tt,
        )
        if price is not None:
            kwargs["price"] = float(price)
        if trigger_price is not None:
            kwargs["trigger_price"] = float(trigger_price)
        try:
            resp = self.api.place_order(**kwargs)
        except Exception as e:
            return OrderResult(False, 0.0, "", "FAILED", str(e))
        d = resp if isinstance(resp, dict) else {}
        oid = d.get("groww_order_id") or d.get("order_id") or d.get("id") or ""
        status = d.get("order_status") or d.get("status") or ""
        fill = float(price) if price else (self.ltp(symbol) or 0.0)
        return OrderResult(bool(oid), fill, str(oid), str(status),
                           d.get("remark", str(resp)), d)

    def _limit_price(self, symbol, side):
        """A marketable limit price = LTP nudged through by LIMIT_SLIPPAGE_PCT."""
        px = self.ltp(symbol)
        if px is None:
            return None
        slip = px * C.LIMIT_SLIPPAGE_PCT / 100.0
        return round(px + slip, 2) if side == "BUY" else round(px - slip, 2)

    def buy(self, symbol, qty, price, order_type="MARKET"):
        p = self._limit_price(symbol, "BUY") if order_type.upper() == "LIMIT" else None
        return self.place(symbol, qty, "BUY", order_type, price=p)

    def sell(self, symbol, qty, price, order_type="MARKET"):
        p = self._limit_price(symbol, "SELL") if order_type.upper() == "LIMIT" else None
        return self.place(symbol, qty, "SELL", order_type, price=p)

    # ---- order lifecycle ----
    def modify(self, groww_order_id, segment, order_type, qty,
               price=None, trigger_price=None) -> dict:
        return self.api.modify_order(
            groww_order_id=groww_order_id, segment=self._segment_const(segment),
            order_type=self._order_type(order_type), quantity=int(qty),
            price=price, trigger_price=trigger_price)

    def cancel(self, groww_order_id, segment) -> dict:
        return self.api.cancel_order(groww_order_id=groww_order_id,
                                     segment=self._segment_const(segment))

    def order_status(self, groww_order_id, segment) -> dict:
        return self.api.get_order_status(groww_order_id=groww_order_id,
                                         segment=self._segment_const(segment))

    def order_detail(self, groww_order_id, segment) -> dict:
        return self.api.get_order_detail(groww_order_id=groww_order_id,
                                         segment=self._segment_const(segment))

    def order_list(self, segment=None, page=0, page_size=25) -> dict:
        seg = self._segment_const(segment) if segment else None
        return self.api.get_order_list(segment=seg, page=page, page_size=page_size)

    def trades_for_order(self, groww_order_id, segment, page=0, page_size=25) -> dict:
        return self.api.get_trade_list_for_order(
            groww_order_id=groww_order_id, segment=self._segment_const(segment),
            page=page, page_size=page_size)

    def test(self) -> HealthResult:
        sym = C.SYMBOLS[0] if C.SYMBOLS else "RELIANCE"
        try:
            self.api.get_user_profile()
        except Exception as e:
            return HealthResult(False, f"Authenticated client built, but profile call failed: {e}")
        px = self.ltp(sym)
        if px is None or px == 0.0:
            return HealthResult(False, f"Authenticated, but no live price for {sym}. "
                                       "Check the Trading API subscription and market hours.")
        return HealthResult(True, f"Groww live OK — {gc.resolve(sym).ex_sym} LTP {px:.2f}", px)


def make_broker(mode: str, price_fn=None) -> BaseBroker:
    """Factory used by the engine. mode in {'paper','live'}."""
    if mode == "live":
        return GrowwBroker()
    return PaperBroker(price_fn=price_fn)
