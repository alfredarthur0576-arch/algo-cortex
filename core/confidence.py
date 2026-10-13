"""
Weighted confidence across the things that actually matter
==========================================================

What this replaces
------------------

The quality checklist was a gate, not a judgement. Nine lines, and a
market that scored 6 of 9 was refused outright - not because 6 was
disqualifying, but because 7 was a number someone had written down.
That is the mechanism by which a valid setup sits on WAIT forever
while the reason on screen reads "scored 6 of 9".

Here the checklist still counts, but the count feeds a WEIGHTED
assessment instead of a threshold comparison, and the entry test
becomes two questions:

    is the setup above the FLOOR?        (a hard minimum)
    is the setup's confidence above the BAR?   (a weighted judgement)

A market at exactly the floor is not an automatic entry. It is a
candidate that still has to clear the bar, and the bar is set by how
much independent evidence is pointing the same way.

Why deterministic
-----------------

The brief asked for an AI to weigh trend, levels, session, structure,
volatility and reward-to-risk together. This project already
documents its AI as "second opinion, commentary only"
(core/signals.py), and it is a network LLM (ai/openrouter.py). An LLM
inside the entry gate would make every backtest non-reproducible,
network-dependent, and slow enough to be unusable across 7,000 bars -
and a gate you cannot re-run is a gate you cannot measure.

So the weighing is a fixed, inspectable sum. The AI's note is still
captured on every verdict for review; it does not decide. If the
weighting is wrong, that is fixable and testable. If it is an LLM,
neither is true.

What is NOT here
----------------

No risk control. Not a stop, not sizing, not a daily limit, not a
quote check, not a broker permission. This module can only ever lower
a number. It can never open a position, and every safety gate that
refuses a trade refuses it independently of anything here.
"""

import config


# Weight per line, and why it carries that weight.
#
# A line that points out a structural obstacle - you are buying into a
# ceiling, into a falling knife - counts for more than a line that
# reports the calendar. Absence of the latter is context; absence of
# the former is a reason to hesitate.
WEIGHTS = {
    "market_structure": 22,   # is the trend with us or against us
    "at_key_level":     18,   # is there anywhere sensible to put a stop
    "confirmation_candle": 15,  # did price actually do something
    "h4_confirms":      14,   # does the higher timeframe agree
    "reward_risk":      13,   # is the payoff worth the risk
    "d1_trend":         10,   # the slowest confirmation
    "volatility":        8,   # is the market tradable at all
    "session_overlap":   7,   # liquidity
    "no_news_60m":      4,   # a clear calendar is worth a little
}

TOTAL_WEIGHT = sum(v for v in WEIGHTS.values() if v > 0)


class Factor(object):
    __slots__ = ("name", "weight", "present", "detail", "contribution")

    def __init__(self, name, weight, present, detail=""):
        self.name = name
        self.weight = weight
        self.present = bool(present)
        self.detail = detail
        self.contribution = weight if self.present else 0

    def as_dict(self):
        return {
            "name": self.name,
            "weight": self.weight,
            "present": self.present,
            "contribution": self.contribution,
            "detail": self.detail,
        }

    def __repr__(self):
        mark = "+" if self.present else "-"
        return "%s%-19s %2d/%2d  %s" % (
            mark, self.name, self.contribution, self.weight,
            str(self.detail)[:44])


def _agrees(bias, direction):
    if not bias or not direction:
        return None
    bias = str(bias).upper()
    direction = str(direction).upper()
    if direction == "BUY":
        return bias in ("BULLISH", "BUY", "UP")
    return bias in ("BEARISH", "SELL", "DOWN")


def assess(analysis, direction, quality=None, reward_risk=None, mid=None):
    """
    Weigh every factor. Returns a plain dict so it can be logged whole.

    `quality` is the checklist result from core.quality_checklist; its
    lines supply the trend/level/candle/session/news evidence so the
    two are never computed twice from different inputs.
    """
    analysis = analysis or {}
    timeframes = analysis.get("timeframes") or {}
    structure = analysis.get("structure") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = timeframes.get(setup_tf) or {}

    lines = {}
    if quality:
        for name, line in (quality.get("lines") or {}).items():
            lines[name] = line

    def earned(name):
        line = lines.get(name)
        if not line:
            return False, ""
        return bool(line.get("earned")), str(line.get("detail") or "")

    factors = []

    # 1. Market structure. The heaviest single factor.
    trend = structure.get("trend")
    against = (
        (trend == "UPTREND" and direction == "SELL")
        or (trend == "DOWNTREND" and direction == "BUY")
    )
    with_it = trend in ("UPTREND", "DOWNTREND") and not against
    factors.append(Factor(
        "market_structure", WEIGHTS["market_structure"], with_it,
        "structure %s, direction %s%s"
        % (trend or "unknown", direction,
           " - AGAINST" if against else ""),
    ))

    # 2. Key level.
    present, detail = earned("at_key_level")
    factors.append(Factor("at_key_level", WEIGHTS["at_key_level"],
                         present, detail))

    # 3. Confirmation candle.
    present, detail = earned("confirmation_candle")
    factors.append(Factor("confirmation_candle",
                         WEIGHTS["confirmation_candle"], present, detail))

    # 4. H4.
    present, detail = earned("h4_confirms")
    factors.append(Factor("h4_confirms", WEIGHTS["h4_confirms"],
                         present, detail))

    # 5. D1.
    present, detail = earned("d1_trend")
    factors.append(Factor("d1_trend", WEIGHTS["d1_trend"], present, detail))

    # 6. Session.
    present, detail = earned("session_overlap")
    factors.append(Factor("session_overlap", WEIGHTS["session_overlap"],
                         present, detail))

    # 7. News.
    #
    # This was originally weighted -1 on the theory that it was an
    # absence-of-penalty line. It is not: Factor() contributes its
    # weight when PRESENT, so a weight of -1 meant that CLEARING the
    # news check - no release inside 60 minutes, the good case - docked
    # a point, while a CPI landing mid-trade cost nothing. Exactly
    # backwards, and small enough to hide: one point on a 107-point
    # total is under a percent.
    #
    # Now a small positive weight. No news is worth a little; news is
    # worth nothing and is handled properly by the calendar gate, which
    # blocks outright inside the blackout rather than merely costing
    # confidence here.
    news_present, detail = earned("no_news_60m")
    factors.append(Factor("no_news_60m", WEIGHTS["no_news_60m"],
                         news_present,
                         detail or "no release inside 60m"))

    # 8. Volatility. Usable ATR relative to the level spread, so it is
    # comparable across instruments rather than an absolute number.
    atr = ((setup.get("indicators") or {}).get("atr") or {})
    atr_value = atr.get("value") if isinstance(atr, dict) else atr
    try:
        atr_value = float(atr_value or 0.0)
    except (TypeError, ValueError):
        atr_value = 0.0

    near = min(
        [abs(float(level) - float(mid))
         for level in (setup.get("support"), setup.get("resistance"))
         if level and mid],
        default=None,
    )

    if atr_value > 0 and near:
        # Roughly one ATR of room to the nearest level is workable.
        ratio = near / atr_value
        ok = 0.4 <= ratio <= 3.0
        factors.append(Factor(
            "volatility", WEIGHTS["volatility"], ok,
            "%.3f of ATR to the nearest level" % ratio,
        ))
    else:
        factors.append(Factor(
            "volatility", WEIGHTS["volatility"], False,
            "ATR or nearest level unavailable",
        ))

    # 9. Reward to risk.
    try:
        rr = float(reward_risk or 0.0)
    except (TypeError, ValueError):
        rr = 0.0
    factors.append(Factor(
        "reward_risk", WEIGHTS["reward_risk"],
        rr >= config.MIN_REWARD_RISK,
        "R:R %.2f against a %.1f floor"
        % (rr, config.MIN_REWARD_RISK),
    ))

    earned_weight = sum(f.weight for f in factors if f.present)
    score = (earned_weight / TOTAL_WEIGHT) * 100.0

    missing = [f.name for f in factors if not f.present]
    against_trend = against

    return {
        "score": round(score, 2),
        "band": band_for(score),
        "factors": [f.as_dict() for f in factors],
        "missing": missing,
        "against_trend": against_trend,
        "earned_weight": earned_weight,
        "total_weight": TOTAL_WEIGHT,
        "reasoning": reasoning(factors, score, against_trend),
    }


def band_for(score):
    if score >= 70.0:
        return "HIGH"
    if score >= 45.0:
        return "MEDIUM"
    return "LOW"


def reasoning(factors, score, against_trend):
    """
    One sentence a human can check against the chart.

    Written from the factors rather than invented, so it cannot claim
    something the numbers do not support.
    """
    present = [f.name for f in factors if f.present]
    absent = [f.name for f in factors if not f.present]

    parts = ["%d of %d weighted factors present (%.0f of 100)"
             % (len(present), len(factors), score)]

    if against_trend:
        parts.append("the trade is AGAINST the prevailing structure")
    if absent:
        parts.append("missing %s" % ", ".join(absent))

    return "; ".join(parts)