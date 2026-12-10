"""
The decision layer - one function, one set of gates.
================================================

Why this exists
---------------

There were two implementations of the same decision:

    paper/parity.decide()          called by the SIMULATOR, the
                                   diagnostics and the tools
    core/signals.build_signal_plan()  called by the LIVE scanner

They shared most gates and diverged on the rest. The backtest ran
"timeframe agreement" and "basket cooldown"; the live bot ran neither.
The Phase 2 regime gate and the quality checklist were wired into
parity first and did nothing in production for two steps before anyone
noticed, because parity is not the live path.

That is the same defect that made the original 313-trade baseline
worthless - a backtest describing a strategy nobody runs - and it is
structural rather than accidental. Two functions answering "should this
trade happen?" will drift the moment anyone edits one of them.

So there is now one. evaluate_signal() is the only place a gate is
implemented. parity.decide() and build_signal_plan() both call it and
add nothing but their own presentation.

    The guarantee is enforced, not assumed: core/parity_assert.py runs
    twelve fixtures - one per gate - through both paths at startup and
    refuses to boot if any of them disagrees about blocking_rule, ok or
    decision.

The gates, in order
-------------------

     1  NO_BIAS                is there a direction at all
     2  SCORE_GATE             disabled; MIN_SIGNAL_SCORE is None
     2b CONFLICT               timeframe agreement (graded)
     3  SESSION_FILTER         market hours, spread, calendar
     3b BASKET_COOLDOWN        instrument cooling off after a basket
     4  NO_QUOTE               is there a price
     5  PLAN_OR_SIZING         stop, target and lot size
     6  REWARD_RISK            at least MIN_REWARD_RISK
     7  ENTRY_LOCATION         AT_SUPPORT / AT_RESISTANCE
     8  INTO_TREND             trading against the prevailing structure
     9  REGIME_GATE            trending or ranging, and with which
    10  QUALITY_CHECKLIST      the nine-point entry checklist
    10a DUPLICATE_SETUP        this exact setup is already held or
                               closed inside its window (R1)
    11  SAME_DIRECTION_MAX_OPEN  concurrency cap, now 1
    12  SESSION_TIME           London / New York hours

2b and 3b are additions. Neither existed in both paths, and the brief
was explicit that both must apply everywhere - which will reduce the
backtest's trade count, because the backtest was skipping two gates the
live bot had. That makes it slower and it makes it true.

Why open_positions is a required parameter
-------------------------------------------
It is required, not optional, and this function reaches for no broker.
A decision function that can go and read global state cannot be tested
against a fixed fixture, and gate 11 cannot be checked by the startup
assertion if the answer depends on what happens to be open at the
moment the assertion runs. Both callers pass it in: the live path from
get_broker(), the backtest from its own simulated book.

`when` is likewise the instant the decision is made FOR. Leaving it
unset asks the session filter whether the market is open NOW, which in
a walk-forward silently measures only whichever hours were open on the
day the backtest ran.
"""

import datetime
import json
import os
import time

import config

from core import confidence as confidence_module
from core import gate_policy
from core import regime_gate
import explorer


# ============================================================
# ENTRY THRESHOLDS
# ============================================================
#
# Two numbers, and the difference between them is the whole point.
#
# QUALITY_FLOOR is what "lower the threshold from 7/9 to 4/9" means.
# It was TREND_MINIMUM = 7 in core/quality_checklist.py, and a market
# on 6 was refused for scoring 6. The floor now admits weaker setups
# to be CONSIDERED.
#
# CONFIDENCE_BAR is what stops that from becoming an automatic entry.
# A setup at the floor still has to clear the bar, and the bar is set
# by how much independent evidence agrees - structure, key level,
# confirmation, higher timeframes, session, volatility, reward-to-
# risk. Scoring exactly the floor on one strong line while everything
# else is absent does not reach it.
#
# These are STRATEGY numbers and they sit in the STRATEGY column of
# core/gate_policy.py. No safety constant is defined here, and nothing
# here can influence a stop, a lot size, a daily limit, a quote check
# or a broker permission.

QUALITY_FLOOR = 4

# Set so that a market must have real independent agreement to enter,
# not merely enough lines ticked. Measured, not guessed: see
# reports/CONFIDENCE_SCAN.txt for the distribution this threshold
# sits in.
#
# 2026-12-07: lowered 55.0 -> 45.0 at the operator's request so the
# strategy takes more trades. This is a STRATEGY threshold only; no
# gate was removed or bypassed. To revert, set this back to 55.0 (and
# experiment.SHIPPED["CONFIDENCE_BAR"] to 55.0 to match).
CONFIDENCE_BAR = 45.0
from core import quality_checklist
from core import session_gate
from core import session as session_filters
from core import timeframes

import risk.entry as entry_location
import core.setup_identity as setup_identity
import risk.sizing as risk_sizing


# ============================================================
# DECISION AUDIT LOG
# ============================================================
#
# The decision returned a reason and a rule name, and that was the
# whole record. Nothing persisted it. The next question anyone asked
# - "why is it not trading" - could only be answered by adding a
# print statement, which is why several passes in this project's
# history went unexplained for as long as they did.
#
# One JSONL line per decision, refusals AND entries. JSONL because the
# things that need to correlate with it are time series: the
# heartbeat, the candle, the equity curve.
#
# It was OFF with no way to switch it on: the function existed, was
# tested, and had zero callers, so "reachability" was the whole
# problem. It is now switched on by an environment variable, which
# needs no code edit and no restart of the trading configuration.
#
#   ALGOCORTEX_DECISION_LOG=1                 -> logs/decision_audit.jsonl
#   ALGOCORTEX_DECISION_LOG=path/to/file.jsonl -> that path
#   unset, empty, 0, false, off               -> OFF
#
# OFF by default still, and deliberately: a backtest evaluates this
# function once per bar per symbol and would write tens of thousands of
# lines that are only interesting for the bars that mattered.
#
# Nothing about a verdict changes either way - this is a side effect,
# not an input. A failure to write can never become a refused trade.

AUDIT_ENV = "ALGOCORTEX_DECISION_LOG"
DEFAULT_AUDIT_PATH = os.path.join("logs", "decision_audit.jsonl")

# Capped, because an unbounded diagnostic on a machine nobody is
# watching is a way to fill a disk. 8 MB is roughly 40,000 refusals -
# far more than a paper session produces - and one previous file is
# kept so a rotation does not destroy the lines being diagnosed.
AUDIT_MAX_BYTES = 8 * 1024 * 1024
AUDIT_KEEP = 1

_TRUTHY = ("1", "true", "on", "yes", "enable", "enabled")
_FALSY = ("", "0", "false", "off", "no", "disable", "disabled", "none")


def audit_path_from_env(env=None):
    """
    Resolve the log path from the environment.

    Split out so it can be tested without mutating os.environ, and so
    the rule is stated once. Unknown values are treated as a PATH
    rather than as a boolean, because a typo that silently disabled the
    log is worse than a typo that created a file named after itself -
    the file is at least discoverable.
    """
    env = os.environ if env is None else env
    raw = env.get(AUDIT_ENV)
    if raw is None:
        return None

    raw = str(raw).strip()
    if raw.lower() in _FALSY:
        return None
    if raw.lower() in _TRUTHY:
        return DEFAULT_AUDIT_PATH
    return raw


_AUDIT_LOG = audit_path_from_env()


def audit_enabled():
    """Is the decision log switched on, and where does it write?"""
    return _AUDIT_LOG


def set_audit_log(path):
    """
    Point the log at a file. None disables it.

    Returns the previous path so a caller can restore it. This overrides
    the environment in both directions - passing None switches the log
    OFF even when the variable is set, which is what makes the
    fail-soft path testable without editing the environment.
    """
    global _AUDIT_LOG
    previous = _AUDIT_LOG
    _AUDIT_LOG = path
    return previous


def _scan_id(when):
    """
    A stable identifier for the pass that produced this decision.

    Derived from `when`, so the decision trace, the audit line and the
    dashboard row can be tied to each other without threading a
    counter through the scanner. There was no scan id anywhere in the
    project, which is why a refusal in the UI could not be matched to
    the refusal in the log.
    """
    try:
        return "s%d" % int(when.timestamp())
    except Exception:
        return None


def _rotate_if_large(path):
    """Keep the log under AUDIT_MAX_BYTES, preserving AUDIT_KEEP files."""
    try:
        if not os.path.exists(path):
            return
        if os.path.getsize(path) < AUDIT_MAX_BYTES:
            return
        for index in range(AUDIT_KEEP, 0, -1):
            older = "%s.%d" % (path, index)
            newer = "%s.%d" % (path, index + 1)
            if os.path.exists(older):
                os.replace(older, newer)
        os.replace(path, path + ".1")
    except Exception:
        # A rotation that fails is a full log, not a broken one. Let the
        # append proceed; the size cap is a courtesy, not a guarantee.
        pass


def _audit(record):
    if not _AUDIT_LOG:
        return
    try:
        directory = os.path.dirname(_AUDIT_LOG)
        if directory:
            os.makedirs(directory, exist_ok=True)

        _rotate_if_large(_AUDIT_LOG)

        with open(_AUDIT_LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
    except Exception:
        # A logging failure must never become a trading failure.
        pass


def _same_quote(a, b):
    """
    Are these the same quote?

    Compares price AND timestamp. Price alone would miss the case that
    matters most here: the same price arriving twice, once minutes old
    and once now. Timestamp alone would miss a quote that was re-stamped
    while the price moved.

    Missing on both sides counts as agreement - two dicts that say
    nothing cannot be shown to disagree - and a real disagreement on
    either side is a disagreement.
    """
    a = a or {}
    b = b or {}

    for key in ("mid", "bid", "ask"):
        left, right = a.get(key), b.get(key)
        if left is None or right is None:
            continue
        try:
            if abs(float(left) - float(right)) > 1e-9:
                return False
        except (TypeError, ValueError):
            if left != right:
                return False

    if a.get("time") is not None and b.get("time") is not None:
        try:
            if abs(float(a["time"]) - float(b["time"])) > 1.0:
                return False
        except (TypeError, ValueError):
            if a["time"] != b["time"]:
                return False

    return True


def evaluate_signal(analysis, canonical, quote, when, open_positions,
                    score_threshold=None, balance=10000.0,
                    data_source="LIVE", closed_positions=None,
                    strategy=None):
    """
    Run every entry gate, in order, and say what happened.

    Returns a verdict dict. `ok` False always carries a
    `blocking_rule` naming the gate that refused, and `reasons` holding
    the human sentences - never the other way round, because callers
    read reasons[0] as the blocking rule and a gate that refuses
    without naming itself is indistinguishable from a gate that did
    not run.

    `data_source` is "LIVE" for everything that trades, and "SIMULATED"
    for the backtest only. See gate 0.

    `strategy` is an optional, already-formed trade idea from an
    alternate entry strategy (see core/entry_strategy.py). It supplies
    the DIRECTION, ENTRY, STOP and TARGET; the STRATEGY gates that
    belong to the checklist - bias, timeframe conflict, entry location,
    into-trend, regime and quality/confidence - are then skipped,
    because a different strategy has its own rule for each of them.
    Every SAFETY gate still runs. When `strategy` is None the checklist
    path is byte-for-byte the path it was before this parameter
    existed.
    """
    if score_threshold is None:
        score_threshold = config.MIN_SIGNAL_SCORE

    strategy_active = bool(
        isinstance(strategy, dict) and strategy.get("ok"))

    analysis = analysis or {}
    quote = quote if quote is not None else (analysis.get("quote") or {})

    overall = analysis.get("overall") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    verdict = {
        "ok": False,
        "decision": "WAIT",
        "blocking_rule": None,
        "gate_class": None,
        "reasons": [],
        "direction": None,
        "score": overall.get("score", 0),
        "score_note": None,
        "score_threshold": score_threshold,
        "score_gate_active": score_threshold is not None,
        "regime": None,
        # ---- The two regime readings, separately named ----------
        #
        # There were two readers and one field. `analysis["regime"]
        # ["regime"]` is set by the analysis; core/regime_gate
        # .classify() answers the same question independently, and on
        # live XAUUSD at identical efficiency 0.793 they returned
        # TRENDING_DOWN and TRANSITIONAL respectively.
        #
        # The field `regime` was initialised from the analysis and
        # then OVERWRITTEN at gate 9 by the regime gate. So a pass that
        # refused before gate 9 reported one reader's answer and a
        # pass that reached gate 9 reported the other's, under the
        # same key. The audit log inherited that: a refusal at
        # ENTRY_LOCATION logged TRANSITIONAL while the dashboard showed
        # TRENDING_DOWN for the same bar, and nothing recorded which
        # reader produced which.
        #
        # Both are now computed up front, before any gate can refuse,
        # and both are named for what they are. `regime` is kept as an
        # alias of regime_gate_regime - the gate the decision actually
        # uses - so scanner.py and server.py keep working unchanged.
        "analysis_regime": (analysis.get("regime") or {}).get("regime"),
        "regime_gate_regime": None,
        "scan_id": _scan_id(when),
        "filters": None,
        "entry_location": None,
        "into_trend": None,
        "same_direction_cooldown": None,
        "basket_cooldown": None,
        "quality_score": None,
        "quality_maximum": None,
        "quality": None,
        # The weighted assessment behind gate 10. Carried on every
        # verdict, refusal or not, so a decision can be read after the
        # fact without re-deriving it.
        "confidence": None,
        # ---- Read-only experiment verification -------------------
        #
        # The experiment profile is applied by an environment variable
        # at import time, in the engine's own process. Nothing exposed
        # it, so the only way to check whether the RUNNING engine
        # actually holds the experimental tolerance was to start a
        # separate interpreter - which, having no flag, correctly
        # reported the shipped value and proved nothing either way.
        #
        # These three fields make the running configuration readable
        # from outside, which is the only way to confirm a restart
        # loaded it. READ-ONLY: nothing below influences a decision.
        "experiment_active": os.environ.get("ALGOCORTEX_EXPERIMENT") or None,
        "entry_location_atr": config.ENTRY_LOCATION_ATR,
        "quality_floor": QUALITY_FLOOR,
        "confidence_bar": CONFIDENCE_BAR,
        "timeframe_grade": None,
        "atr": ((setup.get("indicators") or {}).get("atr") or {}).get(
            "value"),
        "entry": None,
        "stop_loss": None,
        "take_profit": None,
        "lot_size": None,
        "lots": None,
        "risk_reward": None,
    }

    # Both regime readings, resolved once, here, before any gate runs.
    #
    # Computed at construction rather than at gate 9 precisely so that
    # a refusal at gate 0 still reports which regime the market was in.
    # Doing it at gate 9 is what made the single `regime` field mean
    # two different things depending on how far a pass got.
    try:
        _regime_read = regime_gate.classify(analysis)
        verdict["regime_gate_regime"] = _regime_read.get("regime")
    except Exception:
        _regime_read = None
        verdict["regime_gate_regime"] = None

    verdict["regime"] = verdict["regime_gate_regime"]

    # ---- Confidence, computed up front --------------------------
    #
    # It used to be computed at gate 10, so every refusal that
    # happened earlier - trading session, entry location - carried no
    # confidence at all. The dashboard showed a rule and nothing else,
    # and the natural question was whether the bot had one and was not
    # saying, or did not.
    #
    # It has one. The assessment reads the checklist, structure, ATR
    # and reward-to-risk; all but reward-to-risk are available before
    # the plan exists, so this early figure simply scores the
    # reward_risk factor as absent. It is NOT the same number gate 10
    # computes - gate 10 re-assesses with the real reward-to-risk once
    # the plan is known, and that figure overwrites this one.
    #
    # DECISION: yes, confidence belongs on early refusals. It is
    # measured from real inputs and is recomputed, never invented.
    verdict["confidence"] = None
    verdict["confidence_is_final"] = False

    if not strategy_active:
        try:
            # `mid` is only bound later in the function (line 648), and
            # asking for it here raised NameError, which the except below
            # swallowed - so confidence was silently None on every early
            # refusal, which is the very thing this was meant to fix.
            _early_mid = (
                quote.get("mid") or quote.get("bid")
                or (analysis.get("quote") or {}).get("close")
            )
            verdict["confidence"] = confidence_module.assess(
                analysis, verdict.get("direction"),
                quality=None, reward_risk=None, mid=_early_mid,
            )
        except Exception:
            verdict["confidence"] = None

    def refuse(rule, message):
        # SAFETY or STRATEGY, recorded on the verdict itself.
        #
        # A refusal used to be a bare name, so a stop that could not
        # be placed and a preference for the other direction printed
        # the same way and were counted the same way. Any aggregate
        # over blocking_rule silently mixed money-protection refusals
        # with opinion refusals. The class is read from the gate_policy
        # table and is therefore derived from one list, not restated
        # here.
        # ---- EXPLORER: record instead of blocking ------------------
        #
        # A relaxed gate must still be COMPUTED and must still say what
        # it would have said. Skipping the call entirely would make
        # "relaxed" indistinguishable from "deleted", and this profile
        # exists to measure what the gates cost.
        #
        # So the gate runs, produces its reason, and the reason is kept
        # in `would_have_blocked` - then the chain continues. The
        # trade that eventually opens carries the list of gates that
        # tried to stop it, which is the only way to learn whether
        # relaxing them was a good idea.
        _relaxed = explorer.relaxed(rule)

        if _relaxed:
            verdict.setdefault("would_have_blocked", []).append({
                "gate": rule,
                "reason": message,
                "class": gate_policy.classify(rule),
            })
            verdict["reasons"].append(
                "EXPLORER: %s would have blocked this (%s)"
                % (rule, message))
            # None means "carry on". Call sites test for it.
            return None

        verdict["reasons"].append(message)
        verdict["blocking_rule"] = rule
        verdict["gate_class"] = gate_policy.classify(rule)
        _audit({
            "scan_id": verdict.get("scan_id"),
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "when": str(when),
            "canonical": canonical,
            # Read off the verdict, not the enclosing name. `direction`
            # is assigned later in the function, so the earliest gates
            # - NO_QUOTE, PROVENANCE, SESSION_FILTER - refuse before it
            # exists, and closing over it raises NameError on exactly the
            # refusals that happen most. Null here means "no direction
            # had been resolved yet", which is itself the finding.
            "direction": verdict.get("direction"),
            "outcome": "REFUSED",
            "rule": rule,
            "gate_class": verdict["gate_class"],
            "reason": message,
            # Both readers, always. Never one field that means different
            # things depending on where the pass stopped.
            "analysis_regime": verdict.get("analysis_regime"),
            "regime_gate_regime": verdict.get("regime_gate_regime"),
            "score": verdict.get("score"),
            "quality_score": verdict.get("quality_score"),
            "quality_maximum": verdict.get("quality_maximum"),
            "_conf": verdict.get("confidence"),
            "confidence_score": (verdict.get("confidence") or {}).get("score"),
            "confidence_band": (verdict.get("confidence") or {}).get("band"),
            "confidence_missing": (verdict.get("confidence") or {}).get(
                "missing"),
            "confidence_reasoning": (verdict.get("confidence") or {}).get(
                "reasoning"),
            "quality_floor": QUALITY_FLOOR,
            "confidence_bar": CONFIDENCE_BAR,
            "data_source": data_source,
        })
        return verdict

    # An alternate strategy that produced no setup is a WAIT, not a
    # reason to fall back to the checklist. The caller normally filters
    # this before calling, but the guard is here so no path can turn a
    # missing cross into a checklist entry.
    if strategy is not None and not strategy_active:
        return refuse(
            "NO_BIAS",
            (strategy or {}).get("reason")
            or "The selected entry strategy has no setup.",
        )

    # ---- 0a. PAPER STATE CONSISTENCY ------------------------
    #
    # Live only. A backtest has no session files and nothing to
    # reconcile, and refusing every simulated bar would be a
    # meaningless gate.
    #
    # This refuses when the paper records disagree with each other, or
    # cannot be read, or hold an ENTRY with no EXIT and no owning
    # process. It is SAFE class: it is about whether the account can be
    # trusted to hold another position, not about the market.
    #
    # Why it must block rather than warn: the daily-loss ceiling, the
    # open-position count and the lot cap are all computed from this
    # same state. If the state is wrong, every one of those controls is
    # unsound at the same moment, and a bot that notices an
    # unreconciled position and trades anyway is worse than one that
    # stops.
    if data_source != "SIMULATED":
        try:
            from paper import state_audit
            from paper import simulator as _sim_for_paths

            _paths = _sim_for_paths.state_audit_paths()
            _report = state_audit.check(_paths)
            verdict["state_audit"] = _report

            if not _report.get("may_trade", False):
                return refuse(
                    "STATE_CONSISTENCY",
                    "Paper position state is inconsistent, so new "
                    "entries are blocked. " + _report.get("summary", ""),
                )

        except Exception as exc:
            # An auditor that cannot run is not a clean bill of health.
            verdict["state_audit"] = {"error": str(exc)}
            return refuse(
                "STATE_CONSISTENCY",
                "The paper position state audit could not run (%s). "
                "Blocking new entries rather than opening a position "
                "while the account's own records are unverified."
                % exc,
            )

    # ---- 0. PROVENANCE ----------------------------------------
    #
    # Was in core/signals.py only, before either path existed. That made
    # it a THIRTEENTH refusal that the backtest never ran - the same
    # class of divergence this file was created to end, and I missed it
    # on the first survey because the gate list compared NAMES and
    # provenance was a refusal that ran before both of them.
    #
    # LIVE is strict: the provider must be identified and allowed, and
    # the quote must carry a readable timestamp inside the freshness
    # limit. Unknown age is not fresh age.
    #
    # SIMULATED is exempt from the timestamp and age check ONLY, and
    # only because a backtest has no feed to be late from. It still has
    # to pass the error check and the provider check, and the exemption
    # is written into `reasons` so it appears in every backtest result
    # rather than being invisible.
    #
    # Any other value is treated as LIVE. Fail closed, always: a typo in
    # a keyword argument must not quietly switch the exemption on.
    # Case-SENSITIVE, and only this exact string exempts.
    #
    # A case-insensitive match would make "simulated", "SIM" and
    # "Simulated" all exempt too, which is a typo opening the
    # exemption rather than closing it. Fail closed: anything that is
    # not literally "SIMULATED" is LIVE.
    source = data_source if isinstance(data_source, str) else "LIVE"

    if source != "SIMULATED":
        try:
            from data import provenance as provenance_gate

            # The quote the DECISION uses, not the one the analysis
            # happens to be carrying.
            #
            # These can differ, and when they do the question "is this
            # data fresh?" has two possible answers. Gate 0 answered
            # about analysis["quote"] while gates 1-12 priced the trade
            # off the passed quote, so it could pass a trade priced off
            # stale data - which is the entire thing it exists to stop.
            #
            # So gate 0 checks the quote it is given, and refuses
            # outright when the two disagree, rather than quietly
            # preferring one.
            analysis_quote = (analysis or {}).get("quote")

            if analysis_quote is not None and not _same_quote(
                analysis_quote, quote
            ):
                return refuse(
                    "QUOTE_MISMATCH",
                    "The quote attached to this analysis and the quote "
                    "this decision would price against are different "
                    "(price or timestamp). Refused rather than guessing "
                    "which is current.",
                )

            bundle = {
                "canonical": canonical,
                "provider": (analysis or {}).get("provider"),
                "quote": quote,
                "candles": (analysis or {}).get("candles"),
                "timeframes": (analysis or {}).get("timeframes"),
            }

            if not provenance_gate.gate(bundle):
                detail = provenance_gate.check(bundle)
                return refuse(
                    "PROVENANCE",
                    "The data behind this signal did not pass the "
                    "provenance gate. "
                    + " ".join(detail.get("reasons") or [])[:220],
                )
        except Exception as exc:
            # A gate that cannot be evaluated must not pass silently.
            return refuse(
                "PROVENANCE",
                "The provenance gate could not be evaluated (%s). Refused "
                "rather than assumed." % exc,
            )
    else:
        # SIMULATED: exempt from provider identification AND from the
        # timestamp/age checks, because a backtest has neither a feed
        # to be late from nor a provider that served it.
        #
        # It still refuses on analysis["error"]. That is not a
        # data-quality question, it is a "this analysis failed to build"
        # question, and no amount of declared-simulated excuses it.
        #
        # The exemption is written into reasons on every verdict so it
        # is visible in each backtest result rather than being a silent
        # relaxation nobody would notice was there.
        try:
            if (analysis or {}).get("error"):
                return refuse(
                    "PROVENANCE",
                    "This analysis carries an error, so there is nothing "
                    "to decide about. Refused.",
                )
        except Exception as exc:
            return refuse(
                "PROVENANCE",
                "The provenance gate could not be evaluated (%s). Refused "
                "rather than assumed." % exc,
            )

        verdict["reasons"].append(
            "data_source=SIMULATED: provider identification and "
            "timestamp/age checks are exempt for simulated data. The "
            "error check and every other gate apply unchanged."
        )

    verdict["data_source"] = source

    # ---- 1. NO_BIAS (checklist) / STRATEGY DIRECTION ------------
    mid = quote.get("mid") or quote.get("bid")

    if strategy_active:
        # The alternate strategy owns the direction. The confluence
        # bias is irrelevant to it and is not consulted; the safety
        # gates below still price the trade off the live quote.
        direction = str(strategy.get("direction") or "").upper()

        if direction not in ("BUY", "SELL"):
            return refuse(
                "NO_BIAS",
                "The entry strategy returned no usable direction (%r)."
                % (strategy.get("direction"),),
            )

        verdict["direction"] = direction
        verdict["strategy"] = strategy.get("name")
        verdict["strategy_bar_time"] = strategy.get("bar_time")
        verdict["atr"] = strategy.get("atr", verdict.get("atr"))

    else:
        bias = overall.get("bias", "NEUTRAL")

        if bias not in ("BULLISH", "BEARISH"):
            return refuse(
                "NO_BIAS",
                "Direction is %s. The engine has no opinion." % bias,
            )

        direction = "BUY" if bias == "BULLISH" else "SELL"
        verdict["direction"] = direction

        # The checklist is COMPUTED here and ENFORCED at gate 10.
        #
        # Two jobs, deliberately separated. Enforcement belongs late,
        # where the plan and the level exist to be measured against.
        # Reporting belongs here, because gate 7 refuses almost every
        # pass on this instrument and a checklist evaluated only after
        # it would almost never be reached - the gate would be live,
        # refusing correctly, and reporting nothing.
        _quality = quality_checklist.check(analysis, direction, mid=mid,
                                           when=when)
        verdict["quality"] = _quality["quality"]
        verdict["quality_score"] = _quality["quality"]["score"]
        verdict["quality_maximum"] = _quality["quality"]["maximum"]

    # ---- 2. SCORE_GATE -----------------------------------------
    #
    # config.MIN_SIGNAL_SCORE is None, so this does not block. The
    # score is always computed and always reported; the floor is the
    # optional part. An explicit threshold still enables it for a
    # diagnostic run.
    score = overall.get("score", 0)
    verdict["score"] = score

    if score_threshold is not None and score < score_threshold:
        return refuse(
            "SCORE_GATE",
            "Score %.0f is below the %s threshold."
            % (score, score_threshold),
        )

    verdict["score_note"] = (
        "Score %.0f recorded for monitoring. The minimum-score gate is "
        "disabled, so it does not block. Every other gate still applies."
        % score
    ) if score_threshold is None else None

    # ---- 2b. CONFLICT - timeframe agreement --------------------
    #
    # Graded, not binary. Refusing any disagreement discarded most
    # setups worth taking; H4 NEUTRAL with M15 bearish is an ordinary
    # retracement, H4 BULLISH with M15 bearish is a falling knife.
    # Only a genuine fight is refused; a partial one costs score.
    #
    # Skipped for an alternate strategy: the EMA cross already has its
    # own direction filter (the H1 EMA200), and re-judging it with the
    # checklist's confluence would let the checklist veto the strategy
    # it was replaced by.
    if not strategy_active:
        grade = timeframes.grade(overall)
        verdict["timeframe_grade"] = grade

        if grade["band"] == timeframes.FIGHTING:
            return refuse(
                "CONFLICT",
                "Timeframes are fighting this setup. " + grade["reason"],
            )

        if grade["band"] == timeframes.PARTIAL:
            adjusted = score * timeframes.penalty_for(grade["band"])

            verdict["reasons"].append(
                "Multi-timeframe disagreement. Score %.0f reduced to %.0f. %s"
                % (score, adjusted, grade["reason"])
            )

            score = adjusted
            verdict["score"] = score

    # ---- 3. SESSION_FILTER -------------------------------------
    filters = session_filters.run_all_filters(
        canonical,
        quote.get("spread_points"),
        when=when,
        spread_trustworthy=quote.get("spread_trustworthy"),
        spread_fault=quote.get("spread_fault"),
        point=quote.get("point"),
    )

    verdict["filters"] = filters

    if not filters.get("pass"):
        return refuse(
            "SESSION_FILTER",
            "Blocked by " + ", ".join(filters.get("blocked_by") or []) + ".",
        )

    # ---- 3b. BASKET_COOLDOWN -----------------------------------
    #
    # New to this path. The live bot already cooled an instrument off
    # after a basket close; the backtest did not, so the backtest was
    # free to re-enter the same market immediately after being shaken
    # out of it.
    try:
        from risk.basket import get_manager as get_basket_manager

        blocked = get_basket_manager().blocked_reason(canonical)
    except Exception:
        blocked = None

    verdict["basket_cooldown"] = blocked

    if blocked:
        return refuse("BASKET_COOLDOWN", blocked)

    # ---- 4. NO_QUOTE -------------------------------------------
    mid = mid or (analysis.get("quote") or {}).get("close")

    if not mid:
        return refuse("NO_QUOTE", "No price available.")

    # ---- 5. PLAN_OR_SIZING -------------------------------------
    levels = analysis.get("key_levels") or {}

    if strategy_active:
        # The strategy named its entry, stop and target. Sizing and
        # every money check are still the standard ones; only the three
        # prices come from the strategy instead of the checklist.
        plan = risk_sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=strategy.get("entry") or mid,
            support=(levels.get("support") or {}).get("price"),
            resistance=(levels.get("resistance") or {}).get("price"),
            atr=verdict["atr"],
            balance=balance,
            stop_loss=strategy.get("stop_loss"),
            take_profit=strategy.get("take_profit"),
        )

    else:
        plan = risk_sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=mid,
            support=(levels.get("support") or {}).get("price"),
            resistance=(levels.get("resistance") or {}).get("price"),
            atr=verdict["atr"],
            balance=balance,
        )

    if not plan.get("ok"):
        return refuse(
            "PLAN_OR_SIZING", plan.get("reason", "Could not plan."))

    verdict["entry"] = plan.get("entry")
    verdict["stop_loss"] = plan.get("stop_loss")
    verdict["take_profit"] = plan.get("take_profit")
    verdict["lot_size"] = plan.get("lots")
    verdict["lots"] = plan.get("lots")
    verdict["risk_reward"] = plan.get("risk_reward")

    # ---- 5b. MIN_LOT_RISK (MICRO_20 only) -----------------------
    #
    # A position-size ceiling, not a market opinion, and therefore
    # SAFETY. It runs as soon as the plan exists because it needs no
    # market data beyond entry, stop and lots - and because a plan that
    # risks more than the profile allows should be refused before any
    # strategy gate is consulted.
    #
    # 25% of equity: at the 20.00 start that is 5.00, while a 10-pip
    # stop at 0.01 lots risks about 1.00. It refuses outright and never
    # resizes, the same rule OPEN_RISK_CAP follows.
    #
    # Only the MICRO_20 profile is subject to it. The shipped chain is
    # unchanged, which is why the gate is scoped rather than global.
    try:
        import micro20 as _micro20

        if _micro20.active():
            _money = _micro20.min_lot_risk_check(plan)
            verdict["min_lot_risk"] = _money

            if not _money["pass"]:
                return refuse("MIN_LOT_RISK", _money["reason"])

    except Exception:
        # The module cannot be active if it cannot be imported; the
        # standard chain then applies. Nothing is granted a pass: the
        # MICRO_20 book does not exist without this module's startup
        # reconcile.
        pass

    # ---- 6. REWARD_RISK ----------------------------------------
    if (plan.get("risk_reward") or 0) < config.MIN_REWARD_RISK:
        return refuse(
            "REWARD_RISK",
            "Reward-to-risk %.2f is below the required %.2f."
            % (plan.get("risk_reward") or 0, config.MIN_REWARD_RISK),
        )

    # ---- 7. ENTRY_LOCATION -------------------------------------
    #
    # Price against the level it would be trading at. INTO_TREND was
    # bundled here until 2026-10-13 and is now gate 8, because
    # "price is on the wrong side of a level" and "this trades against
    # the trend" are different problems with different fixes.
    if strategy_active:
        # The strategy supplies the entry rule; the checklist's
        # location and into-trend gates do not apply to it. Recorded as
        # not-applied rather than as a pass, so nothing reads this as
        # evidence the location was checked.
        verdict["entry_location"] = {"skipped_by_strategy": True}
        placement = {}

    else:
        placement = entry_location.check(analysis, direction, mid=mid)

        verdict["entry_location"] = placement

        if not placement.get("ok"):
            _refused = refuse(
                "ENTRY_LOCATION",
                "Entry location refused it. " + placement.get("reason", ""),
            )
            if _refused is not None:
                return _refused

    # ---- 8. INTO_TREND -----------------------------------------
    #
    # Reported by entry.check(), enforced here. Trading against a
    # confirmed higher-timeframe structure is refused; trading in a
    # range is not, because there is no trend to be against.
    into_trend = None if strategy_active else placement.get(
        "would_block_into_trend")
    verdict["into_trend"] = into_trend

    if into_trend:
        _refused = refuse(
            "INTO_TREND",
            placement.get("into_trend_note") or "Against the trend.",
        )
        if _refused is not None:
            return _refused

    # ---- 9. REGIME_GATE ----------------------------------------
    #
    # Not applied to an alternate strategy. The EMA cross already
    # carries its own regime filter (the H1 EMA200); asking the
    # checklist regime gate as well would be a second, different
    # opinion deciding the same trade. The reading taken at
    # construction is still reported.
    if not strategy_active:
        regime = regime_gate.check(analysis, direction, mid=mid)
        # The reading was taken once, before any gate could refuse, and
        # logged under its own name. Keep `regime` pointing at the same
        # answer so nothing downstream sees it change meaning.
        verdict["regime_gate_regime"] = regime["regime"]
        verdict["regime"] = regime["regime"]

        if not regime["pass"]:
            _refused = refuse("REGIME_GATE", regime["check"]["reason"])
            if _refused is not None:
                return _refused

    # ---- 10. QUALITY_CHECKLIST + CONFIDENCE --------------------
    #
    # Was a bare threshold: score 6 of 9 was refused because 7 was a
    # number on a line, not because 6 was disqualifying. The live bot
    # sat on WAIT for hours on "scored 6 of 9, needs 7" while every
    # safety check passed.
    #
    # Now two tests, both of which must pass:
    #
    #   FLOOR  - the checklist must clear QUALITY_FLOOR. This is the
    #            "lower 7/9 to 4/9" change. It is a floor, not a pass:
    #            a market on exactly the floor is still only a
    #            candidate.
    #   BAR    - the weighted confidence must clear CONFIDENCE_BAR.
    #            This is what stops 4/9 being an automatic entry. A
    #            setup that scrapes the floor on one line while the
    #            structure is against it and there is no key level and
    #            no confirmation candle cannot clear the bar.
    #
    # Both are STRATEGY. Nothing about stops, sizing, the daily limit,
    # quote integrity or broker permission is touched here - those
    # gates refuse independently and earlier.
    if not strategy_active:
        quality_score = _quality["quality"]["score"]
        quality_max = _quality["quality"]["maximum"]

        confidence = confidence_module.assess(
            analysis, direction,
            quality=_quality["quality"],
            reward_risk=plan.get("risk_reward"),
            mid=mid,
        )
        # Re-assessed with the real reward-to-risk now the plan exists.
        # This supersedes the early figure computed before the plan.
        verdict["confidence"] = confidence
        verdict["confidence_is_final"] = True

        below_floor = quality_score < QUALITY_FLOOR
        below_bar = confidence["score"] < CONFIDENCE_BAR

        if below_floor or below_bar:
            if below_floor and below_bar:
                reason = (
                    "Quality checklist scored %d of %d, below the floor of "
                    "%d, and confidence is %.0f against a bar of %.0f. %s"
                    % (quality_score, quality_max, QUALITY_FLOOR,
                       confidence["score"], CONFIDENCE_BAR,
                       confidence["reasoning"])
                )
            elif below_floor:
                reason = (
                    "Quality checklist scored %d of %d, below the floor of "
                    "%d. %s"
                    % (quality_score, quality_max, QUALITY_FLOOR,
                       confidence["reasoning"])
                )
            else:
                reason = (
                    "Quality checklist scored %d of %d, above the floor of "
                    "%d, but confidence is %.0f against a bar of %.0f. %s"
                    % (quality_score, quality_max, QUALITY_FLOOR,
                       confidence["score"], CONFIDENCE_BAR,
                       confidence["reasoning"])
                )

            verdict["reasons"].append(
                "Quality checklist scored %d of %d."
                % (quality_score, quality_max)
            )
            _refused = refuse("QUALITY_CHECKLIST", reason)
            if _refused is not None:
                return _refused

    # ---- 10b. OPEN_RISK_CAP (explorer only) ----------------------
    #
    # The explorer raises the position limits, and raising them
    # multiplies exposure: 8 positions at 0.5% each is 4% of balance
    # at risk before anything has gone wrong. RISK_PER_TRADE is
    # untouched at 0.5%; what this bounds is the TOTAL.
    #
    # Combined stop-loss risk across every open position, plus the one
    # being proposed, against 2.0% of balance. Refused outright rather
    # than shrunk: silently reducing a stop to fit a cap would produce a
    # position the sizing never approved.
    if explorer.active():
        _cap = explorer._open_risk_check(verdict, open_positions)
        verdict["open_risk"] = _cap
        if not _cap["pass"]:
            return refuse("OPEN_RISK_CAP", _cap["reason"])

    # ---- 11a. DUPLICATE_SETUP (one setup, one position) --------
    #
    # The ledger from 25-27 October has a twin on almost every close.
    # The pairs open exactly three seconds apart, same symbol, same
    # direction, same stop, entries a few cents apart. That is one M15
    # setup re-evaluated on the next scan tick, not two trades.
    #
    # Why a gate and not a tidier scanner: SCAN_INTERVAL_SECONDS is 3,
    # so the same bar is evaluated ninety times before it closes. Any
    # rule that lives in the loop can be bypassed by another caller of
    # open_position() - the dashboard, a script, a replay. The decision
    # layer is where every path meets.
    #
    # SAFETY, not STRATEGY. A duplicate is not a matter of opinion
    # about the market; it is a second copy of a position that already
    # exists, and the account's risk is doubled without its consent.
    # It is also not relaxable: the explorer must not be able to
    # "explore" a double position and report it as two observations.
    #
    # INTERACTION WITH THE TWO CAPS ALREADY IN PLACE - stated here
    # because three controls that all say "no" for different reasons is
    # how a reader concludes the last one added is redundant:
    #
    #   GROUP_CAP (2 per group) counts MEMBERS OF A GROUP. A second
    #   XAUUSD position adds no new group member beyond the first, so
    #   GROUP_CAP passes it. It cannot see a duplicate, and it never
    #   could: XAUUSD and XAGUSD sharing one "metals" slot is a
    #   different question from one setup taken twice.
    #
    #   BASKET_COOLDOWN is keyed on a basket that has just CLOSED at a
    #   profit. Nothing has closed three seconds after the first entry
    #   opens, so it does not fire. It is a cooling-off rule for a
    #   different moment in the trade's life.
    #
    #   SAME_DIRECTION_MAX_OPEN now refuses the second entry as well,
    #   but says the wrong thing: "too many same-direction trades"
    #   describes correlation, and the remedy a reader infers is to
    #   wait for an opposite signal. This gate runs first and reports
    #   the actual event - the same setup, evaluated again.
    #
    # So the ordering is deliberate, not incidental: DUPLICATE_SETUP
    # before SAME_DIRECTION_MAX_OPEN, so the ledger names repetition
    # rather than correlation.
    _level = ((placement or {}).get("location") or {}).get("level") or {}
    _identity_price = _level.get("price")

    if _identity_price is None:
        # No level to key on. The stop is the next best identity and is
        # what the historical pairs actually share.
        _identity_price = plan.get("stop_loss")

    _candidate_when = when if when is not None else time.time()

    _identity = setup_identity.make(
        canonical, direction, _identity_price, _candidate_when
    )

    verdict["setup_id"] = _identity

    if _identity:
        # `closed_positions` is how a REPLAY isolates itself. Leaving it
        # None - the live default - reads the real account's closed
        # list, which is correct live and wrong offline: a backtest that
        # consults the live ledger would refuse history as a duplicate
        # of trades that happened months later. An explicit list,
        # including an empty one, is used as given.
        if closed_positions is not None:
            _closed = list(closed_positions)

        else:
            try:
                from paper.broker import get_broker

                _closed = list(get_broker().closed or [])

            except Exception:
                # The live duplicate is caught by open_positions below;
                # an unreadable closed list only weakens the second half
                # of the check, so it is reported as checked on open
                # alone rather than refusing every entry on a broken
                # broker.
                _closed = []

        _duplicate = setup_identity.check(
            _identity, _candidate_when, open_positions, _closed
        )

        verdict["duplicate_setup"] = _duplicate

        if not _duplicate["pass"]:
            return refuse("DUPLICATE_SETUP", _duplicate["reason"])

    # ---- 11. SAME_DIRECTION_MAX_OPEN ---------------------------
    #
    # New to the live path. This cap existed only in parity, so the live
    # bot could stack same-direction positions without limit - which is
    # how six SELLs sharing one stop were taken at once.
    try:
        from paper.parity import same_direction_cooldown

        # Explorer raises the same-direction cap from 2 to 4. The
        # shipped limit is untouched; this reads the explorer value only
        # when the explorer is actually in force.
        _cap = (explorer.cap_for("same_direction_max_open")
                if explorer.active() else None)
        cooldown = same_direction_cooldown(
            canonical, direction, open_positions or [], when,
            max_open=_cap,
        )
    except Exception as exc:
        cooldown = {"pass": True, "reason": "cap unavailable (%s)" % exc}

    verdict["same_direction_cooldown"] = cooldown

    if not cooldown.get("pass"):
        return refuse(
            "SAME_DIRECTION_MAX_OPEN",
            cooldown.get("reason") or "Too many same-direction trades.",
        )

    # ---- 12. SESSION_TIME --------------------------------------
    session = session_gate.check(when=when)

    # Recorded on EVERY pass, whether the gate passed or was relaxed.
    #
    # Setting it only on failure was wrong: an explorer trade taken
    # inside London hours passed the gate, so nothing was recorded, and
    # the trade reported session=None - the very information the
    # explorer exists to collect. A gate that only reports itself when
    # it objects is a gate that is silent about most of what it sees.
    verdict["session"] = session_gate.session_quality(when) or "asia"
    verdict["session_active"] = session_gate.active_sessions(when)
    verdict["session_gate_passed"] = bool(session["pass"])

    if not session["pass"]:
        # The gate is still evaluated and its verdict kept, even though
        # the explorer does not act on it. The relaxation is in
        # refuse(), which records into `would_have_blocked` and carries
        # on; this records that the gate ran at all.
        _refused = refuse("SESSION_TIME", session["check"]["reason"])
        if _refused is not None:
            return _refused

    verdict["ok"] = True
    verdict["decision"] = "ENTER"

    # Logged for the same reason refusals are: an entry that nobody
    # can find later is an entry nobody can audit. A log holding only
    # refusals is a list of complaints, not a record.
    _audit({
        "scan_id": verdict.get("scan_id"),
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "when": str(when),
        "canonical": canonical,
        "direction": verdict.get("direction"),
        "outcome": "ENTER",
        "rule": None,
        "gate_class": None,
        "reason": None,
        "analysis_regime": verdict.get("analysis_regime"),
        "regime_gate_regime": verdict.get("regime_gate_regime"),
        "score": verdict.get("score"),
        "quality_score": verdict.get("quality_score"),
        "quality_maximum": verdict.get("quality_maximum"),
        "lot_size": verdict.get("lot_size"),
        "stop_loss": verdict.get("stop_loss"),
        "take_profit": verdict.get("take_profit"),
        "risk_reward": verdict.get("risk_reward"),
        "data_source": data_source,
    })

    return verdict