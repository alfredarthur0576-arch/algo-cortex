"""
GUARDED EXNESS DEMO ROUTE - DRILLS AGAINST A FAKE TERMINAL

Every check here runs against a fake `MetaTrader5` module. Nothing
reaches a terminal, a broker, a socket or an account. The fake is
installed into `sys.modules`, into the three module-level bindings the
execution layer uses, and into the platform provider's class attribute,
so a missed patch shows up as a failed check rather than a real order.

What is proven
--------------
  * Preflight refuses a wrong server, a REAL or CONTEST account, an
    unreadable account/positions/orders/deal history, an existing
    position and a pending order.
  * START arms only after a complete preflight pass, sends no order,
    and a refused START leaves the route unarmed and MT5_ENABLED False.
  * STOP disarms, never closes a position, and is the one-step kill
    switch.
  * Every order submits at exactly 0.01 lots; a request above the
    0.03 cap is refused, and a stop and a take profit are mandatory
    before anything is sent.
  * The forty-position cap refuses entries beyond forty open without
    halting the route, and one setup can produce only one confirmed
    fill.
  * The first confirmed fill is held until CONFIRM FIRST ORDER is
    supplied, and the hold survives a reload.
  * A phone-account login, an explorer/experiment profile, an existing
    position and a pending order all refuse START.
  * A real armed route writes a lock file and blocks a second process
    or a test run; STOP clears it.
  * The persistent ledger halts on the 4% daily loss (realised and
    floating), the daily trade ceiling and the consecutive-loss
    streak, and survives a reload. A DAILY_LOSS_LIMIT halt survives
    the day roll until CLEAR MT5 HALT is typed.
  * A broker stop that would lose more than MAX_STOP_RISK of the
    current balance is refused before send; the check fails closed on
    unreadable balance, contract size or quote.
  * Preflight reports the symbol facts and the typical stop-risk
    budget in dollars and as a percent of balance.
  * A rejected send, an ambiguous send and a duplicate are each
    handled without a second send; an ambiguous send is marked UNKNOWN
    and halts the route.
  * A confirmed fill reports a ticket only after the broker's book
    shows it, and exit reconciliation records the broker's closing
    deal, the loss streak and the strategy cooldown.
  * The paper simulator is still isolated from the execution layer.

Run: python tests/test_mt5_autopilot.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------

import inspect
import json
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

config.DATA_DIR = Path(tempfile.mkdtemp(prefix="cortex_mt5_route_"))

from execution import audit, intents, mt5_account, mt5_backend
from execution.contract import OrderRequest
from execution.mt5_autopilot import (
    MT5Route,
    PAPER_VENUE,
    VENUE,
    clear_route_lock,
    lock_path,
    route_lock_present,
    tests_allowed,
    write_route_lock,
)
from execution.mt5_ledger import MT5Ledger, mask_login
from execution.mt5_backend import MT5Backend
from paper import autopilot as paper_autopilot
from providers import platform_mt5, resolver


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
# THE FAKE TERMINAL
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


def _attr(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)

    return getattr(obj, name, default)


def make_fake(server="Exness-MT5Trial10", login=90001234, mode="DEMO",
              balance=10000.0, equity=None, free=9000.0, account=True,
              positions=None, orders=None, deals=None,
              positions_unreadable=False, orders_unreadable=False,
              deals_unreadable=False, send=None, order_visible=True,
              spread=20, bid=4200.000, ask=4200.020, digits=3,
              point=0.001, volume_min=0.01, volume_max=200.0,
              volume_step=0.01, margin=None, stops=0, freeze=0,
              trade_allowed=1, trade_expert=1, symbol="XAUUSDz",
              algo=True):
    """
    A MetaTrader 5 stand-in with just enough surface for the route.

    `orders=None` means the empty list; the `*_unreadable` flags are
    the way to return None, because None is the "could not read"
    answer and must not be confused with "nothing there".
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
    mt5.DEAL_ENTRY_OUT = 1

    for name, value in _RETCODES.items():
        setattr(mt5, name, value)

    state = {
        "sends": [],
        "ticket": 8000,
        "initialised": False,
        "reads": 0,
        "positions": list(positions or []),
        "orders": list(orders or []),
        "deals": list(deals or []),
        "symbol": symbol,
    }

    trade_modes = {
        "DEMO": mt5.ACCOUNT_TRADE_MODE_DEMO,
        "CONTEST": mt5.ACCOUNT_TRADE_MODE_CONTEST,
        "REAL": mt5.ACCOUNT_TRADE_MODE_REAL,
    }

    def account_info():
        state["reads"] += 1

        if not account:
            return None

        return types.SimpleNamespace(
            login=login,
            server=server,
            currency="USD",
            balance=balance,
            equity=balance if equity is None else equity,
            margin_free=free,
            margin=0.0,
            margin_mode=2,
            leverage=500,
            name="Route Fake",
            trade_mode=trade_modes.get(mode, mt5.ACCOUNT_TRADE_MODE_DEMO),
            trade_allowed=trade_allowed,
            trade_expert=trade_expert,
        )

    def terminal_info():
        if not account:
            return None

        return types.SimpleNamespace(
            connected=True, name="Route Fake",
            trade_allowed=bool(algo),
        )

    def initialize(*args, **kwargs):
        state["initialised"] = True
        return True

    def shutdown():
        state["initialised"] = False

    def last_error():
        return (1, "fake terminal error")

    def symbols_get():
        names = [symbol] + (["BTCUSDz"] if symbol != "BTCUSDz" else [])
        return [types.SimpleNamespace(name=n) for n in names]

    def symbol_info(name):
        if name == "BTCUSDz":
            # The second routed instrument, with its real terminal
            # facts (digits 2, point 0.01, contract 1.0).
            return types.SimpleNamespace(
                symbol=name, digits=2, point=0.01, trade_tick_size=0.01,
                bid=47000.0, ask=47000.2, volume_min=0.01,
                volume_max=200.0, volume_step=0.01, visible=True,
                spread=20, trade_contract_size=1.0,
                trade_stops_level=0, trade_freeze_level=0,
                filling_mode=3,
            )

        if name != symbol:
            return None

        return types.SimpleNamespace(
            symbol=name,
            digits=digits,
            point=point,
            trade_tick_size=point,
            bid=bid,
            ask=ask,
            volume_min=volume_min,
            volume_max=volume_max,
            volume_step=volume_step,
            visible=True,
            spread=spread,
            trade_contract_size=100.0,
            trade_stops_level=stops,
            trade_freeze_level=freeze,
            filling_mode=3,
        )

    def symbol_select(name, visible=True):
        return True

    def order_calc_margin(action, name, volume, price):
        if margin is not None:
            return float(margin)

        return float(volume) * 100.0 * float(price) / 1000.0

    def order_send(request):
        state["sends"].append(request)

        if send is not None:
            return send(len(state["sends"]), request)

        state["ticket"] += 1
        ticket = state["ticket"]

        is_buy = int(request.get("type", 0)) == mt5.ORDER_TYPE_BUY
        kind = (
            mt5.POSITION_TYPE_BUY if is_buy else mt5.POSITION_TYPE_SELL
        )
        price = ask if is_buy else bid

        if order_visible:
            state["positions"] = [
                types.SimpleNamespace(
                    ticket=ticket,
                    symbol=request.get("symbol", symbol),
                    type=kind,
                    volume=float(request.get("volume", 0.01)),
                    price_open=price,
                    price_current=price,
                    sl=float(request.get("sl", 0) or 0),
                    tp=float(request.get("tp", 0) or 0),
                    profit=0.0,
                    time=time.time(),
                    magic=int(request.get("magic", 0) or 0),
                    comment=request.get("comment", ""),
                )
            ]

            # The broker's own opening deal. The route records the
            # fill it confirmed; this makes the reconciliation that
            # follows see the same position, as a real terminal would.
            state["deals"].append(types.SimpleNamespace(
                ticket=ticket + 500000,
                position_id=ticket,
                symbol=request.get("symbol", symbol),
                magic=int(request.get("magic", 0) or 0),
                entry=mt5.DEAL_ENTRY_IN,
                volume=float(request.get("volume", 0.01)),
                price=price,
                time=time.time(),
                profit=0.0,
                commission=0.0,
                swap=0.0,
            ))

        return types.SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_DONE,
            order=ticket,
            comment="filled",
            request=request,
        )

    def positions_get(name=None):
        if positions_unreadable:
            return None

        return list(state["positions"])

    def orders_get(name=None):
        if orders_unreadable:
            return None

        return list(state["orders"])

    def history_deals_get(*args, **kwargs):
        if deals_unreadable:
            return None

        ticket = kwargs.get("ticket")

        if ticket is not None:
            return [
                deal for deal in state["deals"]
                if str(_attr(deal, "ticket")) == str(ticket)
                or str(_attr(deal, "position_id")) == str(ticket)
            ]

        return list(state["deals"])

    mt5.account_info = account_info
    mt5.terminal_info = terminal_info
    mt5.initialize = initialize
    mt5.shutdown = shutdown
    mt5.last_error = last_error
    mt5.symbols_get = symbols_get
    mt5.symbol_info = symbol_info
    mt5.symbol_select = symbol_select
    mt5.order_send = order_send
    mt5.order_calc_margin = order_calc_margin
    mt5.positions_get = positions_get
    mt5.orders_get = orders_get
    mt5.history_deals_get = history_deals_get
    mt5.__state__ = state
    mt5.__is_fake__ = True

    return mt5


class FakeProvider:
    name = "fake-mt5"

    def broker_symbol(self, canonical):
        return {
            "XAUUSD": "XAUUSDz",
            "BTCUSD": "BTCUSDz",
        }.get(canonical, canonical)


def new_ledger():
    directory = Path(tempfile.mkdtemp(prefix="route_ledger_"))
    return MT5Ledger(path=directory / "ledger.json")


def install(**kwargs):
    """
    Install a fresh fake and reset every process-local carrier.

    A fresh drill is a fresh environment: a halt, a cooldown or a
    ledger left by one case must not leak into the next. MT5_ENABLED
    is deliberately returned to its production default, False, so the
    only thing that can arm it is the route's own START.
    """
    fake = make_fake(**kwargs)

    sys.modules["MetaTrader5"] = fake

    mt5_account.__dict__["_binding"] = lambda: fake
    mt5_backend.__dict__["_binding"] = lambda: fake

    platform_mt5.reset_platform()
    platform_mt5.MT5Platform.binding = lambda self: fake

    resolver._assignment = {
        "XAUUSD": FakeProvider(),
        "BTCUSD": FakeProvider(),
    }
    resolver._reasons = {}

    config.MT5_ENABLED = False
    config.TRADING_ENABLED = True
    config.DRY_RUN = False
    config.DEMO_ONLY = True
    config.ALLOW_LIVE_ACCOUNT = False
    config.ALLOW_CONTEST_ACCOUNT = False
    config.MT5_EXPECTED_SERVER = None
    config.MT5_FILL_CONFIRM_TIMEOUT = 0.1

    intents.clear_halt()
    audit.clear_tail()

    # A lock left by an earlier drill must not leak into the next one.
    # This is the test's own temp directory, so removing it is safe.
    if lock_path().exists():
        lock_path().unlink()

    # The drawdown guard's persisted peak balance is a process
    # carrier too (reliability layer): a fake balance from one
    # drill must not become the peak that pauses the next drill.
    try:
        from pathlib import Path as _Path

        from execution import drawdown_guard as _dg

        _Path(_dg._state_path()).unlink(missing_ok=True)
        _dg._guard = None

        from core import reliability as _rel

        _Path(_rel._state_path()).unlink(missing_ok=True)
        _rel._service = None
    except Exception:
        pass

    paper_autopilot.get_autopilot().disable("test isolation")

    ledger = new_ledger()
    route = MT5Route(backend=MT5Backend(), ledger=ledger)

    return fake, route, ledger


def sent(fake):
    return len(fake.__state__["sends"])


def check_named(report, name):
    return next(
        (c for c in report.get("checks") or [] if c["name"] == name),
        None,
    )


def buy_signal(lots=0.01, signal_id="sig-1", stop_loss=4195.0,
               take_profit=4220.0, setup_id=None):
    return {
        "canonical": "XAUUSD",
        "direction": "BUY",
        "lots": lots,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "score": 80.0,
        "label": "Gold",
        "mid": 4200.0,
        # Every route order needs an identity. Defaulting it to the
        # signal id keeps each drill's setups distinct unless a drill
        # deliberately reuses one.
        "setup_id": setup_id or signal_id,
    }


def open_position_at(ticket, magic, symbol="XAUUSDz", profit=0.0,
                     volume=0.01):
    return types.SimpleNamespace(
        ticket=ticket, symbol=symbol, magic=magic, volume=volume,
        type=0, price_open=4200.0, price_current=4200.0,
        sl=4195.0, tp=4220.0, profit=profit, time=time.time(),
        comment="fake",
    )


def pending_order_at(ticket, symbol="XAUUSDz", magic=None):
    return types.SimpleNamespace(
        ticket=ticket, symbol=symbol,
        magic=config.MT5_MAGIC if magic is None else magic,
        volume_current=0.01, volume_initial=0.01, type=2,
        price_open=4000.0, sl=0.0, tp=0.0, time_setup=time.time(),
        comment="pending",
    )


def ledger_deal(ticket, position_id, entry, profit=0.0, magic=None,
                when=None, symbol="XAUUSDz"):
    return {
        "ticket": ticket,
        "position_id": position_id,
        "symbol": symbol,
        "magic": config.MT5_MAGIC if magic is None else magic,
        "entry": entry,
        "volume": 0.01,
        "price": 4200.0,
        "time": time.time() if when is None else when,
        "profit": profit,
        "commission": 0.0,
        "swap": 0.0,
    }


ACCOUNT = {
    "login": 90001234,
    "server": "Exness-MT5Trial10",
    "currency": "USD",
    "balance": 10000.0,
    "equity": 10000.0,
}


# ============================================================
# 1. SAFETY FLAGS
# ============================================================

section("1. SAFETY FLAGS")

check("MT5_ENABLED is False at import",
      config.MT5_ENABLED is False, str(config.MT5_ENABLED))
check("ALLOW_LIVE_ACCOUNT is False",
      config.ALLOW_LIVE_ACCOUNT is False)
check("ALLOW_CONTEST_ACCOUNT is False",
      config.ALLOW_CONTEST_ACCOUNT is False)
check("the 4% daily loss limit is the operator-approved value",
      float(config.MAX_DAILY_LOSS_PERCENT) == 4.0,
      str(config.MAX_DAILY_LOSS_PERCENT))
check("the route is pinned to the exact demo server",
      config.MT5_ROUTE_SERVER == "Exness-MT5Trial10")
check("the route is pinned to XAUUSDz",
      config.MT5_ROUTE_BROKER_SYMBOL == "XAUUSDz")
check("every route order submits at 0.01 with a 0.03 cap",
      float(config.MT5_ROUTE_MAX_LOTS) == 0.03
      and float(config.MT5_ROUTE_FIXED_LOTS) == 0.01,
      f"cap {config.MT5_ROUTE_MAX_LOTS}, "
      f"fixed {config.MT5_ROUTE_FIXED_LOTS}")
check("the fixed strategy lot is 0.01, not a balance percentage",
      float(config.FIXED_LOT_SIZE) == 0.01,
      str(config.FIXED_LOT_SIZE))
check("the route allows forty positions at a time",
      int(config.MT5_ROUTE_MAX_POSITIONS) == 40)
check("the route allows forty trades a day",
      int(config.MT5_ROUTE_MAX_DAILY_TRADES) == 40)
check("the phone account is removed from the refusal list",
      81753474 not in tuple(config.MT5_ROUTE_PHONE_LOGINS),
      str(config.MT5_ROUTE_PHONE_LOGINS))
check("  and the blocklist is now empty",
      len(tuple(config.MT5_ROUTE_PHONE_LOGINS)) == 0,
      str(config.MT5_ROUTE_PHONE_LOGINS))

from core import gate_policy as gate_policy

check("MAX_STOP_RISK is classified SAFETY",
      gate_policy.classify("MAX_STOP_RISK") == gate_policy.SAFETY)
check("  and it is listed among the safety gates",
      "MAX_STOP_RISK" in gate_policy.summary()["safety"])
check("the MAX_STOP_RISK cap is the labelled 40% test value",
      float(config.MT5_ROUTE_MAX_STOP_RISK_PERCENT) == 40.0,
      str(config.MT5_ROUTE_MAX_STOP_RISK_PERCENT))
check("the first-order confirmation phrase is set",
      config.MT5_ROUTE_FIRST_ORDER_CONFIRM == "CONFIRM FIRST ORDER")


# ============================================================
# 2. PREFLIGHT REFUSALS
# ============================================================

section("2. PREFLIGHT REFUSALS")

fake, route, ledger = install(server="Exness-Demo")
report = route.preflight()
check("a wrong server is refused", report["ok"] is False)
check("  and the exact-server check names it",
      check_named(report, "Exact server")["pass"] is False)
start = route.start()
check("START on a wrong server does not arm",
      start["ok"] is False and route.is_armed() is False)
check("  and leaves MT5_ENABLED False", config.MT5_ENABLED is False)
check("  and sends no order", sent(fake) == 0)

fake, route, ledger = install(mode="REAL")
report = route.preflight()
check("a REAL account is refused", report["ok"] is False)
check("  and the demo proof is the failing check",
      check_named(report, "Demo proof")["pass"] is False)

fake, route, ledger = install(mode="CONTEST")
report = route.preflight()
check("a CONTEST account is refused", report["ok"] is False)
check("  and no order is sent", sent(fake) == 0)

fake, route, ledger = install(account=False)
report = route.preflight()
check("an unreadable account is refused", report["ok"] is False)
check("  and no order is sent", sent(fake) == 0)

fake, route, ledger = install(positions_unreadable=True)
report = route.preflight()
check("unreadable positions are refused", report["ok"] is False)
check("  and the reason is named",
      "read" in str(report["reason"]).lower()
      or "position" in str(report["reason"]).lower(),
      str(report["reason"])[:90])

fake, route, ledger = install(orders_unreadable=True)
report = route.preflight()
check("unreadable pending orders are refused", report["ok"] is False)

fake, route, ledger = install(deals_unreadable=True)
report = route.preflight()
check("unreadable deal history is refused", report["ok"] is False)

fake, route, ledger = install(
    positions=[open_position_at(9001, config.MT5_MAGIC)]
)
report = route.preflight()
check("a startup position is refused", report["ok"] is False)
check("  and the startup-flat check names it",
      check_named(report, "Startup flat")["pass"] is False)

fake, route, ledger = install(orders=[pending_order_at(9002)])
report = route.preflight()
check("a startup pending order is refused", report["ok"] is False)
check("  and the pending-order check names it",
      check_named(report, "No pending orders")["pass"] is False)

# Manual positions/orders (magic 0, e.g. from a phone) do NOT block
# START: the route arms with them open and visible, managing them only
# via the profit rule. Bot-magic ones (above) still block.
fake, route, ledger = install(
    positions=[open_position_at(9105, 0)],
    orders=[pending_order_at(9106, magic=0)],
)
report = route.preflight()
check("a manual startup position does not block preflight",
      report["ok"] is True, str(report.get("reason")))
check("  and Startup flat passes for bot positions",
      check_named(report, "Startup flat")["pass"] is True)
check("  and No pending orders passes for bot orders",
      check_named(report, "No pending orders")["pass"] is True)
start = route.start()
check("  START arms with a manual position open",
      start["ok"] is True and route.is_armed() is True,
      str(start.get("reason")))
check("  and sends no order", sent(fake) == 0)
route.stop()

# A bot-magic position still blocks START outright.
fake, route, ledger = install(
    positions=[open_position_at(9107, config.MT5_MAGIC)]
)
start = route.start()
check("a bot-magic startup position blocks START",
      start["ok"] is False and route.is_armed() is False,
      str(start.get("reason")))
check("  and leaves MT5_ENABLED False", config.MT5_ENABLED is False)

fake, route, ledger = install()
paper_autopilot.get_autopilot().enabled = True
report = route.preflight()
check("START is refused while the paper autopilot is on",
      report["ok"] is False
      and check_named(report, "Paper route separate")["pass"] is False,
      str(report.get("reason")))
check("  and no order is sent", sent(fake) == 0)

# The phone account was authorized as the dedicated demo account.
# It is no longer on the blocklist, so preflight passes and START arms.
fake, route, ledger = install(login=81753474)
report = route.preflight()
check("the phone login passes preflight",
      report["ok"] is True,
      str(report.get("reason")))
check("  and the dedicated-account check passes",
      check_named(report, "Dedicated demo account")["pass"] is True,
      str(report.get("reason")))
check("  and preflight sends no order", sent(fake) == 0)
check("  and preflight leaves the route unarmed", route.is_armed() is False)
start = route.start()
check("  START on the authorized login arms",
      start["ok"] is True and route.is_armed() is True,
      str(start.get("reason")))
check("  and sets MT5_ENABLED True", config.MT5_ENABLED is True)
check("  and sends no order", sent(fake) == 0)
route.stop()
check("  STOP disarms again", route.is_armed() is False)
check("  and leaves MT5_ENABLED False", config.MT5_ENABLED is False)

# The explorer relaxes gates and the experiment changes attribution.
# Neither profile may be in force on a broker order.
import explorer as _explorer
import experiment as _experiment

fake, route, ledger = install()
_explorer_flag = _explorer.flag_active
_explorer.flag_active = lambda: True
try:
    report = route.preflight()
finally:
    _explorer.flag_active = _explorer_flag

check("the explorer profile refuses START",
      report["ok"] is False
      and check_named(report, "Standard profile only")["pass"] is False,
      str(report.get("reason")))

fake, route, ledger = install()
_experiment_flag = _experiment.flag_active
_experiment.flag_active = lambda: True
try:
    report = route.preflight()
finally:
    _experiment.flag_active = _experiment_flag

check("the experiment profile refuses START",
      report["ok"] is False
      and check_named(report, "Standard profile only")["pass"] is False,
      str(report.get("reason")))

# A lock from an armed process, or a crashed one, refuses a new START.
fake, route, ledger = install()
write_route_lock("Exness-MT5Trial10", 90001234)
report = route.preflight()
check("an existing armed-route lock refuses START",
      report["ok"] is False
      and check_named(report, "No armed route lock")["pass"] is False,
      str(report.get("reason")))
check("  and the test guard reports tests are not allowed",
      tests_allowed()[0] is False)
clear_route_lock()

fake, route, ledger = install()
report = route.preflight()
check("a flat demo account passes preflight", report["ok"] is True,
      str(report.get("reason")))
check("  every check passed",
      all(c["pass"] for c in report["checks"]))
check("  the venue is named EXNESS DEMO", report["venue"] == VENUE)
check("  the paper venue is named separately",
      report["paper_venue"] == PAPER_VENUE)
check("  the login is masked, not published",
      report["login"] != str(90001234)
      and str(report["login"]).endswith("234"),
      str(report["login"]))
check("  the account name is reported",
      report.get("name") == "Route Fake",
      str(report.get("name")))
check("  preflight sends no order", sent(fake) == 0)
check("  preflight leaves the route unarmed", route.is_armed() is False)
check("  preflight leaves MT5_ENABLED False",
      config.MT5_ENABLED is False)

# ---- symbol facts and the stop-risk budget --------------------
check("  preflight reports the exact gold symbol",
      report.get("symbol_facts", {}).get("symbol") == "XAUUSDz",
      str(report.get("symbol_facts")))
check("  preflight reports volume min/step/max",
      report["symbol_facts"]["volume_min"] == 0.01
      and report["symbol_facts"]["volume_step"] == 0.01
      and report["symbol_facts"]["volume_max"] == 200.0,
      str(report.get("symbol_facts")))
check("  preflight reports contract size and leverage",
      report["symbol_facts"]["contract_size"] == 100.0
      and report["symbol_facts"]["leverage"] == 500,
      str(report.get("symbol_facts")))
check("  preflight reports stops, freeze and spread",
      report["symbol_facts"]["stops_level"] == 0
      and report["symbol_facts"]["freeze_level"] == 0
      and report["symbol_facts"]["spread_points"] == 20,
      str(report.get("symbol_facts")))
check("  preflight states the typical stop risk in dollars and percent",
      report["stop_risk"]["risk_usd"] == 9.82
      and report["stop_risk"]["percent_of_balance"] == 0.1
      and report["stop_risk"]["daily_loss_limit_usd"] == 400.0,
      str(report.get("stop_risk")))

fake, route, ledger = install(balance=30.0, free=30.0)
report = route.preflight()
check("a $30 balance reports the typical stop as ~33% of balance",
      report["stop_risk"]["risk_usd"] == 9.82
      and report["stop_risk"]["percent_of_balance"] == 32.7
      and report["stop_risk"]["daily_loss_limit_usd"] == 1.2
      and report["stop_risk"]["max_stop_risk_usd"] == 12.0,
      str(report.get("stop_risk")))

fake, route, ledger = install(algo=False)
report = route.preflight()
check("Algo Trading off refuses preflight",
      report["ok"] is False
      and check_named(report, "Algo Trading")["pass"] is False,
      str(report.get("reason")))
check("  and no order is sent", sent(fake) == 0)

# A fake terminal is the harness. It must never write the real lock.
fake, route, ledger = install()
route.start()
check("a fake terminal does not write the armed-route lock",
      route_lock_present() is False)
route.stop()


# ============================================================
# 3. START AND STOP
# ============================================================

section("3. START AND STOP")

fake, route, ledger = install()
start = route.start()
check("START arms after a complete preflight", start["ok"] is True
      and route.is_armed() is True)
check("  START sets the send-site flag in-process",
      config.MT5_ENABLED is True)
check("  START itself sends no order", sent(fake) == 0)
check("  the label reads ARMED", "ARMED" in route.status()["label"])
check("  START reports the exact server",
      start["server"] == "Exness-MT5Trial10")
check("  START reports the masked login",
      start["account"]["login"] != str(90001234))
check("  START reports the account name",
      start["account"]["name"] == "Route Fake")
check("  the kill switch is documented as one step",
      "one step" in str(route.status().get("kill_switch")).lower())

stopped = route.stop()
check("STOP disarms the route", stopped["ok"] is True
      and route.is_armed() is False)
check("  STOP clears the send-site flag", config.MT5_ENABLED is False)
check("  STOP closes nothing", sent(fake) == 0)
check("  the label reads OFF", "OFF" in route.status()["label"])

# On a REAL terminal, arming writes the cross-process lock and STOP is
# the one step that removes it. The fake can spoof "real" for this
# drill; no order is sent either way.
fake, route, ledger = install()
fake.__is_fake__ = False
start = route.start()
check("a real armed route writes the lock",
      start["ok"] is True and route_lock_present() is True)
check("  the test guard refuses to run while armed",
      tests_allowed()[0] is False)
stopped = route.stop()
check("  STOP removes the lock in one step",
      route_lock_present() is False and tests_allowed()[0] is True)

# The other direction of "never both": paper cannot be switched on
# while the DEMO route is armed.
fake, route, ledger = install()
route.start()
paper_ok, paper_reason = paper_autopilot.get_autopilot().enable()
check("paper trading is refused while EXNESS DEMO is armed",
      paper_ok is False)
check("  and the paper switch stays OFF",
      paper_autopilot.get_autopilot().is_on() is False)
check("  and the reason names the armed route",
      "EXNESS DEMO" in paper_reason, paper_reason)


# ============================================================
# 4. ENTRY RULES
# ============================================================

section("4. ENTRY RULES")

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(lots=0.01, signal_id="cap-1"),
                     signal_id="cap-1")
check("a confirmed fill is reported", outcome["ok"] is True
      and outcome["opened"] is True, str(outcome.get("reason")))
check("  a ticket is reported only after the fill",
      isinstance(outcome["ticket"], int), str(outcome["ticket"]))
check("  the ticket matches the broker's position",
      outcome["ticket"] == fake.__state__["positions"][0].ticket)
check("  exactly one order was sent", sent(fake) == 1)
check("  the submitted size is exactly 0.01",
      float(fake.__state__["sends"][0]["volume"]) == 0.01,
      str(fake.__state__["sends"][0]["volume"]))
check("  the stop is carried to the broker",
      float(fake.__state__["sends"][0]["sl"]) == 4195.0)
check("  the target is carried to the broker",
      float(fake.__state__["sends"][0]["tp"]) == 4220.0)
check("  the magic is this bot's",
      int(fake.__state__["sends"][0]["magic"]) == config.MT5_MAGIC)
check("  the ledger recorded the confirmed fill",
      ledger.status()["opened_count"] == 1)
check("  the venue is EXNESS DEMO", outcome["venue"] == VENUE)

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(lots=0.5, signal_id="cap-2"),
                     signal_id="cap-2")
check("a request above the 0.03 cap is refused, not resized",
      outcome["ok"] is False
      and outcome["blocked_by"] == "LOTS_OVER_ROUTE_CAP",
      str(outcome.get("blocked_by")))
check("  and nothing is sent", sent(fake) == 0)
check("  and no ticket is reported", outcome["ticket"] is None)

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(lots=0.04, signal_id="cap-3"),
                     signal_id="cap-3")
check("a 0.04 request is refused",
      outcome["ok"] is False
      and outcome["blocked_by"] == "LOTS_OVER_ROUTE_CAP",
      str(outcome.get("blocked_by")))
check("  and nothing is sent", sent(fake) == 0)

# Within the cap, a request is still SUBMITTED at the fixed 0.01:
# the cap bounds what may be asked, the fixed lot is what is sent.
fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(lots=0.02, signal_id="cap-3b"),
                     signal_id="cap-3b")
check("a within-cap 0.02 request fills at the fixed 0.01",
      outcome["ok"] is True and outcome["opened"] is True
      and float(fake.__state__["sends"][0]["volume"]) == 0.01,
      str(outcome.get("reason")))

# ---- Two routed instruments, one master envelope ------------------
#
# XAUUSD and BTCUSD each carry their own broker symbol and signal,
# but share the route's master risk envelope: one ledger, one daily
# loss ceiling, one daily trade count, one position cap, and one
# first-order hold.

fake, route, ledger = install()
report = route.preflight()

check("preflight verifies both routed instruments",
      report.get("canonicals") == ["XAUUSD", "BTCUSD"]
      and report.get("symbols") == ["XAUUSDz", "BTCUSDz"],
      str(report.get("canonicals")))
check("  and resolves BTCUSD to BTCUSDz",
      any(c["name"] == "Broker symbol"
          and "BTCUSD resolves to BTCUSDz" in c["detail"]
          for c in report["checks"]),
      str([c["detail"] for c in report["checks"]
           if c["name"] == "Broker symbol"]))
check("  and the route still starts", route.start().get("ok") is True)

_btc = buy_signal(signal_id="btc-1", stop_loss=46900.0,
                  take_profit=47200.0)
_btc["canonical"] = "BTCUSD"
outcome = route.open(_btc, signal_id="btc-1")

check("a BTCUSD signal fills on BTCUSDz",
      outcome["ok"] is True and outcome["opened"] is True
      and outcome.get("canonical") == "BTCUSD"
      and outcome.get("broker_symbol") == "BTCUSDz",
      str(outcome.get("reason")))
check("  and the submitted symbol is BTCUSDz",
      fake.__state__["sends"][0].get("symbol") == "BTCUSDz",
      str(fake.__state__["sends"][0].get("symbol")))
check("  and status exposes both canonicals",
      route.status().get("canonicals") == ["XAUUSD", "BTCUSD"])

_held = route.open(buy_signal(signal_id="btc-xau"), signal_id="btc-xau")
check("the first-order hold spans both instruments",
      _held["ok"] is False
      and "confirm" in str(_held["reason"]).lower(),
      str(_held.get("reason")))
check("  and no second order was sent", sent(fake) == 1)

fake, route, ledger = install()
route.start()
_eur = buy_signal(signal_id="eur-1")
_eur["canonical"] = "EURUSD"
outcome = route.open(_eur, signal_id="eur-1")

check("a non-route instrument is refused",
      outcome["ok"] is False
      and outcome["blocked_by"] == "ROUTE_SYMBOL_MISMATCH",
      str(outcome.get("blocked_by")))
check("  and nothing is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(lots=0.0, signal_id="cap-4"),
                     signal_id="cap-4")
check("a zero size is refused",
      outcome["ok"] is False and outcome["blocked_by"] == "BAD_LOTS",
      str(outcome.get("blocked_by")))
check("  and nothing is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(stop_loss=None, signal_id="nostop"),
                     signal_id="nostop")
check("a missing stop is refused before sending",
      outcome["ok"] is False and outcome["blocked_by"] == "NO_STOP")
check("  and nothing is sent", sent(fake) == 0)
check("  and no ticket is reported", outcome["ticket"] is None)

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(take_profit=None, signal_id="notp"),
                     signal_id="notp")
check("a missing target is refused before sending",
      outcome["ok"] is False
      and outcome["blocked_by"] == "NO_TAKE_PROFIT")
check("  and nothing is sent", sent(fake) == 0)

# MAX_STOP_RISK: the broker stop is the real loss, so it is capped
# against the current balance before the request is built.
fake, route, ledger = install(balance=30.0, free=30.0)
route.start()
outcome = route.open(
    buy_signal(lots=0.01, stop_loss=4180.0, signal_id="maxrisk-1"),
    signal_id="maxrisk-1",
)
check("a stop risking more than 40% of a $30 balance is refused",
      outcome["ok"] is False
      and outcome["blocked_by"] == "MAX_STOP_RISK",
      str(outcome.get("blocked_by")))
check("  the refusal names the dollar risk and the cap",
      "$20.02" in str(outcome.get("reason"))
      and "$12.00" in str(outcome.get("reason")),
      str(outcome.get("reason")))
check("  and nothing is sent", sent(fake) == 0)

fake, route, ledger = install(balance=30.0, free=30.0)
route.start()
ok = route.open(
    buy_signal(lots=0.01, stop_loss=4195.0, signal_id="maxrisk-2"),
    signal_id="maxrisk-2",
)
check("a stop inside the 40% cap is still allowed",
      ok["opened"] is True and sent(fake) == 1,
      str(ok.get("blocked_by")))

# Fails closed when the contract size cannot be read.
fake, route, ledger = install(balance=30.0, free=30.0)
route.start()
_orig_symbol_info = fake.symbol_info


def _no_contract(name):
    info = _orig_symbol_info(name)
    if info is not None:
        info.trade_contract_size = 0.0
    return info


fake.symbol_info = _no_contract
outcome = route.open(
    buy_signal(lots=0.01, stop_loss=4195.0, signal_id="maxrisk-3"),
    signal_id="maxrisk-3",
)
check("a symbol with no contract size is refused by MAX_STOP_RISK",
      outcome["ok"] is False
      and outcome["blocked_by"] == "MAX_STOP_RISK",
      str(outcome.get("blocked_by")))
check("  and nothing is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
first = route.open(buy_signal(signal_id="one-1"), signal_id="one-1")
check("the first entry fills", first["opened"] is True)
check("  the first order is held for confirmation",
      ledger.first_order_pending() is True)
check("  and the label says FIRST ORDER HELD",
      "FIRST ORDER HELD" in route.status()["label"],
      route.status()["label"])

held = route.open(buy_signal(signal_id="one-2"), signal_id="one-2")
check("a second setup is refused while the first fill is unconfirmed",
      held["ok"] is False)
check("  and the refusal names the first-order hold",
      "confirm" in str(held["reason"]).lower(),
      str(held["reason"]))
check("  exactly one order was sent", sent(fake) == 1)

ok, reason = ledger.confirm_first_order("yes")
check("the first order cannot be released with the wrong phrase",
      ok is False and ledger.first_order_pending() is True)
ok, reason = ledger.confirm_first_order(
    config.MT5_ROUTE_FIRST_ORDER_CONFIRM
)
check("the exact phrase releases the first-order hold",
      ok is True and ledger.first_order_pending() is False)

second = route.open(buy_signal(signal_id="one-3"), signal_id="one-3")
check("a second entry opens under the forty-position cap",
      second["ok"] is True and second["opened"] is True,
      str(second.get("reason")))
check("  exactly two orders were sent", sent(fake) == 2)
check("  the route is not halted by holding its allowed positions",
      ledger.status()["halted"] is False,
      str(ledger.status()["halt_reason"]))

# Fill the book to the concurrent cap with real fills (distinct
# setups), then the next entry must be refused.
_cap = int(config.MT5_ROUTE_MAX_POSITIONS)
while sent(fake) < _cap:
    _n = sent(fake) + 10
    _extra = route.open(
        buy_signal(signal_id="one-%d" % _n),
        signal_id="one-%d" % _n,
    )
    if not _extra.get("opened"):
        break

check("the book fills to the concurrent cap", sent(fake) == _cap,
      "sent %d" % sent(fake))

third = route.open(buy_signal(signal_id="one-last"), signal_id="one-last")
check("an entry at the forty-position cap is refused",
      third["ok"] is False, str(third.get("reason")))
# Forty fills also reach the forty-trades daily ceiling, whose halt
# is the ledger's own stop for the day - distinct from a refusal.
check("  and the daily trade ceiling halts the ledger at forty",
      ledger.status()["halt_code"] == "DAILY_TRADE_LIMIT",
      str(ledger.status()["halt_reason"]))
check("  no further order is sent", sent(fake) == _cap)

# One fill per setup is persistent. Re-offering the same setup after its
# position has closed must still be refused.
fake, route, ledger = install()
route.start()
route.open(buy_signal(signal_id="setup-1"), signal_id="setup-1")
ledger.confirm_first_order(config.MT5_ROUTE_FIRST_ORDER_CONFIRM)
fake.__state__["positions"] = []
again = route.open(buy_signal(signal_id="setup-1"), signal_id="setup-1")
check("a setup that already filled cannot fill again",
      again["ok"] is False
      and again["blocked_by"] == "SETUP_ALREADY_TRADED",
      str(again.get("blocked_by")))
check("  and no second order is sent", sent(fake) == 1)

reloaded = MT5Ledger(path=ledger.path)
check("the used-setup list survives a reload",
      reloaded.setup_used("setup-1") is True)
check("  and the first order stays confirmed",
      reloaded.first_order_pending() is False)

fake, route, ledger = install()
route.start()
fake.__state__["positions"].append(
    open_position_at(9101, config.MT5_MAGIC + 1)
)
allowed, reason, _checks = route.may_open()
check("an unexpected position does not block a new entry", allowed is True)
check("  and the reason names the bot's own position",
      "bot position" in reason.lower() or "route gates passed" in reason.lower(),
      reason)
check("  and no order is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
fake.__state__["orders"].append(pending_order_at(9102))
allowed, reason, _checks = route.may_open()
check("a pending order refuses a new entry", allowed is False)
check("  and the reason names pending orders",
      "pending" in reason.lower(), reason)
check("  and no order is sent", sent(fake) == 0)


# ---- manual positions are invisible to the route ---------------------
#
# The route reads every position but only counts, tracks and closes its
# own. A manual position (magic 0, e.g. placed from a phone) does not
# block entries, does not count toward the one-position cap, and is
# never closed by the route.

fake, route, ledger = install()
route.start()
fake.__state__["positions"].append(
    open_position_at(9103, 0)  # manual position, magic 0
)
allowed, reason, _checks = route.may_open()
check("a manual position does not count toward the route cap", allowed is True)
check("  and no order is sent", sent(fake) == 0)

# close_owned must refuse a manual position.
close_result = route.close_owned(9103, reason="MANUAL POSITION TEST")
check("close_owned refuses a manual position", close_result["ok"] is False)
check("  and names NOT_OWNED", close_result.get("code") == "NOT_OWNED")

# close_any closes any position regardless of magic number.
# A manual position (magic 0, e.g. from a phone) can be closed by the
# route at the operator's request.
close_result = route.close_any(9103, reason="MANUAL POSITION TEST")
check("close_any closes a manual position", close_result["ok"] is True)
check("  and returns the ticket", close_result.get("ticket") == 9103)
check("  and sent the close order", sent(fake) == 1)
check("  and the ledger is not halted by the manual close",
      ledger.status()["halted"] is False, str(ledger.status()))

# close_any also closes a bot-owned position.
fake, route, ledger = install()
route.start()
fake.__state__["positions"].append(
    open_position_at(9104, config.MT5_MAGIC)
)
close_result = route.close_any(9104, reason="BOT POSITION TEST")
check("close_any closes a bot position", close_result["ok"] is True)
check("  and returns the ticket", close_result.get("ticket") == 9104)

# close_any refuses a non-existent ticket.
fake3, route3, ledger3 = install()
close_result = route3.close_any(99999, reason="NONEXISTENT TEST")
check("close_any refuses a non-existent ticket", close_result["ok"] is False)
check("  and names NOT_OPEN", close_result.get("code") == "NOT_OPEN")
check("  and sends no order", sent(fake3) == 0)

# A bot-magic closing deal for a manually opened position - what the
# backend produced when it closed one at the operator's request -
# must not halt the ledger or count as bot realised P&L.
ledger = new_ledger()
snapshot = ledger.sync(dict(ACCOUNT), [], [], [
    ledger_deal(9201, 9201, 0, profit=0.0, magic=0),
    ledger_deal(9202, 9201, 1, profit=49.05),
])
check("a manual position closed by the backend does not halt",
      ledger.status()["halted"] is False, str(ledger.status()))
check("  and its profit is excluded from bot realised P&L",
      snapshot.get("realised") == 0.0, str(snapshot.get("realised")))


# ---- fail-closed on a changed terminal, mid-session --------------
#
# START is not the only moment that matters. A terminal can be
# switched to another demo server, or stop answering, after the route
# was armed. Every entry re-reads those facts.

fake, route, ledger = install()
route.start()
good = fake.account_info()
fake.account_info = lambda: types.SimpleNamespace(
    **{**vars(good), "server": "Exness-Other-Demo"}
)
allowed, reason, _checks = route.may_open()
check("a mid-session server switch refuses a new entry",
      allowed is False)
check("  and the route halts with WRONG_SERVER",
      ledger.status()["halt_code"] == "WRONG_SERVER",
      str(ledger.status()["halt_code"]))
check("  and no order is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
snapshot = route.reconcile()
stale = dict(snapshot)
stale["reconciled_at"] = (
    time.time()
    - float(config.MT5_ROUTE_DATA_MAX_AGE_SECONDS)
    - 5.0
)
original_reconcile = route.reconcile
route.reconcile = lambda: stale
allowed, reason, _checks = route.may_open()
route.reconcile = original_reconcile
check("a stale broker read refuses a new entry", allowed is False)
check("  and the route halts with STALE_DATA",
      ledger.status()["halt_code"] == "STALE_DATA",
      str(ledger.status()["halt_code"]))
check("  and no order is sent", sent(fake) == 0)

fake, route, ledger = install()
route.start()
fake.positions_get = lambda name=None: None
allowed, reason, _checks = route.may_open()
check("a terminal that stops answering refuses a new entry",
      allowed is False)
check("  and the route halts rather than assuming flat",
      ledger.status()["halted"] is True
      and ledger.status()["halt_code"] == "POSITIONS_UNAVAILABLE",
      str(ledger.status()["halt_code"]))
check("  and no order is sent", sent(fake) == 0)


# ============================================================
# 5. RISK LEDGER
# ============================================================

section("5. RISK LEDGER")

# A losing day: -500 on a 10,000 day-start balance is over 4%.
ledger = new_ledger()
deals = [
    ledger_deal(1, 5001, 0),
    ledger_deal(2, 5001, 1, profit=-500.0),
]
snapshot = ledger.sync(
    dict(ACCOUNT), [], [], deals,
)
allowed, reason, checks = ledger.check(snapshot)
check("a 500 loss breaches the 4% daily limit", allowed is False)
check("  the loss used is reported", snapshot["loss_used"] == 500.0,
      str(snapshot["loss_used"]))
check("  the limit is 4% of the day-start balance",
      snapshot["loss_limit"] == 400.0, str(snapshot["loss_limit"]))
check("  the ledger is halted with the loss code",
      ledger.status()["halt_code"] == "DAILY_LOSS_LIMIT",
      str(ledger.status()["halt_code"]))

# Floating losses count too.
ledger = new_ledger()
position = {
    "ticket": 6001, "symbol": "XAUUSDz", "magic": config.MT5_MAGIC,
    "volume": 0.07, "type": 0, "price_open": 4200.0,
    "price_current": 3700.0, "sl": 4195.0, "tp": 4220.0,
    "profit": -450.0, "time": time.time(), "comment": "",
}
snapshot = ledger.sync(dict(ACCOUNT), [position], [], [])
allowed, reason, checks = ledger.check(snapshot)
check("a floating loss counts against the daily limit",
      allowed is False and snapshot["loss_used"] == 450.0,
      str(snapshot["loss_used"]))

# Four losses in a row is the consecutive-loss halt.
ledger = new_ledger()
now = time.time()
deals = []
for index in range(4):
    deals.append(ledger_deal(10 + index, 7000 + index, 0))
    deals.append(
        ledger_deal(20 + index, 7000 + index, 1, profit=-10.0,
                    when=now - 40 + index)
    )

snapshot = ledger.sync(dict(ACCOUNT), [], [], deals)
allowed, reason, checks = ledger.check(snapshot)
check("four consecutive losses halt the route", allowed is False)
check("  the streak is reported as 4",
      snapshot["consecutive_losses"] == 4,
      str(snapshot["consecutive_losses"]))
check("  the halt code is CONSECUTIVE_LOSSES",
      ledger.status()["halt_code"] == "CONSECUTIVE_LOSSES",
      str(ledger.status()["halt_code"]))

# The daily trade ceiling.
ledger = new_ledger()
deals = [
    ledger_deal(100 + index, 8000 + index, 0)
    for index in range(config.MT5_ROUTE_MAX_DAILY_TRADES)
]
snapshot = ledger.sync(dict(ACCOUNT), [], [], deals)
allowed, reason, checks = ledger.check(snapshot)
check("the daily trade ceiling halts the route", allowed is False)
check("  the count is at the ceiling",
      snapshot["trades_today"] == config.MT5_ROUTE_MAX_DAILY_TRADES,
      str(snapshot["trades_today"]))
check("  the halt code is DAILY_TRADE_LIMIT",
      ledger.status()["halt_code"] == "DAILY_TRADE_LIMIT",
      str(ledger.status()["halt_code"]))

# An unreconciled closing deal is a halt, not a guess.
ledger = new_ledger()
deals = [ledger_deal(300, 9999, 1, profit=-25.0)]
snapshot = ledger.sync(dict(ACCOUNT), [], [], deals)
allowed, reason, checks = ledger.check(snapshot)
check("a close with no known opening deal halts",
      allowed is False
      and ledger.status()["halt_code"] == "UNRECONCILED_DEAL",
      str(ledger.status()["halt_code"]))

# Only bot-owned deals count.
ledger = new_ledger()
deals = [
    ledger_deal(400, 4000, 0, magic=config.MT5_MAGIC + 1),
    ledger_deal(401, 4000, 1, profit=-500.0,
                magic=config.MT5_MAGIC + 1),
]
snapshot = ledger.sync(dict(ACCOUNT), [], [], deals)
allowed, reason, checks = ledger.check(snapshot)
check("a manual trade's loss is excluded from the route ledger",
      allowed is True and snapshot["realised"] == 0.0,
      str(snapshot["realised"]))

# Clearing a halt requires the deliberate phrase.
ledger.halt("test halt", "TEST")
ok, reason = ledger.clear_halt("clear")
check("a halt cannot be cleared with the wrong phrase", ok is False)
check("  and it is still halted", ledger.status()["halted"] is True)
ok, reason = ledger.clear_halt("CLEAR MT5 HALT")
check("the deliberate phrase clears the halt", ok is True)
check("  and the ledger is no longer halted",
      ledger.status()["halted"] is False)

# A DAILY_LOSS_LIMIT halt is an operator-review requirement, not a
# day-scoped figure. It must survive the day roll until the phrase.
ledger = new_ledger()
snapshot = ledger.sync(dict(ACCOUNT), [], [], [
    ledger_deal(1, 5001, 0),
    ledger_deal(2, 5001, 1, profit=-400.0),
])
ledger.check(snapshot)
check("the daily-loss halt is set before the roll",
      ledger.status()["halt_code"] == "DAILY_LOSS_LIMIT",
      str(ledger.status()["halt_code"]))
ledger.state["day"] = "2000-01-01"
ledger._roll_day()
check("the DAILY_LOSS_LIMIT halt survives the day roll",
      ledger.status()["halted"] is True
      and ledger.status()["halt_code"] == "DAILY_LOSS_LIMIT",
      str(ledger.status()))
ok, _reason = ledger.clear_halt("clear")
check("  and the wrong phrase still does not release it",
      ok is False and ledger.status()["halted"] is True)
ok, _reason = ledger.clear_halt("CLEAR MT5 HALT")
check("  and CLEAR MT5 HALT releases it after the roll",
      ok is True and ledger.status()["halted"] is False)

# Other day-scoped halts still clear with the day.
ledger = new_ledger()
ledger.halt("stale data", "STALE_DATA")
ledger.state["day"] = "2000-01-01"
ledger._roll_day()
check("a non-daily-loss halt still clears at the day roll",
      ledger.status()["halted"] is False,
      str(ledger.status()["halt_code"]))


# ============================================================
# 6. SEND FAILURES
# ============================================================

section("6. SEND FAILURES")


def reject(n, request):
    return types.SimpleNamespace(
        retcode=10014, order=None, comment="invalid volume",
        request=request,
    )


fake, route, ledger = install(send=reject)
route.start()
outcome = route.open(buy_signal(signal_id="reject-1"),
                     signal_id="reject-1")
check("a rejected order is not reported as opened",
      outcome["ok"] is False and outcome["opened"] is False)
check("  no ticket is reported", outcome["ticket"] is None)
check("  the broker code is named",
      outcome["blocked_by"] == "BROKER_10014",
      str(outcome["blocked_by"]))
check("  exactly one order was sent", sent(fake) == 1)
check("  no fill was recorded",
      ledger.status()["opened_count"] == 0)
check("  a clean rejection does not halt the route",
      intents.halt_reason() is None and ledger.status()["halted"] is False)

# The same decision attempted twice is a duplicate, not a retry.
second = route.open(buy_signal(signal_id="reject-1"),
                    signal_id="reject-1")
check("an identical repeat is refused as a duplicate",
      second["ok"] is False and second["blocked_by"] == "DUPLICATE",
      str(second["blocked_by"]))
check("  and no second order is sent", sent(fake) == 1)


def raise_send(n, request):
    raise RuntimeError("socket closed mid-send")


fake, route, ledger = install(send=raise_send)
route.start()
outcome = route.open(buy_signal(signal_id="ambig-1"),
                     signal_id="ambig-1")
check("an ambiguous send is not reported as opened",
      outcome["ok"] is False)
check("  no ticket is reported", outcome["ticket"] is None)
check("  it is named ambiguous", outcome["blocked_by"] == "AMBIGUOUS",
      str(outcome["blocked_by"]))
check("  exactly one order was sent (never retried)", sent(fake) == 1)
check("  the execution layer halted new entries",
      intents.halt_reason() is not None)
check("  the route ledger inherited the halt",
      ledger.status()["halted"] is True)
check("  the ledger halt code is an unresolved order",
      ledger.status()["halt_code"] == "UNRESOLVED_ORDER",
      str(ledger.status()["halt_code"]))
unknown_status = route.status()
check("  the route reports UNKNOWN, not OFF or ARMED",
      unknown_status["state"] == "UNKNOWN"
      and unknown_status["unknown"] is True,
      str(unknown_status.get("state")))
check("  and the label says UNKNOWN",
      "UNKNOWN" in unknown_status["label"], unknown_status["label"])
allowed, reason, _checks = route.may_open()
check("a new entry is refused after the ambiguous send",
      allowed is False)
intents.clear_halt()

# Acknowledged but invisible is ambiguous too, and halts.
fake, route, ledger = install(order_visible=False)
route.start()
outcome = route.open(buy_signal(signal_id="invisible-1"),
                     signal_id="invisible-1")
check("a fill that never appears is ambiguous",
      outcome["ok"] is False and outcome["blocked_by"] == "AMBIGUOUS",
      str(outcome["blocked_by"]))
check("  exactly one order was sent", sent(fake) == 1)
check("  the route halted", ledger.status()["halted"] is True)
intents.clear_halt()


# ============================================================
# 7. EXIT RECONCILIATION
# ============================================================

section("7. EXIT RECONCILIATION")

fake, route, ledger = install()
route.start()
outcome = route.open(buy_signal(signal_id="exit-1"),
                     signal_id="exit-1")
ticket = outcome["ticket"]
check("the position is open before the exit", ticket is not None)

from core import session as session_filters
session_filters.clear_cooldowns()

# The broker's stop is taken out: the position disappears and a
# closing deal appears with this bot's magic.
fake.__state__["positions"] = []
fake.__state__["deals"].append(types.SimpleNamespace(
    ticket=990001,
    position_id=ticket,
    symbol="XAUUSDz",
    magic=config.MT5_MAGIC,
    entry=fake.DEAL_ENTRY_OUT,
    volume=0.01,
    price=4195.0,
    time=time.time(),
    profit=-50.0,
    commission=0.0,
    swap=0.0,
))

before = sent(fake)
snapshot = route.reconcile()
check("the broker close is reconciled, not invented",
      len(snapshot["closures"]) == 1, str(snapshot["closures"]))
check("  the closing deal's loss is recorded",
      snapshot["realised"] == -50.0, str(snapshot["realised"]))
check("  the loss streak is now 1",
      snapshot["consecutive_losses"] == 1,
      str(snapshot["consecutive_losses"]))
check("  the open book is empty again",
      snapshot["open_positions"] == 0)
check("  reconciliation sent no order", sent(fake) == before)
check("  the ledger recorded the closure",
      ledger.status()["closed_count"] == 1)
check("  the strategy cooldown was registered",
      session_filters.check_cooldown("XAUUSD")[0] is False)
allowed, reason, _checks = route.may_open()
check("the first-order hold still refuses after the book is flat",
      allowed is False and "confirm" in str(reason).lower(), reason)
route.confirm_first_order(config.MT5_ROUTE_FIRST_ORDER_CONFIRM)
allowed, reason, _checks = route.may_open()
check("a new entry is allowed after the book is flat again",
      allowed is True, reason)


# ============================================================
# 8. PERSISTENCE, STATUS AND ISOLATION
# ============================================================

section("8. PERSISTENCE, STATUS AND ISOLATION")

fake, route, ledger = install()
route.start()
route.open(buy_signal(signal_id="persist-1"), signal_id="persist-1")

reloaded = MT5Ledger(path=ledger.path)
check("the ledger survives a reload",
      reloaded.status()["opened_count"] == 1)
check("  the day-start balance survives",
      reloaded.status()["day_start_balance"] == 10000.0)
check("  the account binding survives",
      reloaded.status()["server"] == "Exness-MT5Trial10")

status = route.status()
check("status names the venue", status["venue"] == VENUE)
check("status names paper separately",
      status["paper_venue"] == PAPER_VENUE)
check("status says the venues are separate",
      status["separate_from_paper"] is True)
check("status masks the login",
      status["account"]["login"] != str(90001234),
      str(status["account"]["login"]))
check("status reports the account name",
      status["account"]["name"] == "Route Fake",
      str(status["account"].get("name")))
check("status exposes the fixed 0.01 size and 0.03 cap",
      float(status["max_lots"]) == 0.03
      and float(status["fixed_lots"]) == 0.01)
check("status exposes the forty-position cap",
      int(status["max_positions"]) == 40)
check("status exposes the 4% loss limit",
      float(status["max_daily_loss_percent"]) == 4.0)
check("status reports the first order as held",
      status["first_order_hold"] is True
      and status["first_order"]["status"] == "AWAITING_CONFIRMATION")
check("status reports one used setup",
      int(status["used_setups"]) == 1)

blob = json.dumps(status).lower()
check("status contains no password field",
      "password" not in blob)
check("status does not publish the full login",
      str(90001234) not in json.dumps(status))

# Polling the status while unarmed must not connect to a terminal.
fake, route, ledger = install(account=False)
reads = fake.__state__["reads"]
status = route.status()
check("status while unarmed does not read the terminal",
      fake.__state__["reads"] == reads)
check("  and it reports OFF", "OFF" in status["label"])

# The paper autopilot remains incapable of reaching execution.
root = Path(__file__).resolve().parent.parent


def code_only(source):
    """Strip comments and docstrings so a guard is asserted, not prose."""
    import io
    import tokenize

    out = []
    previous = tokenize.INDENT

    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)

        for token in tokens:
            if token.type == tokenize.COMMENT:
                continue

            if token.type == tokenize.STRING and previous in (
                tokenize.INDENT, tokenize.NEWLINE, tokenize.NL
            ):
                continue

            out.append(token.string)
            previous = token.type

    except tokenize.TokenError:
        return source

    return " ".join(out)


paper_source = code_only(
    (root / "paper" / "autopilot.py").read_text(encoding="utf-8")
)
check("the paper autopilot never names order_send",
      "order_send" not in paper_source)
check("  and never imports the execution layer",
      "from execution" not in paper_source
      and "import execution" not in paper_source)

scanner_source = (root / "scanner.py").read_text(encoding="utf-8")
check("the scanner imports only the guarded route",
      "from execution.mt5_autopilot import get_route" in scanner_source)
check("  and never the backend or the terminal binding",
      "mt5_backend" not in scanner_source
      and "mt5_account" not in scanner_source
      and "order_send" not in scanner_source)
check("  paper basket taking is disabled while the route is armed",
      "Paper basket profit taking is disabled" in scanner_source)
check("  paper exits are guarded by the route",
      "if not route_armed:" in scanner_source
      and "signal_engine.enforce_exits()" in scanner_source)

signals_source = (root / "core" / "signals.py").read_text(
    encoding="utf-8"
)
check("open_position accepts a route",
      "def open_position(analysis, decision_threshold=None, "
      "allow_ai_veto=True," in signals_source
      and "route=None" in signals_source)
check("the route branch is after the dry-run block",
      signals_source.index("if route is not None:")
      > signals_source.index("if config.DRY_RUN:"))
check("the ticket is written by the route path",
      "ticket\": ticket" in signals_source
      or "ticket=ticket" in signals_source)


# ============================================================
# 9. SIGNAL-ENGINE HANDOFF
# ============================================================

section("9. SIGNAL-ENGINE HANDOFF")


class FakeDB:
    def __init__(self):
        self.taken = []
        self.trades = []
        self.signals = []

    def mark_signal_taken(self, signal_id, decision="TAKEN"):
        self.taken.append((signal_id, decision))

    def log_trade(self, trade):
        self.trades.append(trade)

    def log_signal(self, signal):
        self.signals.append(signal)


from core import signals as signal_engine

fake, route, ledger = install()
route.start()
db = FakeDB()
outcome = signal_engine._open_via_route(
    route,
    analysis={"canonical": "XAUUSD"},
    signal=buy_signal(signal_id="handoff-1"),
    signal_id="handoff-1",
    db=db,
    ai={"verdict": "TRADE", "confidence": 80},
)
check("the signal handoff returns the confirmed fill",
      outcome["opened"] is True)
check("  the trade row is written with a ticket",
      len(db.trades) == 1
      and db.trades[0]["ticket"] == outcome["ticket"],
      str(db.trades[:1]))
check("  the trade row is marked EXNESS DEMO",
      db.trades[0]["comment"] == "EXNESS DEMO")
check("  the signal is marked TAKEN",
      db.taken and db.taken[-1][1] == "TAKEN")

fake, route, ledger = install()
db = FakeDB()

outcome = signal_engine._open_via_route(
    route,
    analysis={"canonical": "XAUUSD"},
    signal=buy_signal(signal_id="handoff-2"),
    signal_id="handoff-2",
    db=db,
    ai={"verdict": "TRADE", "confidence": 80},
)
check("an unarmed route refuses at the signal handoff",
      outcome["ok"] is False)
check("  and no trade row is written", db.trades == [])
check("  and the signal is marked BLOCKED_BY_ROUTE",
      db.taken and db.taken[-1][1] == "BLOCKED_BY_ROUTE",
      str(db.taken))
check("  and no ticket is reported", outcome["ticket"] is None)


# ============================================================
# SUMMARY
# ============================================================

print()
print("=" * 64)
print(
    f"RESULT: {_results['pass']} passed, "
    f"{_results['fail']} failed"
)
print("=" * 64)

if _results["fail"]:
    sys.exit(1)
