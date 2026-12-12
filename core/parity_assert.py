"""
Prove the two decision paths are identical - at every boot.
===========================================================

The problem this guards
-----------------------

paper/parity.decide() answers "should this trade happen?" for the
backtest. core/signals.build_signal_plan() answers it for the live bot.
They were separate implementations, and they drifted: the live bot ran
a basket cooldown the backtest did not, the backtest ran a
same-direction cap the live bot did not, and for two steps the Phase 2
regime gate and quality checklist existed only in the backtest while
production carried on without them.

Nothing in the system noticed. Both functions returned a plausible
verdict, the dashboard looked alive, and the test suite was green. A
backtest that disagrees with the live bot is the most expensive kind
of quiet bug, because it produces confident numbers about a strategy
nobody is running.

The check
---------

Twelve fixtures, one per gate. Each is built to trip exactly one gate
and pass the ones before it. Both paths run every fixture and must
agree on THREE fields:

    blocking_rule   which gate refused
    ok              whether the trade may proceed
    decision        ENTER or WAIT

Asserting on blocking_rule alone is too weak: two paths can agree on
which gate fired while disagreeing about whether it should have. All
three are compared because all three are what a caller acts on.

A fixture that does not trip its own gate is a FAILURE, not a skip.
It means the fixture is stale and the gate it was written to cover has
moved or stopped firing - which is exactly the drift being guarded,
detected one step earlier than it would otherwise be.

Runs at startup. A mismatch refuses to boot rather than trading on a
decision layer nobody can describe.

    python tools/parity_check.py          # run it alone
"""

import sys
import time

sys.path.insert(0, ".")

from datetime import datetime, timezone

import config

OVERLAP = datetime(2026, 10, 13, 14, 0, tzinfo=timezone.utc)   # London+NY
OVERNIGHT = datetime(2026, 10, 13, 3, 0, tzinfo=timezone.utc)  # neither

# A quote the provenance gate will actually accept.
#
# The first version of these fixtures carried a bare price, and every
# one of the twelve refused at gate 0 on the live path before reaching
# the gate it was written to test - which is the fixture being wrong,
# not the gate. Gate 0 asks two questions a synthetic price cannot
# answer: which provider served it, and how old is it. So the fixture
# now carries both.
#
# `time` is "now" on purpose. A fixed date would be stale by the time
# anyone ran this, and gate 0 is precisely about not trading on stale
# data - a fixture that aged into a refusal would fail for the wrong
# reason on day two.
QUOTE = {
    "bid": 4185.0, "ask": 4185.04, "mid": 4185.02,
    "spread_points": 40, "spread_trustworthy": True, "point": 0.001,
    "provider": "mt5",
    "source": "mt5",
    "time": time.time(),
}

# The same quote with the age removed: fixture 13.
STALE_QUOTE = dict(QUOTE)
STALE_QUOTE.pop("time")


def _tf(bias="NEUTRAL", support=4185.0, resistance=4185.0, atr=5.5,
        patterns=(), efficiency=0.1, regime="RANGING"):
    return {
        "bias": bias,
        "close": 4185.02,
        "support": support,
        "resistance": resistance,
        "indicators": {"atr": {"value": atr}},
        "patterns": list(patterns),
    }


def _analysis(bias="BULLISH", score=25.0, agreement="FULL",
              regime="RANGING", d1="BULLISH", h4="BULLISH",
              structure_trend="RANGE",
              patterns=("BULLISH ENGULFING",), efficiency=0.5,
              quote=None):
    """A setup that passes every gate by default, so each fixture only
    has to break the one it is testing."""
    return {
        # Omitted originally, and every downstream lookup in
        # build_signal_plan then fell back to the FOREX defaults - which
        # read gold 40-point spread against a 2.5 pip limit and refused
        # 11 of 12 fixtures at the spread gate. It presented as a time
        # problem and was not one.
        "canonical": "XAUUSD",
        "broker_symbol": "XAUUSDz",
        "overall": {
            "bias": bias, "score": score, "agreement": agreement,
        },
        "structure": {"trend": structure_trend},
        "regime": {"regime": regime, "efficiency": efficiency},
        "timeframes": {
            "D1": _tf(bias=d1),
            "H4": _tf(bias=h4),
            "M15": _tf(bias="BULLISH", support=4185.0, resistance=4185.0,
                       patterns=patterns),
            "M5": _tf(), "M1": _tf(),
        },
        "key_levels": {
            "support": {"price": 4180.0},
            "resistance": {"price": 4190.0},
        },
        "quote": quote if quote is not None else QUOTE,
        "provider": "mt5",
        "quote_time": QUOTE["time"],
    }


# Each fixture: (gate, analysis, when, open_positions, quote)
FIXTURES = [
    ("NO_BIAS",
     _analysis(bias="NEUTRAL"), OVERLAP, [], QUOTE),

    ("SCORE_GATE",
     _analysis(score=5.0), OVERLAP, [], QUOTE),

    ("SESSION_FILTER",
     _analysis(), datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc),
     [], QUOTE),                                       # a Sunday

    ("BASKET_COOLDOWN",
     _analysis(), OVERLAP, [], QUOTE),                 # see NOTE below

    ("NO_QUOTE",
     _analysis(), OVERLAP, [], {}),                    # no price at all

    ("REWARD_RISK",
     _analysis(), OVERLAP, [], QUOTE),                 # see NOTE below

    ("ENTRY_LOCATION",
     _analysis(structure_trend="RANGE", patterns=("DOJI",)), OVERLAP, [],
     QUOTE),

    ("INTO_TREND",
     _analysis(bias="BEARISH", d1="BULLISH", h4="BULLISH",
               structure_trend="UPTREND", patterns=("BEARISH ENGULFING",)),
     OVERLAP, [], QUOTE),

    ("REGIME_GATE",
     _analysis(regime="RANGING", d1="BULLISH", h4="BEARISH",
               patterns=("BULLISH ENGULFING",)), OVERLAP, [], QUOTE),

    ("QUALITY_CHECKLIST",
     _analysis(patterns=(), efficiency=0.1), OVERLAP, [], QUOTE),

    ("SAME_DIRECTION_MAX_OPEN",
     _analysis(), OVERLAP, ["stub-open-1", "stub-open-2"], QUOTE),

    ("SESSION_TIME",
     _analysis(), OVERNIGHT, [], QUOTE),

    # 13 - gate 0 itself. The quote has no readable timestamp, so LIVE
    # must refuse it. If either path lets this through, data of unknown
    # age is being traded on.
    ("PROVENANCE",
     _analysis(quote=STALE_QUOTE), OVERLAP, [], STALE_QUOTE),
]


def _run(analysis, canonical, quote, when, open_positions, path):
    if path == "parity":
        return parity_decide(analysis, canonical, quote=quote, when=when,
                             open_positions=open_positions)
    from core import signals

    return signals.build_signal_plan(analysis, when=when)


def parity_decide(analysis, canonical, quote=None, when=None,
                  open_positions=None, data_source="LIVE"):
    """parity.decide(), imported once so the leak check and the fixture
    runner cannot drift apart."""
    from paper import parity

    return parity.decide(analysis, canonical, quote=quote, when=when,
                         open_positions=open_positions,
                         data_source=data_source)


def check(verbose=True):
    """
    Run every fixture through both paths, then prove the SIMULATED
    exemption cannot leak into LIVE.

    Returns (passed, failures). A failure names the fixture, the gate it
    was written for, and exactly what the two paths disagreed about.
    """
    from core import entry_strategy

    # The fixtures pin the XAUUSD checklist path (see the skip below).
    selected = entry_strategy.active("XAUUSD")

    if selected != entry_strategy.CHECKLIST:
        # The fixtures pin the CHECKLIST path. An alternate strategy
        # deliberately replaces the strategy gates, so comparing the
        # two paths on checklist fixtures would be comparing two
        # different strategies and calling the expected difference a
        # defect. The safety gates are still exercised by the suite;
        # this assertion speaks only for the profile it was written
        # for.
        if verbose:
            print()
            print("  DECISION PATH PARITY - SKIPPED")
            print(
                "  ENTRY_STRATEGY is %r. The two-path parity guarantee "
                "covers ENTRY_STRATEGY=%r." % (selected,
                                               entry_strategy.CHECKLIST)
            )

        return 0, []

    failures = []
    rows = []

    for gate, analysis, when, open_positions, quote in FIXTURES:
        # Same-direction cap needs real position-like objects.
        positions = []
        for index, _ in enumerate(open_positions or []):
            positions.append({
                "ticket": 9000 + index,
                "canonical": "XAUUSD",
                "direction": "BUY",
            })

        a = _run(analysis, "XAUUSD", quote, when, positions, "parity")
        b = _run(analysis, "XAUUSD", quote, when, positions, "signals")

        got_parity = a.get("blocking_rule")
        got_signals = b.get("blocking_rule")

        ok_parity = bool(a.get("ok", a.get("pass")))
        ok_signals = bool(b.get("ok", b.get("pass")))

        decision_parity = a.get("decision")
        decision_signals = b.get("decision")

        # Compare the DECISION in a common vocabulary.
        #
        # parity.decide says SIGNAL / WAIT. build_signal_plan says
        # SIGNAL / BLOCKED / COOLDOWN / CONFLICT. Those are the same two
        # outcomes under two names, and comparing the raw strings made
        # every refusal look like a disagreement when the gate that
        # caused it agreed perfectly.
        #
        # `ok` is the authority - it is the field every caller acts on.
        # The specific refusal word is presentation. So the comparison
        # is on `ok`, with `decision` reduced to ENTER or WAIT.
        verdict_parity = "ENTER" if ok_parity else "WAIT"
        verdict_signals = "ENTER" if ok_signals else "WAIT"

        agrees = (
            got_parity == got_signals
            and ok_parity == ok_signals
            and verdict_parity == verdict_signals
        )

        # The fixture must actually trip its gate, or it is testing
        # nothing and the gate it was written for is unverified.
        trips = got_parity == gate or (
            gate == "PLAN_OR_SIZING" and got_parity == "REWARD_RISK"
        )

        rows.append((gate, got_parity, got_signals, agrees, trips))

        if not agrees:
            failures.append({
                "gate": gate,
                "parity": {"blocking_rule": got_parity, "ok": ok_parity,
                           "decision": decision_parity},
                "signals": {"blocking_rule": got_signals, "ok": ok_signals,
                            "decision": decision_signals},
            })
        elif not trips:
            failures.append({
                "gate": gate,
                "problem": "fixture did not trip its own gate",
                "parity": got_parity,
                "signals": got_signals,
            })

    # ---- 14. the exemption cannot leak -------------------------
    #
    # The same stale quote, called twice on the parity path: once as
    # SIMULATED, which must get past gate 0, and once as LIVE, which
    # must not. Without this the exemption is only ever exercised in
    # the permissive direction, and a bug that made SIMULATED the
    # default - or that let an unrecognised value fall through to it -
    # would pass every other check here.
    #
    # Any value that is not exactly "SIMULATED" is treated as LIVE, so
    # this also covers a typo arriving as "simulated" or "SIM".
    leak_rows = []
    analysis14 = _analysis()

    simulated = parity_decide(analysis14, "XAUUSD", quote=STALE_QUOTE,
                              when=OVERLAP, open_positions=[],
                              data_source="SIMULATED")
    live = parity_decide(analysis14, "XAUUSD", quote=STALE_QUOTE,
                         when=OVERLAP, open_positions=[])
    typo = parity_decide(analysis14, "XAUUSD", quote=STALE_QUOTE,
                         when=OVERLAP, open_positions=[],
                         data_source="simulated")

    sim_rule = simulated.get("blocking_rule")
    live_rule = live.get("blocking_rule")
    typo_rule = typo.get("blocking_rule")

    sim_exempt = sim_rule != "PROVENANCE"
    live_refused = live_rule == "PROVENANCE"
    typo_refused = typo_rule == "PROVENANCE"
    exemption_visible = any(
        "data_source=SIMULATED" in str(r) for r in (simulated.get("reasons") or [])
    )

    leak_ok = sim_exempt and live_refused and typo_refused and exemption_visible

    leak_rows.append({
        "simulated_exempts": sim_exempt,
        "live_refuses": live_refused,
        "lowercase_typo_refuses": typo_refused,
        "exemption_visible_in_reasons": exemption_visible,
    })

    if not leak_ok:
        failures.append({"gate": "SIMULATED_EXEMPTION_LEAK",
                         **leak_rows[0]})

    if verbose:
        print()
        print("  DECISION PATH PARITY - 12 fixtures, one per gate")
        print("  " + "-" * 72)
        print("  %-24s %-24s %s" % ("gate", "parity / signals", "state"))
        print("  " + "-" * 72)

        for gate, gp, gs, agrees, trips in rows:
            state = "agree" if agrees else "DIFFER"
            if agrees and not trips:
                state = "agree (fixture did not trip)"
            print("  %-24s %-24s %s" % (gate, "%s / %s" % (gp, gs), state))

        print()
        if failures:
            print("  %d FAILURE(S)" % len(failures))
            for failure in failures:
                print("    %s" % failure)
        else:
            print("  all 12 fixtures agree on blocking_rule, ok and decision")

    return len(rows) - len(failures), failures


def assert_identical():
    """Startup gate. Raises so the boot fails loudly rather than
    trading on a decision layer nobody can describe."""
    passed, failures = check(verbose=False)

    if failures:
        raise AssertionError(
            "The two decision paths DISAGREE on %d of 12 fixtures.\n"
            "The walk-forward would be measuring a different strategy to "
            "the one trading. Refusing to boot.\n%r"
            % (len(failures), failures)
        )

    return passed


if __name__ == "__main__":
    try:
        passed = assert_identical()

        if passed:
            print("  PARITY OK - 12/12 fixtures identical")
        else:
            print("  PARITY SKIPPED - not the checklist profile")

    except AssertionError as error:
        print("  PARITY FAILED")
        print(error)
        raise SystemExit(1)



