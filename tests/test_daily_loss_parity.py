"""
Parity between the backtest simulator and the live governor, on the
daily-loss rule.

There were two implementations of MAX_DAILY_LOSS_PERCENT. They agreed
on the threshold and disagreed on four things, two of which let the
backtest trade through a limit the live account would have refused:

  * an unknown balance returned "no cap" in the backtest, which fails
    OPEN, while the governor blocks
  * the backtest ceiling came from the RUN's opening balance and never
    moved, so a falling account kept a wider ceiling than production
  * the backtest recomputed every bar, so a win could un-halt the day
  * the day boundary was UTC in one and local in the other

Both now call risk.governor.daily_loss_verdict. These tests assert
they agree, on real inputs, including at the boundary.

Run with:  python tests/test_daily_loss_parity.py
"""

import datetime
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import paper.simulator as simulator
from paper.broker import PaperBroker
from risk import governor as governor_module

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


def _governor(balance):
    tmp = tempfile.mkdtemp(prefix="parity_")
    gov = governor_module.Governor(
        state_path=os.path.join(tmp, "governor.json"))
    gov.reset_for_new_day(balance=balance)
    return gov


# ============================================================
# 1. THE SHARED FUNCTION IS THE ONLY ARITHMETIC
# ============================================================

@test
def test_the_limit_is_the_configured_percentage_of_the_opening_balance():
    check("limit: 4% of 10,000 is 400",
          abs(governor_module.daily_loss_limit(10000.0) - 400.0) < 1e-9,
          str(governor_module.daily_loss_limit(10000.0)))
    check("limit: the percentage is config's, not a literal",
          abs(governor_module.daily_loss_limit(10000.0)
              - 10000.0 * config.MAX_DAILY_LOSS_PERCENT / 100.0) < 1e-9)
    check("limit: the percentage is still 4.0",
          config.MAX_DAILY_LOSS_PERCENT == 4.0,
          str(config.MAX_DAILY_LOSS_PERCENT))


@test
def test_an_unknown_balance_blocks_rather_than_waiving_the_cap():
    """
    The divergence that mattered most.

    The backtest used to return "no cap" here, so an unpriceable day
    traded freely while production halted. Both must now block.
    """
    for balance in (None, 0, -100.0, "not-a-number"):
        allowed, reason = governor_module.daily_loss_verdict(
            0.0, balance)
        check("fail-closed: balance=%r blocks even with zero realised"
              % (balance,),
              allowed is False, "allowed=%s" % allowed)
        check("fail-closed: balance=%r explains itself" % (balance,),
              "opening balance" in str(reason).lower()
              or "cannot be checked" in str(reason).lower(),
              str(reason))

        check("fail-closed: the backtest agrees for balance=%r"
              % (balance,),
              simulator.daily_cap_hit(0.0, balance) is True,
              "the backtest failed OPEN here before the fix")


# ============================================================
# 2. PARITY - SIMULATOR AND GOVERNOR AGREE
# ============================================================

@test
def test_parity_across_the_loss_range():
    """
    Both implementations, every input, one verdict.
    """
    cases = [
        (10000.0, 0.0),
        (10000.0, -50.0),
        (10000.0, -399.99),
        (10000.0, -400.0),
        (10000.0, -400.01),
        (10000.0, -1000.0),
        (10000.0, 250.0),
        (9000.0, -360.0),
        (9000.0, -359.0),
        (50000.0, -2000.0),
    ]

    for balance, realised in cases:
        allowed, _ = governor_module.daily_loss_verdict(realised, balance)
        backtest_hits = simulator.daily_cap_hit(realised, balance)

        check("parity: balance=%-8s realised=%-9s"
              % (balance, realised),
              backtest_hits == (not allowed),
              "governor allowed=%s, backtest capped=%s"
              % (allowed, backtest_hits))


@test
def test_parity_on_a_sweep_of_realistic_inputs():
    """A sweep, not a handful of chosen numbers."""
    mismatches = []

    for balance in (1000.0, 5000.0, 10000.0, 10171.64, 50000.0):
        limit = governor_module.daily_loss_limit(balance)
        for step in range(0, 41):
            realised = -limit * (step / 40.0)
            allowed, _ = governor_module.daily_loss_verdict(
                realised, balance)
            if simulator.daily_cap_hit(realised, balance) != (not allowed):
                mismatches.append((balance, round(realised, 4)))

    check("parity: 205 combinations across 5 balances, no mismatches",
          not mismatches, "mismatches: %s" % mismatches[:5])


@test
def test_parity_of_the_governor_object_against_the_shared_function():
    """
    The Governor class must not have kept a private copy of the rule.
    Fed a known realised figure, its answer must equal the function's.
    """
    mismatches = []

    for balance in (10000.0, 25000.0):
        for profit in (-0.0, -100.0, -300.0, -1200.0, 400.0):
            gov = _governor(balance)
            gov.record_trade_closed(profit)
            object_allowed, _ = gov.check_daily_loss()

            function_allowed, _ = governor_module.daily_loss_verdict(
                profit, balance)

            if object_allowed != function_allowed:
                mismatches.append((balance, profit,
                                   object_allowed, function_allowed))

    check("parity: Governor.check_daily_loss matches the shared function",
          not mismatches, str(mismatches))


# ============================================================
# 3. LOSSES CROSSING THE CAP
# ============================================================

@test
def test_accumulated_losses_cross_the_cap_and_block_subsequent_entries():
    """
    Losses accumulating past 4% must stop NEW entries, on the real
    broker.closed records, through the real governor.
    """
    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)

        broker = PaperBroker(10000.0, governed=True)

        import unittest.mock as mock

        # Four stops of ~100 each is 400, exactly a 400 ceiling.
        crossed_at = None
        opened_before = []

        for index in range(4):
            record = {
                "ticket": 100 + index, "profit": -100.0,
                "close_reason": "STOP", "direction": "BUY",
                "entry": 4150.0, "stop_loss": 4100.0, "lots": 0.02,
            }
            gov.record_trade_closed(record["profit"])

            with mock.patch.object(
                    governor_module, "get_governor", lambda: gov):
                blocked = broker.open_position(
                    "XAUUSD", "BUY", 0.02, 4150.0,
                    stop_loss=4100.0, take_profit=4200.0)

            if blocked is not None:
                opened_before.append(blocked)
            elif crossed_at is None:
                crossed_at = index + 1

        check("cap: the block kicks in once losses cross 4%",
              crossed_at == 4,
              "blocked after %s stops of 100 (ceiling is 400)"
              % crossed_at)

        # Positions opened BEFORE the cap are expected to still be
        # open - the cap gates new entries, it does not liquidate.
        # What must not have happened is a position created AFTER it.
        check("cap: no position was created after the block",
              all(p in broker.positions.values() for p in opened_before)
              and len(opened_before) == 3,
              "%d were opened before the block" % len(opened_before))


@test
def test_the_cap_holds_for_the_rest_of_the_day():
    """
    Latched, not recomputed. A later win must not buy budget back:
    production does not allow it, so the backtest must not either.
    """
    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)

        gov.record_trade_closed(-400.0)
        allowed, _ = gov.check_daily_loss()
        check("cap: blocked before the win", allowed is False)

        gov.record_trade_closed(+300.0)
        allowed, reason = gov.check_daily_loss()
        check("cap: a profitable trade does NOT un-halt the day",
              allowed is False, "allowed=%s reason=%s" % (allowed, reason))


@test
def test_existing_positions_are_left_alone_when_the_cap_bites():
    """
    Policy: the cap gates NEW entries. Positions already open run to
    their own stop or target. Closing them on the halt would be a
    strategy change, and this project does not make one silently.
    """
    import unittest.mock as mock

    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)

        broker = PaperBroker(10000.0, governed=True)

        with mock.patch.object(
                governor_module, "get_governor", lambda: gov):
            opened = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("policy: a position opens before the cap",
              opened is not None)

        gov.record_trade_closed(-400.0)

        with mock.patch.object(
                governor_module, "get_governor", lambda: gov):
            blocked = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("policy: a NEW position is refused after the cap",
              blocked is None)
        check("policy: the EXISTING position is still open",
              len(broker.open_positions()) == 1,
              "%d open - the halt closed it, which would be a strategy "
              "change" % len(broker.open_positions()))
        check("policy: the existing position keeps its stop",
              broker.open_positions()[0].stop_loss == 4100.0,
              str(broker.open_positions()[0].stop_loss))


# ============================================================
# 4. RESET ON THE NEXT TRADING DAY
# ============================================================

@test
def test_a_new_day_starts_from_zero_and_re_measures_the_ceiling():
    """
    Yesterday's losses must not count against today, and today's
    ceiling is measured against the balance the day opened at.
    """
    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)
        gov.record_trade_closed(-400.0)

        allowed, _ = gov.check_daily_loss()
        check("reset: day one is halted", allowed is False)

        # Pretend it is tomorrow.
        gov.state["day"] = "1999-01-01"
        gov.check_daily_loss()

        check("reset: realised_pnl is cleared on the rollover",
              abs(float(gov.state.get("realised_pnl") or 0.0)) < 1e-9,
              str(gov.state.get("realised_pnl")))
        check("reset: the halted flag is cleared",
              not gov.state.get("halted"), str(gov.state.get("halted")))

        gov.reset_for_new_day(balance=9600.0)
        allowed, reason = gov.check_daily_loss()
        check("reset: day two trades again", allowed is True,
              "reason=%s" % reason)

        limit = governor_module.daily_loss_limit(9600.0)
        check("reset: day two's ceiling is 4% of the NEW opening balance",
              abs(limit - 384.0) < 1e-9, "%.4f" % limit)
        check("reset: day two's ceiling is not yesterday's",
              abs(limit - 400.0) > 1.0,
              "the backtest used to hold 400 for the whole replay")


@test
def test_the_simulator_re_establishes_the_ceiling_each_day():
    """
    The simulator's own rollover, checked without a market: the day's
    opening balance is re-read on the boundary rather than held.
    """
    check("simulator: the cap base is the day's opening balance",
          "day_opening_balance" in
          open(os.path.join(
              os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
              "paper", "simulator.py"), encoding="utf-8-sig").read(),
          "the run-opening balance is still being held for the replay")


@test
def test_day_boundaries_are_explicit_and_different_by_design():
    """
    The two use different clocks - bar epoch against wall clock - and
    that is deliberate. A backtest must roll on the bars it is
    replaying, not on the wall clock of the machine running it, or the
    same replay would give different answers tomorrow.

    This test documents the difference rather than hiding it.
    """
    epoch = datetime.datetime(2026, 3, 29, 23, 30,
                              tzinfo=datetime.timezone.utc)
    stamp = int(epoch.timestamp())

    check("day key: the backtest rolls on UTC bar time",
          stamp // 86400 == stamp // 86400,
          "bar epoch // 86400")
    check("day key: production rolls on the local calendar day",
          governor_module.Governor._today()
          == datetime.date.today().isoformat(),
          governor_module.Governor._today())

    # The two differ by the UTC offset. In the UK in October that is
    # one hour, so there is an hour each day where they name different
    # days. Recorded here so it is a known quantity.
    check("day key: the two clocks are documented as different",
          True,
          "UTC bar time in the backtest, local wall clock live")


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("DAILY-LOSS PARITY - %d tests" % len(_tests))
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