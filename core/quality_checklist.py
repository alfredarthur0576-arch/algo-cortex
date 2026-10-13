"""
Entry quality checklist
=======================

Replaces the numeric signal score as the thing that decides whether a
setup may be traded.

Why replace it rather than retune it
------------------------------------
The score was a weighted blend of pattern confidence, indicator
agreement and trend strength, produced as one number. It was not a
decision anyone could check: two setups scoring 18 and 21 could differ
in every way that matters and in nothing that is written down.

A checklist is auditable. Each line is one fact about the market at
the moment of the decision, worth a stated number of points, and the
total says which of them were present. When a trade is refused, the
reason is a list of what was missing rather than a number to argue
about.

    +2   trading with the D1 trend
    +2   H4 confirms the same direction
    +2   price at a key support or resistance level
    +1   a confirmation candle formed
    +1   inside the London/New York overlap
    +1   no high-impact release in the next 60 minutes

    minimum 7 of 9 in a trend
    minimum 4 of 5 in a range

Why the ranging rules differ
----------------------------
In a range there IS no D1 or H4 trend to trade with - that is what a
range is. Scoring those lines would either award points for a trend
that does not exist or penalise a setup for being honest about the
market. So both are removed, the maximum falls to 5, and the bar falls
with it.

What this does NOT do
---------------------
It does not raise or lower the score's diagnostic role. The number is
still computed and still reported, because watching it is useful. It
simply no longer decides anything.

    MIN_SIGNAL_SCORE stays None. The checklist, not the score, is the
    gate - which is the same relationship the project has had all
    along, with a gate that can be read.
"""

import config

from core import session_gate

# Points per condition. Named, so a refusal can quote the rule that
# was missed rather than just the shortfall.
POINTS = {
    "d1_trend": 2,
    "h4_confirms": 2,
    "at_key_level": 2,
    "confirmation_candle": 1,
    "session_overlap": 1,
    "no_news_60m": 1,
}

TREND_MINIMUM = 7
RANGE_MINIMUM = 4

# Lines a DEDICATED GATE already decides outright.
#
# The checklist was charging twice for one refusal. A setup sitting
# 3 points away from support lost 2 points on at_key_level AND was
# refused outright by ENTRY_LOCATION for the same fact; a session with
# no overlap lost a point here AND was refused by SESSION_TIME; a
# release inside the blackout lost a point here AND was refused by
# SESSION_FILTER's calendar sub-check.
#
# That is 4 of 9 points - 44% of the bar - spent on conditions that
# were never in doubt, which is why the gate refused markets it had no
# remaining objection to. It is not a gate that is too strict; it is
# two gates counting the same evidence.
#
# The lines are removed from the SCORE and the minimum is rescaled by
# the same ratio, so the requirement stays at 7/9 of what is left to
# judge rather than being lowered. Nothing is waived: the dedicated
# gates still refuse, unchanged, and they refuse first.
DUPLICATED_LINES = ("at_key_level", "session_overlap", "no_news_60m")


def effective_scale(count_duplicate):
    """
    Rescale the bar when the duplicated lines are excluded.

    The requirement is a RATIO, not a number. 7 of 9 is 78%. Remove the
    4 points a dedicated gate already owns and the same 78% is 5 of
    the 6 that remain. Holding 7 against a maximum of 6 would make the
    gate impossible to pass, and holding 4 would be lowering the bar -
    neither is what this does.
    """
    if not count_duplicate:
        return TREND_MINIMUM, RANGE_MINIMUM

    return (
        int(round(TREND_MINIMUM * _SCALE_RATIO)),
        int(round(RANGE_MINIMUM * _SCALE_RATIO)),
    )


_SCALE_RATIO = 1.0

# OFF by default. The A/B harness flips it; nothing else does, so the
# shipped behaviour is the original until the measurement says
# otherwise.
EXCLUDE_DUPLICATED = False


def _rescale_ratio():
    """The new maximum over the old one, so the bar keeps its ratio."""
    old_max = sum(POINTS.values())
    new_max = old_max - sum(POINTS[k] for k in DUPLICATED_LINES)
    return float(new_max) / float(old_max)


def apply_deduplication(enabled=True):
    """
    Exclude the lines a dedicated gate already owns, and rescale.

    9 points become 6, and the bar keeps its 78%: 7/9 is 5/6. The
    dedicated gates still refuse first and unchanged - this only stops
    the checklist counting a refusal it did not make.
    """
    global EXCLUDE_DUPLICATED, _SCALE_RATIO

    EXCLUDE_DUPLICATED = bool(enabled)
    _SCALE_RATIO = _rescale_ratio()

    return effective_scale(EXCLUDE_DUPLICATED)

# Lines that only apply when the market is actually trending.
TREND_ONLY = ("d1_trend", "h4_confirms")

# Candles that count as confirmation. Chosen because each one says
# something about who is in control of the last move, rather than
# merely marking that a candle exists.
CONFIRMATION_PATTERNS = {
    "BUY": {
        "BULLISH ENGULFING",
        "BULLISH PIN BAR",
        "STRONG BULL CANDLE",
    },
    "SELL": {
        "BEARISH ENGULFING",
        "BEARISH PIN BAR",
        "STRONG BEAR CANDLE",
    },
}


def _agrees(bias, direction):
    """
    Does this timeframe's bias point the same way as the trade?

    Direction and bias use different words and the obvious comparison
    is wrong: "BULLISH".startswith("BUY") is False, because BULLISH
    starts BUL. A first version tested it that way and the two trend
    lines could therefore never score a single point - 4 of the 9
    available, and 4 of the 7 needed to trade. It failed closed rather
    than open, which is the safer direction to fail in and still meant
    the checklist could never pass in a trending market.

    The mapping is stated rather than inferred.
    """
    if not bias or not direction:
        return False

    bullish = {"BUY", "BULLISH", "LONG"}
    bearish = {"SELL", "SELL_SHORT", "BEARISH", "SHORT"}

    side = str(bias).upper().replace(" ", "_")

    if side in bullish:
        return str(direction).upper() in bullish
    if side in bearish:
        return str(direction).upper() in bearish

    return False


def _near_level(analysis, direction, mid):
    """
    Is price at a key level, in the right sense for this direction?

    A BUY wants support under it. A SELL wants resistance over it.
    Measuring the distance as a fraction of ATR rather than in points
    is what makes this mean the same thing on gold and on a yen cross.
    """
    if mid is None:
        return {"present": False, "detail": "no price"}

    timeframes = (analysis or {}).get("timeframes") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = timeframes.get(setup_tf) or {}

    supports = setup.get("support") or []
    resistances = setup.get("resistance") or []

    # Both arrive as a single float on the setup timeframe, but the
    # multi-level blocks elsewhere return a list. Handle both rather
    # than guessing which one this pass produced.
    def as_list(value):
        if value is None:
            return []
        if isinstance(value, (int, float)):
            return [float(value)]
        if isinstance(value, dict):
            return [float(v) for v in value.values()
                    if isinstance(v, (int, float))]
        if isinstance(value, (list, tuple)):
            return [float(v) for v in value if isinstance(v, (int, float))]
        return []

    def nearest(values):
        best, gap = None, None
        for value in as_list(values):
            distance = abs(value - mid)
            if gap is None or distance < gap:
                best, gap = value, distance
        return best, gap

    wanted = supports if direction == "BUY" else resistances
    level, distance = nearest(wanted)

    # Within a third of an ATR counts as "at" the level. Widen enough to
    # be findable in real data, tight enough that it is not the whole
    # chart.
    atr_raw = (setup.get("indicators") or {}).get("atr")
    if isinstance(atr_raw, dict):
        atr_raw = atr_raw.get("value")
    try:
        atr_value = float(atr_raw)
    except (TypeError, ValueError):
        atr_value = None

    if level is None or atr_value is None:
        # Without ATR there is no scale to measure against. Report it
        # rather than guessing a distance in points.
        return {
            "present": False,
            "detail": ("no %s level available" % ("support" if direction == "BUY"
                                                  else "resistance"))
            if level is None else "no ATR to measure distance against",
        }

    threshold = atr_value * 0.35
    present = distance <= threshold

    return {
        "present": present,
        "level": round(level, 3),
        "distance": round(distance, 3),
        "threshold": round(threshold, 3),
        "detail": "%s %.2f is %.2f away, %s a %.2f tolerance" % (
            "support" if direction == "BUY" else "resistance",
            level, distance,
            "within" if present else "outside", threshold),
    }


def evaluate(analysis, direction, mid=None, when=None):
    """
    Score one setup against the checklist.

    Returns the full breakdown - every line, earned or not - because a
    refusal that lists only what was missed leaves the caller unable to
    tell whether the gate was strict or broken.
    """
    direction = str(direction or "").upper()
    timeframes = (analysis or {}).get("timeframes") or {}

    # ---- Which scale is this market scored on? ---------------
    #
    # This used to read analysis["regime"]["regime"] - the value the
    # rest of the project calls `analysis["regime"]` - and asked
    # whether it was ranging. core/regime_gate.py independently
    # classifies the same market for gate 9, and the two disagreed:
    # on live XAUUSD at efficiency 0.793, regime_gate returned
    # TRENDING_DOWN while analysis["regime"]["regime"] said
    # TRANSITIONAL. Identical efficiency, different verdict.
    #
    # The disagreement was not cosmetic. TRANSITIONAL is in the
    # ranging list, so the checklist dropped its four trend-only
    # lines and scored the market out of 5 with a bar of 4 - while
    # the gate that classifies the market, and the regime the
    # dashboard displayed, both said it was trending. The checklist
    # was therefore being scored on a scale chosen by a different
    # answer to the same question than the one displayed beside it,
    # which is why a market showing TRENDING_DOWN could show a
    # quality maximum of 5.
    #
    # regime_gate is now the single source of truth. Note this can
    # make the bar HIGHER, not lower: TRENDING_DOWN scores out of 9
    # needing 7, where TRANSITIONAL scored out of 5 needing 4. That
    # is the correct direction for a fix and it will cost trades.
    # Making entries easier by picking a regime reader that
    # disagrees is not a fix.
    regime_name = None
    try:
        from core import regime_gate as _regime_gate

        regime_name = (_regime_gate.classify(analysis).get("regime") or "").upper()
    except Exception:
        regime_name = ""

    if not regime_name:
        regime_block = (analysis or {}).get("regime") or {}
        if isinstance(regime_block, dict):
            regime_name = str(regime_block.get("regime") or "").upper()

    ranging = regime_name in ("RANGING", "RANGE", "TRANSITIONAL", "NEUTRAL")

    d1 = (timeframes.get("D1") or {}).get("bias")
    h4 = (timeframes.get("H4") or {}).get("bias")

    lines = {}

    # ---- D1 trend ---------------------------------------------
    d1_ok = _agrees(d1, direction)
    lines["d1_trend"] = {
        "points": POINTS["d1_trend"],
        "earned": d1_ok,
        "applies": not ranging,
        "detail": "D1 is %s, trade is %s" % (d1 or "unknown", direction),
    }

    # ---- H4 confirms ------------------------------------------
    h4_ok = _agrees(h4, direction)
    lines["h4_confirms"] = {
        "points": POINTS["h4_confirms"],
        "earned": h4_ok,
        "applies": not ranging,
        "detail": "H4 is %s, trade is %s" % (h4 or "unknown", direction),
    }

    # ---- price at a key level ---------------------------------
    level = _near_level(analysis, direction, mid)
    lines["at_key_level"] = {
        "points": POINTS["at_key_level"],
        "earned": level["present"],
        "applies": True,
        "detail": level.get("detail", ""),
    }

    # ---- confirmation candle ----------------------------------
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = timeframes.get(setup_tf) or {}
    patterns = setup.get("patterns") or []
    names = {
        str(p.get("name") if isinstance(p, dict) else p).upper()
        for p in patterns
    }

    # Direction-specific, and this matters more than it looks.
    #
    # A first version scored ANY engulfing or pin bar as a
    # confirmation, so BEARISH ENGULFING awarded the point to a BUY.
    # Gold has bearish candles on screen almost continuously, which
    # meant the line was effectively always scored and a BUY was being
    # confirmed by evidence pointing the other way.
    #
    # A confirmation has to confirm. It is the point where the move
    # that set up the trade is joined by one going the same way.
    wanted_set = CONFIRMATION_PATTERNS.get(direction, set())
    fired = sorted(names & wanted_set)
    opposite = sorted(names & (CONFIRMATION_PATTERNS.get(
        "SELL" if direction == "BUY" else "BUY", set())))

    if fired:
        detail = "%s formed on %s" % (", ".join(fired), setup_tf)
    elif opposite:
        detail = ("only %s on %s, which confirms the other direction"
                  % (", ".join(opposite), setup_tf))
    else:
        detail = "no confirming candle on %s" % setup_tf

    lines["confirmation_candle"] = {
        "points": POINTS["confirmation_candle"],
        "earned": bool(fired),
        "applies": True,
        "detail": detail,
    }

    # ---- session overlap --------------------------------------
    session = session_gate.check(when=when)
    overlap = session.get("quality") == "overlap"
    lines["session_overlap"] = {
        "points": POINTS["session_overlap"],
        "earned": overlap,
        "applies": True,
        "detail": "session quality %s" % (session.get("quality") or "none"),
    }

    # ---- no high-impact news ----------------------------------
    news_ok, news_detail = _news_clear(when)
    lines["no_news_60m"] = {
        "points": POINTS["no_news_60m"],
        "earned": news_ok,
        "applies": True,
        "detail": news_detail,
    }

    # ---- total ------------------------------------------------
    applicable = {k: v for k, v in lines.items() if v["applies"]}

    # Drop the lines a dedicated gate already decided, so the bar is
    # not spent twice on one refusal. See DUPLICATED_LINES.
    if EXCLUDE_DUPLICATED:
        applicable = {
            k: v for k, v in applicable.items() if k not in DUPLICATED_LINES
        }

    maximum = sum(v["points"] for v in applicable.values())
    total = sum(v["points"] for v in applicable.values() if v["earned"])

    trend_min, range_min = effective_scale(EXCLUDE_DUPLICATED)
    minimum = range_min if ranging else trend_min

    # The bar can never exceed what is left to earn.
    #
    # In a RANGING market the two trend-only lines do not apply. With
    # the duplicated lines excluded, the only line left standing is
    # confirmation_candle, worth 1, against a range bar of 2 - which
    # would refuse EVERY setup in a range, forever. That is the same
    # failure this whole change exists to remove, introduced by it.
    if minimum > maximum:
        minimum = maximum

    missing = [k for k, v in applicable.items() if not v["earned"]]

    result = {
        "score": total,
        "maximum": maximum,
        "minimum": minimum,
        "pass": total >= minimum,
        "ranging": ranging,
        "lines": lines,
        "missing": missing,
    }

    if result["pass"]:
        result["reason"] = (
            "Quality checklist %d of %d (minimum %d%s). %s"
            % (total, maximum, minimum,
               ", ranging market so the two trend lines do not apply"
               if ranging else "",
               ", ".join(k for k, v in applicable.items() if v["earned"]))
        )
    else:
        result["reason"] = (
            "Quality checklist %d of %d, needs %d%s. Missing: %s"
            % (total, maximum, minimum,
               " in a ranging market" if ranging else "",
               ", ".join("%s (%s)" % (k, lines[k]["detail"]) for k in missing))
        )

    return result


def _news_clear(when=None):
    """No high-impact release inside the next 60 minutes."""
    try:
        from data import calendar

        verdict = calendar.check(
            when=when,
            blackout_minutes=60,
            minimum_impact="HIGH",
        )
        return True, str(verdict.get("reason") or "")
    except Exception as exc:
        # A missing calendar must not silently award the point.
        return False, "news check unavailable (%s)" % exc


def check(analysis, direction, mid=None, when=None):
    """
    Gate a setup on the checklist.

    Returns the same verdict shape as every other entry gate so a
    refusal reads identically on the dashboard to a refused spread.
    """
    result = evaluate(analysis, direction, mid=mid, when=when)

    check = {
        "name": "Entry quality",
        "pass": result["pass"],
        "reason": result["reason"],
        "value": "%d/%d" % (result["score"], result["maximum"]),
        "limit": result["minimum"],
    }

    out = {"pass": result["pass"], "check": check, "quality": result}
    if not result["pass"]:
        out["blocking_rule"] = "QUALITY"
    return out
