"""
Risk - Entry Location
=====================

Should this trade be taken *here*, at *this* price?

What this is for
----------------

The engine already decides direction from multi-timeframe bias. This
module answers a separate question that bias alone does not: is the
price the order would fill at a sensible place to enter, given where
support and resistance are and which way the market has been moving?

The failure it prevents
-----------------------

Buying at resistance and selling at support. A bullish score with
price pressed against a major resistance level is a real setup that
usually goes nowhere, because the level is where sellers have been
selling all week. It scores well on the existing engine, because
score measures how convincing the trend reads and not how much room is
left in it. This module is the room check.

Three refusals, each for a different reason
-------------------------------------------

  AT_RESISTANCE   buying into a ceiling. Direction and location
                  disagree.
  AT_SUPPORT      selling into a floor. The mirror image, and the one
                  that costs the most, because a short at support is
                  shorting the only thing holding price up.
  INTO_TREND      trading against the prevailing structure, which is
                  catching a falling knife. A HARD refusal again -
                  it was briefly monitoring-only, and every trade
                  taken while it was off was a SELL into a confirmed
                  uptrend. It still sets would_block_into_trend so
                  the decision stays measurable after the fact.

Each refusal is reported with the level and the distance, because
"blocked" with no number is a filter nobody can argue with.

The tolerance is in ATRs
-----------------------

How close counts as "at" a level is a question about volatility. On
gold a $3 move is noise; on a quiet yen cross it is a trend. Expressed
as a fraction of ATR the same number means the same thing on every
instrument, which a fixed pip distance does not.

This is a filter on top of the score, never a replacement for it
--------------------------------------------------------------------

A setup must still clear MIN_SIGNAL_SCORE. This can only refuse more.
It cannot promote anything, and it has no path to opening a position
on its own.
"""

import config


# ============================================================
# TOLERANCE
# ============================================================

def _default_tolerance():
    return config.ENTRY_LOCATION_ATR


# ============================================================
# LEVELS
# ============================================================

def nearest_level(analysis, direction):
    """
    The support or resistance level price is closest to, on the side
    that matters for this direction.

    For a BUY the ceiling is what can stop it, so resistance is the
    level of interest. For a SELL the floor is, so support is.
    """
    levels = analysis.get("key_levels") or {}

    if direction == "BUY":
        side = levels.get("resistance") or {}
    else:
        side = levels.get("support") or {}

    price = side.get("price")

    if not price:
        return None

    return {
        "price": float(price),
        "kind": (
            "resistance" if direction == "BUY" else "support"
        ),
        "detail": side,
    }


def _atr(analysis):
    setup_tf = config.TF_ROLES.get("setup", "M15")

    frame = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    indicators = frame.get("indicators") or {}

    value = (indicators.get("atr") or {}).get("value")

    try:
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


# ============================================================
# THE CHECK
# ============================================================

def check(analysis, direction, mid=None, atr=None,
          tolerance=None):
    """
    May this trade be entered here?

    Returns {"ok", "reason", "blockers", "location"}. Never opens
    anything; the caller still has to clear the score and the risk
    gates. This adds refusals and nothing else.
    """
    if tolerance is None:
        tolerance = _default_tolerance()

    if atr is None:
        atr = _atr(analysis)

    quote = analysis.get("quote") or {}

    if mid is None:
        mid = quote.get("mid") or quote.get("bid")

    blockers = []

    if mid is None:
        return {
            "ok": False,
            "reason": "No live price to judge entry location against.",
            "blockers": [],
            "codes": ["NO_PRICE"],
            "location": None,
        }

    # ---- Into the level that would stop us -------------------
    level = nearest_level(analysis, direction)

    location = {
        "mid": mid,
        "atr": atr,
        "tolerance": tolerance,
        "level": None,
        "distance_atr": None,
    }

    if level and atr and atr > 0:
        distance = abs(level["price"] - mid)

        distance_atr = distance / atr
        location["level"] = level
        location["distance_atr"] = round(distance_atr, 2)

        # At or inside the tolerance counts as AT the level.
        #
        # ATR scaling is what makes this meaningful, and it runs the
        # way intuition first gets wrong. The same 0.4 of price is
        # refused on a market whose ATR is 5, because 0.08 ATR is
        # inside normal noise and price really is pressed against the
        # level. The same 0.4 is allowed on a market whose ATR is 0.5,
        # because 0.8 ATR is genuine room. Distance alone cannot tell
        # those apart; distance relative to the instrument's own
        # volatility can.
        if distance_atr <= tolerance:
            blockers.append({
                "code": (
                    "AT_RESISTANCE"
                    if direction == "BUY" else "AT_SUPPORT"
                ),
                "reason": (
                    f"{direction} would enter at {mid:.5f}, which is "
                    f"{distance_atr:.2f} ATR from {level['kind']} at "
                    f"{level['price']:.5f}. That is inside the "
                    f"{tolerance} ATR tolerance — the order is being "
                    f"placed against the level that would stop it."
                ),
            })

    # ---- Against the prevailing structure -------------------
    #
    # INTO_TREND is a HARD VETO again. It was downgraded to
    # monitoring-only earlier today on the grounds that it blocked
    # often - 41 of 146 archived passes - and that frequency alone was
    # being read as evidence it was wrong.
    #
    # That was the wrong inference, and the session proved it. With
    # the veto off, every single trade entered was a SELL into a
    # confirmed H1 uptrend: 3 of 3, flagged every time. Two of the
    # three were underwater. A gate that blocks frequently and blocks
    # correctly looks identical, in a log, to one that blocks
    # frequently and blocks wrongly; only the outcome of the trades it
    # lets through separates them, and it never got the chance.
    #
    # The flag stays. would_block_into_trend is still recorded on
    # every verdict so the claim above stays falsifiable - if trades
    # taken while this was off were profitable after costs, the veto
    # would be wrong and this comment would be the evidence.
    structure = analysis.get("structure") or {}

    trend = structure.get("trend")

    would_block_into_trend = (
        (trend == "UPTREND" and direction == "SELL")
        or (trend == "DOWNTREND" and direction == "BUY")
    )

    into_trend_note = None
    if would_block_into_trend:
        into_trend_note = (
            "SELL into a confirmed uptrend. That is fighting the "
            "structure rather than trading with it."
            if direction == "SELL"
            else "BUY into a confirmed downtrend. That is catching a "
                 "falling knife."
        )

        # INTO_TREND no longer blocks HERE.
        #
        # It used to be appended to `blockers` alongside AT_SUPPORT and
        # AT_RESISTANCE, which made "entry location refused it" mean
        # three different things. The decision layer (core/decision.py)
        # now runs it as its own gate, numbered 8, so a caller can tell
        # "price is on the wrong side of a level" apart from "this
        # trades against the trend" - which are different problems with
        # different fixes.
        #
        # The finding is still reported on every verdict so the split is
        # reversible and the claim above stays falsifiable.

    return {
        "ok": not blockers,
        # Recorded on every verdict, true or false, so a retrospective
        # can ask how the trades that went through this check fared.
        "would_block_into_trend": would_block_into_trend,
        "into_trend_note": into_trend_note,
        "structure_trend": trend,
        "reason": (
            "; ".join(b["reason"] for b in blockers)
            if blockers
            else (
                f"Entry at {mid:.5f} is clear of the level that would "
                f"stop this trade."
                if level
                else "No nearby level to trade into."
            )
        ),
        "blockers": blockers,
        "codes": [b["code"] for b in blockers],
        "location": location,
        "note": (
            "A filter on top of the score. This can only refuse more, "
            "and never opens a position itself."
        ),
    }


# ============================================================
# CONTEXT SUMMARY
# ============================================================

def describe(analysis):
    """
    The entry-context block for the analysis payload and dashboard.

    Support, resistance, structure, trend, the recent swings, and the
    multi-timeframe agreement — the things a person looks at before
    deciding whether a direction is worth taking. Present whether or
    not a trade is on, because the question "why is nothing firing on
    this instrument" is answered by this and nothing else.
    """
    setup_tf = config.TF_ROLES.get("setup", "M15")

    frame = (analysis.get("timeframes") or {}).get(setup_tf) or {}

    indicators = frame.get("indicators") or {}

    levels = analysis.get("key_levels") or {}

    structure = analysis.get("structure") or {}

    overall = analysis.get("overall") or {}

    swings = structure.get("swings") or {}

    return {
        "setup_timeframe": setup_tf,
        "support": (levels.get("support") or {}).get("price"),
        "resistance": (levels.get("resistance") or {}).get("price"),
        "trend": structure.get("trend"),
        "structure_description": structure.get("description"),
        "break_of_structure": (structure.get("bos") or {}).get(
            "description"
        ),
        "change_of_character": (structure.get("choch") or {}).get(
            "description"
        ),
        "recent_highs": [
            {"price": h.get("price"), "time": h.get("time")}
            for h in (swings.get("highs") or [])[-3:]
        ],
        "recent_lows": [
            {"price": l.get("price"), "time": l.get("time")}
            for l in (swings.get("lows") or [])[-3:]
        ],
        "multi_timeframe": {
            "bias": overall.get("bias"),
            "agreement": overall.get("agreement"),
            "conflicting": overall.get("conflicting"),
            "by_timeframe": {
                name: {
                    "bias": entry.get("bias"),
                    "score": entry.get("score"),
                }
                for name, entry in (
                    overall.get("timeframe_bias") or {}
                ).items()
            },
        },
        "indicators": {
            "rsi": (indicators.get("rsi") or {}).get("value"),
            "atr": (indicators.get("atr") or {}).get("value"),
            "macd": (indicators.get("macd") or {}).get("value"),
        },
        "candlestick_patterns": [
            p.get("name")
            for p in (frame.get("patterns") or [])
            if isinstance(p, dict)
        ][:8],
        "spread_pips": (analysis.get("quote") or {}).get(
            "spread_points"
        ),
    }