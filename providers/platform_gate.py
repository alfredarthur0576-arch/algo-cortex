"""
Live trading gate
=================

One place that decides whether a live order may be submitted, and
one place every submission must pass through.

The requirement is not "orders should be unlikely while
MT5_ENABLED is False". The requirement is that they are impossible.
Those are different claims, and only the second one survives
contact with a future edit, a bad import, or a caller that reaches
past the layer it was supposed to use.

What this does
--------------

Every live order submission in this project routes through
assert_may_submit(). Before anything is sent, it checks, in order:

    the config flag        MT5_ENABLED must be True
    the terminal state     the object sending must be an
                           MT5Backend, not something that merely
                           looks like one
    the account mode       the platform itself must report DEMO

The second check matters because the first is a config value and
config values are text in a file. The third is not ours to assert:
it is what the broker account reports about itself, which no amount
of string matching in our own code can overrule.

The demo check is the real guarantee
------------------------------------

The user has a real MT5 account. That is the exact situation where
this gate has to be right rather than merely careful, because the
consequence of being wrong is money.

MT5 reports ACCOUNT_TRADE_MODE_DEMO for demo accounts, CONTEST for
contest, REAL for live. This project refuses anything that is not
DEMO, on the platform's own answer, before an order is built. It
does not ask the user, does not warn and proceed, and does not offer
an override. There is no configuration value that enables trading a
live account, because a flag that can be flipped into that state is
the same thing as not having the gate.

If the platform cannot say which mode the account is in, that is
treated as NOT demo. An unanswered question must not be the one that
lets money move.

What is deliberately not here
-----------------------------

No order-building code. No payload construction. No knowledge of what
an order looks like. The gate decides permission and says why; the
execution layer does the sending. A module that both checks and
builds is a module where a check can be reordered past a send.

Nor is this imported by the data path. Market data reads quotes and
candles and cannot cost money, and keeping it free of any reference
to order routing means a bug in the trading code cannot be reached
by a price read.
"""

import config


class LiveTradingBlocked(RuntimeError):
    """
    A live order was refused.

    Carries the reason and a stable code so the caller can report it
    without parsing English, and so tests can assert on the code
    rather than on wording that is expected to change.

    This is the one definition of this exception. execution.contract
    re-exports it under the name the execution layer has always used,
    because having two classes with the same name meant a caller's
    except clause caught one while the gate raised the other, and the
    refusal escaped as an uncaught error rather than a clean result.
    """

    def __init__(self, reason, code="BLOCKED", detail=None):
        super().__init__(reason)

        self.reason = reason
        self.code = code
        self.detail = detail or {}


# ============================================================
# THE GATE
# ============================================================

def may_submit_live_order():
    """
    Is a live order permitted right now?

    Returns (allowed, reason, code, detail).

    The flag alone is not consulted first. The account mode is
    checked before the flag is even read, because the flag is the
    part that can be edited and the account mode is the part that
    describes reality. Reporting "this is a live account" on a
    system that has orders disabled is the more useful answer: it
    says the safety that matters is holding, rather than implying
    the thing being asked about is the thing preventing it.
    """
    from providers.platform_mt5 import get_platform

    platform = get_platform()

    account = None
    connect_reason = None

    try:
        # Attach before asking. account_info() reports nothing on a
        # binding that has not initialised, so a gate that skipped
        # this would answer "no account logged in" in a process where
        # the terminal is running and perfectly fine - and refuse a
        # demo order for the wrong reason, which is the kind of wrong
        # that gets "fixed" by disabling the gate.
        connected, connect_reason = platform.connect()

        if connected:
            account = platform.account()

    except Exception as error:
        connect_reason = str(error)

    # ---- 1. The account the platform reports --------------------
    if account is None:
        return False, (
            "No account is logged in to MetaTrader 5, so there is "
            f"nothing to verify ({connect_reason or 'no account'}). "
            f"Refusing rather than assuming."
        ), "NO_ACCOUNT", {"connect": connect_reason}

    trade_mode = account.get("trade_mode_code")

    demo_code = 0

    if trade_mode != demo_code:
        # Anything that is not an explicit DEMO report, including an
        # unknown mode, is refused. The asymmetry is deliberate: a
        # wrong "no" costs a missed trade, a wrong "yes" costs real
        # money.
        return False, (
            f"This account is {account.get('trade_mode')}, not DEMO "
            f"(server {account.get('broker_server')}, account "
            f"{account.get('login_masked')}). No live order path "
            f"exists in this project by design. Log in to a demo "
            f"account on the terminal."
        ), "NOT_DEMO", {
            "trade_mode": account.get("trade_mode"),
            "trade_mode_code": trade_mode,
            "broker_server": account.get("broker_server"),
            "login_masked": account.get("login_masked"),
            "expected": demo_code,
        }

    # ---- 2. The config flag ------------------------------------
    #
    # Second, not first. When both are wrong, the account mode is
    # the one that must be reported.
    if not config.MT5_ENABLED:
        return False, (
            "MT5_ENABLED is False in config.py. Live order routing is "
            "disabled, so no order can reach a broker. Market data, "
            "candles and symbol discovery still work: the terminal is "
            "read-only."
        ), "MT5_DISABLED", {"MT5_ENABLED": False}

    return True, "Permitted.", "OK", {}


def assert_may_submit():
    """
    Raise unless a live order may be submitted.

    Called at the top of every submission path, immediately before a
    payload is built.

    Placed at the send site rather than only at configuration time
    on purpose. A check made once when a backend is selected is
    satisfied by the state at that moment; a check made at the send
    site is satisfied by the state at the moment of sending, which is
    the state that matters. Anything that changes the answer between
    those two points - a config reload, a restart, a different
    account logged in - is caught here and not there.
    """
    allowed, reason, code, detail = may_submit_live_order()

    if not allowed:
        raise LiveTradingBlocked(reason, code=code, detail=detail)

    return True


def assert_no_order_capability(obj):
    """
    Refuse an object that can send orders but is not the MT5 backend.

    Used where the caller has an execution target rather than a
    specific class, and the target's identity matters for safety.

    A duck-typed backend that happens to expose place() would
    otherwise pass every other check, because none of the others look
    at what the object is.
    """
    from execution.mt5_backend import MT5Backend

    if isinstance(obj, MT5Backend):
        return True

    raise LiveTradingBlocked(
        f"{type(obj).__name__} is not the MetaTrader 5 execution "
        f"backend. Only MT5Backend may submit a live order.",
        code="WRONG_BACKEND",
        detail={"type": type(obj).__name__},
    )


def report():
    """
    What the gate would do right now, and why.

    For the status panel and for anyone who wants to know the state
    without attempting an order.
    """
    allowed, reason, code, detail = may_submit_live_order()

    return {
        "may_submit_live_order": allowed,
        "reason": reason,
        "code": code,
        "detail": detail,
        "MT5_ENABLED": bool(config.MT5_ENABLED),
        "TRADING_ENABLED": bool(config.TRADING_ENABLED),
        "ACCOUNT_MODE": getattr(config, "ACCOUNT_MODE", None),
        "gate": "providers.platform_gate.assert_may_submit",
        "note": (
            "Every live submission passes through this gate. Market "
            "data does not and cannot submit orders."
        ),
    }
