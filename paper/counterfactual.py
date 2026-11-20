"""
COUNTERFACTUAL LEDGER - what a setup did after the decision.

WHY THIS EXISTS
---------------
Every refusal in this project has been argued from the refusal count.
"INTO_TREND blocked 1,824 setups" says nothing about whether those
setups were worth taking; it is a statement about the rule, not about
the market. And the 54 closed records cannot answer the question either,
because 39 of them were flattened by CLOSE ALL, so their outcomes are
the operator's timing, not the setup's.

The only way to learn what a gate or an exit costs is to keep the
decision and then watch the market go on without us. That is what this
module computes: for one decision, what price did next.

WHAT A RECORD IS
----------------
One record per M15 bar per instrument. Not one per trade - the record is
written whether the decision was ENTER or REFUSED, because the refused
bars are the comparison group. Fields:

    identity        instrument, bar_open, direction, setup_id
    context         regime, session, atr, atr_percentile, spread_pips
    plan            entry, stop, target, lots, risk distance in pips
    virtual         the fixed-notional size, so the governor cannot
                    decide which counterfactuals exist
    decision        ENTER or REFUSED
    refusing_gate   the named gate, and its SAFETY/STRATEGY class

WHY FIRST PASSAGE AND NOT "THE OUTCOME"
---------------------------------------
A trade has one exit. A setup has many possible exits, and the question
"would a 1.5R target have filled" is not the same as "did this trade
make money". First passage asks the narrower, cleaner question:

    did price touch +kR before it touched -kR, and when

for k in 0.25 / 0.5 / 1.0 / 1.5 and for horizons of 15m, 1h, 4h and 24h.
That is the input a stop/target fit needs, and it does not depend on the
exit rule the account happened to be running.

HONESTY RULES
-------------
  * A bar that touches both levels is counted AMBIGUOUS, never resolved
    in the direction that flatters the strategy. Without ticks the order
    inside a bar is unknowable; with M5 bars the ambiguity is small but
    it is not zero, so it is counted and displayed.
  * A horizon that ends before either level is touched is NEITHER, not a
    loss. Censoring is reported, not silently booked as a stop.
  * Nothing here writes to a broker, an account, a position or the live
    database. This module is arithmetic; paper/counterfactual_store.py
    is the only part that touches a disk, and it touches its own root.
"""

import config


# The bar a decision belongs to. M15, matching the strategy and the
# setup identity in core/setup_identity.py.
BAR_SECONDS = 900

# (name, seconds). 24h is the longest because a setup that has not
# resolved in a day is not a trade this strategy would hold anyway.
HORIZONS = (
    ("15m", 900),
    ("1h", 3600),
    ("4h", 14400),
    ("24h", 86400),
)

# The levels a first-passage table is built against, in R.
THRESHOLDS = (0.25, 0.5, 1.0, 1.5)

# A FIXED notional. The point is that the counterfactual population must
# not depend on the live account: a governor that refuses a lot size must
# not remove the observation, and a 20.00 book must not see a different
# set of setups than a 10,700 book. R is unit-free, so only the money
# columns use this - but the lots are stored so the record is complete.
VIRTUAL_NOTIONAL = 10000.0
VIRTUAL_RISK_PERCENT = 0.5

SCHEMA = 1


def _spec(canonical):
    return config.INSTRUMENTS.get(str(canonical or "").upper()) or {}


def bar_open(when):
    """The M15 bar open, in UTC epoch seconds, or None."""
    try:
        value = float(when)

    except (TypeError, ValueError):
        return None

    if value <= 0:
        return None

    return int(value // BAR_SECONDS) * BAR_SECONDS


def identity(instrument, when, direction):
    """
    One record per instrument per bar.

    Direction is deliberately NOT in the key: the requirement is one
    record per M15 bar per instrument, so a bar that produced a SELL and
    then a BUY still contributes one observation. The first decision of
    the bar wins and the later one is counted as a collision rather than
    silently creating a second row from the same 15 minutes of market.
    """
    bar = bar_open(when)

    if bar is None:
        return None

    return "%s|%d" % (str(instrument or "?").upper(), bar)


def _number(value):
    try:
        return float(value)

    except (TypeError, ValueError):
        return None


def virtual_size(canonical, entry, stop, notional=None, risk_percent=None):
    """
    Lots for a FIXED notional, independent of the live account.

    Returns {notional, risk_percent, lots, risk_money, capped}. `lots`
    is 0.0 when the geometry cannot be priced - the record still exists,
    with the reason stored, because dropping it would make the missing
    counterfactual invisible.
    """
    notional = VIRTUAL_NOTIONAL if notional is None else float(notional)
    risk_percent = (VIRTUAL_RISK_PERCENT
                    if risk_percent is None
                    else float(risk_percent))

    spec = _spec(canonical)
    pip = _number(spec.get("pip")) or 0.0
    pip_value = _number(spec.get("pip_value")) or 0.0
    volume_min = _number(spec.get("volume_min")) or 0.01
    volume_step = _number(spec.get("volume_step")) or 0.01

    entry = _number(entry)
    stop = _number(stop)

    risk_money = notional * risk_percent / 100.0

    if not pip or not pip_value or entry is None or stop is None:
        return {"notional": notional, "risk_percent": risk_percent,
                "lots": 0.0, "risk_money": round(risk_money, 2),
                "capped": False, "why": "no economics or no stop"}

    risk_pips = abs(entry - stop) / pip

    if risk_pips <= 0:
        return {"notional": notional, "risk_percent": risk_percent,
                "lots": 0.0, "risk_money": round(risk_money, 2),
                "capped": False, "why": "zero stop distance"}

    raw = risk_money / (risk_pips * pip_value)
    capped = raw < volume_min
    lots = max(volume_min, raw)

    # Floor to the broker's step without going below volume_min.
    steps = max(1, int(round(lots / volume_step)))
    lots = round(steps * volume_step, 4)

    return {
        "notional": notional,
        "risk_percent": risk_percent,
        "lots": lots,
        "risk_money": round(risk_money, 2),
        "capped": capped,
        "why": None,
    }


def atr_percentile(value, history, minimum=30):
    """
    Where this ATR sits in the ATR values seen so far, 0..100.

    None rather than a guess when there is not enough history to rank
    against. A percentile computed from three observations is a number
    that looks like information and is not.
    """
    value = _number(value)
    series = [_number(v) for v in (history or [])]
    series = [v for v in series if v is not None]

    if value is None or len(series) < minimum:
        return None

    below = sum(1 for v in series if v < value)
    equal = sum(1 for v in series if v == value)

    return round(100.0 * (below + 0.5 * equal) / len(series), 1)


def regime_of(analysis):
    """The regime reading the decision used, as a plain string."""
    value = (analysis or {}).get("regime")

    if isinstance(value, dict):
        return value.get("regime") or value.get("label")

    return value


def _session_of(started):
    """
    Which session the decision fell in, computed from the clock.

    The verdict only carries `session` once gate 12 has run, so a
    refusal at SESSION_FILTER or ENTRY_LOCATION would otherwise record
    `session: null` - and session is one of the fields the study is
    sliced by. It is derived from the same function the gate uses, so it
    is the gate's own answer, not a second opinion.
    """
    if started is None:
        return None

    try:
        import datetime

        from core import session_gate

        moment = datetime.datetime.fromtimestamp(
            float(started), datetime.timezone.utc
        )

        return session_gate.session_quality(moment)

    except Exception:
        return None


def _identity_price(verdict, analysis, stop):
    """
    The level a setup is trading from, for the record's identity.

    Same rule as core/decision.py gate 11a: the entry-location level if
    the gate got that far, otherwise the plan's stop. Kept in one
    function so the live gate and the recorder cannot drift apart.
    """
    level = (((verdict.get("entry_location") or {}).get("location")
              or {}).get("level") or {}).get("price")

    if level is not None:
        return level

    return stop


def make_record(analysis, verdict, when, canonical=None, quote=None,
                source="live", atr_history=None, spread_points=None,
                decision_at=None):
    """
    One record for one decision.

    Reads the verdict and the analysis; invents nothing. A field the
    decision did not produce is stored as None, which is a fact about
    the run, not a zero.

    `when` is the decision BAR - the M15 bar the setup belongs to, which
    is what the identity keys on. `decision_at` is the instant the
    information became available, and is the only instant forward
    analysis may start from. The two differ in replay: a replay decides
    on the CLOSE of the bar (bar open + 900), while the bar it belongs
    to is still that bar. Merging them would let the replay read the
    decision bar's own high and low, which the live engine could not
    have seen.
    """
    analysis = analysis or {}
    verdict = verdict or {}

    canonical = canonical or analysis.get("canonical") or "?"
    direction = (verdict.get("direction")
                 or (verdict.get("plan") or {}).get("direction"))

    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf) or {}
    indicators = setup.get("indicators") or {}

    atr = _number((indicators.get("atr") or {}).get("value"))
    if atr is None:
        atr = _number((verdict.get("entry_location_atr")))

    quote = quote if quote is not None else (analysis.get("quote") or {})

    pip = _number(_spec(canonical).get("pip")) or 0.0
    point = _number(_spec(canonical).get("point")) or 0.0

    spread = spread_points
    if spread is None:
        spread = quote.get("spread_points")

    spread_pips = None
    spread = _number(spread)
    if spread is not None and point:
        spread_pips = round(spread * point / (pip or 1.0), 4)
    elif _number(quote.get("spread")) is not None and pip:
        spread_pips = round(_number(quote.get("spread")), 4)

    plan = verdict.get("plan") or {}
    entry = _number(plan.get("entry") or verdict.get("entry"))
    stop = _number(plan.get("stop_loss") or verdict.get("stop_loss"))
    target = _number(plan.get("take_profit") or verdict.get("take_profit"))

    risk_pips = None
    target_pips = None
    if entry is not None and stop is not None and pip:
        risk_pips = round(abs(entry - stop) / pip, 4)
    if entry is not None and target is not None and pip:
        target_pips = round(abs(target - entry) / pip, 4)

    bar = bar_open(when)

    started = _number(decision_at)
    if started is None:
        started = float(bar) if bar is not None else None

    # The identity the gate would have built, when the gate ran. A
    # refusal before gate 11a never carries one, and a study that rows
    # null identities cannot be de-duplicated later - so it is derived
    # here with the same function, from the same level-or-stop rule.
    identity_value = verdict.get("setup_id")

    if not identity_value and direction:
        from core import setup_identity

        identity_value = setup_identity.make(
            canonical, direction,
            _identity_price(verdict, analysis, stop), when,
        )

    record = {
        "schema": SCHEMA,
        "id": identity(canonical, when, direction),
        "instrument": str(canonical).upper(),
        "bar_open": bar,
        "decision_at": started,
        "direction": direction,

        "regime": regime_of(analysis),
        "regime_gate": verdict.get("regime_gate_regime"),
        "session": (verdict.get("session")
                    or analysis.get("session")
                    or _session_of(started)),

        "atr": atr,
        "atr_percentile": atr_percentile(atr, atr_history),
        "spread_pips": spread_pips,
        "spread_points": spread,

        "score": verdict.get("score"),
        "quality_score": verdict.get("quality_score"),
        "quality_maximum": verdict.get("quality_maximum"),

        "plan": {
            "entry": entry,
            "stop_loss": stop,
            "take_profit": target,
            "risk_pips": risk_pips,
            "target_pips": target_pips,
            "risk_reward": _number(plan.get("risk_reward")
                                   or verdict.get("risk_reward")),
            "lots": _number(plan.get("lots") or verdict.get("lot_size")),
        },
        "virtual": virtual_size(canonical, entry, stop),

        "decision": "ENTER" if verdict.get("ok") else "REFUSED",
        "refusing_gate": verdict.get("blocking_rule"),
        "gate_class": verdict.get("gate_class"),

        "setup_id": identity_value,
        "source": source,
    }

    return record


# ============================================================
# FIRST PASSAGE
# ============================================================

def _levels(record, k):
    """
    The two prices kR either side of the fill, and the risk distance.

    Returns (up, down, risk_price). "up" is the higher PRICE, not the
    favourable side; direction is applied by the caller, because a SELL's
    +kR is the lower price and naming the field after price makes that
    impossible to misread.
    """
    plan = record.get("plan") or {}
    entry = _number(plan.get("entry"))
    stop = _number(plan.get("stop_loss"))

    spec = _spec(record.get("instrument"))
    pip = _number(spec.get("pip")) or 0.0

    if entry is None or stop is None or not pip:
        return None, None, None

    risk_pips = _number(plan.get("risk_pips"))
    if risk_pips is None:
        risk_pips = abs(entry - stop) / pip

    if risk_pips <= 0:
        return None, None, None

    risk_price = risk_pips * pip
    return entry + k * risk_price, entry - k * risk_price, risk_price


def resolve(record, bars, horizons=HORIZONS, thresholds=THRESHOLDS):
    """
    Walk forward from the decision INSTANT and record what price did.

    `bars` are M5 candles sorted by time, each with time/open/high/low/
    close. Only bars at or after `decision_at` are used. The record's own
    `bar_open` is not enough: in replay the decision is taken on that
    bar's close, so using the bar's high or low would be look-ahead. See
    `make_record` for why the two instants are stored separately.

    Returns:
        {"horizons": {name: {"mfe_r", "mae_r", "end_r",
                             "outcomes": {k: {...}}}},
         "bars_used": n}
    """
    bars = bars or []
    bar = bar_open(record.get("bar_open"))

    started = _number(record.get("decision_at"))
    if started is None:
        started = float(bar) + BAR_SECONDS if bar is not None else None

    direction = str(record.get("direction") or "").upper()

    entry = _number((record.get("plan") or {}).get("entry"))
    stop = _number((record.get("plan") or {}).get("stop_loss"))

    spec = _spec(record.get("instrument"))
    pip = _number(spec.get("pip")) or 0.0

    if started is None or direction not in ("BUY", "SELL"):
        return None

    risk_pips = _number((record.get("plan") or {}).get("risk_pips"))
    if risk_pips is None and entry is not None and stop is not None and pip:
        risk_pips = abs(entry - stop) / pip

    if not risk_pips or entry is None or not pip:
        return None

    risk_price = risk_pips * pip

    # The bars in each horizon, in order.
    forward = [b for b in bars if (_number(b.get("time")) or -1) >= started]

    result = {"horizons": {}, "bars_used": len(forward)}

    for name, seconds in horizons:
        window = [b for b in forward
                  if _number(b.get("time")) < started + seconds]

        outcomes = {}
        mfe = 0.0
        mae = 0.0
        end_r = None

        for k in thresholds:
            up, down, _ = _levels(record, k)

            if up is None:
                outcomes[k] = {"first": None, "reason": "no geometry"}
                continue

            up_at = None
            down_at = None

            for candle in window:
                high = _number(candle.get("high"))
                low = _number(candle.get("low"))

                if high is None or low is None:
                    continue

                if up_at is None and high >= up:
                    up_at = _number(candle.get("time"))
                if down_at is None and low <= down:
                    down_at = _number(candle.get("time"))

                if up_at is not None and down_at is not None:
                    break

            # FAVOURABLE and ADVERSE, not UP and DOWN.
            #
            # "UP" was a price direction, so a SELL row read backwards:
            # its favourable move is DOWN, and a table mixing BUY and
            # SELL with price-direction labels says "+1R first" for a
            # loss. The labels are relative to the trade, and the price
            # facts stay in up_at/down_at for anyone who needs them.
            favourable_at = (up_at if direction == "BUY" else down_at)
            adverse_at = (down_at if direction == "BUY" else up_at)

            if favourable_at is None and adverse_at is None:
                first = "NEITHER"
                ambiguous = False

            elif favourable_at is not None and adverse_at is not None:
                # Same bar: the order inside it is unknowable without
                # ticks. Counted as ambiguous rather than guessed.
                if favourable_at == adverse_at:
                    first = "AMBIGUOUS"
                    ambiguous = True
                else:
                    first = ("FAVOURABLE" if favourable_at < adverse_at
                             else "ADVERSE")
                    ambiguous = False

            else:
                first = ("FAVOURABLE" if favourable_at is not None
                         else "ADVERSE")
                ambiguous = False

            outcomes[k] = {
                "first": first,
                "up_at": up_at,
                "down_at": down_at,
                "seconds_to_first": (
                    None if first in ("NEITHER", "AMBIGUOUS")
                    else int((favourable_at if first == "FAVOURABLE"
                              else adverse_at) - started)
                ),
                "ambiguous": ambiguous,
            }

        for candle in window:
            high = _number(candle.get("high"))
            low = _number(candle.get("low"))

            if high is None or low is None:
                continue

            if direction == "BUY":
                mfe = max(mfe, (high - entry) / risk_price)
                mae = min(mae, (low - entry) / risk_price)
            else:
                mfe = max(mfe, (entry - low) / risk_price)
                mae = min(mae, (entry - high) / risk_price)

        if window:
            last = _number(window[-1].get("close"))
            if last is not None:
                end_r = round(((last - entry) if direction == "BUY"
                               else (entry - last)) / risk_price, 4)

        result["horizons"][name] = {
            "mfe_r": round(mfe, 4),
            "mae_r": round(mae, 4),
            "end_r": end_r,
            "bars": len(window),
            "outcomes": outcomes,
        }

    return result


# ============================================================
# REPORTING
# ============================================================

def summarise(resolved, key="all"):
    """
    Counts per horizon and threshold, for a list of resolved records.

    `resolved` is a list of (record, resolution) pairs. `key` is a label
    the caller wants on the table (all, ENTER, REFUSED, or a gate name).

    Returns {"key", "n", "with_geometry", "horizons": {name: {k: {...}}}}
    """
    pairs = list(resolved or [])
    usable = [(r, x) for (r, x) in pairs if x and x.get("horizons")]

    out = {
        "key": key,
        "n": len(pairs),
        "with_geometry": len(usable),
        "horizons": {},
    }

    for name, _seconds in HORIZONS:
        table = {}

        for k in THRESHOLDS:
            counts = {"FAVOURABLE": 0, "ADVERSE": 0,
                      "NEITHER": 0, "AMBIGUOUS": 0}
            up_seconds = []

            for record, resolution in usable:
                outcome = ((resolution["horizons"].get(name) or {})
                           .get("outcomes") or {}).get(k)

                if not outcome:
                    continue

                first = outcome.get("first") or "NEITHER"
                counts[first] = counts.get(first, 0) + 1

                if (first == "FAVOURABLE"
                        and outcome.get("seconds_to_first") is not None):
                    up_seconds.append(outcome["seconds_to_first"])

            total = sum(counts.values())

            table[k] = dict(
                counts,
                n=total,
                pct_favourable=(round(
                    100.0 * counts["FAVOURABLE"] / total, 1
                ) if total else None),
                median_seconds_to_favourable=(
                    sorted(up_seconds)[len(up_seconds) // 2]
                    if up_seconds else None
                ),
            )

        out["horizons"][name] = table

    return out


def format_table(summary):
    """A fixed-width table, so a report can be pasted without reflowing."""
    lines = []

    head = "%-6s %-8s %6s %6s %6s %6s %8s %8s" % (
        "horiz", "level", "+first", "-first", "neither", "ambig",
        "pct_+", "med_s"
    )
    lines.append(head)
    lines.append("-" * len(head))

    for name, _seconds in HORIZONS:
        table = (summary.get("horizons") or {}).get(name) or {}

        for k in THRESHOLDS:
            row = table.get(k) or {}

            lines.append("%-6s %-8s %6d %6d %6d %6d %8s %8s" % (
                name,
                "+/-%.2fR" % k,
                row.get("FAVOURABLE", 0),
                row.get("ADVERSE", 0),
                row.get("NEITHER", 0),
                row.get("AMBIGUOUS", 0),
                "-" if row.get("pct_favourable") is None
                else row.get("pct_favourable"),
                "-" if row.get("median_seconds_to_favourable") is None
                else row.get("median_seconds_to_favourable"),
            ))

    return "\n".join(lines)
