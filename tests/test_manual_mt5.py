"""
Manual MT5 demo path (Item A) - soft/hard gates, proposals, retry.

All broker contact is mocked at the manual module's seams; nothing
is sent. Run: python tests/test_manual_mt5.py
"""

import os
import sys
import time
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import manual

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


INFO = types.SimpleNamespace(
    volume_min=0.01, volume_max=200.0, volume_step=0.01,
    trade_stops_level=0, trade_freeze_level=0, point=0.01, digits=2)


class FakeMT5:
    def symbol_info(self, symbol):
        return INFO


def _quote(bid=47000.0, ask=47001.0):
    return {
        "bid": bid, "ask": ask,
        "mid": (bid + ask) / 2.0,
        "time_msc": int(time.time() * 1000),
        "spread_points": int((ask - bid) / 0.01),
        "spread_trustworthy": True,
        "symbol": "BTCUSDz",
    }


class FakeBackend:
    def __init__(self, results=None):
        self.calls = []
        self.results = list(results or [])

    def __call__(self, request):
        self.calls.append(request)
        if self.results:
            return self.results.pop(0)
        return types.SimpleNamespace(
            ok=True, ticket=999, broker_symbol="BTCUSDz",
            lots=request.lots, entry=47000.5, reason="")


def _patches(backend, quote=None, realised=0.0, atr_value=100.0):
    return [
        mock.patch.object(
            manual, "_verify_demo",
            lambda: types.SimpleNamespace(balance=10000.0, login=123)),
        mock.patch.object(
            manual, "_quote_full", lambda c: quote or _quote()),
        mock.patch.object(
            manual, "_symbol_info_for",
            lambda c: (FakeMT5(), "BTCUSDz", None)),
        mock.patch.object(manual, "_backend_place", backend),
        mock.patch.object(
            manual, "_today_realised_usd", lambda mt5: realised),
        mock.patch.object(manual, "_atr_value", lambda c, tf="M15": atr_value),
    ]


def _run(patches, fn):
    for p in patches:
        p.start()
    try:
        return fn()
    finally:
        for p in reversed(patches):
            p.stop()


print("1. NO-STOP PROPOSAL (SL mandatory, no dead end)")

backend = FakeBackend()
result = _run(_patches(backend), lambda: manual.place_order_mt5(
    "BTCUSD", "BUY", lots=0.01, stop_loss=None, take_profit=None))

check("no-stop returns a confirmation proposal",
      result.get("needs_confirmation") is True
      and result.get("kind") == "stop_proposal", str(result))
check("proposal stop is 1.5xATR below entry",
      abs(result["proposal"]["stop_loss"] - (47000.5 - 150.0)) < 0.01,
      str(result.get("proposal")))
check("nothing was sent", backend.calls == [])

backend = FakeBackend()
result = _run(_patches(backend), lambda: manual.place_order_mt5(
    "BTCUSD", "BUY", lots=0.01, confirmed={
        "stop_loss": 46850.5, "take_profit": 47300.5,
        "price_at_proposal": 47000.5, "atr": 100.0}))
check("confirmed proposal executes through the backend",
      result.get("ok") is True and len(backend.calls) == 1,
      str(result))
check("submitted stop is the proposed one",
      backend.calls and backend.calls[0].stop_loss == 46850.5)

print("\n2. SOFT GATE OVERRIDE (spread) AT REDUCED SIZE")

backend = FakeBackend()
wide = _quote(bid=47000.0, ask=47500.0)
result = _run(_patches(backend, quote=wide), lambda: manual.place_order_mt5(
    "BTCUSD", "BUY", lots=0.03, stop_loss=46850.0, take_profit=47300.0))

check("wide spread is a soft confirmation, not a refusal",
      result.get("needs_confirmation") is True
      and result.get("kind") == "soft_override", str(result))
check("reduced lots are half the request, floored to step",
      (result.get("proposal") or {}).get("lots") == 0.01,
      str(result.get("proposal")))
check("nothing sent before confirmation", backend.calls == [])

confirmed = dict(result["proposal"])
confirmed["soft_reasons"] = result.get("soft_reasons")
backend2 = FakeBackend()
result2 = _run(_patches(backend2, quote=wide),
               lambda: manual.place_order_mt5(
                   "BTCUSD", "BUY", lots=0.03, stop_loss=46850.0,
                   take_profit=47300.0, confirmed=confirmed))
check("confirmed soft override executes at reduced size",
      result2.get("ok") is True and backend2.calls
      and backend2.calls[0].lots == 0.01, str(result2))

print("\n3. HARD GATES STAY REFUSED")

backend = FakeBackend()
result = _run(_patches(backend, realised=-5000.0),
              lambda: manual.place_order_mt5(
                  "BTCUSD", "BUY", lots=0.01, stop_loss=46850.0,
                  take_profit=47300.0))
check("daily loss cap refuses regardless of confirmation",
      result.get("ok") is False
      and "Daily loss cap" in result.get("reason", "")
      and backend.calls == [], str(result))

backend = FakeBackend()
patches = _patches(backend)
patches[0] = mock.patch.object(
    manual, "_verify_demo",
    side_effect=RuntimeError("This is a LIVE account"))
result = _run(patches, lambda: manual.place_order_mt5(
    "BTCUSD", "BUY", lots=0.01, stop_loss=46850.0,
    take_profit=47300.0))
check("demo proof failure refuses before any send",
      result.get("ok") is False
      and "Demo check failed" in result.get("reason", "")
      and backend.calls == [], str(result))

print("\n4. EXPIRY + PRICE MOVED ABORT (server pending state)")

import server as app_server

token = app_server._manual_pending_create(
    {"kind": "stop_proposal", "canonical": "BTCUSD"})
app_server._MANUAL_PENDING[token]["expires_at"] = time.time() - 1
_taken, error = app_server._manual_pending_take(token)
check("expired confirmation is refused as expired",
      _taken is None and "expired" in (error or "").lower(), str(error))

backend = FakeBackend()
moved = _quote(bid=47200.0, ask=47201.0)
result = _run(_patches(backend, quote=moved),
              lambda: manual.place_order_mt5(
                  "BTCUSD", "BUY", lots=0.01,
                  confirmed={
                      "stop_loss": 46850.5, "take_profit": 47300.5,
                      "price_at_proposal": 47000.5, "atr": 100.0}))
check("price moved >0.5 ATR during confirmation aborts",
      result.get("ok") is False
      and "Price moved" in result.get("reason", "")
      and backend.calls == [], str(result))

print("\n5. CORRECTED-PARAMS RETRY (broker reject, one retry)")

fail_first = types.SimpleNamespace(
    ok=False, reason="The stop is too close to the market",
    ticket=None, broker_symbol="BTCUSDz", lots=0.01, entry=None)
backend = FakeBackend(results=[fail_first])
result = _run(_patches(backend), lambda: manual.place_order_mt5(
    "BTCUSD", "BUY", lots=0.01, stop_loss=47000.9,
    take_profit=47300.0))
check("broker stop rejection retries once and succeeds",
      result.get("ok") is True and len(backend.calls) == 2
      and backend.calls[1].stop_loss < backend.calls[0].stop_loss,
      str(result))
check("the correction is reported",
      bool(result.get("corrected")), str(result.get("corrected")))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
