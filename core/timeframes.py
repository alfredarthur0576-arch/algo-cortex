"""
Core - Multi-Timeframe Grading
==============================

How much a set of timeframe readings disagrees, and what that is worth.

Why this is graded rather than binary
-------------------------------------

The engine previously refused ANY setup where the timeframes
disagreed. That is defensible and it is wrong, because the
disagreements are not equal:

  H4 says NEUTRAL, M15 says BEARISH
      The higher timeframe has no opinion. That is an ordinary
      retracement, not a conflict, and refusing it throws away most
      of the setups that actually work.

  H4 says BULLISH, M15 says BEARISH
      The larger trend is pointing the other way. Trading that is
      catching a falling knife, and refusing it is right.

Collapsing both into "conflicting" means the filter cannot tell a
routine pullback from a genuine reversal fight, so it either blocks
everything or nothing. The user's brief asks for the opposite:
penalise disagreement rather than refusing on it, so that a strong
lower-timeframe read is not discarded purely because the larger
frames are quiet.

Severity, not presence
----------------------

Agreement is scored by how much the higher-weighted frames disagree,
using the same TIMEFRAME_WEIGHT the combiner already applies — H4 at
0.35 counts for seven times what M5 at 0.05 does. That is deliberate:
a disagreement on H4 matters far more than one on M5, and a penalty
that cannot tell them apart is not measuring anything.

Three bands, and the middle one is the point:

  ALIGNED       full score. Trade normally.
  PARTIAL       the larger frames are neutral or mildly opposed.
                Eligible, with a penalty. This is the band that used
                to not exist.
  FIGHTING      a higher frame is actively opposed. Refused, whatever
                the score.

The refusal in FIGHTING is what keeps the user's own example true —
BTCUSD at 24 with conflicting structure does not trade. A penalty
alone would let a high score talk its way through a falling knife.
"""

import config

from analysis import TIMEFRAME_WEIGHT


# Bands
ALIGNED = "ALIGNED"
PARTIAL = "PARTIAL"
FIGHTING = "FIGHTING"

# How opposed the weighted higher timeframes may be before a setup is
# called a fight rather than a disagreement.
#
# 0.55 means: more than half the total timeframe weight is pointed
# against the trade. At that point the setup is not a setup, it is a
# counter-trend bet wearing a score.
FIGHTING_THRESHOLD = 0.55

# Penalty applied to a PARTIAL setup's score, as a fraction of it.
#
# This is the mechanism the brief asks for, so it is a real
# subtraction and not a rounding. A 78 that is mildly opposed on the
# higher frames becomes roughly 70, which still clears a 20 threshold
# on its own merits but ranks below an unopposed 76.
PARTIAL_PENALTY = 0.10


def grade(overall):
    """
    Grade the timeframe agreement for one instrument.

    Returns {"band", "opposed_weight", "supporting_weight",
    "reason", "detail"}. `opposed_weight` and `supporting_weight` are
    fractions of the total weight, so they always sum to 1 across the
    directional frames.
    """
    result = {
        "band": ALIGNED,
        "opposed_weight": 0.0,
        "supporting_weight": 1.0,
        "reason": "",
        "detail": {},
    }

    if not overall:
        result["reason"] = "No multi-timeframe reading."
        return result

    bias = overall.get("bias", "NEUTRAL")

    if bias not in ("BULLISH", "BEARISH"):
        result["band"] = ALIGNED
        result["reason"] = "No directional bias to grade."
        return result

    detail = {}
    supporting = 0.0
    opposed = 0.0
    neutral = 0.0

    for name, entry in (overall.get("timeframe_bias") or {}).items():
        frame_bias = entry.get("bias")
        weight = entry.get("weight", TIMEFRAME_WEIGHT.get(name, 0.1))

        detail[name] = {
            "bias": frame_bias,
            "weight": weight,
            "score": entry.get("score"),
        }

        if frame_bias == bias:
            supporting += weight
        elif frame_bias in ("BULLISH", "BEARISH"):
            opposed += weight
        else:
            # A neutral frame is not opposed, it is undecided. It
            # counts neither way, which is what makes PARTIAL
            # possible rather than every disagreement landing in
            # FIGHTING.
            neutral += weight

    directional = supporting + opposed

    if directional <= 0:
        result["detail"] = detail
        result["reason"] = (
            "No timeframe has a directional opinion, so there is "
            "nothing to disagree about."
        )
        return result

    opposed_fraction = opposed / directional

    result["opposed_weight"] = round(opposed_fraction, 4)
    result["supporting_weight"] = round(supporting / directional, 4)
    result["neutral_weight"] = round(neutral, 4)
    result["detail"] = detail

    opposed_names = [
        name for name, entry in detail.items()
        if entry["bias"] in ("BULLISH", "BEARISH")
        and entry["bias"] != bias
    ]

    if opposed_fraction >= FIGHTING_THRESHOLD:
        result["band"] = FIGHTING
        result["reason"] = (
            f"{opposed_fraction:.0%} of the directional timeframe "
            f"weight is against this {bias} setup"
            + (
                f", led by {', '.join(opposed_names)}."
                if opposed_names else "."
            )
            + " Trading that is a counter-trend bet, whatever the "
              "score."
        )
        return result

    if opposed_fraction > 0:
        result["band"] = PARTIAL
        result["reason"] = (
            f"{opposed_fraction:.0%} of the directional weight is "
            f"against this setup"
            + (
                f" ({', '.join(opposed_names)})."
                if opposed_names else "."
            )
            + " Tradeable with a reduced score, not blocked outright."
        )
        return result

    result["band"] = ALIGNED
    result["reason"] = "Every directional timeframe agrees."

    return result


def penalty_for(band):
    """
    The score multiplier this band earns.

    Only PARTIAL is penalised. ALIGNED and FIGHTING are both full,
    because FIGHTING never reaches the scoring stage — it is refused.
    """
    if band == PARTIAL:
        return 1.0 - PARTIAL_PENALTY

    return 1.0


def describe():
    return {
        "bands": [ALIGNED, PARTIAL, FIGHTING],
        "fighting_threshold": FIGHTING_THRESHOLD,
        "partial_penalty": PARTIAL_PENALTY,
        "note": (
            "Timeframe disagreement is penalised, not refused. A "
            "setup is refused only when most of the directional "
            "weight points the other way. Neutral frames count "
            "neither way, so a quiet higher timeframe produces a "
            "penalty rather than a conflict."
        ),
    }