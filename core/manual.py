"""
Manual Trading
==============

Placing a trade by hand from the dashboard, with a stop loss and a
take profit, without waiting for the bot to find a signal.

Why this exists
---------------
The bot's automatic mode only acts when its own rules fire. That is
correct for the machine, but it means you cannot act on a setup you
can see and it cannot. If you are watching a chart and something is
obviously there, you should be able to take it.

Every manual order goes through exactly the same safety gate as an
automatic one. Arming the bot is what permits trading, manual or
automatic. There is no second, easier path, because a dashboard
button that bypasses the risk checks is a dashboard button that will
eventually lose you money at 3am.

Sizing
------
Lots default to the same risk-based sizing the automatic path uses,
so a manual trade is sized by the same rules. You can override it,
but the override is recorded on the position so you can later see
whether your manual sizing was the problem.

Validation is deliberately strict and says why. A stop loss above the
entry on a buy is rejected with an explanation rather than silently
corrected, because a silently corrected trade is a trade you did not
mean to place.
"""

import time

import config

from core import guard
from paper.broker import OPERATOR, get_broker


# ============================================================
# HELPERS
# ============================================================

def instrument(canonical):
    """
    The instrument spec, or an explanation of why there isn't one.

    An unknown canonical here means the user typed or selected
    something that does not exist, which is a different problem from
    an instrument that exists but has no data.
    """
    spec = config.INSTRUMENTS.get(canonical)

    if spec is None:
        return None, (
            f"{canonical} is not a configured instrument."
        )

    if not spec.get("enabled", True):
        return None, f"{spec.get('label', canonical)} is disabled in config."

    return spec, None


def pip_price(canonical):
    """Price of one pip for this instrument."""
    spec = config.INSTRUMENTS.get(canonical) or {}

    return spec.get("pip", 0.0001)


def risk_lots(canonical, stop_pips, account_balance=None):
    """
    Position size from the configured risk per trade.

    The same calculation the automatic path uses, so manual trades
    are not accidentally sized differently by hand.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}

    pip_value = spec.get("pip_value", 10.0)

    if not pip_value or not stop_pips or stop_pips <= 0:
        return 0.0

    broker = get_broker()
    balance = (
        account_balance
        if account_balance is not None
        else broker.balance
    )

    risk_amount = balance * (config.RISK_PER_TRADE_PERCENT / 100.0)

    lots = risk_amount / (stop_pips * pip_value)

    return round(
        max(config.FALLBACK_MIN_LOT, min(config.FALLBACK_MAX_LOT, lots)),
        2,
    )


def quote_for(canonical):
    """
    Current price for an instrument, from wherever the bot is
    already getting it.

    Reuses the normal fetch path rather than a second one, so the
    price a manual order fills at is the same price the chart is
    showing. Two price sources would mean the order fills somewhere
    the user cannot see.
    """
    from providers import resolver

    try:
        quote = resolver.quote(canonical)
    except Exception as error:
        return None, None, str(error)

    if not quote:
        return None, None, (
            f"No live quote for {canonical}. This usually means no "
            "data source is configured for it yet."
        )

    return quote.get("mid"), quote.get("digits"), None


# ============================================================
# VALIDATION
# ============================================================

def validate_order(canonical, direction, lots, stop_loss, take_profit,
                   price):
    """
    Check an order before it is placed.

    Returns (ok, reason, normalised). Every failure states what is
    wrong, because "order rejected" with no explanation is the kind
    of thing that makes people assume the button is broken.

    Also normalises: lots rounded to 2dp, prices rounded to the
    instrument's digits. Passing unrounded values through would put
    a 1.1049999999999997 into a position record.
    """
    spec, problem = instrument(canonical)

    if problem:
        return False, problem, None

    if direction not in ("BUY", "SELL"):
        return False, (
            f"Direction must be BUY or SELL, not {direction!r}."
        ), None

    digits = int(spec.get("digits", 2))

    try:
        lots = float(lots)
    except (TypeError, ValueError):
        return False, "Lots must be a number.", None

    if lots < config.FALLBACK_MIN_LOT:
        return False, (
            f"Lots must be at least {config.FALLBACK_MIN_LOT}. "
            f"You entered {lots}."
        ), None

    if lots > config.FALLBACK_MAX_LOT:
        return False, (
            f"Lots must not exceed {config.FALLBACK_MAX_LOT}. "
            f"You entered {lots}."
        ), None

    if price is None:
        return False, "No live price available for this instrument.", None

    # A stop loss is not optional. This is the single most important
    # rule in the file, and it is enforced here rather than trusted
    # to the client, because the client is a browser and browsers
    # are not a safety mechanism.
    if stop_loss in (None, "", 0, 0.0):
        return False, (
            "A stop loss is required. Every position must have one."
        ), None

    try:
        stop_loss = float(stop_loss)
    except (TypeError, ValueError):
        return False, "Stop loss must be a number.", None

    pip = spec.get("pip", 0.0001)

    # The stop must be on the losing side. A buy stopped above the
    # entry is not a tight stop, it is an instant loss.
    if direction == "BUY" and stop_loss >= price:
        return False, (
            f"A BUY stop must sit below the entry. Entry is "
            f"{price:.{digits}f}, your stop is {stop_loss:.{digits}f}."
        ), None

    if direction == "SELL" and stop_loss <= price:
        return False, (
            f"A SELL stop must sit above the entry. Entry is "
            f"{price:.{digits}f}, your stop is {stop_loss:.{digits}f}."
        ), None

    stop_distance = abs(price - stop_loss)

    if stop_distance < pip:
        return False, (
            f"The stop is less than one pip from the entry. Spread "
            f"and slippage would close this before it moves."
        ), None

    # A take profit is different from a stop loss. The stop is
    # mandatory everywhere (hard rule, no exceptions). A missing
    # target is warned about, not blocked, at THIS layer: the MT5
    # manual flow proposes an ATR target and requires confirmation
    # before sending (the broker send site still refuses a missing
    # target), while the paper manual panel may open stop-only
    # positions deliberately. Silently refusing here was a dead
    # end with no offered fix.
    warning = None
    reward_risk = None

    if take_profit in (None, "", 0, 0.0):
        take_profit = None
        warning = (
            "No take profit set. In the MT5 manual flow MiG will "
            "propose an ATR target (3x ATR) for confirmation before "
            "sending; a stop-only paper position relies on the stop "
            "alone for its exit."
        )

    else:
        try:
            take_profit = float(take_profit)
        except (TypeError, ValueError):
            return False, "Take profit must be a number.", None

        if direction == "BUY" and take_profit <= price:
            return False, (
                f"A BUY take profit must sit above the entry. Entry is "
                f"{price:.{digits}f}, your target is "
                f"{take_profit:.{digits}f}."
            ), None

        if direction == "SELL" and take_profit >= price:
            return False, (
                f"A SELL take profit must sit below the entry. Entry "
                f"is {price:.{digits}f}, your target is "
                f"{take_profit:.{digits}f}."
            ), None

    if take_profit:
        reward_risk = abs(take_profit - price) / stop_distance

        if reward_risk < config.MIN_REWARD_RISK:
            warning = (
                f"Reward:risk is {reward_risk:.2f}, below the "
                f"{config.MIN_REWARD_RISK} the bot normally requires. "
                "Placed anyway because you asked for it manually."
            )

    normalised = {
        "canonical": canonical,
        "direction": direction,
        "lots": round(lots, 2),
        "stop_loss": round(stop_loss, digits),
        "take_profit": round(take_profit, digits) if take_profit else None,
        "stop_pips": round(stop_distance / pip, 1),
        "risk_pips": round(stop_distance / pip, 1),
        "reward_risk": round(reward_risk, 2) if reward_risk else None,
        "risk_amount": round(
            lots * stop_distance / pip * spec.get("pip_value", 10.0), 2
        ),
        "digits": digits,
        "warning": warning,
    }

    return True, None, normalised


# ============================================================
# PLACEMENT
# ============================================================

def place_order(canonical, direction, lots=None, stop_loss=None,
                take_profit=None, stop_pips=None, note="MANUAL",
                use_risk_sizing=True):
    """
    Place one manual position.

    When stop_pips is given instead of an absolute stop loss, the stop
    is derived from the current price. That is how people actually
    think about a trade: "30 pips of risk", not "stop at 1.08412".
    Both are offered because both are legitimate, and converting
    between them by hand invites arithmetic mistakes.
    """
    # ---- Safety gates. Same gate as the automatic path. ----
    if not config.TRADING_ENABLED:
        return {
            "ok": False,
            "reason": (
                "TRADING_ENABLED is False in config.py. The bot boots "
                "disarmed on purpose. Set it to True and restart to "
                "allow any order, manual or automatic."
            ),
        }

    try:
        guard.require_trading_permission()
    except Exception as error:
        return {
            "ok": False,
            "reason": str(error),
        }

    spec, problem = instrument(canonical)

    if problem:
        return {"ok": False, "reason": problem}

    price, digits, problem = quote_for(canonical)

    if problem:
        return {"ok": False, "reason": problem}

    # ---- Absolute or pip-derived stop ----
    if stop_loss in (None, "", 0, 0.0) and stop_pips:
        try:
            stop_pips = float(stop_pips)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "Stop pips must be a number."}

        pip = spec.get("pip", 0.0001)

        if stop_pips <= 0:
            return {
                "ok": False,
                "reason": "Stop pips must be greater than zero.",
            }

        distance = stop_pips * pip

        stop_loss = (
            price - distance if direction == "BUY" else price + distance
        )

    # ---- Risk-based sizing ----
    if lots in (None, "", 0, 0.0):
        if not use_risk_sizing:
            return {
                "ok": False,
                "reason": "Enter a lot size, or enable risk sizing.",
            }

        pip = spec.get("pip", 0.0001)
        pip_distance = abs(price - float(stop_loss or 0)) / pip

        lots = risk_lots(canonical, pip_distance)

        if not lots:
            return {
                "ok": False,
                "reason": (
                    "Could not size this trade from the account "
                    "balance. Enter a lot size manually."
                ),
            }

    # ---- Validate ----
    ok, reason, order = validate_order(
        canonical, direction, lots, stop_loss, take_profit, price
    )

    if not ok:
        return {"ok": False, "reason": reason}

    # ---- Place ----
    broker = get_broker()

    position = broker.open_position(
        canonical=order["canonical"],
        direction=order["direction"],
        lots=order["lots"],
        mid_price=price,
        stop_loss=order["stop_loss"],
        take_profit=order["take_profit"],
        pattern_names=["MANUAL"],
        signal_id=f"MANUAL-{int(time.time())}",
        # Everything entering through this function is a human decision
        # from the dashboard, so it is tagged "manual" here rather than
        # being inferred later. Inferring it from the note or the
        # signal_id would work right up until someone edits a note.
        origin="manual",
    )

    result = {
        "ok": True,
        "ticket": position.ticket,
        "canonical": canonical,
        "label": spec.get("label", canonical),
        "direction": order["direction"],
        "lots": order["lots"],
        "entry": position.entry,
        "stop_loss": position.stop_loss,
        "take_profit": position.take_profit,
        "risk_pips": order["risk_pips"],
        "reward_risk": order["reward_risk"],
        "risk_amount": order["risk_amount"],
        "dry_run": bool(config.DRY_RUN),
        "note": note,
    }

    if order.get("warning"):
        result["warning"] = order["warning"]

    return result


def close_position(ticket, reason="HUMAN CLOSE"):
    """
    Close one manually-placed position.

    Shares the outcome-recording path with automatic positions, so a
    manual trade still counts towards the performance statistics and
    still informs the learning weights. Otherwise the learning layer
    would only ever learn from trades it placed itself, which is a
    quieter version of the same bias.

    `reason` says WHAT was done; `closed_by` says WHO, and this path is
    a person at the dashboard.
    """
    # Deliberately NOT gated on TRADING_ENABLED. Arming governs opening
    # risk, not reducing it. Gating closes here meant the kill switch
    # stranded open positions: the moment a user most wanted to flatten
    # was the moment the dashboard refused.

    from core import signals as signal_engine

    # Delegated rather than duplicated, so a manual close records its
    # outcome, notifies the risk governor and invalidates the
    # learning weights exactly as an automatic close does.
    #
    # The reason is PASSED THROUGH. This function has always accepted a
    # `reason` and then dropped it on the floor, calling
    # close_position(ticket) with nothing - and close_position used to
    # hardcode "MANUAL" in any case. A caller could say "this was a
    # risk-off flatten" and the record would not have shown it.
    #
    # closed_by is OPERATOR because this is the path a person drives
    # from the dashboard. That is the fact the record was missing.
    return signal_engine.close_position(
        ticket, reason=reason, closed_by=OPERATOR,
    )


# ============================================================
# ACCOUNT MATH, SHOWN IN THE PANEL
# ============================================================

def panel_state(canonical):
    """
    Everything the manual trading panel needs to render itself.

    Pip value, leverage-style sizing facts, current price, and the
    lot size the configured risk would produce. Computing this on the
    server keeps the arithmetic in one place, since the browser would
    otherwise be duplicating pip values and contract sizes that
    already exist in config.
    """
    spec, problem = instrument(canonical)

    if problem:
        return {"ok": False, "reason": problem}

    price, digits, problem = quote_for(canonical)

    if problem:
        return {
            "ok": False,
            "reason": problem,
            "canonical": canonical,
            "label": spec.get("label", canonical),
        }

    pip = spec.get("pip", 0.0001)
    pip_value = spec.get("pip_value", 10.0)
    broker = get_broker()

    # A ladder of stop distances with the lots each one implies,
    # which is the thing people actually want to see: what happens
    # to size and risk as the stop moves. Both stop prices are given
    # because which side the stop sits on depends on direction, and
    # showing only one invites a sign error.
    ladder = []

    for pips in (5, 10, 15, 20, 30, 40, 50):
        lots = risk_lots(canonical, pips)

        ladder.append({
            "pips": pips,
            "lots": lots,
            "risk": round(lots * pips * pip_value, 2),
            "buy_stop": round(price - pips * pip, digits),
            "sell_stop": round(price + pips * pip, digits),
        })

    return {
        "ok": True,
        "canonical": canonical,
        "label": spec.get("label", canonical),
        "price": price,
        "digits": digits,
        "pip": pip,
        "pip_size": digits,
        "pip_value": pip_value,
        "contract": spec.get("contract"),
        "spread_pips": spec.get("spread_pips"),
        "group": spec.get("group"),
        "balance": broker.balance,
        "equity": broker.equity,
        "risk_percent": config.RISK_PER_TRADE_PERCENT,
        "min_lot": config.FALLBACK_MIN_LOT,
        "min_rr": config.MIN_REWARD_RISK,
        "lot_ladder": ladder,
        "lot_step": 0.01,
    }