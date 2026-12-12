"""
C9 basket profit-exit backtest (preregistered in docs/TRIAL_LOG.md).

Concurrent ema_cross entries (the basket rule needs concurrency to
exist at all), compared arm-for-arm:
  - comparator: plain 1.5x/3.0x ATR stop/target exits;
  - C9: stop unchanged, profit target replaced by the exit
    manager's basket/single rules evaluated at each bar close on
    net-of-costs profit (spread crossed both sides + measured
    commission + price-terms stress).

Honest reporting: win rate, average win/loss, PF, max drawdown,
largest single loss, and the share of basket episodes that end
by stop-out rather than the profit rule. Serial one-at-a-time
ema_cross numbers are in TRIAL_LOG from the earlier runs.

Usage: python tools/c9_backtest.py
"""

import argparse
import bisect
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from data import history as hist
from execution.exit_manager import ExitManager
from indicators import atr
from tools.ema_walkforward import (
    _contract, _point, generate_signals, scenarios_for,
)

SLIPPAGE_FRACTION = 0.10


def _spread_price(bar, canonical):
    point = _point(canonical)
    value = float(bar.get("spread") or 0) * point
    if canonical == "BTCUSD":
        value = max(value, float(
            getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0) or 0.0))
    return value


def simulate_concurrent(bars, signals, atr_series, canonical,
                        stress_price, use_exit_rule):
    contract = _contract(canonical)
    lot = 0.01
    commission = float(
        (getattr(config, "COMMISSION_PER_LOT_USD", {}) or {})
        .get(canonical, 0.0)) * lot

    signal_at = {}
    for sig_idx, direction in signals:
        signal_at.setdefault(sig_idx + 1, []).append((sig_idx, direction))

    open_positions = []   # dicts with entry state
    closed = []
    manager = ExitManager()
    ticket_seq = 0
    episodes = []         # {symbols, stopped: bool, profit_closed: bool}
    current_episode = None

    def _close_position(pos, exit_price, exit_idx, how):
        spread_exit = _spread_price(bars[exit_idx], canonical)
        sign = 1.0 if pos["direction"] == "BUY" else -1.0
        gross = (exit_price - pos["entry"]) * sign * contract * lot
        cost = (1.0 + SLIPPAGE_FRACTION) * (
            pos["entry_spread"] + spread_exit) * contract * lot \
            + commission + stress_price * contract * lot
        pos["exit"] = exit_price
        pos["exit_idx"] = exit_idx
        pos["how"] = how
        pos["pnl"] = gross - cost
        pos["gross"] = gross
        pos["risk_usd"] = abs(pos["entry"] - pos["stop"]) * contract * lot
        pos["r"] = pos["pnl"] / pos["risk_usd"] if pos["risk_usd"] else 0.0
        closed.append(pos)

    for j, bar in enumerate(bars):
        # Entries scheduled for this bar's open.
        for sig_idx, direction in signal_at.get(j, []):
            atr_value = atr_series[sig_idx]
            if not atr_value or float(atr_value) <= 0:
                continue
            atr_value = float(atr_value)
            entry = float(bar["open"])
            ticket_seq += 1
            if direction == "BUY":
                stop = entry - 1.5 * atr_value
                target = entry + 3.0 * atr_value
            else:
                stop = entry + 1.5 * atr_value
                target = entry - 3.0 * atr_value
            open_positions.append({
                "ticket": ticket_seq, "direction": direction,
                "entry": entry, "stop": stop, "target": target,
                "entry_idx": j, "entry_spread": _spread_price(bar, canonical),
                "atr0": atr_value,
            })
            if current_episode is None:
                current_episode = {"positions": 0, "stopped": False,
                                   "profit_closed": False}
            current_episode["positions"] += 1

        if not open_positions:
            continue

        # Intrabar stop/target (stop first - pessimistic).
        survivors = []
        for pos in open_positions:
            hi, lo, op = float(bar["high"]), float(bar["low"]), float(bar["open"])
            exit_price = None
            how = None
            if pos["direction"] == "BUY":
                if op <= pos["stop"]:
                    exit_price, how = op, "stop"
                elif lo <= pos["stop"]:
                    exit_price, how = pos["stop"], "stop"
                elif not use_exit_rule and hi >= pos["target"]:
                    exit_price, how = pos["target"], "target"
            else:
                if op >= pos["stop"]:
                    exit_price, how = op, "stop"
                elif hi >= pos["stop"]:
                    exit_price, how = pos["stop"], "stop"
                elif not use_exit_rule and lo <= pos["target"]:
                    exit_price, how = pos["target"], "target"

            if exit_price is None:
                survivors.append(pos)
            else:
                if how == "stop" and current_episode is not None:
                    current_episode["stopped"] = True
                _close_position(pos, exit_price, j, how)

        open_positions = survivors

        # C9 profit rules evaluated at the close.
        if use_exit_rule and open_positions:
            synthetic = []
            for pos in open_positions:
                sign = 1.0 if pos["direction"] == "BUY" else -1.0
                close_px = float(bar["close"])
                gross = (close_px - pos["entry"]) * sign * contract * lot
                # Feed the manager net-of-everything-except-commission:
                # manager subtracts commission itself from profit.
                spread_cost = (1.0 + SLIPPAGE_FRACTION) * (
                    pos["entry_spread"]
                    + _spread_price(bar, canonical)) * contract * lot \
                    + stress_price * contract * lot
                synthetic.append({
                    "ticket": pos["ticket"], "canonical": canonical,
                    "volume": lot, "profit": gross - spread_cost,
                    "_pos": pos,
                })

            by_ticket = {p["ticket"]: p for p in synthetic}
            closing = {}

            def _close_fn(ticket, reason, _bar=bar, _j=j):
                pos = by_ticket[ticket]["_pos"]
                spread_exit = _spread_price(_bar, canonical)
                if pos["direction"] == "BUY":
                    fill = float(_bar["close"]) - spread_exit / 2.0
                else:
                    fill = float(_bar["close"]) + spread_exit / 2.0
                closing[ticket] = (fill, _j, reason)
                return {"ok": True}

            actions = manager.evaluate(synthetic, _close_fn)
            if actions:
                for action in actions:
                    _pos = by_ticket[action["ticket"]]["_pos"]
                    fill, _j, _reason = closing[action["ticket"]]
                    _close_position(_pos, fill, _j, "profit-rule")
                if current_episode is not None:
                    current_episode["profit_closed"] = True
                closed_tickets = {a["ticket"] for a in actions}
                open_positions = [
                    p for p in open_positions
                    if p["ticket"] not in closed_tickets]

        if current_episode is not None and not open_positions:
            episodes.append(current_episode)
            current_episode = None

    if current_episode is not None:
        episodes.append(current_episode)

    return closed, episodes


def _metrics(trades, episodes):
    if not trades:
        return {"trades": 0}
    equity = 10000.0
    peak = equity
    max_dd = 0.0
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    curve = []
    for t in sorted(trades, key=lambda x: x["exit_idx"]):
        equity += t["pnl"]
        curve.append(equity)
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)
    gp = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    basket_eps = [e for e in episodes if e["positions"] >= 3]
    return {
        "trades": len(trades),
        "net_pct": round((equity / 10000.0 - 1.0) * 100.0, 2),
        "max_dd_pct": round(max_dd, 2),
        "profit_factor": round(gp / gl, 3) if gl > 0 else None,
        "win_rate": round(len(wins) / len(trades), 3),
        "avg_win_usd": round(gp / len(wins), 2) if wins else None,
        "avg_loss_usd": round(
            -(-gl) / len(losses), 2) if losses else None,
        "largest_loss_usd": round(min(t["pnl"] for t in trades), 2),
        "avg_r": round(
            sum(t["r"] for t in trades) / len(trades), 3),
        "basket_episodes": len(basket_eps),
        "basket_stop_share": (
            round(sum(1 for e in basket_eps if e["stopped"])
                  / len(basket_eps), 3) if basket_eps else None),
    }


def run_dataset(canonical, bars, h1, label):
    signals = generate_signals(bars, h1, 20, 50)
    atr_series = atr(bars, 14)
    middle = scenarios_for(canonical, bars)[2]
    scenarios = [("base", 1.0, 0.0), middle]

    result = {"dataset": label, "symbol": canonical, "bars": len(bars),
              "signals": len(signals), "scenarios": {}}
    for suffix, _mult, stress in scenarios:
        for arm, use_rule in (("plain-ATR-exit", False),
                              ("C9-profit-exit", True)):
            trades, episodes = simulate_concurrent(
                bars, signals, atr_series, canonical, stress, use_rule)
            result["scenarios"][f"{arm}@{suffix}"] = _metrics(
                trades, episodes)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="C9 basket profit-exit backtest.")
    parser.parse_args(argv)

    datasets = [
        ("XAUUSD", hist.read_rows("XAUUSD", "M15"),
         hist.read_rows("XAUUSD", "H1"), "XAUUSD-broker-M15"),
        ("BTCUSD",
         hist.read_rows("BTCUSD", "M15",
                        root=str(hist.ROOT).replace(
                            "history", "history_binance")),
         hist.read_rows("BTCUSD", "H1",
                        root=str(hist.ROOT).replace(
                            "history", "history_binance")),
         "BTCUSD-binance-M15"),
    ]

    results = []
    for canonical, bars, h1, label in datasets:
        result = run_dataset(canonical, bars, h1, label)
        results.append(result)
        print(f"{label} bars={result['bars']} signals={result['signals']}")
        for name, m in result["scenarios"].items():
            print(f"  {name}: {m}")

    out = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "reports", "c9_backtest.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1, default=str)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
