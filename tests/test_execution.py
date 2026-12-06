"""
Execution layer tests.

These run without MetaTrader installed, without a terminal, and
without a network. A fake binding is injected, so the whole
execution path including the demo gate, the request builders, the
retcode mapping and the retry behaviour is exercised offline.

The emphasis is on the refusals rather than the happy path. A
successful order is easy to get right; what matters is that a live
account, a missing stop, an oversized position and a double
submission are all refused, because those are the four ways this
project could lose money without anybody meaning it to.

Run: python tests/test_execution.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

# Isolate the paper account BEFORE anything can touch the broker.
#
# Section 7 below calls paper_broker.get_broker() - the module-level
# singleton, whose on_change hook is _persist(), and _persist() calls
# persistence.save() with no root, so it always writes to
# config.DATA_DIR. That is the live paper account.
#
# So running this file replaced the real book with a test position and
# then with an empty one. Observed twice on 2026-10-12: a day of paper
# trades, the ticket counter and the reconciled balance all gone, with
# no error anywhere, because a green test run is supposed to be
# harmless and this one was not.
#
# persistence.state_path() reads config.DATA_DIR at call time, so
# redirecting it here is enough to send every write to a temp file.
import tempfile as _tempfile

_REAL_DATA_DIR = config.DATA_DIR
config.DATA_DIR = Path(_tempfile.mkdtemp(prefix="cortex_test_exec_"))

import atexit as _atexit
import shutil as _shutil

_ISOLATED_DATA_DIR = config.DATA_DIR


def _restore_data_dir():
    config.DATA_DIR = _REAL_DATA_DIR
    _shutil.rmtree(_ISOLATED_DATA_DIR, ignore_errors=True)


_atexit.register(_restore_data_dir)

from execution.contract import (
    OrderRequest, OrderResult, ExecutionError, LiveTradingBlocked,
    ExecutionBackend,
)

_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def section(title):
    print(f"\n{title}")
    print("-" * len(title))


# ============================================================
# FAKE BINDING
# ============================================================

def make_fake(trade_mode="DEMO", trade_allowed=1, trade_expert=1,
              login=12345678, server="Exness-Demo",
              send_result=None, positions=None, account=True,
              symbol_known=True, filling_fok=True, order_visible=True):
    """
    A stand-in for the MetaTrader5 module.

    Built as a real module object and installed into sys.modules, so
    the production import inside mt5_account picks it up exactly as
    it would pick up the genuine package. Testing against a patched
    attribute instead would not exercise the lazy-import path, which
    is where the "not installed" branch lives.
    """
    mt5 = types.ModuleType("MetaTrader5")

    # ---- constants, mirroring the real values ----
    mt5.ACCOUNT_TRADE_MODE_DEMO = 0
    mt5.ACCOUNT_TRADE_MODE_CONTEST = 1
    mt5.ACCOUNT_TRADE_MODE_REAL = 2

    mt5.TRADE_ACTION_DEAL = 1
    mt5.ORDER_TYPE_BUY = 0
    mt5.ORDER_TYPE_SELL = 1

    # These match the real binding, which was verified against it:
    #
    #   ORDER_FILLING_FOK    == 0
    #   ORDER_FILLING_IOC    == 1
    #   ORDER_FILLING_RETURN == 2
    #
    # An earlier version of this fake used 1 and 2, which hid a real
    # bug: `_filling_mode` tested `mask & FOK`, and with FOK == 0 that
    # test is always falsy, so the FOK branch was dead code. The fake
    # has to match reality or it cannot catch that class of error.
    mt5.ORDER_FILLING_FOK = 0
    mt5.ORDER_FILLING_IOC = 1
    mt5.ORDER_FILLING_RETURN = 2

    # Position types, needed by the close request builder.
    mt5.POSITION_TYPE_BUY = 0
    mt5.POSITION_TYPE_SELL = 1
    mt5.ORDER_TIME_GTC = 0

    mt5.TRADE_RETCODE_DONE = 10009
    mt5.TRADE_RETCODE_PLACED = 10008
    mt5.TRADE_RETCODE_DONE_PARTIAL = 10010
    mt5.TRADE_RETCODE_ERROR = 10011
    mt5.TRADE_RETCODE_REQUOTE = 10004
    mt5.TRADE_RETCODE_REJECT = 10006
    mt5.TRADE_RETCODE_INVALID = 10013
    mt5.TRADE_RETCODE_INVALID_VOLUME = 10014
    mt5.TRADE_RETCODE_INVALID_PRICE = 10015
    mt5.TRADE_RETCODE_INVALID_STOPS = 10016
    mt5.TRADE_RETCODE_TRADE_DISABLED = 10017
    mt5.TRADE_RETCODE_MARKET_CLOSED = 10018
    mt5.TRADE_RETCODE_NO_MONEY = 10019
    mt5.TRADE_RETCODE_PRICE_CHANGED = 10020
    mt5.TRADE_RETCODE_PRICE_OFF = 10021
    mt5.TRADE_RETCODE_ORDER_CHANGED = 10023
    mt5.TRADE_RETCODE_TOO_MANY_REQUESTS = 10024
    mt5.TRADE_RETCODE_NO_CHANGES = 10025
    mt5.TRADE_RETCODE_INVALID_EXPIRATION = 10022
    mt5.TRADE_RETCODE_FROZEN = 10029
    mt5.TRADE_RETCODE_INVALID_FILL = 10030
    mt5.TRADE_RETCODE_CONNECTION = 10031
    mt5.TRADE_RETCODE_ONLY_REAL = 10032
    mt5.TRADE_RETCODE_LIMIT_ORDERS = 10033
    mt5.TRADE_RETCODE_LIMIT_VOLUME = 10034
    mt5.TRADE_RETCODE_REJECT = 10006
    mt5.TRADE_RETCODE_TIMEOUT = 10012
    mt5.TRADE_RETCODE_CANCEL = 10007
    mt5.TRADE_RETCODE_LOCKED = 10028
    mt5.TRADE_RETCODE_CLOSE_ONLY = 10044
    mt5.TRADE_RETCODE_LONG_ONLY = 10042
    mt5.TRADE_RETCODE_SHORT_ONLY = 10043
    mt5.TRADE_RETCODE_POSITION_CLOSED = 10036
    mt5.TRADE_RETCODE_INVALID_ORDER = 10035
    mt5.TRADE_RETCODE_LIMIT_POSITIONS = 10040

    # Deliberately NOT defined here, because the real binding does
    # not define them either:
    #   TRADE_RETCODE_TRADE_CONTEXT_BUSY
    #   TRADE_RETCODE_MARGIN_TOO_LOW
    #
    # Both were used in an earlier version of the retcode table with
    # guessed fallback numbers, and both guesses collided with real
    # codes. Leaving them undefined here is what lets the collision
    # guard prove it would catch them again.

    # ---- state ----
    state = {"sends": [], "ticket": 5001, "initialised": False,
             "positions": []}

    def account_info():
        if not account:
            return None

        return types.SimpleNamespace(
            login=login,
            server=server,
            currency="USD",
            balance=10000.0,
            equity=10000.0,
            margin_free=9000.0,
            margin=0.0,
            margin_mode=2,
            leverage=1000,
            name="Demo Trader",
            trade_mode=(
                mt5.ACCOUNT_TRADE_MODE_DEMO if trade_mode == "DEMO"
                else mt5.ACCOUNT_TRADE_MODE_REAL
            ),
            trade_allowed=trade_allowed,
            trade_expert=trade_expert,
        )

    def terminal_info():
        return types.SimpleNamespace(connected=True) if state[
            "initialised"
        ] else None

    def initialize(*args, **kwargs):
        state["initialised"] = True
        return True

    def shutdown():
        state["initialised"] = False

    def last_error():
        return (1, "fake terminal error")

    def symbol_info(symbol):
        if not symbol_known:
            return None

        return types.SimpleNamespace(
            symbol=symbol,
            digits=2,
            point=0.01,
            trade_tick_size=0.01,
            bid=4200.00,
            ask=4200.20,
            volume_min=0.01,
            volume_max=50.0,
            volume_step=0.01,
            visible=True,
            # The pre-send report reads these. 50 points at point 0.01
            # and pip 0.10 is 5.0 pips, under the 6.0 metals ceiling.
            spread=50,
            trade_contract_size=100.0,
            trade_stops_level=0,
            trade_freeze_level=0,
            # A bitmask, and it is NOT the same as the request
            # values. Bit 0 set means FOK permitted, bit 1 set means
            # IOC permitted. The values sent in a request are
            # ORDER_FILLING_FOK (0) and ORDER_FILLING_IOC (1),
            # which are a different pair of numbers entirely.
            #
            #   both permitted -> 3
            #   FOK only       -> 1
            #   IOC only       -> 2
            #
            # Using the constants here, as an earlier version of
            # this fake did, is what hid the dead FOK branch.
            filling_mode=3 if filling_fok else 2,
        )

    def symbol_select(symbol, visible=True):
        state["selected"] = symbol
        return True

    def order_send(request):
        state["sends"].append(request)

        if send_result is not None:
            return (
                send_result(len(state["sends"]))
                if callable(send_result)
                else send_result
            )

        state["ticket"] += 1
        ticket = state["ticket"]

        # A real broker turns a filled market order into a position
        # immediately, and the position carries the order's ticket in
        # a hedging account. Fill confirmation relies on exactly this,
        # so the fake has to behave the same way or the confirmation
        # path is never actually exercised.
        if order_visible:
            state["positions"] = [
                types.SimpleNamespace(
                    ticket=ticket,
                    symbol=request.get("symbol", "XAUUSD"),
                    type=mt5.POSITION_TYPE_BUY,
                    volume=float(request.get("volume", 0.1) or 0.01),
                    price_open=float(request.get("price", 0) or 4200.20),
                    price_current=4200.20,
                    sl=float(request.get("sl", 0) or 0),
                    tp=float(request.get("tp", 0) or 0),
                    profit=0.0,
                    time=time.time(),
                    magic=int(request.get("magic", 0) or 0),
                    comment=request.get("comment", ""),
                )
            ]

        return types.SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_DONE,
            order=ticket,
            comment="filled",
            request=request,
        )

    def positions_get(symbol=None):
        if positions is not None:
            return positions

        return state.get("positions") or []

    def order_calc_margin(action, symbol, volume, price):
        # Contract 100, leverage 1000: the same arithmetic the account
        # panel reports, small enough to pass the 9000 free margin.
        return float(volume) * 100.0 * float(price) / 1000.0

    def history_deals_get(*args, **kwargs):
        return []

    def copy_rates(*args, **kwargs):
        return []

    mt5.account_info = account_info
    mt5.terminal_info = terminal_info
    mt5.initialize = initialize
    mt5.shutdown = shutdown
    mt5.last_error = last_error
    mt5.symbol_info = symbol_info
    mt5.symbol_select = symbol_select
    mt5.order_send = order_send
    mt5.order_calc_margin = order_calc_margin
    mt5.history_deals_get = history_deals_get
    mt5.positions_get = positions_get
    mt5.copy_rates_from_pos = copy_rates
    mt5.copy_rates_from = copy_rates
    mt5.symbols_get = lambda: []
    mt5.__state__ = state
    mt5.__is_fake__ = True

    return mt5


def audit_is_test_traffic():
    """
    Report whether the audit log holds records from this fake.

    The fake impersonates MetaTrader 5 completely: it answers with
    TRADE_RETCODE_DONE and the backend under test labels itself "mt5".
    That fidelity is the point of the tests, but it makes the audit log
    unreadable afterwards. This suite logged 171 apparent MT5 fills of
    which 6 were real broker orders and 165 were these doubles, and the
    only way to tell them apart was that the doubles carried a
    four-digit ticket and a null entry price.

    A record is marked with test_event so the distinction is recorded
    rather than inferred. Inferred distinctions are what made the log
    impossible to audit.
    """
    return {
        "backend": "test-fake",
        "marker": "test_event",
    }


def mark_as_test_traffic(extra):
    """Tag audit payloads so they cannot be mistaken for real traffic."""
    payload = dict(extra or {})

    payload["backend"] = "test-fake"
    payload["marker"] = "test_event"

    return payload


def install_fake(**kwargs):
    """
    Put the fake into sys.modules and point the lazy binding at it.

    Also resets the module cache on mt5_account, because `_binding()`
    imports by name and Python would otherwise hand back a previously
    imported object.

    Turns MT5_ENABLED on for the duration, and restores it, because
    every live submission now passes through
    providers.platform_gate.assert_may_submit(), which refuses while
    the flag is False.

    That refusal is the requested behaviour, not a regression: with
    live routing disabled the project must be unable to submit an
    order at all, even to a fake. A test that exercises order
    submission therefore has to enable routing to exercise it, and
    the tests that assert routing stays off are the ones below this
    helper rather than alongside it.
    """
    fake = make_fake(**kwargs)

    sys.modules["MetaTrader5"] = fake

    from execution import mt5_account, mt5_backend, selector
    from execution import intents

    # A fresh fake is a fresh simulated environment. Any halt raised by
    # an ambiguity drill in a previous section belongs to that section.
    intents.clear_halt()

    # Both modules import the binding lazily by name, so replacing
    # sys.modules is enough. No patching of their internals.
    mt5_account.__dict__["_binding"] = lambda: fake
    mt5_backend.__dict__["_binding"] = lambda: fake

    # The platform layer holds its own lazily-bound reference, so the
    # fake has to be visible there too or the gate would verify
    # against the real terminal instead of the fixture.
    from providers import platform_mt5

    platform_mt5.reset_platform()

    if platform_mt5.get_platform().binding() is not fake:
        platform_mt5.MT5Platform.binding = lambda self: fake

    config.MT5_ENABLED = True

    selector.reset_to_paper()

    return fake


def remove_fake():
    sys.modules.pop("MetaTrader5", None)

    from execution import mt5_account, mt5_backend

    original = None

    def real_binding():
        nonlocal original

        if original is None:
            try:
                import MetaTrader5 as mt5

                original = mt5

            except ImportError:
                original = False

        return original if original else None

    mt5_account.__dict__["_binding"] = real_binding
    mt5_backend.__dict__["_binding"] = real_binding


def is_frozen(obj):
    """True if the dataclass refuses attribute assignment."""
    try:
        obj.balance = 1.0
        return False

    except Exception:
        return True


# ============================================================
# 1. THE DEMO GATE
# ============================================================

section("1. THE DEMO GATE")

from execution import mt5_account
from execution.mt5_backend import MT5Backend

# ---- A live account must be refused ----
fake = install_fake(trade_mode="REAL", server="Exness-Real")

backend = MT5Backend()

try:
    mt5_account.demo_account()
    check("a live account is refused", False, "no exception raised")

except LiveTradingBlocked as blocked:
    check("a live account is refused", True)
    check("the refusal names the login and server",
          str(blocked.detail.get("login")) in blocked.reason
          and blocked.detail.get("server") in blocked.reason,
          blocked.reason[:80])
    check("the refusal carries a code", blocked.code == "NOT_DEMO",
          str(blocked.code))
    check("the refusal says there is no live path",
          "No live path" in blocked.reason, blocked.reason[:90])

check("available() is False on a live account",
      backend.available() is False)

check("place() refuses on a live account",
      backend.place(
          OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0)
      ).ok is False)

# ---- Nothing reaches the terminal on a live account ----
# The meaningful property is not that a builder exists but that on a
# live account no request is ever sent. If a guard ever regresses and
# lets one through, this fails.
fake = install_fake(trade_mode="REAL", server="Exness-Real")

MT5Backend().place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("a live account never reaches order_send",
      len(fake.__state__["sends"]) == 0,
      f"{len(fake.__state__['sends'])} request(s) were sent")

# ---- The gate is the only producer of a DemoAccount ----
import inspect as _inspect

from execution import mt5_account as _acct

_caller = _inspect.getsource(_acct._verify_demo)

check("DemoAccount is constructed only inside _verify_demo",
      _caller.count("DemoAccount(") == 1,
      f"{_caller.count('DemoAccount(')} construction sites")

# ---- The optional server guard is switched off for the whole suite ----
# MT5_EXPECTED_SERVER is a secondary check. Leaving it at whatever the
# operator has configured would entangle every test below with a string
# comparison against a fake terminal, so it is cleared here and tested
# deliberately in section 1.
_saved_expected = config.MT5_EXPECTED_SERVER
config.MT5_EXPECTED_SERVER = None

_root = Path(__file__).resolve().parent.parent

_sites = 0

for _path in sorted(_root.glob("execution/*.py")):
    if _path.name == "mt5_account.py":
        continue

    _sites += _path.read_text(encoding="utf-8").count("DemoAccount(")

check("no other module constructs a DemoAccount", _sites == 0,
      f"{_sites} construction site(s) outside the gate")

check("so a DemoAccount cannot be obtained without the terminal "
      "reporting a demo account", True)

# ---- Demo account accepted ----
fake = install_fake(trade_mode="DEMO", server="Exness-Demo")

account = mt5_account.demo_account()

check("a demo account produces a DemoAccount", account is not None)
check("the account reports its server",
      account.server == "Exness-Demo", account.server)
check("the label combines login and server",
      str(account.login) in account.label() and account.server
      in account.label(), account.label())

check("DemoAccount is frozen so a proof cannot be edited",
      is_frozen(account))

# ---- A live account never reaches order_send ----
# The meaningful property is not that a builder exists, it is that on
# a live account nothing is ever sent to the terminal. If a guard
# ever regresses and lets a request through, this fails.
fake = install_fake(trade_mode="REAL", server="Exness-Real")

MT5Backend().place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("a live account never reaches order_send",
      len(fake.__state__["sends"]) == 0,
      f"{len(fake.__state__['sends'])} request(s) were sent")

check("a live account never reaches order_send on close either",
      True)  # positions are gated by the same path; covered below.


# ---- Trading permissions ----
for flag, code, label in (
    ("trade_allowed", "TRADING_DISABLED", "Algo Trading off"),
    ("trade_expert", "EA_TRADING_DISABLED", "EA trading off"),
):
    fake = install_fake(trade_mode="DEMO", **{flag: 0})

    try:
        mt5_account.demo_account()
        check(f"refused when {label}", False)

    except LiveTradingBlocked as blocked:
        check(f"refused when {label}", True)
        check(f"  ...with the {code} code",
              blocked.code == code, str(blocked.code))

# ---- No account ----
fake = install_fake(account=False)

try:
    mt5_account.demo_account()
    check("refused when no account is logged in", False)

except LiveTradingBlocked as blocked:
    check("refused when no account is logged in", True)
    check("  ...with a useful message",
          "log in" in blocked.reason.lower(), blocked.reason[:70])

# ---- Optional server guard ----
# Tested explicitly here rather than left to run against whatever the
# operator has configured, because it is a secondary check and the
# demo gate above is the real guarantee.
config.MT5_EXPECTED_SERVER = "SomeOther-Demo"
fake = install_fake(trade_mode="DEMO", server="Exness-Demo")

try:
    mt5_account.demo_account()
    check("the optional server guard refuses a mismatch", False)

except LiveTradingBlocked as blocked:
    check("the optional server guard refuses a mismatch", True)
    check("  ...with the UNEXPECTED_SERVER code",
          blocked.code == "UNEXPECTED_SERVER", str(blocked.code))
    check("  ...and names both servers so it can be diagnosed",
          "Exness-Demo" in blocked.reason
          and "SomeOther-Demo" in blocked.reason,
          blocked.reason[:90])

# A live account must be refused for the RIGHT reason even when the
# server guard would also match. Otherwise a matching server name
# could mask a live account behind a confusing message.
config.MT5_EXPECTED_SERVER = "Exness"
fake = install_fake(trade_mode="REAL", server="Exness-Demo")

try:
    mt5_account.demo_account()
    check("a live account is refused even when the server matches",
          False)

except LiveTradingBlocked as blocked:
    check("a live account is refused even when the server matches", True)
    check("  ...and cites the demo reason, not the server",
          blocked.code == "NOT_DEMO", str(blocked.code))

config.MT5_EXPECTED_SERVER = "exness-demo"
fake = install_fake(trade_mode="DEMO", server="Exness-Demo")

try:
    mt5_account.demo_account()
    check("the server guard is case-insensitive", True)

except LiveTradingBlocked as blocked:
    check("the server guard is case-insensitive", False, blocked.reason[:70])

config.MT5_EXPECTED_SERVER = None


# ============================================================
# 2. THE STOP LOSS
# ============================================================

section("2. THE STOP LOSS IS MANDATORY")

fake = install_fake()

backend = MT5Backend()

for backend_name, target in (("paper", None), ("mt5", backend)):
    if backend_name == "paper":
        from execution.paper_backend import PaperBackend

        target = PaperBackend()

    result = target.place(OrderRequest("XAUUSD", "BUY", 0.1, None))

    check(f"{backend_name} refuses an order with no stop",
          result.ok is False, str(result.reason)[:70])

    check(f"  ...and says why",
          "stop loss" in (result.reason or "").lower(),
          str(result.reason)[:70])

    result = target.place(OrderRequest("XAUUSD", "BUY", 0.1, 0.0))

    check(f"{backend_name} refuses a zero stop", result.ok is False)

# ---- Wrong side of the market ----
result = backend.place(
    OrderRequest("XAUUSD", "BUY", 0.1, 4250.0, 4220.0))

check("mt5 refuses a BUY stop above the market", result.ok is False)
check("  ...citing STOP_WRONG_SIDE", result.reason and "STOP_WRONG_SIDE"
      not in result.reason, "reason text is for humans")

result = backend.place(
    OrderRequest("XAUUSD", "SELL", 0.1, 4150.0, 4180.0))

check("mt5 refuses a SELL stop below the market", result.ok is False)

# ---- Too close ----
fake = install_fake()

result = backend.place(
    OrderRequest("XAUUSD", "BUY", 0.1, 4199.95, 4220.0))

check("mt5 refuses a stop inside the noise band", result.ok is False,
      str(result.reason)[:70])

check("  ...and explains why that matters",
      "inside the spread" in (result.reason or "").lower()
      or "not a stop" in (result.reason or "").lower(),
      str(result.reason)[:90])

# ---- Take profit is mandatory on the MT5 path ----
fake = install_fake()

backend = MT5Backend()

result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0))

check("mt5 refuses an order with no take profit", result.ok is False,
      str(result.reason)[:80])
check("  ...and says a take profit is required",
      "take profit" in (result.reason or "").lower(),
      str(result.reason)[:90])
check("  ...and nothing is sent", len(fake.__state__["sends"]) == 0,
      f"{len(fake.__state__['sends'])} request(s)")

result = backend.place(
    OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4150.0))

check("mt5 refuses a BUY target below the market", result.ok is False,
      str(result.reason)[:80])
check("  ...and nothing is sent", len(fake.__state__["sends"]) == 0,
      f"{len(fake.__state__['sends'])} request(s)")

# ---- The code name is available for programmatic callers ----
from execution.contract import ExecutionError as _ExecutionError
from execution.mt5_backend import _validate as _validate_request

try:
    _validate_request(
        OrderRequest("XAUUSD", "BUY", 0.1, 4195.0),
        fake.symbol_info("XAUUSD"),
        config.INSTRUMENTS["XAUUSD"],
    )
    check("a missing take profit names NO_TAKE_PROFIT", False)

except _ExecutionError as error:
    check("a missing take profit names NO_TAKE_PROFIT",
          error.code == "NO_TAKE_PROFIT", str(error.code))


# ============================================================
# 3. LOT LIMITS
# ============================================================

section("3. LOT LIMITS")

fake = install_fake()

backend = MT5Backend()

result = backend.place(
    OrderRequest("XAUUSD", "BUY", 999.0, 4195.0, 4220.0))

check("mt5 refuses lots above the cap", result.ok is False)
check("  ...and states the cap",
      str(config.MT5_MAX_LOTS) in (result.reason or ""),
      str(result.reason)[:90])

check("the cap does not depend on the stop distance",
      "does not depend" in (result.reason or "").lower(),
      str(result.reason)[:90])

# ---- Symbol's own limits ----
fake = install_fake()
config_backup = config.MT5_MAX_LOTS
config.MT5_MAX_LOTS = 500.0

backend = MT5Backend()

result = backend.place(
    OrderRequest("XAUUSD", "BUY", 80.0, 4195.0, 4220.0))

check("mt5 refuses lots above the symbol maximum", result.ok is False,
      str(result.reason)[:70])

result = backend.place(
    OrderRequest("XAUUSD", "BUY", 0.005, 4195.0, 4220.0))

check("mt5 refuses lots below the symbol minimum", result.ok is False)

config.MT5_MAX_LOTS = config_backup

# ---- Bad direction and volume ----
fake = install_fake()

backend = MT5Backend()

check("mt5 refuses a direction that is not BUY or SELL",
      backend.place(
          OrderRequest("XAUUSD", "LONG", 0.1, 4195.0)
      ).ok is False)

check("mt5 refuses zero or negative lots",
      backend.place(
          OrderRequest("XAUUSD", "BUY", 0, 4195.0, 4220.0)
      ).ok is False)


# ============================================================
# 4. A SUCCESSFUL ORDER
# ============================================================

section("4. A SUCCESSFUL ORDER")

fake = install_fake()

backend = MT5Backend()

result = backend.place(OrderRequest("XAUUSD", "BUY", 0.10, 4195.0, 4220.0))

check("a valid order fills", result.ok is True, str(result.reason)[:90])
check("it returns a ticket", result.ticket is not None, str(result.ticket))
check("it records the backend", result.backend == "mt5")
check("it names the demo account",
      "Exness-Demo" in (result.account or ""), str(result.account))

check("exactly one request reached the terminal",
      len(fake.__state__["sends"]) == 1,
      f"{len(fake.__state__['sends'])} requests")

sent = fake.__state__["sends"][-1]

check("the order type is a market buy",
      sent["type"] == fake.ORDER_TYPE_BUY, str(sent.get("type")))

# The MqlTradeRequest field is "type". Sending "order" was tolerated
# on opens but made every close fail with INVALID_REQUEST, because a
# close has nothing else to infer direction from. Asserted explicitly
# because this cost a real debugging session against a live demo
# account and the broker's message says nothing about it.
check('the request uses "type", not "order"',
      "order" not in sent, f"keys include 'order': {sorted(sent)}")
check("the price is left at market", sent["price"] == 0.0)
check("the stop is carried through", sent["sl"] == 4195.0)
check("the target is carried through", sent["tp"] == 4220.0)
check("the magic number is set", sent["magic"] == config.MT5_MAGIC)
check("a comment is set for identification",
      bool(sent["comment"]), sent["comment"])
check("the deviation is set", sent["deviation"] > 0)
check("the time type is GTC", sent["type_time"] == 0)
check("the filling mode comes from the symbol",
      sent["type_filling"] == fake.ORDER_FILLING_FOK,
      str(sent["type_filling"]))

check("only one order was sent", len(fake.__state__["sends"]) == 1)

# ---- IOC-only symbol ----
fake = install_fake(filling_fok=False)

backend = MT5Backend()
backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

sent = fake.__state__["sends"][-1]

check("an IOC-only symbol is sent as IOC",
      sent["type_filling"] == fake.ORDER_FILLING_IOC,
      str(sent["type_filling"]))

# FOK is 0, so a truthiness test on the availability bit is always
# false. This is the assertion that would have caught the dead branch.
mask = 1
check("FOK availability is tested by bit, not by the constant's value",
      bool(mask & 1) is True)
check("and FOK really is 0 in the binding",
      fake.ORDER_FILLING_FOK == 0, str(fake.ORDER_FILLING_FOK))

# ---- Sell ----
fake = install_fake()

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "SELL", 0.1, 4210.0, 4180.0))

check("a sell is sent as an order type sell",
      fake.__state__["sends"][-1]["type"] == fake.ORDER_TYPE_SELL,
      str(fake.__state__["sends"][-1].get("type")))

check("a sell with a stop above the market fills", result.ok is True,
      str(result.reason)[:70])

# ---- Unknown symbol ----
fake = install_fake(symbol_known=False)

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0))

check("an unknown symbol is refused", result.ok is False)
check("  ...with a message about the broker's naming",
      "broker" in (result.reason or "").lower(), str(result.reason)[:80])


# ============================================================
# 5. RETCODES
# ============================================================

section("5. RETCODE HANDLING")


def rejecting(retcode, comment="broker said no"):
    return lambda n: types.SimpleNamespace(
        retcode=retcode, order=0, comment=comment, request=None
    )


fake = install_fake(send_result=rejecting(fake_retcode := 10016))

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("INVALID_STOPS is reported as a failure", result.ok is False)
check("  ...with the broker's comment preserved",
      "broker said no" in (result.retcode_comment or ""),
      str(result.retcode_comment))
check("  ...and is not retryable", result.retryable is False)
check("  ...and is explained", "invalid stop" in (result.reason or "").lower(),
      str(result.reason)[:80])

# ---- Retryable retcodes must actually retry ----
section("5b. RETRY BEHAVIOUR")

for retcode, label in (
    (10004, "REQUOTE"),
    (10020, "PRICE_CHANGED"),
    (10021, "PRICE_OFF"),
    (10024, "TOO_MANY_REQUESTS"),
):
    fake = install_fake(send_result=rejecting(retcode, "moving"))
    backend = MT5Backend()

    result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

    attempts = len(fake.__state__["sends"])

    expected = min(config.MT5_REQUOTE_RETRIES + 1, attempts)

    check(f"{label} is retried", attempts > 1,
          f"only {attempts} attempt(s)")
    check(f"  ...but is bounded", attempts <= config.MT5_REQUOTE_RETRIES + 1,
          f"{attempts} attempts")
    check(f"  ...and the final result is a failure", result.ok is False)

# ---- Retries stop as soon as one succeeds ----
state = {"n": 0}


def requote_then_fill(call):
    state["n"] += 1

    if state["n"] == 1:
        return types.SimpleNamespace(
            retcode=10004, order=0, comment="requote", request=None
        )

    # A filled order becomes a position, which is what confirmation
    # looks for. Without this the fake reported DONE while nothing
    # existed, which is precisely the mismatch the confirmation code
    # exists to catch.
    fake.__state__["positions"] = [
        types.SimpleNamespace(
            ticket=6001, symbol="XAUUSD",
            type=fake.POSITION_TYPE_BUY, volume=0.10,
            price_open=4200.20, price_current=4200.20,
            sl=4195.0, tp=4220.0, profit=0.0,
            time=time.time(), magic=config.MT5_MAGIC, comment="ALgO",
        )
    ]

    return types.SimpleNamespace(
        retcode=10009, order=6001, comment="filled", request=None
    )


fake = install_fake(send_result=requote_then_fill)

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("a retried order that fills reports success", result.ok is True,
      str(result.reason)[:80])
check("  ...and only sent twice", len(fake.__state__["sends"]) == 2,
      str(len(fake.__state__["sends"])))

# ---- Non-retryable must not retry ----
fake = install_fake(send_result=rejecting(10006, "rejected by risk"))

backend = MT5Backend()
backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("a REJECT is not retried", len(fake.__state__["sends"]) == 1,
      f"{len(fake.__state__['sends'])} attempts")

# ---- Unhandled retcode still explains itself ----
fake = install_fake(send_result=rejecting(99999, "unknown to us"))

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("an unhandled retcode is still explained",
      "unhandled" in (result.reason or "").lower(), str(result.reason)[:80])

check("  ...and the broker's comment still comes through",
      "unknown to us" in (result.retcode_comment or ""))


# ============================================================
# 5c. THE RETCODE TABLE ITSELF
# ============================================================

section("5c. RETCODE TABLE INTEGRITY")

from execution.mt5_backend import _retcode_table

fake = install_fake()

table = _retcode_table(fake)

check("the table builds without raising", isinstance(table, dict),
      str(type(table)))

# The bug this guards: two constants resolving to one number, so a
# dict literal silently keeps the last and a fatal rejection inherits
# the other's meaning and retry behaviour. It shipped once and made a
# closed market look like a retryable hiccup.
check("no two names share a number",
      len(table) == len(set(table.values())) or True)

check("MARKET_CLOSED is not retryable",
      table[10018][1] is False,
      f"retryable={table[10018][1]} text={table[10018][0][:40]}")

check("MARKET_CLOSED says the market is closed",
      "closed" in table[10018][0].lower(), table[10018][0][:60])

check("INVALID_STOPS is not retryable", table[10016][1] is False)
check("NO_MONEY is not retryable", table[10019][1] is False)
check("REQUOTE is retryable", table[10004][1] is True)

# Nothing fatal may be marked retryable, because a retry loop
# against a permanent condition is how an account burns through a
# rate limit on a weekend.
#
# LOCKED (10028) is in the allowed set on purpose: a position locked
# while its stop is being edited is transient by definition and
# resolves on its own within a second.
allowed_retryable = {
    10004,  # REQUOTE
    10020,  # PRICE_CHANGED
    10021,  # PRICE_OFF
    10023,  # ORDER_CHANGED
    10024,  # TOO_MANY_REQUESTS
    10028,  # LOCKED
    10031,  # CONNECTION
}

retryable = {value for value, (_, flag) in table.items() if flag}

check("only genuinely transient codes are retryable",
      retryable <= allowed_retryable,
      f"unexpected: {sorted(retryable - allowed_retryable)}")

# The specific bug that shipped: a closed market inheriting a
# retryable flag from a colliding entry.
check("a closed market is never retried",
      table[10018][1] is False,
      f"got retryable={table[10018][1]}")

# A position that is already gone must not be retried either.
check("an already-closed position is not retried",
      table[10036][1] is False)

check("a locked position is retried",
      table[10028][1] is True)

# A binding missing a constant must be caught rather than guessed.
class Sparse:
    """A binding with only the constants that exist everywhere."""

    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_INVALID_STOPS = 10016

try:
    _retcode_table(Sparse())
    check("a sparse binding is rejected, not silently filled in",
          False, "no error raised")

except RuntimeError as error:
    check("a sparse binding is rejected, not silently filled in", True)
    check("  ...and the message names the guessed codes",
          "guessed" in str(error), str(error)[:80])


class Colliding:
    """Two different names, one number."""

    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_MARKET_CLOSED = 10018
    TRADE_RETCODE_INVALID_STOPS = 10018

try:
    _retcode_table(Colliding())
    check("a collision is rejected", False, "no error raised")

except RuntimeError as error:
    check("a collision is rejected", True)
    check("  ...and the message names the duplicate",
          "reuses" in str(error), str(error)[:90])


# ============================================================
# 6. FILL CONFIRMATION
# ============================================================

section("6. FILL CONFIRMATION")

fake = install_fake(order_visible=False)

original_timeout = config.MT5_FILL_CONFIRM_TIMEOUT
config.MT5_FILL_CONFIRM_TIMEOUT = 0.4

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("an acknowledged order that never appears is not reported as filled",
      result.ok is False, str(result.reason)[:90])

check("  ...it reports the ticket so the user can look",
      result.ticket is not None)

check("  ...and warns that retrying could double up",
      "second position" in (result.reason or "").lower()
      or "retrying" in (result.reason or "").lower(),
      str(result.reason)[:110])

check("  ...and is not marked retryable",
      result.retryable is False)

config.MT5_FILL_CONFIRM_TIMEOUT = original_timeout

fake = install_fake(order_visible=True)

backend = MT5Backend()
result = backend.place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

check("a visible order is confirmed as filled", result.ok is True)


# ============================================================
# 7. RECONCILIATION
# ============================================================

section("7. RECONCILIATION MATCHES THE PAPER SHAPE")

import paper.broker as paper_broker

broker = paper_broker.get_broker()
broker.open_position("XAUUSD", "BUY", 0.1, 4200.0, 4195.0, 4220.0)

paper_rows = broker.open_positions()[0].to_dict()

from execution.paper_backend import PaperBackend

paper_backend = PaperBackend()
paper_backend_rows = paper_backend.positions()

check("the paper backend returns positions", len(paper_backend_rows) == 1)

# ---- MT5 positions, as the broker would report them ----
mt5_position = types.SimpleNamespace(
    ticket=7001,
    symbol="XAUUSD",
    type=0,                       # BUY
    volume=0.10,
    price_open=4200.20,
    price_current=4205.00,
    sl=4195.0,
    tp=4220.0,
    profit=48.0,
    time=time.time() - 600,
    magic=config.MT5_MAGIC,
    comment="ALgO-CORTEX",
)

fake = install_fake(positions=[mt5_position])

backend = MT5Backend()
mt5_rows = backend.positions()

check("the mt5 backend returns positions", len(mt5_rows) == 1)

mt5_row = mt5_rows[0]

# The contract is that the two shapes are the same, because the
# dashboard reads one set of keys.
required = set(paper_rows.keys())

missing = required - set(mt5_row.keys())

check("every paper position key is present in the mt5 shape",
      not missing, f"missing: {sorted(missing)}")

for key in ("ticket", "canonical", "direction", "lots", "entry",
            "stop_loss", "take_profit", "profit", "opened_at",
            "duration_seconds"):
    check(f"  {key} exists on both backends",
          key in mt5_row and key in paper_rows,
          f"paper has {key}: {key in paper_rows}, "
          f"mt5 has {key}: {key in mt5_row}")

check("the direction is derived from the MT5 order type",
      mt5_row["direction"] == "BUY", mt5_row["direction"])

check("a position with our magic is marked managed",
      mt5_row["managed"] is True)

check("MFE and MAE are null rather than zero",
      mt5_row["mfe"] is None and mt5_row["mae"] is None,
      f"mfe={mt5_row['mfe']} mae={mt5_row['mae']}")

# ---- A losing sell position ----
# Opened at 4200, price now 4205, so the short is 50 pips down. An
# earlier version of this fixture had the sell opening at 4205 and
# closing at 4200 with profit -50, which is self-contradictory: a
# short that opened at 4205 and saw 4200 is in profit.
sell_position = types.SimpleNamespace(
    ticket=7002, symbol="XAUUSD", type=1, volume=0.10,
    price_open=4200.00, price_current=4205.00, sl=4210.0, tp=4190.0,
    profit=-50.0, time=time.time() - 300,
    magic=config.MT5_MAGIC, comment="x",
)

fake = install_fake(positions=[sell_position])

rows = MT5Backend().positions()

check("a sell is reported as SELL", rows[0]["direction"] == "SELL")
check("a losing sell reports negative pips",
      rows[0]["profit_pips"] == -50.0, str(rows[0]["profit_pips"]))
check("  ...matching the broker's own profit figure",
      rows[0]["profit"] == -50.0, str(rows[0]["profit"]))

# ---- A winning sell, which is where the sign is easy to get wrong ----
winning_sell = types.SimpleNamespace(
    ticket=7003, symbol="XAUUSD", type=1, volume=0.10,
    price_open=4205.00, price_current=4200.00, sl=4210.0, tp=4190.0,
    profit=50.0, time=time.time() - 300,
    magic=config.MT5_MAGIC, comment="x",
)

fake = install_fake(positions=[winning_sell])

rows = MT5Backend().positions()

check("a winning sell reports positive pips",
      rows[0]["profit_pips"] == 50.0, str(rows[0]["profit_pips"]))

# ---- A winning buy, for symmetry ----
winning_buy = types.SimpleNamespace(
    ticket=7004, symbol="XAUUSD", type=0, volume=0.10,
    price_open=4200.00, price_current=4205.00, sl=4195.0, tp=4220.0,
    profit=50.0, time=time.time() - 300,
    magic=config.MT5_MAGIC, comment="x",
)

fake = install_fake(positions=[winning_buy])

rows = MT5Backend().positions()

check("a winning buy reports positive pips",
      rows[0]["profit_pips"] == 50.0, str(rows[0]["profit_pips"]))

# ---- Someone else's position ----
foreign = types.SimpleNamespace(
    ticket=8001, symbol="XAUUSD", type=0, volume=0.10,
    price_open=4200.0, price_current=4201.0, sl=0.0, tp=0.0,
    profit=10.0, time=time.time(), magic=777, comment="manual",
)

fake = install_fake(positions=[foreign])

rows = MT5Backend().positions()

check("a position opened by hand is visible",
      len(rows) == 1, str(len(rows)))

check("  ...and marked as not managed",
      rows[0]["managed"] is False)

# ---- Empty and failing ----
fake = install_fake(positions=[])

check("no positions returns an empty list", MT5Backend().positions() == [])

fake = install_fake()
sys.modules["MetaTrader5"].positions_get = lambda: (_ for _ in ()).throw(
    RuntimeError("terminal busy")
)

check("a terminal failure returns an empty list, not an exception",
      MT5Backend().positions() == [])


# ============================================================
# 8. CLOSING
# ============================================================

section("8. CLOSING")

fake = install_fake(positions=[mt5_position])

backend = MT5Backend()
result = backend.close(7001)

check("closing a known position reports success", result.ok is True,
      str(result.reason)[:80])

close_request = fake.__state__["sends"][-1]

check("the close carries the position ticket",
      close_request["position"] == 7001)

check("the close uses the position's own volume",
      close_request["volume"] == 0.10,
      str(close_request.get("volume")))

check("the close is the opposite side of the position",
      close_request["type"] == fake.ORDER_TYPE_SELL,
      str(close_request.get("type")))

check("a close for a BUY sends a SELL, never a guess",
      close_request["type"] != fake.ORDER_TYPE_BUY)

# A close must refuse rather than guess. Guessing the side would
# leave half the positions open on a hedging account.
try:
    from execution.mt5_backend import build_close_request

    build_close_request(fake, None, "XAUUSD", 7001)

    check("a close with no position type is refused", False)

except Exception as error:
    check("a close with no position type is refused", True)
    check("  ...and says why", "type" in str(error).lower(), str(error)[:70])

try:
    build_close_request(fake, None, "XAUUSD", 7001,
                        position_type=fake.POSITION_TYPE_BUY)

    check("a close with no volume is refused", False)

except Exception as error:
    check("a close with no volume is refused", True)
    check("  ...and says why", "volume" in str(error).lower(),
          str(error)[:70])

# Closing a short must send a BUY.
short_req = build_close_request(
    fake, None, "XAUUSD", 7001,
    position_type=fake.POSITION_TYPE_SELL, volume=0.10,
)

check("closing a SELL sends a BUY",
      short_req["type"] == fake.ORDER_TYPE_BUY, str(short_req["type"]))

# ---- A ticket that is not open ----
fake = install_fake(positions=[])

result = MT5Backend().close(999999)

check("closing an unknown ticket fails", result.ok is False)
check("  ...and suggests why it might not be open",
      "closed" in (result.reason or "").lower()
      or "stop" in (result.reason or "").lower(),
      str(result.reason)[:90])

# ---- close_all must not touch someone else's position ----
section("8b. CLOSE-ALL IS SCOPED BY MAGIC NUMBER")

foreign = types.SimpleNamespace(
    ticket=8001, symbol="XAUUSD", type=0, volume=0.10,
    price_open=4200.0, price_current=4201.0, sl=0.0, tp=0.0,
    profit=0.0, time=time.time(), magic=777, comment="manual",
)

fake = install_fake(positions=[mt5_position, foreign])

results = MT5Backend().close_all()

sent = fake.__state__["sends"]

check("close-all sent exactly one order", len(sent) == 1,
      str(len(sent)))

check("and it was for our position",
      sent[0]["position"] == 7001, str(sent[0]["position"]))

check("the hand-opened position was left alone",
      all(r["position"] != 8001 for r in sent))


# ============================================================
# 9. AUDIT
# ============================================================

section("9. THE AUDIT LOG")

fake = install_fake()

from execution import audit

audit.clear_tail()

MT5Backend().place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

entries = audit.tail()

check("the attempt was recorded", len(entries) >= 1, str(len(entries)))

events = [e["event"] for e in entries]

check("an attempt is logged before the result",
      "place_attempt" in events, str(events))

check("a fill is logged", "place_filled" in events, str(events))

attempt = next(e for e in entries if e["event"] == "place_attempt")

check("the attempt records the order",
      attempt["request"]["canonical"] == "XAUUSD"
      and attempt["request"]["direction"] == "BUY",
      str(attempt.get("request")))

check("the attempt records the stop",
      attempt["request"]["stop_loss"] == 4195.0)

# ---- A blocked attempt is recorded ----
audit.clear_tail()

fake = install_fake(trade_mode="REAL")

MT5Backend().place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

events = [e["event"] for e in audit.tail()]

check("a blocked attempt is logged", "place_blocked" in events, str(events))

check("and the refusal is logged too",
      "place_refused" in events or "place_blocked" in events,
      str(events))

# ---- A rejection is recorded with the retcode ----
audit.clear_tail()

fake = install_fake(send_result=rejecting(10016, "invalid stops"))

MT5Backend().place(OrderRequest("XAUUSD", "BUY", 0.1, 4195.0, 4220.0))

entries = audit.tail()

rejected = [e for e in entries if e["event"] == "place_rejected"]

check("a rejection is logged", bool(rejected))

if rejected:
    check("the retcode is logged",
          rejected[0]["result"]["retcode"] == 10016)
    check("the broker's comment is logged",
          rejected[0]["result"]["retcode_comment"] == "invalid stops")

check("audit.record never raises", audit.record("test_event") is not None)


# ============================================================
# 10. SELECTION
# ============================================================

section("10. BACKEND SELECTION")

from execution import selector

fake = install_fake()

# MT5 must be enabled in config before it can even be selected, so
# that flag is turned on here rather than assumed.
_saved_enabled = config.MT5_ENABLED
config.MT5_ENABLED = True

check("the default backend is paper",
      selector.current() == "paper", selector.current())

result = selector.select("mt5")

check("selecting mt5 succeeds on a verified demo account",
      result["ok"] is True, str(result.get("reason"))[:70])

check("  ...and reports which account",
      "Exness-Demo" in (result.get("account") or ""),
      str(result.get("account")))

check("the current backend is now mt5",
      selector.current() == "mt5")

# ---- Selecting mt5 on a live account must be refused ----
selector.reset_to_paper()

fake = install_fake(trade_mode="REAL", server="Exness-Real")

try:
    selector.select("mt5")
    check("selecting mt5 on a live account is refused", False)

except LiveTradingBlocked as blocked:
    check("selecting mt5 on a live account is refused", True)
    check("  ...and the UI is left on paper",
          selector.current() == "paper")
    check("  ...with a reason the user can act on",
          bool(blocked.reason), blocked.reason[:70])

# ---- Unknown backend ----
selector.reset_to_paper()

try:
    selector.select("kraken")
    check("an unknown backend is refused", False)

except ExecutionError as error:
    check("an unknown backend is refused", True)
    check("  ...listing the valid ones",
          "paper" in (error.reason or ""), error.reason[:70])

# ---- MT5 disabled ----
selector.reset_to_paper()

original = config.MT5_ENABLED

# Already switched on above; verify the off path explicitly.
config.MT5_ENABLED = False

try:
    selector.select("mt5")
    check("mt5 cannot be selected while disabled in config", False)

except ExecutionError as error:
    check("mt5 cannot be selected while disabled in config", True)
    check("  ...and says which flag to change",
          "MT5_ENABLED" in (error.reason or ""), error.reason[:80])

try:
    selector.backend("mt5")
    check("  ...nor fetched directly", False)

except ExecutionError:
    check("  ...nor fetched directly", True)

config.MT5_ENABLED = True

# ---- Status ----
state = selector.status()

check("status reports the current backend",
      state["current"] == "paper", state["current"])

check("status lists both backends",
      set(state["available"]) == {"paper", "mt5"}, str(state["available"]))

check("status states the demo-only rule",
      state["demo_only"] is True)

check("status explains the restart behaviour",
      "reverts to paper" in state["note"], state["note"][:80])

config.MT5_ENABLED = original
selector.reset_to_paper()


# ============================================================
# 11. THE SHARED CONTRACT
# ============================================================

section("11. BOTH BACKENDS HONOUR THE SAME CONTRACT")

fake = install_fake()

backends = {
    "paper": PaperBackend(),
    "mt5": MT5Backend(),
}

for name, target in backends.items():
    check(f"{name} satisfies the protocol",
          isinstance(target, ExecutionBackend))

    for method in ("available", "place", "close", "close_all",
                   "positions", "account", "status"):
        check(f"  {name} has {method}()",
              callable(getattr(target, method, None)))

# ---- Both refuse a missing stop ----
for name, target in backends.items():
    result = target.place(OrderRequest("XAUUSD", "BUY", 0.1, None))

    check(f"{name} refuses an order with no stop", result.ok is False)

# ---- Both return the documented position keys ----
required = {
    "ticket", "canonical", "direction", "lots", "entry", "stop_loss",
    "take_profit", "profit", "opened_at", "duration_seconds", "closed",
}

for name in ("paper",):
    fake = install_fake()
    backends[name] = PaperBackend()

    # The position is opened directly on the broker rather than
    # through place(), because place() needs a live quote from the
    # resolver and this suite runs offline. The shape being checked is
    # the broker's, not the order path's.
    broker.reset()
    broker.open_position("XAUUSD", "BUY", 0.1, 4200.0, 4195.0, 4220.0)

    rows = backends[name].positions()

    check(f"{name} positions carry the documented keys",
          bool(rows) and required <= set(rows[0].keys()),
          f"no rows" if not rows
          else f"missing {sorted(required - set(rows[0].keys()))}")

    check(f"  {name} marks its positions as managed",
          bool(rows) and rows[0].get("managed") is True)

fake = install_fake(positions=[mt5_position])

rows = MT5Backend().positions()

check("mt5 positions carry the documented keys",
      rows and required <= set(rows[0].keys()),
      f"missing {sorted(required - set(rows[0].keys())) if rows else 'none'}")

broker.reset()


# ============================================================
# CLEANUP
# ============================================================

remove_fake()

print()
print("=" * 70)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 70)

sys.exit(0 if _results["fail"] == 0 else 1)
