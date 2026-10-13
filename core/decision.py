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
    11  SAME_DIRECTION_MAX_OPEN  concurrency cap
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

import config

from core import regime_gate
from core import quality_checklist
from core import session_gate
from core import session as session_filters
from core import timeframes

import risk.entry as entry_location
import risk.sizing as risk_sizing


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
                    data_source="LIVE"):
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
    """
    if score_threshold is None:
        score_threshold = config.MIN_SIGNAL_SCORE

    analysis = analysis or {}
    quote = quote if quote is not None else (analysis.get("quote") or {})

    overall = analysis.get("overall") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    verdict = {
        "ok": False,
        "decision": "WAIT",
        "blocking_rule": None,
        "reasons": [],
        "direction": None,
        "score": overall.get("score", 0),
        "score_note": None,
        "score_threshold": score_threshold,
        "score_gate_active": score_threshold is not None,
        "regime": (analysis.get("regime") or {}).get("regime"),
        "filters": None,
        "entry_location": None,
        "into_trend": None,
        "same_direction_cooldown": None,
        "basket_cooldown": None,
        "quality_score": None,
        "quality_maximum": None,
        "quality": None,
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

    def refuse(rule, message):
        verdict["reasons"].append(message)
        verdict["blocking_rule"] = rule
        return verdict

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

    # ---- 1. NO_BIAS --------------------------------------------
    bias = overall.get("bias", "NEUTRAL")

    if bias not in ("BULLISH", "BEARISH"):
        return refuse(
            "NO_BIAS",
            "Direction is %s. The engine has no opinion." % bias,
        )

    direction = "BUY" if bias == "BULLISH" else "SELL"
    verdict["direction"] = direction

    mid = quote.get("mid") or quote.get("bid")

    # The checklist is COMPUTED here and ENFORCED at gate 10.
    #
    # Two jobs, deliberately separated. Enforcement belongs late, where
    # the plan and the level exist to be measured against. Reporting
    # belongs here, because gate 7 refuses almost every pass on this
    # instrument and a checklist evaluated only after it would almost
    # never be reached - the gate would be live, refusing correctly,
    # and reporting nothing.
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
    placement = entry_location.check(analysis, direction, mid=mid)

    verdict["entry_location"] = placement

    if not placement.get("ok"):
        return refuse(
            "ENTRY_LOCATION",
            "Entry location refused it. " + placement.get("reason", ""),
        )

    # ---- 8. INTO_TREND -----------------------------------------
    #
    # Reported by entry.check(), enforced here. Trading against a
    # confirmed higher-timeframe structure is refused; trading in a
    # range is not, because there is no trend to be against.
    into_trend = placement.get("would_block_into_trend")
    verdict["into_trend"] = into_trend

    if into_trend:
        return refuse(
            "INTO_TREND",
            placement.get("into_trend_note") or "Against the trend.",
        )

    # ---- 9. REGIME_GATE ----------------------------------------
    regime = regime_gate.check(analysis, direction, mid=mid)
    verdict["regime"] = regime["regime"].get("regime")

    if not regime["pass"]:
        return refuse("REGIME_GATE", regime["check"]["reason"])

    # ---- 10. QUALITY_CHECKLIST ---------------------------------
    if not _quality["pass"]:
        verdict["reasons"].append(
            "Quality checklist scored %d of %d, needs %d."
            % (_quality["quality"]["score"], _quality["quality"]["maximum"],
               _quality["quality"]["minimum"])
        )
        return refuse("QUALITY_CHECKLIST", _quality["check"]["reason"])

    # ---- 11. SAME_DIRECTION_MAX_OPEN ---------------------------
    #
    # New to the live path. This cap existed only in parity, so the live
    # bot could stack same-direction positions without limit - which is
    # how six SELLs sharing one stop were taken at once.
    try:
        from paper.parity import same_direction_cooldown

        cooldown = same_direction_cooldown(
            canonical, direction, open_positions or [], when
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

    if not session["pass"]:
        return refuse("SESSION_TIME", session["check"]["reason"])

    verdict["ok"] = True
    verdict["decision"] = "ENTER"

    return verdict