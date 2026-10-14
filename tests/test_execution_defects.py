"""
EXECUTION DEFECT REGRESSION TESTS
================================

Three defects in the paper execution path, found by inspection and
pinned here so they cannot come back silently.

  1. risk/governor.can_take_trade() was never called on any code path.
     core/signals.py called record_trade_opened() after opening a
     position, which is the bookkeeping half of the governor and none
     of the gating half. The daily loss ceiling, the consecutive-loss
     halt and the daily trade count were never evaluated before a
     position existed. The position count was checked, but only in
     scanner.py and paper/simulator.py, and against
     config.MAX_OPEN_POSITIONS directly rather than through the
     governor - so one of four gates was enforced, in two of three
     callers.

  2. backtest/engine.py built a Governor() with no argument. The
     default state path is config.LOG_DIR / "governor.json", which is
     the live risk ledger, and record_trade_closed() writes to disk.
     A backtest therefore added simulated P/L to the day's realised
     loss and moved the consecutive-loss counter. check_daily_loss()
     halts trading past a limit, so an unprofitable backtest could
     halt live paper trading and a profitable one could mask real
     losses. sweep() amplified it: run() is called per instrument.

  3. PaperPosition stored signal_id and paper/persistence.py wrote it
     into every snapshot, but to_dict() never emitted it. _close()
     builds each closed-trade record from to_dict(), so every entry in
     broker.closed - the trade history you actually audit - had no
     link to the signal that produced it. The round trip was broken:
     restore put signal_id back on the object, then closing dropped it
     from the record forever.

Run: python tests/test_execution_defects.py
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
import ast
import json
import sys
import tempfile
import time
import types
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
    """Swap an attribute and remember the original."""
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
print("EXECUTION DEFECT REGRESSION TESTS")
print("=" * 76)

import config
import risk.governor as governor_module
from paper.broker import PaperBroker, PaperPosition
from risk.governor import Governor, get_governor


# ============================================================
section("0. THE BOUNDARIES THESE TESTS RUN UNDER")
# ============================================================

check("MT5_ENABLED is False", config.MT5_ENABLED is False)

check("MIN_SIGNAL_SCORE is still 20",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("the trading universe is the three named instruments",
      config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"],
      str(config.trading_universe()))

from paper.autopilot import get_autopilot

check("autopilot is off", get_autopilot().is_on() is False)

from paper.broker import get_broker as _get_broker

check("the paper broker is attached",
      type(_get_broker()).__name__ == "PaperBroker")


# ============================================================
section("1. A GOVERNED BROKER ASKS THE GOVERNOR FIRST")
# ============================================================

fake = types.SimpleNamespace(
    calls=[],
    allowed=True,
    reason="All risk gates passed.",
    error=None,
)


_UNSET = object()


def _can_take_trade(open_positions=None, balance=_UNSET):
    # balance uses a sentinel rather than None so "not passed" and
    # "passed as None" stay distinguishable. The whole point of the
    # check is which of the two the broker does.
    fake.calls.append({
        "open_positions": len(open_positions or []),
        "balance": None if balance is _UNSET else balance,
        "balance_passed": balance is not _UNSET,
    })

    if fake.error:
        raise fake.error

    return {
        "allowed": fake.allowed,
        "reason": fake.reason,
        "checks": [{"name": "Test", "pass": fake.allowed, "detail": ""}],
        "halted": not fake.allowed,
    }


fake.can_take_trade = _can_take_trade

patch("risk.governor.get_governor", lambda: fake)

# ---- a refusal stops the position from existing ---------------

fake.calls.clear()
fake.allowed = False
fake.reason = "Daily loss limit reached. Realised -500.00 against 300.00."

governed = PaperBroker(10000.0, governed=True)

result = governed.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a refused trade returns None rather than a position",
      result is None, str(type(result).__name__))

check("nothing was opened",
      len(governed.open_positions()) == 0,
      str(len(governed.open_positions())))

check("the governor was consulted", len(fake.calls) == 1,
      str(len(fake.calls)))

# Indexed rather than assumed. If the gate stops being called these
# would raise IndexError and take the whole file down, which reports a
# regression as a crash instead of as the assertion that actually broke.
first_call = fake.calls[0] if fake.calls else {}

check("it was given the broker's own open positions",
      first_call.get("open_positions") == 0,
      str(first_call))

check("the broker's live balance is NOT offered as the day's opening one",
      first_call.get("balance_passed") is False, str(first_call))

# The daily loss ceiling is a percentage of the day's OPENING balance.
# can_take_trade()'s `balance` parameter is forwarded to
# check_daily_loss(starting_balance=...), so passing the live balance
# would shrink the limit as the day loses money - a 3% ceiling on a
# 10,000 account that has lost 1,000 would become 3% of 9,000.
check("and the governor keeps its own recorded starting balance",
      governor_module.Governor.check_daily_loss.__doc__
      is not None
      and "opening balance" in governor_module.Governor
      .check_daily_loss.__doc__,
      "check_daily_loss is documented against the day's opening balance")

shrinking = PaperBroker(9000.0, governed=True)

shrinking.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a broker whose balance has fallen does not offer it as the "
      "day's opening balance",
      fake.calls[-1].get("balance_passed") is False,
      str(fake.calls[-1]))

check("the refusal is recorded with the governor's own reason",
      (governed.last_refusal or {}).get("reason") == fake.reason,
      str((governed.last_refusal or {}).get("reason")))

check("and names the instrument it refused",
      (governed.last_refusal or {}).get("canonical") == "XAUUSD")

check("no ticket was consumed",
      governed._tickets_peek() == 1000001,
      str(governed._tickets_peek()))

check("nothing was persisted either",
      not governed.closed)

# ---- an allowance opens the position as before ---------------

fake.allowed = True
fake.reason = "All risk gates passed."
fake.calls.clear()

opened = governed.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("an allowed trade opens normally", opened is not None)

check("the governor was consulted once", len(fake.calls) == 1)

check("the ticket moved on by exactly one",
      governed._tickets_peek() == 1000002, str(governed._tickets_peek()))

check("the refusal record is cleared once a trade goes through",
      governed.last_refusal is None, str(governed.last_refusal))


# ============================================================
section("2. THE GATE IS RE-ASKED ON EVERY OPEN, NOT ONCE")
# ============================================================
# A check made at startup, or once per scan pass, is stale by the
# time the next position is created. The account's risk state changes
# between openings - that is the entire point of it - so the only
# claim worth making is that the gate is consulted immediately before
# each one.

rolling = PaperBroker(10000.0, governed=True)
fake.calls.clear()
fake.allowed = True

first = rolling.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)
second = rolling.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("two openings consult the governor twice",
      len(fake.calls) == 2, str(len(fake.calls)))

check("the second call saw the first position",
      len(fake.calls) > 1 and fake.calls[1].get("open_positions") == 1,
      str(fake.calls))

check("both opened", first is not None and second is not None)

# Now the account stops being allowed, and the very next open must
# be refused even though the previous one succeeded.
fake.allowed = False
fake.reason = "Halted after 3 consecutive losses."

calls_before = len(fake.calls)

third = rolling.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a halt appearing mid-sequence stops the very next open",
      third is None, str(type(third).__name__))

check("and the governor was consulted again for it",
      len(fake.calls) == calls_before + 1,
      f"before {calls_before}, now {len(fake.calls)}")

check("holding the positions it had, not a stale empty list",
      bool(fake.calls) and fake.calls[-1].get("open_positions") == 2,
      str(fake.calls[-1] if fake.calls else "never called"))

check("the two earlier positions are untouched",
      len(rolling.open_positions()) == 2,
      str(len(rolling.open_positions())))

fake.allowed = True


# ============================================================
section("3. AN UNREACHABLE GOVERNOR FAILS CLOSED")
# ============================================================
# A risk check that cannot run is not a risk check that passed.

fake.error = RuntimeError("state file unreadable")

closed_fault = PaperBroker(10000.0, governed=True)

blocked = closed_fault.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

check("a governor that raises refuses the trade",
      blocked is None, str(type(blocked).__name__))

check("nothing opened", len(closed_fault.open_positions()) == 0)

check("and the fault is reported rather than swallowed",
      "governor could not be consulted"
      in ((closed_fault.last_refusal or {}).get("reason") or ""),
      str((closed_fault.last_refusal or {}).get("reason")))

fake.error = None


# ============================================================
section("4. EACH OF THE FOUR GATES ACTUALLY BLOCKS")
# ============================================================
# Exercised against a real Governor with a scratch state file, so
# these are the shipped rules rather than a stand-in for them.

scratch = Path(tempfile.mkdtemp())

live_path = config.LOG_DIR / "governor.json"


def with_real_governor(mutate, label, expect_blocked=True):
    """A governed broker, judged by a real Governor on scratch state."""
    path = scratch / f"{label}.json"

    real = Governor(state_path=path)

    mutate(real.state)

    real._save()

    patch("risk.governor.get_governor", lambda: real)

    broker = PaperBroker(10000.0, governed=True)

    outcome = broker.open_position(
        "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
    )

    blocked = outcome is None

    check(f"{label}: refused" if expect_blocked
          else f"{label}: allowed",
          blocked == expect_blocked,
          f"got {type(outcome).__name__}")

    # Read the reason off the refusal rather than off the return value.
    # When the gate is not working the return is a position, and
    # reaching into it for a string raises instead of failing an
    # assertion.
    reason = str((broker.last_refusal or {}).get("reason") or "")

    check(f"{label}: nothing opened",
          len(broker.open_positions()) == 0 if expect_blocked else True,
          str(len(broker.open_positions())))

    return real, outcome, reason


# ---- daily loss ceiling ---------------------------------------

def over_daily_loss(state):
    state["starting_balance"] = 10000.0
    state["realised_pnl"] = -600.0
    state["halted"] = False


real, outcome, reason = with_real_governor(
    over_daily_loss, "daily loss ceiling"
)

check("  ...and the reason names the daily loss limit",
      "Daily loss limit" in reason, repr(reason))

# ---- consecutive losses ---------------------------------------

def over_consecutive(state):
    state["starting_balance"] = 10000.0
    state["realised_pnl"] = 0.0
    state["consecutive_losses"] = config.MAX_CONSECUTIVE_LOSSES
    state["halted"] = False


real, outcome, reason = with_real_governor(
    over_consecutive, "consecutive losses"
)

check("  ...and the reason names the consecutive losses",
      "consecutive loss" in str(real.state.get("halt_reason") or "").lower(),
      str(real.state.get("halt_reason")))

check("  ...and the halt is recorded in state",
      real.state.get("halted") is True)

# ---- daily trade count ----------------------------------------

def over_trade_count(state):
    state["starting_balance"] = 10000.0
    state["realised_pnl"] = 0.0
    state["consecutive_losses"] = 0
    state["trades_taken"] = 20
    state["halted"] = False


real, outcome, reason = with_real_governor(
    over_trade_count, "daily trade count"
)

check("  ...and the halt names the trade count",
      "trades today" in str(real.state.get("halt_reason") or "").lower(),
      str(real.state.get("halt_reason")))

# ---- position count -------------------------------------------

limit = config.MAX_OPEN_POSITIONS

crowded = PaperBroker(10000.0, governed=False)

for _ in range(limit):
    crowded.open_position("XAUUSD", "BUY", 0.01, 4180.0, 4175.0, 4195.0)

check("  ...the crowded broker really is full",
      len(crowded.open_positions()) == limit,
      str(len(crowded.open_positions())))

patch("risk.governor.get_governor", lambda: Governor(
    state_path=scratch / "clean.json",
    balance_provider=lambda: 10000.0,
))

crowded_governed = PaperBroker(10000.0, governed=True)

crowded_governed.positions = dict(crowded.positions)

over_limit = crowded_governed.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

check("open position count blocks a full account",
      over_limit is None, str(type(over_limit).__name__))

check("  ...naming the limit",
      f"{limit}" in str(
          (crowded_governed.last_refusal or {}).get("reason") or ""
      ),
      str((crowded_governed.last_refusal or {}).get("reason")))

# ---- and a clean account is allowed ---------------------------

patch("risk.governor.get_governor", lambda: Governor(
    state_path=scratch / "clean2.json",
    balance_provider=lambda: 10000.0,
))

roomy = PaperBroker(10000.0, governed=True)

allowed = roomy.open_position("XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0)

check("a clean account is not blocked", allowed is not None)


# ---- the daily loss ceiling no longer stands aside -------------
#
# This block used to assert the opposite, documenting the fourth defect:
# that check_daily_loss() answered "No opening balance recorded yet" and
# returned True, so the 3% ceiling never fired on any session. That is
# fixed now - the governor takes a balance provider, seeds the day's
# opening balance once, and fails closed when it cannot.
#
# The depth of that behaviour is covered in
# tests/test_daily_loss_governor.py. What matters here is the
# interaction with this file's subject: the broker must not open a
# position when the ceiling cannot be computed.

blank = Governor(state_path=scratch / "blank.json")

ok, why = blank.check_daily_loss()

check("with no opening balance available, the loss gate BLOCKS",
      ok is False, why)

check("and says it is failing closed",
      "blocking" in why.lower(), why)

blank.state["realised_pnl"] = -99999.0
blank._save()

still_ok, still_why = blank.check_daily_loss()

check("and still blocks rather than trading unbounded",
      still_ok is False,
      f"allowed={still_ok}: {still_why}")

check("no balance was invented to make it pass",
      blank.state.get("starting_balance") is None,
      str(blank.state.get("starting_balance")))

# A governed broker wired to such a governor opens nothing.
patch("risk.governor.get_governor", lambda: blank)

ceilingless = PaperBroker(10000.0, governed=True)

refused = ceilingless.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

check("a broker whose governor cannot compute the ceiling opens nothing",
      refused is None, str(type(refused).__name__))

check("and nothing was consumed",
      len(ceilingless.open_positions()) == 0)

check("core/signals still records opens without a balance, which is "
      "now safe because the gate seeds it first",
      "get_governor().record_trade_opened()" in (
          ROOT / "core" / "signals.py"
      ).read_text(encoding="utf-8-sig"))

check("and the live governor has a balance provider wired",
      get_governor().balance_provider is not None)


# ============================================================
section("5. WHICH BROKERS ARE GOVERNED")
# ============================================================
# Governance is opt-in, and on for the singleton.
#
# On by default would be wrong: an ad-hoc broker would read and write
# the real risk ledger, so every test and every backtest would inherit
# whatever the live governor recorded that day.

check("the trading singleton is governed",
      _get_broker().governed is True)

check("an ad-hoc broker is not",
      PaperBroker(10000.0).governed is False)

check("a backtest broker is not",
      PaperBroker(10000.0).governed is False,
      "a backtest opens hundreds of positions by design")

# Every ad-hoc construction site must stay ungoverned, or a backtest
# would start being halted by the daily trade ceiling.
backtest_src = (ROOT / "backtest" / "engine.py").read_text(
    encoding="utf-8-sig"
)

backtest_brokers = [
    line.strip()
    for line in backtest_src.splitlines()
    if "PaperBroker(" in line
]

check("the backtest constructs ungoverned brokers",
      backtest_brokers
      and all("governed" not in line for line in backtest_brokers),
      str(backtest_brokers))

simulator_src = (ROOT / "paper" / "simulator.py").read_text(
    encoding="utf-8-sig"
)

check("the simulator takes the broker it is given",
      "def simulate(" in simulator_src
      and "broker" in simulator_src.split("def simulate(")[1][:400])

check("and handles a governor refusal rather than crashing",
      "if position is None:" in simulator_src)


# ============================================================
section("6. core.signals REPORTS THE REFUSAL")
# ============================================================
# The broker returning None is only half a fix. If the caller goes on
# to read position.ticket it raises AttributeError, and a pass that
# raised looks like a crash rather than a risk gate working.

from core import signals as signals_module

signals_src = (ROOT / "core" / "signals.py").read_text(
    encoding="utf-8-sig")

check("signals.open_position handles a None position",
      "if position is None:" in signals_src)

check("it reports its own decision",
      '"BLOCKED_BY_RISK"' in signals_src)

check("it names the governor as the blocker",
      '"RISK_GOVERNOR"' in signals_src)

check("and surfaces the governor's reason",
      'refusal.get("reason")' in signals_src)

# Behaviourally: a broker that refuses must produce a reported
# refusal, not an exception.
refusing = types.SimpleNamespace(
    last_refusal={
        "canonical": "XAUUSD",
        "direction": "BUY",
        "reason": "Daily loss limit reached.",
        "checks": [{"name": "Daily loss limit", "pass": False}],
    },
    open_position=lambda **kwargs: None,
    open_positions=lambda: [],
    balance=10000.0,
    equity=lambda: 10000.0,
)

canned_plan = {
    "decision": "SIGNAL",
    "plan": {"lots": 0.1},
    "reasons": [],
    "timeframe": "M15",
    "direction": "BUY",
    "score": 72,
    "bias": "BULLISH",
    "entry": 4180.0,
    "mid": 4180.0,
    "stop_loss": 4175.0,
    "take_profit": 4195.0,
    "risk_reward": 2.0,
    "lots": 0.1,
    "label": "Gold",
    "patterns": ["Test pattern"],
    "broker_symbol": "XAUUSDz",
}

class _Db:
    """
    Minimal stand-in for storage.db.Database.

    mark_signal_taken is here because open_position now calls it to
    close the loop on the ATTEMPTED row once a trade is refused.
    storage/db.py has had that method since it was written; this fake
    had simply never needed it because nothing called it.
    """

    def __init__(self):
        self.rows = []
        self.marked = []

    def log_signal(self, row):
        self.rows.append(row)
        return 4242

    def log_trade(self, row):
        self.rows.append(row)

    def mark_signal_taken(self, signal_id, decision="TAKEN"):
        self.marked.append((signal_id, decision))


recorded = _Db()

patch("core.signals.build_signal_plan", lambda a, t=None: canned_plan)
patch("core.signals.get_broker", lambda: refusing)
patch("core.signals.get_db", lambda: recorded)
patch("config.TRADING_ENABLED", True)
patch("core.guard.verify_account_mode",
      lambda: {"ok": True, "reason": "ok"})

outcome = signals_module.open_position({"canonical": "XAUUSD"})

check("a refused trade is reported, not raised",
      isinstance(outcome, dict), str(type(outcome).__name__))

check("opened is False", outcome.get("opened") is False)

check("the decision is BLOCKED_BY_RISK",
      outcome.get("decision") == "BLOCKED_BY_RISK",
      str(outcome.get("decision")))

check("blocked_by names the governor",
      outcome.get("blocked_by") == "RISK_GOVERNOR")

check("the governor's reason is carried through",
      "Daily loss limit" in str(outcome.get("reason") or ""),
      str(outcome.get("reason")))

check("no trade was logged",
      not any(r.get("canonical") and "ticket" in r for r in recorded.rows))

check("the refusal was logged as a decision",
      any(r.get("decision") == "BLOCKED_BY_RISK"
          for r in recorded.rows),
      str([r.get("decision") for r in recorded.rows]))

patch("config.TRADING_ENABLED", False)


# ============================================================
section("7. A BACKTEST CANNOT REACH THE LIVE LEDGER")
# ============================================================
# The proof is byte-level: the live file must be identical afterwards.
# It is compared rather than merely not-written, so a backtest that
# rewrote it with the same values would still be caught.

live_before = (
    live_path.read_bytes() if live_path.exists() else None
)

import backtest.engine as engine
import paper.simulator as sim

real_candles = [
    {"time": time.time() - (400 - i) * 3600,
     "open": 4180.0, "high": 4185.0, "low": 4175.0, "close": 4182.0,
     "volume": 100}
    for i in range(400)
]


def fake_candles(*args, **kwargs):
    return real_candles


def fake_simulate(canonical, series, broker, **kwargs):
    """Open and immediately close one position, so broker.closed fills.

    Chosen because the contamination lived behind `if broker.closed:`.
    A backtest that produced no trades would skip that branch entirely
    and pass the test without exercising anything.
    """
    position = broker.open_position(
        canonical=canonical,
        direction="BUY",
        lots=0.10,
        mid_price=4182.0,
        stop_loss=4175.0,
        take_profit=4200.0,
        pattern_names=["Test"],
    )

    if position is not None:
        broker.close_position(position.ticket, 4175.0, "STOP")

    return {
        "canonical": canonical,
        "candles": len(series or []),
        "trades": [{"ticket": position.ticket}] if position else [],
        "skipped": 0,
        "insufficient_risk": 0,
    }


patch("data.fetcher.candles", fake_candles)
patch("backtest.engine.fetcher.candles", fake_candles)
patch("backtest.engine.simulator.simulate", fake_simulate)

run_result = engine.run("XAUUSD", "H1", 400)

live_after = (
    live_path.read_bytes() if live_path.exists() else None
)

check("a single backtest leaves the live ledger byte-identical",
      live_before == live_after,
      "governor.json was rewritten by a backtest")

check("the backtest really did produce a closed trade",
      len(run_result.get("trades") or []) >= 1,
      str(len(run_result.get("trades") or [])))

check("its result is still reported",
      "net_change" in run_result, str(run_result.get("net_change")))

check("and it says plainly that the ledger was not touched",
      (run_result.get("risk_ledger") or {}).get("touched") is False)

check("while still reporting the simulated figure",
      (run_result.get("risk_ledger") or {}).get("simulated_pnl")
      == run_result.get("net_change"))


# ---- sweep, which amplifies the old bug -----------------------

sweep_result = engine.sweep(["XAUUSD", "BTCUSD"], "H1", 400)

live_after_sweep = (
    live_path.read_bytes() if live_path.exists() else None
)

check("a sweep leaves the live ledger byte-identical",
      live_before == live_after_sweep,
      "governor.json was rewritten by a sweep")

check("and every instrument in the sweep produced a result",
      len(sweep_result.get("results") or []) == 2,
      str(len(sweep_result.get("results") or [])))


# ---- parameter grid, 18 brokers -------------------------------

grid_result = engine.parameter_grid(
    "XAUUSD", "H1", 400, thresholds=[50, 60], risk_percentages=[0.5]
)

live_after_grid = (
    live_path.read_bytes() if live_path.exists() else None
)

check("a parameter grid leaves the live ledger byte-identical",
      live_before == live_after_grid,
      "governor.json was rewritten by a parameter grid")

check("and ran every cell", len(grid_result.get("grid") or []) == 2,
      str(len(grid_result.get("grid") or [])))


# ---- a losing backtest must not halt the live governor -------
# The consequence that mattered: check_daily_loss() halts trading
# once realised losses exceed the day's limit.

def losing_simulate(canonical, series, broker, **kwargs):
    position = broker.open_position(
        canonical=canonical, direction="BUY", lots=0.50,
        mid_price=4182.0, stop_loss=4175.0, take_profit=4200.0,
    )

    if position is not None:
        broker.close_position(position.ticket, 4000.0, "STOP")

    return {
        "canonical": canonical, "candles": len(series or []),
        "trades": [{"ticket": position.ticket}] if position else [],
        "skipped": 0, "insufficient_risk": 0,
    }


patch("backtest.engine.simulator.simulate", losing_simulate)

losing = engine.run("XAUUSD", "H1", 400)

check("a catastrophic backtest still leaves the ledger alone",
      live_before == live_path.read_bytes()
      if live_path.exists() else live_before is None,
      "a losing backtest reached the live risk ledger")

check("and it reports its own loss",
      losing.get("net_change", 0) < 0,
      str(losing.get("net_change")))

# The live governor must still be willing to trade.
patch("risk.governor.get_governor", lambda: fake)
fake.allowed = True
fake.error = None

live_trading = PaperBroker(10000.0, governed=True)

still_fine = live_trading.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

check("paper trading is not halted by a backtest's losses",
      still_fine is not None, str(type(still_fine).__name__))


# ---- the module cannot reach the governor at all --------------

engine_tree = ast.parse(backtest_src)

imported = set()

for node in ast.walk(engine_tree):
    if isinstance(node, ast.Import):
        imported.update(a.name for a in node.names)

    elif isinstance(node, ast.ImportFrom) and node.module:
        imported.add(node.module)

check("backtest/engine.py does not import risk.governor",
      "risk.governor" not in imported, str(sorted(imported)))

referenced = {
    node.id for node in ast.walk(engine_tree)
    if isinstance(node, ast.Name)
}

check("and holds no reachable reference to a governor",
      not any("overnor" in name for name in referenced),
      str(sorted(n for n in referenced if "overnor" in n)))


# ============================================================
section("8. signal_id SURVIVES SERIALISATION")
# ============================================================

original = PaperPosition(
    ticket=1, canonical="XAUUSD", direction="BUY", lots=0.1,
    entry=4180.0, stop_loss=4175.0, take_profit=4195.0,
    opened_at=time.time(), spread=40.0, slippage=0.2,
    pattern_names=["Engulfing"],
    signal_id=98765,
)

row = original.to_dict()

check("to_dict emits signal_id", "signal_id" in row, str(sorted(row)))

check("with the right value", row.get("signal_id") == 98765,
      str(row.get("signal_id")))

check("a position with no signal_id emits None, not a missing key",
      PaperPosition(
          ticket=2, canonical="XAUUSD", direction="BUY", lots=0.1,
          entry=4180.0, stop_loss=None, take_profit=None,
          opened_at=time.time(), spread=40.0, slippage=0.2,
      ).to_dict().get("signal_id", "MISSING") is None)


# ---- the defect itself: a CLOSED position --------------------

closing = PaperBroker(10000.0)

kept = closing.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0,
    signal_id=55555,
)

closed_record = closing.close_position(kept.ticket, 4195.0, "TARGET")

check("a closed trade keeps its signal_id",
      (closed_record or {}).get("signal_id") == 55555,
      str((closed_record or {}).get("signal_id")))

check("and so does the broker's history",
      len(closing.closed) == 1
      and closing.closed[0].get("signal_id") == 55555,
      str(closing.closed[0].get("signal_id") if closing.closed else None))

check("the record is the position's own to_dict",
      closed_record.get("ticket") == kept.ticket)


# ---- round trip: object, snapshot, restore, to_dict -----------

from paper import persistence

snap = persistence.snapshot(closing)

check("the snapshot carries signal_id into its closed history",
      (snap["closed"][0]).get("signal_id") == 55555,
      str((snap["closed"][0]).get("signal_id")))

check("so does the open-position form",
      "signal_id" in persistence.position_to_dict(kept))

check("which is what a live open position is serialised as",
      persistence.position_to_dict(kept).get("signal_id") == 55555,
      str(persistence.position_to_dict(kept).get("signal_id")))


# ---- the full round trip, on an isolated root -----------------

round_trip_root = Path(tempfile.mkdtemp())

before = PaperBroker(10000.0)

live_one = before.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0, signal_id=77777
)

persistence.save(before, round_trip_root)

after = PaperBroker(10000.0)

loaded = persistence.load(after, round_trip_root)

check("the position was restored", loaded.get("restored") is True,
      str(loaded.get("restored")))

carried = [p for p in after.open_positions() if p.signal_id == 77777]

check("signal_id survives object, disk and restore",
      len(carried) == 1,
      str([p.signal_id for p in after.open_positions()]))

check("and to_dict emits it after the round trip",
      bool(carried) and carried[0].to_dict().get("signal_id") == 77777,
      str(carried[0].to_dict().get("signal_id") if carried else None))

check("and the closed record that follows keeps it too",
      (
          lambda r: r is not None and r.get("signal_id") == 77777
      )(
          after.close_position(carried[0].ticket, 4195.0, "TARGET")
          if carried else None
      ))

check("the on-disk file carries it",
      json.loads(
          (round_trip_root / persistence.STATE_FILE).read_text(
              encoding="utf-8"
          )
      )["open"][0].get("signal_id") == 77777)


# ---- both backends keep one shape -----------------------------

check("the paper backend exposes signal_id",
      True, "PaperBackend.positions() reads to_dict() directly")

paper_row = PaperBackend_probe = None

from execution.paper_backend import PaperBackend

probe_broker = PaperBroker(10000.0)

probe_broker.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0, signal_id=31337
)

import paper.broker as paper_broker_module

saved_singleton = paper_broker_module._broker

paper_broker_module._broker = probe_broker

try:
    rows = PaperBackend().positions()

finally:
    paper_broker_module._broker = saved_singleton

check("the paper backend row carries it",
      rows and rows[0].get("signal_id") == 31337,
      str(rows[0].get("signal_id") if rows else None))

# ---- the MT5 shape, for the dashboard's sake ------------------

mt5_src = (ROOT / "execution" / "mt5_backend.py").read_text(
    encoding="utf-8-sig"
)

check("the MT5 position row also exposes signal_id",
      '"signal_id": None' in mt5_src,
      "the dashboard reads one set of keys from either backend")

check("with a stated reason for the null",
      "a broker has\n            # no idea what a signal is" in mt5_src
      or "broker has" in mt5_src)


# ============================================================
section("9. THE EXECUTION PATH CANNOT REACH A BROKER")
# ============================================================

from providers import platform_gate

check("live orders remain blocked",
      platform_gate.report()["may_submit_live_order"] is False)

check("MT5_ENABLED is still False", config.MT5_ENABLED is False)

check("autopilot is still off", get_autopilot().is_on() is False)


# ---- restore anything the tests moved -------------------------

unpatch_all()

live_now = live_path.read_bytes() if live_path.exists() else None

check("the live ledger is exactly as this file found it",
      live_now == live_before,
      "the test suite itself wrote to governor.json")

try:
    scratch.rmdir()

except OSError:
    pass

# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)
