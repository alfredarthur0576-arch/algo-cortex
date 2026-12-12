"""
Symbol view - bias, grade, tradeable flag, confluence (Items B + F).

One deterministic summary per instrument:

  bias          bullish / bearish / neutral, from the multi-
                timeframe alignment score (structure trends when
                the v2 engine has read them, timeframe biases
                until then - same signed formula either way)
  grade         A / B / C from the confluence score (preregistered
                in docs/TRIAL_LOG.md: A >= 8, B 5-7, C <= 4)
  tradeable_now mirrors the latest gate verdict when a decision
                row is supplied; otherwise False with an explicit
                "no verdict yet" reason. Analysis alone never
                claims tradeability.
  confluence    five components, 0/1/2 points each, every
                component carrying its own detail string so chat
                can explain the score ("why") without recomputing.

This module is ADDITIVE: it reads an analysis dict (and optionally
a decision row) and returns a new dict. It changes no gate, no
score the decision layer uses, and no automatic behaviour. The
structure-based alignment source arrives with Item C; until then
the timeframe-bias source feeds the same formula.
"""

_TF_WEIGHTS = {"D1": 2.0, "H4": 2.0, "H1": 1.0}


def _signed_bias(value):
    text = str(value or "").upper()
    if text in ("BULLISH", "UP", "UPTREND"):
        return 1.0
    if text in ("BEARISH", "DOWN", "DOWNTREND"):
        return -1.0
    return 0.0


def alignment_from_analysis(analysis):
    """
    Signed trend alignment in [-1, 1] from D1/H4/H1.

    Prefers per-timeframe structure trends (analysis
    ["structure_multi"], Item C) and falls back to the timeframe
    bias readings the analysis already carries. Weights are
    preregistered: D1 2, H4 2, H1 1.
    """
    multi = analysis.get("structure_multi") or {}
    total_weight = 0.0
    total = 0.0

    for tf, weight in _TF_WEIGHTS.items():
        entry = multi.get(tf)
        if isinstance(entry, dict) and entry:
            value = _signed_bias(entry.get("trend"))
        else:
            per_tf = ((analysis.get("overall") or {})
                      .get("timeframe_bias") or {}).get(tf) or {}
            value = _signed_bias(per_tf.get("bias"))

        total += weight * value
        total_weight += weight

    return total / total_weight if total_weight > 0 else 0.0


def _atr_of(analysis):
    timeframes = analysis.get("timeframes") or {}
    setup = timeframes.get("M15") or {}
    indicators = setup.get("indicators") or {}
    try:
        return float((indicators.get("atr") or {}).get("value") or 0)
    except (TypeError, ValueError):
        return 0.0


def _component_trend(alignment, bias):
    if bias == "neutral":
        return 1, "no directional trend to align with"
    aligned = (alignment > 0.2 and bias == "bullish") or \
        (alignment < -0.2 and bias == "bearish")
    if aligned and abs(alignment) >= 0.6:
        return 2, "higher timeframes aligned %s (%.2f)" % (bias, alignment)
    if aligned or alignment == 0.0:
        return 1, "trend alignment %.2f for a %s read" % (alignment, bias)
    return 0, "trend alignment %.2f opposes a %s read" % (alignment, bias)


def _component_level(analysis, bias, atr_value):
    levels = analysis.get("key_levels") or {}
    if atr_value <= 0:
        return 0, "no ATR available to measure level distance"

    if bias == "bearish":
        level = levels.get("resistance") or {}
    else:
        level = levels.get("support") or {}

    if not level:
        return 0, "no %s level on record" % (
            "resistance" if bias == "bearish" else "support")

    try:
        distance = abs(float(level.get("distance") or 0))
    except (TypeError, ValueError):
        return 0, "level distance unreadable"

    ratio = distance / atr_value
    kind = "resistance" if bias == "bearish" else "support"
    if ratio <= 0.5:
        return 2, "%s %.2f ATR away" % (kind, ratio)
    if ratio <= 1.0:
        return 1, "%s %.2f ATR away" % (kind, ratio)
    return 0, "%s %.2f ATR away (too far to matter)" % (kind, ratio)


def _level_ratio(analysis, bias, atr_value):
    """Distance to the directional level in ATR units, or None."""
    if atr_value <= 0:
        return None
    levels = analysis.get("key_levels") or {}
    level = (levels.get("resistance") or {}) if bias == "bearish" \
        else (levels.get("support") or {})
    if not level:
        return None
    try:
        return abs(float(level.get("distance") or 0)) / atr_value
    except (TypeError, ValueError):
        return None


def _component_pattern(analysis, bias, alignment, level_ratio):
    timeframes = analysis.get("timeframes") or {}
    setup = timeframes.get("M15") or {}
    patterns = setup.get("patterns") or []
    triggers = setup.get("trigger_patterns") or []

    wanted = {"bullish": "BULLISH", "bearish": "BEARISH"}.get(bias)

    if wanted is None:
        return 0, "no directional bias for a pattern to confirm"

    # 2 points: preregistered ATR trigger pattern (Item E), at a
    # scored level (within 1.0 ATR), in the higher-timeframe trend
    # direction. Anything less is informational and scores 1.
    trend_aligned = (bias == "bullish" and alignment > 0.2) or \
        (bias == "bearish" and alignment < -0.2)

    for pattern in triggers:
        if not isinstance(pattern, dict):
            continue
        if str(pattern.get("bias") or "").upper() != wanted:
            continue
        if level_ratio is not None and level_ratio <= 1.0 \
                and trend_aligned:
            return 2, "%s trigger at a level in the %s trend" % (
                pattern.get("name") or "pattern", bias)
        return 1, "%s trigger formed but not at a level in trend" % (
            pattern.get("name") or "pattern")

    for pattern in patterns:
        if not isinstance(pattern, dict):
            continue
        if str(pattern.get("bias") or "").upper() == wanted:
            return 1, "%s formed on M15 aligned %s" % (
                pattern.get("name") or "pattern", bias)

    return 0, "no aligned pattern on the last closed M15 bar"


def _component_regime(analysis, bias):
    regime = str((analysis.get("regime") or {}).get("regime") or "")
    direction = str((analysis.get("regime") or {}).get("direction") or "")

    # The learning regime reader emits TRENDING_UP / TRENDING_DOWN
    # (and a bare TRENDING with a separate direction field).
    if regime == "TRENDING_UP":
        direction = "UP"
    elif regime == "TRENDING_DOWN":
        direction = "DOWN"

    if not regime.startswith("TRENDING"):
        return 1, "regime is %s (ranging scores neutral)" % (
            regime or "unread")

    aligned = (bias == "bullish" and direction.upper() == "UP") or \
        (bias == "bearish" and direction.upper() == "DOWN")

    if aligned:
        return 2, "trending %s, aligned with the read" % direction
    if bias == "neutral":
        return 1, "trending %s, no directional read to align" % direction
    return 0, "trending %s, against the read" % direction


def _component_costs(analysis, atr_value):
    quote = analysis.get("quote") or {}
    canonical = str(analysis.get("canonical") or "").upper()

    try:
        spread_price = float(quote.get("ask") or 0) - float(
            quote.get("bid") or 0)
    except (TypeError, ValueError):
        spread_price = 0.0

    if quote.get("spread_trustworthy") is False and canonical == "BTCUSD":
        import config

        floor = float(
            getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0) or 0.0)
        spread_price = max(spread_price, floor)

    if atr_value <= 0:
        return 0, "no ATR available to price the spread against"

    ratio = spread_price / atr_value
    if ratio <= 0.25:
        return 2, "effective spread %.3f ATR" % ratio
    if ratio <= 0.5:
        return 1, "effective spread %.3f ATR" % ratio
    return 0, "effective spread %.3f ATR is wide" % ratio


def build_view(analysis, decision=None):
    """
    The per-symbol view: bias, grade, tradeable flag, confluence.

    `decision` is an optional gate-verdict row (scanner decision
    dict). Without it, tradeable_now is False with the reason
    "no verdict yet" - analysis alone never claims tradeability.
    """
    analysis = analysis or {}
    canonical = str(analysis.get("canonical") or "").upper()

    alignment = alignment_from_analysis(analysis)

    if alignment > 0.2:
        bias = "bullish"
    elif alignment < -0.2:
        bias = "bearish"
    else:
        bias = "neutral"

    atr_value = _atr_of(analysis)

    trend_pts, trend_detail = _component_trend(alignment, bias)
    level_pts, level_detail = _component_level(analysis, bias, atr_value)
    pattern_pts, pattern_detail = _component_pattern(
        analysis, bias, alignment, _level_ratio(analysis, bias, atr_value))
    regime_pts, regime_detail = _component_regime(analysis, bias)
    costs_pts, costs_detail = _component_costs(analysis, atr_value)

    components = {
        "trend": {"points": trend_pts, "detail": trend_detail},
        "level": {"points": level_pts, "detail": level_detail},
        "pattern": {"points": pattern_pts, "detail": pattern_detail},
        "regime": {"points": regime_pts, "detail": regime_detail},
        "costs": {"points": costs_pts, "detail": costs_detail},
    }
    score = sum(c["points"] for c in components.values())

    if score >= 8:
        grade = "A"
    elif score >= 5:
        grade = "B"
    else:
        grade = "C"

    if isinstance(decision, dict) and decision:
        tradeable = bool(decision.get("ok", decision.get("pass")))
        if tradeable:
            tradeable_reason = "latest gate verdict passed all gates"
        else:
            rule = decision.get("blocking_rule") or "refused"
            tradeable_reason = "latest verdict refused: %s" % rule
    else:
        tradeable = False
        tradeable_reason = "no gate verdict yet (analysis only)"

    return {
        "canonical": canonical,
        "bias": bias,
        "grade": grade,
        "tradeable_now": tradeable,
        "tradeable_reason": tradeable_reason,
        "alignment": round(alignment, 3),
        "confluence": {"score": score, "maximum": 10,
                       "components": components},
    }
