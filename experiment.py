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
Measured on 7,027 real candidates (reports/GATE_AUDIT.txt):

    SESSION_FILTER     2,555  SAFETY   36.4%   NOT RELAXED - safety
    ENTRY_LOCATION     1,784  STRATEGY  25.4%   relaxed
    NO_BIAS            1,197  STRATEGY  17.0%   NOT RELAXED - no direction
                                                        is not a setup
    QUALITY_CHECKLIST    535  STRATEGY   7.6%   relaxed
    INTO_TREND           436  STRATEGY   6.2%   NOT RELAXED - measured
                                                        harmful at
                                                        +11.12 vs -14.08
    CONFLICT             206  STRATEGY   2.9%   NOT RELAXED
    REGIME_GATE          139  STRATEGY   2.0%   NOT RELAXED

Only two gates are touched, and only in the two directions that have
no measured evidence against them.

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
    "CONFIDENCE_BAR": 55.0,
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
        print("Experiment already applied. Run `off` first.")
        return saved

    state = original_state()

    for key, value in RELAXATIONS.items():
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            from core import decision as dec
            state["__new__" + key] = value
        else:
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
        print("  %-24s %-10s -> %s" % (key, state[key], value))
    print()
    print("Originals recorded in %s" % RECORD)
    print("RESTORE with:  python experiment.py off")
    print()
    print("UNTOUCHED: stop-loss, sizing, %s%% daily loss, spread"
          % config.MAX_DAILY_LOSS_PERCENT)
    print("           MT5 execution, live accounts, broker routing.")
    return state


def off():
    state = _load()
    if not state:
        print("No experiment is applied. Nothing to restore.")
        return None

    from core import decision as dec

    for key, original in state.items():
        if key.startswith("__new__"):
            continue
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            setattr(dec, key, original)
        elif hasattr(config, key):
            setattr(config, key, original)

    _clear()
    print("RESTORED to the shipped strategy:")
    for key, original in sorted(state.items()):
        if not key.startswith("__new__"):
            print("  %-24s %s" % (key, original))
    print()
    print("Record removed: %s" % RECORD)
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


def apply_from_env():
    """
    Apply the experiment when the environment asks for it, at IMPORT.

    The problem this solves: `on()` sets the values in the process that
    runs it. A separately started `run.py` imports config.py from disk
    and gets the SHIPPED values - so the profile silently did not
    survive the restart that was supposed to activate it.

    An environment variable is the one channel that crosses the process
    boundary, so the profile is re-applied by whichever process is
    started with it. Nothing is written to config.py, and the flag
    defaults to absent.

    Returns True when it applied something.
    """
    if os.environ.get(ENV_FLAG, "").strip() not in ("1", "true", "on", "yes"):
        return False

    # Deliberately NOT gated on the saved record. The record holds the
    # ORIGINALS for restore; it is not a claim that the experiment is
    # active. An earlier version skipped application whenever the file
    # existed, so a record left by a previous `on` silently prevented
    # the very restart it was meant to enable.

    state = _load() or original_state()
    state["__applied_by__"] = "environment"

    from core import decision as dec

    for key, value in RELAXATIONS.items():
        if key in ("QUALITY_FLOOR", "CONFIDENCE_BAR"):
            setattr(dec, key, value)
        else:
            setattr(config, key, value)

    _save(state)
    return True


# Applied at import so a fresh engine picks it up before any decision
# is made. Harmless when the flag is absent, which is the default.
apply_from_env()


if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if action == "on":
        on()
    elif action == "off":
        off()
    else:
        status()