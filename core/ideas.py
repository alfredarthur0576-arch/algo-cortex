"""
Trade Ideas
===========

Turns the analysis into something a person would actually act on:
which instrument, which direction, where to enter, where the stop
goes, where the target is, and why.

This is not a second opinion layer. It is the same analysis the
decision engine runs, formatted as a plan instead of a score. Having
both means the two can be compared: if the engine wants to trade and
the idea says wait, the difference is always explicable, because both
come from the same numbers.

Honest framing on the entry
---------------------------
Entries are stated as levels and conditions, never as certainties.
"Buy above 4186.20" means "if it goes there". A system that reports
an entry as a fact is describing hindsight. Each idea carries the
condition that would invalidate it, which is the only part that
matters when the level is not touched.

Levels come from structure and volatility rather than round numbers.
A stop at 4185.00 on an instrument trading at 4186.42 looks tidy and
sits where the market can reach it trivially. Stops placed on the
wrong side of a swing or inside the noise band get taken out for
reasons that have nothing to do with the idea being wrong.
"""

import config

from core import session as session_module


# ============================================================
# LEVEL DERIVATION
# ============================================================

def _swing_stop(analysis, direction, entry, atr):
    """
    A stop placed behind structure, not at a round number.

    Prefers the nearest swing low for a buy and the nearest swing
    high for a sell, then pads it by a fraction of ATR so a wick
    that just clips the swing does not take you out. Falls back to
    pure ATR distance when there is no usable swing nearby.
    """
    structure = analysis.get("structure") or {}
    price = entry

    swings = (structure.get("swings") or {}) if isinstance(
        structure.get("swings"), dict
    ) else {}

    pool = (
        swings.get("lows") or []
    ) if direction == "BUY" else (
        swings.get("highs") or []
    )

    # Take the nearest swing in the right direction: below entry for
    # a buy, above entry for a sell.
    candidates = []

    for swing in pool:
        level = swing.get("price") if isinstance(swing, dict) else swing

        if level is None:
            continue

        level = float(level)

        if direction == "BUY" and level < price:
            candidates.append(level)
        elif direction == "SELL" and level > price:
            candidates.append(level)

    pad = atr * 0.25 if atr else 0

    if candidates:
        level = max(candidates) if direction == "BUY" else min(candidates)

        stop = level - pad if direction == "BUY" else level + pad

        basis = f"beyond the swing at {level}"

    else:
        distance = (atr * 1.5) if atr else None

        if not distance:
            spec = config.INSTRUMENTS.get(
                analysis.get("canonical")
            ) or {}
            distance = price * 0.005

        stop = price - distance if direction == "BUY" else price + distance

        basis = f"{abs(price - stop) / (spec.get('pip', 0.0001)):.0f} pips of volatility"

    return stop, basis


def _levels(analysis, direction, entry):
    """
    Entry, stop and target for one idea.

    Returns the levels plus a plain description of where each came
    from, because "SL 4176.40" on its own is not something a person
    can evaluate.
    """
    spec = config.INSTRUMENTS.get(analysis.get("canonical")) or {}

    digits = int(
        (analysis.get("quote") or {}).get("digits")
        or spec.get("digits", 2)
    )
    atr = _atr(analysis)

    # ---- Entry ----
    # Prefer an entry just beyond a nearby level: buying a resistance
    # break or selling a support break is a condition, not a guess.
    pool = _levels_above_below(analysis, direction)

    trigger = entry
    note = "at current price"
    tolerance = atr or (entry * 0.004)

    for level in pool[:4]:
        value = level["price"]

        if direction == "BUY" and 0 < (value - entry) <= tolerance:
            trigger = value
            note = f"on a break above {value:.{digits}f}"
            break

        if direction == "SELL" and 0 < (entry - value) <= tolerance:
            trigger = value
            note = f"on a break below {value:.{digits}f}"
            break

    # ---- Stop ----
    stop, stop_basis = _swing_stop(analysis, direction, trigger, atr)

    pip = spec.get("pip", 0.0001)
    risk_pips = abs(trigger - stop) / pip

    # A stop further away than this is not a trade, it is a bet on a
    # move that big. Flagging it beats quietly allowing it.
    too_wide = risk_pips > 80

    # ---- Target ----
    reward_risk = config.MIN_REWARD_RISK
    reward = risk_pips * reward_risk

    target = (
        trigger + (reward * pip)
        if direction == "BUY"
        else trigger - (reward * pip)
    )

    return {
        "entry": round(trigger, digits),
        "entry_note": note,
        "stop_loss": round(stop, digits),
        "stop_pips": round(risk_pips, 1),
        "stop_basis": stop_basis,
        "take_profit": round(target, digits),
        "target_pips": round(reward, 1),
        "reward_risk": reward_risk,
        "atr": round(atr, digits) if atr else None,
        "risk_amount": None,
        "warning": (
            f"The stop is {risk_pips:.0f} pips away, which is wide. "
            "Size down accordingly or wait for a tighter structure."
            if too_wide else None
        ),
    }


def _atr(analysis):
    """ATR on the setup timeframe, which is where the entry is made."""
    setup_tf = config.TF_ROLES.get("setup", "M15")

    frame = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    indicators = frame.get("indicators") or {}
    atr = (indicators.get("atr") or {}).get("value")

    try:
        return float(atr) if atr else None
    except (TypeError, ValueError):
        return None


# ============================================================
# IDEA BUILDING
# ============================================================

def _levels_above_below(analysis, direction):
    """
    Nearby levels of the kind that matter for this direction.

    `key_levels.support` and `.resistance` are single nearest levels,
    not lists, so the nearby ones come from `all_levels`. Reading the
    nearest pair is not enough: the useful entry trigger is usually
    the second or third resistance, not the one already touched.
    """
    key_levels = analysis.get("key_levels") or {}

    wanted = "RESISTANCE" if direction == "BUY" else "SUPPORT"

    found = []

    for level in key_levels.get("all_levels") or []:
        if not isinstance(level, dict):
            continue

        if str(level.get("type", "")).upper() != wanted:
            continue

        price = level.get("price")

        if price is None:
            continue

        found.append({
            "price": float(price),
            "touches": level.get("touches", 0),
            "strength": level.get("strength", 0),
        })

    found.sort(
        key=lambda l: -(l.get("strength") or 0) if direction == "SELL"
        else (l.get("strength") or 0)
    )

    return found


def _level(levels, direction):
    """
    One level as a price, for the summary line.

    The nearest level of the relevant type, not the strongest, because
    "support" in a support/resistance summary means the one price
    that is closest to being touched.
    """
    if not levels:
        return None

    if isinstance(levels, dict):
        return levels.get("price")

    first = levels[0]

    return first.get("price") if isinstance(first, dict) else first


def build_idea(analysis):
    """
    One idea, or an explicit statement of why there isn't one.

    Every instrument gets a result. Returning nothing for half the
    list would leave the panel looking broken rather than quiet.
    """
    canonical = analysis.get("canonical")

    # An instrument the scanner failed on still gets a result, saying
    # so, rather than raising. A single unreachable symbol should
    # cost you that row, not the whole panel.
    if analysis.get("error"):
        return {
            "canonical": canonical,
            "label": (
                analysis.get("label")
                or (config.INSTRUMENTS.get(canonical) or {}).get("label")
                or canonical
            ),
            "price": None,
            "bias": "NEUTRAL",
            "score": 0.0,
            "regime": "UNKNOWN",
            "direction": None,
            "actionable": False,
            "blockers": [
                f"No analysis available: {analysis['error']}"
            ],
            "reasons": [],
            "patterns": [],
            "levels": None,
            "support": None,
            "resistance": None,
        }

    spec = config.INSTRUMENTS.get(canonical) or {}

    overall = analysis.get("overall") or {}
    bias = overall.get("bias", "NEUTRAL")
    score = overall.get("score", 0)
    regime = analysis.get("regime") or {}
    quote = analysis.get("quote") or {}

    direction = (
        "BUY" if bias == "BULLISH"
        else "SELL" if bias == "BEARISH"
        else None
    )

    base = {
        "canonical": canonical,
        "label": analysis.get("label") or spec.get("label", canonical),
        "provider": analysis.get("provider_label"),
        "realtime": analysis.get("realtime", False),
        "price": quote.get("mid"),
        "digits": quote.get("digits", spec.get("digits", 2)),
        "bias": bias,
        "score": score,
        "regime": regime.get("regime", "UNKNOWN"),
        "regime_detail": regime.get("detail"),
        "session": None,
        "spread_points": quote.get("spread_points"),
        "patterns": [],
        "support": None,
        "resistance": None,
        "direction": direction,
        "actionable": False,
        "blockers": [],
        "reasons": [],
        "levels": None,
        "setup_timeframe": config.TF_ROLES.get("setup", "M15"),
    }

    # ---- Patterns driving the view ----
    setup_tf = base["setup_timeframe"]
    frame = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    patterns = sorted(
        frame.get("patterns") or [],
        key=lambda p: (p.get("adjusted_confidence") or 0),
        reverse=True,
    )

    base["patterns"] = [
        {
            "name": p.get("name"),
            "bias": p.get("bias"),
            "confidence": p.get("adjusted_confidence") or p.get("confidence"),
            "description": p.get("description"),
        }
        for p in patterns[:4]
    ]

    # ---- Levels for context ----
    digits = base["digits"]

    def _clean(levels):
        return [
            round(float(level["price"]), digits)
            for level in levels[:3]
            if level.get("price") is not None
        ]

    buy_levels = _levels_above_below(analysis, "BUY")
    sell_levels = _levels_above_below(analysis, "SELL")

    base["support"] = _clean(sell_levels)
    base["resistance"] = _clean(buy_levels)

    # ---- Blockers, checked before anything is called a trade ----
    blockers = []

    if not direction:
        blockers.append(
            "Direction is neutral. There is no opinion to act on."
        )

    if overall.get("conflicting"):
        blockers.append(
            "Timeframes disagree: "
            f"{', '.join(overall.get('bullish_timeframes', []))} against "
            f"{', '.join(overall.get('bearish_timeframes', []))}."
        )

    # Same guard as paper/parity.decide and core/signals: a None
    # threshold is the disabled gate, not a threshold of zero. Without
    # it, raising a score blocker crashed the whole idea build.
    if (config.MIN_SIGNAL_SCORE is not None
            and score < config.MIN_SIGNAL_SCORE):
        blockers.append(
            f"Score {score:.0f} is below the "
            f"{config.MIN_SIGNAL_SCORE} threshold. A valid bias, not "
            "yet a valid trade."
        )

    # Session and spread, using the same filters the automatic path
    # uses so an idea is never something the bot would refuse. The
    # blocked_by names are carried through verbatim, which means an
    # idea cannot be blocked for a reason the Signals screen would
    # not also give.
    try:
        filters = session_module.run_all_filters(
            canonical,
            quote.get("spread_points"),
            spread_trustworthy=quote.get("spread_trustworthy"),
            spread_fault=quote.get("spread_fault"),
            point=quote.get("point"),
        )

        session_info = filters.get("session") or {}

        base["session"] = session_info.get("label")
        base["gap_risk"] = (filters.get("gap_risk") or {}).get("risk")

        for name in filters.get("blocked_by") or []:
            reason = name

            for check in filters.get("checks") or []:
                if check.get("name") == name and not check.get("pass"):
                    reason = check.get("reason") or name
                    break

            blockers.append(reason)

    except Exception:
        pass

    # News. This is the one check that can block an idea for a reason
    # no candle contains, because a scheduled release is invisible in
    # price data until it has already happened.
    try:
        from data import news

        currencies = _currencies(canonical, spec)

        # The window is tunable so the control on the Settings screen
        # actually changes behaviour, rather than displaying a number
        # that does nothing.
        try:
            from core import tuning

            window = tuning.news_window()
        except Exception:
            window = 30.0

        gate = news.risk_state(currencies, window)

        base["news_blocked"] = gate["blocked"]
        base["news_reason"] = gate["reason"]

        if gate["blocked"]:
            blockers.append(gate["reason"])

    except Exception:
        base["news_blocked"] = False
        base["news_reason"] = None

    # Assigned after every blocker has been collected, so a later
    # check cannot be silently omitted from the result.
    base["blockers"] = blockers

    # ---- Reasons, so the idea explains itself ----
    reasons = []

    for pattern in base["patterns"]:
        if pattern.get("bias") == bias or bias == "NEUTRAL":
            reasons.append(
                f"{pattern['name']} on {setup_tf}"
                + (
                    f" — {pattern['description']}"
                    if pattern.get("description") else ""
                )
            )

    if regime.get("regime"):
        reasons.append(
            f"Regime is {regime['regime']}. {regime.get('detail', '')}"
        )

    if overall.get("agreement"):
        reasons.append(
            f"Timeframe agreement: {overall['agreement']}"
        )

    if base["support"]:
        reasons.append(
            f"Support sits at {', '.join(str(s) for s in base['support'])}."
        )

    if base["resistance"]:
        reasons.append(
            f"Resistance at {', '.join(str(r) for r in base['resistance'])}."
        )

    base["reasons"] = reasons

    # ---- Actionable, with levels ----
    if direction and not blockers and quote.get("mid"):
        base["levels"] = _levels(analysis, direction, quote["mid"])
        base["actionable"] = True

        if base["levels"].get("warning"):
            base["blockers"].append(base["levels"]["warning"])

    return base


def _currencies(canonical, spec):
    """
    Which currencies a news release would matter to.

    Derived from the instrument rather than hardcoded per symbol, so
    a new instrument inherits correct news filtering without anyone
    remembering to add it to a list.
    """
    group = spec.get("group")

    base = canonical.replace("USD", "").replace("USDT", "")

    codes = {base, "USD"}

    if group == "metals":
        codes = {"USD"}

    if group == "index":
        codes = {"USD"}

    if group == "stock":
        codes = {"USD"}

    return [c for c in codes if c]


# ============================================================
# RANKING
# ============================================================

def rank(analyses):
    """
    All ideas, best first.

    Actionable ideas rank above waiting ones, because a waiting idea
    with a high score is not the thing to look at first. Within each
    group, score decides.
    """
    ideas = [build_idea(a) for a in analyses if a and not a.get("error")]

    ideas.sort(
        key=lambda i: (
            i["actionable"],
            i["score"],
            i["realtime"],
        ),
        reverse=True,
    )

    return ideas


def best(analyses, limit=6):
    """
    The handful worth showing as "what to look at".

    Capped deliberately. A screen listing twenty ideas is a screen
    displaying none of them, and the whole point of this is to
    produce a shortlist you can act on.
    """
    ideas = rank(analyses)

    actionable = [i for i in ideas if i["actionable"]][:limit]

    if len(actionable) >= limit:
        return actionable, ideas

    # Fill the remainder with the highest-scoring waits, so the
    # panel shows what is close rather than going blank.
    for idea in ideas:
        if len(actionable) >= limit:
            break

        if not idea["actionable"]:
            actionable.append(idea)

    return actionable, ideas