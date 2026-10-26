"""
NEWS_RISK - the would-block verdict. NOT wired into the decision path.

STAGE A LIMIT
-------------

This function exists so Stage B can shadow it and Stage C can decide
whether to wire it in. Nothing imports it from `core/decision.py`,
`core/session.py` or `core/quality_checklist.py`, and a test parses this
file to prove the published-text field is never read here.

WHAT WOULD BE ALLOWED TO BLOCK
------------------------------

Only CONFIRMED scheduled events. An official RSS item is a publication,
not a calendar entry, so it can never raise a refusal no matter how
alarming its title. That is the line that keeps free text from steering a
trade.

FAIL-SAFE
---------

A missing, empty, stale-looking or failed snapshot is NEVER a refusal.
The verdict is `pass=True`, `code=NEWS_FEED_DOWN`, and the reason says
trading continues. The instruction is explicit: a feed outage must not
stop the bot.

The field set used here is only: event_at, confirmed, currency, impact,
name, category, source, time_confidence. No text field is consulted.
"""
from datetime import datetime, timezone

from .model import IMPACT_RANK, parse_iso

NEWS_RISK = "NEWS_RISK"
NEWS_FEED_DOWN = "NEWS_FEED_DOWN"
NEWS_CLEAR = "NEWS_CLEAR"
NEWS_NOT_FETCHED = "NEWS_NOT_FETCHED"

BLACKOUT_MINUTES = 30
COOLDOWN_MINUTES = 15


def risk_state(snapshot, when=None, currencies=("USD",),
               blackout_minutes=BLACKOUT_MINUTES,
               cooldown_minutes=COOLDOWN_MINUTES,
               minimum_impact="high"):
    """
    Would the news layer refuse an entry right now?

    Returns the same shape as every other gate - pass, reason, and the
    facts behind it - plus `blocked` and a machine `code`. It does not
    raise: a malformed record is skipped, never allowed to become a
    refusal.
    """
    now = _now(when)
    wanted = {str(c).upper() for c in (currencies or ())}
    floor = IMPACT_RANK.get(str(minimum_impact).lower(), 3)

    result = {
        "pass": True,
        "blocked": False,
        "active": False,
        "code": NEWS_CLEAR,
        "reason": "No confirmed high-impact event inside the window.",
        "event": None,
        "minutes_to": None,
        "minutes_since": None,
        "next": None,
        "blackout_minutes": int(blackout_minutes),
        "cooldown_minutes": int(cooldown_minutes),
        "minimum_impact": str(minimum_impact).lower(),
        "currencies": sorted(wanted),
        "source": "news snapshot",
    }

    if not isinstance(snapshot, dict):
        return _down(result, NEWS_NOT_FETCHED,
                     "No news snapshot is available yet. Trading continues.")

    status = snapshot.get("status")

    if status == "NEWS_NOT_FETCHED":
        return _down(result, NEWS_NOT_FETCHED,
                     "The news layer has not fetched yet. Trading continues.")

    if status != "OK":
        return _down(result, NEWS_FEED_DOWN,
                     "The news feed is down. Trading continues; this is a "
                     "status, not a refusal.")

    candidates = []

    for event in snapshot.get("events") or []:
        if not isinstance(event, dict):
            continue
        if not event.get("confirmed"):
            continue
        if str(event.get("currency") or "").upper() not in wanted:
            continue
        if IMPACT_RANK.get(str(event.get("impact") or "").lower(), 0) < floor:
            continue

        try:
            stamp = parse_iso(event.get("event_at")).timestamp()
        except Exception:                                          # noqa: BLE001
            continue

        candidates.append((stamp, event))

    candidates.sort(key=lambda pair: pair[0])

    for stamp, event in candidates:
        delta = (stamp - now) / 60.0

        if 0 <= delta <= blackout_minutes:
            return _blocked(
                result, event, delta=delta, minutes_to=round(delta, 1),
                minutes_since=None,
                reason="%s lands in %.0f minutes. Standing aside is the "
                       "news rule; it can only hold an entry back."
                       % (event.get("name") or "A scheduled release", delta),
            )

        if -cooldown_minutes <= delta < 0:
            return _blocked(
                result, event, delta=delta, minutes_to=None,
                minutes_since=round(-delta, 1),
                reason="%s released %.0f minutes ago and the market is "
                       "still repricing."
                       % (event.get("name") or "A scheduled release", -delta),
            )

    following = next(((stamp, event) for stamp, event in candidates
                      if stamp > now), None)

    if following:
        minutes = (following[0] - now) / 60.0
        result["next"] = _public(following[1], minutes_away=round(minutes, 1))
        result["reason"] = "No confirmed high-impact event inside the window. " \
                           "Next: %s in %.1f hours." % (
                               following[1].get("name") or "a release",
                               minutes / 60.0,
                           )

    return result


def _blocked(result, event, delta, minutes_to, minutes_since, reason):
    outcome = dict(result)
    outcome.update({
        "pass": False,
        "blocked": True,
        "active": True,
        "code": NEWS_RISK,
        "reason": reason,
        "event": _public(event, minutes_to=minutes_to,
                         minutes_since=minutes_since),
        "minutes_to": minutes_to,
        "minutes_since": minutes_since,
    })
    return outcome


def _down(result, code, reason):
    outcome = dict(result)
    outcome.update({
        "pass": True,
        "blocked": False,
        "active": False,
        "code": code,
        "reason": reason,
        "event": None,
    })
    return outcome


def _public(event, minutes_to=None, minutes_since=None, minutes_away=None):
    """Only the fields a reader needs. No text field is copied."""
    return {
        "name": event.get("name") or "",
        "category": event.get("category") or "",
        "impact": event.get("impact") or "",
        "currency": event.get("currency") or "",
        "source": event.get("source") or "",
        "event_at": event.get("event_at") or "",
        "time_confidence": event.get("time_confidence") or "",
        "minutes_to": minutes_to,
        "minutes_since": minutes_since,
        "minutes_away": minutes_away,
    }


def _now(when):
    if when is None:
        return datetime.now(timezone.utc).timestamp()

    if isinstance(when, datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.timestamp()

    return float(when)
