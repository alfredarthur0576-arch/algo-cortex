"""
ALgO-CORTEX - Session and Time Filters
======================================

Time and spread filters that stop the bot entering during periods
when fills are reliably bad.

Markets are not interchangeable, and this is where that shows up.
A US stock returns roughly 126 intraday bars where EUR/USD returns
464, because equities are closed most of the day. A filter built
around one market's clock silently permits trades through another
market's overnight gap, which is the single easiest way to take a
loss you did not intend to take.
"""

import time
from datetime import datetime, timezone

import config

from data import calendar
from core import session_gate


# ============================================================
# SESSION STATE
# ============================================================

def now_utc():
    return datetime.now(timezone.utc)


# Times a caller handed this module in a form it had to guess at.
#
# Collected rather than printed: this module is called inside loops that
# run per bar per instrument, so a print per call would flood the log.
# The count is what matters - a non-zero value means some caller is
# passing an instant in a shape nobody documented.
_session_coercion_notes = []


def coercion_warnings():
    """What, if anything, had to be coerced. Empty in normal use."""
    return list(_session_coercion_notes)


def clear_coercion_warnings():
    _session_coercion_notes.clear()


def session_for(canonical):
    """
    The trading session for an instrument.

    Keyed by canonical ID rather than inferred from the price, since
    a stock and an index look similar but trade different hours.
    """
    spec = config.INSTRUMENTS.get(canonical, {})

    return config.session_for(spec.get("group", "forex"))


def _as_datetime(when):
    """
    Accept an instant in whatever form a caller had to hand.

    `when` arrives from several places - a datetime in production, a
    datetime built from a bar's timestamp in the backtest - and a bare
    unix int has reached this function from a caller that assumed
    otherwise. That raised AttributeError on `when.weekday()` inside
    the decision path, which is the worst place for a type error: it
    fires only once the market is genuinely directional, so a session
    can look healthy for hours and then crash on the first real signal.
    """
    if when is None:
        return now_utc(), None

    if isinstance(when, datetime):
        if when.tzinfo is None:
            return when.replace(tzinfo=timezone.utc), None
        return when, None

    if isinstance(when, (int, float)):
        # Guard against a bool sneaking in as an int, and against a
        # nonsense magnitude, which fromtimestamp would reject with
        # something less obvious than a type error.
        if isinstance(when, bool) or not (0 < when < 4e9):
            return (
                now_utc(),
                "ignored implausible timestamp %r" % (when,),
            )
        return (
            datetime.fromtimestamp(when, timezone.utc),
            "coerced a unix timestamp to a datetime",
        )

    if isinstance(when, str):
        try:
            parsed = datetime.fromisoformat(when)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed, "coerced an ISO string to a datetime"
        except Exception:
            pass

    return (
        now_utc(),
        "could not read %r as an instant; using the current time"
        % type(when).__name__,
    )


def is_market_open(canonical, when=None):
    """
    Is this market trading right now?

    Weekend and holiday closures are approximated by weekday only.
    A real holiday calendar needs a maintained list, and pretending
    to know one would be worse than saying it is approximate.
    """
    when, coercion_note = _as_datetime(when)

    session = session_for(canonical)

    if coercion_note:
        # Said plainly rather than swallowed: a session check that
        # silently answered about a different instant than the caller
        # asked about is how a backtest ends up measuring only the
        # hours that happened to be open on the day it ran.
        _session_coercion_notes.append(coercion_note)

    # A session that opens on one day and closes on another wraps past
    # midnight, which the weekday set plus an hour range cannot express.
    # Sunday 22:00 to Friday 21:00 is such a session, and gold is one.
    weekly_open = session.get("weekly_open")
    weekly_close = session.get("weekly_close")

    if weekly_open and weekly_close:
        verdict = _weekly_window(when, session, weekly_open, weekly_close)
        if verdict is not None:
            return verdict

    if when.weekday() not in session["open_days"]:
        return False, f"Weekend. {session['label']} is closed."

    hour = when.hour + (when.minute / 60.0)

    if not (session["open_hour"] <= hour < session["close_hour"]):
        return False, (
            f"Closed. {session['label']} trades "
            f"{_hhmm(session['open_hour'])}-{_hhmm(session['close_hour'])} UTC."
        )

    return True, f"Open. {session['label']}."


def _weekly_window(when, session, weekly_open, weekly_close):
    """
    A trading week that spans midnight.

    Positions are minutes from Monday 00:00, so a window is a simple
    range test that handles the wrap by splitting it in two.

    Returns None when the session defines neither bound, so the caller
    falls through to the older weekday-and-hours path. Every other
    instrument group is therefore untouched by this.
    """
    hour = when.hour + (when.minute / 60.0)

    # The daily settlement pause, checked before the window so that a
    # moment inside it is refused even mid-week.
    pause = session.get("daily_break")
    if pause:
        start, end = float(pause[0]), float(pause[1])
        if start <= hour < end:
            return False, (
                f"Daily rollover pause. {session['label']} is between "
                f"{_hhmm(start)} and {_hhmm(end)} UTC."
            )

    now_min = when.weekday() * 1440 + hour * 60
    open_min = weekly_open["weekday"] * 1440 + float(
        weekly_open["hour"]
    ) * 60
    close_min = weekly_close["weekday"] * 1440 + float(
        weekly_close["hour"]
    ) * 60

    if open_min <= close_min:
        inside = open_min <= now_min < close_min
    else:
        # Wraps the weekend: open onward, plus the run up to the close.
        inside = now_min >= open_min or now_min < close_min

    if not inside:
        return False, (
            f"Closed. {session['label']} is "
            f"{weekly_open.get('label') or 'weekly window'}."
        )

    return True, f"Open. {session['label']}."


def _hhmm(value):
    """
    Format an hour as HH:MM.

    Session boundaries are stored as floats because a US cash session
    starts at 09:30, not 09:00. Formatting those with an integer
    format specifier raises, so this handles both whole and half
    hours.
    """
    hours = int(value)
    minutes = int(round((value - hours) * 60))

    return f"{hours:02d}:{minutes:02d}"


def minutes_to_close(canonical, when=None):
    """
    Minutes until this market closes, or None when it is shut.

    `when` goes through the same coercion as is_market_open(). It was
    left raw here, and that was a second instance of the bug already
    fixed in is_market_open: run_all_filters() forwards `when` to both,
    so hardening only one still raised AttributeError on a bare int -
    the same crash, now from a line that looked already-fixed.

    It also has to respect the weekly window and the daily break, or
    it would answer "12 hours to close" on a Friday night when the
    market does not reopen until Sunday. The rollover pause returns
    None as well, since nothing closes at the end of a pause.
    """
    when, coercion_note = _as_datetime(when)

    session = session_for(canonical)

    if coercion_note:
        _session_coercion_notes.append(coercion_note)

    weekly_open = session.get("weekly_open")
    weekly_close = session.get("weekly_close")

    if weekly_open and weekly_close:
        hour = when.hour + (when.minute / 60.0)

        pause = session.get("daily_break")
        if pause and float(pause[0]) <= hour < float(pause[1]):
            return None

        now_min = when.weekday() * 1440 + hour * 60
        open_min = weekly_open["weekday"] * 1440 + float(
            weekly_open["hour"]
        ) * 60
        close_min = weekly_close["weekday"] * 1440 + float(
            weekly_close["hour"]
        ) * 60

        inside = (
            open_min <= now_min < close_min
            if open_min <= close_min
            else (now_min >= open_min or now_min < close_min)
        )

        if not inside:
            return None

        # Minutes until the weekly close, wrapping forward if needed.
        remaining = (close_min - now_min) % (7 * 1440)
        return remaining if remaining > 0 else None

    if when.weekday() not in session["open_days"]:
        return None

    hour = when.hour + (when.minute / 60.0)

    remaining = (session["close_hour"] - hour) * 60

    return remaining if remaining > 0 else None


# ============================================================
# OVERNIGHT GAPS
# ============================================================

def gap_risk(canonical):
    """
    How exposed is this instrument to a gap?

    Every market here can gap, but not equally. Crypto trades
    continuously so it cannot gap at all, while a stock can move
    several percent between one close and the next open, which
    means a stop-loss set at the previous close does not protect
    anything.
    """
    spec = config.INSTRUMENTS.get(canonical, {})

    group = spec.get("group", "forex")

    return {
        "group": group,
        "gaps": group != "crypto",
        "risk": {
            "crypto": "none, trades continuously",
            "stock": "high, exchanges are closed overnight",
            "index": "moderate, futures trade most hours",
            "metals": "moderate, daily rollover pause",
            "forex": "moderate, weekend and news driven",
        }.get(group, "unknown"),
        "note": (
            "A stop-loss cannot protect against a gap. It becomes a "
            "market order at whatever price the market reopened at."
        ) if group != "crypto" else (
            "Crypto has no session gaps."
        ),
    }


# ============================================================
# SPREAD
# ============================================================

def max_spread_for(group):
    """
    Per-asset spread ceiling in pips.

    Reads the runtime tuning table when it is loaded, so the Settings
    control takes effect without a restart. Falls back to config when
    tuning is unavailable, because a missing settings module must not
    remove the spread filter entirely.
    """
    try:
        from core import tuning

        return tuning.value_for(group)

    except Exception:
        table = config.MAX_SPREAD_PIPS

        return table.get(group, table.get("forex", 2.5))


def points_to_pips(canonical, points, point=None):
    """
    Convert a broker spread from points to pips.

    MT5 reports spread in points. config.MAX_SPREAD_PIPS is in pips.
    These are not the same unit, and treating them as one is a bug
    that hides itself: point is 1e-05 on EURUSD, so 8 points is
    0.8 pips, and a limit of 2.5 pips should admit it. Compared
    naively, 8 points read against a 2.5 limit also passes, so the
    error is invisible on FX.

    Gold is where it shows. XAUUSDz quotes a genuine 40-point
    spread - 0.040 at a 0.001 point, which is 0.4 pips on a 0.10
    pip - comfortably inside the 6.0 pip metals limit. Read as
    points it is 40, and gold is blocked by a limit that is ten
    times too tight.

    The ratio is taken from the broker's point where available and
    from config otherwise, so it follows the instrument rather than
    assuming one convention for everything.
    """
    if not points:
        return None

    spec = config.INSTRUMENTS.get(canonical, {})

    if not point or point <= 0:
        point = float(spec.get("point") or 0) or 1e-05

    pip = float(spec.get("pip") or 0)

    if pip <= 0:
        return float(points)

    return (float(points) * point) / pip


def check_spread(canonical, spread_points, trustworthy=None, fault=None,
                 point=None):
    """
    Is the current spread tradable?

    Returns (ok, reason, actual_in_pips, limit).

    The trustworthy argument is the broker's verdict on its own
    quote. When the broker cannot report a spread, or reports one
    that contradicts the book, there is no number to compare against
    MAX_SPREAD_PIPS. Previously that case returned True on the
    reasoning that an unknown spread is better than no trade at all.

    That reasoning is wrong in a specific and expensive way. An
    unknown spread is not a cheap trade, it is a trade of unknown
    cost, and the filter has no way to distinguish the two. On
    Exness-MT5Trial10 that meant all ten FX pairs and XAGUSD were
    approved at zero spread every single time - not because the
    spread was small, but because no spread was ever measured.

    So when REQUIRE_TRUSTWORTHY_SPREAD is on, an unmeasurable spread
    is a refusal with a stated reason. No substitute is invented.
    """
    spec = config.INSTRUMENTS.get(canonical, {})
    group = spec.get("group", "forex")
    limit = max_spread_for(group)

    # ---- Can the spread be believed at all? --------------------
    if config.REQUIRE_TRUSTWORTHY_SPREAD:
        if trustworthy is False:
            detail = f" {fault}" if fault else ""

            return (
                False,
                f"Spread could not be measured on {canonical}: the "
                f"broker's quote cannot be trusted.{detail}",
                None,
                limit,
            )

        if not spread_points or spread_points <= 0:
            return (
                False,
                f"Spread is zero or absent on {canonical}. A live book "
                f"always has one, so the cost of entering and leaving "
                f"cannot be known and is not being guessed.",
                None,
                limit,
            )

    pips = points_to_pips(canonical, spread_points, point)

    if pips is None:
        return True, "Spread unknown; allowed.", None, limit

    if pips > limit:
        return (
            False,
            f"Spread {pips:.2f} pips exceeds the {limit} pip "
            f"limit for {group}.",
            pips,
            limit,
        )

    return True, "Spread acceptable.", pips, limit


# ============================================================
# COOLDOWN
# ============================================================

_cooldowns = {}


def register_close(canonical, minutes=None):
    """Start a cooldown after a trade closes."""
    if minutes is None:
        minutes = config.COOLDOWN_MINUTES_AFTER_CLOSE

    _cooldowns[canonical] = time.time() + (minutes * 60)


def check_cooldown(canonical):
    """Returns (ok, reason, minutes_remaining)."""
    until = _cooldowns.get(canonical)

    if until is None:
        return True, "No cooldown.", 0

    remaining = until - time.time()

    if remaining <= 0:
        _cooldowns.pop(canonical, None)
        return True, "Cooldown elapsed.", 0

    minutes = int(remaining // 60) + 1

    return (
        False,
        f"Cooldown active, {minutes} minute(s) remaining.",
        minutes,
    )


def clear_cooldowns():
    _cooldowns.clear()


# ============================================================
# COMBINED
# ============================================================

def run_all_filters(canonical, spread_points=None, when=None,
                    spread_trustworthy=None, spread_fault=None,
                    point=None):
    """
    Every filter for one instrument.

    Returns a verdict plus each filter's own result, so the
    dashboard can name the specific blocker rather than showing
    an opaque WAIT.
    """
    checks = []

    # 1. Market open.
    open_ok, open_reason = is_market_open(canonical, when)
    checks.append({
        "name": "Market open",
        "pass": open_ok,
        "reason": open_reason,
        "value": None,
        "limit": None,
    })

    # 2. Time to close. Entering into a closing bell means filling
    #    through a thinning book and waking up to a gap.
    remaining = minutes_to_close(canonical, when)
    needed = config.MIN_MINUTES_TO_SESSION_CLOSE

    close_ok = remaining is None or remaining >= needed

    checks.append({
        "name": "Time to session close",
        "pass": close_ok,
        "reason": (
            f"{int(remaining)} minute(s) to close."
            if remaining is not None
            else "Market closed."
        ) if close_ok or remaining is None else (
            f"Only {int(remaining)} minute(s) to close. "
            f"Needs at least {needed}."
        ),
        "value": int(remaining) if remaining is not None else None,
        "limit": needed,
    })

    # 3. Spread.
    spread_ok, spread_reason, points, limit = check_spread(
        canonical, spread_points, spread_trustworthy, spread_fault, point
    )
    checks.append({
        "name": "Spread",
        "pass": spread_ok,
        "reason": spread_reason,
        "value": points,
        "limit": limit,
    })

    # 4. Cooldown.
    cooldown_ok, cooldown_reason, minutes = check_cooldown(canonical)
    checks.append({
        "name": "Cooldown",
        "pass": cooldown_ok,
        "reason": cooldown_reason,
        "value": minutes,
        "limit": config.COOLDOWN_MINUTES_AFTER_CLOSE,
    })

    # 5. Economic calendar.
    #
    # Gold is a macro instrument and this is the only filter that
    # knows it. Everything above asks whether the market is open,
    # tight enough and quiet enough; nothing asked whether a CPI print
    # was about to land. A setup forming twenty minutes before a
    # release is not a setup.
    calendar_result = calendar.check(when=when)

    checks.append({
        "name": "Economic calendar",
        "pass": calendar_result["pass"],
        "reason": calendar_result["reason"],
        "value": (calendar_result.get("next") or {}).get("name"),
        "limit": calendar_result.get("blackout_minutes"),
    })

    # 6. Trading session.
    #
    # Gold's market hours are Sun 22:00 - Fri 21:00 UTC, which is
    # almost the whole week. That says when the market is OPEN. This
    # asks the different question - when is it worth trading - and
    # answers London 08:00-17:00 and New York 13:00-22:00 UTC.
    session_gate_result = session_gate.check(when=when)

    # ---- EXPLORER: the session-HOURS question is not a safety check ---
    #
    # This sub-check is the SECOND place the London/New York
    # restriction appeared. SESSION_TIME (gate 12) is the first, and it
    # was relaxed - but it also lived HERE, inside SESSION_FILTER, and
    # kept blocking. Relaxing only the gate left the restriction fully
    # in force.
    #
    # Only the HOURS question is relaxed. Market open, time to close,
    # spread, cooldown and the economic calendar are safety checks and
    # all still block: the market being shut, or the spread unknown, is
    # a reason not to trade at any hour.
    #
    # The check still RUNS and is still appended, marked, so a reader
    # can see the explorer took a trade the standard profile would have
    # refused. It is recorded, not ignored.
    try:
        import explorer as _explorer

        if _explorer.active() and _explorer.relaxed("SESSION_TIME"):
            _hours = dict(session_gate_result["check"])
            _hours["pass"] = True
            _hours["explorer_relaxed"] = True
            _hours["detail"] = (
                "EXPLORER: outside London/New York hours. Computed and "
                "recorded; not blocking. The standard profile would "
                "have refused this pass here."
            )
            checks.append(_hours)
        else:
            checks.append(session_gate_result["check"])
    except Exception:
        # Never let the relaxation path turn a safety check into an
        # exception. If the explorer cannot be imported, the check runs.
        checks.append(session_gate_result["check"])

    # Every check dict must carry `pass`. It did not, because
    # `session_gate.check()` returns a verdict whose `check` block is
    # built differently from the ones appended above. The KeyError
    # propagated out of run_all_filters entirely, so the whole session
    # block raised - and a caller that catches it turns an exception
    # into a SESSION_FILTER refusal with no checks, no blocked_by and
    # no reason. That is precisely the opaque refusal this project has
    # spent a day eliminating.
    #
    # Fail CLOSED rather than skipping the check: a check that cannot
    # say whether it passed is a check that did not pass.
    for index, entry in enumerate(checks):
        if not isinstance(entry, dict):
            checks[index] = {
                "name": "Malformed filter check",
                "pass": False,
                "reason": "A filter returned %s instead of a result."
                          % type(entry).__name__,
            }
        elif "pass" not in entry:
            entry["pass"] = False
            entry.setdefault("reason", "A filter returned no verdict.")

    failed = [c for c in checks if not c["pass"]]

    return {
        "pass": not failed,
        "checks": checks,
        "blocked_by": [c["name"] for c in failed],
        "session": session_for(canonical),
        "gap_risk": gap_risk(canonical),
    }


# ============================================================
# SESSION CLOCKS
# ============================================================

def session_clocks(when=None):
    """
    The four trading sessions, for the dashboard rail.

    Each is open or shut right now, which is what makes this useful:
    knowing the London open is in twenty minutes changes how you
    read a low-volume Asian-session candle.
    """
    when = when or now_utc()
    hour = when.hour + (when.minute / 60.0)

    results = []

    for session in config.TRADING_SESSIONS:
        start = session["start_utc"]
        end = session["end_utc"]

        # Sessions that cross midnight are treated as two ranges.
        if start <= end:
            is_open = start <= hour < end
        else:
            is_open = hour >= start or hour < end

        results.append({
            "key": session["key"],
            "label": session["label"],
            "open": is_open,
            "start_utc": start,
            "end_utc": end,
        })

    return results
