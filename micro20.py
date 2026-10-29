"""
MICRO_20 PROFILE - a 20.00 USD paper book, in its own process
=============================================================

WHAT THIS IS
------------
A second paper account, deliberately kept apart from the live book:

    balance      20.00 USD, its own starting balance
    size         0.01 lots, fixed (the broker's minimum)
    stop         10 pips, fixed (about 1.07 USD on gold)
    risk cap     MIN_LOT_RISK refuses a plan whose stop-loss risk is
                 more than 25% of equity (5.00 USD at the start)
    run label    MICRO_20_<YYYY-MM-DD>, stamped at OPEN and persisted
    book         data/micro20/paper_account.json
    state        data/micro20/micro20_state.json
    database     data/micro20/algo_cortex.db
    dashboard    127.0.0.1:8010

The arithmetic behind those numbers is in docs/HANDOFF.md section 0q:
at 0.01 lots the recorded stops risked 18.5%-59.3% of 20.00, so the
profile was approved with a 10-pip stop instead, and a 25% ceiling on
what a single plan may risk.

WHAT IT NEVER DOES
------------------
    MT5_ENABLED stays False.        ALLOW_LIVE_ACCOUNT stays False.
    The 3.0% daily loss limit stays. RISK_PER_TRADE stays untouched.
    Every trade carries a stop loss AND a take profit.
    No strategy gate is relaxed and no threshold is lowered.

WHY IT IS A SEPARATE PROCESS
----------------------------
A flag on the live process would share its balance, its governor and
its ledger with an account that is supposed to be 20.00. The profile is
therefore selected by environment at process start:

    ALGOCORTEX_PROFILE=MICRO_20
    ALGOCORTEX_DATA_ROOT=<its data dir>
    ALGOCORTEX_DB_PATH=<its sqlite file>
    ALGOCORTEX_LOG_DIR=<its log dir>
    ALGOCORTEX_API_PORT=8010

`run_micro20.py` sets all of them. The fence in `configure()` refuses
to start if any of them still points at the live book, or if either
live-trading flag is on. A profile that shares a root shares money.

`MIN_LOT_RISK` REFUSES; IT NEVER RESIZES
----------------------------------------
Shrinking a position to fit the cap would create a size the sizing
never approved. That is the same rule OPEN_RISK_CAP follows. The gate
reports the risk and the cap on the verdict and refuses.

RESTART SAFETY
--------------
The disk record and the environment flag must AGREE. A disagreement
halts trading, exactly as for the experiment and explorer profiles.
"""
import datetime
import json
import os

import config

PROFILE = "MICRO_20"
ENV_FLAG = "ALGOCORTEX_PROFILE"
ENV_VALUE = "MICRO_20"
RUN_LABEL_PREFIX = "MICRO_20"

STARTING_BALANCE = 20.00
FIXED_LOTS = 0.01
STOP_PIPS = 10.0
RISK_CAP_PERCENT = 25.0

# The approved shape of a winning trade at these settings: a 10-pip
# stop and the 1.5 reward:risk floor give a 15-pip target, about 1.50
# gross at 0.01 lots. Recorded so a report can state the band rather
# than infer it.
PROFIT_BAND = (0.30, 4.00)

# Never touched by this profile.
PROTECTED = (
    "MT5_ENABLED",
    "ALLOW_LIVE_ACCOUNT",
    "RISK_PER_TRADE_PERCENT",
    "MAX_DAILY_LOSS_PERCENT",
    "MIN_REWARD_RISK",
    "MAX_SPREAD_PIPS",
    "REQUIRE_TRUSTWORTHY_SPREAD",
)

RECORD_NAME = "micro20_state.json"

TRADING_HALT = None
STARTUP_OUTCOME = None
APPLIED = {}


# ============================================================
# PATHS AND FLAGS
# ============================================================

def record_path():
    """The profile's disk record, resolved at CALL time."""
    return os.path.join(str(config.DATA_DIR), RECORD_NAME)


def live_data_root():
    return os.path.join(str(config.BASE_DIR), "data")


def live_database_path():
    return os.path.join(str(config.BASE_DIR), "db", "algo_cortex.db")


def flag_active():
    return os.environ.get(ENV_FLAG, "").strip().upper() == ENV_VALUE


def intent_active():
    saved = _load()
    return bool(saved and saved.get("__intent__") == "active")


def halt_reason():
    return TRADING_HALT


def active():
    """
    Is MICRO_20 in force RIGHT NOW?

    A halted process is never active, and neither is one that never
    started the profile. Anything else would stamp MICRO_20 on trades
    whose book and limits are uncertain.
    """
    if TRADING_HALT:
        return False

    return STARTUP_OUTCOME == "applied"


# ============================================================
# THE PROFILE'S NUMBERS
# ============================================================

def starting_balance():
    return STARTING_BALANCE


def fixed_lots():
    return FIXED_LOTS


def stop_pips():
    return STOP_PIPS


def risk_cap_percent():
    return RISK_CAP_PERCENT


def run_label(when=None):
    """
    The run this trade belongs to: MICRO_20_<YYYY-MM-DD>.

    Date is UTC and is taken at OPEN, so a position that spans midnight
    keeps the label of the day it was opened.
    """
    when = when or datetime.datetime.now(datetime.timezone.utc)

    return "%s_%s" % (RUN_LABEL_PREFIX, when.strftime("%Y-%m-%d"))


def force_stop(direction, entry, pip_size, digits):
    """
    The 10-pip stop this profile trades.

    Returns the same shape as risk.sizing.suggested_stop so the plan
    can use it without special-casing. None when the instrument has no
    usable pip size; the caller then keeps the structural stop and the
    25% gate still applies to it.
    """
    try:
        pip_size = float(pip_size)
        entry = float(entry)
        digits = int(digits)

    except (TypeError, ValueError):
        return None

    if pip_size <= 0 or entry <= 0:
        return None

    distance = STOP_PIPS * pip_size

    price = (entry - distance if str(direction).upper() == "BUY"
             else entry + distance)
    price = round(price, digits)

    distance = abs(entry - price)

    return {
        "price": price,
        "distance": round(distance, 5),
        "pips": round(distance / pip_size, 1),
        "reason": (
            "MICRO_20 fixed %.0f-pip stop (profile decision, not the "
            "structural stop)." % STOP_PIPS
        ),
    }


def min_lot_risk_check(plan, balance=None):
    """
    MIN_LOT_RISK: is this plan's stop-loss risk inside 25% of equity?

    risk_usd = abs(entry - stop) / pip_size * pip_value * lots

    The plan already computed that figure as sizing["actual_risk"]; it
    is reused so the gate measures the position the planner actually
    produced. The gate never changes the lot size. A refusal means no
    trade, not a smaller one.

    `pass` is False when equity cannot be read or the plan reports no
    risk: an unmeasurable ceiling is not a passed one.
    """
    plan = plan or {}
    sizing = plan.get("sizing") or {}
    economics = plan.get("economics") or {}

    lots = float(plan.get("lots") or 0.0)
    pips = float(plan.get("stop_pips") or 0.0)
    pip_value = float(economics.get("pip_value") or 0.0)

    risk = sizing.get("actual_risk")

    if risk is None and pips > 0 and pip_value > 0 and lots > 0:
        risk = pips * pip_value * lots

    try:
        risk = float(risk or 0.0)

    except (TypeError, ValueError):
        risk = 0.0

    risk = round(risk, 2)

    equity = balance

    if equity is None:
        try:
            from paper.broker import get_broker

            equity = get_broker().equity()

        except Exception:
            equity = None

    try:
        equity = float(equity or 0.0)

    except (TypeError, ValueError):
        equity = 0.0

    cap_money = round(equity * RISK_CAP_PERCENT / 100.0, 2)

    risk_percent = (round(risk / equity * 100.0, 2)
                    if equity > 0 else None)

    ok = bool(equity > 0 and risk > 0 and risk <= cap_money)

    if ok:
        reason = None
    elif equity <= 0:
        reason = (
            "MIN_LOT_RISK could not measure the account: equity is "
            "%r. Refused rather than assumed." % equity
        )
    elif risk <= 0:
        reason = (
            "MIN_LOT_RISK could not measure the plan: it reports no "
            "stop-loss risk. Refused rather than assumed."
        )
    else:
        reason = (
            "This plan risks %.2f (%.1f%% of a %.2f equity) against "
            "the MICRO_20 ceiling of %.0f%% (%.2f). Refused outright - "
            "a position shrunk to fit is a size the sizing never "
            "approved."
            % (risk, risk_percent or 0.0, equity, RISK_CAP_PERCENT,
               cap_money)
        )

    return {
        "pass": ok,
        "risk_usd": risk,
        "risk_percent": risk_percent,
        "cap_percent": RISK_CAP_PERCENT,
        "cap_usd": cap_money,
        "equity": round(equity, 2),
        "lots": lots,
        "stop_pips": pips,
        "reason": reason,
    }


def close_all_blocked():
    """MICRO_20 has no CLOSE ALL. The server refuses it with 409."""
    return active()


# ============================================================
# CONFIGURATION AND THE SAFETY FENCE
# ============================================================

def configure():
    """
    Apply the profile's constants, or say why it may not start.

    Returns a list of problems. The path and live-trading checks run
    first, because those must never be worked around. The constants
    are then applied before the paper broker is first constructed; if
    a later check fails the process halts, so nothing trades on a
    half-configured book.
    """
    problems = []

    def _same(left, right):
        try:
            return os.path.normcase(
                os.path.realpath(str(left))) == os.path.normcase(
                    os.path.realpath(str(right)))
        except Exception:
            return str(left) == str(right)

    if bool(getattr(config, "MT5_ENABLED", False)):
        problems.append(
            "MT5_ENABLED is True. MICRO_20 is paper only; no order may "
            "reach a broker.")

    if bool(getattr(config, "ALLOW_LIVE_ACCOUNT", False)):
        problems.append(
            "ALLOW_LIVE_ACCOUNT is True. MICRO_20 is paper only.")

    if _same(config.DATA_DIR, live_data_root()):
        problems.append(
            "ALGOCORTEX_DATA_ROOT is the live data/ directory (%s). The "
            "20.00 book would share the live account, trade log and "
            "state." % config.DATA_DIR)

    if _same(config.DATABASE_PATH, live_database_path()):
        problems.append(
            "The database is the live book's (%s). MICRO_20 must have "
            "its own." % config.DATABASE_PATH)

    if problems:
        return problems

    # The constants go in BEFORE the paper broker is first constructed:
    # its starting balance is captured in __init__, so applying them
    # afterwards would leave a 20.00 profile trading a 10,727.75 book
    # while its 25% ceiling scaled with the wrong balance.
    config.PAPER_STARTING_BALANCE = STARTING_BALANCE
    config.FIXED_LOT_SIZE = FIXED_LOTS

    # The paper broker's leverage is what margin is actually computed
    # from. Below 1:500 the profile's margin arithmetic no longer holds.
    try:
        from paper.broker import get_broker

        broker = get_broker()
        leverage = int(broker.leverage or 0)
        book = float(broker.starting_balance or 0.0)

        if leverage < 500:
            problems.append(
                "Paper leverage is 1:%d, below the 1:500 minimum this "
                "profile's margin was computed at." % leverage)

        if abs(book - STARTING_BALANCE) > 0.001:
            problems.append(
                "The paper account was constructed with a starting "
                "balance of %.2f, not %.2f. It was created before the "
                "profile was applied, so the book and its risk cap "
                "would not agree. Refused rather than reused."
                % (book, STARTING_BALANCE))

    except Exception as error:
        problems.append(
            "The paper account could not be checked (%s). Refused "
            "rather than assumed." % error)

    return problems


# ============================================================
# STARTUP
# ============================================================

def _halt(message):
    global TRADING_HALT, STARTUP_OUTCOME

    TRADING_HALT = message
    STARTUP_OUTCOME = "halted"

    return "halted"


def startup_reconcile():
    """
    Decide what this process may be, at import.

    1. disk record and env flag disagree -> halt
    2. neither says active                -> off
    3. both agree                        -> the safety fence runs, then
                                            the profile is applied
    """
    global TRADING_HALT, STARTUP_OUTCOME, APPLIED

    want = intent_active()
    have = flag_active()

    if want != have:
        if want:
            remedy = (
                "The record says MICRO_20 is active but this process has "
                "%s=%r. Restart it with %s=%s, or clear the record."
                % (ENV_FLAG, os.environ.get(ENV_FLAG), ENV_FLAG, ENV_VALUE)
            )
        else:
            remedy = (
                "This process has %s=%s but no disk record says MICRO_20 "
                "should be active. Run `python micro20.py on` with the "
                "profile's environment set."
                % (ENV_FLAG, ENV_VALUE)
            )

        return _halt(
            "MICRO_20 STATE DISAGREEMENT - TRADING HALTED. Record: %s "
            "(%s). %s" % (record_path(),
                           "ACTIVE" if want else "OFF/absent", remedy))

    if not have:
        TRADING_HALT = None
        STARTUP_OUTCOME = "off"
        return "off"

    problems = configure()

    if problems:
        return _halt(
            "MICRO_20 SAFETY FENCE - TRADING REFUSED. " + " ".join(problems))

    label = run_label()

    state = _load() or {}
    state.update({
        "__intent__": "active",
        "__applied_by__": "environment",
        "__applied_at__": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "run_label": label,
        "profile": PROFILE,
        "starting_balance": STARTING_BALANCE,
        "fixed_lots": FIXED_LOTS,
        "stop_pips": STOP_PIPS,
        "risk_cap_percent": RISK_CAP_PERCENT,
        "data_root": str(config.DATA_DIR),
        "database_path": str(config.DATABASE_PATH),
        "log_dir": str(config.LOG_DIR),
    })
    _save(state)

    APPLIED = state
    TRADING_HALT = None
    STARTUP_OUTCOME = "applied"

    return "applied"


# ============================================================
# RECORD
# ============================================================

def _load():
    path = record_path()

    if not os.path.exists(path):
        return None

    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    except (OSError, ValueError):
        return None


def _save(state):
    path = record_path()
    directory = os.path.dirname(path)

    if directory:
        os.makedirs(directory, exist_ok=True)

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, default=str)


def _clear():
    try:
        os.remove(record_path())
    except OSError:
        pass


def on():
    """Record the intent to run MICRO_20 in THIS data root."""
    if os.path.exists(record_path()):
        print("MICRO_20 already recorded as active. Run `off` first.")
        return _load()

    label = run_label()

    state = {
        "__intent__": "active",
        "__applied_by__": "cli",
        "__applied_at__": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "run_label": label,
        "profile": PROFILE,
        "starting_balance": STARTING_BALANCE,
        "fixed_lots": FIXED_LOTS,
        "stop_pips": STOP_PIPS,
        "risk_cap_percent": RISK_CAP_PERCENT,
        "data_root": str(config.DATA_DIR),
        "database_path": str(config.DATABASE_PATH),
        "log_dir": str(config.LOG_DIR),
    }

    if os.path.normcase(os.path.realpath(str(config.DATA_DIR))) == \
            os.path.normcase(os.path.realpath(live_data_root())):
        print("REFUSED: this is the live data/ directory. Run "
              "run_micro20.py, which points the profile at its own root.")
        return None

    _save(state)

    print("=" * 68)
    print("MICRO_20 PROFILE RECORDED  %s" % state["__applied_at__"])
    print("=" * 68)
    print("  run label        %s" % label)
    print("  balance          %.2f USD" % STARTING_BALANCE)
    print("  size             %.2f lots, fixed" % FIXED_LOTS)
    print("  stop             %.0f pips, fixed" % STOP_PIPS)
    print("  risk cap         %.0f%% of equity (%.2f at the start)"
          % (RISK_CAP_PERCENT, STARTING_BALANCE * RISK_CAP_PERCENT / 100))
    print("  data root        %s" % config.DATA_DIR)
    print("  database         %s" % config.DATABASE_PATH)
    print("  logs             %s" % config.LOG_DIR)
    print()
    print("  UNTOUCHED: MT5 execution, live accounts, the 3.0% daily")
    print("  loss limit, every gate threshold, stops and targets.")
    print()
    print("  Start the process with run_micro20.py.")
    return state


def off():
    if not _load():
        print("No MICRO_20 is active. Nothing to clear.")
        return None

    if os.path.normcase(os.path.realpath(str(config.DATA_DIR))) == \
            os.path.normcase(os.path.realpath(live_data_root())):
        print("REFUSED: this is the live data/ directory. Nothing removed.")
        return None

    state = _load()
    _clear()
    print("MICRO_20 cleared. Record removed: %s" % record_path())
    print("Restart without %s=%s." % (ENV_FLAG, ENV_VALUE))
    return state


def status():
    saved = _load() or {}

    print("=" * 68)
    print("MICRO_20 PROFILE")
    print("=" * 68)
    print("  intent on disk : %s" % ("ACTIVE" if saved.get("__intent__")
                                     == "active" else "off/absent"))
    print("  env flag       : %s=%r" % (ENV_FLAG, os.environ.get(ENV_FLAG)))
    print("  startup outcome: %s" % STARTUP_OUTCOME)
    print("  run label      : %s" % (saved.get("run_label") or run_label()))
    print("  data root      : %s" % config.DATA_DIR)
    print("  database       : %s" % config.DATABASE_PATH)

    if TRADING_HALT:
        print()
        print("  HALT: %s" % TRADING_HALT)

    return saved


startup_reconcile()


if __name__ == "__main__":
    import sys

    action = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()

    if action == "on":
        on()
    elif action == "off":
        off()
    else:
        status()
