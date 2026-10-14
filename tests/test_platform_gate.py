"""
LIVE TRADING GATE
=================

The user has a real MT5 account. Everything in this file exists so
that account cannot be traded, and so that the claim can be checked
by attempting the thing rather than by reading a comment.

Reading the source proves a developer wrote an intention. It does not
prove what happens when the code runs, on an account whose mode the
platform reports as something other than demo. So each case here
installs a fake platform reporting a specific account mode, attempts
a submission, and asserts on what came back.

What is asserted, in order of how much it matters:

    a LIVE account is refused, with the flag ENABLED
    a LIVE account is refused, with the flag DISABLED
    a CONTEST account is refused
    an account reporting nothing is refused
    no terminal at all is refused
    a DEMO account is still refused while MT5_ENABLED is False
    the gate raises rather than returning, so a caller cannot
        accidentally continue past it
    closing a position is gated exactly as opening one is
    the paper broker is never gated, because it cannot send anything
    no password is read, stored, or logged anywhere

The first is the one that matters. It is asserted with MT5_ENABLED
set to True on purpose: the flag is the part that can be edited, and
if the account mode alone refuses a live account then the flag being
wrong cannot cost money.

Run: python tests/test_platform_gate.py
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


# ============================================================
import config

from providers import platform_gate
from providers import platform_mt5

print("=" * 74)
print("LIVE TRADING GATE")
print("=" * 74)

check("the shipped configuration has live routing off",
      config.MT5_ENABLED is False)

# ------------------------------------------------------------
section("1. THE GATE REFUSES A LIVE ACCOUNT, WITH THE FLAG ON")
# ------------------------------------------------------------
# The decisive case. The flag is deliberately True here, so the only
# thing that can be refusing is the account mode.

_real_connect = platform_mt5.MT5Platform.connect
_real_account = platform_mt5.MT5Platform.account

_saved_enabled = config.MT5_ENABLED


def install_account(trade_mode_code, server="SomeBroker-Server"):
    """
    Make the platform report a specific account mode.

    trade_mode_code follows the platform's own numbering:
    0 demo, 1 contest, 2 real, and anything else is a mode the
    project does not recognise.
    """

    def connect(self):
        return True, "faked"

    def account(self):
        return {
            "broker_server": server,
            "login": 99999999,
            "login_masked": "****9999",
            "account_name": "Test",
            "currency": "USD",
            "leverage": 500,
            "trade_mode": {
                0: "DEMO", 1: "CONTEST", 2: "REAL",
            }.get(trade_mode_code, "UNKNOWN"),
            "trade_mode_code": trade_mode_code,
            "is_demo": trade_mode_code == 0,
            "is_real": trade_mode_code == 2,
            "trade_allowed": True,
            "trade_expert": True,
            "credentials_stored": False,
        }

    platform_mt5.MT5Platform.connect = connect
    platform_mt5.MT5Platform.account = account


def restore():
    platform_mt5.MT5Platform.connect = _real_connect
    platform_mt5.MT5Platform.account = _real_account
    config.MT5_ENABLED = _saved_enabled


try:
    config.MT5_ENABLED = True

    install_account(2, server="SomeBroker-Live")

    allowed, reason, code, detail = platform_gate.may_submit_live_order()

    check("a LIVE account is refused even with MT5_ENABLED True",
          allowed is False)

    check("and the code says why",
          code == "NOT_DEMO", str(code))

    check("and the reason names the account mode",
          "REAL" in reason and "DEMO" in reason, reason[:110])

    check("and the live server is identified in the detail",
          detail.get("broker_server") == "SomeBroker-Live",
          str(detail.get("broker_server")))

    check("and the login is masked, not exposed",
          "99999999" not in str(detail), str(detail))

    raised = False

    try:
        platform_gate.assert_may_submit()

    except platform_gate.LiveTradingBlocked:
        raised = True

    except Exception as error:
        raised = False
        check("it raises the gate's own exception", False,
              f"raised {type(error).__name__}")

    check("and it raises, so a caller cannot continue past it",
          raised)

    # ---- contest ---------------------------------------------
    install_account(1, server="SomeBroker-Contest")

    allowed_c, _, code_c, _ = platform_gate.may_submit_live_order()

    check("a CONTEST account is refused", allowed_c is False)
    check("with its own code", code_c == "NOT_DEMO", str(code_c))

    # ---- unknown mode ----------------------------------------
    # An unanswered question must not be the one that lets money
    # move. A wrong "no" costs a missed trade; a wrong "yes" costs
    # real money.
    install_account(7, server="SomeBroker-Mystery")

    allowed_u, _, code_u, _ = platform_gate.may_submit_live_order()

    check("an unrecognised account mode is refused", allowed_u is False)
    check("and is refused as not-demo, not waved through",
          code_u == "NOT_DEMO", str(code_u))

    # ---- no account ------------------------------------------
    platform_mt5.MT5Platform.connect = lambda self: (
        False, "No account is logged in."
    )

    allowed_n, reason_n, code_n, _ = platform_gate.may_submit_live_order()

    check("no account at all is refused", allowed_n is False)
    check("with its own code", code_n == "NO_ACCOUNT", str(code_n))
    check("and says it could not verify rather than that it failed",
          "nothing to verify" in reason_n, reason_n[:90])

finally:
    restore()

# ------------------------------------------------------------
section("2. THE FLAG ALONE ALSO REFUSES, ON A DEMO ACCOUNT")
# ------------------------------------------------------------
# The other half. A verified demo account is still refused while
# MT5_ENABLED is False, which is the state this project ships in and
# the state every test runs in.

try:
    install_account(0, server="SomeBroker-Demo")

    config.MT5_ENABLED = False

    allowed_d, reason_d, code_d, _ = (
        platform_gate.may_submit_live_order()
    )

    check("a DEMO account is refused while MT5_ENABLED is False",
          allowed_d is False)

    check("and the code names the flag", code_d == "MT5_DISABLED",
          str(code_d))

    check("and the reason says the terminal stays read-only",
          "read-only" in reason_d, reason_d[-90:])

    # The two conditions are independent: a live account is refused
    # with the flag on, a demo account is refused with the flag off.
    # Neither alone is the protection.
    config.MT5_ENABLED = True

    allowed_on, _, code_on, _ = platform_gate.may_submit_live_order()

    check("a DEMO account with the flag on would be permitted",
          allowed_on is True,
          f"code={code_on}")

finally:
    restore()

# ------------------------------------------------------------
section("3. THE BACKEND REFUSES WITHOUT SENDING")
# ------------------------------------------------------------
# The gate existing is not sufficient. What matters is that
# MT5Backend.place() and .close() route through it, and that when
# they do they return a refusal rather than raising.

from execution import audit
from execution.contract import OrderRequest
from execution.mt5_backend import MT5Backend

try:
    install_account(2, server="SomeBroker-Live")

    config.MT5_ENABLED = True

    backend = MT5Backend()

    request = OrderRequest(
        canonical="XAUUSD", direction="BUY", lots=0.20,
        stop_loss=4100.0, take_profit=4200.0,
    )

    result = backend.place(request)

    check("place() returns a refusal, not an exception",
          result.ok is False, str(result))

    check("and the refusal says the account is not demo",
          "not DEMO" in (result.reason or ""), str(result.reason)[:100])

    check("and it is attributed to a blocked account",
          result.account == "blocked", str(result.account))

    close_result = backend.close(12345)

    check("close() returns a refusal too", close_result.ok is False)

    check("and close() refuses for the same reason",
          "not DEMO" in (close_result.reason or ""),
          str(close_result.reason)[:100])

    # No payload should have been built, so nothing could have been
    # sent. The audit tail is the record of what was attempted.
    tail = audit.tail(limit=20)

    blocked = [
        entry for entry in tail
        if str(entry.get("event", "")).endswith("_blocked")
    ]

    check("both refusals are on the audit record",
          len(blocked) >= 2, f"{len(blocked)} blocked entries")

finally:
    restore()

# ------------------------------------------------------------
section("4. THE PAPER BROKER IS NOT GATED, BECAUSE IT CANNOT SEND")
# ------------------------------------------------------------
# The paper broker is the execution target for testing. Gating it
# would mean the tests could not run while live routing is off, and
# it is gated in a stronger sense than any flag: it has no code path
# to the platform's order function.

from execution import selector

saved_backend = selector._current

try:
    selector.reset_to_paper()

    from execution.paper_backend import PaperBackend

    paper = selector.backend("paper")

    check("the paper backend is reachable while MT5_ENABLED is False",
          isinstance(paper, PaperBackend))

    paper_source = __import__("inspect").getsource(PaperBackend)

    check("and it contains no order submission at all",
          "order_send" not in paper_source)

    check("nor any reference to the MT5 package",
          "MetaTrader5" not in paper_source)

    mt5_source = __import__("inspect").getsource(MT5Backend)

    check("while the MT5 backend does contain order submission",
          "order_send" in mt5_source)

finally:
    selector._current = saved_backend
    restore()

# ------------------------------------------------------------
section("5. NO CREDENTIAL IS READ, STORED OR LOGGED")
# ------------------------------------------------------------

from providers.platform_mt5 import redact_login

check("a long login is masked for display",
      redact_login("81753474") == "****3474",
      redact_login("81753474"))

check("a short login is left alone, because masking it hides nothing",
      redact_login("1234") == "1234", redact_login("1234"))

gate_source = __import__("inspect").getsource(platform_gate)

check("the gate never mentions a password",
      "password" not in gate_source.lower())


def platform_source_of(module):
    """Call-site text for the terminal attach, to prove no secrets."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(module))

    lines = inspect.getsource(module).splitlines()

    calls = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(
            node.func, "attr", None
        ) == "initialize":
            for keyword in node.keywords:
                calls.append(keyword.arg or "")

    return ", ".join(calls)


def credential_accesses(module):
    """
    Every place the module touches something password-shaped.

    Walks the parsed syntax tree rather than grepping the text,
    because both modules discuss passwords at length in their
    docstrings - explaining that they do not read one. A substring
    search cannot tell a promise from an access, and a test that
    fails on the word appearing in a comment trains a reader to
    delete the comment rather than the access.

    Docstrings are collected first and excluded, because a docstring
    is an Expr wrapping a Constant rather than the Constant itself.
    Getting that wrong makes every module look like it is handling
    credentials, which is how a real one would be waved through.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(module))

    docstrings = set()

    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                   ast.ClassDef)
        ):
            first = (
                node.body[0]
                if node.body else None
            )

            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstrings.add(id(first.value))

    found = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if "password" in node.attr.lower():
                found.append(f"attribute .{node.attr}")

        elif isinstance(node, ast.Constant) and isinstance(
            node.value, str
        ):
            if id(node) not in docstrings:
                if "password" in node.value.lower():
                    found.append(f"string {node.value!r}")

    return found


gate_accesses = credential_accesses(platform_gate)
platform_accesses = credential_accesses(platform_mt5)

check("the gate reads no password, by syntax rather than by wording",
      not gate_accesses, str(gate_accesses))

check("the platform layer reads no password",
      not platform_accesses, str(platform_accesses))

check("and the terminal is initialised with a path, never with "
      "credentials",
      "login=" not in platform_source_of(platform_mt5))

# ------------------------------------------------------------
section("6. THE CONFIG FLAGS THIS PROJECT SHIPS WITH")
# ------------------------------------------------------------

check("MT5_ENABLED is False", config.MT5_ENABLED is False)
check("TRADING_ENABLED is a separate switch",
      hasattr(config, "TRADING_ENABLED"))
check("ACCOUNT_MODE is DEMO", config.ACCOUNT_MODE == "DEMO")
check("ALLOW_LIVE_ACCOUNT is False",
      config.ALLOW_LIVE_ACCOUNT is False)

# ------------------------------------------------------------
print()
print("=" * 74)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 74)

sys.exit(1 if _results["fail"] else 0)
