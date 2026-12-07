"""
REVERSIBLE PAPER-LEARNING EXPERIMENT PROFILE
============================================

A single switch that relaxes STRATEGY gates only, for paper data
collection. Nothing here touches a risk control, and turning it off
restores the shipped strategy exactly.

WHY A SWITCH AND NOT A CONFIG EDIT
----------------------------------
config.py holds the shipped strategy. Editing it to run an experiment
means the experiment and the product are the same file, and restoring
means reconstructing it from memory. This module records the ORIGINAL
values, applies the experimental ones, and restores from the record -
so `EXPERIMENT.restore()` is provably a return to the shipped state,
not a hope.

WHAT IS RELAXED, AND WHY
------------------------
Exactly one setting, and it is a LOOSENING:

    CONFIDENCE_BAR   55.0 -> 45.0   STRATEGY

An earlier version of this profile carried three changes. Two of them
pulled in opposite directions and one of those was not a relaxation at
all - `ENTRY_LOCATION_ATR` 0.35 -> 0.60 WIDENS the band inside which
entries are refused, so it refuses MORE (fold 1: 37 trades -> 17,
fold 2: 32 -> 13, fold 3: 19 -> 7). Roughly 60% fewer trades. That
change and `QUALITY_FLOOR` have been reverted to the shipped values.

`CONFIDENCE_BAR` is the one remaining lever because it is continuous
rather than a cliff, and it responds to how much independent evidence
agrees - structure, key level, confirmation candle, D1/H4 alignment,
reward-to-risk, session overlap, news. The question it actually asks:
does a lower bar let genuinely-evidenced setups through, or does it
admit noise?

RESTART SAFETY
--------------
Two independent switches must AGREE before anything trades:

    disk record  data/experiment_originals.json, field __intent__
    env flag     ALGOCORTEX_EXPERIMENT

The env flag alone was not enough. It lives only in the shell that set
it, so it dies with that shell, and nothing on disk recorded the
operator's intent. A restart without the flag silently reverted to the
shipped strategy while the operator believed the experiment was
running. That is now a DISAGREEMENT, and a disagreement is a halt:
paper.autopilot.may_open() refuses and names the remedy. The halt is
reported in the heartbeat as `experiment_halt`.

WHAT IS NEVER TOUCHED
---------------------
    MT5_ENABLED, ALLOW_LIVE_ACCOUNT, MAX_DAILY_LOSS_PERCENT,
    RISK_PER_TRADE_PERCENT, MIN_REWARD_RISK, MAX_SPREAD_PIPS,
    REQUIRE_TRUSTWORTHY_SPREAD, MAX_OPEN_POSITIONS,
    PAPER_SLIPPAGE_PIPS, the lot cap, the daily-loss governor,
    the state audit, and anything that touches a broker.

Verified by tests/test_experiment_profile.py, which asserts every one
of those is byte-identical with the experiment ON and OFF.

HONEST EXPECTATION
------------------
Three relaxations were already measured this project and all three
LOST money:

    floor 7->4 + confidence bar   final test +0.2418R -> -0.0908R
    remove "double-counted" lines 2 trades -> 0 trades
    ENTRY_LOCATION_ATR variants   fold 3 reversed the fold 1-2 trend

This experiment is to COLLECT DATA, not to prove an edge. If it
produces losses, that is the useful result and it will be reported as
such. It must not be quoted as evidence of profitability from a
sample under ~30 trades.

Run with:  python experiment.py on | status | off
"""

import datetime
import json
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ".")

import config

RECORD = os.path.join("data", "experiment_originals.json")

# name -> experimental value. Only STRATEGY inputs appear here.
#
# NARROWED TO ONE VARIABLE.
#
# The first profile carried three changes, two of which pulled in
# opposite directions. `ENTRY_LOCATION_ATR` 0.35 -> 0.60 was
# described in this file's header as "the gate most worth collecting
# data on", which read as a relaxation. It is the opposite. The
# tolerance is the band INSIDE WHICH entries are refused, so widening
# it captures MORE bars and refuses MORE:
#
#     fold 1   0.35 -> 37 trades    0.60 -> 17
#     fold 2   0.35 -> 32 trades    0.60 -> 13
#     fold 3   0.35 -> 19 trades    0.60 ->  7
#
# Roughly 60% FEWER trades. The framing was wrong and it nearly ran
# for a full session collecting less data than the baseline.
#
# ENTRY_LOCATION_ATR and QUALITY_FLOOR are therefore reverted to the
# shipped values. ONE variable is tested: the confidence bar.
RELAXATIONS = {
    # Continuous, not a cliff. It responds to how much independent
    # evidence agrees - structure, key level, confirmation, higher
    # timeframes, session, volatility, reward-to-risk - which is the
    # question the experiment is actually asking: does a lower bar let
    # genuinely-evidenced setups through, or does it admit noise?
    #
    # ATR and the floor stay at their shipped values. Only this moves.
    "CONFIDENCE_BAR": 45.0,
}

# Shipped values, restored by `off()`. Listed so the restore can be
# checked against them rather than against whatever is in memory.
SHIPPED = {
    "ENTRY_LOCATION_ATR": 0.35,
    "QUALITY_FLOOR": 4,
    # 45.0 since 2026-12-07 (was 55.0): the shipped bar was lowered
    # with the operator's request, so the restore target lowered with
    # it. Reverting means setting both this and
    # core.decision.CONFIDENCE_BAR back to 55.0.
    "CONFIDENCE_BAR": 45.0,
}

# Asserted unchanged by the tests. Listed so a future edit that
# touches one of them fails loudly rather than silently shipping.
PROTECTED = (
    "MT5_ENABLED", "ALLOW_LIVE_ACCOUNT", "MAX_DAILY_LOSS_PERCENT",
    "RISK_PER_TRADE_PERCENT", "MIN_REWARD_RISK", "MAX_SPREAD_PIPS",
    "REQUIRE_TRUSTWORTHY_SPREAD", "MAX_OPEN_POSITIONS",
    "PAPER_SLIPPAGE_PIPS", "SAME_DIRECTION_COOLDOWN_MINUTES",
)


def original_state():
    """
    What to restore to.

    Reads the SHIPPED table, not whatever is in memory right now.
    Reading memory meant that applying the profile twice recorded the
    experiment values as "originals", and `off()` would then restore
    the experiment instead of undoing it.
    """
    from core import decision as dec

    out = dict(SHIPPED)
    for key in PROTECTED:
        out[key] = getattr(config, key, None)
    return out


def status():
    from core import decision as dec
    live = {
        "ENTRY_LOCATION_ATR": config.ENTRY_LOCATION_ATR,
        "QUALITY_FLOOR": dec.QUALITY_FLOOR,
        "CONFIDENCE_BAR": dec.CONFIDENCE_BAR,
    }
    saved = _load() or {}

    print("=" * 68)
    print("EXPERIMENT PROFILE")
    print("=" * 68)
    print("%-26s %-14s %-14s %s"
          % ("SETTING", "SHIPPED", "NOW", "STATE"))
    print("-" * 68)
    for key, value in sorted(saved.items()):
        if key in RELAXATIONS:
            now = live.get(key)
            state = "EXPERIMENT" if now != value else "shipped"
            print("%-26s %-14s %-14s %s" % (key, value, now, state))
    if not saved:
        print("(no experiment applied; these are the shipped values)")
        for key, value in live.items():
            print("%-26s %-14s" % (key, value))
    print()
    print("PROTECTED (must never change):")
    for key in PROTECTED:
        print("  %-32s %s" % (key, getattr(config, key, "(absent)")))
    return saved


def on():
    saved = _load()
    if saved:
        print("Experiment already recorded as active. Run `off` first.")
        return saved

    state = original_state()
    # The durable half of the switch. Written BEFORE the values are
    # applied, so a crash between here and the apply still leaves a
    # record that says "active" - which the next start will refuse,
    # rather than silently trading the shipped strategy under the
    # belief that the experiment is running.
    state["__intent__"] = "active"
    state["__applied_by__"] = "cli"
    state["__applied_at__"] = datetime.datetime.utcnow().isoformat() + "Z"

    for key, value in RELAXATIONS.items():
        state["__new__" + key] = value

    _save(state)

    # Apply.
    from core import decision as dec
    for key, value in RELAXATIONS.items():
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            setattr(dec, key, value)
        else:
            setattr(config, key, value)

    print("=" * 68)
    print("EXPERIMENT APPLIED  %s" % datetime.datetime.now().isoformat())
    print("=" * 68)
    for key, value in sorted(RELAXATIONS.items()):
        print("  %-24s %-10s -> %s" % (key, SHIPPED[key], value))
    print()
    print("Originals recorded in %s" % RECORD)
    print("RESTORE with:  python experiment.py off")
    print()
    print("NOTE: a process started WITHOUT %s=1 will now HALT on" % ENV_FLAG)
    print("      startup, because disk and flag disagree. That is")
    print("      deliberate. Restart the engine with the variable set.")
    print()
    print("UNTOUCHED: stop-loss, sizing, %s%% daily loss, spread"
          % config.MAX_DAILY_LOSS_PERCENT)
    print("           MT5 execution, live accounts, broker routing.")
    return state


def off():
    """
    Restore the shipped strategy and clear the record.

    Restores from the SHIPPED table and then CHECKS, because a silent
    partial restore is the one outcome that cannot be noticed later.
    Raises if anything did not come back exactly.
    """
    state = _load()
    if not state:
        print("No experiment is applied. Nothing to restore.")
        return None

    from core import decision as dec

    # Restore every RELAXATION from SHIPPED, not from the record. The
    # record could have been written by a second `on`, which would put
    # experimental values in the "originals" slot and make `off`
    # re-apply the experiment it was asked to undo.
    for key in RELAXATIONS:
        original = SHIPPED[key]
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            setattr(dec, key, original)
        elif hasattr(config, key):
            setattr(config, key, original)

    _clear()

    # Verify against SHIPPED rather than trusting the writes above.
    from core import decision as dec
    live = {
        "ENTRY_LOCATION_ATR": config.ENTRY_LOCATION_ATR,
        "QUALITY_FLOOR": dec.QUALITY_FLOOR,
        "CONFIDENCE_BAR": dec.CONFIDENCE_BAR,
    }
    wrong = {k: (live.get(k), v) for k, v in SHIPPED.items()
             if live.get(k) != v}
    if wrong:
        raise RuntimeError(
            "RESTORE FAILED - the shipped strategy was not recovered: %s. "
            "This process is NOT the shipped strategy; do not trade."
            % wrong
        )

    print("RESTORED to the shipped strategy:")
    for key, value in sorted(SHIPPED.items()):
        print("  %-24s %-10s (verified)" % (key, value))
    print()
    print("Protected values unchanged:")
    for key in PROTECTED:
        print("  %-24s %s" % (key, getattr(config, key, "(absent)")))
    print()
    print("Record removed: %s" % RECORD)
    print("NOTE: a RUNNING engine keeps its in-memory profile until it is")
    print("      restarted. Restart it to take effect.")
    return state


def _load():
    if not os.path.exists(RECORD):
        return None
    with open(RECORD, encoding="utf-8") as handle:
        return json.load(handle)


def _save(state):
    directory = os.path.dirname(RECORD)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(RECORD, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, default=str)


def _clear():
    try:
        os.remove(RECORD)
    except OSError:
        pass


ENV_FLAG = "ALGOCORTEX_EXPERIMENT"

# Set by startup_reconcile() when the disk record and the environment
# flag disagree. Read by paper.autopilot.may_open(). A non-empty value
# means: DO NOT TRADE, whatever the strategy says.
#
# The failure this prevents. The env flag lives only in the shell that
# set it, so it dies with that shell. Nothing on disk recorded that the
# profile SHOULD be active, so a restart without the flag silently
# reverted to the shipped strategy and collected untagged data while
# the operator believed the experiment was running. Nothing detected it.
# A restart with the flag and no record had the mirror problem. Both are
# now a disagreement, and a disagreement is a halt, not a guess.
TRADING_HALT = None

# What startup_reconcile() concluded: "applied", "shipped" or
# "halted". Read by paper.broker to decide the profile tag on a new
# position, so a halted engine cannot stamp EXPERIMENT on a trade it
# was not even permitted to open.
STARTUP_OUTCOME = None


def flag_active():
    """Is the environment asking for the experiment?"""
    return os.environ.get(ENV_FLAG, "").strip() in ("1", "true", "on", "yes")


def intent_active():
    """
    Does the DISK record say the experiment should be active?

    This is the durable half. It survives a crash, a reboot and a
    restart, which the environment flag does not.
    """
    saved = _load()
    return bool(saved and saved.get("__intent__") == "active")


def halt_reason():
    """Why trading is halted, or None."""
    return TRADING_HALT


def startup_reconcile():
    """
    Decide what this process is allowed to be, at import.

    Three inputs, two of which must agree:
        disk record   - durable operator intent
        env flag      - what this process was actually started with
        RELAXATIONS   - what the profile contains

    Agree and active  -> apply the profile, record the intent.
    Agree and inactive-> shipped strategy, nothing written.
    Disagree          -> HALT. Trade nothing.

    Called at import so it runs before any decision is made.
    Returns "applied", "shipped" or "halted".
    """
    global TRADING_HALT, STARTUP_OUTCOME

    want = intent_active()
    have = flag_active()

    if want != have:
        if want:
            remedy = (
                "The experiment is meant to be ACTIVE but this process was "
                "started without %s=1. Restart it with that variable set, "
                "or run `python experiment.py off` to abandon the "
                "experiment." % ENV_FLAG
            )
        else:
            remedy = (
                "This process was started with %s=1 but nothing on disk "
                "says the experiment should be active. Run `python "
                "experiment.py on` to record the intent, or restart "
                "without the variable." % ENV_FLAG
            )
        TRADING_HALT = (
            "EXPERIMENT STATE DISAGREEMENT - TRADING HALTED. "
            "Disk record: %s (%s). This process: %s %s. Refusing to "
            "trade, because a trade opened now could not be reliably "
            "attributed to a profile and would corrupt the sample. %s"
            % (
                RECORD,
                "ACTIVE" if want else "OFF/absent",
                "has" if have else "does NOT have",
                ENV_FLAG,
                remedy,
            )
        )
        STARTUP_OUTCOME = "halted"
        return "halted"

    if not have:
        TRADING_HALT = None
        STARTUP_OUTCOME = "shipped"
        return "shipped"

    state = _load() or original_state()
    state["__intent__"] = "active"
    state["__applied_by__"] = "environment"
    state["__applied_at__"] = datetime.datetime.utcnow().isoformat() + "Z"

    from core import decision as dec

    for key, value in RELAXATIONS.items():
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            setattr(dec, key, value)
        else:
            setattr(config, key, value)

    _save(state)
    TRADING_HALT = None
    STARTUP_OUTCOME = "applied"
    return "applied"


# Run at import so a fresh engine picks it up before any decision is
# made. Harmless when everything agrees on "shipped", which is default.
startup_reconcile()


if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if action == "on":
        on()
    elif action == "off":
        off()
    else:
        status()