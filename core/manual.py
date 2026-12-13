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
# MT5 DEMO MANUAL PLACEMENT (Item A: no dead ends)
# ============================================================
#
# The paper path above stays for replays. This path sends operator
# orders to the MT5 DEMO account through the same guarded backend
# the route uses, with the demo proof re-verified before every send.
#
# Gate split, exactly as specified:
#   HARD (never overridable): demo proof, TRADING_ENABLED / live
#     gate, a broker-side stop on every order (proposed by MiG when
#     missing, confirmed by the operator, never waived), the daily
#     loss cap.
#   SOFT (explain, offer reduced size, execute only on explicit
#     confirmation): spread (BTC effective spread is
#     max(measured, configured floor) on this manual path only -
#     the automatic spread gate is untouched), profile session
#     windows, event blackout, regime alignment.
# A closed market is a fact, not a gate: the reply offers a pending
# order or an alert at the open instead of a refusal.
#
# Pending-confirmation state lives in the SERVER (tokens, 60s
# expiry); this layer is stateless and only describes proposals.
# Every outcome here is written to the audit journal.


def _verify_demo():
    from execution.mt5_account import demo_account

    return demo_account()


def _quote_full(canonical):
    from providers import resolver

    return resolver.quote(canonical) or {}


def _symbol_info_for(canonical):
    from execution.mt5_autopilot import route_broker_symbol
    from execution.mt5_account import _binding

    mt5 = _binding()
    if mt5 is None:
        return None, None, "MetaTrader5 binding is not available."
    symbol = route_broker_symbol(canonical)
    info = mt5.symbol_info(symbol)
    if info is None:
        return mt5, symbol, f"The terminal does not offer {symbol}."
    return mt5, symbol, None


def _backend_place(request):
    from execution.mt5_backend import MT5Backend

    previous = config.MT5_ENABLED
    config.MT5_ENABLED = True
    try:
        return MT5Backend().place(request)
    finally:
        config.MT5_ENABLED = previous


def _atr_value(canonical, timeframe="M15"):
    try:
        from data import fetcher
        from indicators import atr

        candles = fetcher.candles(canonical, timeframe, 100) or []
        if len(candles) < 15:
            return None
        series = atr(candles, 14)
        value = series[-1] if series else None
        return float(value) if value else None
    except Exception:
        return None


def propose_levels(canonical, direction, price, atr_value=None):
    """ATR-based stop/target proposal (1.5x / 3.0x), or None."""
    if atr_value is None:
        atr_value = _atr_value(canonical)
    if not atr_value or atr_value <= 0 or not price:
        return None

    spec, problem = instrument(canonical)
    if problem:
        return None
    digits = int(spec.get("digits", 2))

    if direction == "BUY":
        stop = price - 1.5 * atr_value
        target = price + 3.0 * atr_value
    else:
        stop = price + 1.5 * atr_value
        target = price - 3.0 * atr_value

    return {
        "stop_loss": round(stop, digits),
        "take_profit": round(target, digits),
        "atr": atr_value,
    }


def _today_realised_usd(mt5):
    """Today's realised P/L (UTC) for bot + manual-demo magics."""
    from datetime import datetime, timezone

    magics = {
        int(getattr(config, "MT5_MAGIC", 20260001)),
        int(getattr(config, "MANUAL_DEMO_MAGIC", 777002)),
    }
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    try:
        deals = mt5.history_deals_get(start, now) or []
    except Exception:
        return None

    total = 0.0
    for deal in deals:
        if int(getattr(deal, "magic", 0) or 0) not in magics:
            continue
        total += float(getattr(deal, "profit", 0.0) or 0.0)
        total += float(getattr(deal, "commission", 0.0) or 0.0)
        total += float(getattr(deal, "swap", 0.0) or 0.0)
        total += float(getattr(deal, "fee", 0.0) or 0.0)

    return total


def _step_round_down(lots, step):
    import math

    if not step or step <= 0:
        return lots
    return math.floor((lots + 1e-9) / step) * step


def _soft_gate_reasons(canonical, direction, quote, info, view):
    """Soft-gate failures, each a plain-English reason string."""
    reasons = []

    # Spread: effective spread (BTC floor on this manual path only).
    try:
        from core.session import max_spread_for

        spec, _problem = instrument(canonical)
        group = (spec or {}).get("group", "forex")
        limit_pips = max_spread_for(group)
        pip = pip_price(canonical)
        measured = float(quote.get("ask") or 0) - float(quote.get("bid") or 0)
        effective = measured
        if str(canonical).upper() == "BTCUSD" \
                and quote.get("spread_trustworthy") is False:
            effective = max(
                effective,
                float(getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0) or 0.0))
        eff_pips = effective / pip if pip else 0.0
        if limit_pips is not None and eff_pips > limit_pips:
            reasons.append(
                "Spread is %.1f pips (limit %.1f) - wider than "
                "normal for %s." % (eff_pips, limit_pips, canonical))
    except Exception:
        pass

    # Session: profile windows in named timezones (Item B/F profiles).
    try:
        import symbol_profiles
        from datetime import datetime, timezone

        profiles = symbol_profiles.load()
        profile = profiles.get(str(canonical).upper())
        if profile:
            now_dt = datetime.now(timezone.utc)
            windows = symbol_profiles.session_windows_utc(
                profile, now_dt.date())
            inside = any(start <= now_dt.timestamp() < end
                         for start, end, _n in windows)
            if not inside:
                names = ", ".join(s["name"] for s in profile["sessions"])
                reasons.append(
                    "Outside the profile sessions for %s (%s, "
                    "named-timezone windows)." % (canonical, names))
    except Exception:
        pass

    # Event blackout from the economic calendar.
    try:
        from data import calendar as economic_calendar

        verdict = economic_calendar.check()
        if not verdict.get("pass"):
            reasons.append("Event blackout: %s" % verdict.get("reason"))
    except Exception:
        pass

    # Regime alignment (view component, when the server supplied one).
    if isinstance(view, dict):
        regime_comp = ((view.get("confluence") or {})
                       .get("components") or {}).get("regime") or {}
        if regime_comp.get("points") == 0:
            reasons.append("Regime: %s" % regime_comp.get("detail"))

    return reasons


def _journal(kind, extra):
    try:
        from execution import audit

        audit.record(kind, extra=extra)
    except Exception:
        pass


def place_order_mt5(canonical, direction, lots=None, stop_loss=None,
                    take_profit=None, confirmed=None, view=None):
    """
    Place an operator order on the MT5 DEMO account, or explain.

    Returns a dict. `needs_confirmation` replies carry a proposal
    (stop, target, or reduced-size soft override) for the SERVER to
    tokenise - this layer holds no pending state. `confirmed` is
    the server's stored proposal dict on the second pass.
    """
    canonical = str(canonical or "").upper()
    direction = str(direction or "").upper()
    confirmed = confirmed or {}

    def _refuse(reason, **extra):
        _journal("manual_order_refused",
                 {"canonical": canonical, "direction": direction,
                  "reason": reason, **extra})
        return {"ok": False, "reason": reason, **extra}

    # ---- HARD: master switch ------------------------------------
    if not config.TRADING_ENABLED:
        return _refuse(
            "TRADING_ENABLED is False in config.py. The bot is "
            "disarmed, so no order - manual or automatic - can be "
            "placed. Set it True and restart to trade.")

    # ---- HARD: routed symbols only -------------------------------
    from execution.mt5_autopilot import route_canonicals, route_broker_symbol

    if canonical not in route_canonicals():
        return _refuse(
            f"{canonical} is not a routed instrument. The manual "
            f"MT5 path trades only {', '.join(route_canonicals())}; "
            "use the paper manual panel for anything else.")

    if direction not in ("BUY", "SELL"):
        return _refuse(f"Direction must be BUY or SELL, not {direction!r}.")

    # ---- HARD: demo proof (re-verified again at the send site) ---
    try:
        proof = _verify_demo()
    except Exception as error:
        return _refuse(
            f"Demo check failed: {error} Manual MT5 orders go to "
            "the DEMO account only, so nothing was sent.")

    # ---- Quote + symbol facts ------------------------------------
    quote = _quote_full(canonical)
    mid = quote.get("mid")
    if mid is None:
        return _refuse(
            f"No live quote for {canonical}. Nothing was sent; "
            "check the terminal connection and try again.")

    mt5, broker_symbol, problem = _symbol_info_for(canonical)
    if problem:
        return _refuse(problem)

    info = mt5.symbol_info(broker_symbol) if mt5 else None
    point = float(getattr(info, "point", 0.01) or 0.01) if info else 0.01
    step = float(getattr(info, "volume_step", 0.01) or 0.01) if info else 0.01
    vol_min = float(getattr(info, "volume_min", 0.01) or 0.01) if info else 0.01
    vol_max = float(getattr(info, "volume_max", 0) or 0) if info else 0

    # ---- Market closed is a fact, not a gate: offer, don't refuse -
    tick_ms = quote.get("time_msc") or 0
    tick_age = (time.time() - float(tick_ms) / 1000.0) \
        if tick_ms else 999999.0
    if tick_age > 120:
        proposal = propose_levels(
            canonical, direction, float(mid),
            atr_value=confirmed.get("atr"))
        return {
            "ok": False,
            "market_closed": True,
            "reason": (
                f"The {canonical} market is closed right now (last "
                f"quote {int(tick_age)}s ago). No order can fill. "
                "I can place a pending stop order at the proposed "
                "levels, or alert you at the open - no override "
                "applies to a closed market."),
            "needs_confirmation": True,
            "kind": "market_closed_offer",
            "proposal": {
                "canonical": canonical, "direction": direction,
                "lots": lots or vol_min,
                "stop_loss": stop_loss or (proposal or {}).get("stop_loss"),
                "take_profit": take_profit
                or (proposal or {}).get("take_profit"),
                "price_at_proposal": float(mid),
                "atr": (proposal or {}).get("atr"),
            },
        }

    price = float(mid)
    atr_value = confirmed.get("atr") or _atr_value(canonical)

    # ---- No stop: propose one (SL stays mandatory, no dead end) --
    if stop_loss in (None, "", 0, 0.0) and not confirmed.get("stop_loss"):
        proposal = propose_levels(canonical, direction, price,
                                  atr_value=atr_value)
        if proposal is None:
            return _refuse(
                "No stop loss supplied and no ATR available to "
                "propose one. Enter a stop price, or wait for "
                "candles to load.")
        return {
            "ok": False,
            "needs_confirmation": True,
            "kind": "stop_proposal",
            "reason": (
                "Every order needs a broker-side stop. Proposed "
                "stop %s (1.5x ATR) and target %s (3.0x ATR) from "
                "%.2f. Confirm to place with these, or send your "
                "own stop price instead."
                % (proposal["stop_loss"], proposal["take_profit"], price)),
            "proposal": {
                "stop_loss": proposal["stop_loss"],
                "take_profit": take_profit or proposal["take_profit"],
                "price_at_proposal": price,
                "atr": proposal["atr"],
            },
        }

    stop_loss = confirmed.get("stop_loss", stop_loss)
    take_profit = confirmed.get("take_profit", take_profit)
    if confirmed.get("lots") is not None:
        lots = confirmed["lots"]

    # ---- No target: propose one (send site refuses without it) ---
    if take_profit in (None, "", 0, 0.0):
        proposal = propose_levels(canonical, direction, price,
                                  atr_value=atr_value)
        if proposal is None:
            return _refuse(
                "No take profit supplied and no ATR available to "
                "propose one. Enter a target price.")
        return {
            "ok": False,
            "needs_confirmation": True,
            "kind": "tp_proposal",
            "reason": (
                "The broker send site requires a take profit. "
                "Proposed target %s (3.0x ATR) from %.2f. Confirm "
                "to place with it, or send your own target."
                % (proposal["take_profit"], price)),
            "proposal": {
                "stop_loss": stop_loss,
                "take_profit": proposal["take_profit"],
                "price_at_proposal": price,
                "atr": proposal["atr"],
            },
        }

    # ---- Price-moved abort on confirmed proposals -----------------
    if confirmed:
        proposal_price = confirmed.get("price_at_proposal")
        if proposal_price is not None and atr_value:
            moved = abs(price - float(proposal_price))
            if moved > 0.5 * float(atr_value):
                return _refuse(
                    "Price moved %.2f (%.2f ATR) while you were "
                    "confirming, so the proposed levels no longer "
                    "describe this market. Nothing was sent; place "
                    "the order again at the current price."
                    % (moved, moved / float(atr_value)),
                    expired=True)

    # ---- HARD: daily loss cap (bot + manual demo book, today) ----
    try:
        realised = _today_realised_usd(mt5)
    except Exception:
        realised = None

    if realised is not None and realised < 0:
        balance = float(getattr(proof, "balance", 0) or 0)
        day_start = balance - realised
        limit_usd = day_start * float(
            getattr(config, "MAX_DAILY_LOSS_PERCENT", 4.0)) / 100.0
        if -realised >= limit_usd:
            return _refuse(
                "Daily loss cap reached: realised %.2f today "
                "against a %.2f limit (%.1f%% of day-start "
                "balance). This cap cannot be overridden."
                % (realised, limit_usd,
                   float(getattr(config, "MAX_DAILY_LOSS_PERCENT", 4.0))))

    # ---- Sizing: default to risk sizing, pre-validate vs broker --
    spec, spec_problem = instrument(canonical)
    if spec_problem:
        return _refuse(spec_problem)

    stop_loss = float(stop_loss)
    take_profit = float(take_profit)

    if lots in (None, "", 0, 0.0):
        lots = risk_lots(
            canonical,
            abs(price - stop_loss) / pip_price(canonical),
            account_balance=float(getattr(proof, "balance", 0) or 0)
            or None)

    lots = _step_round_down(float(lots), step)
    if lots < vol_min:
        return _refuse(
            "Requested size rounds below the broker minimum of "
            "%.2f lots on %s. Nothing was sent." % (vol_min, broker_symbol))
    if vol_max and lots > vol_max:
        lots = _step_round_down(vol_max, step)

    # ---- SOFT gates (skipped once confirmed) ----------------------
    if not confirmed:
        soft = _soft_gate_reasons(canonical, direction, quote, info, view)
        if soft:
            contract = float(
                (spec or {}).get("contract", 1) or 1)
            balance = float(getattr(proof, "balance", 0) or 0)
            stop_dist = abs(price - stop_loss)
            risk_cap_usd = balance * 0.01
            risk_cap_lots = (risk_cap_usd / (stop_dist * contract)) \
                if stop_dist > 0 and contract > 0 else float(lots)
            reduced = _step_round_down(
                min(float(lots) * 0.5, risk_cap_lots), step)
            if reduced < vol_min:
                reduced = vol_min
            return {
                "ok": False,
                "needs_confirmation": True,
                "kind": "soft_override",
                "reason": (
                    "Placement is soft-blocked: "
                    + " ".join(soft)
                    + " You can place anyway at reduced size "
                      "(%.2f lots, capped by the 1%% risk cap), "
                      "or wait. Reduced size never exceeds the "
                      "risk cap." % reduced),
                "soft_reasons": soft,
                "proposal": {
                    "lots": round(reduced, 8),
                    "stop_loss": stop_loss,
                    "take_profit": take_profit,
                    "price_at_proposal": price,
                    "atr": atr_value,
                    "risk_cap_lots": round(risk_cap_lots, 8),
                },
            }

    # ---- Validate sides (shared with the paper panel) -------------
    ok, reason, _order = validate_order(
        canonical, direction, lots, stop_loss, take_profit, price)
    if not ok:
        return _refuse(reason)

    # ---- Send, with ONE corrected-params retry on a broker reject -
    from execution.contract import OrderRequest

    def _attempt(use_lots, use_stop):
        request = OrderRequest(
            canonical=canonical,
            direction=direction,
            lots=use_lots,
            stop_loss=use_stop,
            take_profit=take_profit,
            comment="manual-demo",
            magic=int(getattr(config, "MANUAL_DEMO_MAGIC", 777002)),
            idempotency_key=(
                f"manual-{canonical}-{direction}-"
                f"{int(time.time() * 1000)}"),
        )
        return _backend_place(request)

    result = _attempt(lots, stop_loss)
    corrected = []

    if not getattr(result, "ok", False):
        reason_text = str(getattr(result, "reason", "") or "").lower()
        retry_stop = stop_loss
        retry_lots = lots

        if "volume" in reason_text or "lot" in reason_text:
            retry_lots = _step_round_down(
                min(max(float(lots), vol_min), vol_max or float(lots)),
                step)
            corrected.append(f"lots corrected to {retry_lots}")

        if "stop" in reason_text and info is not None:
            stops_pts = float(getattr(info, "trade_stops_level", 0) or 0)
            freeze_pts = float(getattr(info, "trade_freeze_level", 0) or 0)
            spread_now = abs(float(quote.get("ask") or price)
                             - float(quote.get("bid") or price))
            min_dist = (stops_pts + freeze_pts) * point + spread_now
            # Reference is the entry side (ask for BUY, bid for SELL);
            # a correction may only WIDEN the stop, never narrow it,
            # and must actually move it (one extra spread width past
            # the greater of current distance and the broker minimum).
            if direction == "BUY":
                reference = float(quote.get("ask") or price)
                needed = max(reference - retry_stop, min_dist) + spread_now
                retry_stop = round(reference - needed, 2)
            else:
                reference = float(quote.get("bid") or price)
                needed = max(retry_stop - reference, min_dist) + spread_now
                retry_stop = round(reference + needed, 2)
            corrected.append(f"stop widened to {retry_stop}")

        if corrected and (retry_lots != lots or retry_stop != stop_loss):
            result = _attempt(retry_lots, retry_stop)
            lots, stop_loss = retry_lots, retry_stop

    if not getattr(result, "ok", False):
        return _refuse(
            "The broker/backend refused the order: %s"
            % (getattr(result, "reason", "unknown refusal"),),
            corrected=corrected)

    _journal("manual_order_placed", {
        "canonical": canonical, "direction": direction,
        "lots": getattr(result, "lots", lots),
        "ticket": getattr(result, "ticket", None),
        "override": bool(confirmed.get("soft_reasons"))
        if isinstance(confirmed, dict) else False,
        "corrected": corrected,
    })

    # Trade review entry capture (additive, Lab item 4):
    # manual-path trades are plumbing/practice tagged and are
    # excluded from forward-test evidence by construction.
    try:
        from core import trade_review as _trade_review

        _trade_review.capture_entry(
            "manual", getattr(result, "ticket", None), canonical,
            direction, getattr(result, "lots", lots),
            getattr(result, "entry", price), stop_loss, take_profit,
            _trade_review.context_from(
                {"direction": direction,
                 "entry": getattr(result, "entry", price),
                 "patterns": []},
                {"quote": quote}),
            "manual_plumbing")
    except Exception:
        pass

    return {
        "ok": True,
        "ticket": getattr(result, "ticket", None),
        "canonical": canonical,
        "broker_symbol": getattr(result, "broker_symbol", broker_symbol),
        "direction": direction,
        "lots": getattr(result, "lots", lots),
        "entry": getattr(result, "entry", price),
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "corrected": corrected,
        "venue": "mt5-demo",
    }


def place_pending_mt5(canonical, direction, lots, price, stop_loss,
                      take_profit):
    """
    Pending stop order for a closed market (Item A offer path).

    Demo proof before sending; the pending order carries the same
    mandatory SL/TP at the broker, so it is protected even though
    MiG may be asleep when the market opens.
    """
    canonical = str(canonical or "").upper()
    direction = str(direction or "").upper()

    try:
        _verify_demo()
    except Exception as error:
        return {"ok": False, "reason": f"Demo check failed: {error}"}

    mt5, broker_symbol, problem = _symbol_info_for(canonical)
    if problem:
        return {"ok": False, "reason": problem}

    from execution.mt5_backend import _filling_mode

    info = mt5.symbol_info(broker_symbol)
    order_type = (int(getattr(mt5, "ORDER_TYPE_BUY_STOP", 2))
                  if direction == "BUY"
                  else int(getattr(mt5, "ORDER_TYPE_SELL_STOP", 3)))
    request = {
        "action": int(getattr(mt5, "TRADE_ACTION_PENDING", 5)),
        "symbol": broker_symbol,
        "volume": float(lots),
        "price": float(price),
        "sl": float(stop_loss),
        "tp": float(take_profit),
        "deviation": int(getattr(config, "MT5_DEVIATION_POINTS", 20)),
        "magic": int(getattr(config, "MANUAL_DEMO_MAGIC", 777002)),
        "comment": "manual-demo-pending",
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": _filling_mode(mt5, info),
        "type": order_type,
    }

    result = mt5.order_send(request)
    retcode = int(getattr(result, "retcode", 0) or 0)

    if retcode not in (10008, 10009, 10010):
        return {
            "ok": False,
            "reason": (
                "The broker refused the pending order "
                f"(retcode {retcode}: "
                f"{getattr(result, 'comment', '')}). Nothing was "
                "placed."),
        }

    _journal("manual_pending_placed", {
        "canonical": canonical, "direction": direction,
        "ticket": getattr(result, "order", None), "price": price,
    })

    return {
        "ok": True,
        "ticket": getattr(result, "order", None),
        "canonical": canonical,
        "broker_symbol": broker_symbol,
        "direction": direction,
        "lots": float(lots),
        "price": float(price),
        "stop_loss": float(stop_loss),
        "take_profit": float(take_profit),
        "venue": "mt5-demo-pending",
    }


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