"""
Backend selection
=================

Which execution destination the dashboard is talking to.

Why selection is explicit
-------------------------
Defaulting to MT5 because a terminal happens to be open would be
disastrous: the user's click would go somewhere they had not chosen.
So the default is always paper, and moving to MT5 requires a
deliberate change that is visible in the header at all times.

Consequence worth stating plainly: if the process restarts while on
MT5, it comes back on paper. That is annoying and it is the right
default, because the alternative is a bot that silently resumes
sending orders after a crash without anyone choosing to.
"""

import threading

import config

from execution.contract import (
    OrderRequest,
    OrderResult,
    ExecutionError,
    LiveTradingBlocked,
)
from execution.paper_backend import PaperBackend
from execution.mt5_backend import MT5Backend


_lock = threading.Lock()

_backends = {
    "paper": PaperBackend(),
    "mt5": MT5Backend(),
}

# Always paper. Never inferred from a connected terminal.
_current = "paper"


# ============================================================
# SELECTION
# ============================================================

def current():
    return _current


def backend(name=None):
    """
    The named backend, or the current one.

    MT5 is not constructible into the wrong hands: asking for it
    while it is disabled in config raises rather than returning an
    object that would then fail confusingly on the first order.
    """
    key = (name or _current).lower()

    if key not in _backends:
        raise ExecutionError(
            f"Unknown execution backend {name!r}. "
            f"Available: {', '.join(sorted(_backends))}.",
            code="UNKNOWN_BACKEND",
        )

    if key == "mt5" and not config.MT5_ENABLED:
        raise ExecutionError(
            "MT5 execution is disabled. Set MT5_ENABLED = True in "
            "config.py to allow orders to be routed to MetaTrader. "
            "Demo only, regardless.",
            code="MT5_DISABLED",
        )

    return _backends[key]


def select(name):
    """
    Point the dashboard at a backend.

    Switching to MT5 additionally proves the demo gate passes before
    committing the switch, so the UI can never sit on MT5 while the
    account is live or unverified.
    """
    key = str(name or "paper").lower()

    if key not in _backends:
        raise ExecutionError(
            f"Unknown execution backend {name!r}. "
            f"Available: {', '.join(sorted(_backends))}.",
            code="UNKNOWN_BACKEND",
        )

    if key == "mt5":
        if not config.MT5_ENABLED:
            raise ExecutionError(
                "MT5 execution is disabled. Set MT5_ENABLED = True in "
                "config.py to allow routing orders to MetaTrader 5. "
                "Demo only, regardless of that setting.",
                code="MT5_DISABLED",
            )

        from execution import mt5_account

        try:
            account = mt5_account.demo_account()

        except LiveTradingBlocked as blocked:
            # The switch is refused, not merely warned about. Being
            # "on MT5" while the account cannot be verified would
            # mean every order fails with a reason the user has to
            # interpret at the moment they clicked the button.
            raise LiveTradingBlocked(
                f"Cannot switch to MT5: {blocked.reason}",
                code=blocked.code,
                detail=blocked.detail,
            ) from blocked

        detail = {"account": account.label()}

    else:
        detail = {}

    global _current

    with _lock:
        _current = key

    from execution import audit

    audit.record("backend_selected", account=detail.get("account"),
                 extra={"backend": key})

    return {
        "ok": True,
        "backend": key,
        "account": detail.get("account"),
        "reason": (
            "Routed to MetaTrader 5 demo." if key == "mt5"
            else "Routed to the paper account."
        ),
    }


def reset_to_paper():
    """Used by tests and by the Admin screen's reset."""
    global _current

    with _lock:
        _current = "paper"

    return _current


# ============================================================
# PASS-THROUGH
# ============================================================

def place(request: OrderRequest, backend_name=None) -> OrderResult:
    return backend(backend_name).place(request)


def close(ticket, reason="MANUAL", backend_name=None) -> OrderResult:
    return backend(backend_name).close(ticket, reason=reason)


def close_all(reason="CLOSE ALL", backend_name=None) -> list:
    return backend(backend_name).close_all(reason=reason)


def close_all_by_symbol(reason="CLOSE ALL", backend_name=None) -> dict:
    """
    Grouped close-all, where the backend supports it.

    Falls back to counting the flat list for the paper backend, so the
    caller gets the same shape either way rather than having to branch
    on which destination is active.
    """
    target = backend(backend_name)

    grouped = getattr(target, "close_all_by_symbol", None)

    if callable(grouped):
        return grouped(reason=reason)

    results = target.close_all(reason=reason)

    closed = sum(1 for r in results if r.ok)

    return {
        "ok": closed == len(results),
        "symbols": [],
        "closed": closed,
        "attempted": len(results),
        "hedging": None,
        "note": (
            "Only positions carrying this project's magic number "
            "were closed."
        ),
    }


def positions(backend_name=None) -> list:
    return backend(backend_name).positions()


def account(backend_name=None) -> dict:
    return backend(backend_name).account()


def status():
    """
    Every backend's status, plus which one is active.

    The full set is returned rather than only the active one so the
    Trade screen can show "MT5 Demo: not connected" next to the
    active paper backend, which is more informative than an option
    that simply is not there.
    """
    current_status = _backends[_current].status()

    all_status = {}

    for key, target in _backends.items():
        if key == "mt5" and not config.MT5_ENABLED:
            all_status[key] = {
                "backend": key,
                "enabled": False,
                "reason": (
                    "MT5_ENABLED is False in config.py. Set it True to "
                    "allow routing orders to MetaTrader 5 demo."
                ),
                "blocked_code": "MT5_DISABLED",
            }

            continue

        try:
            all_status[key] = target.status()

        except Exception as error:
            all_status[key] = {
                "backend": key,
                "enabled": True,
                "reason": str(error),
            }

    return {
        "current": _current,
        "active": current_status,
        "available": sorted(_backends),
        "backends": all_status,
        "demo_only": bool(config.DEMO_ONLY),
        "broker_routing": bool(config.MT5_ENABLED),
        "note": (
            "The active backend reverts to paper when the server "
            "restarts. That is deliberate: a crash should not silently "
            "resume sending orders."
        ),
        "safety_note": (
            "MT5 order routing is disabled in config.py, so no order can "
            "reach a broker. MT5 is still read-only for prices, candles "
            "and symbol discovery."
            if not config.MT5_ENABLED
            else "MT5 order routing is ENABLED. Orders can reach the "
                 "connected demo broker."
        ),
    }


def recent_attempts(limit=60):
    """The audit tail, for the Trade screen."""
    from execution import audit

    return audit.tail(limit=limit)