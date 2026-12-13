"""
Core - Signals
==============

Turns an analysis into a trade decision, then into a paper order.

The order of operations is deliberate and load-bearing:

    0. Data provenance   did this data come from a source that may
                         trade it, and is it current?
    1. Score check       is the signal good enough?
    2. Session filters   is this market even open?
    3. Risk gates        is the account in a state to trade?
    4. Build the plan    stop, target, size, all arithmetic
    5. Entry location    is this price a sane place to enter?
    6. Cooldown          was this instrument just closed?
    7. Pre-trade log     written before the position opens
    8. AI review         second opinion, commentary only
    9. Open              finally

Step 0 runs before the score is even read. A perfect score on a
substituted price is still a decision about the wrong instrument, and
every stage below it would treat that price as sound.

Steps 7 happens before step 9 so the reasoning survives a crash
halfway through opening.

A score of MIN_SIGNAL_SCORE is necessary and never sufficient. The
gate order above is the whole of the answer to "why did it not trade":
each stage can refuse, and every refusal carries its reason into the
decisions record the dashboard shows.
"""

import time

import config
from core import guard
from core import session as session_filters
from core import regime_gate
from core import quality_checklist
from core import entry_strategy
from core.decision import evaluate_signal
from core import timeframes
from risk import sizing as risk_sizing
from risk import entry as entry_location
from risk.basket import get_manager as get_basket_manager
from data import provenance as provenance_gate
from paper.broker import get_broker
from storage.db import get_db


# ============================================================
# PLAN
# ============================================================

def _name_the_wait(verdict):
    """
    Give every WAIT a rule name, so none is ever anonymous.

    The verdict decides whether a pass is allowed. This only decides
    what the refusal is CALLED - it can never turn a refusal into a
    pass, and it never runs on a pass.

    A named rule from the verdict always wins, because the gate that
    stopped the pass knows better than a text match does. Only when the
    verdict named nothing is the name derived from the reason text, and
    NO_SETUP is the floor, so there is no path back to a null rule.

    Label-only. The decision, the verdict and every gate are untouched.
    """
    named = verdict.get("blocking_rule")
    if named:
        return "CONFLICT" if named == "CONFLICT" else "BLOCKED"

    text = " ".join(str(r) for r in (verdict.get("reasons") or []))

    for pattern, rule in _WAIT_RULES:
        if pattern in text:
            verdict["blocking_rule"] = rule
            return "BLOCKED"

    verdict["blocking_rule"] = "NO_SETUP"
    return "BLOCKED"


# Reason text -> rule name. Most specific first, because the ranging
# text also appears inside longer multi-timeframe phrasing.
_WAIT_RULES = (
    ("Multi-timeframe disagreement", "REGIME_MTF"),
    ("too low to call a trend", "REGIME_RANGING"),
    ("reads as ranging", "REGIME_RANGING"),
    ("Learned adjustment", "LEARNING_ADJUSTMENT"),
    ("Direction is", "NO_BIAS"),
    ("suspended", "PATTERN_SUSPENDED"),
)


def _filter_status(filters):
    """
    The session-filter verdict as one line of text for the database.

    Short and factual. The full verdict is a structure with a rule per
    check, and this column is for answering "what stopped this" at a
    glance rather than reproducing the whole filter.
    """
    if not filters:
        return None

    passed = filters.get("pass")
    blocked = filters.get("blocked_by") or []

    if passed and not blocked:
        return "PASS: all session filters allowed it"

    return "BLOCKED: " + ", ".join(str(b) for b in blocked)


def build_signal_plan(analysis, decision_threshold=None,
                        apply_learning=True, when=None):
    """
    A trade plan, or a stated reason there isn't one.

    Every WAIT carries a reason. The dashboard shows this verbatim,
    so the Signals screen explains itself rather than sitting silent.

    When apply_learning is on, the score is adjusted by what has
    actually been observed for the patterns driving this signal, and
    scaled by the market regime. Both adjustments are reported so a
    degraded signal is visible rather than mysteriously absent.
    """
    if decision_threshold is None:
        decision_threshold = config.MIN_SIGNAL_SCORE

    overall = analysis.get("overall") or {}
    canonical = analysis.get("canonical")
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf, {})

    base_score = overall.get("score", 0)
    score = base_score

    result = {
        "canonical": canonical,
        "label": analysis.get("label"),
        "broker_symbol": analysis.get("broker_symbol"),
        "timeframe": setup_tf,
        "score": base_score,
        "base_score": base_score,
        "bias": overall.get("bias", "NEUTRAL"),
        "agreement": overall.get("agreement", "NONE"),
        "plan": None,
        "decision": "WAIT",
        "reasons": [],
        "learning": None,
        "strategy_version": getattr(
            config, "STRATEGY_VERSION_TAG", "ema_cross"),
    }

    # ---- ENTRY STRATEGY ---------------------------------------
    #
    # The shipped "checklist" strategy is the path below, untouched.
    # "ema_cross" replaces the trade IDEA only: a cross on the last
    # closed M15 bar, in the direction of the H1 EMA200, with an ATR
    # stop and target. The decision layer still runs every safety gate
    # (provenance, session/spread/news, cooldown, sizing, mandatory
    # SL/TP, duplicate setup, same-direction cap, session time).
    strategy = None

    if entry_strategy.active(canonical) != entry_strategy.CHECKLIST:
        strategy = entry_strategy.verdict(
            analysis, quote=analysis.get("quote")
        )

        result["strategy"] = entry_strategy.active(canonical)
        result["entry_strategy"] = strategy
        if strategy.get("name") == entry_strategy.EMA_CROSS:
            result["ema_cross"] = strategy

        if not strategy.get("ok"):
            result.update({
                "decision": "WAIT",
                "pass": False,
                "ok": False,
                "blocking_rule": "NO_SETUP",
                "gate_class": "STRATEGY",
                "reasons": [
                    strategy.get("reason")
                    or "The selected entry strategy has no setup."
                ],
            })

            return result

        # The AI veto reads `bias`; a strategy direction is the only
        # honest answer there. Nothing else about the field changes.
        result["bias"] = (
            "BULLISH" if strategy.get("direction") == "BUY" else "BEARISH"
        )

    # ---- STEP 0. DATA PROVENANCE -------------------------------
    #
    # Before the score is read at all.
    #
    # The resolver will serve gold from Yahoo when no terminal is
    # open, because a dashboard that shows nothing is worse than one
    # showing a substitute. That is a reasonable reason to display a
    # number and an unreasonable one to trade on it: GC=F is a
    # futures contract on COMEX with its own session and its own
    # basis, and the risk engine sizes this position as though the
    # quote and the symbol specification described the same thing.
    #
    # The refusal is recorded rather than raised, so the dashboard
    # shows why there is no trade instead of showing nothing.
    #
    # result is built above this so that a refusal has somewhere to
    # put its reasons, which is the whole point of the gate: a
    # BLOCKED that says nothing is indistinguishable on the
    # dashboard from a quiet market.
    # PROVENANCE used to be checked HERE, before anything else - a
    # thirteenth refusal that the backtest never ran, because
    # paper/parity.decide() had no equivalent. It is now gate 0 inside
    # core/decision.evaluate_signal(), where both paths run it.
    #
    # This path always passes data_source="LIVE" and is therefore
    # always strict. The SIMULATED exemption belongs to the simulator
    # and cannot reach here.

    # ---- Learning adjustments -------------------------------
    #
    # Not applied to an alternate strategy. The learned weights are
    # fitted to the checklist's pattern signals; applying them to a
    # trade idea that never consulted those patterns would be a
    # different strategy wearing this one's name.
    if apply_learning and strategy is None:
        from learning import patterns as learning_patterns
        from learning import regime as regime_module

        learned = learning_patterns.score_signal(analysis)
        score = learned["learned_score"]

        # Regime scaling, applied after the pattern weighting so a
        # ranging market does not get double-penalised by both.
        market_regime = analysis.get("regime") or {}

        if market_regime:
            regime_multiplier = regime_module.regime_bias(market_regime)
            score = max(0.0, min(100.0, score * regime_multiplier))

            if abs(regime_multiplier - 1.0) >= 0.05:
                learned["regime"] = market_regime
                learned["regime_multiplier"] = regime_multiplier

        result["learning"] = learned

        if learned.get("applied"):
            moved = score - base_score

            if abs(moved) >= 1:
                direction = "up" if moved > 0 else "down"
                parts = ", ".join(
                    f"{a['pattern']} x{a['weight']}"
                    for a in learned["applied"]
                )
                result["reasons"].append(
                    f"Learned adjustment {direction} to {score:.0f} "
                    f"based on what these patterns have actually done: "
                    f"{parts}."
                )

        if market_regime.get("regime") == "RANGING":
            result["reasons"].append(
                f"Market reads as ranging ({market_regime.get('detail')}) "
                "so conviction is reduced."
            )

        if learned.get("suspended_hit"):
            result["reasons"].append(
                "A driving pattern is suspended: it has lost too often "
                "on past trades to trade again."
            )
            result["decision"] = "SUSPENDED"
            return result

        result["score"] = score

    ai = analysis.get("ai") or {}

    if ai:
        result["ai"] = ai

    # ------------------------------------------------------------
    # GATES - delegated to core/decision.py
    # ------------------------------------------------------------
    #
    # This block used to contain a second copy of every entry gate. It
    # and paper/parity.decide() drifted apart: the live bot ran a
    # basket cooldown the backtest did not, the backtest ran a
    # same-direction cap the live bot did not, and the Phase 2 regime
    # gate and the quality checklist were added to parity first - so
    # they were gating backtests and doing nothing in production for
    # two steps before anyone looked.
    #
    # Both paths now call evaluate_signal(). One implementation, and
    # core/parity_assert.py checks twelve fixtures through both at boot
    # and refuses to start if they disagree.
    #
    # What stays here is signal CONSTRUCTION - the learned score, the
    # pattern weighting, the regime multiplier, the AI note - because
    # that is what this function is for. What it no longer does is
    # decide anything.

    canonical = analysis.get("canonical")

    # The quote and the instant, fetched here because the gate block that
    # used to fetch them was replaced by the delegation below. Both are
    # required by evaluate_signal and neither is guessed.
    #
    # `when` stays None: this path always decides about NOW. That is
    # correct in production and is exactly why the walk-forward passes
    # its own `when` through parity.decide() instead of coming here -
    # a backtest must not ask the session filter what time it is.
    # An analysis that already carries its own quote is trusted over a
    # fresh fetch.
    #
    # This is what lets the same analysis be replayed - by the parity
    # assertion, by a diagnostic, by anything asking "what would this
    # have decided?" - instead of silently re-reading the market and
    # answering about a different moment. It is also the only way the
    # two decision paths can be compared at all: parity is handed a
    # quote, and if this path ignored it and fetched its own, the two
    # would disagree about data before disagreeing about anything else.
    if analysis.get("quote"):
        quote = analysis.get("quote") or {}
    else:
        try:
            from providers import resolver

            quote = resolver.quote(canonical) or {}
        except Exception:
            quote = analysis.get("quote") or {}

    when = None

    # Open positions are read HERE and passed in.
    #
    # evaluate_signal takes them as a required argument and reaches for
    # no broker of its own, so gate 11 can be exercised by a fixture
    # instead of depending on whatever happens to be open when the
    # assertion runs.
    try:
        from paper.broker import get_broker

        _open_positions = get_broker().open_positions()
    except Exception:
        _open_positions = []

    _verdict = evaluate_signal(
        analysis=analysis,
        canonical=canonical,
        quote=quote,
        when=when,
        open_positions=_open_positions,
        score_threshold=decision_threshold,
        strategy=strategy,
    )

    # ---- Counterfactual ledger (R2, record-only) ------------------
    #
    # One record per M15 bar per instrument, written whether the verdict
    # was ENTER or REFUSED. Written HERE, immediately after the verdict
    # and before anything can consume it, because the whole point is to
    # capture the decision the engine actually made rather than a
    # reconstruction of it.
    #
    # `observe` is wrapped internally and returns None on any failure.
    # The bare try/except is the second net: this file is the trading
    # path, and no study may raise inside it - not on import, not on a
    # disk error, not on a shape change in the analysis dict.
    if strategy is None:
        try:
            from paper import counterfactual_store

            counterfactual_store.observe(
                analysis, _verdict, when, canonical=canonical, quote=quote,
            )
        except Exception:
            pass

    # Everything the gates learned, carried onto the signal whether or
    # not they were the ones that refused.
    result["blocking_rule"] = _verdict.get("blocking_rule")
    # `ok` as well as `pass`. This wrapper set `pass` on refusal and left
    # it absent on success, so a reader using `ok` saw False for a trade
    # that had cleared every gate. The parity assertion caught it by
    # comparing two fields that were supposed to agree.
    result["ok"] = _verdict.get("ok")

    # Keys that are the signal's own shape rather than attribution.
    # Everything else on the signal is stamped onto the position, so
    # `_EXECUTION_FIELDS` is the list that must NOT be carried - a
    # shorter one means more attribution, not less.
    global _EXECUTION_FIELDS
    _EXECUTION_FIELDS = {
        "canonical", "label", "group", "direction", "lots", "entry",
        "stop_loss", "take_profit", "mid", "patterns", "plan", "risk",
        "score", "plan_shaped", "signal", "filters", "quality",
    }
    result["pass"] = _verdict.get("ok")
    result["filters"] = _verdict.get("filters")
    result["entry_location"] = _verdict.get("entry_location")
    # A dict, because that is what the consumers do with it.
    # scanner.py:966 and server.py:462 both read it as
    # `(signal.get("regime") or {}).get("regime")`. The decision layer
    # returns a plain STRING, and when that string was non-empty this
    # raised AttributeError inside the scan loop - which killed the
    # scanner on the first pass after a restart, left paper trading
    # OFF with passes=0, and surfaced as an opaque last_error.
    #
    # The empty case used to hide it: None or "" made `or {}` yield a
    # dict and `.get` worked by accident. Separating the two regime
    # readings meant "regime" was finally populated on every verdict,
    # including refusals, which turned a latent shape mismatch into a
    # crash on every scan.
    result["regime"] = {"regime": _verdict.get("regime")}
    # Both readings, and the class and the scan id. Without these a
    # dashboard row cannot be tied back to the decision that produced
    # it: `regime` alone is ambiguous, `blocking_rule` alone cannot say
    # whether the refusal was a money protection or an opinion, and
    # nothing carried a scan id at all.
    result["analysis_regime"] = _verdict.get("analysis_regime")
    result["regime_gate_regime"] = _verdict.get("regime_gate_regime")
    result["gate_class"] = _verdict.get("gate_class")

    # ---- STRUCTURAL: carry EVERY verdict field onto the signal ----
    #
    # This used to be a hand-written list, one line per field, and that
    # is the direct cause of FOUR separate bugs in this project:
    # gate_class vanished, `close` vanished, the experiment fields
    # vanished, and the explorer attribution vanished. Every one had the
    # same shape - a new verdict field was calculated correctly, then
    # dropped, because copying it was a separate act someone had to
    # remember.
    #
    # So it is no longer a list. Every verdict key the signal does not
    # already carry is carried. A field added to the verdict now reaches
    # the signal without anyone editing this function, which is the only
    # way it cannot be forgotten.
    #
    # "not already present" is deliberate: the explicit assignments
    # above still win, so a shaped or transformed value is never
    # clobbered by the raw verdict value.
    for _key, _value in _verdict.items():
        if _key not in result:
            result[_key] = _value
    # Read-only experiment verification. This wrapper copies fields
    # off the verdict one by one, so a new verdict field does NOT
    # appear here by being calculated - which is why the first attempt
    # added these to decision.py and scanner.py and every field came
    # back empty.
    for _field in ("experiment_active", "entry_location_atr",
                   "quality_floor", "confidence_bar"):
        result[_field] = _verdict.get(_field)
    result["scan_id"] = _verdict.get("scan_id")
    result["regime_check"] = _verdict.get("regime_check")
    result["quality"] = _verdict.get("quality")
    result["quality_score"] = _verdict.get("quality_score")
    result["quality_maximum"] = _verdict.get("quality_maximum")
    result["quality_check"] = _verdict.get("quality_check")
    result["timeframe_grade"] = _verdict.get("timeframe_grade")
    result["score"] = _verdict.get("score", score)

    if not _verdict.get("ok"):
        #
        # Previously this was `... or "WAIT"`, which meant a verdict
        # that failed with no blocking_rule produced a WAIT with
        # blocked_by = None. All 698 WAIT rows today had a null
        # blocked_by - 100% - because WAIT *was* the null case, not a
        # decision of its own. A reader filtering by rule could count
        # every BLOCKED and no WAIT, which made the counts a partial
        # view presented as a whole one.
        #
        # The name is DERIVED from the reason text when the verdict
        # did not set one, so the rule a pass was stopped by always
        # exists in the same record as the explanation. Label-only:
        # the decision, the verdict and every gate are untouched.
        result["decision"] = _name_the_wait(_verdict)
        result["reasons"] = list(_verdict.get("reasons") or [])
        result["pass"] = False

        return result

    # Passed. Rebuild the plan-shaped dict the tail of this function
    # already reads, so everything below it is untouched.
    levels = analysis.get("key_levels") or {}

    plan = {
        "entry": _verdict.get("entry"),
        "mid": (quote or {}).get("mid"),
        "stop_loss": _verdict.get("stop_loss"),
        "take_profit": _verdict.get("take_profit"),
        "risk_reward": _verdict.get("risk_reward"),
        "lots": _verdict.get("lots"),
    }

    direction = _verdict.get("direction")
    filters = _verdict.get("filters")

    result.update({
        "plan": plan,
        "direction": direction,
        # `entry` is the price the order will fill at, spread and
        # slippage included, because that is the number the stop and
        # target were measured from. `mid` is the raw quote, and it is
        # what gets handed to the broker â€” the broker applies the
        # spread itself. Passing `entry` here would pay the spread
        # twice, once in the plan and once at the fill.
        "entry": plan["entry"],
        "mid": plan.get("mid"),
        "stop_loss": plan["stop_loss"],
        "take_profit": plan["take_profit"],
        "risk_reward": plan["risk_reward"],
        "lots": plan["lots"],
        "support": (levels.get("support") or {}).get("price"),
        "resistance": (levels.get("resistance") or {}).get("price"),
        "patterns": [
            p.get("name") for p in (setup.get("patterns") or [])
            if isinstance(p, dict)
        ][:6],
        "decision": "SIGNAL",

        # The session-filter verdict, carried onto the signal so it
        # can be persisted. Without this the filter result exists in
        # memory for one scan and is then gone, and the signals table
        # records no evidence of whether the spread and session rules
        # actually passed this trade or were simply never asked.
        "filter_status": _filter_status(filters),
    })

    if strategy is not None:
        # Attribution for the alternate strategy, carried onto the
        # signal so the action can be tied back to the bar that
        # produced it and the entry source that priced it.
        result["strategy"] = (
            strategy.get("name") or entry_strategy.active(canonical))
        result["strategy_bar_time"] = strategy.get("bar_time")
        result["strategy_entry_source"] = strategy.get("entry_source")
        result["entry_strategy"] = strategy
        if strategy.get("name") == entry_strategy.EMA_CROSS:
            result["ema_cross"] = strategy

    return result


# ============================================================
# EXECUTION
# ============================================================

def open_position(analysis, decision_threshold=None, allow_ai_veto=True,
                  route=None):
    """
    Take a signal through to a position.

    With no `route`, this is the paper path exactly as before. With a
    route, every gate above still runs and the plan is handed to the
    guarded MT5 adapter instead of the paper broker. The two venues are
    never mixed in one call.
    """
    canonical = analysis.get("canonical")
    signal = build_signal_plan(analysis, decision_threshold)

    if signal["decision"] != "SIGNAL" or not signal.get("plan"):
        return {
            "ok": False,
            "opened": False,
            "decision": "WAIT",
            "signal": signal,
            "reason": "; ".join(signal["reasons"]) or "No signal.",
        }

    # Arming. With no broker attached the paper broker is the only
    # venue, so this is safe either way, but the gate still runs so
    # that turning on a live broker later needs no code change.
    if not config.TRADING_ENABLED:
        return {
            "ok": False,
            "opened": False,
            "decision": "DISARMED",
            "signal": signal,
            "reason": (
                "A signal was generated but the bot is disarmed, "
                "so nothing was opened."
            ),
            "blocked_by": "DISARMED",
        }

    check = guard.verify_account_mode()

    if not check["ok"]:
        return {
            "ok": False,
            "opened": False,
            "decision": "BLOCKED",
            "signal": signal,
            "reason": check["reason"],
            "blocked_by": "SAFETY_GATE",
        }

    plan = signal["plan"]
    broker = get_broker()

    # Log before opening.
    db = get_db()
    ai = analysis.get("ai") or {}

    signal_id = db.log_signal({
        "timestamp": time.time(),
        "canonical": canonical,
        "broker_symbol": signal.get("broker_symbol"),
        "timeframe": signal["timeframe"],
        "direction": signal["direction"],
        "score": signal["score"],
        "patterns": signal.get("patterns", []),
        "entry": signal["entry"],
        "stop_loss": signal["stop_loss"],
        "take_profit": signal["take_profit"],
        "risk_reward": signal["risk_reward"],
        "suggested_lots": signal["lots"],
        "support": signal.get("support"),
        "resistance": signal.get("resistance"),
        "decision": "ATTEMPTED",
        # The session-filter verdict was computed and then thrown
        # away. Every one of the 26 rows already in the table has an
        # empty filter_status, so the record cannot say whether a
        # trade was allowed by the spread and session rules or only
        # survived them by not being checked.
        "filter_status": signal.get("filter_status"),
        "ai_verdict": ai.get("verdict"),
        "ai_confidence": ai.get("confidence"),
        "ai_reason": ai.get("summary"),
    })

    # AI veto. Off by default.
    if allow_ai_veto and ai:
        from ai import vetoes

        blocked, veto_reason = vetoes(
            ai, signal["bias"], signal["score"]
        )

        if blocked:
            db.log_signal({
                "timestamp": time.time(),
                "canonical": canonical,
                "direction": signal["direction"],
                "score": signal["score"],
                "decision": "AI_VETOED",
                "ai_verdict": ai.get("verdict"),
                "ai_confidence": ai.get("confidence"),
                "ai_reason": veto_reason,
            })

            return {
                "ok": False,
                "opened": False,
                "decision": "AI_VETOED",
                "signal": signal,
                "reason": veto_reason,
                "blocked_by": "AI_VETO",
            }

    # Dry run: build and log, then stop short of opening.
    if config.DRY_RUN:
        return {
            "ok": True,
            "opened": False,
            "dry_run": True,
            "decision": "DRY_RUN",
            "signal": signal,
            "reason": (
                f"Dry run. Would have opened {signal['direction']} "
                f"{signal['lots']} lots of {signal['label']} at "
                f"{signal['entry']}, SL {signal['stop_loss']}, "
                f"TP {signal['take_profit']}."
            ),
            "signal_id": signal_id,
        }

    # The guarded MT5 route. Reached only after the plan and every
    # gate above, and it applies the broker-account rules itself.
    if route is not None:
        return _open_via_route(
            route, analysis, signal, signal_id, db, ai,
        )

    position = broker.open_position(
        canonical=canonical,
        direction=signal["direction"],
        lots=signal["lots"],
        # The mid, not signal["entry"]. The broker is what applies the
        # spread and slippage when it fills, and it was already applied
        # once when the plan measured its stop distance.
        mid_price=signal.get("mid") or signal["entry"],
        stop_loss=signal["stop_loss"],
        take_profit=signal["take_profit"],
        pattern_names=signal.get("patterns"),
        signal_id=signal_id,
        # Explorer attribution, stamped at open so it survives the
        # close. Non-explorer trades carry None and an empty list, which
        # is what keeps them out of the explorer report without needing
        # to filter for them.
        session=signal.get("session"),
        would_have_blocked=signal.get("would_have_blocked") or [],
        # The identity the decision layer checked against every open and
        # recently closed position. Stamped at open so the record can be
        # grouped, and so the gate's refusal and the ledger proof name
        # the same setup.
        setup_id=signal.get("setup_id"),
    )

    # The risk governor refused.
    #
    # The broker is the last point before a position exists, so it is
    # where the daily loss ceiling, the consecutive-loss halt, the
    # position count and the daily trade count are finally evaluated.
    # A refusal here is a real gate doing its job, not an error: the
    # account has lost enough today, or held enough positions, or the
    # bot has been stood down after too many losses in a row.
    #
    # Reported as its own decision so the dashboard and the journal say
    # which rule stopped the trade, instead of the pass recording a
    # signal that vanished.
    #
    # THIS CHECK HAS TO COME FIRST. It used to sit BELOW the attribution
    # stamping, which made it dead code: `position` was dereferenced on
    # the line above it, so the one path that returns None - the
    # governor refusing - crashed with
    #   AttributeError: 'NoneType' object has no attribute 'attribution'
    # before the guard could run.
    #
    # Observed 2026-10-15, the first time the governor halted: entries
    # were re-armed, the governor refused on four consecutive losses, and
    # every scan pass died with that AttributeError. The autopilot went
    # to state ERROR and stayed there. A safety control working correctly
    # took the engine down with it.
    if position is None:
        refusal = getattr(broker, "last_refusal", None) or {}

        # The broker may refuse for the governor's reasons or because
        # the order itself is malformed - a missing stop, a missing
        # target, either on the wrong side. Every one of those now
        # carries a named blocking_rule, and the caller forwards it
        # rather than flattening them all to "RISK_GOVERNOR".
        blocked_by = refusal.get("blocking_rule") or "RISK_GOVERNOR"

        # Close the loop on the ATTEMPTED row written above. It stays
        # was_taken = 0 and its decision is corrected to the one that
        # actually applied, so a signal can no longer sit in the table
        # claiming to have been attempted and leaving no record of how
        # it ended. db.mark_signal_taken() has existed since it was
        # written and was called from nowhere.
        db.mark_signal_taken(signal_id, decision="BLOCKED_BY_RISK")

        db.log_signal({
            "timestamp": time.time(),
            "canonical": canonical,
            "direction": signal["direction"],
            "score": signal["score"],
            "decision": "BLOCKED_BY_RISK",
            "ai_verdict": ai.get("verdict"),
            "ai_confidence": ai.get("confidence"),
        })

        return {
            "ok": False,
            "opened": False,
            "decision": "BLOCKED_BY_RISK",
            "signal": signal,
            "signal_id": signal_id,
            "reason": (
                refusal.get("reason")
                or "The risk governor refused this trade."
            ),
            "blocked_by": blocked_by,
            "blocking_rule": refusal.get("blocking_rule"),
            "risk_checks": refusal.get("checks") or [],
        }

    # ---- STRUCTURAL: stamp the rest of the signal onto the position ----
    #
    # Same lesson as above, one level down. `session` and
    # `would_have_blocked` are named explicitly because the broker has
    # dedicated parameters for them; anything else the verdict carried
    # is attached here, so a new verdict field reaches the position
    # record without a second hand-written list to forget.
    #
    # Read-only. Nothing in this loop can refuse, size or close
    # anything - it is attribution, and attribution must not be able to
    # change a trade.
    #
    # AFTER the refusal guard, because `position` is None whenever the
    # governor said no, and stamping a position that does not exist is
    # how a working safety control took the engine down.
    position.attribution = {
        k: v for k, v in signal.items()
        if k not in _EXECUTION_FIELDS
    }

    db.mark_signal_taken(signal_id, decision="TAKEN")

    db.log_trade({
        "signal_id": signal_id,
        "timestamp": time.time(),
        "canonical": canonical,
        "broker_symbol": signal.get("broker_symbol"),
        "direction": signal["direction"],
        "lots": signal["lots"],
        "entry_price": position.entry,
        "stop_loss": signal["stop_loss"],
        "take_profit": signal["take_profit"],
        "ticket": position.ticket,
        "status": "OPEN",
        "comment": "paper",
    })

    # The journal records the reasoning, which the trades table does
    # not: the score that authorised this, the levels it was placed
    # against, and why each gate allowed it through.
    try:
        from paper import journal

        journal.entry(signal, analysis, position)
    except Exception:
        pass

    get_governor().record_trade_opened()

    return {
        "ok": True,
        "opened": True,
        "decision": "OPENED",
        "signal": signal,
        "signal_id": signal_id,
        "position": position.to_dict(),
        "reason": (
            f"Opened {signal['direction']} {signal['lots']} lots of "
            f"{signal['label']} at {position.entry}."
        ),
    }


def _open_via_route(route, analysis, signal, signal_id, db, ai):
    """
    Hand an already-decided plan to the guarded MT5 route.

    The route owns the broker call, the broker-held stop and target,
    the lot cap and the route ledger. This function owns the records
    that belong to the signal engine: the signal outcome and the trade
    row, and it only writes a ticket after the route says the broker
    confirmed the fill.
    """
    canonical = signal.get("canonical")
    outcome = route.open(
        signal=signal, analysis=analysis, signal_id=signal_id,
    )

    outcome.setdefault("signal", signal)
    outcome.setdefault("signal_id", signal_id)
    outcome.setdefault("venue", "EXNESS DEMO")

    if outcome.get("opened"):
        ticket = outcome.get("ticket")

        db.mark_signal_taken(signal_id, decision="TAKEN")

        db.log_trade({
            "signal_id": signal_id,
            "timestamp": time.time(),
            "canonical": canonical,
            "broker_symbol": outcome.get("broker_symbol"),
            "direction": signal["direction"],
            "lots": outcome.get("lots", signal["lots"]),
            "entry_price": outcome.get("entry"),
            "stop_loss": signal["stop_loss"],
            "take_profit": signal["take_profit"],
            "ticket": ticket,
            "status": "OPEN",
            "comment": "EXNESS DEMO",
        })

        return outcome

    db.mark_signal_taken(signal_id, decision="BLOCKED_BY_ROUTE")

    db.log_signal({
        "timestamp": time.time(),
        "canonical": canonical,
        "direction": signal["direction"],
        "score": signal["score"],
        "decision": "BLOCKED_BY_ROUTE",
        "ai_verdict": ai.get("verdict"),
        "ai_confidence": ai.get("confidence"),
    })

    return outcome


def get_governor():
    from risk.governor import get_governor as _get

    return _get()


def ensure_opening_balance():
    """
    Capture the balance the day opened at, BEFORE any close is applied.

    The daily loss ceiling is a percentage of that figure. Seeding it
    lazily, at the first gate check, reads whatever the account holds at
    that moment - and if a close has already happened, the loss sits in
    the baseline AND in realised_pnl, so the ceiling is effectively
    halved.

    Every close path calls this first, while the balance is still the
    pre-close one. Tolerant of a governor without the method (test
    doubles) and of a provider that cannot answer: a seeding failure
    must not stop a close, because a position the operator asked to
    flatten must still be flattened.
    """
    try:
        governor = get_governor()
        ensure = getattr(governor, "ensure_opening_balance", None)

        if callable(ensure):
            return ensure()

    except Exception:
        pass

    return None


# ============================================================
# CLOSING
# ============================================================

def close_position(ticket, respect_stop=True, reason=None, closed_by=None):
    """
    Close one paper position, and say who closed it.

    `reason` and `closed_by` are REQUIRED. There is deliberately no
    default.

    This function used to hardcode `reason="MANUAL"` for every close
    that was not a stop or a target, so a person clicking Close and an
    unattended routine flattening the book wrote the same word into the
    same field. On 2026-10-15 two positions were closed and the ledger
    said MANUAL; the operator confirmed they had closed them by hand,
    but nothing in the record would have distinguished that from a
    routine doing it unattended. There is no order journal for paper
    closes, so the ledger is the only account of what happened.

    A default would be worse than the hardcode, because it would look
    deliberate. Passing no reason is a programming error and raises
    rather than inventing one.

      reason      WHAT happened: STOP, TARGET, "HUMAN CLOSE", ...
      closed_by   WHO did it: broker.OPERATOR, broker.ORDER_PATH, ...

    A breached stop still fills as STOP with closed_by=BOT, whatever
    the caller asked for: the protective order is what filled.

    The kill switch blocks closing as well as opening. If it was
    engaged because something looks wrong, automatically
    liquidating positions is not the right response.

    `respect_stop` fills at the stop when the market is already
    through it. Left on by default because closing a breached position
    at the live price silently discards the level the stop existed to
    guarantee. See PaperBroker.close_position for what that cost in
    real money.
    """
    from paper.broker import (CLOSE_REASONS, OPERATOR, ORDER_PATH,
                              UNKNOWN_CLOSER)

    if reason is None or not str(reason).strip():
        raise ValueError(
            "close_position requires a reason: a close that does not say "
            "who made it is not a record. Expected one of %s, or pass a "
            "reason naming the initiator." % (CLOSE_REASONS,)
        )

    if closed_by is None:
        closed_by = UNKNOWN_CLOSER
    # Deliberately NOT gated on TRADING_ENABLED.
    #
    # Arming governs opening risk. Closing is the opposite action and
    # refusing it strands exposure at exactly the moment a user
    # disarmed because something looked wrong. The kill switch must be
    # able to stop the bot AND let the position be flattened.

    # The ceiling's baseline must be captured while the balance is still
    # the pre-close one. See ensure_opening_balance().
    ensure_opening_balance()

    broker = get_broker()
    record = broker.close_position(
        ticket, reason=reason, respect_stop=respect_stop,
        closed_by=closed_by,
    )

    if record is None:
        return {
            "ok": False,
            "reason": f"No open paper position with ticket {ticket}.",
        }

    _record_outcome(record)
    session_filters.register_close(record["canonical"])

    message = (
        "Closed at the stop: the market was already through it."
        if record.get("close_reason") == "STOP"
        else "Closed."
    )

    return {
        "ok": True,
        "reason": message,
        "close_reason": record.get("close_reason"),
        "closed_by": record.get("closed_by"),
        "position": record,
    }


def close_all(respect_stop=True, closed_by=None, closed_via=None,
              reason="CLOSE ALL"):
    """
    Flatten the book, and say who decided to and why.

    `closed_by` was missing here, so every flattening inherited
    PaperBroker.close_all's default of OPERATOR and the ledger said a
    person did it. On 2026-10-26 at 00:18 four positions were flattened
    and all four were recorded `closed_by=operator`.

    Those four did NOT come from the scanner's basket rule, which is
    what the earlier version of this docstring claimed. The basket rule
    passes BOT. They came from `POST /api/control/close-all`, whose
    caller passed no `closed_by` - and the re-entries three seconds
    later prove the basket's own cooldown never ran. The dashboard
    endpoint now names itself in `closed_via`, and writes an audit line
    under `logs/control/` before it closes anything.

    A caller that does not say who keeps the old default, OPERATOR,
    because the dashboard's CLOSE ALL is a person. The scanner passes
    BOT, because the basket rule is the bot's own decision.
    """
    from paper.broker import OPERATOR

    # Before the first fill, while the balance is still pre-close.
    ensure_opening_balance()

    broker = get_broker()
    records = broker.close_all(
        reason=reason or "CLOSE ALL", respect_stop=respect_stop,
        closed_by=closed_by or OPERATOR,
        closed_via=closed_via,
    )

    for record in records:
        _record_outcome(record)

    stopped = sum(
        1 for r in records if r.get("close_reason") == "STOP"
    )

    reason = f"Closed {len(records)} position(s)."

    if stopped:
        reason += (
            f" {stopped} filled at its stop because the market was "
            "already through it."
        )

    return {
        "ok": True,
        "closed": len(records),
        "stopped": stopped,
        "results": records,
        "reason": reason,
    }


def _record_outcome(record):
    """
    Persist a closed position so performance can be computed.

    The learning weights are invalidated here rather than after the
    write, so the very next signal already reflects this trade. A bot
    that needs a restart to learn from its most recent loss is not
    really learning.
    """
    try:
        # The exit record, with the reason it closed and the R it
        # produced. This is the field that separates a target hit from
        # a stop hit from an operator close, which is the difference
        # between a strategy result and an interruption.
        try:
            from paper import journal

            journal.exit(record)
        except Exception:
            pass

        get_db().log_outcome({
            "ticket": record["ticket"],
            "closed_at": record["closed_at"],
            "canonical": record["canonical"],
            "direction": record["direction"],
            "profit": record["profit"],
            "profit_pips": record.get("profit_pips"),
            "result": (
                "WIN" if record["profit"] > 0
                else "LOSS" if record["profit"] < 0
                else "BREAKEVEN"
            ),
            "r_multiple": record.get("r_multiple"),
            "duration_seconds": record.get("duration_seconds"),
            "entry_price": record.get("entry"),
            "exit_price": record.get("current"),
            "pattern_names": ", ".join(record.get("pattern_names") or []),
            "mfe": record.get("mfe"),
            "mae": record.get("mae"),
            # Who opened it. Without this a manual trade and an
            # autopilot trade are indistinguishable in the ledger, and
            # the 50-trade sample measures the two of them as though
            # they were one strategy.
            "origin": record.get("origin") or "bot",
        })

        get_governor().record_trade_closed(record["profit"])

        # The pattern weights are now out of date. Rebuilding them
        # on the next read means this trade informs the next signal,
        # which is the whole point of the learning layer.
        from learning import patterns as learning_patterns

        learning_patterns.invalidate()

    except Exception:
        pass


# ============================================================
# MARK TO MARKET
# ============================================================

def refresh_positions():
    """
    Re-price open positions from live quotes.

    Deliberately does not check exits. A dashboard refresh should
    never close a position as a side effect of being displayed.
    """
    from providers import resolver

    broker = get_broker()
    quotes = {}

    for canonical in {p.canonical for p in broker.open_positions()}:
        try:
            quote = resolver.quote(canonical)

            if quote and quote.get("mid"):
                quotes[canonical] = quote["mid"]

        except Exception:
            continue

    broker.mark_to_market(quotes)

    return quotes


def enforce_exits():
    """
    Close positions whose stop or target the market has reached.

    This is the live exit path, and until 2026-10-12 it did not exist.

    Every position carried a stop_loss and a take_profit, and every one
    of them was decorative. PaperBroker.update() is the only code in
    the project that checks them, and in the live dashboard its callers
    were the backtest simulator and tools/paper_session.py - the
    external book that has since been abandoned. update_all() existed
    and nothing called it.

    So price could move straight through a stop and the position sat
    there, open, showing a stop it had already violated. Verified on an
    isolated broker: drive the price to 4150 against a 4160 stop and
    the position survives, because the live path only ever calls
    mark_to_market(), which re-prices and deliberately checks nothing.

    Three things were quietly wrong at once:

      - a losing trade could not be stopped out, so realised loss and
        the daily-loss governor both undercounted, because the governor
        counts CLOSED trades
      - r_multiple divides by stop distance, so every R figure was
        measured against a risk that was never actually applied
      - the 50-trade sample would have been built from positions that
        only ever closed on the basket profit rule - a rule that fires
        on winning trades. Losing positions would accumulate instead of
        resolving

    The scanner's own comment claimed the opposite: "The open positions
    are still protected by their own stops." They were not.

    Kept deliberately separate from refresh_positions(), which must stay
    read-only. Displaying a position should never close it, and that
    reasoning is sound; the exits just needed somewhere else to live.

    Returns a list of close records, empty when nothing closed.
    """
    from providers import resolver

    # Before any fill in this pass. A stop-out is the loss the daily
    # ceiling exists to stop, so the baseline it is measured against
    # must be captured before the loss reaches the balance.
    ensure_opening_balance()

    broker = get_broker()

    open_now = broker.open_positions()

    if not open_now:
        return []

    prices = {}

    for canonical in {p.canonical for p in open_now}:
        try:
            quote = resolver.quote(canonical)

            if quote and quote.get("mid"):
                prices[canonical] = quote["mid"]

        except Exception:
            continue

    if not prices:
        return []

    before = {p.ticket for p in open_now}
    already_closed = len(broker.closed)

    # This is the call that was missing. update() checks the stop and the
    # target on every open position and closes whatever the market has
    # reached, filling a stop at the stop rather than at the market.
    broker.update_all(prices)

    closed = []

    # `broker.positions` is keyed by position_uid, not by ticket.
    #
    # This loop used `broker.positions.get(ticket)`, so it always found
    # None and `closed` was ALWAYS empty. Everything guarded by
    # `if closed:` therefore never ran - the outcome write and, later,
    # the governor notification - and enforce_exits() returned [] to the
    # scanner no matter how many positions it had just stopped out.
    #
    # The records that were just appended to broker.closed are the
    # authoritative list of what this call closed, so they are read
    # directly instead of being reconstructed from the position map.
    for record in broker.closed[already_closed:]:
        if record.get("ticket") not in before:
            continue

        record = dict(record)
        record["origin"] = record.get("origin") or "bot"
        closed.append(record)

    if closed:
        for record in closed:
            try:
                get_db().log_outcome({
                    "ticket": record.get("ticket"),
                    "closed_at": getattr(
                        broker.positions.get(record.get("ticket")),
                        "closed_at", time.time()),
                    "canonical": record.get("canonical"),
                    "direction": record.get("direction"),
                    "profit": record.get("profit"),
                    "profit_pips": record.get("profit_pips"),
                    "result": (
                        "WIN" if (record.get("profit") or 0) > 0
                        else "LOSS" if (record.get("profit") or 0) < 0
                        else "BREAKEVEN"
                    ),
                    "r_multiple": record.get("r_multiple"),
                    "duration_seconds": (
                        record.get("closed_at", time.time())
                        - record.get("opened_at", record.get("closed_at"))
                        if record.get("opened_at") else None),
                    "entry_price": record.get("entry"),
                    "exit_price": record.get("current"),
                    "pattern_names": ", ".join(
                        record.get("pattern_names") or []),
                    "mfe": record.get("mfe"),
                    "mae": record.get("mae"),
                    "origin": record.get("origin") or "bot",
                })
            except Exception:
                # A ledger failure must not stop the other positions
                # being protected. The close already happened.
                pass

            # The governor must hear about this close.
            #
            # broker.update_all() closes at the stop and returns the
            # record, but only signals.close_position() and close_all()
            # reach _record_outcome(), and _record_outcome() is what
            # calls governor.record_trade_closed(). So every bot
            # stop-out - the one loss the daily ceiling exists to stop -
            # was invisible to the ceiling.
            #
            # Live on 2026-10-26: four stop-outs lost 242.25 while the
            # governor's realised total for the day stayed at +68.23,
            # the sum of the four basket closes it could see. The
            # daily-loss gate then reported "385.35 of 317.12 of room",
            # which is not a number that can mean anything.
            #
            # Reported, not raised: the positions are already closed,
            # and a counting failure must not stop the next stop being
            # honoured. Silent is not an option - a ceiling fed nothing
            # reads as healthy.
            try:
                get_governor().record_trade_closed(
                    record.get("profit") or 0.0)
            except Exception as error:
                print(
                    "risk governor did not record the close of ticket "
                    "%s: %s" % (record.get("ticket"), error)
                )

    return closed



