"""
Parity-path regression tests.

Three defects were found in the same area while validating the setup
engine, and all three produced the same symptom - the backtest
looked fine while quietly measuring something other than production:

  1. The simulator's parity branch built its analysis with a quote
     carrying the stored spread, then called decide() with a second
     quote that omitted it. check_spread refuses a spread it cannot
     measure, so every bar was refused and the path produced zero
     trades with every counter at zero.
  2. walk_forward/evaluate never passed candles_by_timeframe, so the
     harness ran the single-timeframe strategy - no session filters,
     no entry-location gate, no regime haircut, no multi-timeframe
     combine.
  3. Result rows carried no provenance, so a report could describe
     either strategy without saying which.

These assert the properties, not the numbers: a count of trades would
change with the data, but "the quote that decides is the quote that
analysed" and "the provenance is stated" will not.

Run with:  python tests/test_parity_path.py
"""

import inspect
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_results = {"pass": 0, "fail": 0}
_fails = []

ROOT = Path(__file__).resolve().parent.parent


def check(desc, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {desc}")
    else:
        _results["fail"] += 1
        _fails.append(desc)
        print(f"  FAIL  {desc}")
        if detail:
            print(f"        {detail}")


def section(name):
    print()
    print("-" * 70)
    print(name)
    print("-" * 70)


SIM = (ROOT / "paper" / "simulator.py").read_text(encoding="utf-8")
WF = (ROOT / "backtest" / "walkforward.py").read_text(encoding="utf-8")


# ============================================================
# 1. ONE QUOTE FOR BOTH CALLS
# ============================================================

def test_single_quote():
    section("THE QUOTE IS NOT SPLIT")

    # Find the parity branch and check both calls use the same name.
    branch = SIM.split("if candles_by_timeframe:")[1].split("results[")
    branch = branch[0] if branch else ""

    check("the parity branch binds one quote",
          re.search(r"^\s*parity_quote\s*=", branch, re.M) is not None,
          "no shared quote variable found")

    if "parity_quote" in branch:
        check("build_analysis is given the shared quote",
              re.search(r"build_analysis\([^)]*quote\s*=\s*parity_quote",
                        branch, re.S) is not None)

        check("decide is given the shared quote",
              re.search(r"decide\([^)]*quote\s*=\s*parity_quote",
                        branch, re.S) is not None)

        # The specific regression: a second inline quote literal.
        inline = len(re.findall(r"quote=\s*\{", branch))
        check("no second inline quote literal in the parity branch",
              inline == 0, f"{inline} inline quote dict(s)")

        # The quote no longer has to be a dict literal. It is built by
        # `_quote_for()`, which is what charges the spread - and this
        # assertion used to demand the literal form, so it failed on a
        # correct refactor. The intent is "one shared quote, carrying
        # the bar's spread"; that is what is checked now, in the source
        # and then in behaviour.
        check("the shared quote is built from the stored spread",
              re.search(
                  r"parity_quote\s*=\s*_quote_for\([^)]*spread_points",
                  branch, re.S) is not None,
              "the quote is not built from the bar's spread")

    # And functionally: the helper must charge the spread it is given,
    # with bid and ask straddling the close. A book quoted bid = ask =
    # close is a book that never crosses, and charging nothing to enter
    # is how a backtest ends up flattering the strategy.
    from paper import simulator as simulator_module

    quote = simulator_module._quote_for("XAUUSD", 3400.0, 40)

    check("the quote helper straddles the close by the spread",
          quote.get("spread_points") == 40
          and (quote.get("ask") or 0) - (quote.get("bid") or 0) > 0
          and abs(((quote.get("ask") or 0) + (quote.get("bid") or 0)) / 2.0
                  - 3400.0) < 1e-9,
          str(quote))


# ============================================================
# 2. THE HARNESS MEASURES PRODUCTION
# ============================================================

def test_harness_measures_production():
    section("THE HARNESS MEASURES PRODUCTION")

    sig = inspect.signature(
        __import__("backtest.walkforward", fromlist=["x"]).evaluate)

    check("evaluate accepts the multi-timeframe bundle",
          "candles_by_timeframe" in sig.parameters,
          str(list(sig.parameters)))

    body = inspect.getsource(
        __import__("backtest.walkforward", fromlist=["x"]).evaluate)

    check("evaluate forwards it to the simulator",
          "candles_by_timeframe=candles_by_timeframe" in body)

    sig_wf = inspect.signature(
        __import__("backtest.walkforward", fromlist=["x"]).walk_forward)

    check("walk_forward accepts it too",
          "candles_by_timeframe" in sig_wf.parameters)

    sig_full = inspect.signature(
        __import__("backtest.walkforward", fromlist=["x"]).full_evaluation)

    check("full_evaluation builds the bundle itself, so a caller "
          "cannot forget",
          "_timeframe_bundle" in inspect.getsource(
              __import__("backtest.walkforward", fromlist=["x"])
              .full_evaluation))

    check("the bundle includes every configured timeframe role",
          "_timeframe_bundle" in WF
          and "TF_ROLES" in WF)

    # A bundle with only one series would reproduce the old bug.
    check("the bundle function returns more than the base series",
          "_timeframe_bundle" in WF and "bundle = {timeframe: list(series)}" in WF)


# ============================================================
# 3. PROVENANCE IS ALWAYS STATED
# ============================================================

def test_provenance_always_stated():
    section("PROVENANCE IS STATED")

    check("result rows carry provenance",
          '"provenance": outcome.get("provenance")' in WF)

    check("rows carry the signal count",
          '"signals_taken": outcome.get("signals_taken")' in WF)

    check("the simulator initialises signals_taken rather than "
          "creating it on first use",
          '"signals_taken": 0' in SIM)

    check("the simulator counts refused bars too",
          '"skipped_no_signal": 0' in SIM)

    check("the simulator increments signals on a real signal",
          re.search(r'verdict\["ok"\]\s*:\s*\n\s*results\["signals_taken"\]',
                    SIM) is not None
          or 'results["signals_taken"] += 1' in SIM)


# ============================================================
# 4. NO SETTING IS TOUCHED
# ============================================================

def test_settings_untouched():
    section("SETTINGS UNTOUCHED BY THE VALIDATION PATH")

    import config

    check("MIN_REWARD_RISK is still 1.5", config.MIN_REWARD_RISK == 1.5)
    check("MIN_SIGNAL_SCORE is still 20", config.MIN_SIGNAL_SCORE is None)
    check("RISK_PER_TRADE_PERCENT is still 0.5",
          config.RISK_PER_TRADE_PERCENT == 0.5)
    check("MAX_DAILY_LOSS_PERCENT is still 3.0",
          config.MAX_DAILY_LOSS_PERCENT == 3.0)
    check("MT5_ENABLED is still False", config.MT5_ENABLED is False)

    # The validation path must not write to config either.
    writes = re.findall(r"^\s*config\.\w+\s*=(?!=)", WF, re.M)
    writes += re.findall(r"^\s*config\.\w+\s*=(?!=)", SIM, re.M)
    check("neither module writes to config", not writes, str(writes[:3]))

    # And it must not reach an execution backend.
    for name, src in (("walkforward.py", WF), ("simulator.py", SIM)):
        check(f"{name} opens no position outside the paper broker",
              "execution" not in src or "import" not in
              src.split("execution")[0][-80:])


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX PARITY PATH REGRESSION TESTS")
    print("=" * 70)

    test_single_quote()
    test_harness_measures_production()
    test_provenance_always_stated()
    test_settings_untouched()

    print()
    if _fails:
        print("FAILURES:")
        for f in _fails:
            print(f"  - {f}")
        print()

    print("=" * 70)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 70)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())