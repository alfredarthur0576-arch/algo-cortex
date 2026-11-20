"""
THE EXPLORER WALL - explorer and manual trades must not move the counter.

The Version 1 sample is 50 trades taken by the autopilot under the
SHIPPED strategy. Two kinds of trade share its ledger and are not
evidence about it:

    EXPLORER  opened with six gates deliberately ignored
    MANUAL    opened by a human from the Trade Ideas menu

Both share the account deliberately - the governor, the position caps
and the balance are shared. That coupling is honest. What must not be
shared is ATTRIBUTION, because an untagged explorer trade silently
becomes evidence for a strategy that was not running when it was
opened.

EXPLORER WALL: also checks that a SAFETY gate can never be relaxed.
The relaxed set is a fixed list of six strategy gates; the test asserts
that spread, quote, provenance and daily-loss are not in it, because a
future edit that added one of them would be a safety failure that no
other test would catch.

ISOLATION. Redirects config.DATA_DIR and ALGOCORTEX_AUDIT_DIR into a
temp directory before any project import. Touches nothing real.

Run with:  python tests/test_explorer_wall.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
import explorer
from paper import metrics
from paper.broker import (EXPLORER, STANDARD, reset_broker,
                           current_profile_or_explorer)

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


class Sandbox:
    def __enter__(self):
        self.dir = os.path.join(_TEMP, "sandbox")
        os.makedirs(self.dir, exist_ok=True)
        self.real_data = config.DATA_DIR
        config.DATA_DIR = self.dir
        reset_broker(balance=10000.0)
        return self

    def __exit__(self, *exc):
        reset_broker(balance=None)
        config.DATA_DIR = self.real_data
        explorer.TRADING_HALT = None
        explorer.STARTUP_OUTCOME = None
        os.environ.pop(explorer.ENV_FLAG, None)
        return False

    def explorer_on(self):
        os.environ[explorer.ENV_FLAG] = "1"
        explorer.TRADING_HALT = None
        explorer.STARTUP_OUTCOME = "applied"


def broker():
    import paper.broker as b
    return b.get_broker()


def open_one(profile=None, origin="bot", **kw):
    b = broker()
    position = b.open_position("XAUUSD", "BUY", 0.10, 2000.00,
                               stop_loss=1990.00, take_profit=2020.00,
                               origin=origin, profile=profile, **kw)
    b.close_position(position.ticket, 2010.00, "TEST")
    return position


# ============================================================
# 1. NO SAFETY GATE MAY BE RELAXED
# ============================================================

@test
def test_safety_gates_are_never_relaxed_except_the_two_named_overrides():
    """
    The honest version.

    SESSION_TIME is classified SAFETY by core/gate_policy.py, and
    CONFIDENCE_BAR is SAFETY by the fail-closed default for unknown
    names. Both are relaxed anyway, because the instructions for this
    profile were explicit. The point of this test is not to claim they
    are safe - it is to pin the exception to an exact, named list, so
    that adding a THIRD safety gate to the relaxed set fails here.
    """
    from core import gate_policy

    for gate in explorer.RELAXED_GATES:
        cls = gate_policy.classify(gate)
        if gate in explorer.SAFETY_OVERRIDES:
            check("safety: %s is a NAMED override, still classified %s"
                  % (gate, cls), cls == gate_policy.SAFETY, cls)
        else:
            check("safety: %s is classified STRATEGY" % gate,
                  cls == gate_policy.STRATEGY, "classified %s" % cls)

    check("safety: exactly two overrides, both named",
          set(explorer.SAFETY_OVERRIDES) == {"SESSION_TIME",
                                            "CONFIDENCE_BAR"},
          str(explorer.SAFETY_OVERRIDES))

    # The gate_policy table itself must NOT have been edited to hide
    # the override. If someone reclassified SESSION_TIME as STRATEGY to
    # make this tidier, the override would become invisible.
    check("safety: gate_policy still calls SESSION_TIME safety",
          gate_policy.classify("SESSION_TIME") == gate_policy.SAFETY)

    never = ("SPREAD", "NO_QUOTE", "PROVENANCE", "DAILY_LOSS",
             "SESSION_FILTER", "STATE_CONSISTENCY", "PLAN_OR_SIZING",
             "STOP_LOSS", "MARKET_CLOSED", "QUOTE_MISMATCH")
    for gate in never:
        check("safety: %s is NOT relaxed" % gate,
              gate not in explorer.RELAXED_GATES,
              "%s appears in RELAXED_GATES" % gate)


@test
def test_the_relaxed_set_is_exactly_seven_named_gates():
    """
    The count was six, and became seven by a deliberate decision.

    LEARNING_ADJUSTMENT was added to RELAXED_GATES in deac85c, with a
    comment stating why it is listed at all: so that if a score floor is
    ever reinstated, the explorer cannot be blocked by it by accident. It
    could not block anything at the time, because MIN_SIGNAL_SCORE is
    None, so SCORE_GATE never fires and the adjustment only lowers a
    score that nothing gates on.

    This assertion was not updated then, so it failed on the seventh
    member. The EXPECTED VALUE was stale, not the product: the gate is
    relaxed on purpose and is classified STRATEGY on its merits.

    So the count moves to seven and stays an EXACT equality. The point of
    the check is unchanged - an eighth relaxed gate, or the loss of any
    one of these seven, must still fail here.
    """
    expected = {
        "SESSION_TIME",
        "QUALITY_CHECKLIST",
        "REGIME_GATE",
        "INTO_TREND",
        "ENTRY_LOCATION",
        "CONFIDENCE_BAR",
        "LEARNING_ADJUSTMENT",
    }

    check("scope: exactly seven relaxed gates",
          len(explorer.RELAXED_GATES) == 7,
          str(len(explorer.RELAXED_GATES)))

    # Stricter than the count alone: a seventh gate arriving in place of
    # a named one would pass a bare count but fails this.
    check("scope: and the set is EXACTLY these seven, none substituted",
          set(explorer.RELAXED_GATES) == expected,
          "unexpected: %s" % sorted(set(explorer.RELAXED_GATES) ^ expected))

    check("scope: SESSION_TIME is among them",
          "SESSION_TIME" in explorer.RELAXED_GATES)
    check("scope: QUALITY_CHECKLIST is among them",
          "QUALITY_CHECKLIST" in explorer.RELAXED_GATES)
    check("scope: REGIME_GATE is among them",
          "REGIME_GATE" in explorer.RELAXED_GATES)
    check("scope: INTO_TREND is among them",
          "INTO_TREND" in explorer.RELAXED_GATES)
    check("scope: ENTRY_LOCATION is among them",
          "ENTRY_LOCATION" in explorer.RELAXED_GATES)
    check("scope: CONFIDENCE_BAR is among them",
          "CONFIDENCE_BAR" in explorer.RELAXED_GATES)
    check("scope: LEARNING_ADJUSTMENT is among them",
          "LEARNING_ADJUSTMENT" in explorer.RELAXED_GATES)


@test
def test_nothing_protected_was_changed():
    check("safety: MT5 execution still disabled",
          config.MT5_ENABLED is False)
    check("safety: live accounts still prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("safety: risk per trade still 0.5%",
          config.RISK_PER_TRADE_PERCENT == 0.5)
    check("safety: daily loss still 3.0%",
          config.MAX_DAILY_LOSS_PERCENT == 3.0)
    check("safety: reward:risk floor still 1.5",
          config.MIN_REWARD_RISK == 1.5)
    # REDUCED FROM 2 TO 1 IN R1 (2026-10-29). The cap of two was never
    # "room to add to a winner": every second position in the October
    # ledger opened three seconds after the first, on one M15 setup, at
    # the same stop. DUPLICATE_SETUP refuses that by identity; this cap
    # is the dumber net underneath it. A change back to 2 has to fail
    # here, because it would restore the doubling.
    check("caps: the SHIPPED same-direction cap is 1",
          config.SAME_DIRECTION_MAX_OPEN == 1,
          str(config.SAME_DIRECTION_MAX_OPEN))
    check("caps: the SHIPPED position cap is still 6",
          config.MAX_OPEN_POSITIONS == 6, str(config.MAX_OPEN_POSITIONS))
    check("caps: the explorer values are separate",
          explorer.cap_for("same_direction_max_open") == 4
          and explorer.cap_for("max_open_positions") == 8
          and explorer.open_risk_cap_percent() == 2.0)


# ============================================================
# 2. THE OPEN RISK CAP
# ============================================================

@test
def test_open_risk_cap_refuses_a_stacked_trade():
    with Sandbox() as box:
        box.explorer_on()
        balance = 10000.0
        verdict = {"balance": balance, "entry_price": 2000.0,
                   "stop_loss": 1950.0, "lots": 0.5}   # 25.00 risk = 0.25%

        # Four such trades = 100.00 = 1.0% of balance. Still under 2%.
        opens = [{"entry": 2000.0, "stop_loss": 1950.0, "lots": 0.5}] * 4
        under = explorer._open_risk_check(verdict, opens)
        check("cap: 5 x 0.25%% is UNDER the 2%% cap", under["pass"] is True,
              str(under))

        # Eight such trades = 200.00 = 2.0%, plus the proposal = 2.5%.
        opens = [{"entry": 2000.0, "stop_loss": 1950.0, "lots": 0.5}] * 8
        over = explorer._open_risk_check(verdict, opens)
        check("cap: 9 x 0.25%% is OVER the 2%% cap", over["pass"] is False,
              str(over))
        check("cap: and the refusal names OPEN_RISK_CAP's arithmetic",
              "2.0%" in (over["reason"] or ""), str(over["reason"]))


@test
def test_open_risk_cap_counts_a_position_with_no_stop_as_full_risk():
    with Sandbox() as box:
        box.explorer_on()
        verdict = {"balance": 10000.0, "entry_price": 2000.0,
                   "stop_loss": 1950.0, "lots": 0.10}
        # Six positions with NO stop. Undefined risk must not read as
        # zero, or the cap could be waved through by removing a stop.
        opens = [{"entry": 2000.0, "stop_loss": None, "lots": 0.10}] * 6
        result = explorer._open_risk_check(verdict, opens)
        check("cap: six stop-less positions are refused",
              result["pass"] is False, str(result))
        check("cap: and their risk was counted, not ignored",
              result["open_risk_money"] >= 300.0,
              str(result["open_risk_money"]))


@test
def test_open_risk_cap_does_nothing_when_the_explorer_is_off():
    with Sandbox() as box:
        verdict = {"balance": 10000.0, "entry_price": 2000.0,
                   "stop_loss": 1950.0, "lots": 0.5}
        opens = [{"entry": 2000.0, "stop_loss": None, "lots": 9.0}] * 50
        result = explorer._open_risk_check(verdict, opens)
        check("cap: inactive explorer -> not applicable", result["pass"] is True)
        check("cap: and it says so", result.get("applicable") is False)


# ============================================================
# 3. THE WALL
# ============================================================

@test
def test_an_explorer_trade_does_not_move_the_counter():
    with Sandbox() as box:
        open_one(profile=STANDARD)
        open_one(profile=STANDARD)
        before = metrics.metrics(metrics.sample(broker().closed))

        open_one(profile=EXPLORER,
                 session="london", open_at_entry=2,
                 would_have_blocked=[{"gate": "REGIME_GATE",
                                      "reason": "ranging"}])
        after = metrics.metrics(metrics.sample(broker().closed))

        check("wall: 3 trades in the ledger", len(broker().closed) == 3)
        check("wall: the EXPLORER trade is NOT counted",
              after["n"] == before["n"] == 2,
              "%s -> %s" % (before["n"], after["n"]))
        check("wall: and profit is unchanged",
              after["net_profit"] == before["net_profit"])


@test
def test_a_manual_trade_does_not_move_the_counter():
    with Sandbox() as box:
        open_one(profile=STANDARD)
        before = metrics.metrics(metrics.sample(broker().closed))
        open_one(profile=STANDARD, origin="manual")
        after = metrics.metrics(metrics.sample(broker().closed))
        check("wall: the MANUAL trade is NOT counted",
              after["n"] == before["n"] == 1,
              "%s -> %s" % (before["n"], after["n"]))


@test
def test_a_losing_explorer_trade_cannot_worsen_the_sample():
    with Sandbox() as box:
        box.explorer_on()
        open_one(profile=STANDARD)
        before = metrics.metrics(metrics.sample(broker().closed))

        b = broker()
        position = b.open_position("XAUUSD", "BUY", 0.10, 2000.00,
                                   stop_loss=1990.00, take_profit=2020.00,
                                   origin="bot", profile=EXPLORER,
                                   session="asia", open_at_entry=1,
                                   would_have_blocked=[
                                       {"gate": "QUALITY_CHECKLIST",
                                        "reason": "2 of 9"}])
        b.close_position(position.ticket, 1950.00, "STOP")
        after = metrics.metrics(metrics.sample(broker().closed))

        check("loss: the ledger has 2", len(broker().closed) == 2)
        check("loss: the sample still counts 1", after["n"] == 1, str(after["n"]))
        check("loss: sample drawdown untouched",
              after["max_drawdown"] == before["max_drawdown"])


# ============================================================
# 4. EXPLORER ATTRIBUTION AND REPORT
# ============================================================

@test
def test_the_explorer_report_groups_and_keeps_the_control():
    with Sandbox() as box:
        box.explorer_on()
        # Two trades blocked by REGIME_GATE, one blocked by nothing.
        for _ in range(2):
            open_one(profile=EXPLORER, session="london", open_at_entry=1,
                     would_have_blocked=[{"gate": "REGIME_GATE",
                                          "reason": "ranging"}])
        open_one(profile=EXPLORER, session="asia", open_at_entry=3,
                 would_have_blocked=None)

        report = metrics.explorer_report(broker().closed)

        check("report: 3 explorer trades", report["trades"] == 3,
              str(report["trades"]))
        check("report: grouped by REGIME_GATE",
              report["by_gate"].get("REGIME_GATE", {}).get("count") == 2,
              str(report["by_gate"].get("REGIME_GATE")))
        check("report: the control group exists and is separate",
              report["control"] and report["control"]["count"] == 1,
              str(report["control"]))
        check("report: grouped by session",
              set(report["by_session"]) == {"london", "asia"},
              str(sorted(report["by_session"])))
        check("report: grouped by positions open at entry",
              set(report["by_open_count"]) == {"1", "3"},
              str(sorted(report["by_open_count"])))
        check("report: it says the gate groups overlap",
              "overlap" in report["note"])


@test
def test_the_explorer_report_is_empty_rather_than_wrong_when_there_are_none():
    with Sandbox() as box:
        open_one(profile=STANDARD)
        report = metrics.explorer_report(broker().closed)
        check("empty: reports 0, not None", report["trades"] == 0)
        check("empty: and the control is None", report["control"] is None)


@test
def test_explorer_positions_are_tagged_with_their_attribution():
    with Sandbox() as box:
        box.explorer_on()
        check("tag: the explorer profile wins over standard",
              current_profile_or_explorer() == EXPLORER,
              current_profile_or_explorer())

        position = open_one(session="overlap", open_at_entry=2,
                            would_have_blocked=[{"gate": "INTO_TREND",
                                                 "reason": "against"}])
        record = [r for r in broker().closed
                  if r["ticket"] == position.ticket][0]
        check("tag: the CLOSED record carries the session",
              record.get("session") == "overlap", str(record.get("session")))
        check("tag: and open_at_entry",
              record.get("open_at_entry") == 2, str(record.get("open_at_entry")))
        check("tag: and would_have_blocked",
              record["would_have_blocked"][0]["gate"] == "INTO_TREND")


def main():
    print("=" * 74)
    print("EXPLORER WALL + CAPS - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())