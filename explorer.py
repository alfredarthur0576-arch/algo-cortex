"""
EXPLORER PROFILE - paper only, deliberately permissive, fully attributed.

WHAT THIS IS
------------
The shipped strategy opens almost nothing. Over 38 hours of live
passes, 32% of decisions were refused by a gate and 67.6% were WAIT,
producing 10 entries. That is too small a sample to learn anything
from, and the refusals are not evidence of an edge - they are evidence
of how strict the gates are.

So this profile lets trades happen, and records exactly which gates
would have refused each one. The point is not to make money. The point
is to find out what the gates cost, and at what they cost it.

WHAT IT NEVER DOES
------------------
    MT5_ENABLED stays False.  ALLOW_LIVE_ACCOUNT stays False.
    Every trade carries a stop loss AND a take profit.
    RISK_PER_TRADE stays 0.5%.    MAX_DAILY_LOSS stays 3.0%.
    Market-open and time-to-close stay enforced.
    Provenance, quote, spread and integrity checks stay enforced.

RELAXED - these are computed on every pass and recorded, then ignored
------------------------------------------------------------------------
    SESSION_TIME          London/NY hours. The market is open far more
                          often than that window, and refusing simply
                          because of the hour throws away most of the
                          day without testing anything.
    QUALITY_CHECKLIST     nine-point entry checklist
    REGIME_GATE           trending vs ranging
    INTO_TREND            trading against structure
    ENTRY_LOCATION        the ATR band around support/resistance
    CONFIDENCE_BAR        the weighted confidence bar

Every one of them still runs and still reports. A relaxed gate that
stops being computed would be indistinguishable from a gate that was
deleted, and this profile exists to measure them.

POSITION CAPS - explorer only
-----------------------------
    SAME_DIRECTION_MAX_OPEN   2 -> 4
    MAX_OPEN_POSITIONS        6 -> 8
    OPEN_RISK_CAP             new: combined stop-loss risk across all
                              open positions <= 2.0% of balance

The new cap exists because raising the position limits multiplies
exposure. Eight positions at 0.5% each is 4% of balance at risk before
anything has gone wrong. The per-trade figure is unchanged; what is
bounded is the total.

NOTHING IS DELETED AND NOTHING IS HIDDEN
---------------------------------------
Explorer trades are excluded from the Version 1 sample, because they
were not opened by the strategy that sample describes. They are not
discarded - they are reported in their own section, grouped by the
gate that would have refused them, by session, and by how many
positions were already open.

RESTART SAFETY
--------------
The disk record and the environment flag must AGREE, exactly as for
the experiment profile. A disagreement halts trading.

AND: two profiles may not be active at once. If the experiment and
the explorer both claim to be active, neither is trusted and the
engine halts, because "which strategy opened this trade" would have
no answer.
"""
import datetime
import json
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(_ROOT)
sys.path.insert(0, ".")

RECORD_NAME = "explorer_state.json"
ENV_FLAG = "ALGOCORTEX_EXPLORER"


def record_path():
    """
    Where the explorer's disk record lives.

    Resolved at CALL time from config.DATA_DIR, not bound at import.

    It used to be the literal "data/explorer_state.json". That is the
    live book's path whatever data root the process was started with,
    so a process that had been given its own book still read the live
    explorer's intent and raised a bogus "STATE DISAGREEMENT" halt.
    test isolation could not redirect it either.

    With the default config.DATA_DIR the path is unchanged.
    """
    import config

    return os.path.join(str(config.DATA_DIR), RECORD_NAME)

# Gates this profile ignores. Computed and recorded, never skipped
# silently - see the module docstring.
RELAXED_GATES = (
    "SESSION_TIME",
    "QUALITY_CHECKLIST",
    "REGIME_GATE",
    "INTO_TREND",
    "ENTRY_LOCATION",
    "CONFIDENCE_BAR",
    # Named so the set is complete and the intent is explicit.
    #
    # It does not currently block anything: MIN_SIGNAL_SCORE is None,
    # so SCORE_GATE never fires and the adjustment only lowers a score
    # that nothing gates on. It is listed so that if a score floor is
    # ever reinstated the explorer cannot be blocked by it by accident,
    # and so "compute it, do not act on it" is written down rather than
    # true by coincidence.
    "LEARNING_ADJUSTMENT",
)

# The rule: if no KEPT safety check blocks, the bot trades.
#
# KEPT_GATES may block. RELAXED_GATES are computed on every pass,
# recorded as would_have_blocked, and then ignored.
#
# KEPT_GATES is an ALLOWLIST, not a list of things to relax. Anything
# not named in KEPT_GATES and not named in RELAXED_GATES is neither
# explicitly relaxed nor explicitly kept, and `kept()` refuses to
# assume it can block - so a gate added later cannot quietly become a
# blocker in explorer mode by omission.
KEPT_GATES = (
    "NO_BIAS",                 # no direction at all
    "SESSION_FILTER",          # market closed, time to close, weekend, rollover
    "NO_QUOTE",                # no price to trade
    "PROVENANCE",              # whose data is this
    "SPREAD",                  # unknown or zero spread
    "PLAN_OR_SIZING",          # no plan, or sizing failed
    # MICRO_20's 25%-of-equity ceiling on one plan's stop-loss risk.
    # Listed so a future gate added to the explorer cannot make this
    # one look relaxable by omission; it is SAFETY by declaration.
    "MIN_LOT_RISK",
    "MIN_REWARD_RISK",         # below 1.5
    # Combined stop-loss risk across all open positions, against 2.0% of
    # balance. KEPT, and SAFETY by declaration in core/gate_policy.py.
    #
    # It was already KEPT here but UNCLASSIFIED in the policy table, so
    # it was SAFETY only because an unknown name fails closed. That
    # worked by accident rather than by decision, and the cross-check in
    # tests/test_rule_name_agreement.py was failing on it. Now declared.
    "OPEN_RISK_CAP",
    # One setup, one position. KEPT for the same reason as GROUP_CAP:
    # an explorer that could open the same setup twice would report the
    # duplicate as two independent observations and claim evidence it
    # does not have.
    "DUPLICATE_SETUP",
    "SAME_DIRECTION_MAX_OPEN",  # cap 4
    "MAX_OPEN_POSITIONS",      # cap 8
    # Cap 2 per instrument group. KEPT, and SAFETY.
    #
    # This one is stricter than anything the explorer raises, and that is
    # the point. XAUUSD and XAGUSD are both `metals`, so GROUP_CAP
    # refuses the third precious-metal position before the same-direction
    # cap of 4 can ever be reached. **Gold is capped at 2 per group,
    # whatever SAME_DIRECTION_MAX_OPEN says.** Evidence the explorer
    # gathers about four same-direction positions must therefore come
    # from different groups, never from one instrument.
    "GROUP_CAP",
    "DAILY_LOSS",              # 3.0%
    "STATE_CONSISTENCY",       # paper records disagree
    "STOP_LOSS",               # no stop means no trade
    "TAKE_PROFIT",
    "RISK_GOVERNOR",
    "SCORE_GATE",
    "MARKET_CLOSED",
    "QUOTE_MISMATCH",
)

# TWO OF THESE ARE SAFETY-CLASSIFIED, AND THAT IS DELIBERATE.
#
# core/gate_policy.py classifies SESSION_TIME as SAFETY, and classifies
# CONFIDENCE_BAR as SAFETY by the fail-closed default, because it is an
# unknown name to that table. The other four are STRATEGY.
#
# The instructions for this profile were explicit: "explorer ignores
# the London/NY/UTC session restriction completely" and "confidence bar"
# listed among the relaxed gates. So the override is made here BY NAME
# and recorded here, rather than by quietly reclassifying either gate.
#
# That distinction matters. Reclassifying SESSION_TIME as STRATEGY would
# have made the gate_policy table agree with the explorer and left no
# trace that a safety boundary had been crossed. This way the table is
# left alone, the override is a separate, visible list, and any report
# over gate classes still counts SESSION_TIME as safety.
#
# What is NOT overridden, at any point, under any circumstance:
# stop loss, take profit, position sizing, daily loss limit, drawdown,
# quote freshness, provenance, spread trust, market open, time to
# close, account integrity, duplicate entry, broker routing.
SAFETY_OVERRIDES = ("SESSION_TIME", "CONFIDENCE_BAR")

# Position limits, explorer only. The shipped values are untouched.
POSITION_CAPS = {
    "same_direction_max_open": 4,
    "max_open_positions": 8,
    "open_risk_cap_percent": 2.0,
}

# Never touched, whatever this profile does.
PROTECTED = (
    "MT5_ENABLED",
    "ALLOW_LIVE_ACCOUNT",
    "RISK_PER_TRADE_PERCENT",
    "MAX_DAILY_LOSS_PERCENT",
    "MIN_REWARD_RISK",
    "MAX_SPREAD_PIPS",
    "REQUIRE_TRUSTWORTHY_SPREAD",
)

TRADING_HALT = None
STARTUP_OUTCOME = None


def flag_active():
    return os.environ.get(ENV_FLAG, "").strip() in ("1", "true", "on", "yes")


def intent_active():
    saved = _load()
    return bool(saved and saved.get("__intent__") == "active")


def halt_reason():
    return TRADING_HALT


def _experiment_intent():
    """Is the OTHER profile also claiming to be active?"""
    try:
        import experiment
    except Exception:
        return False
    try:
        return experiment.intent_active()
    except Exception:
        return False


def startup_reconcile():
    """
    Decide what this process may be, at import.

    Three checks, in order:
      1. two profiles active at once  -> halt
      2. disk record vs env flag disagree -> halt
      3. both agree and active       -> explorer runs
    """
    global TRADING_HALT, STARTUP_OUTCOME

    want = intent_active()
    have = flag_active()

    if want and _experiment_intent():
        TRADING_HALT = (
            "TWO PROFILES ACTIVE - TRADING HALTED. Both the experiment "
            "profile (data/experiment_originals.json) and the explorer "
            "profile (data/explorer_state.json) are recorded as active. "
            "Only one profile may run at a time: with both, no trade could "
            "be attributed to a strategy. Run `python experiment.py off` "
            "to release the experiment."
        )
        STARTUP_OUTCOME = "halted"
        return "halted"

    if want != have:
        if want:
            remedy = (
                "The explorer is meant to be ACTIVE but this process was "
                "started without %s=1. Restart it with that variable set, "
                "or clear the record." % ENV_FLAG
            )
        else:
            remedy = (
                "This process was started with %s=1 but no disk record "
                "says the explorer should be active. Run `python "
                "explorer.py on` to record the intent." % ENV_FLAG
            )
        TRADING_HALT = (
            "EXPLORER STATE DISAGREEMENT - TRADING HALTED. Disk record: "
            "%s (%s). This process: %s %s. %s"
            % (record_path(), "ACTIVE" if want else "OFF/absent",
               "has" if have else "does NOT have", ENV_FLAG, remedy)
        )
        STARTUP_OUTCOME = "halted"
        return "halted"

    if not have:
        TRADING_HALT = None
        STARTUP_OUTCOME = "off"
        return "off"

    state = _load() or {}
    state["__intent__"] = "active"
    state["__applied_by__"] = "environment"
    state["__applied_at__"] = (
        datetime.datetime.now(datetime.timezone.utc).isoformat())
    _save(state)
    TRADING_HALT = None
    STARTUP_OUTCOME = "applied"
    return "applied"


def active():
    """
    Is the explorer in force RIGHT NOW?

    A halted process is never active. A process that never started the
    explorer is not active. Anything else means the tags on new
    positions would be a guess.
    """
    if TRADING_HALT:
        return False
    return STARTUP_OUTCOME == "applied"


def relaxed(rule):
    """Should this gate's refusal be ignored?"""
    return active() and rule in RELAXED_GATES


def kept(rule):
    """
    May this rule block in explorer mode?

    True only for a rule on the KEPT allowlist. A rule that is neither
    kept nor relaxed - a gate someone adds later - returns False,
    meaning `relaxed()` will be asked next and, if it is not in
    RELAXED_GATES either, the gate falls through to the standard chain.

    This is the fail-safe direction on purpose: an unknown gate is not
    silently given permission to block a trade that the whole point of
    the explorer is to take, but it is also not silently granted a pass.
    """
    return rule in KEPT_GATES


def open_risk_cap_percent():
    return POSITION_CAPS["open_risk_cap_percent"]


def cap_for(name):
    """The explorer value for a position cap, or None if not one."""
    return POSITION_CAPS.get(name)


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
    import config
    state = {
        "__intent__": "active",
        "__applied_by__": "cli",
        "__applied_at__": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "position_caps": POSITION_CAPS,
        "relaxed_gates": list(RELAXED_GATES),
    }
    if os.path.exists(record_path()):
        print("Explorer already recorded as active. Run `off` first.")
        return _load()
    _save(state)
    print("=" * 68)
    print("EXPLORER PROFILE RECORDED  %s" % state["__applied_at__"])
    print("=" * 68)
    print("  relaxed (computed and recorded, not blocking):")
    for gate in RELAXED_GATES:
        print("    %s" % gate)
    print("  position caps:")
    for key, value in POSITION_CAPS.items():
        print("    %-26s %s" % (key, value))
    print()
    print("  UNTOUCHED: MT5 execution, live accounts, stops and targets,")
    print("  risk per trade (%s%%), daily loss (%s%%), market-open and"
          % (config.RISK_PER_TRADE_PERCENT, config.MAX_DAILY_LOSS_PERCENT))
    print("  time-to-close, provenance, quote and spread checks.")
    print()
    print("  Restart the engine with %s=1." % ENV_FLAG)
    return state


def off():
    state = _load()
    if not state:
        print("No explorer is active. Nothing to clear.")
        return None
    _clear()
    print("Explorer cleared. Record removed: %s" % record_path())
    print("Restart the engine WITHOUT %s=1." % ENV_FLAG)
    return state


def status():
    saved = _load() or {}
    print("=" * 68)
    print("EXPLORER PROFILE")
    print("=" * 68)
    print("  intent on disk : %s" % ("ACTIVE" if saved.get("__intent__")
                                     == "active" else "off/absent"))
    print("  env flag %-5s: %s" % (ENV_FLAG[:5], flag_active()))
    print("  startup outcome: %s" % STARTUP_OUTCOME)
    print("  experiment also active: %s" % _experiment_intent())
    if TRADING_HALT:
        print()
        print("  HALT: %s" % TRADING_HALT)
    return saved


def _open_risk_check(verdict, open_positions):
    """
    OPEN_RISK_CAP: total stop-loss risk across open positions.

    Only ever active under the explorer profile. Returns a verdict with
    `pass` and a `reason`, plus the numbers, so the refusal is auditable
    rather than a bare "no".

    Each open position's risk is measured the way sizing measured it at
    entry: (entry - stop) * lots for a long, (stop - entry) * lots for a
    short. A position with no stop is counted at the full per-trade
    size, because a position without a stop has no defined risk and
    pretending it has none would make the cap meaningless.
    """
    import config

    if not active():
        return {"pass": True, "reason": None, "applicable": False}

    cap_pct = open_risk_cap_percent()

    balance = float(getattr(verdict, "balance", None)
                    or config.PAPER_STARTING_BALANCE or 0.0)
    cap_money = balance * cap_pct / 100.0

    total = sum(_position_risk_money(p, balance)
                for p in (open_positions or []))

    proposed = _proposed_risk_money(verdict)

    combined = total + proposed
    ok = combined <= cap_money

    return {
        "pass": ok,
        "applicable": True,
        "balance": round(balance, 2),
        "cap_percent": cap_pct,
        "cap_money": round(cap_money, 2),
        "open_risk_money": round(total, 2),
        "proposed_money": round(proposed, 2),
        "combined_money": round(combined, 2),
        "open_positions": len(open_positions or []),
        "reason": (
            None if ok else
            "Combined stop-loss risk would be %.2f against a %.2f balance "
            "(%.2f already open + %.2f this trade), over the %.1f%% "
            "explorer cap of %.2f."
            % (combined, balance, total, proposed, cap_pct, cap_money)
        ),
    }


def _position_risk_money(position, balance):
    """Stop-loss risk of one open position, in account currency."""
    def _get(name, default=None):
        return (position.get(name, default)
                if isinstance(position, dict)
                else getattr(position, name, default))

    entry = _get("entry")
    stop = _get("stop_loss")
    lots = float(_get("lots") or 0.0)

    if entry is None or stop is None or not lots:
        return balance * 0.005

    return abs(float(entry) - float(stop)) * lots


def _proposed_risk_money(verdict):
    """Stop-loss risk of the trade being considered, in account money."""
    def _get(*names):
        for name in names:
            value = verdict.get(name)
            if value is not None:
                return value
        return None

    entry = _get("entry_price", "mid_price")
    stop = _get("stop_loss")
    lots = _get("lots")

    if entry is None or stop is None or not lots:
        return 0.0

    return abs(float(entry) - float(stop)) * float(lots)


startup_reconcile()

if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if action == "on":
        on()
    elif action == "off":
        off()
    else:
        status()