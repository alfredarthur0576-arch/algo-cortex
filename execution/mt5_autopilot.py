"""
Guarded autonomous Exness DEMO route
====================================

One deliberately-started route from the existing signal engine to the
broker's demo account. It is not the paper autopilot and it does not
replace it.

The shape of the guarantee
--------------------------
The scanner keeps making every existing decision: provenance, score,
trend, location, session, spread, cooldown, AI veto and the strategy's
own plan. This module is reached only after all of them have passed,
and it applies the remaining account-level rules on the broker's own
book:

    exact server          Exness-MT5Trial10, in addition to DEMO
    flat start            no positions and no pending orders
    position cap          at most 40 bot-owned positions open at once
    one per setup         one confirmed fill per setup identity, persisted
    fixed size            submitted at exactly 0.01 lots; a request
                          above the 0.03 cap is refused
    broker-held exit      stop loss and take profit are mandatory
    first order hold      the first confirmed fill waits for confirmation
    risk ledger           4% daily loss, 40 trades, 4 losses in a row
    standard profile      no explorer or experiment profile may be active
    phone account         a configured phone login refuses to arm
    fail closed           missing, stale or unreconciled data refuses

There is no live path. `mt5_account.demo_account()` is the only way a
request can be built, and it refuses unless the broker reports DEMO.
The route adds the exact-server check on top; that is a second lock,
not a replacement for the first.

What "start" and "stop" mean
----------------------------
START is a deliberate operator action. It runs the read-only preflight,
and only when every check passes does it set `config.MT5_ENABLED` in
memory and allow entries. Nothing is armed at import; a restart comes
back unarmed.

STOP prevents new entries. It does not close a position: the broker
holds the stop and target, and flattening on a switch press would be a
decision the operator did not make. Reconciliation continues so the
ledger can record the broker's own exit.

The paper exit manager never runs against this book. `core.signals`
enforce_exits and the basket manager remain paper-only; the scanner
skips them when the route is armed. MT5 exits are the broker's stop and
target, plus this module's reconciliation of the resulting deals.
"""

import json
import math
import os
import threading
import time
from datetime import datetime, timedelta

import config

from execution import audit, intents, mt5_account, mt5_backend
from execution.contract import OrderRequest
from execution.mt5_backend import MT5Backend
from execution.mt5_ledger import (
    LedgerError,
    MT5Ledger,
    get_ledger,
    lock_path,
    mask_login,
)


VENUE = "EXNESS DEMO"
PAPER_VENUE = "PAPER SIMULATOR"


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)

    return getattr(obj, name, default)


def _account_dict(info):
    balance = _get(info, "balance")
    equity = _get(info, "equity")

    try:
        balance = float(balance)
        equity = float(equity)

    except (TypeError, ValueError):
        balance = None
        equity = None

    return {
        "login": _get(info, "login"),
        "trade_mode": _get(info, "trade_mode"),
        "server": str(_get(info, "server", "") or ""),
        "currency": str(_get(info, "currency", "") or ""),
        "balance": balance,
        "equity": equity,
        "leverage": int(_get(info, "leverage", 0) or 0),
        "name": str(_get(info, "name", "") or ""),
        "trade_allowed": bool(_get(info, "trade_allowed", 0)),
        "trade_expert": bool(_get(info, "trade_expert", 0)),
        "margin": float(_get(info, "margin", 0) or 0.0),
        "margin_free": float(_get(info, "margin_free", 0) or 0.0),
    }


def _symbol_facts(info, account=None):
    """
    The broker-side facts preflight reports for the traded symbol.

    Read-only and defensive: a missing field is reported as 0/empty
    rather than raising, because preflight must show the whole picture
    and let the individual checks decide what is fatal.
    """
    return {
        "symbol": str(
            _get(info, "name", "") or _get(info, "symbol", "") or ""
        ),
        "volume_min": float(_get(info, "volume_min", 0) or 0),
        "volume_step": float(_get(info, "volume_step", 0) or 0),
        "volume_max": float(_get(info, "volume_max", 0) or 0),
        "contract_size": float(_get(info, "trade_contract_size", 0) or 0),
        "leverage": int(_get(account, "leverage", 0) or 0),
        "stops_level": int(_get(info, "trade_stops_level", 0) or 0),
        "freeze_level": int(_get(info, "trade_freeze_level", 0) or 0),
        "spread_points": int(_get(info, "spread", 0) or 0),
        "digits": int(_get(info, "digits", 0) or 0),
        "point": float(_get(info, "point", 0) or 0),
        "bid": float(_get(info, "bid", 0) or 0),
        "ask": float(_get(info, "ask", 0) or 0),
    }


def _position_dict(position):
    return {
        "ticket": int(_get(position, "ticket", 0) or 0),
        "symbol": str(_get(position, "symbol", "") or ""),
        "magic": int(_get(position, "magic", 0) or 0),
        "volume": float(_get(position, "volume", 0) or 0.0),
        "type": int(_get(position, "type", -1)),
        "price_open": float(_get(position, "price_open", 0) or 0.0),
        "price_current": float(_get(position, "price_current", 0) or 0.0),
        "sl": float(_get(position, "sl", 0) or 0.0),
        "tp": float(_get(position, "tp", 0) or 0.0),
        "profit": float(_get(position, "profit", 0) or 0.0),
        "time": float(_get(position, "time", 0) or 0.0),
        "comment": str(_get(position, "comment", "") or ""),
    }


def _order_dict(order):
    return {
        "ticket": int(_get(order, "ticket", 0) or 0),
        "symbol": str(_get(order, "symbol", "") or ""),
        "magic": int(_get(order, "magic", 0) or 0),
        "volume": float(_get(order, "volume_current", 0)
                        or _get(order, "volume_initial", 0) or 0.0),
        "type": int(_get(order, "type", -1)),
        "price_open": float(_get(order, "price_open", 0) or 0.0),
        "sl": float(_get(order, "sl", 0) or 0.0),
        "tp": float(_get(order, "tp", 0) or 0.0),
        "time_setup": float(_get(order, "time_setup", 0) or 0.0),
        "comment": str(_get(order, "comment", "") or ""),
    }


# ============================================================
# THE ARMED-ROUTE LOCK
# ============================================================
#
# A route armed in one process must not be tested, restarted or armed
# again by another. The lock is written only when the terminal is REAL
# (not the in-memory fake), and it is removed by the one-step STOP. A
# stale lock is fail-closed: the operator must inspect it rather than
# have the tests ignore it. This is the cross-process half of "no tests
# while armed".

def route_lock_present():
    return lock_path().exists()


def route_lock_record():
    try:
        return json.loads(lock_path().read_text(encoding="utf-8"))

    except Exception:
        return None


def write_route_lock(server, login):
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    record = {
        "pid": os.getpid(),
        "server": str(server or ""),
        "login": mask_login(login),
        "started_at": time.time(),
    }

    path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    return path


def clear_route_lock():
    """
    Remove the lock, but only if it belongs to this process.

    A lock written by another process is not this process's to delete:
    claiming it would be a way for a second engine to look disarmed
    while the first is still sending.
    """
    path = lock_path()

    if not path.exists():
        return False

    record = route_lock_record() or {}

    if int(record.get("pid") or 0) != os.getpid():
        return False

    try:
        path.unlink()

    except OSError:
        return False

    return True


def route_canonicals():
    """
    Every canonical this route may trade, in configured order.

    The first entry is the primary instrument used for the legacy
    report fields and the typical-stop budget. Falls back to the
    single configured symbol when the list is absent.
    """
    symbols = (
        getattr(config, "MT5_ROUTE_SYMBOLS", None)
        or (config.MT5_ROUTE_SYMBOL,)
    )

    return tuple(dict.fromkeys(str(s).upper() for s in symbols))


def route_broker_symbol(canonical):
    """The broker's exact symbol name for one routed canonical."""
    mapping = getattr(config, "MT5_ROUTE_BROKER_SYMBOLS", None) or {}
    key = str(canonical or "").upper()

    if key in mapping:
        return str(mapping[key])

    return str(config.MT5_ROUTE_BROKER_SYMBOL)


def canonical_for_broker_symbol(broker_symbol):
    """The routed canonical a broker symbol belongs to, or None."""
    for canonical in route_canonicals():
        if route_broker_symbol(canonical) == str(broker_symbol):
            return canonical

    return None


def tests_allowed():
    """
    (ok, reason) for running the test suite.

    Tests use a fake terminal and never send an order, but a real
    armed route in another process means an order may be in flight.
    The operator asked for no test runs while armed, so this is the
    guard the suite calls before it starts.
    """
    if route_lock_present():
        record = route_lock_record() or {}

        return False, (
            "A REAL Exness DEMO route is armed (pid "
            f"{record.get('pid')}, server {record.get('server')}, "
            f"login {record.get('login')}). The operator rule is: no "
            "tests run while armed. Disarm with STOP first. If the "
            f"process is gone, inspect and remove {lock_path()}."
        )

    return True, "No armed route lock is present."


def assert_tests_allowed():
    ok, reason = tests_allowed()

    if not ok:
        raise RuntimeError(reason)

    return True



class MT5Route:
    """
    The guarded demo route.

    Built with injectable backend and ledger so the whole thing can be
    exercised against a fake terminal, with no broker reachable.
    """

    def __init__(self, backend=None, ledger=None):
        self.backend = backend or MT5Backend()
        self.ledger = ledger or get_ledger()

        self._lock = threading.RLock()
        self._armed = False
        self._in_flight = False
        self._recent = {}
        self._last_snapshot = None
        self._last_error = None
        self._started_at = None
        self._passes = 0
        self._opened = 0
        self._last_risk_checks = []
        self.last_decisions = {}
        self._lock_written = False
        self._terminal_is_fake = True

    # ---- small terminal reads ----------------------------------

    def _binding(self):
        mt5 = mt5_account._binding()

        if mt5 is None:
            raise LedgerError(
                "NO_BINDING",
                "The MetaTrader5 package is not installed, so the route "
                "cannot read or trade the demo account.",
            )

        if not mt5_account.ensure_initialised():
            raise LedgerError(
                "NO_CONNECTION",
                "Could not connect to MetaTrader 5. Open the terminal and "
                "log in to the Exness demo account.",
            )

        return mt5

    def _read_account(self, mt5):
        try:
            info = mt5.account_info()

        except Exception as error:
            raise LedgerError(
                "NO_ACCOUNT",
                f"account_info() failed: {error}",
            )

        if info is None:
            raise LedgerError(
                "NO_ACCOUNT",
                "No account is logged in. The route refuses to guess.",
            )

        return _account_dict(info)

    def _read_positions(self, mt5):
        getter = getattr(mt5, "positions_get", None)

        if getter is None:
            raise LedgerError(
                "POSITIONS_UNAVAILABLE",
                "This terminal has no positions_get(), so the open book "
                "cannot be read. Refusing.",
            )

        try:
            raw = getter()

        except Exception as error:
            raise LedgerError(
                "POSITIONS_UNAVAILABLE",
                f"positions_get() failed: {error}",
            )

        if raw is None:
            raise LedgerError(
                "POSITIONS_UNAVAILABLE",
                "positions_get() returned nothing, which is not the same "
                "as an empty book. Refusing rather than assuming flat.",
            )

        return [_position_dict(position) for position in raw]

    def _read_orders(self, mt5):
        getter = getattr(mt5, "orders_get", None)

        if getter is None:
            raise LedgerError(
                "ORDERS_UNAVAILABLE",
                "This terminal has no orders_get(), so pending orders "
                "cannot be ruled out. Refusing.",
            )

        try:
            raw = getter()

        except Exception as error:
            raise LedgerError(
                "ORDERS_UNAVAILABLE",
                f"orders_get() failed: {error}",
            )

        if raw is None:
            raise LedgerError(
                "ORDERS_UNAVAILABLE",
                "orders_get() returned nothing, which is not the same as "
                "no pending orders. Refusing.",
            )

        return [_order_dict(order) for order in raw]

    def _read_deals(self, mt5, now=None):
        getter = getattr(mt5, "history_deals_get", None)

        if getter is None:
            raise LedgerError(
                "DEALS_UNAVAILABLE",
                "This terminal has no history_deals_get(), so the loss "
                "ledger cannot be reconciled. Refusing.",
            )

        now = time.time() if now is None else now
        days = int(getattr(config, "MT5_ROUTE_HISTORY_DAYS", 30))
        start = datetime.fromtimestamp(now - days * 86400)
        end = datetime.now() + timedelta(seconds=5)

        try:
            raw = getter(start, end)

        except Exception as error:
            raise LedgerError(
                "DEALS_UNAVAILABLE",
                f"history_deals_get() failed: {error}",
            )

        if raw is None:
            raise LedgerError(
                "DEALS_UNAVAILABLE",
                "history_deals_get() returned nothing, which is not the "
                "same as no deals. Refusing rather than losing the loss "
                "history.",
            )

        return list(raw)

    def _read_market(self, now=None):
        mt5 = self._binding()
        account = self._read_account(mt5)

        return {
            "mt5": mt5,
            "account": account,
            "positions": self._read_positions(mt5),
            "orders": self._read_orders(mt5),
            "deals": self._read_deals(mt5, now),
            "read_at": time.time() if now is None else now,
        }

    def _resolve_symbol(self, mt5, canonical=None):
        """
        The broker symbol, verified from both directions.

        The resolver decides what the backend will actually send. The
        terminal decides what exists. Both must name the exact symbol
        this route was configured for that canonical instrument.
        """
        canonical = str(canonical or config.MT5_ROUTE_SYMBOL).upper()
        expected = route_broker_symbol(canonical)

        try:
            resolved = mt5_backend._broker_symbol(canonical)

        except Exception as error:
            raise LedgerError(
                "SYMBOL_UNRESOLVED",
                f"The broker symbol could not be resolved: {error}",
            )

        if str(resolved) != expected:
            raise LedgerError(
                "SYMBOL_UNRESOLVED",
                f"The resolver maps {canonical} to "
                f"{resolved}, but this route trades it as {expected}.",
            )

        try:
            info = mt5.symbol_info(expected)

        except Exception:
            info = None

        if info is None:
            raise LedgerError(
                "SYMBOL_UNAVAILABLE",
                f"The terminal does not offer {expected}.",
            )

        select = getattr(mt5, "symbol_select", None)

        if callable(select):
            try:
                select(expected, True)

            except Exception:
                pass

        if not bool(_get(info, "visible", True)):
            raise LedgerError(
                "SYMBOL_NOT_VISIBLE",
                f"{expected} is not visible in Market Watch.",
            )

        return expected, info

    # ---- preflight ---------------------------------------------

    def _check(self, checks, name, passed, detail):
        checks.append({
            "name": name,
            "pass": bool(passed),
            "detail": str(detail),
        })

        return bool(passed)

    def preflight(self):
        """
        Read-only start check. It does not arm anything.

        Every check is reported, including the ones after a failure, so
        the operator sees the whole picture rather than the first
        refusal. No password is read, stored, logged or returned.
        """
        checks = []

        self._check(
            checks, "Demo only flag",
            bool(getattr(config, "DEMO_ONLY", False)),
            f"DEMO_ONLY={getattr(config, 'DEMO_ONLY', None)}",
        )

        self._check(
            checks, "Live account disabled",
            not bool(getattr(config, "ALLOW_LIVE_ACCOUNT", True)),
            "ALLOW_LIVE_ACCOUNT is False."
            if not getattr(config, "ALLOW_LIVE_ACCOUNT", True)
            else "ALLOW_LIVE_ACCOUNT is True.",
        )

        self._check(
            checks, "Contest account disabled",
            not bool(getattr(config, "ALLOW_CONTEST_ACCOUNT", True)),
            "ALLOW_CONTEST_ACCOUNT is False."
            if not getattr(config, "ALLOW_CONTEST_ACCOUNT", True)
            else "ALLOW_CONTEST_ACCOUNT is True.",
        )

        self._check(
            checks, "Live trading gate",
            not bool(getattr(config, "LIVE_TRADING", False)),
            "LIVE_TRADING=False: the demo route is paper mode; no "
            "real-account order path exists."
            if not getattr(config, "LIVE_TRADING", False)
            else "LIVE_TRADING=True: real-account path enabled by "
                 "config (demo proof still applies).",
        )

        self._check(
            checks, "Master trading switch",
            bool(getattr(config, "TRADING_ENABLED", False)),
            f"TRADING_ENABLED={getattr(config, 'TRADING_ENABLED', None)}",
        )

        # The size is not a strategy output on this route. It is a
        # fixed operator setting, and the two constants that say so
        # must agree. A mismatch is refused rather than resolved.
        fixed = float(getattr(config, "MT5_ROUTE_FIXED_LOTS", 0) or 0)
        cap = float(getattr(config, "MT5_ROUTE_MAX_LOTS", 0) or 0)

        # Approved profile since 2026-12-12: orders SUBMIT at the
        # fixed 0.01 lot, and no request above the 0.03 cap is
        # accepted. Any other pair is refused rather than resolved.
        self._check(
            checks, "Fixed 0.01 lot, cap 0.03",
            fixed == 0.01 and cap == 0.03,
            f"Fixed {fixed}, cap {cap}. Approved profile is fixed "
            "0.01, cap 0.03.",
        )

        # Standard profile only. The explorer relaxes gates and the
        # experiment changes the strategy's attribution; neither may
        # be in force on a broker order. Checked three ways because a
        # profile can be on disk, in the environment, or both.
        explorer_active = False
        experiment_active = False

        try:
            import explorer as _explorer

            explorer_active = bool(
                _explorer.flag_active()
                or _explorer.intent_active()
                or _explorer.active()
            )

        except Exception:
            explorer_active = False

        try:
            import experiment as _experiment

            experiment_active = bool(
                _experiment.flag_active()
                or _experiment.intent_active()
            )

        except Exception:
            experiment_active = False

        self._check(
            checks, "Standard profile only",
            not explorer_active and not experiment_active,
            "Standard profile." if not explorer_active and not experiment_active
            else (
                "The explorer profile is active."
                if explorer_active else
                "The experiment profile is active."
            ) + " Only the Standard profile may arm the broker route.",
        )

        # Another process already armed on a real terminal, or a
        # previous one crashed without disarming. Either way, this
        # process must not become the second sender.
        self._check(
            checks, "No armed route lock", not route_lock_present(),
            "No armed route lock." if not route_lock_present() else (
                "Another route process is armed, or a previous one did "
                f"not disarm. Inspect {lock_path()} before starting."
            ),
        )

        paper_on = False

        try:
            from paper.autopilot import get_autopilot

            paper_on = bool(get_autopilot().is_on())

        except Exception:
            paper_on = False

        self._check(
            checks, "Paper route separate", not paper_on,
            "Paper autopilot is off." if not paper_on else
            "Paper autopilot is ON. Stop it before starting the MT5 "
            "route so the two books cannot mix.",
        )

        # ---- account ------------------------------------------
        mt5 = None
        account = None
        market = None
        facts = None
        stop_risk = None
        algo_on = None

        try:
            mt5 = self._binding()

        except LedgerError as error:
            self._check(checks, "Terminal", False, error.reason)

        if mt5 is not None:
            self._check(checks, "Terminal", True, "Connected.")

            # A fake terminal is the test harness. It never earns the
            # armed-route lock, because there is no real order it can
            # send. Anything else is treated as real.
            self._terminal_is_fake = bool(
                getattr(mt5, "__is_fake__", False)
            )

            try:
                proof = mt5_account.demo_account()

                account = {
                    "login": proof.login,
                    "server": proof.server,
                    "currency": proof.currency,
                    "balance": proof.balance,
                    "equity": proof.equity,
                    "leverage": proof.leverage,
                    "name": proof.name,
                    "trade_allowed": True,
                    "trade_expert": True,
                }

                self._check(
                    checks, "Demo proof", True,
                    f"Broker reports DEMO for {mask_login(proof.login)} "
                    f"on {proof.server}.",
                )

                exact = str(proof.server) == str(config.MT5_ROUTE_SERVER)

                self._check(
                    checks, "Exact server", exact,
                    f"Connected to {proof.server}; this route requires "
                    f"{config.MT5_ROUTE_SERVER}."
                    if not exact else
                    f"Connected to the required server "
                    f"{config.MT5_ROUTE_SERVER}.",
                )

                blocked = {
                    int(login) for login in (
                        getattr(config, "MT5_ROUTE_PHONE_LOGINS", ()) or ()
                    )
                }

                try:
                    this_login = int(proof.login)

                except (TypeError, ValueError):
                    this_login = None

                self._check(
                    checks, "Dedicated demo account",
                    this_login is not None and this_login not in blocked,
                    (
                        f"Login {mask_login(proof.login)} is on the "
                        "phone-account blocklist. The bot must run on a "
                        "DEDICATED demo account; do not arm this one."
                    ) if this_login in blocked else (
                        "This account is not on the phone blocklist."
                        if this_login is not None else
                        "The login could not be read."
                    ),
                )

            except Exception as error:
                self._check(
                    checks, "Demo proof", False,
                    getattr(error, "reason", str(error)),
                )

            try:
                terminal = mt5.terminal_info()

            except Exception:
                terminal = None

            algo_on = bool(_get(terminal, "trade_allowed", False))

            self._check(
                checks, "Algo Trading", algo_on,
                "Algo Trading is enabled in the terminal."
                if algo_on else
                "Algo Trading is OFF. Enable it in Tools > Options > "
                "Expert Advisors before arming.",
            )

            try:
                market = self._read_market()
                account = market["account"]

                # Refresh the symbol spec cache from the terminal
                # (robustness fix 2026-12-17): every contract/tick/
                # volume figure downstream sources from here.
                try:
                    from execution import symbol_specs as _specs_pf

                    _specs_pf.refresh_specs(
                        market["mt5"],
                        {c: route_broker_symbol(c)
                         for c in route_canonicals()})
                except Exception:
                    pass

                self._check(
                    checks, "Account readable", True,
                    f"Balance {account.get('balance')} "
                    f"{account.get('currency')}, free margin "
                    f"{account.get('margin_free')}.",
                )

                self._check(
                    checks, "Trading permissions",
                    bool(account.get("trade_allowed")),
                    f"trade_allowed={account.get('trade_allowed')}",
                )

                self._check(
                    checks, "Expert permissions",
                    bool(account.get("trade_expert")),
                    f"trade_expert={account.get('trade_expert')}",
                )

            except LedgerError as error:
                self._check(checks, "Account readable", False,
                            error.reason)
                self._check(checks, "Trading permissions", False,
                            error.reason)
                self._check(checks, "Expert permissions", False,
                            error.reason)

        # ---- book ---------------------------------------------
        if market is not None:
            positions = market["positions"]
            orders = market["orders"]

            # Bot-only flat start: manual positions/orders (any magic
            # other than this bot's) are visible but ignored. Only a
            # bot-owned position or pending order blocks START, so the
            # operator can arm the route while a phone trade is open;
            # the route then manages it only via the profit rule.
            bot_magic = int(config.MT5_MAGIC)
            bot_positions = [
                p for p in positions
                if int(p.get("magic") or 0) == bot_magic
            ]
            bot_orders = [
                o for o in orders
                if int(o.get("magic") or 0) == bot_magic
            ]

            self._check(
                checks, "Startup flat", not bot_positions,
                "No bot-owned open positions." if not bot_positions else
                f"{len(bot_positions)} bot-owned open position(s). "
                "The route only starts with no bot position open.",
            )

            if positions and not bot_positions:
                checks[-1]["detail"] += (
                    f" {len(positions)} manual/other position(s) "
                    "present; ignored by the route."
                )

            self._check(
                checks, "No pending orders", not bot_orders,
                "No bot-owned pending orders." if not bot_orders else
                f"{len(bot_orders)} bot-owned pending order(s). "
                "The route only starts with none.",
            )

            if orders and not bot_orders:
                checks[-1]["detail"] += (
                    f" {len(orders)} manual/other pending order(s) "
                    "present; ignored by the route."
                )

            # Every routed instrument is verified the same way: the
            # resolver maps the canonical to the exact broker symbol
            # configured for it, and the terminal offers it with
            # usable volume/contract facts. The stop-risk budget
            # below is stated on the PRIMARY instrument (the typical
            # stop distance is measured on it); each instrument's own
            # stop is still capped per order at send time.
            _primary = route_canonicals()[0]
            _resolved = {}

            for _canonical in route_canonicals():
                try:
                    _symbol, _info = self._resolve_symbol(
                        market["mt5"], _canonical)
                    _facts = _symbol_facts(_info, account)

                    self._check(
                        checks, "Broker symbol", True,
                        f"{_canonical} resolves to {_symbol}.",
                    )

                    self._check(
                        checks, "Symbol facts",
                        _facts["symbol"] == route_broker_symbol(_canonical)
                        and _facts["volume_min"] > 0
                        and _facts["contract_size"] > 0,
                        f"{_facts['symbol']}: min/step/max "
                        f"{_facts['volume_min']}/{_facts['volume_step']}/"
                        f"{_facts['volume_max']}, contract "
                        f"{_facts['contract_size']}, leverage "
                        f"{_facts['leverage']}, stops "
                        f"{_facts['stops_level']}, "
                        f"freeze {_facts['freeze_level']}, spread "
                        f"{_facts['spread_points']} pts, digits "
                        f"{_facts['digits']}.",
                    )

                    _minimum = float(_get(_info, "volume_min", 0) or 0)
                    _maximum = float(_get(_info, "volume_max", 0) or 0)
                    _cap = float(config.MT5_ROUTE_MAX_LOTS)

                    self._check(
                        checks, "Volume limits",
                        _minimum <= _cap
                        and (_maximum <= 0 or _maximum >= _minimum),
                        f"Broker min {_minimum}, max {_maximum}; "
                        f"route cap {_cap}.",
                    )

                    _resolved[_canonical] = (_symbol, _info, _facts)

                except LedgerError as error:
                    self._check(
                        checks, "Broker symbol", False, error.reason)
                    self._check(
                        checks, "Symbol facts", False, error.reason)

            if _primary in _resolved:
                symbol, info, facts = _resolved[_primary]
                cap = float(config.MT5_ROUTE_MAX_LOTS)

                balance_now = float(account.get("balance") or 0)
                typical = float(getattr(
                    config, "MT5_ROUTE_TYPICAL_STOP_DISTANCE", 0) or 0)
                contract = float(facts["contract_size"] or 0)
                # The submitted size is the FIXED lot (0.01), not the
                # cap: the cap is only the largest acceptable request.
                # Reporting risk at the cap would overstate every
                # order the route actually sends.
                risk_usd = typical * contract * fixed

                if balance_now > 0 and contract > 0 and risk_usd > 0:
                    pct = 100.0 * risk_usd / balance_now
                    stop_cap = (
                        balance_now
                        * float(config.MT5_ROUTE_MAX_STOP_RISK_PERCENT)
                        / 100.0
                    )
                    daily_limit = (
                        balance_now
                        * float(config.MAX_DAILY_LOSS_PERCENT) / 100.0
                    )
                    stop_risk = {
                        "typical_stop_distance": round(typical, 4),
                        "lots": fixed,
                        "cap_lots": cap,
                        "contract_size": contract,
                        "risk_usd": round(risk_usd, 2),
                        "balance": round(balance_now, 2),
                        "percent_of_balance": round(pct, 1),
                        "daily_loss_limit_usd": round(daily_limit, 2),
                        "max_stop_risk_percent": float(
                            config.MT5_ROUTE_MAX_STOP_RISK_PERCENT),
                        "max_stop_risk_usd": round(stop_cap, 2),
                        "within_max_stop_risk": risk_usd <= stop_cap + 1e-9,
                    }

                    self._check(
                        checks, "Stop-risk budget", True,
                        f"Typical stop {typical:.4f} x {contract:g} x "
                        f"{fixed} = ${risk_usd:.2f} at {fixed} lots = "
                        f"{pct:.1f}% of ${balance_now:.2f}; "
                        f"{float(config.MAX_DAILY_LOSS_PERCENT):g}% daily "
                        f"limit ${daily_limit:.2f}; MAX_STOP_RISK "
                        f"{config.MT5_ROUTE_MAX_STOP_RISK_PERCENT:.0f}% "
                        f"= ${stop_cap:.2f}.",
                    )

                else:
                    self._check(
                        checks, "Stop-risk budget", False,
                        "The balance or contract size is not readable, "
                        "so the dollar loss at a typical stop cannot be "
                        "stated.",
                    )

            else:
                self._check(
                    checks, "Stop-risk budget", False,
                    "The primary symbol could not be verified, so the "
                    "dollar loss at a typical stop cannot be stated.",
                )

        else:
            self._check(checks, "Startup flat", False,
                        "The open book could not be read.")
            self._check(checks, "No pending orders", False,
                        "Pending orders could not be read.")
            self._check(checks, "Broker symbol", False,
                        "The broker symbol could not be verified.")
            self._check(checks, "Symbol facts", False,
                        "The symbol facts could not be read.")
            self._check(checks, "Stop-risk budget", False,
                        "The balance and symbol facts could not be read.")

        # ---- ledger -------------------------------------------
        if market is not None:
            try:
                snapshot = self.ledger.sync(
                    market["account"],
                    market["positions"],
                    market["orders"],
                    market["deals"],
                )

                self._last_snapshot = snapshot

                risk_ok, risk_reason, risk_checks = self.ledger.check(
                    snapshot, armed=True
                )

                self._check(
                    checks, "Risk ledger", not snapshot.get("halted"),
                    snapshot.get("halt_reason") or
                    "Ledger reconciled.",
                )

                self._check(
                    checks, "Risk gates", risk_ok,
                    risk_reason,
                )

                self._check(
                    checks, "Daily loss limit",
                    snapshot.get("loss_limit") is not None,
                    f"Day-start balance {snapshot.get('day_start_balance')}"
                    f", limit {snapshot.get('loss_limit')}.",
                )

                self._check(
                    checks, "Ledger persisted",
                    self.ledger.path.exists(),
                    f"Ledger file {self.ledger.path} exists after sync."
                    if self.ledger.path.exists() else
                    f"Ledger file {self.ledger.path} was not written.",
                )

                risk_readable = all(
                    snapshot.get(key) is not None
                    for key in (
                        "balance", "equity", "loss_limit", "loss_used",
                        "day_start_balance", "open_positions",
                        "pending_orders",
                    )
                )

                self._check(
                    checks, "Risk data readable", risk_readable,
                    "Balance, equity, loss limit, loss used, day-start "
                    "balance, positions and orders are all readable."
                    if risk_readable else
                    "One or more risk figures could not be read.",
                )

                if risk_checks:
                    self._last_risk_checks = risk_checks

            except LedgerError as error:
                self._check(checks, "Risk ledger", False, error.reason)

        # ---- unresolved orders --------------------------------
        halted = intents.halt_reason()

        self._check(
            checks, "Unresolved orders", halted is None,
            halted or "No unresolved order.",
        )

        failed = [c for c in checks if not c["pass"]]

        report = {
            "ok": not failed,
            "ready": not failed,
            "venue": VENUE,
            "paper_venue": PAPER_VENUE,
            "server": (
                account.get("server") if account else None
            ) or config.MT5_ROUTE_SERVER,
            "login": mask_login(account.get("login")) if account else None,
            "name": account.get("name") if account else None,
            "symbol": config.MT5_ROUTE_BROKER_SYMBOL,
            "symbols": [
                route_broker_symbol(c) for c in route_canonicals()
            ],
            "symbol_facts": facts,
            "stop_risk": stop_risk,
            "algo_trading": algo_on,
            "canonical": config.MT5_ROUTE_SYMBOL,
            "canonicals": list(route_canonicals()),
            "max_lots": config.MT5_ROUTE_MAX_LOTS,
            "fixed_lots": getattr(config, "MT5_ROUTE_FIXED_LOTS",
                                  config.MT5_ROUTE_MAX_LOTS),
            "max_positions": config.MT5_ROUTE_MAX_POSITIONS,
            "used_setups": (
                self._last_snapshot.get("used_setups")
                if self._last_snapshot else 0
            ),
            "first_order": (
                self._last_snapshot.get("first_order")
                if self._last_snapshot else None
            ),
            "first_order_confirmed": bool(
                self._last_snapshot.get("first_order_confirmed")
                if self._last_snapshot else False
            ),
            "kill_switch": (
                'POST /api/control/mt5-route {"action": "stop"} — '
                "one step; it stops new entries and leaves open "
                "positions under the broker's stop and target."
            ),
            "checks": checks,
            "reason": (
                failed[0]["detail"] if failed
                else "Every Exness DEMO preflight check passed."
            ),
            "note": (
                "No order is sent by preflight. START arms the route "
                "in this process only; a restart comes back unarmed."
            ),
        }

        return report

    # ---- start and stop ----------------------------------------

    def start(self):
        """
        The deliberate operator action.

        Preflight first. Only a complete pass arms the route.
        """
        with self._lock:
            if self._armed:
                return {
                    "ok": True,
                    "reason": "The Exness DEMO route is already started.",
                    **self.status(),
                }

            report = self.preflight()

            if not report.get("ok"):
                return {
                    **report,
                    "ok": False,
                    "reason": (
                        "PREFLIGHT REFUSED: "
                        + str(report.get("reason") or "a check failed.")
                    ),
                }

            # The send-site gate reads this flag on every order. It is
            # set only here, after the checks above, and only in this
            # process.
            config.MT5_ENABLED = True

            self._armed = True
            self._started_at = time.time()
            self._last_error = None

            # The cross-process lock. Only a real terminal earns one:
            # a fake is the test harness and cannot send an order.
            if not self._terminal_is_fake:
                try:
                    write_route_lock(
                        report.get("server"), report.get("login")
                    )
                    self._lock_written = True

                except Exception as error:
                    # Could not prove that this process is the only
                    # armed one. Undo the arming rather than run
                    # without the proof.
                    self._armed = False
                    config.MT5_ENABLED = False
                    self._started_at = None
                    self._last_error = (
                        f"Could not write the armed-route lock: {error}"
                    )

                    return {
                        "ok": False,
                        "reason": (
                            "The route was not armed: the armed-route "
                            f"lock could not be written ({error})."
                        ),
                        **self.status(),
                    }

            audit.record(
                "route_started",
                extra={
                    "venue": VENUE,
                    "server": report.get("server"),
                    "login": report.get("login"),
                    "symbol": config.MT5_ROUTE_BROKER_SYMBOL,
                    "max_lots": config.MT5_ROUTE_MAX_LOTS,
                    "fixed_lots": getattr(
                        config, "MT5_ROUTE_FIXED_LOTS",
                        config.MT5_ROUTE_MAX_LOTS,
                    ),
                },
            )

            return {
                "ok": True,
                "reason": (
                    "Exness DEMO route started. The next qualifying "
                    "XAUUSD signal may open a position of exactly "
                    f"{getattr(config, 'MT5_ROUTE_FIXED_LOTS', config.MT5_ROUTE_MAX_LOTS)} "
                    "lots. The first confirmed ticket is held for your "
                    "confirmation before any second entry. No position "
                    "was opened by START."
                ),
                **self.status(),
            }

    def stop(self):
        """
        Prevent new entries. Positions stay open under the broker's
        own stop and target.

        This is the one-step kill switch. It also releases the
        armed-route lock this process wrote, so a test run or a
        restart is no longer blocked by it.
        """
        with self._lock:
            was_armed = self._armed

            self._armed = False
            config.MT5_ENABLED = False

            lock_cleared = False

            if self._lock_written:
                lock_cleared = clear_route_lock()
                self._lock_written = False

            audit.record(
                "route_stopped",
                extra={
                    "venue": VENUE,
                    "was_armed": was_armed,
                    "lock_cleared": lock_cleared,
                },
            )

            return {
                "ok": True,
                "reason": (
                    "Exness DEMO route stopped. New entries are "
                    "disabled. Open positions were not touched: the "
                    "broker still holds their stop and target. "
                    "This was the one-step disarm."
                ),
                **self.status(),
            }

    def is_armed(self):
        return bool(self._armed)

    # ---- reconciliation and gates ------------------------------

    def _failed(self, error, account=None):
        snapshot = self.ledger.error_snapshot(error, account=account)

        self.ledger.halt(error.reason, error.code)
        self._last_snapshot = snapshot
        self._last_error = error.reason

        return snapshot

    def reconcile(self):
        """
        Read the broker, update the ledger, and register cooldowns for
        bot-owned closes.

        Never sends or closes anything.
        """
        with self._lock:
            try:
                market = self._read_market()

            except LedgerError as error:
                return self._failed(error)

            account = market["account"]

            # The demo-mode rule is a precondition of every entry,
            # not only of START. With LIVE_TRADING off, a terminal
            # switched to a real/contest account mid-session halts
            # the route here; the send site re-proves demo mode again
            # immediately before any order_send.
            if not getattr(config, "LIVE_TRADING", False):
                _demo_mode = getattr(
                    market["mt5"], "ACCOUNT_TRADE_MODE_DEMO", 0)
                _trade_mode = account.get("trade_mode")

                if _trade_mode is not None and int(_trade_mode) != int(_demo_mode):
                    error = LedgerError(
                        "WRONG_ACCOUNT_MODE",
                        f"Terminal account trade_mode is {_trade_mode}, "
                        f"not DEMO ({_demo_mode}). With "
                        "LIVE_TRADING=False the route refuses to run "
                        "against a non-demo account.",
                    )

                    return self._failed(error, account)

            # The exact-server rule is a precondition of every entry,
            # not only of START. A terminal switched to another demo
            # server mid-session must stop the route.
            if str(account.get("server")) != str(config.MT5_ROUTE_SERVER):
                error = LedgerError(
                    "WRONG_SERVER",
                    f"Terminal reports {account.get('server')}, but the "
                    f"route requires {config.MT5_ROUTE_SERVER}.",
                )

                return self._failed(error, account)

            snapshot = self.ledger.sync(
                account,
                market["positions"],
                market["orders"],
                market["deals"],
            )

            self._last_snapshot = snapshot
            self._last_error = snapshot.get("halt_reason")

            self._register_closed_cooldowns(market["mt5"], snapshot)
            self._notify_reliability_closures(snapshot)

            return snapshot

    # MT5 DEAL_REASON codes -> plain English for close alerts.
    _DEAL_REASON_TEXT = {
        0: "client/manual close", 1: "mobile close",
        2: "web close", 3: "expert close (MiG)",
        4: "broker stop loss", 5: "broker take profit",
        6: "broker stop-out", 7: "rollover close",
        8: "variation margin close", 9: "split close",
    }

    def _notify_reliability_closures(self, snapshot):
        """
        Reliability layer (observe-only): alert + live-trade record
        for every newly detected bot closure, with NET P/L and the
        plain-English close reason from the broker deal. R is
        computed from the ledger opening (entry/stop) when known.
        Never raises.
        """
        closures = snapshot.get("closures") or []

        if not closures:
            return

        try:
            from core.monitors import CONTRACT_SIZES
            from core.reliability import get_reliability

            service = get_reliability()
            opened_index = {
                str(item.get("position_id") or item.get("ticket")): item
                for item in self.ledger.state.get("opened") or []
            }

            for closure in closures:
                opened = opened_index.get(
                    str(closure.get("position_id"))) or {}
                canonical = (
                    canonical_for_broker_symbol(closure.get("symbol"))
                    or closure.get("symbol") or "?")
                contract = float(
                    CONTRACT_SIZES.get(str(canonical).upper(), 0) or 0)
                r_value = None
                entry = opened.get("entry")
                stop = opened.get("stop_loss")

                if entry and stop and contract > 0:
                    risk_usd = (
                        abs(float(entry) - float(stop)) * contract
                        * float(closure.get("volume") or 0))
                    if risk_usd > 0:
                        r_value = (
                            float(closure.get("net") or 0) / risk_usd)

                reason_code = closure.get("reason_code")
                try:
                    reason_code = int(reason_code)
                except (TypeError, ValueError):
                    reason_code = None
                reason_text = self._DEAL_REASON_TEXT.get(
                    reason_code,
                    "closed per broker deal history")
                comment = str(closure.get("comment") or "").strip()
                if comment:
                    reason_text = "%s (%s)" % (reason_text, comment)

                service.on_closed(
                    canonical,
                    opened.get("direction") or "",
                    closure.get("volume"),
                    closure.get("net"),
                    reason_text,
                    ticket=closure.get("position_id"),
                    r=r_value,
                    # Adopted openings (manual-path fills adopted
                    # from deal history carry no recorded version):
                    # never default them to the frozen tag - that
                    # would pollute forward-test evidence with
                    # plumbing/manual trades (proven live 2026-12-14).
                    version=(opened.get("strategy_version")
                             or "untagged_bot"),
                    at=closure.get("time"),
                    exit_price=closure.get("price"),
                )

        except Exception:
            pass

    def _register_closed_cooldowns(self, mt5, snapshot):
        """
        Start the existing cooldown for a bot-owned close.

        The paper close path does this in `core.signals`; the MT5 route
        never runs that path, so it has to do the same thing when the
        broker's deal history shows a close. A failure here is not
        fatal: the cooldown is a strategy rule, not a money control, and
        the pre-trade decision still runs its own gates.
        """
        closures = snapshot.get("closures") or []

        if not closures:
            return

        try:
            from core import session as session_filters

        except Exception:
            return

        for closure in closures:
            # A close is registered under its own instrument's
            # canonical name, recovered from the closure's broker
            # symbol. Registering the primary instrument for a BTC
            # close (or the broker symbol itself, XAUUSDz) would stamp
            # a cooldown the strategy never checks, because the
            # strategy keys every cooldown on the canonical name.
            canonical = (
                canonical_for_broker_symbol(closure.get("symbol"))
                or closure.get("canonical")
                or config.MT5_ROUTE_SYMBOL
            )

            try:
                session_filters.register_close(canonical)

            except Exception:
                pass

    def _stale(self, snapshot, now=None):
        if not snapshot:
            return "No broker read has succeeded."

        at = snapshot.get("reconciled_at")

        if not at:
            return "No reconciliation time was recorded."

        age = (time.time() if now is None else now) - float(at)

        if age > float(config.MT5_ROUTE_DATA_MAX_AGE_SECONDS):
            return (
                f"The last broker read is {age:.0f}s old. The route "
                "refuses entries on stale data."
            )

        return None

    def may_open(self, check_in_flight=True):
        """
        (allowed, reason, checks) for a new entry, right now.

        Always re-reads the broker. A check made earlier in the pass is
        a statement about an earlier moment, and every figure here is
        time-varying.

        `check_in_flight` exists for one caller: `open()` sets the
        in-flight flag before it evaluates its own gates, so the order
        that owns the flag must not refuse itself. The scanner's
        pre-check uses the default and is still stopped by a different
        order in flight.
        """
        with self._lock:
            if not self._armed:
                return False, "The Exness DEMO route is not started.", []

            if not bool(getattr(config, "MT5_ENABLED", False)):
                return False, (
                    "MT5_ENABLED is False, so the send-site gate would "
                    "refuse any order. The route is not armed."
                ), []

            if check_in_flight and self._in_flight:
                return False, (
                    "A route order is already in flight. Refusing a "
                    "second entry until it resolves."
                ), []

            snapshot = self.reconcile()

            if snapshot.get("error"):
                return False, snapshot["error"]["reason"], []

            stale = self._stale(snapshot)

            if stale:
                self.ledger.halt(stale, "STALE_DATA")

                return False, stale, []

            allowed, reason, checks = self.ledger.check(
                snapshot, armed=self._armed
            )

            if not allowed:
                return False, reason, checks

            # "No room for another" is a refusal for this pass, not a
            # halt. One open position is the route working exactly as
            # designed; standing itself down for holding it would mean
            # the route needed a manual reset after every trade.
            open_count = int(snapshot.get("open_positions") or 0)
            max_positions = int(config.MT5_ROUTE_MAX_POSITIONS)

            if open_count >= max_positions:
                return False, (
                    f"The route already holds {open_count} of at most "
                    f"{max_positions} bot position(s). No new entry "
                    "until it closes."
                ), checks

            # Positions and orders without this bot's magic belong to
            # the operator (e.g. placed from a phone). The route reads
            # them for visibility but never counts them toward its cap,
            # never blocks on them, and never closes them.
            bot_pending = int(snapshot.get("bot_pending_orders") or 0)

            if bot_pending > 0:
                return False, (
                    f"The route holds {bot_pending} bot-owned pending "
                    "order(s). Refusing a new entry until they resolve."
                ), checks

            return True, "All MT5 route gates passed.", checks

    # ---- entry -------------------------------------------------

    def _cap_lots(self, info, requested):
        """
        The one fixed size, or a refusal.

        The route does not resize a larger request down to the cap:
        that would hide that the strategy asked for more risk than the
        operator approved. A request above the cap (0.03) is refused
        outright. A valid request is always submitted at the fixed
        0.01 lot: the cap bounds what may be ASKED, the fixed lot is
        what is SENT.
        """
        cap = float(getattr(config, "MT5_ROUTE_MAX_LOTS", 0.03))
        fixed = float(getattr(config, "MT5_ROUTE_FIXED_LOTS", cap))

        if fixed > cap:
            raise LedgerError(
                "LOT_CONFIG_MISMATCH",
                f"MT5_ROUTE_FIXED_LOTS is {fixed}, but "
                f"MT5_ROUTE_MAX_LOTS is {cap}. Refusing a size whose "
                "fixed value exceeds its ceiling.",
            )

        if fixed != 0.01 or cap != 0.03:
            raise LedgerError(
                "LOT_CONFIG_NOT_APPROVED",
                f"The route's approved sizes are fixed 0.01 and cap "
                f"0.03, but config says fixed {fixed} and cap {cap}. "
                "Refusing.",
            )

        try:
            requested = float(requested)

        except (TypeError, ValueError):
            raise LedgerError(
                "BAD_LOTS",
                f"The requested size is not a number ({requested!r}).",
            )

        if requested <= 0:
            raise LedgerError(
                "BAD_LOTS",
                f"The requested size is {requested}; it must be greater "
                "than zero.",
            )

        if requested > cap + 1e-9:
            raise LedgerError(
                "LOTS_OVER_ROUTE_CAP",
                f"The requested size {requested} is above the approved "
                f"{cap}. The route refuses rather than silently resizing "
                "a larger risk request.",
            )

        lots = fixed

        step = float(_get(info, "volume_step", 0.01) or 0.01)
        minimum = float(_get(info, "volume_min", 0.01) or 0.01)
        maximum = float(_get(info, "volume_max", 0) or 0)

        if step > 0:
            lots = math.floor((lots + 1e-9) / step) * step

        lots = round(lots, 8)

        if lots < minimum:
            raise LedgerError(
                "LOTS_BELOW_MINIMUM",
                f"The fixed size {lots} is below the broker minimum "
                f"{minimum}.",
            )

        if maximum > 0 and lots > maximum:
            raise LedgerError(
                "LOTS_ABOVE_MAXIMUM",
                f"The fixed size {lots} is above the broker maximum "
                f"{maximum}.",
            )

        if lots > cap + 1e-9 or lots != fixed:
            raise LedgerError(
                "LOTS_OVER_ROUTE_CAP",
                f"The fixed size {lots} is not the approved {fixed}.",
            )

        return lots

    def _refusal(self, reason, code="ROUTE_REFUSED", signal=None,
                 checks=None, decision="BLOCKED_BY_ROUTE"):
        # Reliability layer (observe-only): every route refusal is
        # Telegram-alerted with its plain-English reason and counted
        # by the reluctance meter under its gate code. Best-effort:
        # alerting must never change the refusal itself.
        try:
            from core.reliability import get_reliability

            get_reliability().on_rejection(
                (signal or {}).get("canonical")
                or (signal or {}).get("symbol") or "route order",
                reason, gate=code)
        except Exception:
            pass

        return {
            "ok": False,
            "opened": False,
            "decision": decision,
            "venue": VENUE,
            "reason": reason,
            "blocked_by": code,
            "signal": signal,
            "checks": checks or [],
            # No ticket on a refusal. A ticket is only ever set from a
            # fill the broker confirmed.
            "ticket": None,
        }

    def open(self, signal, analysis=None, signal_id=None):
        """
        Take an already-decided signal to the broker.

        Called only from `core.signals.open_position` after the plan,
        the risk gates and the AI veto have all passed. It does not
        recompute the strategy and cannot force an entry.
        """
        with self._lock:
            if self._in_flight:
                return self._refusal(
                    "A route order is already in flight.", "IN_FLIGHT",
                    signal,
                )

            self._in_flight = True

            try:
                return self._open_locked(signal, analysis, signal_id)

            finally:
                self._in_flight = False

    def _open_locked(self, signal, analysis, signal_id):
        # `check_in_flight=False`: open() already set the flag for this
        # very order, and an order must not refuse itself.
        allowed, reason, checks = self.may_open(check_in_flight=False)

        if not allowed:
            return self._refusal(reason, "ROUTE_GATE", signal, checks)

        plan = (signal or {}).get("plan") or {}
        direction = str(
            (signal or {}).get("direction") or plan.get("direction") or ""
        ).upper()

        if direction not in ("BUY", "SELL"):
            return self._refusal(
                f"Direction must be BUY or SELL, not {direction!r}.",
                "BAD_DIRECTION", signal, checks,
            )

        # The instrument is the signal's own canonical, validated
        # against the route's configured set. A signal for anything
        # else is refused here rather than silently traded as the
        # primary instrument.
        canonical = str(
            (signal or {}).get("canonical") or config.MT5_ROUTE_SYMBOL
        ).upper()

        if canonical not in route_canonicals():
            return self._refusal(
                f"The route trades only "
                f"{', '.join(route_canonicals())}; a {canonical} "
                "signal is refused.",
                "ROUTE_SYMBOL_MISMATCH", signal, checks,
            )

        stop_loss = (signal or {}).get("stop_loss")
        take_profit = (signal or {}).get("take_profit")

        if stop_loss in (None, "", 0, 0.0):
            return self._refusal(
                "A stop loss is required. No route order is sent without "
                "one.", "NO_STOP", signal, checks,
            )

        if take_profit in (None, "", 0, 0.0):
            return self._refusal(
                "A take profit is required. The broker holds the whole "
                "exit.", "NO_TAKE_PROFIT", signal, checks,
            )

        try:
            stop_loss = float(stop_loss)
            take_profit = float(take_profit)
            requested = float((signal or {}).get("lots") or 0.0)

        except (TypeError, ValueError):
            return self._refusal(
                "The plan's size, stop or target is not a number.",
                "BAD_PLAN", signal, checks,
            )

        # One position per setup, enforced at the route and persisted
        # in the ledger. The decision layer also has a duplicate-setup
        # gate, but that gate is a strategy rule with a time window;
        # this one is a money rule that survives a restart and a
        # closed position.
        setup_id = (signal or {}).get("setup_id")

        if setup_id in (None, ""):
            return self._refusal(
                "A setup identity is required. The route will not open "
                "a position it cannot prove is a new setup.",
                "MISSING_SETUP_ID", signal, checks,
            )

        setup_id = str(setup_id).strip()

        if self.ledger.setup_used(setup_id):
            return self._refusal(
                f"Setup {setup_id} has already produced a confirmed "
                "fill. The route allows one position per setup.",
                "SETUP_ALREADY_TRADED", signal, checks,
            )

        try:
            mt5 = self._binding()
            symbol, info = self._resolve_symbol(mt5, canonical)

        except LedgerError as error:
            self.ledger.halt(error.reason, error.code)

            return self._refusal(error.reason, error.code, signal, checks)

        try:
            lots = self._cap_lots(info, requested)

        except LedgerError as error:
            return self._refusal(error.reason, error.code, signal, checks)

        # MAX_STOP_RISK (SAFETY): the broker-held stop is the real loss
        # if the setup fails, so it is capped against the CURRENT
        # balance before any request is built. Every missing input is a
        # refusal, never a default: an unsizeable stop must not pass.
        try:
            account_now = mt5.account_info()

        except Exception:
            account_now = None

        balance_now = float(_get(account_now, "balance", 0) or 0)
        contract = float(_get(info, "trade_contract_size", 0) or 0)
        reference = float(
            _get(info, "ask" if direction == "BUY" else "bid", 0) or 0
        )

        if balance_now <= 0 or contract <= 0 or reference <= 0:
            return self._refusal(
                "MAX_STOP_RISK cannot be sized: the account balance, "
                "contract size or current quote could not be read. "
                "Refusing rather than guessing.",
                "MAX_STOP_RISK", signal, checks,
            )

        stop_risk_usd = abs(reference - stop_loss) * contract * lots
        stop_cap_usd = (
            balance_now
            * float(config.MT5_ROUTE_MAX_STOP_RISK_PERCENT) / 100.0
        )

        if stop_risk_usd > stop_cap_usd + 1e-9:
            return self._refusal(
                f"MAX_STOP_RISK: the stop would lose ${stop_risk_usd:.2f} "
                f"at {lots:.2f} lots, above the ${stop_cap_usd:.2f} cap "
                f"({config.MT5_ROUTE_MAX_STOP_RISK_PERCENT:.0f}% of "
                f"${balance_now:.2f}). Refusing the order.",
                "MAX_STOP_RISK", signal, checks,
            )

        # Risk guard phase 1: per-order risk card + HARD per-trade
        # max loss on the $2,000 VIRTUAL basis (1.5% = $30.00).
        # The card is audit-logged with every order; a bind refuses
        # the order with the exact dollars/percent and is counted.
        _risk_card = None
        try:
            from execution import risk_guard as _rg
            from execution.practice_shared import shared_caps as _sc

            _shared_counts = {}
            try:
                _broker_now = self._read_positions(self._binding())
                _opened_now = []
                try:
                    _opened_now = self.ledger.state.get("opened") or []
                except Exception:
                    _opened_now = []
                _ok_sc, _why_sc, _shared_counts = _sc(
                    _opened_now, _broker_now, realised_today=0.0)
            except Exception:
                _shared_counts = {}

            # COUNTER-REGIME flag (display only, entry-quality lab):
            # direction opposing D1-vs-SMA200 regime at entry.
            _reg200 = (analysis or {}).get("regime200") or {}
            _above200 = _reg200.get("above")
            _counter_regime = None
            _regime_line = None
            if _above200 is not None:
                _counter_regime = bool(
                    (direction == "BUY" and _above200 is False)
                    or (direction == "SELL" and _above200 is True))
                _regime_line = (
                    "D1 close %s vs SMA200 %s — %s (bear regime)"
                    % (_reg200.get("close"), _reg200.get("sma200"),
                       "above" if _above200 else "below")
                    if _above200 is False else
                    "D1 close %s vs SMA200 %s — above (bull regime)"
                    % (_reg200.get("close"), _reg200.get("sma200")))
            _risk_card = _rg.build_risk_card(
                canonical, direction, lots, reference, stop_loss,
                take_profit, contract=contract,
                shared_counts=_shared_counts,
                counter_regime=_counter_regime,
                regime_line=_regime_line)
            _rg.record_card(_risk_card)
            self._last_risk_card = _risk_card

            if not _risk_card.get("allowed"):
                _binds = _rg.record_refusal(_risk_card)
                try:
                    audit.record(
                        "risk_guard_refused",
                        extra={
                            "canonical": canonical,
                            "direction": direction,
                            "lots": lots,
                            "risk_card": _risk_card,
                            "binds_total": _binds,
                            "reason": _risk_card.get("refusal_reason"),
                        })
                except Exception:
                    pass
                return self._refusal(
                    _risk_card.get("refusal_reason")
                    or "RISK GUARD: per-trade max loss exceeded.",
                    "MAX_STOP_RISK_VIRTUAL", signal, checks,
                )

            try:
                audit.record(
                    "risk_card",
                    extra={
                        "canonical": canonical,
                        "direction": direction,
                        "lots": lots,
                        "risk_card": _risk_card,
                    })
            except Exception:
                pass
        except Exception:
            # The card is visibility; the cap check above already
            # ran inside the try. An internal card error must never
            # wedge entries silently - MAX_STOP_RISK (real-balance)
            # and the shared lane caps still bound this order.
            _risk_card = None

        # Tiered drawdown guard (reliability layer; thresholds
        # preregistered in docs/GATES.md). Consulted here, immediately
        # before sending, and ONLY here: it can pause or halve NEW
        # entries (at the 0.01 minimum lot, halving = deterministic
        # alternation) and has no capability to touch open
        # positions, their broker stops, or the exit manager.
        # Fail-open on internal error: a reliability bug must never
        # wedge entries silently; the self-test watches the guard.
        try:
            from execution.drawdown_guard import get_guard

            _pf, _closed_n = None, 0
            try:
                from core.reliability import get_reliability

                _pf, _closed_n = get_reliability().live_pf()
            except Exception:
                pass

            _guard = get_guard()
            _guard.evaluate(
                balance_now, live_pf=_pf,
                live_closed_trades=_closed_n)
            _gate = _guard.entry_gate()

            if not _gate.get("allowed"):
                return self._refusal(
                    _gate.get("reason")
                    or "Drawdown guard paused new entries.",
                    "DRAWDOWN_RED"
                    if _gate.get("tier") == "red"
                    else "DRAWDOWN_ORANGE",
                    signal, checks,
                )

        except Exception:
            pass

        # A duplicate protection that does not depend on the broker:
        # the same decision cannot be sent twice in a short window even
        # if a caller invokes this twice in one pass. The one-position
        # cap would catch the second after a confirmed fill; this
        # catches it before.
        identity = setup_id
        key = f"{canonical}|{direction}|{lots:.2f}|{identity}"

        now = time.time()
        recent = self._recent.get(key)

        if recent is not None and now - recent < 120:
            return self._refusal(
                "An identical route order was attempted in the last two "
                "minutes. Refusing a duplicate.", "DUPLICATE", signal,
                checks,
            )

        self._recent[key] = now

        request = OrderRequest(
            canonical=canonical,
            direction=direction,
            lots=lots,
            stop_loss=stop_loss,
            take_profit=take_profit,
            comment=config.MT5_COMMENT,
            magic=config.MT5_MAGIC,
            idempotency_key=key,
        )

        result = self.backend.place(request)

        # The backend's ambiguous path halts intents. The route must
        # inherit that halt in its own ledger, or the next start would
        # look clean while an order may still be live. An ambiguous
        # result is marked UNKNOWN, never "refused but maybe filled".
        unresolved = intents.halt_reason()

        if unresolved:
            self.ledger.halt(unresolved, "UNRESOLVED_ORDER")

        if not result.ok:
            return self._refusal(
                result.reason or "The broker refused the order.",
                "AMBIGUOUS" if unresolved else (
                    f"BROKER_{result.retcode}"
                    if result.retcode is not None else "BROKER_REFUSED"
                ),
                signal,
                checks,
                decision="UNKNOWN" if unresolved else "BLOCKED_BY_ROUTE",
            )

        ticket = result.ticket

        if ticket is None:
            reason = (
                "The broker reported a fill without a ticket. The route "
                "cannot tell which position is its own, so it halts."
            )

            self.ledger.halt(reason, "FILL_WITHOUT_TICKET")
            self._last_error = reason

            return self._refusal(
                reason, "FILL_WITHOUT_TICKET", signal, checks,
                decision="UNKNOWN",
            )

        # The terms the broker actually holds, not only what we asked
        # for. `_confirm_fill` returns the position it saw; the backend
        # attaches that to the result so the first-order report can
        # quote broker values rather than the request.
        raw = getattr(result, "raw", None) or {}
        report = raw.get("report") or {}
        position = raw.get("position") or {}

        broker_sl = position.get("sl")
        broker_tp = position.get("tp")
        broker_volume = position.get("volume")
        actual_lots = float(
            broker_volume if broker_volume not in (None, "")
            else (result.lots or lots)
        )

        spread_points = report.get("spread_points")
        spread_pips = report.get("spread_pips")

        if spread_points is None:
            try:
                raw_spread = _get(info, "spread", None)

                if raw_spread is not None and int(raw_spread) > 0:
                    point = float(_get(info, "point", 0.001) or 0.001)
                    pip = float(
                        (config.INSTRUMENTS.get(canonical) or {})
                        .get("pip", 0.10) or 0.10
                    )
                    spread_points = int(raw_spread)
                    spread_pips = round(spread_points * point / pip, 2)

            except Exception:
                spread_points = None
                spread_pips = None

        try:
            self.ledger.record_fill(
                ticket=ticket,
                position_id=ticket,
                symbol=result.broker_symbol or symbol,
                lots=actual_lots,
                direction=direction,
                entry=result.entry,
                stop_loss=result.stop_loss,
                take_profit=result.take_profit,
                signal_id=signal_id,
                setup_id=setup_id,
                strategy_version=(
                    (signal or {}).get("strategy_version")
                    or getattr(config, "STRATEGY_VERSION_TAG", None)),
                retcode=result.retcode,
                retcode_comment=result.retcode_comment,
                spread_points=spread_points,
                spread_pips=spread_pips,
                broker_stop_loss=broker_sl,
                broker_take_profit=broker_tp,
            )

        except LedgerError as error:
            # The fill is real and must be reported, but the route can
            # no longer track it safely. Halt and say so.
            self.ledger.halt(error.reason, error.code)
            self._last_error = error.reason

        self._opened += 1

        # A fill larger than the approved size is a broker/book
        # anomaly, not a reason to send another. It is recorded and
        # then halts new entries so the operator can reconcile it.
        _approved_cap = float(
            getattr(config, "MT5_ROUTE_MAX_LOTS", 0.03)
        )
        over_cap = actual_lots > _approved_cap + 1e-9

        if over_cap:
            reason = (
                f"The broker filled {actual_lots} lots on ticket "
                f"{int(ticket)}, above the approved cap "
                f"{_approved_cap:g}. The route "
                "halts new entries until this is reviewed."
            )

            self.ledger.halt(reason, "FILL_OVER_LOT_CAP")
            self._last_error = reason

        first_order = self.ledger.state.get("first_order")
        first_hold = self.ledger.first_order_pending()

        audit.record(
            "route_filled",
            request=request,
            result=result,
            extra={
                "venue": VENUE,
                "signal_id": signal_id,
                "setup_id": setup_id,
                "ticket": int(ticket),
                "spread_points": spread_points,
                "spread_pips": spread_pips,
                "strategy_version": (
                    (signal or {}).get("strategy_version")
                    or getattr(config, "STRATEGY_VERSION_TAG", None)),
                "first_order_hold": first_hold,
                "risk_card": _risk_card,
            },
        )

        # Reliability layer (observe-only): opened-position alert,
        # reluctance opened counter, and slippage record
        # (decision-layer expected entry vs broker fill).
        try:
            from core.reliability import get_reliability

            _spread_usd = None
            try:
                if spread_points is not None and contract > 0:
                    _point = float(
                        _get(info, "point", 0.001) or 0.001)
                    _spread_usd = (
                        float(spread_points) * _point
                        * contract * actual_lots)
            except Exception:
                _spread_usd = None

            get_reliability().on_opened(
                canonical, direction, actual_lots, result.entry,
                int(ticket),
                stop=(broker_sl
                      if broker_sl not in (None, "", 0, 0.0)
                      else result.stop_loss),
                target=(broker_tp
                        if broker_tp not in (None, "", 0, 0.0)
                        else result.take_profit),
                expected=(signal or {}).get("entry"),
                contract=contract,
                spread_usd=_spread_usd,
                regime_note=(
                    "COUNTER-REGIME: %s" % _regime_line
                    if _counter_regime else None))

            # Trade review entry capture (additive, Lab item 4).
            try:
                from core import trade_review as _trade_review

                _trade_review.capture_entry(
                    "bot", int(ticket), canonical, direction,
                    actual_lots, result.entry,
                    (broker_sl
                     if broker_sl not in (None, "", 0, 0.0)
                     else result.stop_loss),
                    (broker_tp
                     if broker_tp not in (None, "", 0, 0.0)
                     else result.take_profit),
                    {**_trade_review.context_from(signal or {}),
                     "counter_regime": _counter_regime,
                     "regime_line": _regime_line},
                    (signal or {}).get("strategy_version")
                    or getattr(config, "STRATEGY_VERSION_TAG", None))
            except Exception:
                pass
        except Exception:
            pass

        reason = (
            f"Opened {direction} {actual_lots} lots of "
            f"{(signal or {}).get('label') or canonical} "
            f"on {VENUE} at {result.entry}. Broker ticket {int(ticket)}."
        )

        if first_hold and first_order:
            reason += (
                " FIRST ORDER HELD: review ticket "
                f"{first_order.get('ticket')} with broker SL "
                f"{first_order.get('stop_loss')}, TP "
                f"{first_order.get('take_profit')}, lot "
                f"{first_order.get('lots')}, retcode "
                f"{first_order.get('retcode')}, spread "
                f"{first_order.get('spread_points')} points. No second "
                "entry until you confirm."
            )

        if over_cap:
            reason += " " + self._last_error

        return {
            "ok": True,
            "opened": True,
            "decision": "OPENED",
            "venue": VENUE,
            "ticket": int(ticket),
            "broker_symbol": result.broker_symbol or symbol,
            "canonical": canonical,
            "direction": direction,
            "lots": actual_lots,
            "entry": result.entry,
            "stop_loss": (
                broker_sl if broker_sl not in (None, "", 0, 0.0)
                else result.stop_loss
            ),
            "take_profit": (
                broker_tp if broker_tp not in (None, "", 0, 0.0)
                else result.take_profit
            ),
            "retcode": result.retcode,
            "retcode_comment": result.retcode_comment,
            "spread_points": spread_points,
            "spread_pips": spread_pips,
            "setup_id": setup_id,
            "first_order_hold": first_hold,
            "first_order": first_order,
            "risk_card": _risk_card,
            "halted": bool(self.ledger.state.get("halted")),
            "signal": signal,
            "signal_id": signal_id,
            "reason": reason,
            "checks": checks,
        }

    # ---- exit attribution --------------------------------------

    def close_owned(self, ticket, reason="ROUTE EXIT"):
        """
        Close one position, only if it is demonstrably ours.

        The paper exit manager never calls this. It exists for a
        deliberate route-level exit and for the rule that a strategy
        exit may only ever close a bot-owned MT5 position.
        """
        with self._lock:
            try:
                positions = self._read_positions(self._binding())

            except LedgerError as error:
                return {
                    "ok": False,
                    "reason": error.reason,
                    "code": error.code,
                    "ticket": None,
                }

            found = next(
                (p for p in positions
                 if int(p.get("ticket") or 0) == int(ticket)),
                None,
            )

            if found is None:
                return {
                    "ok": False,
                    "reason": f"No open position with ticket {ticket}.",
                    "code": "NOT_OPEN",
                    "ticket": None,
                }

            if int(found.get("magic") or 0) != int(config.MT5_MAGIC):
                return {
                    "ok": False,
                    "reason": (
                        f"Ticket {ticket} does not carry this bot's "
                        "magic. The route will not close a position it "
                        "did not open."
                    ),
                    "code": "NOT_OWNED",
                    "ticket": None,
                }

            result = self.backend.close(int(ticket), reason=reason)

            if result.ok:
                self.reconcile()

            audit.record(
                "route_close_owned",
                extra={
                    "venue": VENUE,
                    "ticket": int(ticket),
                    "reason": reason,
                    "ok": bool(result.ok),
                    "retcode": result.retcode,
                    "note": (
                        "Exact-ticket close only. The route has no "
                        "Close All."
                    ),
                },
            )

            return {
                "ok": bool(result.ok),
                "reason": result.reason,
                "code": result.retcode,
                "ticket": int(ticket) if result.ok else None,
                "venue": VENUE,
            }

    def emergency_stop_sweep(self, positions, atr_by_canonical):
        """
        Risk guard phase 1: every open position on the account -
        any magic, manual included - that has NO broker SL gets
        one at 1.5xATR14(H1) from the current price via the
        backend's modify_stop (profit-direction only, never
        widened/removed, demo-proved, read-back verified).
        Positions already carrying a stop are never touched.
        Every action is audit-logged; the guard alerts itself.
        """
        from execution import risk_guard

        def _modify(ticket, stop, reason):
            return self.backend.modify_stop(
                int(ticket), float(stop), reason=reason)

        actions = risk_guard.sweep_emergency_stops(
            positions, atr_by_canonical, modify_fn=_modify,
            canonical_of=lambda p: canonical_for_broker_symbol(
                p.get("symbol")) or p.get("canonical"))

        for action in actions:
            if action.get("skipped"):
                continue
            try:
                audit.record("risk_guard_emergency_stop",
                             extra=dict(action))
            except Exception:
                pass
        return actions

    def close_any(self, ticket, reason="OPERATOR CLOSE"):
        """
        Close one position by ticket, regardless of who opened it.

        Unlike `close_owned`, this does NOT check the magic number: a
        position opened by the operator from a phone, or by any other
        source, can be closed here. The route never opens such a
        position, but it may close one at the operator's request.

        The broker's own stop loss and take profit remain in place; this
        is an operator-initiated flatten, not a strategy exit.
        """
        with self._lock:
            try:
                positions = self._read_positions(self._binding())

            except LedgerError as error:
                return {
                    "ok": False,
                    "reason": error.reason,
                    "code": error.code,
                    "ticket": None,
                }

            found = next(
                (p for p in positions
                 if int(p.get("ticket") or 0) == int(ticket)),
                None,
            )

            if found is None:
                return {
                    "ok": False,
                    "reason": f"No open position with ticket {ticket}.",
                    "code": "NOT_OPEN",
                    "ticket": None,
                }

            result = self.backend.close(
                int(ticket), reason=reason,
                magic=int(found.get("magic") or 0),
            )

            if result.ok:
                self.reconcile()

            audit.record(
                "route_close_any",
                extra={
                    "venue": VENUE,
                    "ticket": int(ticket),
                    "magic": int(found.get("magic") or 0),
                    "reason": reason,
                    "ok": bool(result.ok),
                    "retcode": result.retcode,
                },
            )

            return {
                "ok": bool(result.ok),
                "reason": result.reason,
                "code": result.retcode,
                "ticket": int(ticket) if result.ok else None,
                "venue": VENUE,
            }

    def confirm_first_order(self, confirm):
        """
        Release the first-order hold, after the operator has seen the
        ticket and its broker-held terms.

        Deliberately separate from START: arming says "you may trade",
        this says "I have reviewed the first fill". A restart cannot
        satisfy it by accident.
        """
        with self._lock:
            ok, reason = self.ledger.confirm_first_order(confirm)

            audit.record(
                "route_first_order_confirmed" if ok
                else "route_first_order_refused",
                extra={"venue": VENUE, "reason": reason},
            )

            return {
                "ok": bool(ok),
                "reason": reason,
                **self.status(),
            }

    # ---- reporting --------------------------------------------

    def record_pass(self, outcome):
        self._passes += 1
        self.last_decisions = dict(
            (outcome or {}).get("decisions") or {}
        )

        return {"passes": self._passes}

    def status(self):
        """
        The route's state for the dashboard.

        When unarmed this deliberately does not read the terminal. A
        status poll must not be the thing that connects to a broker.
        """
        with self._lock:
            snapshot = self._last_snapshot

            if self._armed:
                try:
                    snapshot = self.reconcile()

                except Exception as error:
                    self._last_error = str(error)

            ledger_status = self.ledger.status()

            account = None
            risk = None
            unknown = False

            halt_code = str(ledger_status.get("halt_code") or "")

            unknown = bool(ledger_status.get("halted")) and halt_code in (
                "NO_BINDING",
                "NO_CONNECTION",
                "NO_ACCOUNT",
                "POSITIONS_UNAVAILABLE",
                "ORDERS_UNAVAILABLE",
                "DEALS_UNAVAILABLE",
                "DATA_UNAVAILABLE",
                "UNRESOLVED_ORDER",
                "FILL_WITHOUT_TICKET",
                "FILL_OVER_LOT_CAP",
            )

            if snapshot:
                account = {
                    "login": snapshot.get("login"),
                    "name": snapshot.get("name"),
                    "server": snapshot.get("server"),
                    "currency": snapshot.get("currency"),
                    "balance": snapshot.get("balance"),
                    "equity": snapshot.get("equity"),
                    "day_start_balance": snapshot.get(
                        "day_start_balance"
                    ),
                }

                risk = {
                    "realised": snapshot.get("realised"),
                    "floating": snapshot.get("floating"),
                    "loss_used": snapshot.get("loss_used"),
                    "loss_limit": snapshot.get("loss_limit"),
                    "loss_remaining": snapshot.get("loss_remaining"),
                    "trades_today": snapshot.get("trades_today"),
                    "max_daily_trades": snapshot.get(
                        "max_daily_trades"
                    ),
                    "consecutive_losses": snapshot.get(
                        "consecutive_losses"
                    ),
                    "max_consecutive_losses": snapshot.get(
                        "max_consecutive_losses"
                    ),
                    "open_positions": snapshot.get("open_positions"),
                    "pending_orders": len(
                        snapshot.get("pending_orders") or []
                    ),
                    "unexpected_positions": len(
                        snapshot.get("unexpected_positions") or []
                    ),
                    "bot_positions": snapshot.get("bot_positions") or [],
                    "all_positions": (
                        (snapshot.get("bot_positions") or [])
                        + (snapshot.get("unexpected_positions") or [])
                    ),
                    "halted": snapshot.get("halted"),
                    "halt_reason": snapshot.get("halt_reason"),
                    "close_loss_usd": getattr(
                        config, "MT5_ROUTE_CLOSE_LOSS_USD", None
                    ),
                    "close_profit_usd": getattr(
                        config, "MT5_ROUTE_CLOSE_PROFIT_USD", None
                    ),
                    "reconciled_at": snapshot.get("reconciled_at"),
                }

            first_order = ledger_status.get("first_order")
            first_hold = bool(
                first_order and not ledger_status.get(
                    "first_order_confirmed"
                )
            )

            if unknown:
                state = "UNKNOWN"
                label = f"{VENUE}: UNKNOWN - HALTED"
            elif first_hold:
                state = "FIRST_ORDER_HOLD"
                label = f"{VENUE}: FIRST ORDER HELD"
            elif snapshot and snapshot.get("halted"):
                state = "HALTED"
                label = f"{VENUE}: HALTED"
            elif self._armed:
                state = "ARMED"
                label = f"{VENUE}: ARMED"
            else:
                state = "OFF"
                label = f"{VENUE}: OFF"

            return {
                "enabled": bool(self._armed),
                "armed": bool(self._armed),
                "state": state,
                "unknown": unknown,
                "venue": VENUE,
                "paper_venue": PAPER_VENUE,
                "label": label,
                "separate_from_paper": True,
                "server": config.MT5_ROUTE_SERVER,
                "canonical": config.MT5_ROUTE_SYMBOL,
                "canonicals": list(route_canonicals()),
                "symbol": config.MT5_ROUTE_BROKER_SYMBOL,
                "symbols": [
                    route_broker_symbol(c) for c in route_canonicals()
                ],
                "max_lots": config.MT5_ROUTE_MAX_LOTS,
                "fixed_lots": getattr(
                    config, "MT5_ROUTE_FIXED_LOTS",
                    config.MT5_ROUTE_MAX_LOTS,
                ),
                "max_positions": config.MT5_ROUTE_MAX_POSITIONS,
                "max_daily_trades": config.MT5_ROUTE_MAX_DAILY_TRADES,
                "max_daily_loss_percent": config.MAX_DAILY_LOSS_PERCENT,
                "max_consecutive_losses": config.MAX_CONSECUTIVE_LOSSES,
                "mt5_enabled": bool(config.MT5_ENABLED),
                "account": account,
                "risk": risk,
                "ledger": ledger_status,
                "used_setups": ledger_status.get("used_setups", 0),
                "first_order": first_order,
                "first_order_confirmed": bool(
                    ledger_status.get("first_order_confirmed")
                ),
                "first_order_hold": first_hold,
                "kill_switch": (
                    'POST /api/control/mt5-route {"action": "stop"}, '
                    'or press "Disarm EXNESS DEMO". One step. It stops '
                    "new entries and leaves positions under the broker "
                    "stop and target."
                ),
                "passes": self._passes,
                "opened": self._opened,
                "last_error": self._last_error,
                "started_at": self._started_at,
                "last_decisions": self.last_decisions,
                "note": (
                    "EXNESS DEMO is a separate venue from PAPER "
                    "SIMULATOR. Every order is submitted at exactly "
                    "0.01 lots (requests above the 0.03 cap are "
                    "refused), one position per setup, with "
                    "broker-held SL and TP. The first confirmed "
                    "ticket is held for your confirmation before any "
                    "second entry. START sends no order."
                ),
            }


# ============================================================
# SINGLETON
# ============================================================

_route = None


def get_route():
    global _route

    if _route is None:
        _route = MT5Route(ledger=get_ledger())

    return _route


def reset_route(backend=None, ledger=None):
    """Test helper. Not used by the running engine."""
    global _route

    _route = MT5Route(backend=backend, ledger=ledger)

    return _route
