"""
Core - Opportunity Ranking
==========================

Which of the qualifying setups should be taken, and in what order.

Why this exists
---------------

The scanner used to open a position the moment an instrument's plan
said SIGNAL, while iterating the instrument list. Order was therefore
alphabetical, not meritocratic: GBPUSD was opened before XAUUSD
regardless of which was the better setup, and the six-position limit
was filled by whatever came first in the list.

That quietly decides the account's risk from config.py's dictionary
order. An instrument with a marginal setup that happens to sit early
in the list takes a slot that a strong one later in the list never
gets to use. The limit does not become a statement about quality at
all — it becomes a statement about alphabetical position.

Ranking changes what the limit means
------------------------------------

Once setups are ranked, filling the best N is the limit doing the job
it was written for. Nothing is promoted and nothing new passes: a
setup that was refused still cannot be traded, and one that scored 19
still cannot be traded. Only the order changes.

Ranked, not filtered
--------------------

Rank is a sort key, not a threshold. Nothing is dropped for ranking
low; it is traded later, or not at all if the positions run out.
That distinction matters, because a "take only the top three" rule
would silently discard setups that the user explicitly asked to be
eligible.

What the ranking is made of
---------------------------

The score is the primary key, because it is the number the threshold
is expressed in and the one the user reasons about. Everything else
only breaks ties, because a tie in score is a tie in evidence and
there is no honest way to say one is better.

  spread cost    a setup whose spread eats a large share of its
                 intended reward is worse than an identical score on
                 a cheaper instrument.
  timeframe band ALIGNED before PARTIAL. A penalised setup already
                 has a lower score, so this only matters when the
                 penalty rounded them level.
  risk already   a setup on an instrument already held is more of
  committed      the same bet, not a new one.
"""

import config


# ============================================================
# SPREAD COST
# ============================================================

def spread_cost(signal, analysis):
    """
    Spread as a fraction of the reward the trade is aiming for.

    A 3-pip spread on a 40-pip target is 7.5% of the prize. The same
    3 pips on a 6-pip target is half of it. Expressed as a
    proportion rather than in pips, which is comparable across
    instruments whose pip sizes differ by two orders of magnitude.
    """
    if not signal or not signal.get("plan"):
        return None

    plan = signal["plan"]

    target_pips = plan.get("take_profit_pips")

    if not target_pips:
        return None

    quote = (analysis or {}).get("quote") or {}

    spread = quote.get("spread_points")

    if spread is None:
        return None

    try:
        return abs(float(spread)) / float(target_pips)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


# ============================================================
# RANK
# ============================================================

def _candidate(canonical, analysis, signal):
    """
    Everything the sort needs, in one comparable record.
    """
    plan = signal.get("plan") or {}

    grade = signal.get("timeframe_grade") or {}

    cost = spread_cost(signal, analysis)

    return {
        "canonical": canonical,
        "label": (analysis or {}).get("label") or canonical,
        "group": (analysis or {}).get("group"),
        "direction": signal.get("direction"),
        "score": signal.get("score") or 0,
        "timeframe_band": grade.get("band"),
        "timeframe_reason": grade.get("reason"),
        "reward_risk": signal.get("risk_reward"),
        "lots": signal.get("lots"),
        "entry": signal.get("entry"),
        "stop_loss": signal.get("stop_loss"),
        "take_profit": signal.get("take_profit"),
        "spread_cost": round(cost, 4) if cost is not None else None,
        "analysis": analysis,
        "signal": signal,
    }


def rank(candidates, already_held=None):
    """
    Order the qualifying setups, best first.

    `already_held` is the set of instruments already in the account,
    used only to prefer an unheld setup over a duplicate one at
    identical score. It never removes anything: an already-held
    instrument stays eligible, because a second position in the same
    instrument is a decision the exposure cap makes, not this one.
    """
    held = set(already_held or [])

    prepared = [_candidate(c["canonical"], c.get("analysis"), c["signal"])
                for c in candidates]

    def key(entry):
        # Lower is better. Negated so ascending sort puts the highest
        # score first.
        score = -float(entry["score"] or 0)

        # A cheaper spread is better. None means unknown, which is
        # neither good nor bad, so it sorts in the middle rather than
        # being treated as free.
        cost = entry["spread_cost"]

        if cost is None:
            spread_key = 1.0
        else:
            spread_key = min(cost, 10.0)

        band_key = {
            "ALIGNED": 0,
            "PARTIAL": 1,
            None: 2,
        }.get(entry["timeframe_band"], 2)

        held_key = 1 if entry["canonical"] in held else 0

        # Name last, purely so the order is stable and explainable
        # rather than dependent on dictionary insertion order.
        return (
            score,
            spread_key,
            band_key,
            held_key,
            entry["canonical"],
        )

    ordered = sorted(prepared, key=key)

    for position, entry in enumerate(ordered, start=1):
        entry["rank"] = position

    return ordered


def explain(ordered):
    """
    The ranking as text, for the decisions record and the dashboard.
    """
    rows = []

    for entry in ordered:
        rows.append({
            "rank": entry["rank"],
            "canonical": entry["canonical"],
            "label": entry["label"],
            "direction": entry["direction"],
            "score": entry["score"],
            "timeframe_band": entry["timeframe_band"],
            "spread_cost": entry["spread_cost"],
            "reward_risk": entry["reward_risk"],
            "lots": entry["lots"],
        })

    return rows


def note():
    return {
        "method": (
            "Score, then spread cost, then timeframe band, then "
            "already-held. Ranking reorders only; it never promotes "
            "or discards a setup."
        ),
        "why": (
            "The scanner used to open positions in instrument order, "
            "so the position limit was filled by alphabetical "
            "position rather than by merit."
        ),
        "never": (
            "No setup refused by a risk, structure, entry-location or "
            "spread gate can be ranked into eligibility."
        ),
    }