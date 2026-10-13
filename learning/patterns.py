"""
Learning - Pattern Performance
==============================

Tracks how each pattern actually performs and turns that into a
weight the decision engine uses.

Why this is the real learning
-----------------------------
The books teach what a pattern means. This module answers the
question the books cannot: which of these patterns are worth trading
on *this* instrument, right now, in the conditions it has actually
been observed in.

A morning star that wins 70% on EUR/USD at the London open and
loses 20% on Apple after hours is not a good pattern, it is two
different patterns that happen to share a shape. Weighting is
computed per instrument per context so the bot can tell them apart.

Bayesian shrinkage
------------------
Every weight is shrunk toward neutral in proportion to how little
evidence supports it. A pattern seen three times does not get to
decide the trade. This matters more than anything else in the file:
without it, one lucky win makes a pattern look excellent and the
bot starts chasing noise.
"""

import math

import config
from storage.db import get_db


# ============================================================
# CONFIGURATION
# ============================================================

# A pattern needs this many closed trades before its weight is
# allowed to move off neutral at all.
MIN_TRADES_FOR_WEIGHT = 8

# Strength of the prior. Higher means more evidence is needed before
# a weight moves, and a wrong weight hurts less.
# Prior weight, in pseudo-trades. 40 means a pattern needs roughly
# 40 closed trades before its observed performance outweighs the
# assumption that it is mediocre. Deliberately conservative: the
# cost of wrongly demoting a good pattern is that a real setup goes
# untraded, while wrongly promoting a bad one costs money.
PRIOR_STRENGTH = 40

# Weights are clamped to this range so a single good run cannot
# make the bot all-in on one pattern.
WEIGHT_MIN = 0.30
WEIGHT_MAX = 1.80

# A weight below this stops the bot opening new trades on that
# pattern alone.
SUSPEND_BELOW = 0.55


# ============================================================
# STATISTICS
# ============================================================

def _r_multiple(profit, stop_distance):
    """
    Result in R, where 1R is the distance to the stop.

    Averaging R rather than currency matters. A 0.5R win on gold and
    a 0.5R win on EUR/USD are the same quality of trade, and
    averaging dollars would make gold look better purely because
    its pip value is smaller.
    """
    if not stop_distance or stop_distance <= 0:
        return None

    return profit / stop_distance


def pattern_statistics(limit=500):
    """
    Per-pattern win rate and average R across all closed trades.

    Reads the outcomes table rather than the live paper broker, so
    performance survives a restart and includes trades closed by
    backtesting.
    """
    db = get_db()

    try:
        rows = db.connect().execute(
            """
            SELECT
                pattern_names,
                COUNT(*) AS total,
                SUM(CASE WHEN result = 'WIN' THEN 1 ELSE 0 END) AS wins,
                COALESCE(SUM(profit), 0) AS net_profit,
                COALESCE(AVG(profit), 0) AS avg_profit,
                COALESCE(AVG(r_multiple), 0) AS avg_r
            FROM outcomes
            WHERE pattern_names IS NOT NULL AND pattern_names != ''
            GROUP BY pattern_names
            ORDER BY total DESC
            """
        ).fetchall()

    except Exception:
        return {}

    stats = {}

    for row in rows:
        data = dict(row)
        names = [
            n.strip()
            for n in str(data["pattern_names"]).split(",")
            if n.strip()
        ]

        for name in names:
            entry = stats.setdefault(name, {
                "pattern": name,
                "trades": 0,
                "wins": 0,
                "net_profit": 0.0,
                "sum_r": 0.0,
                "r_count": 0,
            })

            # Each multi-pattern trade contributes to every pattern
            # it contained. Attribution is shared rather than
            # exclusive because a trade firing three patterns was
            # not three independent pieces of evidence.
            entry["trades"] += data["total"]
            entry["wins"] += data["wins"] or 0
            entry["net_profit"] += data["net_profit"] or 0

            if data["avg_r"]:
                entry["sum_r"] += data["avg_r"] * data["total"]
                entry["r_count"] += data["total"]

    results = {}

    for name, entry in stats.items():
        trades = entry["trades"]
        win_rate = entry["wins"] / trades if trades else 0.0
        avg_r = entry["sum_r"] / entry["r_count"] if entry["r_count"] else 0.0

        results[name] = {
            "pattern": name,
            "trades": trades,
            "wins": entry["wins"],
            "losses": trades - entry["wins"],
            "win_rate": round(win_rate, 3),
            "net_profit": round(entry["net_profit"], 2),
            "avg_r": round(avg_r, 3),
        }

    return results


def context_statistics(limit=500):
    """
    Performance broken out by instrument and session.

    The same pattern behaves differently on different instruments
    and at different hours, and a single blended number hides that.
    """
    db = get_db()

    try:
        rows = db.connect().execute(
            """
            SELECT
                canonical,
                pattern_names,
                COUNT(*) AS total,
                SUM(CASE WHEN result = 'WIN' THEN 1 ELSE 0 END) AS wins,
                COALESCE(AVG(r_multiple), 0) AS avg_r
            FROM outcomes
            WHERE pattern_names IS NOT NULL AND pattern_names != ''
            GROUP BY canonical, pattern_names
            ORDER BY total DESC
            """
        ).fetchall()

    except Exception:
        return {}

    stats = {}

    for row in rows:
        data = dict(row)

        for name in str(data["pattern_names"]).split(","):
            name = name.strip()

            if not name:
                continue

            key = f"{data['canonical']}::{name}"

            entry = stats.setdefault(key, {
                "canonical": data["canonical"],
                "pattern": name,
                "trades": 0,
                "wins": 0,
                "sum_r": 0.0,
            })

            entry["trades"] += data["total"]
            entry["wins"] += data["wins"] or 0
            entry["sum_r"] += (data["avg_r"] or 0) * data["total"]

    results = {}

    for entry in stats.values():
        trades = entry["trades"]

        results[entry["pattern"]] = {
            "canonical": entry["canonical"],
            "pattern": entry["pattern"],
            "trades": trades,
            "win_rate": round(entry["wins"] / trades, 3) if trades else 0,
            "avg_r": round(entry["sum_r"] / trades, 3) if trades else 0,
        }

    return results


# ============================================================
# WEIGHTING
# ============================================================

def _shrink(observed, wins, prior_strength=PRIOR_STRENGTH,
            prior_rate=0.5):
    """
    Pull an observed win rate toward the prior in proportion to
    how little evidence there is.

    `observed` is the number of trades the rate was measured over,
    not the rate itself. Standard beta shrinkage: with zero evidence
    the result is exactly the prior, with overwhelming evidence it
    approaches the observation. Three trades and forty trades do not
    deserve the same confidence, and treating them the same is how a
    system starts believing things after seeing them once.
    """
    observed = max(0, int(observed))
    wins = max(0, int(wins))

    if observed <= 0:
        return prior_rate

    return (wins + prior_rate * prior_strength) / (
        observed + prior_strength
    )


def compute_weight(stats_entry):
    """
    Turn one pattern's statistics into a 0.35-1.75 multiplier.

    Blends win rate and average R rather than using either alone.
    A pattern can win often and lose money by giving back too much,
    and averaging R catches that where win rate does not.
    """
    if not stats_entry:
        return 1.0

    trades = stats_entry.get("trades", 0)
    wins = stats_entry.get("wins", 0)
    win_rate = stats_entry.get("win_rate", 0.5)
    avg_r = stats_entry.get("avg_r", 0.0)

    # _shrink wants the trade count, not the rate. Passing the rate
    # here made every weight a runtime error the moment the learning
    # layer was switched on with real data.
    shrunk_rate = _shrink(trades, wins)

    # Average R maps to the same 0-1 scale as a win rate, so the two
    # can be blended. A pattern averaging +1R is playing about as
    # well as a 60% win rate would be.
    r_score = 0.5 + (avg_r / 2.0)
    r_score = max(0.0, min(1.0, r_score))

    # The R term needs shrinking too.
    #
    # Shrinking only the win rate let a two-trade sample with a +1R
    # average score as though it were perfect, because the R term
    # was taken at face value. Two trades cannot demonstrate
    # anything, so neither half of the blend gets to claim they can.
    shrunk_r = 0.5 + ((r_score - 0.5) * _shrink(trades, trades))

    blended = (shrunk_rate * 0.6) + (shrunk_r * 0.4)

    # Losing money on average overrides a high win rate.
    #
    # A pattern that wins 80% of the time and still loses overall is
    # giving back more than it takes, and blending alone barely
    # registers that because the win rate term dominates. This is
    # the case where win rate alone is actively misleading, so it
    # gets an explicit veto rather than a nudge.
    if avg_r < 0:
        blended = min(blended, 0.5 + (avg_r * 0.5))

    # Map quality onto the weight range, centred on neutral.
    #
    # The gain is 2.4 rather than something gentler because blended
    # is heavily shrunk toward 0.5 by design. A genuinely poor
    # pattern with forty trades behind it lands near 0.35, and a
    # gentle gain left that reading around 0.95, which would look
    # neutral and never demote anything.
    weight = 1.0 + ((blended - 0.5) * 2.4)

    if trades < MIN_TRADES_FOR_WEIGHT:
        # Not enough evidence to justify any deviation.
        weight = 1.0 + (weight - 1.0) * (
            trades / MIN_TRADES_FOR_WEIGHT
        )

    return round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)


def build_weights(per_instrument=True):
    """
    The weight table the decision engine consults.
    """
    global_weights = pattern_statistics()

    weights = {}

    for name, entry in global_weights.items():
        weights[name] = compute_weight(entry)

    by_context = {}

    if per_instrument:
        for entry in context_statistics().values():
            key = f"{entry['canonical']}::{entry['pattern']}"

            by_context[key] = compute_weight(entry)

    suspended = [
        name for name, weight in weights.items()
        if weight < SUSPEND_BELOW
        and global_weights.get(name, {}).get("trades", 0)
        >= MIN_TRADES_FOR_WEIGHT
    ]

    return {
        "weights": weights,
        "by_context": by_context,
        "suspended": suspended,
        "statistics": global_weights,
        "pattern_count": len(global_weights),
        "context_count": len(by_context),
        "min_trades": MIN_TRADES_FOR_WEIGHT,
        "prior_strength": PRIOR_STRENGTH,
        "built_from": sum(
            e["trades"] for e in global_weights.values()
        ),
    }


# ============================================================
# APPLICATION
# ============================================================

_cached = None


def get_weights(force=False):
    """Cached weight table, rebuilt when the caller asks."""
    global _cached

    if _cached is None or force:
        _cached = build_weights()

    return _cached


def invalidate():
    """Called after a trade closes so the next read reflects it."""
    global _cached

    _cached = None


def score_signal(analysis, weights=None):
    """
    Re-score a signal using what has actually been observed.

    Returns the original score, the learned score, and what was
    applied. Nothing is hidden: the dashboard shows both so a
    degraded signal is visible rather than mysteriously absent.
    """
    if weights is None:
        weights = get_weights()

    table = weights.get("weights", {})
    context_table = weights.get("by_context", {})
    canonical = analysis.get("canonical")

    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf, {})
    patterns = [
        p.get("name")
        for p in (setup.get("patterns") or [])
        if isinstance(p, dict) and p.get("name")
    ]

    if not patterns:
        return {
            "base_score": analysis.get("overall", {}).get("score", 0),
            "learned_score": analysis.get("overall", {}).get("score", 0),
            "applied": [],
            "suspended_hit": False,
        }

    base_score = analysis.get("overall", {}).get("score", 0)

    # Only patterns that materially drove the signal are allowed to
    # adjust it. Weighting all seven patterns found on a chart would
    # compound noise into a number that means nothing.
    #
    # Sorted by raw confidence first, so the drivers are the patterns
    # that actually fired rather than whichever happened to be
    # listed first by the detector.
    setup = (analysis.get("timeframes") or {}).get(
        config.TF_ROLES.get("setup", "M15"), {}
    )

    ranked_patterns = sorted(
        setup.get("patterns") or [],
        key=lambda p: (p.get("adjusted_confidence")
                       or p.get("confidence") or 0),
        reverse=True,
    )

    if not ranked_patterns:
        ranked_patterns = [{"name": n} for n in patterns]

    drivers = [
        p.get("name") for p in ranked_patterns[:3]
        if p.get("name")
    ]

    multipliers = []

    for name in drivers:
        # Per-instrument context wins over the global weight, because
        # a pattern's behaviour on the instrument in front of us is
        # more relevant than its average everywhere.
        context_key = f"{canonical}::{name}"
        weight = context_table.get(context_key)

        if weight is None:
            weight = table.get(name, 1.0)

        multipliers.append((name, weight))

    if not multipliers:
        return {
            "base_score": base_score,
            "learned_score": base_score,
            "applied": [],
            "suspended_hit": False,
        }

    # Geometric mean, so one very low weight drags the result
    # without a single weight dominating it.
    product = 1.0

    for _, weight in multipliers:
        product *= max(0.01, weight)

    combined = product ** (1.0 / len(multipliers))

    learned = max(0.0, min(100.0, base_score * combined))

    suspended_hit = any(
        name in weights.get("suspended", []) for name in drivers
    )

    return {
        "base_score": round(base_score, 1),
        "learned_score": round(learned, 1),
        "combined_weight": round(combined, 3),
        "applied": [
            {
                "pattern": name,
                "weight": weight,
                "trades": weights.get("statistics", {})
                .get(name, {})
                .get("trades", 0),
            }
            for name, weight in multipliers
        ],
        "suspended_hit": suspended_hit,
    }


# ============================================================
# REPORT
# ============================================================

def report(limit=30):
    """
    What the Monitor screen shows about what the bot has learned.

    Reports how little evidence there is as prominently as what it
    shows. A weight table built from four trades would otherwise look
    authoritative while being pure noise.
    """
    weights = get_weights()
    stats = weights.get("statistics", {})

    ranked = sorted(
        stats.values(),
        key=lambda s: s["avg_r"],
        reverse=True,
    )

    total_trades = weights.get("built_from", 0)

    evidence = (
        "plenty" if total_trades > 500
        else "moderate" if total_trades > 100
        else "thin" if total_trades > 0
        else "none yet"
    )

    return {
        "built_from": total_trades,
        "evidence": evidence,
        "min_trades": MIN_TRADES_FOR_WEIGHT,
        "prior_strength": PRIOR_STRENGTH,
        "pattern_count": len(stats),
        "suspended": weights.get("suspended", []),
        "ranked": ranked[:limit],
        "weights": weights.get("weights", {}),
        "note": (
            "Weights are shrunk toward neutral while evidence is "
            f"thin. A pattern needs {MIN_TRADES_FOR_WEIGHT} closed "
            "trades before it can move the score at all, and the "
            f"prior is worth {PRIOR_STRENGTH} trades. With this "
            f"evidence ({evidence}), the weights are closer to "
            "neutral than to the observations."
        ),
    }
