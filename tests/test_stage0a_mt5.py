"""
STAGE 0a, S0-4 - THE SEND-SITE GUARDS AND THE UNRESOLVED-ORDER HALT

Every check here is a drill for a way this project could send an order it
should not, or send one twice after an ambiguous answer. The MT5 binding
is a fake, so nothing reaches a terminal, a broker or a network.

What is proven
--------------
  * A take profit is mandatory on the MT5 path, and on the winning side.
  * TRADING_ENABLED is re-read at the send site, inside the backend.
  * The demo proof (`verify_demo_at_send`) is re-read immediately before
    every `order_send`, including a retry and a close. A REAL account or
    a logged-out terminal (`account_info() is None`) produces ZERO sends.
  * The intent row is written BEFORE the send.
  * An ambiguous send (timeout, exception, nothing, unconfirmed) is sent
    exactly ONCE, marked UNKNOWN, reconciled, and halts new entries when
    it cannot be resolved.
  * Spread and margin are read and can refuse before anything is sent.
  * The pre-send report names the symbol, contract size, leverage,
    margin mode, volume limits, stop/freeze levels and spread.

It does not prove Stage 0b (durable broker reconciliation). The halt
here is process-local and a restart clears it; that is stated where the
halt lives and is the reason this is Stage 0a only.

Run: python tests/test_stage0a_mt5.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------

import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

config.DATA_DIR = Path(tempfile.mkdtemp(prefix="cortex_stage0a_"))
config.MT5_EXPECTED_SERVER = None

from execution import audit, intents, mt5_account, mt5_backend
from execution.contract import LiveTradingBlocked, OrderRequest
from execution.mt5_backend import MT5Backend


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
    print()
    print(f"--- {title} " + "-" * max(0, 60 - len(title)))


# ============================================================
# THE FAKE BINDING
# ============================================================

_RETCODES = {
    "TRADE_RETCODE_DONE": 10009,
    "TRADE_RETCODE_PLACED": 10008,
    "TRADE_RETCODE_DONE_PARTIAL": 10010,
    "TRADE_RETCODE_REQUOTE": 10004,
    "TRADE_RETCODE_INVALID": 10013,
    "TRADE_RETCODE_INVALID_VOLUME": 10014,
    "TRADE_RETCODE_INVALID_PRICE": 10015,
    "TRADE_RETCODE_INVALID_STOPS": 10016,
    "TRADE_RETCODE_INVALID_EXPIRATION": 10022,
    "TRADE_RETCODE_TRADE_DISABLED": 10017,
    "TRADE_RETCODE_MARKET_CLOSED": 10018,
    "TRADE_RETCODE_NO_MONEY": 10019,
    "TRADE_RETCODE_PRICE_CHANGED": 10020,
    "TRADE_RETCODE_PRICE_OFF": 10021,
    "TRADE_RETCODE_ORDER_CHANGED": 10023,
    "TRADE_RETCODE_TOO_MANY_REQUESTS": 10024,
    "TRADE_RETCODE_NO_CHANGES": 10025,
    "TRADE_RETCODE_FROZEN": 10029,
    "TRADE_RETCODE_INVALID_FILL": 10030,
    "TRADE_RETCODE_CONNECTION": 10031,
    "TRADE_RETCODE_ONLY_REAL": 10032,
    "TRADE_RETCODE_LIMIT_ORDERS": 10033,
    "TRADE_RETCODE_LIMIT_VOLUME": 10034,
    "TRADE_RETCODE_ERROR": 10011,
    "TRADE_RETCODE_REJECT": 10006,
    "TRADE_RETCODE_TIMEOUT": 10012,
    "TRADE_RETCODE_CANCEL": 10007,
    "TRADE_RETCODE_LOCKED": 10028,
    "TRADE_RETCODE_CLOSE_ONLY": 10044,
    "TRADE_RETCODE_LONG_ONLY": 10042,
    "TRADE_RETCODE_SHORT_ONLY": 10043,
    "TRADE_RETCODE_POSITION_CLOSED": 10036,
    "TRADE_RETCODE_INVALID_ORDER": 10035,
    "TRADE_RETCODE_LIMIT_POSITIONS": 10040,
}


def make_fake(mode="DEMO", account=True, account_none_after=None,
              send=None, positions=None, deals=None, spread=50,
              free=9000.0, margin=None, stops=0, freeze=0,
              order_visible=True):
    """
    A MetaTrader 5 stand-in with just enough surface for the order path.

    `send` is a callable taking (attempt_number, request) and returns a
    SimpleNamespace like `order_send` does, or raises. When it is None
    the fake fills the order and publishes the position, which is what
    a real hedging account does.
    """
    mt5 = types.ModuleType("MetaTrader5")

    mt5.ACCOUNT_TRADE_MODE_DEMO = 0
    mt5.ACCOUNT_TRADE_MODE_CONTEST = 1
    mt5.ACCOUNT_TRADE_MODE_REAL = 2

    mt5.TRADE_ACTION_DEAL = 1
    mt5.ORDER_TYPE_BUY = 0
    mt5.ORDER_TYPE_SELL = 1
    mt5.POSITION_TYPE_BUY = 0
    mt5.POSITION_TYPE_SELL = 1

    mt5.ORDER_FILLING_FOK = 0
    mt5.ORDER_FILLING_IOC = 1
    mt5.ORDER_FILLING_RETURN = 2
    mt5.ORDER_TIME_GTC = 0

    mt5.DEAL_ENTRY_IN = 0

    for name, value in _RETCODES.items():
        setattr(mt5, name, value)

    state = {"sends": [], "ticket": 7000, "initialised": False,
             "positions": list(positions or []), "reads": 0}

    def account_info():
        state["reads"] += 1

        if not account:
            return None

        if account_none_after is not None and \
                state["reads"] > account_none_after:
            return None

        return types.SimpleNamespace(
            login=4200001,
            server="Exness-Demo",
            currency="USD",
            balance=10000.0,
            equity=10000.0,
            margin_free=free,
            margin=0.0,
            margin_mode=2,
            leverage=1000,
            name="Stage 0a Fake",
            trade_mode=(
                mt5.ACCOUNT_TRADE_MODE_DEMO if mode == "DEMO"
                else mt5.ACCOUNT_TRADE_MODE_REAL
            ),
            trade_allowed=1,
            trade_expert=1,
        )

    def terminal_info():
        return types.SimpleNamespace(connected=True) if state[
            "initialised"] else None

    def initialize(*args, **kwargs):
        state["initialised"] = True
        return True

    def shutdown():
        state["initialised"] = False

    def last_error():
        return (1, "fake terminal error")

    def symbol_info(symbol):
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
            spread=spread,
            trade_contract_size=100.0,
            trade_stops_level=stops,
            trade_freeze_level=freeze,
            filling_mode=3,
        )

    def symbol_select(symbol, visible=True):
        return True

    def order_calc_margin(action, symbol, volume, price):
        if margin is not None:
            return float(margin)

        return float(volume) * 100.0 * float(price) / 1000.0

    def order_send(request):
        state["sends"].append(request)
        n = len(state["sends"])

        if send is not None:
            return send(n, request)

        state["ticket"] += 1
        ticket = state["ticket"]

        if order_visible:
            state["positions"] = [
                types.SimpleNamespace(
                    ticket=ticket,
                    symbol=request.get("symbol", "XAUUSD"),
                    type=mt5.POSITION_TYPE_BUY,
                    volume=float(request.get("volume", 0.1)),
                    price_open=4200.20,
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
        return state["positions"]

    def history_deals_get(*args, **kwargs):
        return list(deals or [])

    mt5.account_info = account_info
    mt5.terminal_info = terminal_info
    mt5.initialize = initialize
    mt5.shutdown = shutdown
    mt5.last_error = last_error
    mt5.symbol_info = symbol_info
    mt5.symbol_select = symbol_select
    mt5.order_send = order_send
    mt5.order_calc_margin = order_calc_margin
    mt5.positions_get = positions_get
    mt5.history_deals_get = history_deals_get
    mt5.symbols_get = lambda: []
    mt5.__state__ = state
    mt5.__is_fake__ = True

    return mt5


def install(**kwargs):
    """
    Put a fresh fake in place and reset the process-local state.

    A fresh drill is a fresh environment: a halt or an intent tail left
    by one case must not leak into the next.
    """
    from providers import platform_mt5

    fake = make_fake(**kwargs)

    sys.modules["MetaTrader5"] = fake

    mt5_account.__dict__["_binding"] = lambda: fake
    mt5_backend.__dict__["_binding"] = lambda: fake

    platform_mt5.reset_platform()
    platform_mt5.MT5Platform.binding = lambda self: fake

    config.MT5_ENABLED = True
    config.TRADING_ENABLED = True
    config.MT5_FILL_CONFIRM_TIMEOUT = 0.2

    intents.clear_halt()
    audit.clear_tail()

    return fake


def events():
    return [entry["event"] for entry in audit.tail()]


def sent(fake):
    return len(fake.__state__["sends"])


BUY = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0)
SELL = OrderRequest("XAUUSD", "SELL", 0.01, 4210.0, 4180.0)


# ============================================================
# 1. TAKE PROFIT
# ============================================================

section("1. THE TAKE PROFIT IS MANDATORY")

fake = install()
result = MT5Backend().place(
    OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, None))

check("a missing take profit is refused", result.ok is False,
      str(result.reason)[:90])
check("  ...and says a take profit is required",
      "take profit" in (result.reason or "").lower(),
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

fake = install()
result = MT5Backend().place(
    OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4150.0))

check("a BUY target below the market is refused", result.ok is False,
      str(result.reason)[:90])
check("  ...because the target is on the wrong side",
      "take profit" in (result.reason or "").lower(),
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

fake = install()
result = MT5Backend().place(
    OrderRequest("XAUUSD", "SELL", 0.01, 4210.0, 4250.0))

check("a SELL target above the market is refused", result.ok is False,
      str(result.reason)[:90])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")


# ============================================================
# 2. THE KILL SWITCH, AT THE SEND SITE
# ============================================================

section("2. TRADING_ENABLED IS CHECKED INSIDE THE BACKEND")

fake = install()
config.TRADING_ENABLED = False

result = MT5Backend().place(BUY)

check("a disarmed bot refuses at the send site", result.ok is False,
      str(result.reason)[:90])
check("  ...naming TRADING_ENABLED",
      "TRADING_ENABLED" in (result.reason or ""),
      str(result.reason)[:100])
check("  ...and sends nothing", sent(fake) == 0,
      f"{sent(fake)} request(s)")

config.TRADING_ENABLED = True


# ============================================================
# 3. THE DEMO PROOF, AT EVERY SEND
# ============================================================

section("3. THE DEMO PROOF IS RE-READ IMMEDIATELY BEFORE EACH SEND")

# ---- A REAL account never reaches order_send ----
fake = install(mode="REAL")
result = MT5Backend().place(BUY)

check("a REAL account is refused", result.ok is False,
      str(result.reason)[:90])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

# ---- No account at all ----
install(account=False)
try:
    mt5_account.verify_demo_at_send()
    check("a logged-out terminal raises at the proof", False)

except LiveTradingBlocked as blocked:
    check("a logged-out terminal raises at the proof", True)
    check("  ...with a no-account code",
          blocked.code in ("NO_ACCOUNT", "NO_CONNECTION"),
          str(blocked.code))

# account_none_after=1: the first read (ensure_initialised) succeeds,
# the proof's own read is None.
install(account_none_after=1)
try:
    mt5_account.verify_demo_at_send()
    check("verify_demo_at_send re-reads the account", False,
          "a cached proof would have passed")

except LiveTradingBlocked as blocked:
    check("verify_demo_at_send re-reads the account", True)
    check("  ...and refuses when the re-read is None",
          blocked.code == "NO_ACCOUNT", str(blocked.code))

# ---- The backend actually calls it before sending ----
fake = install()

_original_verify = mt5_account.verify_demo_at_send

try:
    mt5_account.verify_demo_at_send = lambda: (_ for _ in ()).throw(
        LiveTradingBlocked("No account is logged in.", code="NO_ACCOUNT")
    )

    result = MT5Backend().place(BUY)

finally:
    mt5_account.verify_demo_at_send = _original_verify

check("a proof that fails at send time refuses", result.ok is False,
      str(result.reason)[:90])
check("  ...and sends nothing", sent(fake) == 0,
      f"{sent(fake)} request(s)")

# ---- The check runs again on a retry ----
# First attempt gets a requote; the proof then fails before attempt 2.
calls = {"verify": 0}

fake = install(
    send=lambda n, request: types.SimpleNamespace(
        retcode=10004, order=0, comment="requote", request=request)
)

_original_verify = mt5_account.verify_demo_at_send


def flaky_proof():
    calls["verify"] += 1

    if calls["verify"] >= 2:
        raise LiveTradingBlocked("logged out mid-retry",
                                 code="NO_ACCOUNT")

    return _original_verify()


try:
    mt5_account.verify_demo_at_send = flaky_proof
    result = MT5Backend().place(BUY)

finally:
    mt5_account.verify_demo_at_send = _original_verify

check("the proof is checked again before a retry", result.ok is False)
check("  ...so the retry never reaches order_send", sent(fake) == 1,
      f"{sent(fake)} request(s)")

# ---- And on a close ----
_fake_position = types.SimpleNamespace(
    ticket=7100, symbol="XAUUSD", type=0, volume=0.01,
    price_open=4200.0, price_current=4200.0, sl=4195.0, tp=4220.0,
    profit=0.0, time=time.time(), magic=config.MT5_MAGIC, comment="x",
)

fake = install(positions=[_fake_position])
_original_verify = mt5_account.verify_demo_at_send

try:
    mt5_account.verify_demo_at_send = lambda: (_ for _ in ()).throw(
        LiveTradingBlocked("No account is logged in.", code="NO_ACCOUNT")
    )

    result = MT5Backend().close(7100)

finally:
    mt5_account.verify_demo_at_send = _original_verify

check("a close is refused when the proof fails", result.ok is False,
      str(result.reason)[:90])
check("  ...and the close sends nothing", sent(fake) == 0,
      f"{sent(fake)} request(s)")


# ============================================================
# 4. THE INTENT ROW COMES FIRST
# ============================================================

section("4. THE INTENT IS WRITTEN BEFORE THE SEND")

seen_at_send = {}


def snapshot_send(n, request):
    seen_at_send["events"] = events()

    return types.SimpleNamespace(
        retcode=10009, order=9999, comment="filled", request=request)


fake = install(send=snapshot_send)
fake.__state__["positions"] = [
    types.SimpleNamespace(
        ticket=9999, symbol="XAUUSD", type=0, volume=0.01,
        price_open=4200.2, price_current=4200.2, sl=4195.0, tp=4220.0,
        profit=0.0, time=time.time(), magic=config.MT5_MAGIC,
        comment="x",
    )
]

result = MT5Backend().place(BUY)

check("the order fills", result.ok is True, str(result.reason)[:90])
check("an intent row existed before order_send ran",
      "order_intent" in seen_at_send.get("events", []),
      str(seen_at_send.get("events")))
check("  ...and the intent was resolved after the fill",
      "order_resolved" in events(), str(events()))


# ============================================================
# 5. AMBIGUOUS SENDS: ONE SEND, NO RESEND, HALT IF UNRESOLVED
# ============================================================

section("5. AN AMBIGUOUS SEND IS NEVER RESENT")

# ---- A timeout with nothing found ----
fake = install(
    send=lambda n, request: types.SimpleNamespace(
        retcode=10012, order=0, comment="timeout", request=request))

result = MT5Backend().place(BUY)

check("a timeout is reported as unresolved", result.ok is False,
      str(result.reason)[:100])
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")
check("  ...with the UNKNOWN intent on record",
      "order_unknown" in events(), str(events()))
check("  ...and an unresolved-order halt raised",
      "ORDER_INTENT_UNRESOLVED" in (intents.halt_reason() or ""),
      str(intents.halt_reason()))
check("  ...and a second order is refused by the halt",
      MT5Backend().place(BUY).ok is False)
check("  ...without sending again", sent(fake) == 1,
      f"{sent(fake)} request(s)")

# ---- order_send raises after the request may have gone ----
def raising_send(n, request):
    raise RuntimeError("socket closed mid-send")


fake = install(send=raising_send)
result = MT5Backend().place(BUY)

check("an exception is reported as unresolved", result.ok is False,
      str(result.reason)[:100])
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")
check("  ...with the UNKNOWN intent on record",
      "order_unknown" in events(), str(events()))
check("  ...and the halt raised",
      "ORDER_INTENT_UNRESOLVED" in (intents.halt_reason() or ""),
      str(intents.halt_reason()))

# ---- order_send returns None ----
fake = install(send=lambda n, request: None)
result = MT5Backend().place(BUY)

check("a None answer is reported as unresolved", result.ok is False,
      str(result.reason)[:100])
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")
check("  ...and the halt raised",
      "ORDER_INTENT_UNRESOLVED" in (intents.halt_reason() or ""),
      str(intents.halt_reason()))

# ---- An ambiguous send that reconciles to one position is adopted ----
matched = types.SimpleNamespace(
    ticket=7300, symbol="XAUUSD", type=0, volume=0.01,
    price_open=4200.20, price_current=4200.20, sl=4195.0, tp=4220.0,
    profit=0.0, time=time.time(), magic=config.MT5_MAGIC, comment="x",
)

fake = install(
    positions=[matched],
    send=lambda n, request: types.SimpleNamespace(
        retcode=10012, order=0, comment="timeout", request=request))

result = MT5Backend().place(BUY)

check("a reconciled order is reported as filled", result.ok is True,
      str(result.reason)[:100])
check("  ...with the broker's ticket", result.ticket == 7300,
      str(result.ticket))
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")
check("  ...and no halt was raised", intents.halt_reason() is None,
      str(intents.halt_reason()))

# ---- A deal is enough when the position has already gone ----
deal = types.SimpleNamespace(
    ticket=7400, position_id=7400, symbol="XAUUSD",
    magic=config.MT5_MAGIC, entry=0, volume=0.01, price=4200.20,
    time=time.time(),
)

fake = install(
    positions=[],
    deals=[deal],
    send=lambda n, request: types.SimpleNamespace(
        retcode=10031, order=0, comment="connection", request=request))

result = MT5Backend().place(BUY)

check("a reconciled deal is reported as filled", result.ok is True,
      str(result.reason)[:100])
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")

# ---- Two candidates are ambiguous, not a match ----
dupe_a = types.SimpleNamespace(
    ticket=7500, symbol="XAUUSD", type=0, volume=0.01,
    price_open=4200.20, price_current=4200.20, sl=4195.0, tp=4220.0,
    profit=0.0, time=time.time(), magic=config.MT5_MAGIC, comment="x",
)
dupe_b = types.SimpleNamespace(
    ticket=7501, symbol="XAUUSD", type=0, volume=0.01,
    price_open=4200.20, price_current=4200.20, sl=4195.0, tp=4220.0,
    profit=0.0, time=time.time(), magic=config.MT5_MAGIC, comment="x",
)

fake = install(
    positions=[dupe_a, dupe_b],
    send=lambda n, request: types.SimpleNamespace(
        retcode=10012, order=0, comment="timeout", request=request))

result = MT5Backend().place(BUY)

check("two matching positions are not guessed between", result.ok is False,
      str(result.reason)[:100])
check("  ...and the halt raised",
      "ORDER_INTENT_UNRESOLVED" in (intents.halt_reason() or ""),
      str(intents.halt_reason()))
check("  ...after exactly one send", sent(fake) == 1,
      f"{sent(fake)} request(s)")


# ============================================================
# 6. SPREAD AND MARGIN REFUSALS
# ============================================================

section("6. SPREAD AND MARGIN ARE CHECKED BEFORE THE SEND")

fake = install(spread=100)  # 10.0 pips, above the 6.0 metals cap
result = MT5Backend().place(BUY)

check("a spread above the ceiling is refused", result.ok is False,
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

fake = install(spread=0)  # unmeasurable
result = MT5Backend().place(BUY)

check("an unmeasurable spread is refused", result.ok is False,
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

fake = install(margin=999999.0)
result = MT5Backend().place(BUY)

check("insufficient margin is refused", result.ok is False,
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")

# A stop inside the broker's own stops level is refused too.
fake = install(stops=2000)  # 20.00 in price terms, beyond the 25.00 stop
result = MT5Backend().place(BUY)

check("stops inside the broker's stops level are refused",
      result.ok is False, str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")


# ============================================================
# 7. THE PRE-SEND REPORT
# ============================================================

section("7. THE PRE-SEND REPORT NAMES THE TERMS")

fake = install()
result = MT5Backend().place(BUY)

report = (result.raw or {}).get("report") or {}

check("a valid order fills", result.ok is True, str(result.reason)[:90])
check("the result carries a pre-send report", bool(report),
      str(sorted((result.raw or {}).keys())))

for field in (
    "symbol", "trade_contract_size", "leverage", "margin_mode",
    "volume_min", "volume_step", "volume_max", "trade_stops_level",
    "trade_freeze_level", "spread_points", "spread_pips",
    "margin_required", "margin_free",
):
    check(f"  report has {field}", field in report, str(sorted(report)))

check("  the symbol is named", report.get("symbol") == "XAUUSD",
      str(report.get("symbol")))
check("  the contract size is reported",
      report.get("trade_contract_size") == 100.0,
      str(report.get("trade_contract_size")))
check("  the leverage is reported", report.get("leverage") == 1000,
      str(report.get("leverage")))
check("  the margin mode is reported", report.get("margin_mode") == 2,
      str(report.get("margin_mode")))
check("  the spread is reported in pips",
      report.get("spread_pips") == 5.0, str(report.get("spread_pips")))
check("  the fee is logged as a pre_send_report event",
      "pre_send_report" in events(), str(events()))


# ============================================================
# 8. THE PAYLOAD
# ============================================================

section("8. THE SENT PAYLOAD CARRIES BOTH PROTECTIVE ORDERS")

fake = install()
MT5Backend().place(BUY)

payload = fake.__state__["sends"][-1]

check("the stop is on the payload", payload.get("sl") == 4195.0,
      str(payload.get("sl")))
check("the target is on the payload", payload.get("tp") == 4220.0,
      str(payload.get("tp")))
check("the magic is on the payload",
      payload.get("magic") == config.MT5_MAGIC,
      str(payload.get("magic")))
check("a comment is on the payload", bool(payload.get("comment")),
      str(payload.get("comment")))


# ============================================================
# 9. THE MAGIC AND THE IDENTITY TAG
# ============================================================

section("9. THE MAGIC IS FIXED AND THE COMMENT IS TAGGED")

import re as _re

from execution.mt5_backend import (
    COMMENT_TAG_PREFIX,
    MT5_MAGIC_EXPECTED,
    _identity_tag,
    _order_comment,
)

check("the shipped magic is the fixed constant",
      int(config.MT5_MAGIC) == 20260001 == MT5_MAGIC_EXPECTED,
      f"{config.MT5_MAGIC} / {MT5_MAGIC_EXPECTED}")

check("the wire magic is the fixed constant",
      payload.get("magic") == 20260001, str(payload.get("magic")))

check("the comment starts with AC: and eight hex digits",
      bool(_re.fullmatch(r"AC:[0-9a-f]{8}( .*)?", payload.get("comment", ""))),
      str(payload.get("comment")))

check("the comment is within MT5's 31-character limit",
      len(payload.get("comment", "")) <= 31,
      f"{len(payload.get('comment', ''))} chars")

# Deterministic identity: same key, same tag; different key, different tag.
one = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0,
                   idempotency_key="SETUP-A")
one_again = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0,
                         idempotency_key="SETUP-A")
two = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0,
                   idempotency_key="SETUP-B")

check("the tag is derived from the identity deterministically",
      _identity_tag(one) == _identity_tag(one_again),
      str(_identity_tag(one)))
check("  ...and a different identity gets a different tag",
      _identity_tag(one) != _identity_tag(two),
      f"{_identity_tag(one)} vs {_identity_tag(two)}")
check("  ...and the tag is AC: plus eight hex digits",
      bool(_re.fullmatch(r"AC:[0-9a-f]{8}", _identity_tag(one))),
      str(_identity_tag(one)))

# An order with no idempotency key still gets a deterministic tag.
bare = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0)
bare_again = OrderRequest("XAUUSD", "BUY", 0.01, 4195.0, 4220.0)

check("an order without a key still gets a tag",
      bool(_re.fullmatch(r"AC:[0-9a-f]{8}", _identity_tag(bare))),
      str(_identity_tag(bare)))
check("  ...and it is deterministic",
      _identity_tag(bare) == _identity_tag(bare_again),
      str(_identity_tag(bare)))

# The tag survives truncation of a long human comment.
long_order = OrderRequest(
    "XAUUSD", "BUY", 0.01, 4195.0, 4220.0,
    comment="x" * 200, idempotency_key="SETUP-LONG")

long_comment = _order_comment(long_order)

check("a long comment is truncated to 31 characters",
      len(long_comment) <= 31, f"{len(long_comment)} chars")
check("  ...and the identity tag is preserved",
      long_comment.startswith(_identity_tag(long_order)),
      long_comment)

# A drifted magic is refused before anything is sent.
fake = install()
_saved_magic = config.MT5_MAGIC

try:
    config.MT5_MAGIC = 1

    result = MT5Backend().place(BUY)

finally:
    config.MT5_MAGIC = _saved_magic

check("a drifted magic is refused", result.ok is False,
      str(result.reason)[:90])
check("  ...and says the magic must not change",
      "magic" in (result.reason or "").lower(),
      str(result.reason)[:100])
check("  ...and nothing is sent", sent(fake) == 0,
      f"{sent(fake)} request(s)")



# ============================================================
# CLEANUP
# ============================================================

config.MT5_ENABLED = False
config.TRADING_ENABLED = True
intents.clear_halt()
sys.modules.pop("MetaTrader5", None)

print()
print("=" * 70)
print("RESULT: %d passed, %d failed"
      % (_results["pass"], _results["fail"]))
print("=" * 70)

sys.exit(1 if _results["fail"] else 0)
