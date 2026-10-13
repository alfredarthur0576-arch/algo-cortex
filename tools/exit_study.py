"""
EXIT RULE COMPARISON - identical entries, six exits
====================================================

Answers one question: which exit rule, if any, has positive expectancy
on gold M15 at realistic cost?

Why this exists
---------------

risk/basket.py closes a basket at PROFIT_TAKE_MIN_R (0.5R, pulled as
low as 0.21R by the near-level and momentum adjustments) while entry
builds the position for MIN_REWARD_RISK (1.5R).

Every backtest figure on record was produced WITHOUT that exit.
walkforward.py drives a PaperBroker bar by bar, and paper/simulator
only closes a position on its stop or its 1.5R target. Nothing in the
backtest path calls risk/basket.py at all.

So the backtests measured a strategy the bot does not run.

Method
------

    1. Build the entry set ONCE from the production signal path
       (paper.simulator.build_signal + _plan, untouched).
    2. Replay that identical set through each exit rule - same
       entries, same stops, same sizes, same costs. Only the exit
       differs.
    3. Report trades, expectancy in R, profit factor, max drawdown,
       win rate, MFE/MAE, and cost sensitivity at 1x / 1.5x / 2x.

Out-of-sample
-------------

The final 25% of history is held out and never consulted while
choosing. It is scored once, at the end, for every rule, and printed
in its own column. A rule that wins in-sample and collapses
out-of-sample has not been found; it has been measured.

This is a self-contained simulation rather than a PaperBroker driver.
It is written out in full so the cost arithmetic and the exit rules
can be read and checked directly. The cost model is validated against
PaperBroker.spread_price in verify_cost_model() before anything is
reported, so "identical costs" is a tested claim and not an
assertion.

Nothing here writes config, places an order, or changes any setting
the bot runs on.

    python tools/exit_study.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

import config

from paper import simulator
from providers import resolver
from paper.broker import PaperBroker


# ============================================================
# COSTS
# ============================================================

def costs(canonical, multiplier=1.0):
    """
    Round-trip cost in price units, per unit of size.

    Mirrors what the paper broker charges: half the spread on the way
    in and half on the way out, plus slippage each side. Charged, not
    subtracted as an estimate - the fill prices are moved.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}

    pip = float(spec.get("pip") or 0.0001)
    spread = float(spec.get("spread_pips") or 0.0) * multiplier
    slippage = float(config.PAPER_SLIPPAGE_PIPS or 0.0)

    half_spread = spread * pip / 2.0
    slip = slippage * pip

    return {
        "half_spread": half_spread,
        "slippage": slip,
        "per_side": half_spread + slip,
        "round_trip": 2 * (half_spread + slip),
        "spread_pips": spread,
        "slippage_pips": slippage,
    }


def verify_cost_model(canonical):
    """
    Prove the harness charges what the paper broker charges.

    Without this, "identical costs" is a claim. With it, a mismatch
    is caught before any comparison is believed.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}
    pip = float(spec.get("pip") or 0.0001)
    slippage = float(config.PAPER_SLIPPAGE_PIPS or 0.0)

    broker_half = PaperBroker.spread_price(canonical)
    broker_slip = PaperBroker.slippage_price(canonical)

    mine = costs(canonical, 1.0)

    return {
        "broker_half_spread": broker_half,
        "harness_half_spread": mine["half_spread"],
        "half_spread_match": abs(
            broker_half - mine["half_spread"]) < 1e-12,
        "broker_slippage": broker_slip,
        "harness_slippage": mine["slippage"],
        "slippage_match": abs(broker_slip - mine["slippage"]) < 1e-12,
    }


# ============================================================
# THE ENTRY SET
# ============================================================

def build_entries(candles, canonical):
    """
    Production entry path, run once.

    simulator.build_signal and simulator._plan are used unmodified,
    so the entries are exactly what the backtest would have taken.
    """
    entries = []

    for i in range(50, len(candles)):
        series = candles[:i + 1]
        current = candles[i]

        signal = simulator.build_signal(series, canonical)

        if not signal:
            continue

        plan = simulator._plan(canonical, signal, current, 1.0)

        if not plan or plan["lots"] <= 0:
            continue

        entries.append({
            "i": i,
            "time": current["time"],
            "direction": plan["direction"],
            "ref": current["close"],
            "stop_ref": plan["stop_loss"],
            "take_ref": plan["take_profit"],
            "lots": plan["lots"],
            "risk_price": abs(
                plan["stop_loss"] - current["close"]),
            "atr": signal.get("atr") or 0.0,
            "level": (
                signal.get("support") if plan["direction"] == "BUY"
                else signal.get("resistance")
            ),
            "score": signal["score"],
        })

    return entries


# ============================================================
# EXIT RULES
# ============================================================
#
# Each takes a mutable trade dict and returns True to close.
# Written to be read side by side.

def make_fixed(target_r):
    def rule(t, bar):
        return t["r"] >= target_r

    rule.name = f"fixed {target_r:.1f}R"
    rule.production = False

    return rule


def make_breakeven(activate=0.5, buffer=0.25, target=1.5):
    """
    Stop moves to entry once the trade proves itself, then runs.

    buffer keeps ordinary noise around the trigger from scratching
    the breakeven immediately.
    """
    def rule(t, bar):
        if not t["be_armed"] and t["r"] >= activate + buffer:
            t["be_armed"] = True
            t["be_price"] = t["entry_price"]

        if t["be_armed"]:
            # Ratchet the stop in our favour only.
            if t["direction"] == "BUY":
                if t["be_price"] > t["stop"]:
                    t["stop"] = t["be_price"]
            else:
                if t["be_price"] < t["stop"]:
                    t["stop"] = t["be_price"]

        return t["r"] >= target

    rule.name = f"breakeven>={activate + buffer:.2f}R, target {target:.1f}R"
    rule.production = False

    return rule


def make_trailing(activate=0.5, atr_mult=1.0, target=None):
    """
    After activate R, trail by atr_mult ATR behind the best price.

    Expressed in the instrument's own volatility so it carries across
    sessions, which a pip-denominated trail would not.
    """
    def rule(t, bar):
        atr = t["atr"]

        if not t["trailing"] and t["r"] >= activate:
            t["trailing"] = True
            t["best"] = t["favourable_price"]

        if t["trailing"] and atr > 0:
            if t["direction"] == "BUY":
                t["best"] = max(t["best"], t["favourable_price"])
                t["stop"] = max(t["stop"], t["best"] - atr_mult * atr)
            else:
                t["best"] = min(t["best"], t["favourable_price"])
                t["stop"] = min(t["stop"], t["best"] + atr_mult * atr)

        return target is not None and t["r"] >= target

    rule.name = f"trail {atr_mult:.1f}ATR after {activate:.1f}R"
    rule.production = False

    return rule


def make_production_basket(use_levels=True, use_momentum=True):
    """
    risk/basket.py's adaptive rule, reimplemented bar by bar.

    Same base target, same multipliers, same order, same floor. The
    one adaptation is the near-level pull-in: the live version asks
    entry_location.nearest_level() against a fresh analysis, and a
    walk-forward has no analysis to ask. The level the entry plan
    already used is used instead, and that substitution is stated here
    because it makes this a close reproduction, not an identical one.
    """
    base = config.PROFIT_TAKE_MIN_R

    def rule(t, bar):
        threshold = base

        if use_levels and t.get("level") and t["atr"] > 0:
            distance = abs(t["level"] - t["favourable_price"])

            if distance / t["atr"] <= config.PROFIT_TAKE_NEAR_LEVEL_ATR:
                threshold *= config.PROFIT_TAKE_LEVEL_PULLBACK

        if use_momentum and t["atr"] > 0:
            consumed = abs(t["unrealised_price"]) / t["atr"]

            if consumed >= config.PROFIT_TAKE_MOMENTUM_ATR:
                threshold *= config.PROFIT_TAKE_MOMENTUM_PULLBACK

        return t["r"] >= threshold

    rule.name = f"PRODUCTION basket-adaptive (base {base}R)"
    rule.production = True

    return rule


# ============================================================
# THE REPLAY
# ============================================================

def replay(entries, candles, rule, canonical, multiplier=1.0,
           spec=None):
    """
    Walk the bars once, applying one exit rule to the fixed entries.

    Intrabar order is pessimistic: the stop is checked before the
    rule, so a bar that touched both is charged as a loss. This is the
    same assumption engine.py documents ("stop before target").
    """
    cost = costs(canonical, multiplier)
    per_side = cost["per_side"]

    if spec is None:
        spec = config.INSTRUMENTS.get(canonical) or {}

    pip_value = float(spec.get("pip_value") or 0.0)

    closed = []
    open_trade = None

    remaining = list(entries)

    for i, bar in enumerate(candles):
        # ---- manage the open trade ---------------------------
        if open_trade is not None:
            t = open_trade

            long_t = t["direction"] == "BUY"
            hi, lo = bar["high"], bar["low"]

            t["favourable_price"] = hi if long_t else lo
            t["adverse_price"] = lo if long_t else hi

            # MFE / MAE in R, tracked from the extremes of this bar.
            t["mfe"] = max(t["mfe"], _r_at(t, t["favourable_price"]))
            t["mae"] = min(t["mae"], _r_at(t, t["adverse_price"]))

            stopped = (
                lo <= t["stop"] if long_t else hi >= t["stop"]
            )

            if stopped:
                t["exit_price"] = t["stop"]
                t["reason"] = "STOP"
                closed.append(_settle(t, per_side, pip_value))
                open_trade = None

            else:
                t["unrealised_price"] = (
                    (bar["close"] - t["entry_price"]) if long_t
                    else (t["entry_price"] - bar["close"])
                )
                t["r"] = _r_at(t, bar["close"])

                if rule(t, bar):
                    t["exit_price"] = bar["close"]
                    t["reason"] = rule.name
                    closed.append(_settle(t, per_side, pip_value))
                    open_trade = None

        # ---- open the entry that belongs to this bar ---------
        while remaining and remaining[0]["i"] == i:
            e = remaining.pop(0)

            if open_trade is not None:
                continue

            long_t = e["direction"] == "BUY"

            # Fill at the reference price, paying half the spread and
            # slippage to get there.
            fill = (
                e["ref"] + per_side if long_t else e["ref"] - per_side
            )

            open_trade = {
                "i": i,
                "direction": e["direction"],
                "lots": e["lots"],
                "entry_price": fill,
                "risk_price": e["risk_price"],
                "stop": (
                    e["stop_ref"] - per_side if long_t
                    else e["stop_ref"] + per_side
                ),
                "take": e["take_ref"],
                "atr": e["atr"],
                "level": e.get("level"),
                "score": e["score"],
                "r": 0.0,
                "mfe": 0.0,
                "mae": 0.0,
                "best": fill,
                "be_armed": False,
                "be_price": None,
                "trailing": False,
                "unrealised_price": 0.0,
                "favourable_price": fill,
                "adverse_price": fill,
                "exit_price": None,
                "reason": None,
            }

            open_trade["r"] = _r_at(open_trade, fill)

    if open_trade is not None:
        last = candles[-1]
        open_trade["exit_price"] = last["close"]
        open_trade["reason"] = "CENSORED"

        closed.append(
            _settle(open_trade, per_side, pip_value, censored=True)
        )

    return closed


def _r_at(t, price):
    """Profit in R at `price`, per unit of size."""
    if t["risk_price"] <= 0:
        return 0.0

    long_t = t["direction"] == "BUY"

    move = (price - t["entry_price"]) if long_t else (
        t["entry_price"] - price)

    return move / t["risk_price"]


def _settle(t, per_side, pip_value, censored=False):
    """
    Finalise a trade, paying the exit side of the spread.

    A censored trade (still open at the end of the data) is flagged and
    excluded from the headline figures rather than being quietly
    counted as a result the strategy earned.
    """
    long_t = t["direction"] == "BUY"

    # Paying the exit: a sell closes at the bid, a buy at the ask.
    exit_fill = (
        t["exit_price"] - per_side if long_t
        else t["exit_price"] + per_side
    )

    move = (exit_fill - t["entry_price"]) if long_t else (
        t["entry_price"] - exit_fill)

    r = (move / t["risk_price"]) if t["risk_price"] > 0 else 0.0

    pip_size = t["risk_price"] / max(t["lots"], 1e-9)

    return {
        "i": t["i"],
        "direction": t["direction"],
        "r": r,
        "profit": move * pip_value * t["lots"],
        "mfe": t["mfe"],
        "mae": t["mae"],
        "reason": t["reason"],
        "censored": censored,
        "score": t["score"],
    }


# ============================================================
# REPORTING
# ============================================================

def stats(trades, starting_equity=10000.0):
    live = [t for t in trades if not t["censored"]]

    if not live:
        return {
            "trades": 0, "censored": len(trades) - len(live),
            "win_rate": None, "expectancy_r": None,
            "profit_factor": None, "total_r": 0.0,
            "max_drawdown": 0.0, "avg_mfe": None, "avg_mae": None,
        }

    rs = [t["r"] for t in live]

    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]

    gross_win = sum(wins)
    gross_loss = abs(sum(losses))

    # Drawdown on the cumulative R curve, which is unit-free and does
    # not depend on position sizing the strategy may not have used.
    equity = 0.0
    peak = 0.0
    drawdown = 0.0

    for r in rs:
        equity += r

        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)

    return {
        "trades": len(live),
        "censored": len(trades) - len(live),
        "win_rate": round(100.0 * len(wins) / len(live), 1),
        "expectancy_r": round(sum(rs) / len(rs), 4),
        "profit_factor": (
            round(gross_win / gross_loss, 3) if gross_loss > 0 else None
        ),
        "total_r": round(sum(rs), 3),
        "max_drawdown": round(drawdown, 3),
        "avg_mfe": round(
            sum(t["mfe"] for t in live) / len(live), 3),
        "avg_mae": round(
            sum(t["mae"] for t in live) / len(live), 3),
        "reached_1R": sum(1 for t in live if t["r"] >= 1.0),
        "reached_target_1_5R": sum(1 for t in live if t["r"] >= 1.5),
        "reached_half_R": sum(1 for t in live if t["r"] >= 0.5),
    }


def split(entries, candles, oos_fraction=0.25):
    """
    In-sample / out-of-sample by TIME, not by trade count.

    The split is on bar index so the two windows do not interleave, and
    the held-out window is never scored until every rule has been run.
    """
    cut = int(len(candles) * (1.0 - oos_fraction))

    in_sample = [e for e in entries if e["i"] < cut]
    out_sample = [e for e in entries if e["i"] >= cut]

    return in_sample, out_sample, cut


def main():
    canonical = "XAUUSD"
    timeframe = "M15"

    print()
    print("=" * 78)
    print("  EXIT RULE COMPARISON - gold M15, identical entries")
    print("=" * 78)

    # ---- cost model validation ------------------------------
    check = verify_cost_model(canonical)

    print()
    print("  COST MODEL VALIDATION (harness vs PaperBroker)")
    print(f"    half spread  : broker={check['broker_half_spread']:.8f} "
          f"harness={check['harness_half_spread']:.8f} "
          f"{'MATCH' if check['half_spread_match'] else 'MISMATCH'}")
    print(f"    slippage     : broker={check['broker_slippage']:.8f} "
          f"harness={check['harness_slippage']:.8f} "
          f"{'MATCH' if check['slippage_match'] else 'MISMATCH'}")

    if not (check["half_spread_match"] and check["slippage_match"]):
        print("    Refusing to report on a cost model that disagrees "
              "with the broker.")
        return 1

    # ---- data -----------------------------------------------
    candles = resolver.candles(canonical, timeframe, count=1500)

    if not candles or len(candles) < 200:
        print("  Not enough history.")
        return 1

    spec = config.INSTRUMENTS[canonical]

    print()
    print("  DATA")
    print(f"    bars          : {len(candles)}")
    print(f"    from          : "
          f"{datetime_from(candles[0]['time'])} UTC")
    print(f"    to            : "
          f"{datetime_from(candles[-1]['time'])} UTC")
    print(f"    configured spread : {spec['spread_pips']} pips")
    print(f"    slippage          : {config.PAPER_SLIPPAGE_PIPS} pips/side")

    # ---- entries --------------------------------------------
    entries = build_entries(candles, canonical)

    is_entries, oos_entries, cut = split(entries, candles)

    print()
    print("  ENTRY SET (built once from the production signal path)")
    print(f"    total signals : {len(entries)}")
    print(f"    in-sample     : {len(is_entries)}  "
          f"(bars < {cut})")
    print(f"    out-of-sample : {len(oos_entries)}  HELD OUT")

    if len(entries) < 30:
        print()
        print("  *** SAMPLE TOO SMALL ***")
        print(f"    {len(entries)} entries cannot separate exit rules.")
        print("    Any ranking below would be noise. Not ranking it.")

    # A held-out window that yields no trades is either a genuine
    # absence of signal or a bug in how the window was sliced. Both
    # look identical on the page, and only one of them is a finding,
    # so it is called out rather than printed as a row of n/a.
    print()
    print(f"  out-of-sample bars    : {len(candles) - cut}")
    print(f"  out-of-sample entries : {len(oos_entries)}")

    if oos_entries and (len(candles) - cut) < 50:
        print()
        print("  *** OUT-OF-SAMPLE WINDOW IS TOO SHORT TO SCORE ***")
        print("    Fewer than 50 held-out bars. Reporting zero trades here")
        print("    would be indistinguishable from a slicing bug, and a")
        print("    window that small cannot validate anything anyway.")

    # ---- the rules ------------------------------------------
    rules = [
        make_production_basket(),
        make_fixed(0.5),
        make_fixed(0.8),
        make_fixed(1.0),
        make_fixed(1.5),
        make_breakeven(),
        make_trailing(),
    ]

    print()
    print("=" * 78)
    print("  IN-SAMPLE  (used to compare; nothing selected from this alone)")
    print("=" * 78)
    print(f"  {'rule':<44} {'n':>4} {'expR':>8} {'PF':>7} "
          f"{'win%':>6} {'maxDD':>7} {'MFE':>7} {'MAE':>7}")

    in_sample_results = {}

    for rule in rules:
        trades = replay(is_entries, candles[:cut], rule, canonical, 1.0, spec)
        s = stats(trades)
        in_sample_results[rule.name] = s

        pf = "n/a" if s["profit_factor"] is None else f"{s['profit_factor']:.2f}"
        exp = "n/a" if s["expectancy_r"] is None else f"{s['expectancy_r']:+.3f}"
        wr = "n/a" if s["win_rate"] is None else f"{s['win_rate']:.1f}"
        mfe = "n/a" if s["avg_mfe"] is None else f"{s['avg_mfe']:+.2f}"
        mae = "n/a" if s["avg_mae"] is None else f"{s['avg_mae']:+.2f}"

        print(f"  {rule.name:<44} {s['trades']:>4} {exp:>8} {pf:>7} "
              f"{wr:>6} {s['max_drawdown']:>7.2f} {mfe:>7} {mae:>7}")

    print()
    print("  COST SENSITIVITY - in-sample, spread at 1x / 1.5x / 2x")
    print(f"  {'rule':<44} {'1.0x':>9} {'1.5x':>9} {'2.0x':>9}")

    for rule in rules:
        row = []

        for mult in (1.0, 1.5, 2.0):
            trades = replay(
                is_entries, candles[:cut], rule, canonical, mult, spec)
            s = stats(trades)
            row.append(
                "n/a" if s["expectancy_r"] is None
                else f"{s['expectancy_r']:+.3f}")

        print(f"  {rule.name:<44} {row[0]:>9} {row[1]:>9} {row[2]:>9}")

    # ---- out of sample, scored ONCE -------------------------
    print()
    print("=" * 78)
    print("  OUT-OF-SAMPLE  (held out; scored once, after the above)")
    print("=" * 78)
    print(f"  {'rule':<44} {'n':>4} {'expR':>8} {'PF':>7} "
          f"{'win%':>6} {'maxDD':>7}")

    oos_results = {}

    # The held-out window is a SLICE of the candle list, so its bars
    # start again at index 0 while the entries still carry their
    # original indices. Replay matches an entry to a bar by exact
    # index equality, so the entries have to be rebased or every
    # one of them silently never matches a bar - which is what
    # produced a reported out-of-sample trade count of zero while the
    # same entries had produced 22 in-sample.
    oos_candles = candles[cut:]
    oos_rebased = [
        {**e, "i": e["i"] - cut} for e in oos_entries
    ]

    for rule in rules:
        trades = replay(
            oos_rebased, oos_candles, rule, canonical, 1.0, spec)
        s = stats(trades)
        oos_results[rule.name] = s

        pf = "n/a" if s["profit_factor"] is None else f"{s['profit_factor']:.2f}"
        exp = "n/a" if s["expectancy_r"] is None else f"{s['expectancy_r']:+.3f}"
        wr = "n/a" if s["win_rate"] is None else f"{s['win_rate']:.1f}"

        print(f"  {rule.name:<44} {s['trades']:>4} {exp:>8} {pf:>7} "
              f"{wr:>6} {s['max_drawdown']:>7.2f}")

    # ---- MFE / MAE: where the money actually goes -------------
    print()
    print("=" * 78)
    print("  MFE vs REALISED - the give-back, by exit rule (in-sample)")
    print("=" * 78)

    for rule in rules:
        trades = [t for t in replay(
            is_entries, candles[:cut], rule, canonical, 1.0, spec)
            if not t["censored"]]

        if not trades:
            continue

        gave = sum(
            1 for t in trades if t["mfe"] >= 0.5 and t["r"] < t["mfe"] * 0.5
        )

        print(f"  {rule.name:<44} "
              f"reached>=0.5R:{sum(1 for t in trades if t['r'] >= 0.5):>3}  "
              f"reached>=1R:{sum(1 for t in trades if t['r'] >= 1.0):>3}  "
              f"gave back half:{gave:>3}")

    # ---- save ------------------------------------------------
    report = {
        "generated": datetime_from_now(),
        "canonical": canonical,
        "timeframe": timeframe,
        "bars": len(candles),
        "cut_index": cut,
        "entries": {
            "total": len(entries),
            "in_sample": len(is_entries),
            "out_of_sample": len(oos_entries),
        },
        "cost_model_verified": check,
        "costs_1x": costs(canonical, 1.0),
        "costs_2x": costs(canonical, 2.0),
        "in_sample": in_sample_results,
        "out_of_sample": oos_results,
    }

    out = ROOT / "reports" / "exit_study.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print()
    print(f"  written: {out}")
    print()
    print("  No exit rule has been selected or deployed. This is evidence.")
    print("=" * 78)


def datetime_from(epoch):
    import datetime

    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def datetime_from_now():
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).isoformat()


if __name__ == "__main__":
    main()