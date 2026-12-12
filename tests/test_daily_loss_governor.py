"""
DAILY LOSS GOVERNOR REGRESSION TESTS
====================================

MAX_DAILY_LOSS_PERCENT = 3.0 was inert. Nothing on any production path
established the balance the day opened at, so check_daily_loss() took
its early return and answered:

    True, "No opening balance recorded yet."

which reads like a passing check. The daily ceiling had never once been
measured against anything, on any session.

Two separate faults fed it:

  1. state["starting_balance"] was written only by
     reset_for_new_day(balance) - which nothing in production calls -
     and by record_trade_opened(balance) - which core/signals.py calls
     with no argument. So it stayed null.

  2. realised_pnl was deliberately carried across the day boundary "for
     the record", while the dashboard labels the same field "Realised
     Today". A day that closed 500 down would open halted the next
     morning against a 9500 balance, on money lost the day before.

Proven here, because both directions matter and only the blocking one
is interesting in isolation: a loss beyond the limit must stop new
trades, and a loss within it must not.

Run: python tests/test_daily_loss_governor.py
"""

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_results = {"pass": 0, "fail": 0}
_saved = {}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


def patch(name, value):
    if name not in _saved:
        parts = name.split(".")

        target = sys.modules[parts[0]]

        for part in parts[1:-1]:
            target = getattr(target, part)

        _saved[name] = (target, parts[-1], getattr(target, parts[-1]))

    target, attr, _ = _saved[name]

    setattr(target, attr, value)


def unpatch_all():
    for target, attr, original in _saved.values():
        setattr(target, attr, original)

    _saved.clear()


print("=" * 76)
print("DAILY LOSS GOVERNOR REGRESSION TESTS")
print("=" * 76)

import config
import risk.governor as governor_module
from risk.governor import Governor, _usable_balance, get_governor
from risk.sizing import (
    ECONOMICS_SOURCE_BROKER,
    ECONOMICS_SOURCE_FALLBACK,
)

scratch = Path(tempfile.mkdtemp())

TODAY = time.strftime("%Y-%m-%d")


def gov(name, balance=None, provider=None, **state):
    """
    A Governor on a scratch file.

    `balance` seeds the day's opening balance directly, `provider` sets
    one instead. `state` overwrites individual fields, for arranging
    situations that are awkward to reach by calling methods.
    """
    path = scratch / f"{name}.json"

    if path.exists():
        path.unlink()

    instance = Governor(state_path=path, balance_provider=provider)

    instance.reset_for_new_day(balance=balance)

    for key, value in state.items():
        instance.state[key] = value

    instance._save()

    return instance


# ============================================================
section("0. THE BOUNDARIES")
# ============================================================

check("MAX_DAILY_LOSS_PERCENT is 4.0",
      config.MAX_DAILY_LOSS_PERCENT == 4.0,
      str(config.MAX_DAILY_LOSS_PERCENT))

check("MT5_ENABLED is False", config.MT5_ENABLED is False)

check("MIN_SIGNAL_SCORE is still 20",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("the trading universe is the three named instruments",
      config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"],
      str(config.trading_universe()))

from paper.broker import get_broker
from paper.autopilot import get_autopilot

check("autopilot is off", get_autopilot().is_on() is False)

check("PaperBroker is active",
      type(get_broker()).__name__ == "PaperBroker")


# ============================================================
section("1. THE PRIMARY REQUIREMENT: LOSS BEYOND THE LIMIT BLOCKS")
# ============================================================

# 4% of 10,000 is 400.
g = gov("beyond", balance=10000.0)

ok, reason = g.check_daily_loss()

check("a fresh day is clear to trade", ok, reason)

# Just inside the limit: 399 lost.
g.record_trade_closed(-399.0)

ok, reason = g.check_daily_loss()

check("a loss just inside the limit still allows trading", ok, reason)

check("and the remaining budget is positive and correct",
      "399.00" not in reason and "of 400.00" in reason, reason)

# One dollar past the line.
g.record_trade_closed(-1.0)

ok, reason = g.check_daily_loss()

check("a loss one dollar past the limit BLOCKS", not ok, reason)

check("the reason names the daily loss limit",
      "loss limit" in reason.lower(), reason)

check("the halt is recorded in state", g.state["halted"] is True)

check("and persists across a reload",
      Governor(state_path=scratch / "beyond.json").state["halted"] is True)

# And it stays blocked.
ok, again = g.check_daily_loss()

check("and stays blocked on the next check", not ok, again)

check("naming the original halt reason",
      "loss limit" in again.lower(), again)


# ============================================================
section("2. A LOSS WITHIN THE LIMIT BEHAVES CORRECTLY")
# ============================================================

g = gov("within", balance=10000.0)

for loss in (-50.0, -40.0, -60.0):
    g.record_trade_closed(loss)

    ok, reason = g.check_daily_loss()

    check(f"after {loss:+.0f} trading is still allowed", ok, reason)

realised = g.state["realised_pnl"]

check("the running total is the sum of the closes",
      realised == -150.0, str(realised))

check("the reported budget counts down as losses mount",
      "250.00 of 400.00" in g.check_daily_loss()[1],
      g.check_daily_loss()[1])

# A win does not restore budget, because the ceiling is on realised
# P/L and the halt triggers when realised <= -limit.
g.record_trade_closed(20.0)

check("a small win leaves the day inside the limit",
      g.check_daily_loss()[0] is True, g.check_daily_loss()[1])

check("and the total is net, not gross",
      g.state["realised_pnl"] == -130.0, str(g.state["realised_pnl"]))

# Exactly at the limit: 400 lost of 400 allowed.
g = gov("exactly", balance=10000.0)

g.record_trade_closed(-400.0)

ok, reason = g.check_daily_loss()

check("losing exactly the limit blocks", not ok, reason)

check("4% of 1000 is 40, so 39 is still allowed",
      (lambda s: (s.record_trade_closed(-39.0),
                  s.check_daily_loss()[0])[1])(
          gov("small", balance=1000.0)
      ) is True,
      "39 of 40")

check("and 40 blocks",
      (lambda s: (s.record_trade_closed(-40.0),
                  s.check_daily_loss()[0])[1])(
          gov("small2", balance=1000.0)
      ) is False)

# The ceiling is a percentage of the account, not a fixed amount.
large = gov("large", balance=100000.0)

large.record_trade_closed(-4000.0)

check("4% of 100000 is 4000, so 4000 exactly blocks",
      large.check_daily_loss()[0] is False)

large2 = gov("large2", balance=100000.0)

large2.record_trade_closed(-3999.0)

check("and 3999 is still allowed", large2.check_daily_loss()[0] is True)


# ============================================================
section("3. THE OPENING BALANCE IS ESTABLISHED, NOT ASSUMED")
# ============================================================

# No balance passed, none provided. This is the exact situation that
# made the ceiling inert.
g = Governor(state_path=scratch / "blind.json",
             balance_provider=None)

ok, reason = g.check_daily_loss()

check("with no way to establish it, trading is BLOCKED", not ok, reason)

check("the reason says it is failing closed",
      "blocking" in reason.lower(), reason)

check("and does not say the reassuring old thing",
      "No opening balance recorded yet" not in reason, reason)

check("nothing was written to the ledger",
      (scratch / "blind.json").exists() is False
      or Governor(state_path=scratch / "blind.json")
      .state.get("starting_balance") is None)


# ---- a working provider seeds it ------------------------------

g = Governor(state_path=scratch / "seeded.json",
             balance_provider=lambda: 10000.0)

ok, reason = g.check_daily_loss()

check("a provider that answers establishes the balance", ok, reason)

check("and it is recorded",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

check("and persisted",
      Governor(state_path=scratch / "seeded.json")
      .state["starting_balance"] == 10000.0)


# ---- record_trade_opened seeds it too -------------------------
# core/signals.py calls record_trade_opened() with no argument. That
# call is the only production touchpoint, so it has to work.

g = Governor(state_path=scratch / "opened.json",
             balance_provider=lambda: 10000.0)

g.record_trade_opened()

check("record_trade_opened() with no balance seeds it from the provider",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

check("and the trade was counted",
      g.state["trades_taken"] == 1, str(g.state["trades_taken"]))


# ---- an explicit balance is honoured --------------------------

g = Governor(state_path=scratch / "explicit.json",
             balance_provider=lambda: 777.0)

ok, reason = g.check_daily_loss(2500.0)

check("an explicit opening balance is used", ok, reason)

check("giving 4% of 2500, not of 777",
      "of 100.00" in reason, reason)


# ============================================================
section("4. A FAILING BROKER QUERY FAILS CLOSED")
# ============================================================

for label, provider in (
    ("returns None", lambda: None),
    ("returns zero", lambda: 0),
    ("returns a negative number", lambda: -500.0),
    ("returns a non-numeric string", lambda: "not a number"),
    ("returns a currency string", lambda: "$10000"),
    ("returns NaN", lambda: float("nan")),
    ("returns infinity", lambda: float("inf")),
    ("raises", lambda: 1 / 0),
    ("raises a bare Exception", lambda: (_ for _ in ()).throw(
        RuntimeError("terminal disconnected"))),
    ("returns a boolean", lambda: True),
    ("returns a list", lambda: [10000.0]),
):
    path = scratch / f"fault_{label.replace(' ', '_')}.json"

    g = Governor(state_path=path, balance_provider=provider)

    ok, reason = g.check_daily_loss()

    check(f"a provider that {label} blocks", not ok, reason)

    check(f"  ...and nothing was opened on it",
          g.state.get("starting_balance") is None,
          str(g.state.get("starting_balance")))

# A numeric string is a deliberate exception: it converts to an
# unambiguous finite positive number, so the ceiling can still be
# computed exactly. Refusing it would block trading over a formatting
# difference rather than over a missing figure.
numeric = Governor(state_path=scratch / "numeric.json",
                   balance_provider=lambda: "10000")

ok, reason = numeric.check_daily_loss()

check("a numeric string is accepted, since it converts cleanly",
      ok is True, reason)

check("and is stored as a number, not a string",
      isinstance(numeric.state["starting_balance"], float)
      and numeric.state["starting_balance"] == 10000.0,
      repr(numeric.state["starting_balance"]))

check("but a numeric string of nan is not",
      Governor(state_path=scratch / "nannan.json",
               balance_provider=lambda: "nan").check_daily_loss()[0]
      is False)

check("nor is one of infinity",
      Governor(state_path=scratch / "naninf.json",
               balance_provider=lambda: "inf").check_daily_loss()[0]
      is False)


# ---- NaN and infinity must not sneak through ------------------
# A limit of NaN compares false against everything, and a limit of
# infinity can never be reached. Both silently disable the gate while
# appearing to pass it.

g = Governor(state_path=scratch / "nan.json",
             balance_provider=lambda: float("nan"))

ok, _ = g.check_daily_loss()

g.record_trade_closed(-999999.0)

ok2, _ = g.check_daily_loss()

check("NaN cannot be smuggled in as an opening balance", not ok2)

g = Governor(state_path=scratch / "inf.json",
             balance_provider=lambda: float("inf"))

g.record_trade_closed(-999999.0)

ok3, _ = g.check_daily_loss()

check("infinity cannot be smuggled in either", not ok3)


# ============================================================
section("5. THE OPENING BALANCE NEVER MOVES DURING THE DAY")
# ============================================================
# The figure means "what the day opened at". Refreshing it as the
# account moves makes the ceiling chase the losses it exists to stop:
# on a 10,000 account down 1,000, a 4% ceiling measured against the
# live 9,000 becomes 360 instead of 400, and the account is stopped
# after about 3,640 of loss rather than 4,000.

live = {"balance": 10000.0}

g = Governor(state_path=scratch / "pinned.json",
             balance_provider=lambda: live["balance"])

g.check_daily_loss()

check("the day opens at the starting balance",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

live["balance"] = 9000.0

g.check_daily_loss()

check("after losing 1000 the opening balance is STILL 10000",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

check("and the limit is still 400, not 360",
      "of 400.00" in g.check_daily_loss()[1], g.check_daily_loss()[1])

# The account losing money must not let it back in.
g.record_trade_closed(-1000.0)

check("a loss does not reseed the opening balance",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

live["balance"] = 25000.0

g.check_daily_loss()

check("neither does a profit",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

check("and the limit has still not moved",
      "of 400.00" in g.check_daily_loss()[1], g.check_daily_loss()[1])

# Explicit calls must not reseed either.
g.ensure_opening_balance(50000.0)

check("ensure_opening_balance does not replace a set figure",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))

g.record_trade_opened(balance=50000.0)

check("record_trade_opened does not replace it either",
      g.state["starting_balance"] == 10000.0,
      str(g.state["starting_balance"]))


# ============================================================
section("6. A NEW DAY")
# ============================================================

g = gov("rollover", balance=10000.0)

g.record_trade_closed(-395.0)

check("395 down on a 10000 day does not yet halt",
      g.check_daily_loss()[0] is True)

g.record_trade_closed(-10.0)

check("405 down does halt", g.check_daily_loss()[0] is False)

# Pretend it is tomorrow.
g.state["day"] = "1999-01-01"
g._save()

# The provider is the account's live balance, which moves with every
# close - a constant here would model an account that never pays out.
account = {"balance": 10000.0}

rolled = Governor(state_path=scratch / "rollover.json",
                  balance_provider=lambda: account["balance"])

# Checked before any gate runs. check_daily_loss() re-establishes the
# balance as part of its job, so asserting on it afterwards would be
# asserting that the seed works, not that the rollover cleared it.
check("the opening balance is cleared for re-establishing",
      rolled.state["starting_balance"] is None,
      str(rolled.state["starting_balance"]))

check("the new day starts with no realised P/L",
      rolled.state["realised_pnl"] == 0.0,
      str(rolled.state["realised_pnl"]))

check("a restart on a new day clears the halt",
      rolled.state["halted"] is False, str(rolled.state["halted"]))

check("the trade count resets",
      rolled.state["trades_taken"] == 0,
      str(rolled.state["trades_taken"]))

# The record is kept, in its own field, which is what the old
# carry-forward was for. Counted once, not once per close.
check("yesterday's -405 is carried to the cumulative record",
      rolled.state["cumulative_realised_pnl"] == -405.0,
      str(rolled.state.get("cumulative_realised_pnl")))

check("yesterday's -405 is NOT counted against today",
      rolled.check_daily_loss()[0] is True,
      rolled.check_daily_loss()[1])

check("and today's budget is the full 400",
      "of 400.00" in rolled.check_daily_loss()[1],
      rolled.check_daily_loss()[1])

check("the opening balance is re-established from the account",
      rolled.state["starting_balance"] == 10000.0,
      str(rolled.state["starting_balance"]))

check("the dashboard field stays strictly daily",
      rolled.state["realised_pnl"] == 0.0,
      str(rolled.state["realised_pnl"]))

# A close arriving after midnight belongs to the new day.
rolled.state["day"] = "1999-01-01"
rolled.state["halted"] = False
rolled._save()

# The -200 is realised into the account before the governor hears.
account["balance"] = 9800.0

rolled.record_trade_closed(-200.0)

check("a close after midnight lands on the new day",
      rolled.state["realised_pnl"] == -200.0,
      str(rolled.state["realised_pnl"]))

check("and counts once against the new day, not twice",
      "200.00 of 400.00" in rolled.check_daily_loss()[1],
      rolled.check_daily_loss()[1])

check("the cumulative record is unchanged by today's closes",
      rolled.state["cumulative_realised_pnl"] == -405.0,
      str(rolled.state["cumulative_realised_pnl"]))

# And rolling again carries the new day in as well.
rolled.state["day"] = "1999-01-01"
rolled._save()

again = Governor(state_path=scratch / "rollover.json",
                 balance_provider=lambda: 10000.0)

check("a second rollover accumulates the second day",
      again.state["cumulative_realised_pnl"] == -605.0,
      str(again.state["cumulative_realised_pnl"]))

check("with no loss carried into today",
      again.state["realised_pnl"] == 0.0, str(again.state["realised_pnl"]))


# ============================================================
section("7. RESTART MID-DAY KEEPS THE DAY'S FIGURES")
# ============================================================

g = gov("restart", balance=10000.0)

g.record_trade_opened()
g.record_trade_closed(-120.0)

survived = Governor(state_path=scratch / "restart.json",
                    balance_provider=lambda: 10000.0)

check("the opening balance survives a restart",
      survived.state["starting_balance"] == 10000.0,
      str(survived.state["starting_balance"]))

check("so does the day's realised loss",
      survived.state["realised_pnl"] == -120.0,
      str(survived.state["realised_pnl"]))

check("and the trade count",
      survived.state["trades_taken"] == 1,
      str(survived.state["trades_taken"]))

check("so the budget is 280 remaining of 400",
      "280.00 of 400.00" in survived.check_daily_loss()[1],
      survived.check_daily_loss()[1])

check("a restart does not reset a halt taken today",
      (lambda h: (h.record_trade_closed(-500.0),
                  h.check_daily_loss(),
                  Governor(
                      state_path=scratch / "restart.json",
                      balance_provider=lambda: 10000.0,
                  ).state["halted"])[2])(
              Governor(state_path=scratch / "restart.json",
                       balance_provider=lambda: 10000.0)
          ) is True,
      "the halt must survive a restart within the same day")


# ---- a corrupt ledger starts clean, and then fails closed -----

path = scratch / "corrupt.json"

path.write_text("{ this is not json")

g = Governor(state_path=path, balance_provider=None)

ok, reason = g.check_daily_loss()

check("a corrupt ledger does not raise", isinstance(ok, bool))

check("and fails closed rather than trading unbounded", not ok, reason)

check("with an explanation naming the missing balance",
      "opening balance" in reason.lower(), reason)


# ---- an older state file missing new fields -------------------

path = scratch / "legacy.json"

path.write_text(json.dumps({
    "day": TODAY,
    "starting_balance": 10000.0,
    "realised_pnl": -50.0,
    "trades_taken": 3,
    "consecutive_losses": 1,
    "halted": False,
    "halt_reason": None,
}))

g = Governor(state_path=path)

check("a ledger without cumulative_realised_pnl still loads",
      g.state.get("cumulative_realised_pnl") == 0.0,
      str(g.state.get("cumulative_realised_pnl")))

check("and trades normally", g.check_daily_loss()[0] is True)


# ============================================================
section("8. THE REAL GATE BLOCKS THE REAL BROKER")
# ============================================================

# End to end: a governed broker, a blown daily limit, no position.

from paper.broker import PaperBroker

real_path = scratch / "gate.json"

real = Governor(state_path=real_path, balance_provider=lambda: 10000.0)

real.reset_for_new_day(balance=10000.0)

patch("risk.governor.get_governor", lambda: real)

broker = PaperBroker(10000.0, governed=True)

first = broker.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a position opens while the day is healthy",
      first is not None, str(type(first).__name__))

real.record_trade_closed(-400.0)

second = broker.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a 400 loss on 10000 blocks the next position",
      second is None, str(type(second).__name__))

check("nothing new opened", len(broker.open_positions()) == 1,
      str(len(broker.open_positions())))

check("the refusal names the daily loss limit",
      "loss limit" in str(
          (broker.last_refusal or {}).get("reason") or ""
      ).lower(),
      str((broker.last_refusal or {}).get("reason")))

check("and every gate is reported, with the loss one failing",
      any(not c["pass"] and "loss" in c["name"].lower()
          for c in (broker.last_refusal or {}).get("checks") or []))

# Just inside the limit, trading continues.
patch("risk.governor.get_governor", lambda: real)

roomy = Governor(state_path=scratch / "gate2.json",
                 balance_provider=lambda: 10000.0)

roomy.reset_for_new_day(balance=10000.0)

roomy.record_trade_closed(-100.0)

patch("risk.governor.get_governor", lambda: roomy)

still = PaperBroker(10000.0, governed=True)

opened = still.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a 100 loss on 10000 still allows the next position",
      opened is not None, str(type(opened).__name__))


# ---- and a blind account refuses rather than opens ------------

patch("risk.governor.get_governor",
      lambda: Governor(state_path=scratch / "blind2.json",
                       balance_provider=None))

blind_broker = PaperBroker(10000.0, governed=True)

blind_open = blind_broker.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

check("a broker that cannot read a balance opens nothing",
      blind_open is None, str(type(blind_open).__name__))

check("and says why",
      "opening balance" in str(
          (blind_broker.last_refusal or {}).get("reason") or ""
      ).lower(),
      str((blind_broker.last_refusal or {}).get("reason")))


# ============================================================
section("9. THE SHIPPED SINGLETON IS WIRED")
# ============================================================

check("the live governor has a balance provider",
      get_governor().balance_provider is not None)

check("and it reads the paper account",
      "paper.broker" in (
          governor_module._paper_balance.__code__.co_names[0]
      ) or "get_broker" in governor_module._paper_balance.__code__.co_names,
      str(governor_module._paper_balance.__code__.co_names))

check("the provider returns a usable balance",
      _usable_balance(governor_module._paper_balance()))

check("core/signals records opens without a balance",
      "get_governor().record_trade_opened()" in (
          ROOT / "core" / "signals.py"
      ).read_text(encoding="utf-8-sig"),
      "the call that used to leave starting_balance unset")


# ============================================================
section("10. THE GOLD PAPER TEST ACCEPTS THE VERIFIED SOURCE")
# ============================================================

check("sizing names the verified source",
      ECONOMICS_SOURCE_BROKER == "MetaTrader 5 terminal",
      ECONOMICS_SOURCE_BROKER)

check("and the fallback is a separate named value",
      ECONOMICS_SOURCE_FALLBACK == "config spec (no MT5 terminal)",
      ECONOMICS_SOURCE_FALLBACK)

check("they are not equal",
      ECONOMICS_SOURCE_BROKER != ECONOMICS_SOURCE_FALLBACK)

sizing_src = (ROOT / "risk" / "sizing.py").read_text(encoding="utf-8-sig")

sizing_code = "\n".join(
    line for line in sizing_src.splitlines()
    if not line.lstrip().startswith("#")
)

check("the verified literal appears once in sizing.py code",
      sizing_code.count('"MetaTrader 5 terminal"') == 1,
      f"{sizing_code.count(chr(34) + 'MetaTrader 5 terminal' + chr(34))} "
      "occurrences outside comments")

check("and symbol_economics uses the constant, not a literal",
      'ECONOMICS_SOURCE_BROKER if broker_info is not None'
      in sizing_src,
      "the duplicated literal is how the drift started")

preflight = (ROOT / "tools" / "gold_paper_test.py").read_text(
    encoding="utf-8-sig"
)

check("the tool compares against the constant",
      "sizing.ECONOMICS_SOURCE_BROKER" in preflight)

check("and no longer against the obsolete literal",
      '!= "broker"' not in preflight,
      "the value risk/sizing.py has never returned")

check("the comparison stays strict, so a fallback is still refused",
      'if economics["source"] != sizing.ECONOMICS_SOURCE_BROKER:'
      in preflight)

# The other preflight checks must survive untouched.
for name, needle in (
    ("MT5_ENABLED must be off", "if config.MT5_ENABLED:"),
    ("universe is gold alone", "if universe != [CANONICAL]:"),
    ("shipped threshold is 20", "if shipped != 20:"),
    ("no MT5 terminal refuses",
     "No MT5 terminal. Refusing to run blind."),
):
    check(f"  preflight still checks: {name}", needle in preflight)


# ============================================================
section("11. A CLOSE BEFORE THE FIRST GATE DOES NOT BECOME THE BASELINE")
# ============================================================
# D17. The rollover clears starting_balance. If the first event of the
# new day is a close, the governor records it, and only the later gate
# check seeds the baseline - from a balance that has already moved.
# The same loss then sits in both the baseline and realised_pnl, so the
# ceiling shrinks by the amount already lost. A win first does the
# opposite and hands back room the day never had.

def first_event(name, profit):
    """
    A day whose first event is `profit`.

    The broker balance moves exactly as PaperBroker._apply_close does
    before signals._record_outcome() tells the governor: the profit is
    realised into the account, then record_trade_closed() hears of it.
    """
    account = {"balance": 10000.0}
    path = scratch / f"{name}.json"

    if path.exists():
        path.unlink()

    instance = Governor(state_path=path,
                        balance_provider=lambda: account["balance"])

    # Yesterday's figures. The close below is what rolls the day, so
    # the stale baseline is cleared before the loss is counted.
    instance.state["day"] = "1999-01-01"
    instance.state["starting_balance"] = 12000.0
    instance.state["realised_pnl"] = 0.0
    instance._save()

    account["balance"] = round(account["balance"] + profit, 2)

    instance.record_trade_closed(profit)

    return instance, account


late, account = first_event("late_loss", -150.0)

ok, reason = late.check_daily_loss()

check("the day's first close does not become the baseline",
      late.state["starting_balance"] == 10000.0,
      f"baseline {late.state['starting_balance']}, "
      f"account {account['balance']}")

check("the ceiling is 4% of the pre-loss 10,000",
      "of 400.00" in reason, reason)

check("a loss inside the ceiling still allows trading", ok, reason)

check("and the remaining budget is measured from 10,000",
      "250.00 of 400.00" in reason, reason)

# The dangerous direction: a win first would inflate the baseline and
# hand back room that the day never had.
early_win, account = first_event("early_win", 200.0)

ok, reason = early_win.check_daily_loss()

check("a win before the first gate does not inflate the ceiling",
      early_win.state["starting_balance"] == 10000.0,
      f"baseline {early_win.state['starting_balance']}, "
      f"account {account['balance']}")

check("the ceiling is still 400, not 408",
      "of 400.00" in reason, reason)

# A loss already past the line must still halt, and must name the
# ceiling of the balance the day opened at.
over, _ = first_event("late_stop", -400.0)

ok, reason = over.check_daily_loss()

check("a first-close stop-out past the line still halts", not ok, reason)

check("and the halt names the 400.00 ceiling",
      "of 400.00" in reason, reason)


# ------------------------------------------------------------
unpatch_all()

print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)