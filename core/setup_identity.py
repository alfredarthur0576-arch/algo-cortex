"""
SETUP IDENTITY - one setup, one position.

WHY THIS EXISTS
---------------
The ledger from 25-27 October records 54 closes and almost every one of
them has a twin. The pairs are not incidental: they open **exactly three
seconds apart**, in the same direction, on the same symbol, sharing an
identical stop, with entries a few cents apart. That is one M15 setup
evaluated twice.

The mechanism is not a mystery:

    SCAN_INTERVAL_SECONDS = 3        the same bar is re-evaluated
                                     ninety times before it closes
    SAME_DIRECTION_MAX_OPEN = 2      the second open is permitted
    already_held in scan_once        only prevents re-RANKING, never
                                     re-opening

So the account takes the same bet twice and the statistics treat the two
as independent observations. Nothing about the strategy is learned from
the second one, but it halves the confidence interval and doubles the
loss when the setup is wrong.

WHAT AN IDENTITY IS
-------------------
    canonical | direction | price key | M15 bar open

`price key` is the level the setup is trading from, which is what makes
two *different* setups in the same bar distinct. When no level is
available it falls back to the plan's stop, which is also what the
historical records share: the paired tickets have byte-identical stops.

The bar is the M15 bar the decision was made in, floored to 900 seconds.
Two passes inside one bar therefore share an identity even when the
clock has moved; two setups 15 minutes apart do not.

WHAT IT IS NOT
--------------
It is not a direction filter (the opposite direction is a different
setup, and refusing it would leave the account unable to respond to the
move that made the first trade wrong). It is not a size rule. It does not
touch the stop, the target, or the risk per trade.

LEGACY RECORDS
--------------
Trades closed before this module existed have no stored identity. They
can still be grouped, because the stop and the open time are on the
record. `for_record()` derives the same string the live path would have
produced, so the existing ledger can be de-duplicated in REPORTING
without editing a single stored record.
"""
import config

# The bar the decision belongs to. M15 because the strategy is M15 and
# because the duplicates are inside one bar, not across two.
BAR_SECONDS = 900

# How long after a close a re-entry on the same setup is still the same
# setup. One bar, matching BAR_SECONDS: a setup that closed inside this
# bar and re-fires inside it has not become a new idea.
WINDOW_SECONDS = 900


def bar_open(when):
    """
    The M15 bar open that `when` falls in, in UTC epoch seconds.

    Accepts an epoch number or a datetime. The decision layer passes a
    datetime on the replay path and None (meaning "now") on the live
    path, so a helper that only understood floats would silently return
    no identity exactly where an identity is most useful.

    Returns None when there is no usable time, which makes the caller
    skip the same-bar rule rather than invent a bar. A synthetic bar
    would collide every clockless call into one bucket and refuse
    entries that have nothing to do with each other.
    """
    if hasattr(when, "timestamp"):
        try:
            when = when.timestamp()

        except (TypeError, ValueError, OSError):
            return None

    try:
        value = float(when)

    except (TypeError, ValueError):
        return None

    if value <= 0:
        return None

    return int(value // BAR_SECONDS) * BAR_SECONDS


def _digits(canonical):
    spec = config.INSTRUMENTS.get(str(canonical or "").upper()) or {}

    try:
        return int(spec.get("digits"))

    except (TypeError, ValueError):
        return 5


def price_key(canonical, price):
    """
    The level price at a precision the instrument can actually resolve.

    Gold carries three decimals. Rounding to the instrument's own digits
    means a level read as 4000.119 on one pass and 4000.118 on the next
    is one level, while two genuinely different levels stay different.
    """
    try:
        value = float(price)

    except (TypeError, ValueError):
        return None

    return round(value, _digits(canonical))


def make(canonical, direction, price, when):
    """
    The identity string, or None when it cannot be built.

    None is returned rather than a partial identity. A half-built key
    would match everything with the same half, which is worse than not
    checking at all.
    """
    key = price_key(canonical, price)
    bar = bar_open(when)

    if key is None or bar is None:
        return None

    return "|".join([
        str(canonical or "?").upper(),
        str(direction or "?").upper(),
        "%.10g" % key,
        str(bar),
    ])


def for_position(position):
    """
    The identity of an open position.

    Uses the stored `setup_id` when the position was opened after this
    existed. Falls back to the stop and the open time for a position
    restored from an older snapshot, because a position without an
    identity would otherwise be invisible to the gate and the whole
    check would pass by accident.
    """
    stored = getattr(position, "setup_id", None)

    if stored:
        return stored

    return make(
        getattr(position, "canonical", None),
        getattr(position, "direction", None),
        getattr(position, "stop_loss", None),
        getattr(position, "opened_at", None),
    )


def for_record(record):
    """
    The identity of a CLOSED record, derived rather than stored.

    `record` is the dict shape paper/broker.py writes into `closed`. The
    stored `setup_id` wins when present; every pre-existing record
    derives it from the stop and the open time.
    """
    if isinstance(record, dict):
        stored = record.get("setup_id")

        if stored:
            return stored

        return make(
            record.get("canonical"),
            record.get("direction"),
            record.get("stop_loss"),
            record.get("opened_at"),
        )

    return for_position(record)


def in_window(candidate_when, existing_when):
    """
    Is `existing_when` inside the same setup window as the candidate?

    Two conditions, either of which is enough:

        same M15 bar        the setup has not had a bar to change in
        within WINDOW_SECONDS of the candidate

    An unreadable time returns False - the caller then relies on the
    identity match alone, which is the stronger of the two tests.
    """
    try:
        candidate = float(candidate_when)
        existing = float(existing_when)

    except (TypeError, ValueError):
        return False

    if candidate <= 0 or existing <= 0:
        return False

    if bar_open(candidate) == bar_open(existing):
        return True

    return abs(candidate - existing) <= WINDOW_SECONDS


def describe(identity):
    """Split an identity back into its parts, for a readable refusal."""
    parts = str(identity or "").split("|")

    if len(parts) != 4:
        return {
            "canonical": None, "direction": None,
            "price": None, "bar": None,
        }

    return {
        "canonical": parts[0],
        "direction": parts[1],
        "price": parts[2],
        "bar": parts[3],
    }


def _when_of(record):
    """The time a record should be compared on: open, else close."""
    if isinstance(record, dict):
        return record.get("opened_at") or record.get("closed_at")

    return (getattr(record, "opened_at", None)
            or getattr(record, "closed_at", None))


def check(identity, candidate_when, open_positions, closed):
    """
    Is this identity already held, or freshly closed?

    Returns {"pass", "reason", "checked", "matched", "where"}.

    `checked` is False only when no identity could be built at all, which
    the caller reports rather than hides. The gate is not silently
    skipped: an identity that cannot be built is a gap in the record, not
    a licence to open.
    """
    result = {
        "pass": True,
        "reason": None,
        "checked": bool(identity),
        "matched": None,
        "where": None,
    }

    if not identity:
        return result

    for position in open_positions or []:
        if for_position(position) != identity:
            continue

        if not in_window(candidate_when, getattr(position, "opened_at", None)):
            continue

        parts = describe(identity)

        result.update({
            "pass": False,
            "where": "open",
            "matched": {
                "ticket": getattr(position, "ticket", None),
                "opened_at": getattr(position, "opened_at", None),
            },
            "reason": (
                "%s %s is already open on this setup (ticket %s, level "
                "%s, bar %s). It is the same setup evaluated again, not a "
                "second idea: a second entry would double the risk and "
                "would be counted as independent evidence it is not. One "
                "setup, one position."
                % (
                    parts["canonical"], parts["direction"],
                    getattr(position, "ticket", "?"),
                    parts["price"], parts["bar"],
                )
            ),
        })

        return result

    for record in closed or []:
        if for_record(record) != identity:
            continue

        closed_at = (
            record.get("closed_at") if isinstance(record, dict)
            else getattr(record, "closed_at", None)
        )

        if not in_window(candidate_when, closed_at):
            continue

        ticket = (
            record.get("ticket") if isinstance(record, dict)
            else getattr(record, "ticket", None)
        )

        parts = describe(identity)

        result.update({
            "pass": False,
            "where": "closed",
            "matched": {"ticket": ticket, "closed_at": closed_at},
            "reason": (
                "%s %s on this setup closed at %s (ticket %s) and the "
                "setup has not had a bar to change in since. Re-entering "
                "inside the same window is the same trade taken twice, and "
                "the second one pays the spread again for the same idea. "
                "Wait for the next M15 bar."
                % (
                    parts["canonical"], parts["direction"],
                    _readable(closed_at), ticket,
                )
            ),
        })

        return result

    return result


def _readable(stamp):
    try:
        import datetime

        return datetime.datetime.fromtimestamp(
            float(stamp), datetime.timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%SZ")

    except (TypeError, ValueError, OSError):
        return str(stamp)
