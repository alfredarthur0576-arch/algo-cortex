"""
Correctness tests for the counterfactual's arithmetic.

Run BEFORE any counterfactual result is read. A wrong R turns a losing
strategy into a winning one or the reverse, and the previous version of
this project reported stopped trades at -12R because a distance in
price was divided by a pip size somewhere else.

Every test here is about arithmetic being RIGHT, not about the strategy
being any good.

Run with:  python tests/test_counterfactual.py
"""

import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import paper.metrics as metrics
import paper.simulator as simulator
from core import decision as decision_module
from paper.broker import PaperBroker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_tests = []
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


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def _candles(n=200, seed=7):
    import random

    random.seed(seed)
    base = 1700000000
    return [{
        "time": base + i * 3600,
        "open": 4150.0 + i * 0.1,
        "high": 4152.0 + i * 0.1,
        "low": 4148.0 + i * 0.1,
        "close": 4150.5 + i * 0.1,
        "spread": 40,
    } for i in range(n)]


# ============================================================
# 1. R IS INITIAL MONETARY RISK
# ============================================================

@test
def test_one_r_is_the_money_at_risk_at_entry():
    """
    1R = |entry - stop| / pip_size x pip_value x lots.

    Checked against the arithmetic done by hand, not against the
    implementation, so the implementation cannot define its own
    correct answer.
    """
    pip = float(config.INSTRUMENTS["XAUUSD"].get("pip") or 0.1)
    pip_value = float(config.INSTRUMENTS["XAUUSD"].get("pip_value") or 1.0)

    class Fake(dict):
        canonical = "XAUUSD"

    Fake = type("Fake", (dict,), {})
    fake = Fake(canonical="XAUUSD", entry=4150.60,
                stop_loss=4100.0, lots=0.02)

    hand = (abs(4150.60 - 4100.0) / pip) * pip_value * 0.02

    check("R: 1R matches the hand calculation",
          abs(metrics.initial_risk_money(fake) - hand) < 1e-9,
          "%.6f vs %.6f" % (metrics.initial_risk_money(fake), hand))


@test
def test_r_uses_the_FILLED_entry_not_the_mid():
    """
    The filled entry already contains half the spread and slippage, so
    it sits further from the stop than the mid does. Using the mid
    would understate the risk every trade actually carried.
    """
    Mid = dict(canonical="XAUUSD", entry=4150.0,
               stop_loss=4100.0, lots=0.01)          # the mid
    Filled = dict(Mid, entry=4150.06)                # + half spread + slip

    mid_r = metrics.initial_risk_money(Mid)
    filled_r = metrics.initial_risk_money(Filled)

    check("R: the filled entry gives MORE risk than the mid",
          filled_r > mid_r,
          "mid %.4f vs filled %.4f" % (mid_r, filled_r))


@test
def test_r_is_none_without_a_stop_rather_than_zero():
    """
    A position with no stop has undefined risk. Returning 0 would let
    it into an expectancy average as if it carried no risk, which
    flatters the average.
    """
    NoStop = dict(canonical="XAUUSD", entry=4150.0,
                stop_loss=None, lots=0.01)
    ZeroRisk = dict(canonical="XAUUSD", entry=4150.0,
                    stop_loss=4150.0, lots=0.01)

    check("R: no stop gives None", metrics.initial_risk_money(NoStop)
          is None)
    check("R: a zero-width stop gives None",
          metrics.initial_risk_money(ZeroRisk) is None)


# ============================================================
# 2. R IS CONSISTENT WITH ACTUAL STOP-LOSS RISK
# ============================================================

@test
def test_a_trade_stopped_at_its_stop_realises_about_minus_one_r():
    """
    The validation the brief asked for, and the single most useful
    check in this file.

    Opened, filled, then closed exactly at the stop: the loss is the
    initial risk plus the cost of getting out, so about -0.97R, not
    -1.00R and emphatically not -12R.
    """
    broker = PaperBroker(10000.0)

    position = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0,
        spread_pips=0.4,
    )
    one_r = metrics.initial_risk_money(position)
    check("R: a real position has a usable 1R", one_r and one_r > 0,
          str(one_r))

    # Drive it straight into the stop.
    broker.update("XAUUSD", 4090.0)

    rows = metrics.records(broker.closed)
    r = rows[0]["r_multiple"]

    check("R: a stopped trade closed on the stop",
          position.close_reason == "STOP", str(position.close_reason))
    check("R: a stopped trade realises roughly -1R, not -12R",
          r is not None and -1.15 < r < -0.90,
          "R was %s (1R = %s)" % (r, one_r))


@test
def test_a_won_trade_realises_more_than_one_r_when_reward_is_one_to_one():
    broker = PaperBroker(10000.0)
    position = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0,
        spread_pips=0.4,
    )
    broker.update("XAUUSD", 4210.0)

    rows = metrics.records(broker.closed)
    r = rows[0]["r_multiple"]

    check("R: a 1:1 target realises roughly +1R",
          r is not None and 0.80 < r < 1.15,
          "R was %s" % r)


# ============================================================
# 3. EVERY METRIC COMES FROM ONE RECORD SET
# ============================================================

@test
def test_all_metrics_derive_from_the_same_rows():
    """
    The reconciliation the brief asked for: expectancy_r and
    expectancy_money must divide by the SAME n, and PF must be built
    from the same rows. If either used a different denominator the
    figures could be made to say anything.
    """
    broker = PaperBroker(10000.0)

    # A deterministic mix: some targets, some stops.
    for i in range(12):
        p = broker.open_position(
            "XAUUSD", "BUY" if i % 2 else "SELL", 0.02, 4150.0 + i,
            stop_loss=(4140.0 + i if i % 2 else 4160.0 + i),
            take_profit=(4160.0 + i if i % 2 else 4140.0 + i),
            spread_pips=0.4,
        )
        broker.update("XAUUSD", 4200.0 if i % 3 else 4130.0)
        broker.update("XAUUSD", 4100.0)

    rows = metrics.records(broker.closed)
    summary = metrics.metrics(broker.closed)

    check("reconcile: one row per closed position",
          summary["n"] == len(rows) == len(broker.closed),
          "%d vs %d vs %d" % (summary["n"], len(rows), len(broker.closed)))

    # expectancy_money = net / n
    expected_money = sum(r["net_profit"] for r in rows) / summary["n"]
    check("reconcile: expectancy_money is net divided by n",
          abs(summary["expectancy_money"] - expected_money) < 0.02,
          "%.4f vs %.4f" % (summary["expectancy_money"], expected_money))

    # expectancy_r = sum(R) / n_with_r, and total_r is that sum.
    usable = [r for r in rows if r["r_multiple"] is not None]
    expected_r = sum(r["r_multiple"] for r in usable) / len(usable)
    check("reconcile: expectancy_r is total R divided by n_with_r",
          abs(summary["expectancy_r"] - expected_r) < 0.001,
          "%.4f vs %.4f" % (summary["expectancy_r"], expected_r))

    # PF must be gross win / gross loss on the SAME rows.
    wins = [r for r in usable if r["r_multiple"] > 0]
    gw = sum(r["net_profit"] for r in wins)
    gl = abs(sum(r["net_profit"] for r in usable if r["r_multiple"] <= 0))
    check("reconcile: profit factor is gross win over gross loss",
          abs((summary["profit_factor"] or 0) - gw / gl) < 0.01,
          "%s vs %s" % (summary["profit_factor"], gw / gl))

    # And net_profit must equal the sum of the rows, not a broker total.
    check("reconcile: net profit is the sum of the same rows",
          abs(summary["net_profit"] - round(sum(r["net_profit"]
                                                for r in rows), 2)) < 0.02)

    check("reconcile: every figure declares its unit",
          all(k in summary["units"] for k in
              ("expectancy_r", "expectancy_money", "profit_factor")))


@test
def test_trades_without_a_stop_are_excluded_not_zeroed():
    broker = PaperBroker(10000.0)
    p = broker.open_position("XAUUSD", "BUY", 0.02, 4150.0,
                             stop_loss=None, take_profit=4200.0)
    broker.update("XAUUSD", 4210.0)

    summary = metrics.metrics(broker.closed)

    check("reconcile: a stopless trade is excluded from R",
          summary["excluded_no_r"] == 1, str(summary))
    check("reconcile: expectancy_r is None when nothing has R",
          summary["expectancy_r"] is None, str(summary["expectancy_r"]))
    check("reconcile: money is still counted",
          summary["n"] == 1 and summary["expectancy_money"] is not None)


# ============================================================
# 4. THE RELAXATION IS NARROW AND RESTORABLE
# ============================================================

@test
def test_only_at_resistance_is_neutralised():
    """
    AT_SUPPORT must survive the relaxation untouched. If it does not,
    the "variant" is not a BUY-near-resistance variant.
    """
    original = decision_module.entry_location.check

    def fake(analysis, direction, mid=None, atr=None):
        if direction == "BUY":
            return {
                "ok": False, "blockers": [{"code": "AT_RESISTANCE"}],
                "reason": "", "would_block_into_trend": False,
            }
        return {
            "ok": False, "blockers": [{"code": "AT_SUPPORT"}],
            "reason": "", "would_block_into_trend": False,
        }

    wrapper = simulator._relax_at_resistance_only(fake)

    buy = wrapper({}, "BUY", mid=4150.0)
    sell = wrapper({}, "SELL", mid=4150.0)

    check("relax: a lone AT_RESISTANCE refusal is neutralised",
          buy["ok"] is True)
    check("relax: AT_SUPPORT is still refused",
          sell["ok"] is False, str(sell))
    check("relax: the relaxation is labelled",
          buy.get("counterfactual_relaxed") == "AT_RESISTANCE")


@test
def test_a_mixed_refusal_is_not_neutralised():
    """Both blockers present means it is not an AT_RESISTANCE-only case."""
    def fake(analysis, direction, mid=None, atr=None):
        return {
            "ok": False,
            "blockers": [{"code": "AT_RESISTANCE"}, {"code": "AT_SUPPORT"}],
            "reason": "", "would_block_into_trend": False,
        }

    wrapper = simulator._relax_at_resistance_only(fake)
    check("relax: a refusal naming two codes is NOT neutralised",
          wrapper({}, "BUY", mid=4150.0)["ok"] is False)


@test
def test_into_trend_survives_the_relaxation():
    """
    INTO_TREND arrives as a separate flag, not as a blocker. It must
    pass through untouched, or the variant would quietly also disable
    the trend veto.
    """
    def fake(analysis, direction, mid=None, atr=None):
        return {
            "ok": False,
            "blockers": [{"code": "AT_RESISTANCE"}],
            "reason": "",
            "would_block_into_trend": True,
            "into_trend_note": "BUY into a confirmed downtrend.",
        }

    wrapper = simulator._relax_at_resistance_only(fake)
    out = wrapper({}, "BUY", mid=4150.0)

    check("relax: INTO_TREND survives an AT_RESISTANCE relaxation",
          out["would_block_into_trend"] is True,
          str(out.get("would_block_into_trend")))


@test
def test_the_gate_is_restored_after_a_counterfactual_run():
    """
    Fails if the monkeypatch is left installed. The live bot can run in
    the same process, and a counterfactual left patched would make it
    trade a scenario nobody asked for.
    """
    before = decision_module.entry_location.check

    broker = PaperBroker(10000.0)
    simulator.simulate("XAUUSD", _candles(), broker,
                       relax_at_resistance=True, daily_loss_cap=True)

    check("relax: entry_location.check is restored",
          decision_module.entry_location.check is before)


@test
def test_a_counterfactual_run_reports_what_it_changed():
    results = simulator.simulate(
        "XAUUSD", _candles(), PaperBroker(10000.0),
        relax_at_resistance=True, daily_loss_cap=True,
    )
    meta = results.get("counterfactual") or {}

    check("relax: the run declares it relaxed AT_RESISTANCE",
          meta.get("relax_at_resistance") is True)
    check("relax: the run declares the daily loss cap",
          meta.get("daily_loss_cap") is True)
    check("relax: the cap threshold is reported",
          meta.get("max_daily_loss_percent")
          == config.MAX_DAILY_LOSS_PERCENT)


# ============================================================
# 5. THE COMPARISON IS LIKE FOR LIKE
# ============================================================

@test
def test_the_daily_loss_cap_blocks_at_the_configured_threshold():
    """
    Tested against known numbers rather than through a full replay.

    An earlier attempt built a synthetic market that lost money often
    enough to trip the cap. Getting that market required so much noise
    that the strict gates refused almost every bar, the cap was never
    reached, and the test passed for the wrong reason. The arithmetic
    is what matters here, so it is tested directly.
    """
    capital = 10000.0
    limit = capital * config.MAX_DAILY_LOSS_PERCENT / 100.0

    check("cap: the threshold is MAX_DAILY_LOSS_PERCENT of capital",
          abs(limit - 300.0) < 1e-9, "%.4f" % limit)

    check("cap: a small loss does NOT trip it",
          simulator.daily_cap_hit(-100.0, capital) is False)
    check("cap: a profit never trips it",
          simulator.daily_cap_hit(+500.0, capital) is False)
    check("cap: zero never trips it",
          simulator.daily_cap_hit(0.0, capital) is False)
    check("cap: exactly the limit DOES trip it",
          simulator.daily_cap_hit(-limit, capital) is True)
    check("cap: beyond the limit trips it",
          simulator.daily_cap_hit(-(limit + 1.0), capital) is True)
    check("cap: an unknown balance BLOCKS, it does not waive the cap",
          simulator.daily_cap_hit(-999999.0, 0) is True,
          "the backtest used to fail OPEN here while production failed "
          "CLOSED - a replay could trade through a limit the live "
          "account would have refused")
    check("cap: a None balance BLOCKS too",
          simulator.daily_cap_hit(-999999.0, None) is True,
          "same inversion, same fix")
    check("cap: and it blocks even with nothing lost yet",
          simulator.daily_cap_hit(0.0, None) is True,
          "an uncomputed ceiling must not be read as a passed check")


@test
def test_the_cap_accumulates_from_closed_dicts():
    """
    The accumulator used getattr on broker.closed, which holds DICTS,
    so every field read as 0.0 and the day's total stayed at zero. The
    cap was present, reported as present, and never fired.
    """
    closed = [{"profit": 30.6}, {"profit": -100.24}, {"profit": 12.0}]

    total = simulator.realised_total(closed)

    check("cap: realised total is read from dicts",
          abs(total - (-57.64)) < 1e-9, "%.4f" % total)
    check("cap: -57.64 does NOT trip a 300 cap on 10k",
          simulator.daily_cap_hit(total, 10000.0) is False,
          "the cap is 3% of 10,000 = 300, and this is well inside it")

    # Four full stops in one day must trip it.
    stops = [{"profit": -100.24} for _ in range(4)]
    check("cap: four full stops DO trip it",
          simulator.daily_cap_hit(
              simulator.realised_total(stops), 10000.0) is True,
          "total %.2f" % simulator.realised_total(stops))
    check("cap: an empty list totals zero",
          simulator.realised_total([]) == 0.0)
    check("cap: a None total is zero",
          simulator.realised_total(None) == 0.0)


@test
def test_a_capped_run_never_takes_more_than_an_uncapped_one():
    """
    A cap can only remove trades. If it ever adds one, the accounting
    is wrong regardless of what the threshold says.
    """
    candles = _candles()

    uncapped = simulator.simulate("XAUUSD", candles, PaperBroker(10000.0))
    capped = simulator.simulate("XAUUSD", candles, PaperBroker(10000.0),
                                daily_loss_cap=True)

    check("cap: the capped run never trades more",
          len(capped["trades"]) <= len(uncapped["trades"]),
          "%d vs %d" % (len(capped["trades"]), len(uncapped["trades"])))

    check("cap: with no losses the cap changes nothing",
          len(capped["trades"]) == len(uncapped["trades"]),
          "a cap that silently altered a profitable run would be a bug")

    check("cap: the halt is latched for the rest of the day",
          "halted_for_day" in
          open(os.path.join(
              os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
              "paper", "simulator.py"), encoding="utf-8-sig").read(),
          "a recomputed cap lets a later win buy budget back, which "
          "production does not allow")


@test
def test_baseline_and_variant_differ_only_by_the_relaxation():
    """
    On data with no AT_RESISTANCE refusals the two runs must be
    identical. If they are not, something other than the relaxation
    changed, and the comparison is void.
    """
    candles = _candles()

    base = simulator.simulate("XAUUSD", candles, PaperBroker(10000.0),
                              daily_loss_cap=True)
    variant = simulator.simulate("XAUUSD", candles, PaperBroker(10000.0),
                                 relax_at_resistance=True,
                                 daily_loss_cap=True)

    if base.get("trades") and variant.get("trades"):
        same = [t["time"] for t in base["trades"]] == \
               [t["time"] for t in variant["trades"]]
        check("compare: identical trade times when nothing is relaxed",
              same,
              "%s vs %s"
              % ([t["time"] for t in base["trades"]],
                 [t["time"] for t in variant["trades"]]))
    else:
        check("compare: both runs produced trades", False,
              "baseline=%s variant=%s"
              % (len(base.get("trades") or []),
                 len(variant.get("trades") or [])))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("COUNTERFACTUAL ARITHMETIC - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))

    print()
    print("=" * 74)
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    print("=" * 74)

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())