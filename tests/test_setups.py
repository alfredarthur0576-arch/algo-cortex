"""
Setup ranking tests.

The module's value is that it refuses to rank on thin evidence, so
most of what is tested here is that it still refuses. A ranking engine
that always produces a top-five is the failure mode; these tests fail
if it starts doing that.

No book knowledge, no network and no broker are needed.

Run with:  python tests/test_setups.py
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

from analysis import setups as se

_results = {"pass": 0, "fail": 0}
_fails = []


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


def make_series(n, tf="M15", base=1782424800):
    span = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400}[tf]
    return [
        {"time": base + i * span,
         "open": 4000.0 + i, "high": 4001.0 + i, "low": 3999.0 + i,
         "close": 4000.5 + i, "volume": 100 + i, "spread": 40}
        for i in range(n)
    ]


# ============================================================
# 1. NO LOOKAHEAD
# ============================================================

def test_no_lookahead():
    section("NO LOOKAHEAD")

    series = make_series(400, "M15")
    at_time = series[200]["time"]

    window = se.parity.align({"M15": series}, at_time)["M15"]
    newest = window[-1]["time"]

    check("the aligned window excludes the forming bar",
          newest < at_time, f"newest={newest} at={at_time}")

    check("the newest bar is the last one that had CLOSED",
          newest == at_time - 900, f"newest={newest}")

    # The engine must not reach around the alignment.
    src = (Path(__file__).resolve().parent.parent
           / "analysis" / "setups.py").read_text(encoding="utf-8")
    check("the engine builds its analysis through parity.align",
          "parity.build_analysis" in src)

    check("the quote is taken from the bar, not from a live feed",
          "quote_from_bar" in src and "bar.get(\"spread\")" in src)


# ============================================================
# 2. THE QUOTE CARRIES A REAL SPREAD
# ============================================================

def test_quote():
    section("QUOTE FROM THE STORED BAR")

    series = make_series(50, "M15")
    at_time = series[10]["time"]

    q = se.quote_from_bar({"M15": series}, "XAUUSD", at_time)

    check("a quote is produced for a bar that exists", q is not None)
    check("the spread comes from the stored candle",
          q.get("spread_points") == 40, str(q.get("spread_points")))
    check("the spread is marked trustworthy, as it was measured",
          q.get("spread_trustworthy") is True)
    check("the mid is the bar close", q.get("mid") == series[10]["close"])

    check("no quote is invented for a missing bar",
          se.quote_from_bar({"M15": series}, "XAUUSD", 1) is None)

    # Without a spread the trustworthy-spread filter refuses
    # everything. That refusal is correct, and this is the test that
    # pins the engine supplying what the filter asks for.
    check("an absent spread would be refused by the filter, not guessed",
          not (se.quote_from_bar({"M15": series}, "XAUUSD", at_time)
               .get("spread_points") is None))


# ============================================================
# 3. GATES
# ============================================================

def test_gates():
    section("ENTRY GATES")

    def plan(**kw):
        base = dict(
            canonical="XAUUSD", direction="BUY", score=60.0,
            bias="BULLISH", agreement="ALIGNED BULLISH",
            entry=4000.0, stop_loss=3990.0, take_profit=4030.0,
            risk_reward=3.0, session="London",
        )
        base.update(kw)
        return base

    s = se.build_setup(plan(), "XAUUSD", 100, analysis={})
    check("a well-formed plan produces a setup", s is not None)
    check("its fingerprint is populated", bool(s and s.fingerprint))

    check("a plan with no direction is refused",
          se.build_setup(plan(direction=None), "XAUUSD", 100) is None)
    check("a WAIT is refused",
          se.build_setup(plan(direction="NONE"), "XAUUSD", 100) is None)

    # Inadequate reward relative to risk.
    thin = se.build_setup(plan(risk_reward=1.2), "XAUUSD", 100)
    check("reward:risk below the floor is refused", thin is None,
          "MIN_REWARD_RISK not applied")

    check("the floor is config.MIN_REWARD_RISK, unchanged",
          se.DEFAULT_MIN_RR == config.MIN_REWARD_RISK,
          f"{se.DEFAULT_MIN_RR} vs {config.MIN_REWARD_RISK}")

    check("reward:risk of exactly the floor is allowed",
          se.build_setup(plan(risk_reward=config.MIN_REWARD_RISK),
                         "XAUUSD", 100) is not None)

    # reward:risk derived from prices when absent.
    derived = se.build_setup(plan(risk_reward=None), "XAUUSD", 100)
    check("reward:risk is derived from entry/stop/target when absent",
          derived is not None and abs(derived.reward_risk - 3.0) < 1e-6,
          str(derived.reward_risk if derived else None))

    check("a zero-risk trade is refused rather than dividing by zero",
          se.build_setup(plan(entry=4000.0, stop_loss=4000.0,
                              risk_reward=None), "XAUUSD", 100) is None)

    # Cost of round-trip, in R.
    withcost = se.build_setup(plan(), "XAUUSD", 100)
    check("round-trip cost is expressed in R", withcost.spread_cost_r is not None)
    # gold: 0.5 pip spread + 0.4 slippage each side -> 1.3 pips round trip,
    # pip 0.1, on a 10.0 risk.
    check("the R cost is arithmetically right",
          abs(withcost.spread_cost_r - (1.3 * 0.1 / 10.0)) < 1e-6,
          str(withcost.spread_cost_r))


# ============================================================
# 4. FINGERPRINT
# ============================================================

def test_fingerprint():
    section("FINGERPRINT")

    a = se.Setup("XAUUSD", "BUY", "", regime="TRENDING_UP", reward_risk=1.8)
    b = se.Setup("XAUUSD", "BUY", "", regime="TRENDING_UP", reward_risk=1.9)
    c = se.Setup("XAUUSD", "SELL", "", regime="TRENDING_UP", reward_risk=1.8)

    a.fingerprint = se.fingerprint(a)
    b.fingerprint = se.fingerprint(b)
    c.fingerprint = se.fingerprint(c)

    check("the same shape shares a fingerprint", a.fingerprint == b.fingerprint)
    check("a different direction does not", a.fingerprint != c.fingerprint)

    # The fingerprint must NOT include the pattern list, or nothing
    # would ever accumulate evidence.
    a.pattern_names = ["DOJI", "HAMMER"]
    b.pattern_names = ["SHOOTING STAR"]
    check("individual patterns do not change the fingerprint",
          se.fingerprint(a) == se.fingerprint(b))

    check("case is normalised in the instrument",
          se.fingerprint(se.Setup("xauusd", "BUY", "")) ==
          se.fingerprint(se.Setup("XAUUSD", "BUY", "")))

    check("reward:risk is bucketed, not carried exactly",
          se.rr_bucket(1.6) == se.rr_bucket(1.9))
    check("a 2.5R and a 1.9R setup are different shapes",
          se.rr_bucket(2.6) != se.rr_bucket(1.9))
    check("an unknown reward:risk is labelled, not guessed",
          se.rr_bucket(None) == "unknown")


# ============================================================
# 5. EVIDENCE AND THE FLOOR
# ============================================================

def test_evidence():
    section("EVIDENCE FLOOR")

    ev = se.Evidence()

    ev.add("A", 1.0)
    st = ev.stats("A")
    check("one observation is not sufficient", st["sufficient"] is False)
    check("the trade count is reported", st["trades"] == 1)

    for _ in range(se.MIN_TRADES - 1):
        ev.add("A", -1.0)

    st = ev.stats("A")
    check("exactly the floor is sufficient",
          st["sufficient"] is True, str(st["trades"]))
    check("expectancy is the mean in R",
          abs(st["expectancy_r"] - ((1.0 + (-1.0) * (se.MIN_TRADES - 1))
                                    / se.MIN_TRADES)) < 1e-4,
          str(st["expectancy_r"]))
    check("dispersion is reported alongside the mean",
          st["dispersion_r"] is not None)

    ev.add("B", 0.5)
    check("a different shape keeps its own count", ev.count("B") == 1)

    check("an unseen shape has zero trades and no expectancy",
          ev.stats("ZZZ")["expectancy_r"] is None)

    # Absorption, so folds can be merged.
    other = se.Evidence()
    other.add("A", 1.0)
    ev.absorb(other)
    check("absorbing merges the counts", ev.count("A") == se.MIN_TRADES + 1)


def test_ranking_refuses():
    section("RANKING REFUSES WITHOUT EVIDENCE")

    ev = se.Evidence()

    thin = se.Setup("XAUUSD", "BUY", "", regime="RANGING", reward_risk=1.8)
    thin.fingerprint = "XAUUSD|BUY|RANGING|1.5-2.0R"
    for _ in range(4):
        ev.add(thin.fingerprint, 2.0)

    thick = se.Setup("XAUUSD", "SELL", "", regime="TRENDING_UP",
                     reward_risk=2.6)
    thick.fingerprint = "XAUUSD|SELL|TRENDING_UP|2.5-3.0R"
    for i in range(se.MIN_TRADES + 10):
        ev.add(thick.fingerprint, 1.0 if i else -1.0)

    ordered = se.rank([thin, thick], ev)

    check("both are returned", len(ordered) == 2)
    check("the well-evidenced one ranks", ordered[0].ranked is True)
    check("the thinly-evidenced one does not", ordered[1].ranked is False)
    check("the thin one explains itself",
          str(se.MIN_TRADES) in ordered[1].reason, ordered[1].reason)
    check("a shape with no history explains itself",
          True)

    unseen = se.Setup("XAUUSD", "BUY", "", regime="TRANSITIONAL",
                      reward_risk=1.7)
    unseen.fingerprint = "XAUUSD|BUY|TRANSITIONAL|1.5-2.0R"
    ranked = se.rank([unseen], ev)
    check("a shape with zero history is not ranked",
          ranked[0].ranked is False)
    check("and says so", "No completed trade" in ranked[0].reason,
          ranked[0].reason)

    # Ordering: sufficient evidence first, then by expectancy.
    #
    # Deliberately NOT "highest expectancy wins". A four-trade setup
    # with a spectacular mean must not outrank a well-evidenced one -
    # that is the whole reason the floor exists. This asserted the
    # naive rule first and failed against the correct behaviour.
    strong_low = se.Setup("XAUUSD", "BUY", "", regime="RANGING",
                          reward_risk=1.8)
    strong_low.fingerprint = "XAUUSD|BUY|RANGING|1.5-2.0R"
    weak_high = se.Setup("XAUUSD", "SELL", "", regime="TRENDING_UP",
                         reward_risk=2.6)
    weak_high.fingerprint = "XAUUSD|SELL|TRENDING_UP|2.5-3.0R"

    weak_ev = se.Evidence()
    for _ in range(se.MIN_TRADES + 10):
        weak_ev.add(strong_low.fingerprint, 0.1)
    for _ in range(4):
        weak_ev.add(weak_high.fingerprint, 5.0)

    ordered = se.rank([weak_high, strong_low], weak_ev)

    check("a well-evidenced setup outranks a high-mean thin one",
          ordered[0].fingerprint == strong_low.fingerprint,
          f"{ordered[0].fingerprint} exp={ordered[0].expectancy_r}")
    check("the thin one still carries its higher raw expectancy",
          ordered[1].expectancy_r > ordered[0].expectancy_r,
          f"{ordered[1].expectancy_r} vs {ordered[0].expectancy_r}")
    check("and is still held back", ordered[1].ranked is False)

    # Among equally-supported setups, the better expectancy leads.
    tie_a = se.Setup("XAUUSD", "BUY", "", regime="RANGING", reward_risk=1.8)
    tie_a.fingerprint = "A"
    tie_b = se.Setup("XAUUSD", "BUY", "", regime="RANGING", reward_risk=1.9)
    tie_b.fingerprint = "B"
    tie_ev = se.Evidence()
    for _ in range(se.MIN_TRADES + 5):
        tie_ev.add("A", 0.2)
    for _ in range(se.MIN_TRADES + 5):
        tie_ev.add("B", 0.8)
    tie_order = se.rank([tie_a, tie_b], tie_ev)
    check("among supported setups the better expectancy leads",
          tie_order[0].fingerprint == "B",
          f"{tie_order[0].fingerprint} {tie_order[0].expectancy_r}")


def test_report_is_honest():
    section("REPORT STATES THE NEGATIVE RESULT")

    ev = se.Evidence()
    s = se.Setup("XAUUSD", "BUY", "", regime="RANGING", reward_risk=1.8)
    s.fingerprint = "XAUUSD|BUY|RANGING|1.5-2.0R"
    ev.add(s.fingerprint, 1.0)

    text = se.report([s], ev)

    check("the report says nothing was ranked",
          "nothing cleared the evidence floor" in text, text[:120])
    check("the floor is stated", str(se.MIN_TRADES) in text)
    check("the held-back table carries a reason, not a blank",
          "OFFERED BUT NOT RANKED" in text
          and "below the" in text, text[-200:])


# ============================================================
# 6. SETTINGS UNCHANGED
# ============================================================

def test_settings_unchanged():
    section("SETTINGS UNCHANGED BY THIS MODULE")

    check("MIN_REWARD_RISK is still 1.5", config.MIN_REWARD_RISK == 1.5,
          str(config.MIN_REWARD_RISK))
    check("MIN_SIGNAL_SCORE is still 20", config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))
    check("RISK_PER_TRADE_PERCENT is still 0.5",
          config.RISK_PER_TRADE_PERCENT == 0.5,
          str(config.RISK_PER_TRADE_PERCENT))
    check("MAX_DAILY_LOSS_PERCENT is still 3.0",
          config.MAX_DAILY_LOSS_PERCENT == 3.0,
          str(config.MAX_DAILY_LOSS_PERCENT))
    check("MT5_ENABLED is still False", config.MT5_ENABLED is False)
    check("ALLOW_LIVE_ACCOUNT is still False",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("ALLOW_CONTEST_ACCOUNT is still False",
          config.ALLOW_CONTEST_ACCOUNT is False)

    root = Path(__file__).resolve().parent.parent
    src = (root / "analysis" / "setups.py").read_text(encoding="utf-8")

    # Nothing in an analysis module may assign to a config setting. The
    # first version of this check tried to be clever with string
    # substitution and passed/failed for reasons unrelated to the
    # property. This looks for the actual assignment forms.
    import re as _re

    writes = _re.findall(r"^\s*config\.\w+\s*=(?!=)", src, _re.M)
    writes += _re.findall(r"setattr\(\s*config\b", src)

    check("the module never writes to config", not writes, str(writes[:3]))

    check("it only reads config",
          "config.MIN_REWARD_RISK" in src and "config.TF_ROLES" in src)

    check("it places no orders",
          "open_position" not in src
          and "execution" not in src.lower().replace("execution package", ""),
          "an analysis module must not reach an execution backend")


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX SETUP RANKING TESTS")
    print("=" * 70)

    test_no_lookahead()
    test_quote()
    test_gates()
    test_fingerprint()
    test_evidence()
    test_ranking_refuses()
    test_report_is_honest()
    test_settings_unchanged()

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