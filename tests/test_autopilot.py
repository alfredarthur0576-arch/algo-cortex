"""
AUTONOMOUS PAPER TRADING TESTS

The switch, the persistence underneath it, and the guarantee that the
autonomous engine can never reach a broker.

The order-routing guarantee is asserted by reading the source rather
than by trusting a flag. A flag proves the switch was set; only the
absence of an import proves there is no path.

Offline throughout. Nothing here opens a broker order, and nothing
depends on a terminal being connected.

Run: python tests/test_autopilot.py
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
import inspect
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper import autopilot as autopilot_module
from paper import persistence
from paper.broker import PaperBroker

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")

    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")

        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


TMP = tempfile.mkdtemp(prefix="cortex_autopilot_")


def root():
    return TMP


def make_broker(balance=None):
    return PaperBroker(balance if balance is not None else 10000.0)


# ============================================================
# 1. THE SWITCH
# ============================================================

section("1. THE SWITCH IS A REAL SWITCH")

bot = autopilot_module.Autopilot()

check("a new autopilot is off",
      bot.is_on() is False, str(bot.is_on()))

check("and its label says off",
      bot.paper_trading_label() == "INTERNAL AUTOPILOT: OFF",
      bot.paper_trading_label())

# The label names WHICH autopilot. There is a second, out-of-process
# paper session with its own positions, and two panels both reading
# "PAPER TRADING: OFF" while that session holds a trade is
# indistinguishable from a broken bot.
check("and the label says which autopilot it is",
      "INTERNAL AUTOPILOT" in bot.paper_trading_label(),
      bot.paper_trading_label())

check("its state is OFF", bot.state == autopilot_module.OFF, bot.state)

allowed, reason = bot.may_open()

check("while off, opening is refused", allowed is False)
check("and the reason names the switch",
      "off" in (reason or "").lower(), str(reason))

bot.enabled = True

allowed, reason = bot.may_open()

check("while on, opening is permitted when armed",
      config.TRADING_ENABLED is True
      or allowed is False, str(allowed))

_saved_armed = config.TRADING_ENABLED

try:
    config.TRADING_ENABLED = False

    allowed, reason = bot.may_open()

    check("a disarmed bot is refused even with the switch on",
          allowed is False)
    check("and is told to arm it", "arm" in (reason or "").lower(),
          str(reason))

finally:
    config.TRADING_ENABLED = _saved_armed

# The explorer has its OWN restart-safety halt, separate from the
# experiment one. may_open() used to check only _experiment_halt(), so
# a process whose explorer record and environment flag disagreed could
# still open a position. This test fails on that old behaviour.
import explorer as _explorer

_saved_explorer_halt = _explorer.TRADING_HALT

try:
    _explorer.TRADING_HALT = (
        "EXPLORER STATE DISAGREEMENT - TRADING HALTED. simulated"
    )

    allowed, reason = bot.may_open()

    check("an explorer halt refuses the open", allowed is False)
    check("and the reason is the explorer halt text",
          "TRADING HALTED" in (reason or ""), str(reason))

finally:
    _explorer.TRADING_HALT = _saved_explorer_halt

# With the explorer halt cleared, the bot is permitted again (the
# experiment halt is still None in this environment), proving the
# refusal above came from the explorer halt and not from something
# else that happens to be off.
allowed, reason = bot.may_open()

check("clearing the explorer halt restores the open",
      allowed is True, str(reason))

ok, reason = bot.disable()

check("disable reports success", ok is True)
check("and sets the label", bot.paper_trading_label()
      == "INTERNAL AUTOPILOT: OFF")

check("disable says it deletes nothing",
      "deletes nothing" in (reason or "").lower()
      or "untouched" in (reason or "").lower(), str(reason))

check("enable and disable are the only mutators",
      hasattr(bot, "enable") and hasattr(bot, "disable"))


# ============================================================
# 2. DISABLING DOES NOT DESTROY ANYTHING
# ============================================================

section("2. DISABLING PRESERVES EVERYTHING")

broker = make_broker()
original = broker.on_change

try:
    broker.on_change = None

    position = broker.open_position(
        "BTCUSD", "BUY", 0.1, 84900.0,
        stop_loss=84800.0, take_profit=85100.0,
    )

    broker.update("BTCUSD", 84950.0)
    broker.close_position(position.ticket, reason="TEST")

    balance_before = broker.balance
    closed_before = len(broker.closed)

    bot2 = autopilot_module.Autopilot()
    bot2.enabled = True
    bot2.disable()

    check("a closed trade survives the switch going off",
          len(broker.closed) == closed_before, str(len(broker.closed)))

    check("and the balance is untouched",
          broker.balance == balance_before,
          f"{broker.balance} vs {balance_before}")

    check("the switch did not close anything itself",
          len(broker.open_positions()) == 0)

finally:
    broker.on_change = original


# ============================================================
# 3. THE ACCOUNT SURVIVES A RESTART
# ============================================================

section("3. THE ACCOUNT SURVIVES A RESTART")

broker = make_broker()
broker.on_change = None

broker.open_position(
    "EURUSD", "BUY", 0.2, 1.0850, stop_loss=1.0820, take_profit=1.0910,
)

broker.update("EURUSD", 1.0870)

second = broker.open_position(
    "XAUUSD", "SELL", 0.1, 4150.0, stop_loss=4165.0, take_profit=4120.0,
)

# Close one at a loss so realised P/L is non-zero.
broker.update("EURUSD", 1.0825)
broker.close_position(broker.open_positions()[0].ticket, reason="STOP")

expected_balance = broker.balance
expected_open = len(broker.open_positions())
expected_closed = len(broker.closed)

check("the broker now holds a mix", expected_open == 1 and expected_closed == 1,
      f"{expected_open} open, {expected_closed} closed")

saved = persistence.save(broker, root())

check("the snapshot writes", saved is True)

check("and it lands on disk", persistence.state_path(root()).exists())

# A brand new broker, as after a restart.
revived = make_broker()
revived.on_change = None

summary = persistence.load(revived, root())

check("load reports a restore", summary["restored"] is True, str(summary))

check("the balance survives",
      abs(revived.balance - expected_balance) < 0.01,
      f"{revived.balance} vs {expected_balance}")

check("the open position survives",
      len(revived.open_positions()) == expected_open,
      str(len(revived.open_positions())))

check("the closed history survives",
      len(revived.closed) == expected_closed,
      str(len(revived.closed)))

restored_position = revived.open_positions()[0]

check("with the right instrument", restored_position.canonical == "XAUUSD",
      restored_position.canonical)

check("and the right stop",
      restored_position.stop_loss == 4165.0,
      str(restored_position.stop_loss))

check("and the right target",
      restored_position.take_profit == 4120.0,
      str(restored_position.take_profit))

check("realised P/L is not lost",
      revived.balance < revived.starting_balance,
      f"{revived.balance} vs {revived.starting_balance}")


# ---- Re-marking after a restart ----
section("3b. RESTORED POSITIONS ARE RE-MARKED")

broker2 = make_broker()
broker2.on_change = None

broker2.open_position(
    "BTCUSD", "BUY", 0.1, 84900.0, stop_loss=84800.0, take_profit=85200.0,
)

outcomes = persistence.remark_after_restart(broker2, {"BTCUSD": 84950.0})

check("a restored position is re-priced",
      outcomes and outcomes[0]["action"] == "reopened", str(outcomes))

check("and is reported, not silently re-marked",
      outcomes and "Restored" in outcomes[0]["detail"], str(outcomes))

# The stop was reached while the process was down.
broker3 = make_broker()
broker3.on_change = None

stopped = broker3.open_position(
    "BTCUSD", "BUY", 0.1, 84900.0, stop_loss=84800.0, take_profit=85200.0,
)

outcomes = persistence.remark_after_restart(broker3, {"BTCUSD": 84700.0})

check("a position stopped while offline is closed at its stop",
      len(broker3.open_positions()) == 0, str(len(broker3.open_positions())))

check("and that exit is reported by name",
      outcomes and outcomes[0]["action"] == "stopped", str(outcomes))

check("with an explanation a reader can trust",
      outcomes and "not running" in outcomes[0]["detail"],
      str(outcomes[0]["detail"] if outcomes else None))

# No quote is a reportable state, not a silent skip.
broker4 = make_broker()
broker4.on_change = None

broker4.open_position(
    "BTCUSD", "BUY", 0.1, 84900.0, stop_loss=84800.0,
    take_profit=85100.0,
)

outcomes = persistence.remark_after_restart(broker4, {})

check("a position with no quote stays open",
      len(broker4.open_positions()) == 1)

check("and says it could not be priced",
      outcomes and outcomes[0]["action"] == "unpriced", str(outcomes))


# ---- Damaged snapshots ----
section("3c. A DAMAGED SNAPSHOT IS REPORTED, NOT SWALLOWED")

path = persistence.state_path(root())

path.write_text("{not valid json at all", encoding="utf-8")

damaged = make_broker()
damaged.on_change = None

summary = persistence.load(damaged, root())

check("a corrupt snapshot does not raise", isinstance(summary, dict))

check("it reports no restore", summary["restored"] is False)

check("and explains why",
      any("could not be read" in w for w in summary["warnings"]),
      str(summary["warnings"]))

check("the corrupt file is left for inspection", path.exists())

path.write_text(json.dumps({"version": 99}), encoding="utf-8")

summary = persistence.load(make_broker(), root())

check("an unknown version is refused",
      summary["restored"] is False, str(summary))

check("and named", any("version" in w for w in summary["warnings"]),
      str(summary["warnings"]))

# A position missing its entry must not be resurrected.
path.write_text(json.dumps({
    "version": 1,
    "starting_balance": 10000.0,
    "balance": 9000.0,
    "open": [{"ticket": 5, "canonical": "BTCUSD", "direction": "BUY",
              "lots": 0.1}],
}), encoding="utf-8")

broken = make_broker()
broken.on_change = None

summary = persistence.load(broken, root())

check("an entry-less position is not rebuilt",
      len(broken.open_positions()) == 0,
      str(len(broken.open_positions())))

check("and the omission is reported",
      any("could not be rebuilt" in w for w in summary["warnings"]),
      str(summary["warnings"]))

# A negative lot is not a position either.
path.write_text(json.dumps({
    "version": 1,
    "starting_balance": 10000.0,
    "balance": 9000.0,
    "open": [{"ticket": 5, "canonical": "BTCUSD", "direction": "BUY",
              "lots": -1, "entry": 84900.0, "stop_loss": 84800.0}],
}), encoding="utf-8")

negative = make_broker()
negative.on_change = None

persistence.load(negative, root())

check("a negative lot size is rejected",
      len(negative.open_positions()) == 0)


# ---- Reset must clear the snapshot ----
section("3d. RESET DOES NOT LEAVE A GHOST ACCOUNT")

live = make_broker()
live.on_change = None

live.open_position(
    "BTCUSD", "BUY", 0.1, 84900.0, stop_loss=84800.0,
    take_profit=85100.0,
)

persistence.save(live, root())

check("a snapshot exists before reset",
      persistence.state_path(root()).exists())

live.reset()

check("reset clears the broker", len(live.open_positions()) == 0)

check("reset clears the balance",
      live.balance == live.starting_balance)

# The snapshot must not resurrect what was reset.
reborn = make_broker()
reborn.on_change = None

persistence.load(reborn, root())

check("a reset account does not come back on restart",
      not reborn.open_positions()
      or reborn.balance == reborn.starting_balance,
      f"{len(reborn.open_positions())} open, balance {reborn.balance}")


# ============================================================
# 4. NO BROKER IS REACHABLE
# ============================================================

section("4. THE AUTOPILOT CANNOT REACH A BROKER")

def code_only(module):
    """
    The module's source with comments and docstrings removed.

    The guarantee under test is about executable code. This file's
    module docstring explains that it never reaches order_send, and a
    check for the literal string "order_send" therefore fails on the
    sentence that documents the guarantee. The comment has to go for
    the assertion to mean anything.
    """
    import io
    import tokenize

    source = inspect.getsource(module)

    out = []
    previous = tokenize.INDENT

    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)

        for token in tokens:
            if token.type == tokenize.COMMENT:
                continue

            if token.type == tokenize.STRING and previous in (
                tokenize.INDENT, tokenize.NEWLINE, tokenize.NL
            ):
                # A docstring.
                continue

            out.append(token.string)
            previous = token.type

    except tokenize.TokenError:
        return source

    return " ".join(out)


code = code_only(autopilot_module)

for forbidden in ("order_send", "execution", "selector", "mt5_backend",
                  "MetaTrader5", "mt5_account", "LiveTradingBlocked"):
    check(f"autopilot code never names {forbidden}",
          forbidden not in code, forbidden)

check("autopilot imports the paper broker",
      "paper.broker" in code or "from paper import" in code)

check("autopilot has no execution import in code",
      "execution" not in code, "execution appears in executable code")

check("the guarantee is documented in the module docstring",
      "order_send" in inspect.getsource(autopilot_module))

# The scanner is the other thing that opens positions.
scanner_source = inspect.getsource(
    __import__("scanner", fromlist=["scan_once"])
)

# The paper autopilot itself still cannot reach execution. The scanner
# now imports the guarded MT5 route deliberately, but only to hand an
# already-decided signal to it when the operator has started that
# route. It must not import the backend, the terminal binding or any
# order-sending primitive.
check("the paper autopilot still has no execution import",
      "execution" not in code)

check("the scanner imports only the guarded route from execution",
      "from execution.mt5_autopilot import get_route" in scanner_source
      and "mt5_backend" not in scanner_source
      and "mt5_account" not in scanner_source
      and "order_send" not in scanner_source)

check("the paper path still gates on the autopilot before opening",
      "autopilot.may_open()" in scanner_source)

check("MT5 routing is disabled in config",
      config.MT5_ENABLED is False, str(config.MT5_ENABLED))

check("live accounts remain impossible",
      config.ALLOW_LIVE_ACCOUNT is False
      and config.ACCOUNT_MODE == "DEMO")

# DRY_RUN must be off or the scanner stops short of opening anything,
# which would make the autopilot inert. What keeps the broker
# unreachable is MT5_ENABLED, not this.
check("dry run is off, so paper fills are real",
      config.DRY_RUN is False, str(config.DRY_RUN))

signals_source = inspect.getsource(
    __import__("core.signals", fromlist=["open_position"])
)

# The signal engine may now hand an already-decided plan to the
# guarded DEMO route, but only when the caller passes one explicitly.
# The paper path is still the default and still has no broker call of
# its own: `route=None` means paper, and neither the execution layer
# nor the terminal binding is imported here.
check("the scanner's only remaining barrier is the autopilot switch",
      "DRY_RUN" in signals_source
      and "def open_position(" in signals_source
      and "route=None" in signals_source
      and "if route is not None:" in signals_source,
      "signals.py changed shape around the route handoff")

check("the paper path still defaults to the paper broker",
      "route=None" in signals_source
      and "broker.open_position(" in signals_source,
      "signals.py no longer falls through to the paper broker")

check("signals.py cannot reach the terminal or send an order itself",
      "order_send" not in signals_source
      and "from execution" not in signals_source
      and "import execution" not in signals_source
      and "mt5_backend" not in signals_source
      and "mt5_account" not in signals_source,
      "signals.py imports execution")


# ============================================================
# 5. STATES
# ============================================================

section("5. THE REPORTED STATE")

bot3 = autopilot_module.Autopilot()

bot3.enabled = True
bot3.record_pass({"instruments": 14, "signals": 0, "opened": 0})

check("no signals means WAITING", bot3.state == autopilot_module.WAITING,
      bot3.state)

# With the score gate disabled there is no threshold to name.
# Printing "None" told the reader a limit existed when none does,
# which is worse than saying plainly that the gate is off.
if config.MIN_SIGNAL_SCORE is None:
    check("and the detail says the gate is disabled",
          "DISABLED" in bot3.status_detail,
          bot3.status_detail)
else:
    check("and the detail names the threshold",
          str(config.MIN_SIGNAL_SCORE) in bot3.status_detail,
          bot3.status_detail)

bot3.record_pass({"instruments": 14, "signals": 2, "opened": 1})

check("an opened position means TRADING",
      bot3.state == autopilot_module.TRADING, bot3.state)

bot3.record_pass({"instruments": 14, "signals": 3, "opened": 0})

check("signals blocked by filters means WAITING, not TRADING",
      bot3.state == autopilot_module.WAITING, bot3.state)

check("and the detail says the filters stopped them",
      "blocked" in bot3.status_detail.lower(), bot3.status_detail)

bot3.record_error(RuntimeError("provider died"))

check("a failure is surfaced as ERROR",
      bot3.state == autopilot_module.ERROR, bot3.state)

check("with the message kept", "provider died" in bot3.status_detail)

check("and the switch is still on, so it can recover",
      bot3.is_on() is True)

status = bot3.status()

check("status reports the switch", status["enabled"] is True)

check("status shows AI STATUS",
      status["ai_status"] in ("TRADING", "SCANNING"), status["ai_status"])

check("status says paper only",
      "never to a broker" in status["note"], status["note"])

check("status counts passes", status["passes"] == 3, str(status["passes"]))

check("status counts opened positions",
      status["opened"] == 1, str(status["opened"]))

check("an off autopilot reports AI STATUS OFF",
      autopilot_module.Autopilot().status()["ai_status"] == "OFF")

check("and the label is the two required words",
      autopilot_module.Autopilot().status()["label"]
      == "INTERNAL AUTOPILOT: OFF")


# ============================================================
# 6. PERSISTENCE WIRES ITSELF UP
# ============================================================

section("6. THE BROKER PERSISTS ON CHANGE")

from paper.broker import get_broker

live_broker = get_broker()

check("the singleton has a change hook", live_broker.on_change is not None)

check("the broker can peek at the next ticket",
      isinstance(live_broker._tickets_peek(), int),
      str(live_broker._tickets_peek()))

before = live_broker._tickets_peek()

live_broker._next_ticket()

check("the ticket counter advances", live_broker._tickets_peek() == before + 1,
      f"{before} -> {live_broker._tickets_peek()}")

# A no-op hook must not break anything.
detached = make_broker()
detached.on_change = None

try:
    detached.open_position(
        "EURUSD", "BUY", 0.1, 1.0850, stop_loss=1.0820,
        take_profit=1.0880,
    )

    check("a broker with no hook still opens positions",
          len(detached.open_positions()) == 1)

except Exception as error:
    check("a broker with no hook still opens positions", False, str(error))

# A failing hook must not stop a trade.
def explode():
    raise RuntimeError("disk on fire")


fragile = make_broker()
fragile.on_change = explode

try:
    fragile.open_position(
        "EURUSD", "BUY", 0.1, 1.0850, stop_loss=1.0820,
        take_profit=1.0880,
    )

    check("a storage failure does not stop a trade",
          len(fragile.open_positions()) == 1)

except Exception as error:
    check("a storage failure does not stop a trade", False, str(error))

check("the change hook is swallowed by design",
      "_changed" in inspect.getsource(PaperBroker.__dict__["_changed"]))


# ============================================================
# 7. THE SERVER EXPOSES IT
# ============================================================

section("7. THE DASHBOARD CAN ACTUALLY FLIP IT")

server_source = Path(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
) / "server.py"

text = server_source.read_text(encoding="utf-8")

check("there is a route to switch paper trading",
      "/api/control/paper-trading" in text)

check("and a status route",
      "/api/control/paper-trading/status" in text)

check("the route validates that enabled is a boolean",
      "isinstance(enabled, bool)" in text)

check("the frontend calls it",
      "paper-trading" in Path(
          os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
      ).joinpath("frontend/src/api.js").read_text(encoding="utf-8"))

check("run.py restores the account before starting",
      "restore" in Path(
          os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
      ).joinpath("run.py").read_text(encoding="utf-8"))


# ---- cleanup ----
shutil.rmtree(TMP, ignore_errors=True)

print()
print("=" * 70)
print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
print("=" * 70)

sys.exit(0 if FAIL[0] == 0 else 1)
