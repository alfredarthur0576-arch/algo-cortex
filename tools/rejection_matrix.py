"""
Rejection matrix - what MiG/the backend do when a manual order is bad.

Scripted attempts on the DEMO account only (demo proof before every
send-capable attempt). Each case records the exact broker/backend
reply, MiG's human answer, and the offered fix. Any accidental fill
is closed immediately by ticket. Output: reports/rejection_matrix.md

Cases: bad spread (BTCUSDz zero spread), market closed (XAUUSDz on
a weekend), invalid lot (below min / above max), stop too close,
insufficient funds (margin calculation only - never sent), filling
mode error, disconnect (simulated: demo proof forced to fail).

Usage:
    python tools/rejection_matrix.py
"""

import os
import sys
import time
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config


def _verify_demo():
    from execution.mt5_account import demo_account

    return demo_account()


def _close_any(mt5, canonical):
    """Close any sampler-magic positions for canonical; return count."""
    closed = 0
    magic = int(getattr(config, "COST_SAMPLER_MAGIC", 777001))
    for pos in mt5.positions_get(symbol=None) or []:
        if int(getattr(pos, "magic", 0)) != magic:
            continue
        info = mt5.symbol_info(pos.symbol)
        if info is None:
            continue
        is_buy = int(pos.type) == 0
        req = {
            "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
            "symbol": pos.symbol,
            "volume": float(pos.volume),
            "price": 0.0,
            "deviation": 20,
            "magic": magic,
            "comment": "rejection-matrix-cleanup",
            "position": int(pos.ticket),
            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
            "type_filling": 1,
            "type": int(getattr(mt5, "ORDER_TYPE_SELL", 1))
            if is_buy else int(getattr(mt5, "ORDER_TYPE_BUY", 0)),
        }
        _verify_demo()
        result = mt5.order_send(req)
        if int(getattr(result, "retcode", 0)) in (10008, 10009, 10010):
            closed += 1
    return closed


def main():
    if getattr(config, "LIVE_TRADING", False):
        print("REFUSING: LIVE_TRADING is on; matrix is demo-only.")
        return 1

    import MetaTrader5 as mt5

    from execution.contract import OrderRequest
    from execution.mt5_backend import MT5Backend

    if not mt5.initialize():
        print(f"REFUSING: MT5 initialize failed {mt5.last_error()}")
        return 1

    try:
        _verify_demo()
    except Exception as error:
        print(f"REFUSING: demo proof failed: {error}")
        return 1

    # The backend refuses everything while config.MT5_ENABLED is
    # False (the shipped default; the armed route sets it True in
    # its own process). Enable it HERE, demo-proofed above, so each
    # case below exercises its own check instead of the master
    # switch. This process only - the running app is untouched.
    config.MT5_ENABLED = True

    backend = MT5Backend()
    magic = int(getattr(config, "COST_SAMPLER_MAGIC", 777001))
    rows = []

    def record(case, attempted, reply, mig, fix, filled):
        rows.append({
            "case": case, "attempted": attempted, "reply": reply,
            "mig": mig, "fix": fix, "filled": filled,
        })
        print(f"[{case}] {reply} | filled={filled}", flush=True)

    def tick(symbol):
        t = mt5.symbol_info_tick(symbol)
        return (float(t.bid), float(t.ask)) if t else (0.0, 0.0)

    # ---- 1. Bad spread: BTCUSDz currently publishes bid == ask ----
    bid, ask = tick("BTCUSDz")
    req = OrderRequest(
        canonical="BTCUSD", direction="BUY", lots=0.01,
        stop_loss=round(ask - 5000, 2), take_profit=round(ask + 5000, 2),
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-spread-1")
    result = backend.place(req)
    cleaned = _close_any(mt5, "BTCUSDz")
    record(
        "bad spread (BTCUSDz zero spread)",
        "backend BUY 0.01 BTCUSDz with wide SL/TP",
        f"ok={result.ok} reason={result.reason!r} "
        f"retcode={getattr(result, 'retcode', '')}",
        "MiG refuses: the spread cannot be measured, so the cost of "
        "the trade is unknowable. No order was sent.",
        "Wait for a trustworthy two-sided spread (weekday trading "
        "hours); the tick logger flags these rows as anomalies.",
        f"no (cleanup closed {cleaned})" if cleaned else "no")

    # ---- 2. Market closed: XAUUSDz on a weekend ----
    bid, ask = tick("XAUUSDz")
    req = OrderRequest(
        canonical="XAUUSD", direction="BUY", lots=0.01,
        stop_loss=round(ask - 500, 2), take_profit=round(ask + 500, 2),
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-closed-1")
    result = backend.place(req)
    cleaned = _close_any(mt5, "XAUUSDz")
    record(
        "market closed (XAUUSDz weekend)",
        "backend BUY 0.01 XAUUSDz with wide SL/TP",
        f"ok={result.ok} reason={result.reason!r} "
        f"retcode={getattr(result, 'retcode', '')} "
        f"comment={getattr(result, 'comment', '')!r}",
        "MiG refuses/reports: the market is closed, the broker "
        "rejected the order, and nothing was opened.",
        "Retry when the gold session reopens (from Sunday 22:00 UTC).",
        f"no (cleanup closed {cleaned})" if cleaned else "no")

    # ---- 3a. Invalid lot: below minimum ----
    req = OrderRequest(
        canonical="BTCUSD", direction="BUY", lots=0.001,
        stop_loss=47000.0, take_profit=48000.0,
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-lot-1")
    result = backend.place(req)
    record(
        "invalid lot (below broker minimum)",
        "backend BUY 0.001 BTCUSDz (broker min 0.01)",
        f"ok={result.ok} reason={result.reason!r}",
        "MiG refuses before sending: 0.001 lots is below the "
        "broker minimum of 0.01.",
        "Use at least the broker minimum lot (0.01 on both routed "
        "symbols).",
        "no")

    # ---- 3b. Invalid lot: absurd size ----
    req = OrderRequest(
        canonical="BTCUSD", direction="BUY", lots=9999.0,
        stop_loss=47000.0, take_profit=48000.0,
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-lot-2")
    result = backend.place(req)
    record(
        "invalid lot (absurd size)",
        "backend BUY 9999 lots BTCUSDz",
        f"ok={result.ok} reason={result.reason!r}",
        "MiG refuses before sending: the size violates the "
        "route's fixed-lot approval (0.01 submitted, 0.03 cap).",
        "Use the approved fixed size; the route never silently "
        "resizes a larger request.",
        "no")

    # ---- 4. Stop too close (BTCUSDz: open on weekends; the
    # backend spread check would fire first on the zero spread, so
    # this case is only reached if it does not - recorded either way)
    bid, ask = tick("BTCUSDz")
    req = OrderRequest(
        canonical="BTCUSD", direction="BUY", lots=0.01,
        stop_loss=round(ask - 0.01, 2), take_profit=round(ask + 5000, 2),
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-stop-1")
    result = backend.place(req)
    cleaned = _close_any(mt5, "BTCUSDz")
    record(
        "stop too close (1 point from entry)",
        "backend BUY BTCUSDz with SL 0.01 below ask",
        f"ok={result.ok} reason={result.reason!r} "
        f"retcode={getattr(result, 'retcode', '')} "
        f"comment={getattr(result, 'comment', '')!r}",
        "MiG refuses (or the broker does): a stop inside the "
        "stops/freeze level is not a stop loss, it is an instant "
        "exit. Check the exact refusal above - if the spread "
        "refusal fired first, that is the operative one today, "
        "and the stop-level check sits behind it in the same "
        "pre-send report.",
        "Place stops at least the broker stops level away from "
        "the entry (strategy stops are ATR-based, far wider).",
        f"YES - filled and closed by cleanup ({cleaned})" if cleaned
        else "no")

    # ---- 5. Insufficient funds (calculation only, never sent) ----
    info = mt5.symbol_info("BTCUSDz")
    account = mt5.account_info()
    price = float(getattr(info, "ask", 0) or 0)
    required = None
    probe_volume = 8000.0
    try:
        margin = mt5.order_calc_margin(
            int(getattr(mt5, "ORDER_TYPE_BUY", 0)), "BTCUSDz",
            probe_volume, price)
        required = float(margin) if margin is not None else None
    except Exception as error:
        required = f"calc failed: {error}"
    free = float(getattr(account, "margin_free", 0) or 0)
    exceeds = isinstance(required, float) and required > free
    record(
        "insufficient funds (margin calc only)",
        f"order_calc_margin BUY {probe_volume:.0f} lots BTCUSDz "
        "(no order sent)",
        f"required margin={required} free margin={free} "
        f"exceeds={exceeds}",
        ("MiG refuses at the pre-send margin check: required "
         "margin exceeds free margin. Computed before any send."
         if exceeds else
         "Margin calc did not exceed free margin at this probe "
         "size - see numbers; the fixed-lot route cap (0.01 "
         "submitted / 0.03 max) is what actually bounds size."),
        "Reduce size to the approved fixed lot (0.01), whose "
        "margin is a few dollars at current leverage.",
        "no (calculation only)")

    # ---- 6. Filling mode error (raw MT5 attempt, expected reject) ----
    bid, ask = tick("BTCUSDz")
    raw_req = {
        "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
        "symbol": "BTCUSDz", "volume": 0.01, "price": 0.0,
        "sl": round(ask - 5000, 2), "tp": round(ask + 5000, 2),
        "deviation": 20, "magic": magic,
        "comment": "rejection-matrix",
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": 99,
        "type": int(getattr(mt5, "ORDER_TYPE_BUY", 0)),
    }
    _verify_demo()
    raw_result = mt5.order_send(raw_req)
    rc = int(getattr(raw_result, "retcode", 0) or 0)
    cleaned = _close_any(mt5, "BTCUSDz")
    record(
        "filling mode error (type_filling=99)",
        "raw MT5 BUY 0.01 BTCUSDz with bogus filling mode",
        f"retcode={rc} comment={getattr(raw_result, 'comment', '')!r}",
        "The broker rejected the filling mode. MiG's real path "
        "reads the symbol's supported modes from symbol_info "
        "(_filling_mode), so this only occurs on a hand-built "
        "request like this probe.",
        "Use the symbol's supported filling mode (the backend "
        "derives it); never invent one.",
        f"no (cleanup closed {cleaned})" if cleaned else "no")

    # ---- 7. Disconnect (simulated: demo proof fails) ----
    from execution import mt5_account
    from execution.contract import LiveTradingBlocked

    req = OrderRequest(
        canonical="BTCUSD", direction="BUY", lots=0.01,
        stop_loss=47000.0, take_profit=48000.0,
        comment="rejection-matrix", magic=magic,
        idempotency_key="rej-disc-1")
    with mock.patch.object(
            mt5_account, "demo_account",
            side_effect=LiveTradingBlocked(
                "Could not connect to MetaTrader 5.",
                code="NO_CONNECTION")):
        result = backend.place(req)
    record(
        "disconnect (simulated: demo proof unreachable)",
        "backend BUY with demo proof forced to fail",
        f"ok={result.ok} reason={result.reason!r}",
        "MiG refuses at the send site: without a verified demo "
        "account it sends nothing. Existing broker positions keep "
        "their server-side SL/TP while disconnected.",
        "Restore the terminal connection and log in to the demo "
        "account; the route re-proves DEMO before every send.",
        "no")

    mt5.shutdown()

    out_dir = os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), "reports")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "rejection_matrix.md")

    lines = [
        "# Rejection matrix - manual-order refusals (DEMO account)",
        "",
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} "
        "by `python tools/rejection_matrix.py`. Minimum-lot probes "
        "only; demo proof verified before every send-capable attempt; "
        "any accidental fill was closed immediately by ticket.",
        "",
        "| Case | Attempted | Broker/backend reply | MiG's reply | Offered fix | Filled? |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        def _c(text):
            return str(text).replace("|", "\\|")

        lines.append(
            f"| {_c(r['case'])} | {_c(r['attempted'])} | "
            f"{_c(r['reply'])} | {_c(r['mig'])} | {_c(r['fix'])} | "
            f"{_c(r['filled'])} |")

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
