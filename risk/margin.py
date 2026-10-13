"""
Risk - Broker Margin Gate
=========================

Can this account actually carry this position?

Why this exists separately from risk sizing
-------------------------------------------

Risk sizing answers "how much can I lose if the stop is hit". Margin
answers a different question: "how much money must the broker hold
against this bet". Both matter, and a strategy can answer the first
correctly while being unable to answer the second at all.

A worked example from this codebase's own history: risk sizing produced
a 0.72 lot GBP/JPY sell whose twelve-pip stop made the dollar risk look
small, so the size came out large. That was $15,033,816 of notional and
$150,338 of margin on a $10,000 account. Every risk number on the
screen read conservatively while the position was unplaceable.

There was already a margin check in risk/sizing.py. It computed margin
itself:

    lots * contract_size * price / leverage

and took the leverage from the **paper broker**, which is hardcoded to
100. The account this bot trades is on **1:500**. So the local figure
was five times too high - the check was not merely approximate, it was
optimistic by exactly the ratio of the two leverages, which is the one
ratio that matters most.

Three sources, in order of preference
-------------------------------------

    1. MT5's own order_calc_margin()
       The broker's number, for the broker's account. Preferred.

    2. MT5-reported figures, computed here
       When (1) cannot be reached - the call failed, the terminal is
       closed, the build's signature differs - but the account's real
       leverage and the symbol's real contract size are readable.
       Still MT5's numbers; only the division is ours.

    3. Nothing
       No leverage, no contract size, no broker calculation. The trade
       is refused.

Failing closed
--------------

If the margin requirement cannot be established, the trade is refused.
A gate that reports "allowed" when it could not measure is not a gate.
The only safe reading of an unknown requirement is that it might be
unaffordable.

Why a fallback exists at all
----------------------------

Measured on the Exness demo used here, MT5's own calculation agrees
exactly with leverage and contract size divided out by hand:

    lots     order_calc_margin     4195.09 * 100 / 500
    0.01            8.39                        8.39
    0.20          167.81                      167.81

So the two paths corroborate each other on this account, and the
broker's figure is preferred because it will also account for margin
mode, symbol class and hedging rules that arithmetic cannot.

The fallback earns its place on the grounds that the calculation is a
function call that can fail - a closed terminal, a symbol that has
just stopped trading, a build whose signature differs. Without a
fallback those moments would have to be either a hard stop or a
silent pass, and this gate is written to refuse rather than assume.

The order of preference is therefore: the broker's own calculation,
then a calculation built from the leverage and contract size MT5
actually reports, and a refusal when neither is available. What is
never allowed is guessing a leverage, and the version this replaces
guessed 100 on an account running 500.

A correction worth recording, because it nearly became a permanent
excuse: this gate was first written on the belief that
order_calc_margin was unimplemented on trial accounts, and a fallback
was justified on that ground. The belief was wrong. The binding takes
four arguments and returns the margin; the earlier code passed five
and read the resulting None as a refusal by the broker. "The broker
will not calculate this for us" was a bug wearing the shape of a fact
about the account, and it is recorded here so it is not reintroduced.

Configuration
-------------

    MARGIN_GATE_ENABLED
        Off only to disable a gate, never to work around a refusal.

    MARGIN_GATE_SOURCE
        "auto"     broker calculation, then MT5-reported figures
        "broker"   broker calculation only; refuse without it
        "mt5"      MT5-reported figures only, no broker call

    MARGIN_GATE_SOURCES
        Which accounts must be able to carry the position. Both by
        default: the MT5 demo account and the paper account. A
        position the simulation cannot fund is a fiction.
"""

import math

import config


# ============================================================
# MT5 ACCESS
# ============================================================
#
# Resolved lazily and cached. Tests replace these names to run the
# whole suite with no terminal present, which is the point: the gate
# has to be provable without a broker.

def _mt5():
    """
    The MetaTrader5 module, connected, or None.

    Initialises on demand. Without this the gate silently read every
    real account as empty: account_info() returns None on an
    uninitialised binding, the leverage came back unreadable, and
    every order was refused for want of a figure the terminal was
    perfectly able to supply. A gate that fails closed because it
    asked badly is still a gate nobody trusts.

    Harmless when something else has already connected - the call is
    idempotent - which is the normal case, since the resolver
    connects at startup.
    """
    try:
        import MetaTrader5 as module

    except Exception:
        return None

    try:
        if module.terminal_info() is None:
            module.initialize()

    except Exception:
        # Not fatal. The individual readers below return None on
        # failure and the gate refuses, which is the correct outcome
        # for a terminal that will not answer.
        pass

    return module


def _broker_calculate(mt5_module, action, symbol, volume, price):
    """
    MT5's own calculation.

    Returns the margin, or None.

    Build 6231, verified on this terminal against leverage and
    contract size divided out by hand:

        order_calc_margin(action, symbol, volume, price)
            returns the margin as a float, or None on failure

        0.01 ->    8.39     4195.09 * 100 / 500 =    8.39
        0.20 ->  167.81     4195.09 * 100 / 500 =  167.81

    Older builds are documented as taking a fifth out-parameter and
    returning a success flag. That form is deliberately not attempted
    here. Python cannot write a new value back through a float handed
    to it, so such a call could only ever be read as a refusal -
    untestable, and indistinguishable from the broker genuinely
    declining to answer. That is the exact shape of the bug this gate
    was written after, and the cheapest way to be sure of not
    repeating it is not to write the branch.

    A caller on a different build therefore gets the fallback to
    MT5's reported figures, or an explicit refusal. Never a guess.

    A TypeError is a signature mismatch and counts as no answer, not
    as an error to propagate.
    """
    try:
        value = mt5_module.order_calc_margin(
            action, symbol, volume, float(price)
        )

    except Exception:
        return None

    # isinstance(True, int) is True in Python, so a build returning a
    # success flag would otherwise be read as a margin of 1.00.
    if isinstance(value, bool):
        return None

    if not isinstance(value, (int, float)):
        return None

    number = float(value)

    return number if number > 0 else None


def _account_free_margin(mt5_module):
    """Free margin on the MT5 account, or None."""
    try:
        info = mt5_module.account_info()

    except Exception:
        return None

    if info is None:
        return None

    value = getattr(info, "margin_free", None)

    if value is None:
        return None

    try:
        return float(value)

    except (TypeError, ValueError):
        return None


def _account_leverage(mt5_module):
    """
    The account's real leverage, or None.

    Finiteness is checked, not just positivity. An infinite leverage
    divides any notional to 0.00, which makes every position on the
    account look free and clears every trade - the failure mode of a
    gate is not always a refusal, and a number that cannot exist is
    the one value guaranteed to produce that.
    """
    try:
        info = mt5_module.account_info()

    except Exception:
        return None

    if info is None:
        return None

    value = getattr(info, "leverage", None)

    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number if number > 0 else None


def _symbol_contract_size(mt5_module, symbol):
    """The symbol's real contract size, or None."""
    try:
        info = mt5_module.symbol_info(symbol)

    except Exception:
        return None

    if info is None:
        return None

    try:
        number = float(getattr(info, "trade_contract_size", 0) or 0)

    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number if number > 0 else None


# ============================================================
# THE CHECK
# ============================================================

def margin_requirement(symbol, volume, price, direction="BUY",
                       mt5_module=None, source=None):
    """
    What margin does this position need, and who says so?

    Returns a dict. `ok` is False whenever the requirement could not
    be established - that is the whole fail-closed contract, so it is
    reported as `ok: False` with a reason rather than as a separate
    flag nobody checks.

        ok          True only when a requirement was established
        required    margin needed
        available   margin free on that account
        notional    lots * contract * price
        source      "broker", "mt5_figures" or None
        basis       how it was arrived at, in words
        reason      why it was refused
    """
    preferred = (source or config.MARGIN_GATE_SOURCE or "auto").lower()

    result = {
        "ok": False,
        "required": None,
        "available": None,
        "notional": None,
        "source": None,
        "basis": "",
        "reason": "",
        "leverage": None,
        "contract_size": None,
    }

    try:
        volume = float(volume)
        price = float(price)

    except (TypeError, ValueError):
        result["reason"] = (
            "Margin could not be checked: the lot size or price was "
            "not a number."
        )

        return result

    if not math.isfinite(volume) or not math.isfinite(price):
        # NaN and infinity reach here as floats because
        # float("nan") parses cleanly. Left alone they are caught
        # only by accident: every comparison against NaN is False,
        # so `required <= available` would return False and the
        # trade would be refused - correct, but for a reason nobody
        # wrote down, and it would break the moment the comparison
        # were reordered. Infinity passes every positivity test and
        # then produces an infinite requirement.
        #
        # Refused explicitly, with the actual values named, so a
        # reader can tell a bad input from a small account.
        result["reason"] = (
            f"Margin could not be checked: {volume!r} lots at "
            f"{price!r} contains a value that is not a real number "
            f"(NaN or infinity). Refused rather than guessed."
        )

        return result

    if volume <= 0 or price <= 0:
        # Nothing to margin, rather than a refusal.

        # A zero-lot or zero-price order is not a position. Whatever
        # produced it has already been refused by sizing, and the
        # broker would reject it regardless of margin. Reporting a
        # margin refusal here would replace the actual reason on the
        # screen - the one that explains why no trade is happening -
        # with a confusing one, while making nothing safer.
        result["ok"] = True
        result["source"] = "nothing_to_margin"
        result["basis"] = (
            f"{volume:g} lots at {price:g} is not a position, so there "
            f"is no margin to check. Whatever produced it has already "
            f"been refused."
        )

        return result

    module = mt5_module if mt5_module is not None else _mt5()

    if module is None:
        result["reason"] = (
            "Margin could not be checked because the MetaTrader5 "
            "binding is unavailable, so no leverage, no contract size "
            "and no broker calculation. Refused rather than guessed."
        )

        return result

    action = (
        getattr(module, "ORDER_TYPE_BUY", 0)
        if str(direction).upper() == "BUY"
        else getattr(module, "ORDER_TYPE_SELL", 1)
    )

    # ---- 1. the broker's own arithmetic -------------------------
    #
    # Preferred even when a fallback would do. It accounts for the
    # account's margin mode, symbol class and any hedging rules in a
    # way notional/leverage cannot.
    if preferred in ("auto", "broker"):
        calculated = _broker_calculate(
            module, action, symbol, volume, price
        )

        if calculated is not None:
            result["required"] = round(calculated, 2)
            result["source"] = "broker"
            result["basis"] = (
                "MT5's own order_calc_margin() for this account."
            )

        elif preferred == "broker":
            result["reason"] = (
                "MT5 could not calculate the margin for this order, "
                "and the gate is set to require the broker's own "
                "figure. Refused rather than approximated."
            )

            return result

    # ---- 2. figures MT5 reports, arithmetic done here ----------
    #
    # Used when the broker calculation is unavailable. Still the
    # broker's numbers - the account's real leverage and the symbol's
    # real contract size - with only the division done locally.
    if result["source"] is None:
        if preferred in ("auto", "mt5"):
            leverage = _account_leverage(module)
            contract = _symbol_contract_size(module, symbol)

            result["leverage"] = leverage
            result["contract_size"] = contract

            if leverage and contract:
                notional = volume * contract * price

                result["required"] = round(notional / leverage, 2)
                result["notional"] = round(notional, 2)
                result["source"] = "mt5_figures"
                result["basis"] = (
                    f"Computed from figures MT5 reports: "
                    f"{leverage:g}:1 leverage and a contract size of "
                    f"{contract:g}. The broker's own "
                    f"order_calc_margin() returned nothing on this "
                    f"account, so the division is done here. No "
                    f"leverage is assumed."
                )

    # ---- 3. nothing ------------------------------------------
    if result["source"] is None:
        result["reason"] = (
            "Margin could not be established: MT5's own calculation "
            "returned nothing and the account's leverage or the "
            "symbol's contract size was unreadable. Refused rather "
            "than guessed, because a guessed leverage is exactly how "
            "a position five times larger than the account supports "
            "gets approved."
        )

        return result

    result["available"] = _account_free_margin(module)

    if result["available"] is not None and (
        not math.isfinite(result["available"])
        or result["available"] < 0
    ):
        # A negative or infinite free margin means the account
        # reading is wrong, not that the account is broke. Comparing
        # a requirement against it would produce a confident,
        # meaningless answer - most likely "insufficient margin",
        # which would block every trade for the wrong stated reason.
        #
        # The unusable figure is withheld rather than reported,
        # because a caller that reads `available` for a display or a
        # log would otherwise carry "inf dollars free" forward as
        # though it were an account balance.
        reported = result["available"]

        result["available"] = None
        result["ok"] = False
        result["reason"] = (
            f"The account reports {reported!r} of free margin, which is "
            f"not a possible balance. The margin reading is "
            f"untrustworthy, so it is refused rather than compared "
            f"against anything."
        )

        return result

    if result["available"] is not None:
        result["ok"] = result["required"] <= result["available"]

        if not result["ok"]:
            result["reason"] = (
                f"{volume:g} lots of {symbol} needs "
                f"${result['required']:,.2f} of margin and the account "
                f"has ${result['available']:,.2f} free. Refused rather "
                f"than sized down, because a smaller position is a "
                f"different trade from the one that was checked."
            )

    return result


def check(canonical, broker_symbol, volume, price, direction="BUY",
          mt5_module=None, sources=None):
    """
    The gate. Every account named in MARGIN_GATE_SOURCES must be able
    to carry the position.

    A paper position the simulated account cannot fund is a fiction
    that reports profit, so the paper account is checked as well as
    the broker's.
    """
    if not config.MARGIN_GATE_ENABLED:
        return {
            "ok": True,
            "required": None,
            "available": None,
            "source": None,
            "basis": "MARGIN_GATE_ENABLED is False.",
            "reason": "",
            "checked": [],
        }

    wanted = sources if sources is not None else (
        config.MARGIN_GATE_SOURCES
    )

    if isinstance(wanted, str):
        wanted = [wanted]

    wanted = [str(name).lower() for name in (wanted or [])]

    checked = []

    # ---- the broker account ------------------------------------
    if "mt5" in wanted:
        requirement = margin_requirement(
            broker_symbol, volume, price, direction,
            mt5_module=mt5_module,
        )

        checked.append(("mt5", requirement))

        if not requirement["ok"]:
            return _verdict(canonical, volume, price, "mt5",
                            requirement, checked)

    # ---- the paper account -------------------------------------
    if "paper" in wanted:
        paper = _paper_margin(canonical, volume, price)

        checked.append(("paper", paper))

        if not paper["ok"]:
            return _verdict(canonical, volume, price, "paper",
                            paper, checked)

    if not checked:
        return {
            "ok": True,
            "required": None,
            "available": None,
            "source": None,
            "basis": (
                "MARGIN_GATE_SOURCES named no account, so nothing was "
                "checked."
            ),
            "reason": "",
            "checked": [],
        }

    primary = checked[0][1]

    return {
        "ok": True,
        "required": primary.get("required"),
        "available": primary.get("available"),
        "source": primary.get("source"),
        "basis": primary.get("basis", ""),
        "reason": "",
        "checked": [
            {"account": name, "ok": row["ok"],
             "required": row.get("required"),
             "available": row.get("available"),
             "source": row.get("source")}
            for name, row in checked
        ],
    }


def _verdict(canonical, volume, price, account, requirement, checked):
    return {
        "ok": False,
        "required": requirement.get("required"),
        "available": requirement.get("available"),
        "source": requirement.get("source"),
        "basis": requirement.get("basis", ""),
        "reason": requirement.get("reason", ""),
        "blocked_account": account,
        "checked": [
            {"account": name, "ok": row["ok"],
             "required": row.get("required"),
             "available": row.get("available"),
             "source": row.get("source")}
            for name, row in checked
        ],
    }


def _paper_margin(canonical, volume, price):
    """
    Can the simulated account carry it?

    The paper broker has its own leverage and free margin, and the
    earlier check in risk/sizing.py compares against those. This one
    exists so the paper account is verified explicitly rather than
    only incidentally.
    """
    result = {
        "ok": False,
        "required": None,
        "available": None,
        "source": None,
        "basis": "",
        "reason": "",
    }

    try:
        from paper.broker import get_broker

        broker = get_broker()

        leverage = float(broker.leverage or 0)

        available = float(broker.free_margin())

        spec = (config.INSTRUMENTS.get(canonical) or {})

        contract = float(spec.get("contract") or 0)

    except Exception as error:
        result["reason"] = (
            f"The paper account could not be asked about margin "
            f"({error}). Refused rather than assumed."
        )

        return result

    if (
        not math.isfinite(leverage) or not math.isfinite(contract)
        or not math.isfinite(available)
    ):
        result["reason"] = (
            f"The simulated account reports a leverage of {leverage!r}, "
            f"a contract size of {contract!r} or free margin of "
            f"{available!r} for {canonical}. At least one of those is "
            f"not a real number, so its margin cannot be computed. "
            f"Refused rather than assumed."
        )

        return result

    if leverage <= 0 or contract <= 0 or available < 0:
        result["reason"] = (
            f"The paper account reports a leverage of {leverage:g}, a "
            f"contract size of {contract:g} and free margin of "
            f"${available:,.2f} for {canonical}. Those are not usable "
            f"account terms, so its margin cannot be computed. Refused "
            f"rather than assumed."
        )

        return result

    notional = float(volume) * contract * float(price)

    required = notional / leverage

    if not math.isfinite(notional) or not math.isfinite(required):
        result["reason"] = (
            f"The simulated account's margin for {volume} lots of "
            f"{canonical} came out as {required!r}, which is not a "
            f"real number. Refused rather than compared against "
            f"anything."
        )

        return result

    result["required"] = round(required, 2)
    result["available"] = round(available, 2)
    result["source"] = "paper"
    result["basis"] = (
        f"The simulated account's own figures: {leverage:g}:1 leverage, "
        f"a contract size of {contract:g}."
    )

    result["ok"] = required <= available

    if not result["ok"]:
        result["reason"] = (
            f"{volume} lots of {canonical} needs ${required:,.2f} of "
            f"margin in the simulated account and it has "
            f"${available:,.2f} free. A position the simulation cannot "
            f"fund is a fiction that reports profit."
        )

    return result


def describe():
    """
    What the gate is currently configured to do, and whether the
    broker's own calculation is reachable.
    """
    module = _mt5()

    broker_available = None

    if module is not None:
        try:
            module.initialize()

            broker_available = _broker_calculate(
                module,
                getattr(module, "ORDER_TYPE_BUY", 0),
                "XAUUSDz", 0.01, 4200.0,
            ) is not None

        except Exception:
            broker_available = False

    return {
        "enabled": config.MARGIN_GATE_ENABLED,
        "source": config.MARGIN_GATE_SOURCE,
        "sources": list(config.MARGIN_GATE_SOURCES or []),
        "mt5_binding_available": module is not None,
        "broker_calculation_available": broker_available,
        "leverage": _account_leverage(module) if module else None,
        "note": (
            "The broker's own order_calc_margin() is preferred. Where "
            "it cannot be reached the gate falls back to figures MT5 "
            "reports - the account's leverage and the symbol's "
            "contract size - and refuses if those cannot be read. It "
            "never assumes a leverage."
        ),
    }
