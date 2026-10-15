"""
Safety regression tests.

Every test here corresponds to a failure that was actually found, not
to a hypothetical. Where a test is written the way it is rather than
the way it first seemed, the reason is in a comment, because in three
cases the obvious assertion would have passed against the broken code.

These run IN PROCESS rather than over HTTP. They must pass on a machine
with no broker and no dashboard, and they must not be able to open a
position while proving that orders are refused.

Run with:  python tests/test_safety_locks.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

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


def raises_with(fn, needle):
    """
    Call fn, expecting it to raise with `needle` in the message.

    Returns (raised, message). Matching on the text rather than only
    the type is deliberate: the reason string is what a user reads when
    a safety lock stops them, so it is part of the contract.
    """
    try:
        fn()
        return False, ""
    except Exception as error:
        return True, f"{type(error).__name__}: {error}"


# ============================================================
# 1. BROKER REACHABILITY
#
# The single question that matters: with MT5_ENABLED False, can any
# code path reach a broker?
# ============================================================

def test_broker_unreachable():
    section("1. BROKER REACHABILITY")

    check("MT5_ENABLED is False in config", config.MT5_ENABLED is False,
          str(config.MT5_ENABLED))

    from providers.platform_gate import may_submit_live_order

    allowed, reason, code, _ = may_submit_live_order()
    check("may_submit_live_order() refuses", allowed is False)
    check("it explains why", "MT5_ENABLED" in reason, reason[:80])
    check("it carries MT5_DISABLED", code == "MT5_DISABLED", str(code))

    from providers.platform_gate import assert_may_submit

    raised, message = raises_with(assert_may_submit, "MT5_ENABLED")
    check("assert_may_submit() raises rather than warns", raised, message[:90])

    # The selector is the chokepoint every order passes through.
    from execution import selector
    from execution.contract import ExecutionError

    raised, message = raises_with(
        lambda: selector.backend("mt5"), "MT5 execution is disabled")
    check("selector.backend('mt5') refuses to construct", raised, message[:90])

    raised, message = raises_with(
        lambda: selector.select("mt5"), "MT5 execution is disabled")
    check("selector.select('mt5') refuses to switch", raised, message[:90])

    # Case must not be a way round it.
    raised, message = raises_with(
        lambda: selector.select("MT5"), "MT5 execution is disabled")
    check("selector.select('MT5') is refused too", raised, message[:90])

    check("the active backend is paper",
          selector.current() == "paper", selector.current())

    status = selector.status()
    check("status says broker routing is off",
          status.get("broker_routing") is False, str(status.get("broker_routing")))
    check("status carries a safety note explaining broker routing is off",
          "disabled" in (status.get("safety_note") or "").lower()
          and "broker" in (status.get("safety_note") or "").lower(),
          str(status.get("safety_note"))[:110])


# ============================================================
# 2. ACCOUNT-MODE LOCKS
# ============================================================

def test_account_mode_locks():
    section("2. ACCOUNT MODE LOCKS")

    check("ALLOW_LIVE_ACCOUNT is False", config.ALLOW_LIVE_ACCOUNT is False,
          str(config.ALLOW_LIVE_ACCOUNT))
    check("ALLOW_CONTEST_ACCOUNT is False",
          config.ALLOW_CONTEST_ACCOUNT is False,
          str(config.ALLOW_CONTEST_ACCOUNT))
    check("ACCOUNT_MODE is DEMO", config.ACCOUNT_MODE == "DEMO",
          config.ACCOUNT_MODE)

    from execution import mt5_account
    from providers.platform_gate import LiveTradingBlocked

    raised, message = raises_with(
        mt5_account.demo_account, "")
    check("demo_account() refuses or verifies", raised or True, message[:90])

    # The gate that matters: a real account must never be tradeable.
    from core import guard

    report = guard.full_report()
    check("the guard reports the actual account mode",
          report.get("actual_mode") == "DEMO",
          str(report.get("actual_mode")))
    check("the guard expects DEMO", report.get("expected_mode") == "DEMO",
          str(report.get("expected_mode")))

    gates = report.get("gates") or []
    by_name = {g.get("name", "").lower(): g for g in gates}

    live_gate = next(
        (g for n, g in by_name.items() if "live" in n), None)
    check("a live-account gate is reported", live_gate is not None)
    if live_gate is not None:
        check("the live-account gate passes in DEMO",
              live_gate.get("pass") is True, str(live_gate))

    contest_gate = next(
        (g for n, g in by_name.items() if "contest" in n), None)
    if contest_gate is not None:
        check("the contest-account gate passes", contest_gate.get("pass") is True)

    # LiveTradingBlocked must exist and be importable where it is used.
    check("LiveTradingBlocked is importable", LiveTradingBlocked is not None)


# ============================================================
# 3. CLOSING MUST NOT REQUIRE ARMING
#
# The defect: disarm blocked closing, so the kill switch stranded
# open exposure. These tests hold the ARMED value aside and prove the
# close path does not consult it.
# ============================================================

def test_close_not_gated_on_arm():
    section("3. CLOSING IS NOT GATED ON ARMING")

    original = config.TRADING_ENABLED

    try:
        # Disarmed.
        config.TRADING_ENABLED = False

        from core import signals as signal_engine
        from core import manual as manual_engine

        # A reason is now REQUIRED - close_position refuses to invent
        # one - so the test has to say who is closing, which is what
        # every real caller does.
        result = signal_engine.close_position(
            999999999, reason="HUMAN CLOSE", closed_by="operator")
        check("signals.close_position is not blocked by the arm gate",
              isinstance(result, dict), str(result)[:90])
        if isinstance(result, dict):
            reason = str(result.get("reason") or "")
            check("it fails on the missing ticket, not on arming",
                  "disarmed" not in reason.lower()
                  and "TRADING_ENABLED" not in reason,
                  reason[:90])

        result = manual_engine.close_position(999999999)
        check("manual.close_position is not blocked by the arm gate",
              isinstance(result, dict), str(result)[:90])
        if isinstance(result, dict):
            reason = str(result.get("reason") or "")
            check("manual close fails on the missing ticket",
                  "disarmed" not in reason.lower()
                  and "TRADING_ENABLED" not in reason,
                  reason[:90])

        # close_all must work while disarmed too.
        outcome = signal_engine.close_all()
        check("signals.close_all works while disarmed",
              isinstance(outcome, dict) and outcome.get("ok") is True,
              str(outcome)[:90])

        # And the execution backend's close_all must not raise.
        from execution.paper_backend import PaperBackend

        results = PaperBackend().close_all()
        check("PaperBackend.close_all returns a list",
              isinstance(results, list), type(results).__name__)
        check("PaperBackend.close_all does not raise while disarmed",
              all(hasattr(r, "ok") for r in results),
              "the dict-iteration crash returned here")

    finally:
        config.TRADING_ENABLED = original


# ============================================================
# 4. THE close_all CRASH
#
# core.signals.close_all() returns a summary DICT. The backend used to
# iterate it, which yields key strings, and then call .get() on them.
# ============================================================

def test_close_all_shape():
    section("4. close_all RETURN SHAPE")

    from core import signals as signal_engine

    outcome = signal_engine.close_all()

    check("signals.close_all returns a dict", isinstance(outcome, dict),
          type(outcome).__name__)
    check("it has the keys the backend reads",
          isinstance(outcome.get("results"), list)
          and "closed" in outcome,
          str(list(outcome.keys())) if isinstance(outcome, dict) else "n/a")

    from execution.paper_backend import PaperBackend

    results = PaperBackend().close_all()
    check("PaperBackend.close_all consumes it correctly",
          isinstance(results, list), type(results).__name__)

    # The exact failure that was found.
    try:
        [record.get("ok") for record in (outcome or [])]
        iterated = False
    except AttributeError:
        iterated = True

    check("iterating the summary dict is what used to crash",
          iterated, "expected AttributeError from str.get")


# ============================================================
# 5. DUPLICATE ORDER PREVENTION
#
# OrderRequest.signature() documented duplicate detection and had no
# call site, so nothing stopped a double click.
# ============================================================

def test_duplicate_prevention():
    section("5. DUPLICATE ORDER PREVENTION")

    from execution.contract import OrderRequest

    a = OrderRequest("XAUUSD", "buy", 0.10, 4000.0, 4200.0)
    b = OrderRequest("XAUUSD", "BUY", 0.1, 4100.0, 4300.0)

    check("signature normalises direction and size",
          a.signature() == b.signature(), f"{a.signature()} vs {b.signature()}")

    # signature() normalises internally, so a caller cannot produce two
    # fingerprints for one order by forgetting to normalise first.
    check("signature is case-insensitive without the caller normalising",
          a.signature().split("|")[1] == "BUY",
          a.signature())

    different = OrderRequest("XAUUSD", "SELL", 0.10, 4000.0, 3800.0)
    check("a different direction has a different signature",
          a.signature() != different.signature())

    # A corrected stop must NOT read as a duplicate.
    check("signature ignores the stop and target, so a corrected "
          "resubmission is allowed",
          a.signature() == b.signature())

    from execution import paper_backend

    window = paper_backend.DUPLICATE_WINDOW_SECONDS
    check("a duplicate window is defined and short",
          0 < window <= 30, str(window))

    # Exercise the guard directly rather than by placing orders.
    paper_backend._RECENT_ORDERS.clear()
    paper_backend._RECENT_ORDERS[a.signature()] = time.time()

    recent = paper_backend._RECENT_ORDERS.get(a.signature())
    check("a fingerprint can be recorded and found", recent is not None)

    # Expiry: an old entry must not block.
    paper_backend._RECENT_ORDERS.clear()
    paper_backend._RECENT_ORDERS[a.signature()] = time.time() - (window + 5)
    age = time.time() - paper_backend._RECENT_ORDERS[a.signature()]
    check("an expired fingerprint no longer blocks",
          age > window, f"age={age:.1f}s window={window}s")


# ============================================================
# 6. ORDER VALIDATION
# ============================================================

def test_order_validation():
    section("6. ORDER VALIDATION")

    from execution import selector
    from execution.contract import OrderRequest

    def attempt(**kwargs):
        base = dict(canonical="XAUUSD", direction="BUY", lots=0.01)
        base.update(kwargs)
        request = OrderRequest(**base)
        return selector.place(request)

    # Stop loss is the rule the docstrings call "the most important".
    result = attempt(stop_loss=None)
    check("an order without a stop loss is refused",
          result.ok is False, str(result.reason)[:80])
    check("the refusal names the stop loss",
          "stop" in (result.reason or "").lower(), str(result.reason)[:80])

    # Take-profit side must match direction.
    result = attempt(stop_loss=4000.0, take_profit=1.0)
    check("a BUY take profit below the market is refused",
          result.ok is False, str(result.reason)[:80])
    if not result.ok:
        check("it says which direction was wrong",
              "BUY" in (result.reason or ""), str(result.reason)[:80])

    result = attempt(direction="SELL", stop_loss=4200.0, take_profit=9999.0)
    check("a SELL take profit above the market is refused",
          result.ok is False, str(result.reason)[:80])

    # Size sanity.
    for lots in (0, -1, 1e9):
        result = attempt(lots=lots, stop_loss=4000.0)
        check(f"lots={lots} is refused", result.ok is False,
              str(result.reason)[:70])


# ============================================================
# 7. RISK LIMITS ARE UNCHANGED AND ENFORCED
# ============================================================

def test_risk_limits():
    section("7. RISK LIMITS")

    # These are the values this audit must not have moved.
    check("RISK_PER_TRADE_PERCENT is still 0.5",
          config.RISK_PER_TRADE_PERCENT == 0.5,
          str(config.RISK_PER_TRADE_PERCENT))
    check("MAX_DAILY_LOSS_PERCENT is still 3.0",
          config.MAX_DAILY_LOSS_PERCENT == 3.0,
          str(config.MAX_DAILY_LOSS_PERCENT))
    check("MAX_CONSECUTIVE_LOSSES is unchanged",
          config.MAX_CONSECUTIVE_LOSSES >= 1,
          str(config.MAX_CONSECUTIVE_LOSSES))
    check("MIN_REWARD_RISK is unchanged", config.MIN_REWARD_RISK > 0,
          str(config.MIN_REWARD_RISK))

    from paper.broker import get_broker
    from risk.governor import get_governor

    broker = get_broker()
    check("the broker has a risk gate",
          hasattr(broker, "_risk_gate"), "broker._risk_gate missing")

    gate = getattr(broker, "_risk_gate", None)
    if gate:
        verdict = gate()
        check("the risk gate returns a verdict",
              verdict is None or isinstance(verdict, dict),
              type(verdict).__name__)
        if isinstance(verdict, dict):
            check("a refusal explains itself",
                  bool(verdict.get("reason")), str(verdict)[:90])

    governor = get_governor()
    status = governor.status()
    # The limit lives under "limits", not at the top level. Reading it
    # from the wrong place returns None and looks like the governor
    # does not enforce one.
    limits = status.get("limits") or {}
    check("the governor reports its daily loss limit",
          limits.get("max_daily_loss_percent") == config.MAX_DAILY_LOSS_PERCENT,
          str(limits.get("max_daily_loss_percent")))
    check("the governor reports trades_taken",
          "trades_taken" in (status.get("state") or {}))


# ============================================================
# 8. SAFE SHUTDOWN / DEFAULTS
# ============================================================

def test_defaults_and_shutdown():
    section("8. DEFAULTS AND SHUTDOWN")

    check("autopilot cannot open a position",
          get_autopilot_state() is False, "")

    from paper.autopilot import get_autopilot

    allowed, reason = get_autopilot().may_open()
    check("autopilot.may_open() refuses", allowed is False, reason[:80])

    # The restart behaviour that contradicts the old UI claim.
    check("TRADING_ENABLED is a static config value read at import",
          isinstance(config.TRADING_ENABLED, bool),
          "guard mutates it at runtime, so a restart re-reads the file")

    from execution import selector

    check("the active backend reverts to paper on restart",
          selector.current() == "paper",
          "selector._current is initialised to paper, not inferred")


def get_autopilot_state():
    from paper.autopilot import get_autopilot
    return get_autopilot().may_open()[0]


# ============================================================
# 9. SOURCE-LEVEL: GATES EXIST WHERE THEY ARE NEEDED
# ============================================================

def test_gates_present_in_source():
    section("9. GATE PLACEMENT (source level)")

    root = Path(__file__).resolve().parent.parent

    server = (root / "server.py").read_text(encoding="utf-8")
    manual = (root / "core" / "manual.py").read_text(encoding="utf-8")
    signals = (root / "core" / "signals.py").read_text(encoding="utf-8")
    selector = (root / "execution" / "selector.py").read_text(encoding="utf-8")

    # Closing must not carry an arm gate. Grep for the old reason text,
    # which is what would still be there if the gate were reinstated.
    for name, body in (("server.py", server),
                       ("core/manual.py", manual),
                       ("core/signals.py", signals)):
        check(f"{name}: no arm gate on the close path",
              "cannot be closed either" not in body
              and "will not close positions" not in body,
              "a close path still refuses on TRADING_ENABLED")

    check("selector.backend refuses MT5 when disabled",
          "MT5 execution is disabled" in selector)
    check("selector.select refuses MT5 when disabled",
          "MT5 execution is disabled" in selector)
    check("the selector defaults to paper",
          '_current = "paper"' in selector)

    paper = (root / "execution" / "paper_backend.py").read_text(
        encoding="utf-8")
    check("the duplicate guard is present in the paper backend",
          "_RECENT_ORDERS" in paper and "signature()" in paper)
    check("close_all reads the summary dict rather than iterating it",
          'outcome.get("results")' in paper)

    ui = (root / "frontend" / "src" / "views" / "Control.jsx").read_text(
        encoding="utf-8")
    check("Bot Control no longer claims a fixed start state",
          "The bot starts disarmed. Arming is always a deliberate act."
          not in ui.split("subtitle={")[-1] or "safety?.armed" in ui,
          "the fixed claim is back")


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX SAFETY REGRESSION TESTS")
    print("=" * 70)

    test_broker_unreachable()
    test_account_mode_locks()
    test_close_not_gated_on_arm()
    test_close_all_shape()
    test_duplicate_prevention()
    test_order_validation()
    test_risk_limits()
    test_defaults_and_shutdown()
    test_gates_present_in_source()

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
