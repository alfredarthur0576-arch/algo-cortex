"""
MT5 connection and the demo gate
================================

Everything to do with "which account am I talking to", and the place
that makes a live order unconstructible.

The hard block
--------------
There is no code path to a live account in this project, and that is
a structural property rather than a promise. It is built like this:

  1. `DemoAccount` can only be produced by `_verify_demo()`, which
     reads `account_info().trade_mode` from the terminal.
  2. `build_market_request()` and `build_close_request()` take a
     `DemoAccount` as a required parameter.
  3. Therefore no request can be constructed without one, and no
     request can be constructed unless the broker itself said DEMO.

There is no `if demo:` branch to get wrong, no config flag that
enables it, and no environment variable that selects it. Setting
ACCOUNT_TYPE=live does nothing because nothing reads that value.

Why not just check a config flag
--------------------------------
Because it would be the wrong kind of check. A config flag can be
stale from a previous run, can be set optimistically during
debugging, and asserts what the user intends rather than what the
broker is. `trade_mode` is the broker's own answer to the question
and cannot be edited by accident. Exness demo login numbers are
otherwise indistinguishable from real ones, and while the server
names differ, a server-name check is a second string comparison
rather than a guarantee.

Connection order
----------------
The running terminal first, with no credentials. This means the
password never enters this process at all, which is worth more than
the convenience of a headless script, and it is also the path least
likely to end up with a password in a log file or an env dump.

Credentials are the fallback for when the terminal is not open. They
are read from the environment, optionally from a `.env` file beside
the project root.
"""

import os
from dataclasses import dataclass
from pathlib import Path

import config

from execution.contract import LiveTradingBlocked
from execution import audit


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"


# ============================================================
# THE PROOF OBJECT
# ============================================================

@dataclass(frozen=True)
class DemoAccount:
    """
    Proof that the connected account is a demo account.

    Frozen because a mutable proof of something is not a proof.
    There is no public constructor call anywhere in this project:
    the only `DemoAccount(` expression is inside `_verify_demo`,
    immediately after the trade_mode check passes.
    """

    login: int
    server: str
    currency: str
    balance: float
    equity: float
    leverage: int
    name: str

    def label(self):
        return f"{self.login} @ {self.server}"


# ============================================================
# ENV
# ============================================================

def load_env(path=None):
    """
    Read a `.env` file into os.environ, without overwriting values
    already set.

    Written by hand rather than pulling in python-dotenv, because one
    dependency for three lines of parsing is a poor trade, and a
    vendored parser is one less thing to audit.

    Handles `KEY=value`, `export KEY=value`, `#` comments, blank
    lines, and single or double quoted values. Anything it cannot
    parse is skipped rather than raising, because a malformed line in
    a dotenv file should not stop the bot booting.
    """
    target = Path(path or ENV_FILE)

    if not target.exists():
        return {}

    loaded = {}

    try:
        lines = target.read_text(encoding="utf-8").splitlines()

    except OSError:
        return {}

    for raw in lines:
        line = raw.strip()

        if not line or line.startswith("#"):
            continue

        if line.startswith("export "):
            line = line[7:].strip()

        if "=" not in line:
            continue

        key, _, value = line.partition("=")

        key = key.strip()

        if not key:
            continue

        value = value.strip()

        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]

        loaded[key] = value

        # Real environment wins, so an exported variable overrides
        # the file rather than being silently replaced by it.
        if key not in os.environ:
            os.environ[key] = value

    return loaded


def credentials():
    """
    Login, password and server, or Nones.

    Returns them separately rather than a dict so a caller cannot
    accidentally log the whole thing and print the password.
    """
    load_env()

    return (
        os.environ.get("MT5_LOGIN"),
        os.environ.get("MT5_PASSWORD"),
        os.environ.get("MT5_SERVER"),
    )


# ============================================================
# CONNECTION
# ============================================================

def _binding():
    """
    The MetaTrader5 module, or None.

    Imported lazily and never at module scope, because the package
    only imports on Windows with the terminal installed, and the bot
    has to run without either.
    """
    try:
        import MetaTrader5 as mt5

        return mt5

    except ImportError:
        return None


def binding_installed():
    return _binding() is not None


def connect():
    """
    Attach to the terminal, returning (ok, reason, how).

    `how` is 'terminal', 'credentials' or None, and is reported
    because knowing which path was used tells you where to look when
    something is wrong.

    No exceptions escape. Connection failure is a normal state that
    the dashboard shows, not a crash.
    """
    mt5 = _binding()

    if mt5 is None:
        return (
            False,
            "The MetaTrader5 Python package is not installed. "
            "Run: pip install MetaTrader5. It also requires "
            "MetaTrader 5 on Windows.",
            None,
        )

    # ---- Preferred: attach to the running terminal ----
    # The configured path is used rather than left to chance. This
    # machine has two MT5 installations, and with no path the bot
    # attached to the wrong one and reported an entirely different
    # account as though it were the trading account.
    path = config.MT5_PATH or None

    try:
        if path:
            ok = bool(mt5.initialize(path=path))
        else:
            ok = bool(mt5.initialize())

        if ok:
            if mt5.account_info() is not None:
                return (True, "Attached to the running terminal.", "terminal")

    except Exception as error:
        terminal_error = str(error)

    else:
        terminal_error = (
            "No account is logged in on the running terminal."
        )

    # ---- Fallback: explicit credentials ----
    login, password, server = credentials()

    if not login or not password or not server:
        return (
            False,
            f"{terminal_error} No fallback credentials either: set "
            "MT5_LOGIN, MT5_PASSWORD and MT5_SERVER as environment "
            "variables or in a .env file beside config.py.",
            None,
        )

    try:
        ok = bool(
            mt5.initialize(
                login=int(login), password=password, server=server
            )
        )

        if not ok:
            return (
                False,
                f"Terminal said: {terminal_error}. Credentials were "
                f"rejected for {server}.",
                None,
            )

        return (
            True,
            f"Logged in to {server} with explicit credentials.",
            "credentials",
        )

    except Exception as error:
        return (False, f"Login failed: {error}", None)


def shutdown():
    mt5 = _binding()

    if mt5 is not None:
        try:
            mt5.shutdown()
        except Exception:
            pass


# ============================================================
# THE GATE
# ============================================================

def _verify_demo(mt5):
    """
    Produce a DemoAccount, or raise.

    This function is the entire live-trading protection. Everything
    else in the execution path assumes it has already run.
    """
    info = mt5.account_info()

    if info is None:
        raise LiveTradingBlocked(
            "No account is logged in. Open MetaTrader 5 and log in to "
            "the demo account.",
            code="NO_ACCOUNT",
        )

    # ---- The check that matters ----
    demo_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)

    if info.trade_mode != demo_mode:
        raise LiveTradingBlocked(
            f"This is a LIVE account ({info.login} @ {info.server}) "
            "and this code cannot trade it. No live path exists in "
            "this project by design. Log in to the Exness demo "
            "account instead.",
            code="NOT_DEMO",
            detail={
                "login": info.login,
                "server": info.server,
                "trade_mode": info.trade_mode,
                "expected": demo_mode,
            },
        )

    # ---- Can it trade at all? ----
    # Checked before anything else because a terminal with Algo
    # Trading switched off will reject every order with a retcode
    # that does not obviously mean "your terminal is misconfigured",
    # and diagnosing that from the rejection alone wastes an evening.
    if not getattr(info, "trade_allowed", 0):
        raise LiveTradingBlocked(
            "The account is not permitted to trade. Open the terminal "
            "and enable Algo Trading in Tools > Options > Expert "
            "Advisors.",
            code="TRADING_DISABLED",
        )

    if not getattr(info, "trade_expert", 0):
        raise LiveTradingBlocked(
            "The account does not permit Expert Advisor trading. "
            "Enable 'Allow automated trading' in the terminal.",
            code="EA_TRADING_DISABLED",
        )

    # ---- Optional second opinion on the server ----
    # Off by default. The trade_mode check above is the real
    # guarantee; this catches the case where someone points the
    # config at a server that is not the demo one they expect.
    expected = config.MT5_EXPECTED_SERVER

    if expected and expected.lower() not in str(info.server).lower():
        raise LiveTradingBlocked(
            f"Connected to {info.server}, but MT5_EXPECTED_SERVER is "
            f"set to {expected}. Refusing rather than assuming.",
            code="UNEXPECTED_SERVER",
        )

    # ---- Login pin (main instance) ----
    expected_login = getattr(config, "MT5_EXPECTED_LOGIN", None)
    if expected_login and int(getattr(info, "login", 0) or 0) != int(expected_login):
        raise LiveTradingBlocked(
            f"Connected login {info.login}, but MT5_EXPECTED_LOGIN is "
            f"set to {expected_login}. Refusing rather than assuming.",
            code="UNEXPECTED_LOGIN",
        )

    audit.record("demo_verified", account={
        "login": info.login,
        "server": info.server,
        "trade_mode": info.trade_mode,
        "balance": info.balance,
        "currency": info.currency,
    })

    return DemoAccount(
        login=int(info.login),
        server=str(info.server),
        currency=str(getattr(info, "currency", "")),
        balance=float(getattr(info, "balance", 0.0)),
        equity=float(getattr(info, "equity", 0.0)),
        leverage=int(getattr(info, "leverage", 0)),
        name=str(getattr(info, "name", "")),
    )


def ensure_initialised():
    """
    Make sure the binding is connected, initialising if needed.

    `account_info()`, `symbols_get()` and every order call are no-ops
    until `initialize()` has succeeded. Previously the backend assumed
    something else had done it, so a fresh process would report
    NO_ACCOUNT forever no matter how many terminals were open.

    Re-entrant: if a connection already exists this returns at once,
    so calling it on every order costs nothing.
    """
    mt5 = _binding()

    if mt5 is None:
        return False

    try:
        if mt5.account_info() is not None:
            return True

    except Exception:
        pass

    ok, reason, _ = connect()

    return bool(ok)


def demo_account():
    """
    The verified demo account.

    Re-verifies on every call rather than caching. Caching would be
    faster, and would also mean that an account logged out and a live
    one logged in keeps trading with a stale proof. The terminal read
    is cheap; the certainty is not worth trading away.
    """
    mt5 = _binding()

    if mt5 is None:
        raise LiveTradingBlocked(
            "MetaTrader5 package not installed.", code="NO_BINDING",
        )

    # Initialise before reading, or the read returns nothing and the
    # failure looks like "no account logged in" when the truth is
    # "never connected".
    if not ensure_initialised():
        raise LiveTradingBlocked(
            "Could not connect to MetaTrader 5. Open the terminal and "
            "log in to the demo account, then try again.",
            code="NO_CONNECTION",
        )

    return _verify_demo(mt5)


def verify_demo_at_send():
    """
    Re-prove the account is DEMO immediately before `order_send`.

    This is deliberately a separate name from `demo_account()` because
    the call site matters: every `order_send`, including each retry and
    every close, must be preceded by this call rather than relying on a
    proof obtained when the request was built. An account can be logged
    out and a live one logged in between those two moments.

    Returns the freshly verified `DemoAccount`, or raises
    `LiveTradingBlocked` (including when `account_info()` is None). A
    caller that ignores the exception and sends anyway would be the
    failure this function exists to make visible; the backend does not
    ignore it.
    """
    return demo_account()


def account_state():
    """
    Connection and account status for the UI. Never raises.

    Safe to call constantly, which the dashboard does.
    """
    mt5 = _binding()

    state = {
        "binding_installed": mt5 is not None,
        "connected": False,
        "how": None,
        "reason": None,
        "account": None,
        "demo_verified": False,
        "blocked_code": None,
    }

    if mt5 is None:
        state["reason"] = (
            "MetaTrader5 package not installed. "
            "pip install MetaTrader5"
        )

        return state

    # Idempotent: attaches to a running terminal, or launches the
    # configured one. Reporting `how` is what tells the user whether
    # the password was involved.
    ok, reason, how = connect()

    state["connected"] = ok
    state["reason"] = reason
    state["how"] = how

    if not ok:
        return state

    try:
        account = demo_account()

        state["demo_verified"] = True
        state["account"] = {
            "login": account.login,
            "server": account.server,
            "currency": account.currency,
            "balance": account.balance,
            "equity": account.equity,
            "leverage": account.leverage,
            "label": account.label(),
        }

    except LiveTradingBlocked as blocked:
        state["reason"] = blocked.reason
        state["blocked_code"] = blocked.code

        # Report which account was refused. Knowing it is live is the
        # most useful thing on the screen at that moment.
        try:
            info = mt5.account_info()

            if info is not None:
                state["account"] = {
                    "login": info.login,
                    "server": info.server,
                    "currency": getattr(info, "currency", ""),
                    "balance": float(getattr(info, "balance", 0.0)),
                    "label": f"{info.login} @ {info.server}",
                    "refused": True,
                }

        except Exception:
            pass

    return state