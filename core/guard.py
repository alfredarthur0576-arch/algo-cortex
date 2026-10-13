"""
Core - Guard
============

The safety gate. Nothing that opens, closes, or modifies a position
may run without passing through here first.

The configured account mode is a REQUEST. The terminal is the
authority. Every time the bot tries to arm, the live account is
re-read and compared. If config says DEMO and a live account is
connected, the bot refuses to arm and says why.

That means a stale setting cannot talk the bot into trading real
money. It boots into DEMO and stays there unless a person edits
config.py and restarts, and even then only if the terminal agrees.

Without a broker connected there is no live account to protect
against, so the guard falls through to the paper broker. That is
still safe, because the paper broker cannot reach a real venue.
"""

import config
from paper.broker import get_broker


class TradeNotPermitted(RuntimeError):
    """Raised when something tries to trade without permission."""


# ============================================================
# CONNECTION
# ============================================================

def get_connection():
    """
    The live broker connection, if one exists.

    Optional by design. ALgO-CORTEX runs fully against the keyless
    data providers with no terminal at all, so every caller treats
    a missing connection as the normal case rather than an error.
    """
    try:
        from providers.mt5 import MT5Provider

        return MT5Provider()

    except Exception:
        return None


def connected():
    """Is a live terminal reachable and logged in?"""
    provider = get_connection()

    if provider is None:
        return False

    try:
        return provider.is_available()

    except Exception:
        return False


# ============================================================
# ACCOUNT MODE
# ============================================================

def verify_account_mode():
    """
    Compare what config asks for against what is actually attached.

    Returns a dict. Never raises, because the dashboard needs to
    display the reason a bot is disarmed rather than have it crash.
    """
    expected = (config.ACCOUNT_MODE or "DEMO").upper()

    result = {
        "ok": False,
        "severity": "error",
        "expected": expected,
        "actual": "PAPER",
        "broker_connected": False,
        "reason": "",
        "account": None,
    }

    if expected not in ("DEMO", "REAL"):
        result["reason"] = (
            f"ACCOUNT_MODE in config.py is '{expected}'. "
            "It must be DEMO or REAL."
        )
        return result

    provider = get_connection()

    if provider is None or not connected():
        # No broker. The paper broker takes over, which cannot reach
        # a real venue, so this is safe regardless of the mode.
        result["ok"] = (expected == "DEMO")
        result["actual"] = "PAPER"
        result["reason"] = (
            "No broker connected. Running against the simulated "
            "paper account, which cannot place real orders."
            if result["ok"]
            else (
                "No broker connected. ACCOUNT_MODE is REAL, so there "
                "is nothing to trade against."
            )
        )
        result["account"] = get_broker().summary()

        return result

    try:
        account = provider.account()

    except Exception as error:
        result["reason"] = f"Could not read the account: {error}"
        return result

    result["broker_connected"] = True
    result["actual"] = (account or {}).get("trade_mode", "UNKNOWN")
    result["account"] = account

    actual = result["actual"]

    if actual == "CONTEST":
        if config.ALLOW_CONTEST_ACCOUNT:
            result["ok"] = True
            result["reason"] = "Contest account explicitly permitted."
            return result

        result["reason"] = (
            "This is a CONTEST account, which uses real money. "
            "config.ALLOW_CONTEST_ACCOUNT is False."
        )
        return result

    if actual == "UNKNOWN":
        result["reason"] = "Could not read the account trade mode."
        return result

    if actual != expected:
        result["severity"] = "critical"
        result["reason"] = (
            f"config says {expected} but the broker reports {actual}. "
            "Refusing to arm. If this is intentional, change "
            "ACCOUNT_MODE in config.py, or connect the right account."
        )
        return result

    result["ok"] = True
    result["reason"] = f"Account mode {actual} matches configuration."

    return result


def can_trade():
    """
    The single question every execution path must ask.
    """
    if not config.TRADING_ENABLED:
        return False

    if (
        not config.ALLOW_LIVE_ACCOUNT
        and (config.ACCOUNT_MODE or "").upper() == "REAL"
    ):
        return False

    return verify_account_mode()["ok"]


def require_trading_permission():
    """
    Raise unless it is safe to trade.

    The message is written for a human, because it is the thing
    actually seen when something is misconfigured.
    """
    if not config.TRADING_ENABLED:
        raise TradeNotPermitted(
            "The bot is disarmed. TRADING_ENABLED is False in "
            "config.py, or the kill switch is engaged on the Bot "
            "Control screen."
        )

    check = verify_account_mode()

    if not check["ok"]:
        raise TradeNotPermitted(check["reason"])

    return check


# ============================================================
# ARMING
# ============================================================

def arm():
    """
    Engage the trading gate. Only ever called from an explicit,
    deliberate user action on the Bot Control screen.
    """
    check = verify_account_mode()

    if not check["ok"]:
        return {
            "armed": False,
            "ok": False,
            "reason": check["reason"],
        }

    config.TRADING_ENABLED = True

    return {
        "armed": True,
        "ok": True,
        "reason": f"Armed on {check['actual']}.",
    }


def disarm(reason="Disarmed by user."):
    """Engage the kill switch. Always safe, never fails."""
    config.TRADING_ENABLED = False

    return {"armed": False, "ok": True, "reason": reason}


# ============================================================
# REPORT
# ============================================================

def full_report():
    """
    Everything Bot Control and Admin need to show why the bot is or
    is not allowed to trade.
    """
    check = verify_account_mode()

    if check.get("account") is None:
        check["account"] = get_broker().summary()

    account = check["account"] or {}

    gates = [
        {
            "name": "Data source",
            "pass": True,
            "detail": (
                f"{account.get('broker', 'Paper')} account."
            ),
        },
        {
            "name": f"Account mode is {check['expected']}",
            "pass": check["ok"],
            "detail": check["reason"],
        },
        {
            "name": "Live accounts permitted",
            "pass": (
                config.ALLOW_LIVE_ACCOUNT
                or check["expected"] == "DEMO"
            ),
            "detail": (
                "Demo mode, no live permission needed."
                if check["expected"] == "DEMO"
                else (
                    "ALLOW_LIVE_ACCOUNT is True."
                    if config.ALLOW_LIVE_ACCOUNT
                    else "ALLOW_LIVE_ACCOUNT is False."
                )
            ),
        },
        {
            "name": "Dry run",
            "pass": True,
            "detail": (
                "ON. Orders are built and logged, never sent."
                if config.DRY_RUN
                else "OFF. Orders may be sent."
            ),
        },
        {
            "name": "Trading armed",
            "pass": config.TRADING_ENABLED,
            "detail": (
                "Armed. Orders may be sent to the paper account."
                if config.TRADING_ENABLED
                else "Disarmed. No orders will be sent."
            ),
        },
    ]

    # Whether a broker order is actually possible, reported separately
    # from `armed`.
    #
    # `armed` is the in-process switch and nothing more. Printing ARMED
    # beside it implied permission to reach a broker, which needs two
    # further gates. With MT5 routing off the bot opens paper positions
    # on a simulated account and cannot order anything, and a badge
    # claiming otherwise is worse than no badge. Added, not substituted:
    # `armed` keeps meaning exactly what it meant.
    can_reach_broker = bool(
        config.MT5_ENABLED and config.ALLOW_LIVE_ACCOUNT
    )

    return {
        "connected": check.get("broker_connected", False),
        "paper": not check.get("broker_connected", False),
        "armed": config.TRADING_ENABLED,
        # Additive fields. Nothing above changed meaning.
        "mt5_enabled": config.MT5_ENABLED,
        "allow_live_account": config.ALLOW_LIVE_ACCOUNT,
        "can_reach_broker": can_reach_broker,
        "dry_run": config.DRY_RUN,
        "expected_mode": check["expected"],
        "actual_mode": check["actual"],
        "mode_ok": check["ok"],
        "reason": check["reason"],
        "account": account,
        "gates": gates,
    }
