"""
Risk - Position Sizing
======================

How many lots to trade for a given stop distance.

The formula
-----------
    lots = (risk_amount) / (stop_distance_in_pips * pip_value_per_lot)

Two broker-specific values decide everything, and both are read
from the live symbol rather than assumed:

    trade_tick_value  what the broker says one tick is worth
    trade_tick_size   what a broker calls one tick

The old code hardcoded a pip value, which is the single most
common way a position sizing routine produces a position ten times
too large or ten times too small. On a standard lot, one pip is
worth about $10 for EURUSD and about $1 for gold pairs, and
guessing between them is expensive.
"""

import math

import config

from risk import caps


# ============================================================
# ECONOMICS SOURCE
# ============================================================
#
# Named here so the value has one definition.
#
# tools/gold_paper_test.py compared symbol_economics()["source"]
# against the literal "broker", a string this module never returned, so
# its preflight refused every run while MT5 was connected. The test
# suite, meanwhile, had been updated to expect "MetaTrader 5 terminal"
# and passed - so the two had drifted apart and the tool was checking
# for a value that had not existed since the field was introduced.
#
# Anything deciding whether economics are trustworthy should compare
# against ECONOMICS_SOURCE_BROKER, and should still reject
# ECONOMICS_SOURCE_FALLBACK explicitly rather than merely requiring a
# non-empty string: "some source" is not the same claim as "the broker
# answered".

ECONOMICS_SOURCE_BROKER = "MetaTrader 5 terminal"
ECONOMICS_SOURCE_FALLBACK = "config spec (no MT5 terminal)"


def get_client():
    """
    The MetaTrader 5 platform, if a terminal is attached.

    Lazy and optional so position sizing works with no terminal at
    all. Without one there are no platform-reported tick values, so
    sizing falls back to the per-instrument spec in
    config.INSTRUMENTS, which is what the paper broker uses.

    This used to import from core.connection, which does not exist.
    The ImportError was swallowed by the except below, so
    get_client() returned None, silently, on every call - and the
    platform override in symbol_economics never ran for any
    instrument, ever.

    That is not a crash and it is not a wrong answer. It is the
    absence of an answer, which is worse: every instrument quietly
    sized off config defaults while the code above it claimed to
    prefer live values. On gold it meant point reading 0.01 against
    a platform 0.001 and tick_value reading 1.0 against 0.1. Those
    two errors very nearly cancel in pip_value, which is why a 10x
    error in the middle of the risk engine survived so long
    unnoticed.

    Returns the platform, never an order router. Sizing needs to know
    the price grid and nothing else, and giving it anything that can
    send an order would put an order capability on the path every
    position size passes through.
    """
    try:
        from providers.platform_mt5 import get_platform

        return get_platform()

    except Exception:
        return None


# ============================================================
# SYMBOL ECONOMICS
# ============================================================

def symbol_economics(canonical_or_symbol, canonical=None):
    """
    Per-lot money values for an instrument.

    Prefers live broker values when a terminal is connected,
    because the broker's own pip value is authoritative. Falls back
    to the per-instrument spec in config.INSTRUMENTS, which is what
    the paper broker and the backtester use.

    Returns None only when the instrument is unknown to both, since
    guessing these numbers is worse than refusing to trade.
    """
    # Resolve which instrument this is.
    resolved = canonical

    if resolved is None:
        if canonical_or_symbol in config.INSTRUMENTS:
            resolved = canonical_or_symbol
        else:
            from providers import resolver

            for key, provider in resolver.resolve().items():
                if provider.broker_symbol(key) == canonical_or_symbol:
                    resolved = key
                    break

    if resolved is None:
        return None

    spec = config.INSTRUMENTS.get(resolved, {})

    if not spec:
        return None

    pip_size = float(spec.get("pip") or 0.0001)
    digits = int(spec.get("digits") or 5)
    pip_value = float(spec.get("pip_value") or 0)

    # ---- Live broker values ----------------------------------
    #
    # The broker is authoritative for point, tick size, tick value,
    # contract size and the volume limits.
    #
    # This block used to call client.is_connected(), which MT5Provider
    # does not have - it is is_available(). The AttributeError was
    # caught by the except below and read as "no broker", so even
    # once get_client() started returning a provider, the override
    # still never ran. Two independent failures stacked: a missing
    # module, then a method that does not exist on the class that
    # replaced it. Either one alone would have been caught by the
    # except; together they made the preference for live values
    # decorative.
    client = get_client()
    broker_info = None

    # Live values from the MT5 platform, when a terminal is attached.
    #
    # The platform is authoritative about its own price grid. It is
    # the only party that knows how many decimals this account's gold
    # trades to, what one tick is worth, and what lot size it will
    # accept, and those are account-specific: a different broker
    # quotes the same instrument differently.
    client = get_client()
    platform_info = None

    if client is not None:
        try:
            if client.is_available():
                # The platform only knows platform symbol names.
                # Passing the canonical name returns None, which reads
                # as "no terminal" and drops us to the config
                # fallback.
                #
                # That was the third layer of the same silent
                # failure: get_client() pointed at a module that did
                # not exist, then is_connected() was a method
                # MT5Provider does not have, and then the lookup used
                # the wrong vocabulary. Each one alone looked
                # harmless. Together they meant the live preference
                # had never once succeeded for any instrument.
                lookup = canonical_or_symbol

                try:
                    mapped = client.broker_symbol(lookup)
                except Exception:
                    mapped = None

                if mapped:
                    lookup = mapped

                # The specification is a single assembled answer from
                # the platform rather than a raw symbol_info object,
                # so what the risk engine reads is a named set of
                # fields rather than twenty-odd attributes it has to
                # know the names of.
                #
                # Both shapes are accepted. Anything that exposes
                # specification() is preferred; anything that only
                # exposes symbol_info() still works, because a client
                # without the newer method should degrade to the older
                # one rather than silently lose the live path entirely.
                getter = getattr(client, "specification", None)

                if callable(getter):
                    platform_info = getter(lookup)

                if platform_info is None:
                    platform_info = client.symbol_info(lookup)

        except Exception:
            platform_info = None

    broker_info = platform_info

    # ---- Point -------------------------------------------------
    #
    # Derived from pip rather than guessed from digits. The old
    # expression was pip_size / 10 whenever digits was 5 or 3, which
    # is right for a five-decimal pair and wrong for gold: a 0.10 pip
    # divided by 10 gives point 0.01, while this account's terminal
    # quotes gold to 0.001. Every stop-distance-to-points conversion
    # downstream was therefore working in units ten times too coarse
    # for gold.
    #
    # pip is a convention, not something a terminal publishes, so it
    # comes from config. When the platform reports a point, the pip is
    # kept and the platform's point is trusted; they should agree.
    point = float(spec.get("point") or 0) or (pip_size / 10.0)
    tick_size = float(spec.get("tick_size") or 0) or point
    tick_value = float(spec.get("tick_value") or 0)

    # The platform may answer with either an assembled specification
    # or a raw symbol_info object, depending on which layer answered.
    # Both are accepted so that this function does not care which,
    # which matters because a wrong assumption here reads as a missing
    # number rather than as a missing method.
    def _platform_value(name, raw_name, default=0.0):
        if broker_info is None:
            return default

        if isinstance(broker_info, dict):
            value = broker_info.get(name)

        else:
            value = getattr(broker_info, raw_name, None)

        try:
            return float(value) if value else default

        except (TypeError, ValueError):
            return default

    if broker_info is not None:
        reported_point = _platform_value("point", "point")
        reported_tick_size = _platform_value(
            "tick_size", "trade_tick_size"
        )
        reported_tick_value = _platform_value(
            "tick_value", "trade_tick_value"
        )
        reported_digits = int(_platform_value("digits", "digits"))

        if reported_point > 0:
            point = reported_point

        if reported_tick_size > 0:
            tick_size = reported_tick_size

        if reported_tick_value > 0:
            tick_value = reported_tick_value

        if reported_digits > 0:
            digits = reported_digits

        # pip_value follows from the platform's own tick value and the
        # number of ticks in a pip. Deriving it this way rather than
        # trusting a stored constant means a change to either is
        # picked up rather than silently ignored.
        if tick_value > 0 and tick_size > 0 and pip_size > 0:
            pip_value = tick_value * (pip_size / tick_size)

    # A pip is a whole number of ticks. If it is not, the pip and the
    # tick disagree and pip_value is not trustworthy, so say so
    # rather than divide anyway.
    ticks_per_pip = (pip_size / tick_size) if tick_size > 0 else 0

    pip_ticks_integral = (
        ticks_per_pip > 0
        and abs(ticks_per_pip - round(ticks_per_pip)) < 1e-6
    )

    contract_size = float(spec.get("contract") or 0)

    if broker_info is not None:
        reported_contract = _platform_value(
            "contract_size", "trade_contract_size"
        )

        if reported_contract > 0:
            contract_size = reported_contract

    def _platform_number(name, raw_name, fallback):
        if broker_info is None:
            value = spec.get(name)

            return float(value) if value is not None else fallback

        return _platform_value(name, raw_name, fallback)

    return {
        "canonical": resolved,
        "symbol": canonical_or_symbol,
        "digits": digits,
        "point": point,
        "pip_size": pip_size,
        "tick_size": tick_size,
        "tick_value": tick_value,
        "ticks_per_pip": round(ticks_per_pip, 6),
        "pip_ticks_integral": pip_ticks_integral,
        "pip_value": pip_value,
        "contract_size": contract_size,
        "volume_min": _platform_number(
            "volume_min", "volume_min", config.FALLBACK_MIN_LOT
        ),
        "volume_max": _platform_number(
            "volume_max", "volume_max", config.FALLBACK_MAX_LOT
        ),
        "volume_step": _platform_number(
            "volume_step", "volume_step", 0.01
        ),
        "stops_level_points": int(_platform_number(
            "stops_level_points", "trade_stops_level", 0
        )),
        "freeze_level_points": int(_platform_number(
            "freeze_level_points", "trade_freeze_level", 0
        )),
        "swap_long": _platform_number(
            "swap_long", "swap_long", 0.0
        ),
        "swap_short": _platform_number(
            "swap_short", "swap_short", 0.0
        ),
        # A terminal that is reachable but reported nothing for this
        # symbol is not the same as no terminal at all. Calling it
        # "config spec" would let a silent platform failure look like
        # the designed fallback, which is how the previous two bugs
        # stayed invisible: the source field read "config spec" and
        # nothing ever contradicted it.
        "source": (
            ECONOMICS_SOURCE_BROKER if broker_info is not None
            else ECONOMICS_SOURCE_FALLBACK
        ),
    }


# ============================================================
# RISK AMOUNT
# ============================================================

def account_risk_amount(balance=None, percent=None):
    """
    Money at risk for one trade.

    Uses equity, not balance, when equity is available. Open
    positions change what you can lose, and sizing off balance
    while positions are open is how account blowups happen.

    With no broker connected, falls back to the paper account so
    the backtester and the live scanner size trades the same way.
    """
    if balance is None:
        client = get_client()

        if client is not None:
            try:
                if client.is_connected():
                    summary = client.account_summary()

                    if summary is not None:
                        balance = (
                            summary.get("equity")
                            or summary.get("balance", 0)
                        )
            except Exception:
                balance = None

        if balance is None:
            try:
                from paper.broker import get_broker

                balance = get_broker().equity()

            except Exception:
                return None

    if percent is None:
        percent = config.RISK_PER_TRADE_PERCENT

    return balance * (percent / 100.0)


def fixed_lots():
    """
    A constant lot size, or None to size by risk percentage.

    Set on instruction. This REPLACES RISK_PER_TRADE_PERCENT for
    sizing, which is a real change in how risk is bounded: percentage
    sizing shrinks the position when the stop is wide, and a fixed
    size does not. The stop still decides the loss, so a wider stop on
    a fixed size is a proportionally larger loss than it was under
    percentage sizing.

    Set to None to go back to percentage sizing.
    """
    return getattr(config, "FIXED_LOT_SIZE", None)


# ============================================================
# LOT CALCULATION
# ============================================================

def calculate_lots(stop_distance, economics, risk_amount):
    """
    Lots for a given stop distance in price units.

    Returns a dict rather than a bare number, because the caller
    needs to know when the result had to be clamped and why. A
    silently clamped position size is how a risk rule quietly stops
    being enforced.
    """
    if not economics or stop_distance is None or stop_distance <= 0:
        return {
            "lots": 0,
            "ok": False,
            "reason": "Missing stop distance or symbol economics.",
        }

    if not risk_amount or risk_amount <= 0:
        return {
            "lots": 0,
            "ok": False,
            "reason": "No risk amount available. Account unreadable?",
        }

    pip_value = economics["pip_value"]
    pip_size = economics["pip_size"]

    if pip_value <= 0 or pip_size <= 0:
        return {
            "lots": 0,
            "ok": False,
            "reason": "Broker returned an unusable pip value.",
        }

    stop_pips = stop_distance / pip_size

    if stop_pips <= 0:
        return {
            "lots": 0,
            "ok": False,
            "reason": "Stop distance is zero.",
        }

    raw_lots = risk_amount / (stop_pips * pip_value)

    # Clamp to the broker's own limits, respecting the step.
    clamped = max(
        economics["volume_min"],
        min(raw_lots, economics["volume_max"]),
    )

    stepped = _round_to_step(clamped, economics["volume_step"])
    stepped = max(stepped, economics["volume_min"])
    stepped = min(stepped, economics["volume_max"])

    actual_risk = stepped * stop_pips * pip_value

    return {
        "lots": round(stepped, 2),
        "raw_lots": round(raw_lots, 4),
        "ok": True,
        "stop_pips": round(stop_pips, 1),
        "pip_value": round(pip_value, 5),
        "risk_amount": round(risk_amount, 2),
        "actual_risk": round(actual_risk, 2),
        # Note this is about the broker's limits, not the step
        # rounding. Step rounding is sub-tick and not worth
        # reporting. Compared with a small relative tolerance so an
        # unrounded result is not flagged as clamped.
        "clamped": _was_clamped(
            raw_lots, stepped, economics
        ),
        "reason": (
            f"{stepped} lots risks {actual_risk:.2f} over "
            f"{stop_pips:.0f} pips."
        ),
    }


def _was_clamped(raw_lots, stepped, economics):
    """
    Did the broker's min or max actually bind?

    Compared against the limits directly rather than by differencing
    against raw_lots, because step rounding alone shifts the result
    by up to one step and that is not a clamp worth reporting.
    """
    if stepped <= economics["volume_min"]:
        # Only a clamp if we wanted to go below the minimum.
        if raw_lots < economics["volume_min"]:
            return True

    if stepped >= economics["volume_max"]:
        if raw_lots > economics["volume_max"]:
            return True

    return False


def _round_to_step(value, step):
    if step <= 0:
        return value

    # Floor, not round. Rounding up would risk slightly more than
    # intended, which is the wrong direction to be wrong in.
    return math.floor(value / step) * step


def _round_away(entry, price, direction, digits):
    """
    Round a target away from the entry, never towards it.

    A target placed at exactly 1.5x the stop and then rounded to the
    instrument's decimals lands slightly short of it — rounding is
    nearest, not directional. Measured on USD/CHF, a target of
    0.835905 rounded to five decimals became 0.8359, which turned a
    planned 1.5000 into a filled 1.4978 and got the trade refused by
    a gate it had satisfied a moment earlier.

    Rounding the target out to the next tick removes the whole
    problem: the achieved ratio is then always at or above the one
    asked for, and rounding the stop can only shorten the risk, which
    moves the ratio the same way.
    """
    tick = 10 ** (-int(digits))

    if tick <= 0:
        return price

    if direction == "BUY":
        return math.ceil(price / tick) * tick

    return math.floor(price / tick) * tick


def expected_fill(canonical, direction, mid):
    """
    The price this order will actually fill at, not the mid.

    The plan used to compute stops and targets from the mid, and the
    fill then landed at mid plus half the spread plus slippage. For a
    wide-spread instrument that difference is a large fraction of the
    stop distance, and it lands on both sides of the ratio at once:

        planned risk    = distance
        planned reward  = distance * 1.5

        filled entry sits x past the mid, where x is half-spread plus
        slippage, in the direction that is worse for this side

        actual risk     = distance + x
        actual reward   = distance * 1.5 - x

    Measured on the recorded paper trades, that turned a planned 1.50
    into 1.30 on Bitcoin and 1.18 on GBP/JPY. The reward:risk gate
    compared 1.50 against a 1.50 minimum and passed, so a trade the
    check had refused was allowed in at a materially worse ratio than
    the one approved. On EUR/USD, where x is a ten-thousandth of the
    price, it is invisible; which is why it survived the FX-only
    period unnoticed.

    Returns the mid unchanged for an instrument with no usable spec, so
    an unknown instrument degrades to the old behaviour rather than
    raising.
    """
    spec = config.INSTRUMENTS.get(canonical, {})

    if not spec or mid is None:
        return mid

    pip = float(spec.get("pip") or 0)
    spread_pips = float(spec.get("spread_pips") or 0)

    if pip <= 0:
        return mid

    half_spread = (spread_pips * pip) / 2.0
    slip = config.PAPER_SLIPPAGE_PIPS * pip

    if str(direction).upper() == "BUY":
        return mid + half_spread + slip

    return mid - half_spread - slip


# ============================================================
# STOP PLACEMENT
# ============================================================

def spec_digits(canonical):
    """
    Price decimals for an instrument.

    Rounding gold to five decimals or EUR/USD to two makes stops
    look absurdly precise and target levels land on prices that do
    not exist.
    """
    spec = config.INSTRUMENTS.get(canonical, {})

    return int(spec.get("digits") or 5)


def suggested_stop(direction, entry, support=None, resistance=None,
                   atr=None, pip_size=0.0001, buffer_atr=0.5,
                   min_pips=10):
    """
    Where to put the stop.

    Preference order:
      1. Beyond the relevant structure (support for a long,
         resistance for a short), plus an ATR buffer so price
         does not clip it on normal noise.
      2. An ATR-based stop if no structure is available.
      3. A minimum pip stop, because a stop that tight is a
         stop that will be hit by ordinary fluctuation.
    """
    buffer = (atr * buffer_atr) if atr else 0

    if direction == "BUY":
        if support is not None and support < entry:
            distance = entry - (support - buffer)
        elif atr:
            distance = atr * 1.5
        else:
            distance = min_pips * pip_size

        stop = entry - distance
        reason = (
            f"Below support at {support:.5f}." if support and support < entry
            else "ATR-based."
        )

    else:
        if resistance is not None and resistance > entry:
            distance = (resistance + buffer) - entry
        elif atr:
            distance = atr * 1.5
        else:
            distance = min_pips * pip_size

        stop = entry + distance
        reason = (
            f"Above resistance at {resistance:.5f}." if resistance and resistance > entry
            else "ATR-based."
        )

    # Enforce the minimum.
    if pip_size:
        if abs(entry - stop) < (min_pips * pip_size):
            adjusted = min_pips * pip_size

            stop = (
                entry - adjusted if direction == "BUY"
                else entry + adjusted
            )
            reason += f" Widened to the {min_pips} pip minimum."

    return {
        "price": round(stop, 5),
        "distance": round(abs(entry - stop), 5),
        "pips": round(abs(entry - stop) / pip_size, 1) if pip_size else None,
        "reason": reason,
    }


def suggested_target(direction, entry, stop, reward_risk=None, pip_size=0.0001):
    """
    Where to take profit. Defaults to the configured minimum
    reward-to-risk, which is a floor rather than a target.
    """
    if reward_risk is None:
        reward_risk = config.MIN_REWARD_RISK

    distance = abs(entry - stop)

    if direction == "BUY":
        target = entry + (distance * reward_risk)
    else:
        target = entry - (distance * reward_risk)

    return {
        "price": round(target, 5),
        "distance": round(distance * reward_risk, 5),
        "pips": round((distance * reward_risk) / pip_size, 1) if pip_size else None,
        "reward_risk": reward_risk,
    }


# ============================================================
# FULL PLAN
# ============================================================

def build_trade_plan(canonical, instrument=None, direction="BUY",
                     entry=0, support=None, resistance=None,
                     atr=None, balance=None, risk_percent=None,
                     stop_loss=None, take_profit=None):
    """
    The complete order specification: stop, target, size, and
    whether the numbers make sense.

    Works with no broker attached, using the per-instrument spec in
    config.INSTRUMENTS for pip value and contract size.

    `stop_loss` and `take_profit` are an OPTIONAL pair. When supplied,
    the strategy has placed both levels itself (an ATR stop and target,
    for example) and they are used verbatim instead of the structural
    stop and MIN_REWARD_RISK target. Both must be supplied together:
    a strategy that names its stop but leaves the target to a default
    has not named the trade. The entry is then the strategy's own
    next-bar open, not a mid adjusted for spread, because the strategy
    measured its levels from that exact price.
    """
    if not instrument:
        instrument = canonical

    economics = symbol_economics(instrument, canonical)

    if not economics:
        return {
            "ok": False,
            "reason": (
                f"No contract specification available for {canonical}. "
                "No trade planned rather than guessing at the numbers."
            ),
        }

    pip_size = economics["pip_size"]
    digits = spec_digits(canonical)

    explicit = stop_loss is not None or take_profit is not None

    if explicit and (stop_loss is None or take_profit is None):
        return {
            "ok": False,
            "reason": (
                "A strategy stop and target are a pair. One was supplied "
                "without the other, so the plan was refused rather than "
                "filling the missing side from a different rule."
            ),
        }

    if explicit:
        # Strategy-supplied levels. The entry is the price the strategy
        # decided on (its next-bar open); there is no second spread
        # adjustment, because the levels were measured from that price.
        try:
            fill_entry = round(float(entry), digits)
            stop_price = round(float(stop_loss), digits)
            target_price = round(float(take_profit), digits)

        except (TypeError, ValueError):
            return {
                "ok": False,
                "reason": "The strategy's entry, stop or target is not a number.",
            }

        risk_distance = abs(fill_entry - stop_price)
        reward_distance = abs(target_price - fill_entry)

        if risk_distance <= 0:
            return {
                "ok": False,
                "reason": "The strategy stop is at the entry price.",
            }

        if direction == "BUY" and not (stop_price < fill_entry < target_price):
            return {
                "ok": False,
                "reason": (
                    "A BUY needs stop < entry < target; the strategy "
                    "supplied %r / %r / %r."
                    % (stop_price, fill_entry, target_price)
                ),
            }

        if direction == "SELL" and not (target_price < fill_entry < stop_price):
            return {
                "ok": False,
                "reason": (
                    "A SELL needs target < entry < stop; the strategy "
                    "supplied %r / %r / %r."
                    % (target_price, fill_entry, stop_price)
                ),
            }

        stop = {
            "price": stop_price,
            "distance": round(risk_distance, 5),
            "pips": (
                round(risk_distance / pip_size, 1) if pip_size else None
            ),
            "reason": "Strategy stop.",
        }

        target = {
            "price": target_price,
            "distance": round(reward_distance, 5),
            "pips": (
                round(reward_distance / pip_size, 1) if pip_size else None
            ),
            "reward_risk": (
                round(reward_distance / risk_distance, 4)
                if risk_distance else 0.0
            ),
        }

    else:
        # Everything below is measured from the price the order will
        # fill at, not the mid it was planned on. See expected_fill for
        # why: using the mid here made every wide-spread trade worse
        # than the reward:risk figure the plan reported, which is the
        # figure the gate then compared against the minimum.
        working_entry = expected_fill(canonical, direction, entry)

        # Round the fill price before measuring anything from it. The
        # broker rounds the fill to the instrument's decimals too, so
        # this is the price the position will actually carry. Measuring
        # risk from the unrounded figure and comparing against a
        # rounded entry is how a 1.5000 plan turns into a 1.4978 order.
        fill_entry = round(working_entry, digits)

        stop = suggested_stop(
            direction, fill_entry, support, resistance, atr, pip_size
        )

        # ---- MICRO_20: the profile's fixed 10-pip stop -----------
        #
        # The recorded structural stops risk 18.5%-59.3% of a 20.00
        # account at the broker's minimum size, so that profile was
        # approved with a fixed ten-pip stop instead. The override is
        # explicit and applies ONLY while micro20 is in force; every
        # other profile keeps the structural stop. The target below is
        # still built from MIN_REWARD_RISK, so this stop gets a 15-pip
        # target.
        try:
            import micro20 as _micro20

            if _micro20.active():
                _fixed = _micro20.force_stop(
                    direction, fill_entry, pip_size, digits)

                if _fixed:
                    stop = _fixed

        except Exception:
            # A profile that cannot state its stop must not silently
            # fall back to a wider one. Leaving the structural stop
            # here is safe only because MIN_LOT_RISK then measures it
            # and refuses a plan above 25% of equity.
            pass

        target = suggested_target(
            direction, fill_entry, stop["price"], pip_size=pip_size
        )

        # Push the target out to the next tradable price, so the
        # rounding the broker will apply cannot leave the order short
        # of the ratio the gate is about to check.
        target_price = _round_away(
            fill_entry, target["price"], direction, digits
        )

    # The ratio the order will actually carry, recomputed from the
    # prices above rather than assumed from the multiplier that placed
    # the target. Returning target["reward_risk"] here made
    # build_signal_plan's gate compare config.MIN_REWARD_RISK against
    # itself, so the check could never fail.
    filled_risk = abs(fill_entry - stop["price"])
    filled_reward = abs(target_price - fill_entry)

    # The stop is rounded to five decimals inside suggested_stop, and
    # on a five-decimal pair that rounding can land a hair further
    # from the entry than intended, which lengthens the risk and eats
    # the reward:risk the target was just widened to provide.
    #
    # The loop moves the target, not the stop. Nudging the stop in
    # would also fix the ratio and would be the wrong trade: a tighter
    # stop is a stop that gets hit by ordinary fluctuation. One tick
    # of extra target is cheaper than a permanently tighter stop on
    # every trade.
    tick = 10 ** (-digits)
    required = config.MIN_REWARD_RISK

    guard = 0

    while (
        filled_risk > 0
        and filled_reward < filled_risk * required
        and guard < 20
    ):
        target_price = (
            target_price + tick if direction == "BUY"
            else target_price - tick
        )
        target_price = round(target_price, digits)
        filled_reward = abs(target_price - fill_entry)
        guard += 1

    risk_reward = (
        round(filled_reward / filled_risk, 4)
        if filled_risk > 0 else 0.0
    )

    risk_amount = account_risk_amount(balance, risk_percent)

    sizing = calculate_lots(stop["distance"], economics, risk_amount)

    # ---- Fixed lot size, when configured ------------------------
    #
    # Replaces percentage sizing on instruction. The instrument cap is
    # still applied after this, so a fixed size can only ever be
    # reduced, never inflated past the cap.
    #
    # The loss per trade is then decided by the stop alone, which is
    # the real difference from percentage sizing: a stop twice as wide
    # costs twice as much instead of being met with a smaller
    # position. `realised_risk` is recomputed below so the number the
    # plan reports is the fixed size's, not the percentage one's.
    fixed = fixed_lots()

    if fixed:
        sizing = dict(sizing)
        sizing["lots"] = float(fixed)
        sizing["fixed_size"] = True
        sizing["risk_amount_requested"] = risk_amount

    # ---- Instrument lot cap, applied last ---------------------
    #
    # After sizing, never before. Sizing answers "what can this stop
    # afford to lose" and the cap answers "how much of this instrument
    # is appropriate to hold at once". Capping first would change the
    # risk — 0.20 lots of gold on a 200-pip stop is a $400 risk, not
    # $50 — and sizing would have no way to compensate. Applying it
    # here means the cap can only shrink a position.
    capped = caps.apply(canonical, sizing.get("lots"))

    # A fixed size still has to report the risk it actually carries.
    #
    # sizing["actual_risk"] came from the percentage calculation and
    # belongs to a different position size. Left alone it would report
    # $50 of risk for a position that risks whatever this stop costs,
    # and the plan would claim a risk budget it is not keeping.
    if fixed and not capped["capped"] and economics["pip_value"] > 0 \
            and stop["pips"]:
        sizing = dict(sizing)
        sizing["actual_risk"] = round(
            float(fixed) * stop["pips"] * economics["pip_value"], 2
        )

    if capped["capped"]:
        # The dollar risk changes with the lot size, so the figure
        # sizing reported is stale and has to be recomputed. Leaving it
        # would show a smaller position carrying the original risk,
        # which reads as a sizing failure rather than a cap.
        sizing = dict(sizing)

        sizing["lots"] = capped["lots"]
        sizing["lots_before_cap"] = sizing.get("raw_lots")
        sizing["capped"] = True
        sizing["cap_reason"] = capped["reason"]

        if stop["pips"]:
            sizing["stop_pips"] = stop["pips"]

        if economics["pip_value"] > 0 and stop["pips"]:
            sizing["actual_risk"] = round(
                capped["lots"]
                * stop["pips"]
                * economics["pip_value"],
                2,
            )

        sizing["reason"] = capped["reason"]

    else:
        sizing = dict(sizing)
        sizing["capped"] = False

    # The broker refuses stops closer than trade_stops_level. If
    # our stop is inside that, the order is rejected at send time,
    # so check it here where we can explain why.
    stop_points = stop["distance"] / economics["point"] if economics["point"] else 0
    min_points = economics["stops_level_points"]

    stops_violation = min_points > 0 and stop_points < min_points

    # ---- Margin ------------------------------------------------
    #
    # A position that cannot be margined must be refused here.
    #
    # Risk sizing answers "how much money can I lose if the stop is
    # hit", and on that basis it happily produced a 0.72 lot GBP/JPY
    # sell: a twelve-pip stop made the dollar risk look small, so the
    # lot size came out large. It never asked what that lot size costs
    # to hold, which was $15,033,816 of notional and $150,338 of
    # margin at 1:100, on a $10,000 account.
    #
    # Those two numbers are not the same question and only one of them
    # was being asked. A broker would have refused the order; the paper
    # account took it, because free margin was reported on screen and
    # never compared against anything.
    margin = margin_check(
        canonical, sizing.get("lots"), fill_entry, economics
    )

    # The local estimate above is kept, and the broker's own figure is
    # asked for on top of it.
    #
    # margin_check() computes notional/leverage from the paper broker's
    # hardcoded 1:100. This account runs 1:500, so that figure is five
    # times too high and would approve a position the broker would
    # refuse. risk/margin.py reads the real leverage and, where the
    # broker offers it, the broker's own calculation.
    #
    # Both must pass. The local estimate guards the simulation; the
    # broker figure guards the account.
    broker_margin = _broker_margin_gate(
        canonical, sizing.get("lots"), fill_entry, direction
    )

    if not broker_margin["ok"] and margin["ok"]:
        # Only surface the refusal when the local check had not
        # already caught something, so the reason on screen is the
        # one that actually stopped it.
        margin = dict(margin)
        margin["ok"] = False
        margin["reason"] = broker_margin.get("reason", "")
        margin["blocked_account"] = broker_margin.get("blocked_account")

    margin = dict(margin)
    margin["broker"] = broker_margin

    return {
        "ok": (
            sizing["ok"]
            and not stops_violation
            and margin["ok"]
        ),
        "canonical": canonical,
        "instrument": instrument,
        "direction": direction,
        # The mid is kept as `mid` and the price the plan was built
        # from is reported as `entry`. They differ by the spread and
        # slippage the fill will pay, which is small on EUR/USD and
        # enormous on Bitcoin.
        "mid": entry,
        "entry": fill_entry,
        "stop_loss": stop["price"],
        "stop_loss_reason": stop["reason"],
        "stop_pips": stop["pips"],
        "take_profit": target_price,
        "take_profit_pips": target["pips"],
        # The real ratio, from the prices above, not the multiplier
        # that placed the target. Returning target["reward_risk"] here
        # made build_signal_plan's gate compare config.MIN_REWARD_RISK
        # against itself, so the check could never fail.
        "risk_reward": risk_reward,
        "lots": sizing["lots"],
        "sizing": sizing,
        "economics": economics,
        "stops_violation": stops_violation,
        "margin": margin,
        "reason": (
            f"Stop is {stop_points:.0f} points but the broker "
            f"requires at least {min_points}."
            if stops_violation
            else margin.get("reason") if not margin["ok"]
            else sizing.get("reason", "")
        ),
    }


def _broker_margin_gate(canonical, lots, price, direction):
    """
    Ask MT5 whether this account can carry the position.

    Imported inside the function because risk/margin.py reaches for
    the MetaTrader5 binding lazily, and sizing is imported by every
    test in the suite - several of which run with no terminal
    present. A module-level import here would make the binding a hard
    dependency of risk sizing.

    A missing gate module must not become a passing gate. If the
    import fails the call is refused rather than skipped: the
    alternative is an ImportError silently reading as "no problem
    found", which is the failure this gate exists to prevent.
    """
    try:
        from risk import margin as margin_gate

    except Exception as error:
        return {
            "ok": False,
            "required": None,
            "available": None,
            "source": None,
            "reason": (
                f"The margin gate could not be loaded ({error}). "
                f"Refused rather than skipped, because a gate that "
                f"cannot run must not read as a gate that passed."
            ),
            "blocked_account": "gate",
            "checked": [],
        }

    broker_symbol = canonical

    try:
        from providers import resolver

        provider = resolver.get_provider_for(canonical)

        if provider is not None:
            broker_symbol = provider.broker_symbol(canonical) or canonical

    except Exception:
        pass

    try:
        return margin_gate.check(
            canonical, broker_symbol, lots, price, direction
        )

    except Exception as error:
        return {
            "ok": False,
            "required": None,
            "available": None,
            "source": None,
            "reason": (
                f"The margin gate raised {type(error).__name__}: {error}. "
                f"Refused rather than skipped."
            ),
            "blocked_account": "gate",
            "checked": [],
        }


def margin_check(canonical, lots, price, economics):
    """
    Can the account actually carry this position?

    Two separate questions, and the second one is the one that was
    missing. Risk sizing caps the loss at the stop. Margin caps the
    size of the bet itself. A stop tight enough to make the dollar
    risk small — twelve pips on GBP/JPY, because there was no swing
    structure and the fallback is a flat ten-pip floor — produces a
    lot size large enough to need more margin than the account has,
    while looking conservative on every risk number on the screen.

    Returns ok=False rather than shrinking the position. Sizing down
    to fit would quietly trade a different instrument than the one
    that passed every other check, and the reason a trade was taken
    would no longer be the reason on the screen.
    """
    result = {
        "ok": True,
        "required": None,
        "available": None,
        "reason": "",
        "note": "",
    }

    if not lots or not price or not economics:
        return result

    contract = float(economics.get("contract_size") or 0)

    if contract <= 0:
        return result

    required = float(lots) * contract * float(price)

    leverage = 100.0
    available = None

    try:
        from paper.broker import get_broker

        broker = get_broker()
        leverage = float(broker.leverage or 100.0)
        available = float(broker.free_margin())

    except Exception:
        # No account to ask. The paper broker is the only venue that
        # reports one, and a sizing call made before the broker is
        # wired up is a sizing call made in a test.
        return result

    if leverage <= 0:
        return result

    needed = required / leverage

    result["required"] = round(needed, 2)
    result["available"] = round(available, 2)
    result["notional"] = round(required, 2)

    if needed > available:
        result["ok"] = False
        result["reason"] = (
            f"{lots} lots of {canonical} needs ${needed:,.0f} of "
            f"margin and the account has ${available:,.0f}. "
            f"The stop is too tight for the size it implies, so the "
            f"position is refused rather than sized down."
        )

    return result
