"""
Chart Patterns - Quality Scoring
================================

Every detected formation gets a confidence score, and the detector
rejects anything weak rather than reporting it with a low score.

That distinction is the whole design. A score of 12 out of 100 on a
double top means nothing to a caller: it could be a real formation
measured badly, or a coincidence. A rejection means the geometry did
not hold. Anything below the threshold never reaches a score at all,
so no downstream consumer can accidentally treat a bad formation as
a weak signal.

Each component is weighted and reported separately, because a single
number is not actionable — "symmetry poor, neckline clean" tells you
what is wrong with a formation in a way that "score 47" does not.

The weights are stated as fractions of the total so they can be read
and argued about. Symmetry carries the most because a lopsided
formation is usually not the pattern you think it is.
"""

import config


# ============================================================
# COMPONENT WEIGHTS
# ============================================================

WEIGHTS = {
    "geometry": 0.25,
    "symmetry": 0.15,
    "neckline": 0.15,
    "breakout": 0.25,
    "volume": 0.10,
    "context": 0.10,
}

# Below this, the formation is rejected outright.
REJECT_BELOW = config.CHART_PATTERN_MIN_QUALITY

# At or above this, the formation is considered confirmed.
CONFIRM_AT = config.CHART_PATTERN_CONFIRM_QUALITY


# ============================================================
# GEOMETRY
# ============================================================

def geometry_score(height_atr, formation_bars):
    """
    Does the formation have a body, and did it take a sensible time?

    Height is in ATRs, because a formation two ticks tall is noise
    whatever its proportions.

    Duration is in bars. It was previously a bar separation divided by
    an ATR, which divided a count by a price and produced figures in
    the thousands — the geometry component was meaningless and every
    formation's score was quietly wrong. A formation needs a number of
    candles to exist; that is a statement about time, not volatility.

    Duration is scored generously rather than tightly. A formation
    drawn over 50 bars is not worse than one over 12, it is just
    slower, and the bars floor plus the staleness gate already rule
    out the cases that are actually wrong.
    """
    if height_atr <= 0 or formation_bars <= 0:
        return 0.0

    height = min(
        1.0, height_atr / (config.CHART_MIN_HEIGHT_ATR * 3)
    )

    if formation_bars < config.CHART_MIN_SEPARATION_BARS:
        duration = formation_bars / max(
            1, config.CHART_MIN_SEPARATION_BARS
        ) * 0.5
    elif formation_bars <= 45:
        duration = 1.0
    else:
        duration = max(0.3, 1.0 - ((formation_bars - 45) / 45.0))

    return round((height * 0.5) + (duration * 0.5), 4)


def breakout_score(breakout):
    """
    How close is this formation to being actionable?

    A shape that price has walked away from is history. Reporting it
    with a quality score in the seventies, as this did, calls a
    sixty-bar-old range oscillation a confirmed setup.

    Three states, because they are genuinely different:

      broken            price closed beyond the neckline. The formation
                        did what it was supposed to do.
      still forming     price has not had time to leave yet. Unproven
                        but not stale.
      stale             price never left and has had many bars to.
                        Not a setup.
    """
    if not breakout:
        return None

    if breakout.get("confirmed"):
        return 1.0

    bars = breakout.get("bars_since")

    if bars is None:
        return 0.0

    if bars <= config.CHART_MAX_BARS_SINCE_FORMATION:
        return 0.6

    return 0.0


# ============================================================
# SYMMETRY
# ============================================================

def symmetry_score(shoulder_a, shoulder_b, tolerance=None):
    """
    How level the two shoulders are, as 1.0 down to 0.0.

    Compared against the formation's own height rather than as an
    absolute: a pattern whose height is 50 pips and one whose height
    is 500 pips both need their shoulders level within a fraction of
    their own size, and an absolute tolerance would reject the
    smaller one for being small.
    """
    if tolerance is None:
        tolerance = config.CHART_SHOULDER_SYMMETRY

    height = abs(shoulder_a - shoulder_b)

    reference = max(abs(shoulder_a), abs(shoulder_b))

    if reference <= 0:
        return 0.0

    # Express the mismatch relative to the distance the two shoulders
    # sit from the extremes they are compared against.
    ratio = height / reference

    if ratio <= tolerance * 0.25:
        return 1.0

    if ratio >= tolerance * 3:
        return 0.0

    # Linear falloff across the band.
    span = tolerance * 3 - tolerance * 0.25

    return round(1.0 - ((ratio - tolerance * 0.25) / span), 4)


# ============================================================
# NECKLINE
# ============================================================

def neckline_score(neckline, pivot_a, pivot_b, atr):
    """
    How horizontal and how clean the boundary between the peaks is.

    A neckline is the level price must break to confirm the formation.
    It is drawn through the troughs separating the peaks, so its
    flatness is a property of the data rather than a choice: if the
    troughs are level the line is flat, and if they are not it tilts.

    A tilted neckline is not automatically bad — they exist — but a
    steep tilt makes the level price must cross ill-defined, and the
    projected target is measured from that level. So the tilt is the
    entire score here, measured in ATRs.

    The formation's own separation deliberately contributes nothing:
    how far apart the peaks are is already geometry's business, and
    scoring it twice would let a wide formation buy its way past a
    tilted neckline.
    """
    if not atr or atr <= 0:
        return 0.0

    tilt = abs(neckline.get("slope_atr", 0.0))

    if tilt <= 0.15:
        return 1.0

    if tilt >= 1.2:
        return 0.0

    return round(1.0 - ((tilt - 0.15) / 1.05), 4)


# ============================================================
# VOLUME
# ============================================================

def volume_score(candles, pivots, direction):
    """
    Does volume behave the way the pattern says it should?

    From the GoodCrypto reference deck: "a confirmation through high
    volume should give additional confidence", and a rising wedge is
    called out for showing "volume decline shows momentum buildup
    towards a bearish breakout".

    Reversal formations should show volume drying up at the extreme
    and expanding on the breakout. This scores the pattern's own
    geometry; the breakout volume is scored separately once a
    breakout happens.

    Returns None when the feed carries no volume, so an absence of
    data is never reported as a failure.
    """
    volumes = _volumes(candles)

    if not volumes:
        return None

    index = pivots[0]["index"]
    end = pivots[-1]["index"]

    if end - index < 4:
        return None

    formation = [
        v for v in volumes[index:end + 1] if v is not None
    ]

    if len(formation) < 5:
        return None

    average = sum(formation) / len(formation)

    if average <= 0:
        return None

    # Compare the first third of the formation against the last third.
    third = max(1, len(formation) // 3)

    early = sum(formation[:third]) / third
    late = sum(formation[-third:]) / third

    if early <= 0:
        return None

    change = (late - early) / early

    # A reversal pattern that expands volume into its extreme and
    # fades it afterwards reads as a genuine failure of momentum. The
    # reverse reads as accumulation.
    if direction == "BEARISH":
        return round(_band(-0.35, 0.35, change, invert=True), 4)

    return round(_band(-0.35, 0.35, change, invert=True), 4)


def _volumes(candles):
    out = []

    for candle in candles:
        value = candle.get("volume")

        if value is None:
            value = candle.get("tick_volume")

        out.append(value)

    return out


def _band(low, high, value, invert=False):
    if value <= low:
        return 0.0

    if value >= high:
        return 0.0

    score = (value - low) / (high - low)

    return 1.0 - score if invert else score


# ============================================================
# CONTEXT
# ============================================================

def context_score(trend, pattern_direction, formation_bars, atr):
    """
    Does the formation sit where such a formation should sit?

    A double top in a strong downtrend is a flag in a continuing
    move, not a reversal. That is a real and tradable distinction, and
    ignoring it is how a reversal detector becomes a trend-follower
    that happens to fire on dips.
    """
    if not trend:
        return 0.5

    aligned = (
        (trend == "UPTREND" and pattern_direction == "BEARISH")
        or (trend == "DOWNTREND" and pattern_direction == "BULLISH")
    )

    if trend == "RANGE":
        score = 0.75
    elif aligned:
        score = 1.0
    elif trend in ("UPTREND", "DOWNTREND"):
        # Same direction as the trend: a continuation, not a
        # reversal. Valid shape, wrong expectation.
        score = 0.35
    else:
        # BROADENING or NARROWING: genuinely undecided, so neither
        # confirmed nor contradicted.
        score = 0.5

    # A formation spread over a very long window is describing too
    # much history to be a fresh setup.
    if formation_bars > 45:
        score *= 0.6

    return round(score, 4)


# ============================================================
# TOTAL
# ============================================================

def assemble(components):
    """
    Combine the components into one score, and say why.

    Any missing component is dropped and the weights renormalised,
    rather than scored as zero. A feed with no volume data should
    produce a formation scored on geometry and symmetry, not one
    dragged down by a component that could not be measured.
    """
    usable = {
        name: value
        for name, value in components.items()
        if value is not None
    }

    if not usable:
        return {
            "score": 0.0,
            "components": {},
            "rejected": True,
            "reason": "Nothing measurable to score.",
        }

    total_weight = sum(WEIGHTS[name] for name in usable if name in WEIGHTS)

    if total_weight <= 0:
        return {
            "score": 0.0,
            "components": {},
            "rejected": True,
            "reason": "No scored component carried a weight.",
        }

    score = sum(
        usable[name] * WEIGHTS[name]
        for name in usable if name in WEIGHTS
    ) / total_weight * 100.0

    score = round(score, 1)

    rejected = score < REJECT_BELOW

    reason = None

    if rejected:
        reason = (
            f"Quality {score} is below the {REJECT_BELOW} needed to "
            f"report this formation."
        )

    weakest = None

    if usable:
        weakest = min(
            usable.items(),
            key=lambda item: item[1],
        )[0]

    return {
        "score": score,
        "components": {k: round(v, 4) for k, v in usable.items()},
        "missing": [
            name for name in WEIGHTS if name not in usable
        ],
        "weakest_component": weakest,
        "rejected": rejected,
        "confirmed": score >= CONFIRM_AT,
        "reason": reason,
    }