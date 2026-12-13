"""
Persistent risk ledger for the guarded Exness DEMO route
=========================================================

Why a second ledger
-------------------
The paper account and the broker demo account are different books with
different balances. The existing `risk.governor` is the paper account's
risk memory: its day-start balance comes from `paper.broker`, and its
trade and loss counts are updated by the paper close path. Reusing it
for MT5 would mix two accounts into one set of figures and make both
wrong.

This ledger is the MT5 route's own memory. It persists:

    the demo day-start balance, captured once per day
    every bot-owned fill this route has confirmed
    every bot-owned closing deal read from the broker
    the daily realised and floating loss
    the daily trade count
    the consecutive-loss streak
    every setup identity that has produced a confirmed fill
    the first confirmed fill, held until the operator confirms it
    a halt state with the reason it was set

It is only ever fed data tagged with `config.MT5_MAGIC`, so a position
opened by hand in the terminal can never be counted as the route's
profit or loss.

Failing closed
--------------
A risk ledger that cannot read its inputs is not permission to trade.
Every read is explicit about failure:

    account_info() is None          NO_ACCOUNT
    positions_get() returns None    POSITIONS_UNAVAILABLE
    orders_get() returns None       ORDERS_UNAVAILABLE
    history_deals_get() returns None DEALS_UNAVAILABLE
    ledger file unparseable         LEDGER_UNREADABLE
    server/login changed            ACCOUNT_MISMATCH
    a closing deal with no known opening deal  UNRECONCILED_DEAL

Each of those sets a halt rather than guessing. The one deliberate
exception is an *opening* deal for our magic that the ledger has not
seen: it is adopted, because the broker says it is ours and refusing to
record a real position is worse than recording it late.

What this module does not do
----------------------------
It never sends, closes or modifies anything. It has no order_send call
and no reference to the MT5 backend. It is a bookkeeper.
"""

import json
import math
import time
from pathlib import Path

import config


VERSION = 1

# MetaTrader 5's DEAL_ENTRY_IN. Kept as a local constant so the ledger
# can be exercised with a fake binding that does not define the enum.
DEAL_ENTRY_IN = 0


class LedgerError(Exception):
    """A ledger input that cannot be trusted, with a named code."""

    def __init__(self, code, reason):
        super().__init__(reason)

        self.code = code
        self.reason = reason


# ============================================================
# SMALL HELPERS
# ============================================================

def _get(obj, name, default=None):
    """Read a field from a dict or an MT5 named tuple."""
    if isinstance(obj, dict):
        return obj.get(name, default)

    return getattr(obj, name, default)


def _number(value):
    """
    A finite float, or None.

    None, a string, NaN and infinity all mean the same thing to a
    risk figure: it cannot be used. They are refused together rather
    than each in its own way.
    """
    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number


def _today(when=None):
    return time.strftime("%Y-%m-%d", time.localtime(when or time.time()))


def mask_login(login):
    """
    A login safe to display and log.

    Never the full number, and never a password. The route reports the
    server in full because it is not secret and is the thing being
    verified; the login is masked because it identifies the account.
    """
    if login in (None, ""):
        return None

    text = str(login)

    if len(text) <= 3:
        return "*" * len(text)

    return "*" * (len(text) - 3) + text[-3:]


def ledger_path():
    """Resolved at call time so config.DATA_DIR redirection works."""
    configured = getattr(config, "MT5_ROUTE_LEDGER_FILE", None)

    if configured:
        return Path(configured)

    return Path(config.DATA_DIR) / "mt5_route" / "ledger.json"


def lock_path():
    """The armed-route lock, resolved at call time for test redirection."""
    configured = getattr(config, "MT5_ROUTE_LOCK_FILE", None)

    if configured:
        return Path(configured)

    return Path(config.DATA_DIR) / "mt5_route" / "armed.lock"


def normalise_deal(deal):
    """One broker deal as a plain dict, or None if it has no ticket."""
    ticket = _get(deal, "ticket")

    if ticket in (None, ""):
        return None

    try:
        ticket = int(ticket)

    except (TypeError, ValueError):
        return None

    profit = _number(_get(deal, "profit", 0)) or 0.0
    commission = _number(_get(deal, "commission", 0)) or 0.0
    swap = _number(_get(deal, "swap", 0)) or 0.0

    return {
        "ticket": ticket,
        "position_id": _get(deal, "position_id"),
        "symbol": str(_get(deal, "symbol", "") or ""),
        "magic": int(_get(deal, "magic", 0) or 0),
        "entry": int(_get(deal, "entry", -1) or 0),
        "volume": _number(_get(deal, "volume", 0)) or 0.0,
        "price": _number(_get(deal, "price", 0)) or 0.0,
        "time": _number(_get(deal, "time", 0)) or 0.0,
        "profit": profit,
        "commission": commission,
        "swap": swap,
        "net": round(profit + commission + swap, 2),
        # Close attribution for reliability reporting (SL/TP vs
        # expert/manual). Additive keys; older deals lack them.
        "comment": str(_get(deal, "comment", "") or ""),
        "reason": _get(deal, "reason", None),
    }


# ============================================================
# THE LEDGER
# ============================================================

class MT5Ledger:
    """
    Persistent risk state for one server/login/magic combination.

    Not a singleton by construction: the module-level `get_ledger()`
    is, and tests build their own against a temporary path.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path else ledger_path()
        self.state = self._load()
        self.last_error = None

    # ---- persistence -------------------------------------------

    def _default(self):
        return {
            "version": VERSION,
            "day": _today(),
            "server": None,
            "login": None,
            "magic": int(config.MT5_MAGIC),
            "day_start_balance": None,
            "day_start_equity": None,
            "opened": [],
            "closures": [],
            "used_setups": [],
            "first_order": None,
            "first_order_confirmed": False,
            "consecutive_losses": 0,
            "halted": False,
            "halt_reason": None,
            "halt_code": None,
            "last_reconciled_at": None,
            "created_at": time.time(),
        }

    def _load(self):
        default = self._default()

        if not self.path.exists():
            return default

        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))

        except Exception as error:
            raise LedgerError(
                "LEDGER_UNREADABLE",
                f"The MT5 route ledger at {self.path} could not be read "
                f"({error}). Refusing to trade without it. Inspect or "
                "move the file, then start again.",
            )

        if not isinstance(loaded, dict):
            raise LedgerError(
                "LEDGER_UNREADABLE",
                f"The MT5 route ledger at {self.path} is not an object.",
            )

        for key, value in default.items():
            loaded.setdefault(key, value)

        if int(loaded.get("magic") or 0) != int(config.MT5_MAGIC):
            raise LedgerError(
                "LEDGER_MAGIC_MISMATCH",
                f"The ledger belongs to magic {loaded.get('magic')}, but "
                f"config.MT5_MAGIC is {config.MT5_MAGIC}. Refusing to mix "
                "two order identities.",
            )

        return loaded

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)

            # Write-then-replace so a crash during the write cannot
            # leave a half-written ledger that the next start refuses.
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(self.state, indent=2), encoding="utf-8"
            )
            temporary.replace(self.path)

            return True

        except Exception as error:
            self.last_error = str(error)

            return False

    def reload(self):
        self.state = self._load()

        return self.state

    # ---- day and account ---------------------------------------

    def _roll_day(self, now=None):
        """
        Move to a new day, clearing only day-scoped figures.

        Mirrors risk/governor.py: yesterday's losses are not charged
        against today, the opening balance is re-captured from the
        account, and a day-scoped halt is cleared. The closure history
        and the consecutive-loss streak are kept, because a streak is
        not a daily figure.

        Exception: a DAILY_LOSS_LIMIT halt is NOT day-scoped. It is an
        operator-review requirement, not a convenience of the calendar,
        so it survives the roll until "CLEAR MT5 HALT" is typed. All
        other day-scoped halts still clear with the day.
        """
        today = _today(now)

        if self.state.get("day") == today:
            return False

        held_halt = (
            bool(self.state.get("halted")),
            self.state.get("halt_reason"),
            self.state.get("halt_code"),
        )

        self.state.update({
            "day": today,
            "day_start_balance": None,
            "day_start_equity": None,
            "halted": False,
            "halt_reason": None,
            "halt_code": None,
        })

        if held_halt[0] and held_halt[2] == "DAILY_LOSS_LIMIT":
            self.state["halted"] = True
            self.state["halt_reason"] = held_halt[1]
            self.state["halt_code"] = held_halt[2]

        # Keep the recent record bounded. Closures are used for the
        # streak and for reconciliation, not as an archive.
        self.state["opened"] = list(self.state.get("opened") or [])[-200:]
        self.state["closures"] = list(
            self.state.get("closures") or []
        )[-200:]

        self._save()

        return True

    def bind(self, login, server):
        """
        Tie this ledger to one account, and refuse if it changes.

        A terminal logged into a different demo account is still a
        demo account, and the DEMO check alone would let it through.
        The ledger is the second check: the day-start balance and the
        loss figures belong to the account they were measured on.
        """
        if self.state.get("login") in (None, ""):
            self.state["login"] = login

        elif str(self.state.get("login")) != str(login):
            raise LedgerError(
                "ACCOUNT_MISMATCH",
                f"The ledger was opened for login "
                f"{mask_login(self.state.get('login'))}, but the terminal "
                f"reports {mask_login(login)}. Refusing to mix accounts.",
            )

        if self.state.get("server") in (None, ""):
            self.state["server"] = server

        elif str(self.state.get("server")) != str(server):
            raise LedgerError(
                "ACCOUNT_MISMATCH",
                f"The ledger was opened on server "
                f"{self.state.get('server')}, but the terminal reports "
                f"{server}. Refusing to mix servers.",
            )

        return True

    def seed(self, account, now=None):
        """
        Capture the day's opening balance exactly once.

        Called before the first entry of the day. A route started at
        10:00 has no way to know the broker's balance at midnight, so
        the honest statement is: this is the balance when the route
        first looked today. The first successful look wins; later
        calls do not move it, because moving it would shrink the 3%
        ceiling as the day goes badly.
        """
        self._roll_day(now)

        self.bind(account.get("login"), account.get("server"))

        balance = _number(account.get("balance"))

        if balance is None or balance <= 0:
            raise LedgerError(
                "BAD_BALANCE",
                f"The demo balance is unusable ({account.get('balance')!r}), "
                "so the daily loss ceiling cannot be computed.",
            )

        if _number(self.state.get("day_start_balance")) is None:
            self.state["day_start_balance"] = round(balance, 2)
            self.state["day_start_equity"] = round(
                _number(account.get("equity")) or balance, 2
            )

        self._save()

        return self.state["day_start_balance"]

    # ---- recording ---------------------------------------------

    def record_fill(self, ticket, position_id, symbol, lots, direction,
                    entry, stop_loss, take_profit, signal_id=None,
                    setup_id=None, retcode=None, retcode_comment=None,
                    spread_points=None, spread_pips=None,
                    broker_stop_loss=None, broker_take_profit=None,
                    now=None, strategy_version=None):
        """
        Record a fill the broker confirmed.

        Only called after the backend has confirmed the position is
        visible. A ticket that never appeared is not recorded here;
        the ambiguous path halts instead.

        The first confirmed fill is held for operator review. This
        method records it exactly once and leaves
        `first_order_confirmed` False until `confirm_first_order` is
        called with the exact phrase. The hold is persistent, so a
        restart cannot quietly consume the second setup.
        """
        try:
            ticket = int(ticket)

        except (TypeError, ValueError):
            raise LedgerError(
                "BAD_TICKET",
                f"A confirmed fill arrived without a usable ticket "
                f"({ticket!r}).",
            )

        setup_id = str(setup_id).strip() if setup_id not in (None, "") else None

        now = time.time() if now is None else now

        existing = {
            str(item.get("ticket")) for item in self.state.get("opened") or []
        }

        if str(ticket) not in existing:
            self.state.setdefault("opened", []).append({
                "ticket": ticket,
                "position_id": position_id if position_id is not None
                else ticket,
                "symbol": symbol,
                "lots": float(lots or 0.0),
                "direction": direction,
                "entry": entry,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "signal_id": signal_id,
                "setup_id": setup_id,
                "strategy_version": strategy_version,
                "opened_at": now,
                "source": "route",
            })

        if setup_id is not None:
            used = {
                str(item.get("setup_id"))
                for item in self.state.get("used_setups") or []
                if item.get("setup_id") is not None
            }

            if setup_id not in used:
                self.state.setdefault("used_setups", []).append({
                    "setup_id": setup_id,
                    "ticket": ticket,
                    "position_id": position_id if position_id is not None
                    else ticket,
                    "recorded_at": now,
                })

        if not self.state.get("first_order"):
            self.state["first_order"] = {
                "ticket": ticket,
                "position_id": position_id if position_id is not None
                else ticket,
                "symbol": symbol,
                "direction": direction,
                "lots": float(lots or 0.0),
                "entry": entry,
                "stop_loss": (
                    broker_stop_loss
                    if broker_stop_loss not in (None, "", 0, 0.0)
                    else stop_loss
                ),
                "take_profit": (
                    broker_take_profit
                    if broker_take_profit not in (None, "", 0, 0.0)
                    else take_profit
                ),
                "retcode": retcode,
                "retcode_comment": retcode_comment,
                "spread_points": spread_points,
                "spread_pips": spread_pips,
                "setup_id": setup_id,
                "signal_id": signal_id,
                "strategy_version": strategy_version,
                "filled_at": now,
                "status": "AWAITING_CONFIRMATION",
            }
            self.state["first_order_confirmed"] = False

        self._save()

        return ticket

    def setup_used(self, setup_id):
        """
        Has this exact setup already produced a confirmed fill?

        A missing setup identity is not permission: the route refuses
        an order without one before this is asked.
        """
        setup_id = str(setup_id).strip() if setup_id not in (None, "") else None

        if setup_id is None:
            return False

        return any(
            str(item.get("setup_id")) == setup_id
            for item in self.state.get("used_setups") or []
        )

    def first_order_pending(self):
        return bool(
            self.state.get("first_order")
            and not self.state.get("first_order_confirmed")
        )

    def confirm_first_order(self, confirm):
        """
        Deliberate operator action. Never called automatically.

        The phrase is part of the control, not a formality: it makes
        the second order a decision rather than a timeout.
        """
        expected = getattr(
            config, "MT5_ROUTE_FIRST_ORDER_CONFIRM", "CONFIRM FIRST ORDER"
        )

        if confirm != expected:
            return False, (
                f'Send {{"action": "confirm-first", "confirm": '
                f'"{expected}"}} to release the first-order hold.'
            )

        if not self.state.get("first_order"):
            return True, "No first order has filled, so there is nothing to confirm."

        if self.state.get("first_order_confirmed"):
            return True, "The first order is already confirmed."

        self.state["first_order_confirmed"] = True
        self.state["first_order"]["status"] = "CONFIRMED"
        self.state["first_order"]["confirmed_at"] = time.time()
        self._save()

        return True, (
            "First order confirmed. The route may consider a second "
            "entry on a different setup."
        )

    # ---- reconciliation ----------------------------------------

    def sync(self, account, positions, orders, deals, now=None):
        """
        Recompute every figure from the broker's own record.

        `positions`, `orders` and `deals` are plain lists produced by
        the route's terminal reader. A list that could not be read is
        refused before this is called; an empty list is a real answer.
        """
        now = time.time() if now is None else now

        self._roll_day(now)

        try:
            self.bind(account.get("login"), account.get("server"))
            self.seed(account, now)

        except LedgerError as error:
            self.halt(error.reason, error.code)

            return self._snapshot(account, [], [], [], now, error=error)

        magic = int(config.MT5_MAGIC)

        bot_positions = [
            p for p in positions if int(p.get("magic") or 0) == magic
        ]
        other_positions = [
            p for p in positions if int(p.get("magic") or 0) != magic
        ]

        normalised = []
        for deal in deals:
            row = normalise_deal(deal)

            if row is not None:
                normalised.append(row)

        bot_deals = [d for d in normalised if d["magic"] == magic]

        opened_index = {
            str(item.get("position_id") or item.get("ticket")): item
            for item in self.state.get("opened") or []
        }

        # Opening deals the ledger has not seen are adopted rather
        # than treated as a fault. The broker says they are ours; not
        # recording a real position would be the larger error.
        for deal in bot_deals:
            if deal["entry"] != DEAL_ENTRY_IN:
                continue

            key = str(deal["position_id"] or deal["ticket"])

            if key not in opened_index:
                adopted = {
                    "ticket": deal["position_id"] or deal["ticket"],
                    "position_id": deal["position_id"],
                    "symbol": deal["symbol"],
                    "lots": deal["volume"],
                    "direction": None,
                    "entry": deal["price"],
                    "stop_loss": None,
                    "take_profit": None,
                    "signal_id": None,
                    "opened_at": deal["time"] or now,
                    "source": "adopted",
                }

                self.state.setdefault("opened", []).append(adopted)
                opened_index[key] = adopted

        known_closures = {
            int(item.get("deal_ticket"))
            for item in self.state.get("closures") or []
            if item.get("deal_ticket") is not None
        }

        unmatched = []
        new_closures = []

        opening_magic = {}

        for deal in normalised:
            if deal["entry"] == DEAL_ENTRY_IN:
                opening_magic[
                    str(deal["position_id"] or deal["ticket"])
                ] = deal["magic"]

        for deal in bot_deals:
            if deal["entry"] == DEAL_ENTRY_IN:
                continue

            if deal["ticket"] in known_closures:
                continue

            key = str(deal["position_id"] or "")

            # A closing deal carrying this bot's magic for a position
            # opened manually is the backend having closed that manual
            # position at the operator's request (close_any / profit
            # threshold). It is not a bot closure: never record it,
            # never count it in realised P&L, never halt over it.
            found_magic = opening_magic.get(key)

            if found_magic is not None and found_magic != magic:
                continue

            matched = key in opened_index

            closure = {
                "deal_ticket": deal["ticket"],
                "position_id": deal["position_id"],
                "symbol": deal["symbol"],
                "volume": deal["volume"],
                "price": deal["price"],
                "time": deal["time"] or now,
                "net": deal["net"],
                "matched": matched,
                "comment": deal.get("comment", ""),
                "reason_code": deal.get("reason"),
            }

            self.state.setdefault("closures", []).append(closure)
            new_closures.append(closure)

            if not matched:
                unmatched.append(closure)

        if unmatched:
            self.halt(
                (
                    f"{len(unmatched)} closing deal(s) carry this bot's "
                    "magic but no opening deal in the ledger. They may "
                    "belong to a route run outside this ledger's history. "
                    "Reconcile them before trading."
                ),
                "UNRECONCILED_DEAL",
            )

        closures = sorted(
            self.state.get("closures") or [],
            key=lambda item: float(item.get("time") or 0),
        )

        streak = 0

        for closure in reversed(closures):
            net = _number(closure.get("net"))

            if net is None or net == 0:
                break

            if net < 0:
                streak += 1

            else:
                break

        self.state["consecutive_losses"] = streak

        today = _today(now)

        today_closures = [
            c for c in closures
            if _today(float(c.get("time") or 0)) == today
        ]

        today_in = []

        for deal in bot_deals:
            if deal["entry"] != DEAL_ENTRY_IN:
                continue

            if _today(deal["time"] or now) == today:
                today_in.append(deal)

        realised = round(
            sum(float(c.get("net") or 0.0) for c in today_closures), 2
        )
        floating = round(
            sum(float(p.get("profit") or 0.0) for p in bot_positions), 2
        )

        self.state["last_reconciled_at"] = now
        self._save()

        return self._snapshot(
            account,
            bot_positions,
            other_positions,
            orders,
            now,
            realised=realised,
            floating=floating,
            trades_today=len(today_in),
            closures=new_closures,
            unmatched=unmatched,
        )

    def error_snapshot(self, error, account=None, now=None):
        """A snapshot for a broker read that failed."""
        return self._snapshot(
            account or {}, [], [], [],
            time.time() if now is None else now,
            error=error,
        )

    def _snapshot(self, account, bot_positions, other_positions, orders,
                  now, realised=None, floating=None, trades_today=None,
                  closures=None, unmatched=None, error=None):
        day_start = _number(self.state.get("day_start_balance"))
        balance = _number(account.get("balance"))
        equity = _number(account.get("equity"))

        limit = None

        if day_start is not None and day_start > 0:
            limit = round(
                day_start * float(config.MAX_DAILY_LOSS_PERCENT) / 100.0,
                2,
            )

        realised = float(realised or 0.0)
        floating = float(floating or 0.0)

        # Only a negative floating figure counts towards the loss
        # ceiling. A floating profit is not a banked buffer and must
        # not authorise more risk.
        loss_used = max(0.0, -(realised + min(floating, 0.0)))

        pending = list(orders or [])

        return {
            "ok": error is None and not bool(self.state.get("halted")),
            "day": self.state.get("day"),
            "server": self.state.get("server"),
            "login": mask_login(self.state.get("login")),
            "name": account.get("name"),
            "currency": account.get("currency"),
            "day_start_balance": day_start,
            "balance": balance,
            "equity": equity,
            "floating": round(floating, 2),
            "realised": round(realised, 2),
            "loss_used": round(loss_used, 2),
            "loss_limit": limit,
            "loss_remaining": (
                round(limit - loss_used, 2) if limit is not None else None
            ),
            "trades_today": int(trades_today or 0),
            "max_daily_trades": int(
                getattr(config, "MT5_ROUTE_MAX_DAILY_TRADES", 40)
            ),
            "consecutive_losses": int(
                self.state.get("consecutive_losses") or 0
            ),
            "max_consecutive_losses": int(
                config.MAX_CONSECUTIVE_LOSSES
            ),
            "open_positions": len(bot_positions),
            "bot_positions": bot_positions,
            "unexpected_positions": other_positions,
            "pending_orders": pending,
            "bot_pending_orders": [
                o for o in (orders or [])
                if int(o.get("magic") or 0) == int(config.MT5_MAGIC)
            ],
            "closures": closures or [],
            "unmatched": unmatched or [],
            "first_order": self.state.get("first_order"),
            "first_order_confirmed": bool(
                self.state.get("first_order_confirmed")
            ),
            "used_setups": len(self.state.get("used_setups") or []),
            "halted": bool(self.state.get("halted")),
            "halt_reason": self.state.get("halt_reason"),
            "halt_code": self.state.get("halt_code"),
            "reconciled_at": now,
            "error": (
                {"code": error.code, "reason": error.reason}
                if error is not None else None
            ),
        }

    # ---- gates -------------------------------------------------

    def halt(self, reason, code="RISK"):
        """Stop new entries. The first reason wins, as in intents.halt."""
        if not self.state.get("halted"):
            self.state["halted"] = True
            self.state["halt_reason"] = reason
            self.state["halt_code"] = code
            self._save()

        return self.state.get("halt_reason")

    def clear_halt(self, confirm):
        """
        Deliberate operator action. Never called automatically.
        """
        if confirm != "CLEAR MT5 HALT":
            return False, (
                'Send {"confirm": "CLEAR MT5 HALT"} to clear the route '
                "halt."
            )

        self.state["halted"] = False
        self.state["halt_reason"] = None
        self.state["halt_code"] = None
        self._save()

        return True, "MT5 route halt cleared."

    def check(self, snapshot, armed=True):
        """
        Every route risk gate, in order.

        Returns (allowed, reason, checks). The checks list is what the
        dashboard shows, so a refusal names the rule that refused.
        """
        checks = []

        def add(name, passed, detail):
            checks.append({
                "name": name,
                "pass": bool(passed),
                "detail": str(detail),
            })

            return bool(passed)

        add("Route armed", armed,
            "The route is started." if armed else "The route is off.")

        if snapshot.get("error"):
            add("Broker data", False, snapshot["error"]["reason"])

        else:
            add("Broker data", True, "Account, positions, orders and "
                "deal history were read.")

        # The first confirmed fill is a deliberate stop, not a risk
        # failure. It blocks new entries until the operator confirms
        # the ticket and its broker-held terms, and it is persistent.
        first_order = snapshot.get("first_order") or None
        confirmed = bool(snapshot.get("first_order_confirmed"))

        add(
            "First order hold",
            not first_order or confirmed,
            (
                f"Ticket {first_order.get('ticket')} is awaiting operator "
                "confirmation. No second entry is allowed until it is "
                "confirmed."
            ) if first_order and not confirmed else (
                "First order confirmed." if first_order else
                "No first order yet."
            ),
        )

        halted = bool(snapshot.get("halted"))
        add("Ledger halt", not halted,
            snapshot.get("halt_reason") or "No halt.")

        limit = _number(snapshot.get("loss_limit"))
        loss = _number(snapshot.get("loss_used"))

        if limit is None or loss is None:
            add("Daily loss limit", False,
                "The daily loss ceiling cannot be computed from the "
                "day-start balance.")

        else:
            add(
                "Daily loss limit", loss < limit,
                f"Loss used {loss:.2f} of {limit:.2f} "
                f"(realised {snapshot.get('realised')}, floating "
                f"{snapshot.get('floating')}).",
            )

        trades = int(snapshot.get("trades_today") or 0)
        max_trades = int(snapshot.get("max_daily_trades") or 0)

        add(
            "Daily trades", trades < max_trades,
            f"{trades} of {max_trades} bot trades today.",
        )

        losses = int(snapshot.get("consecutive_losses") or 0)
        max_losses = int(snapshot.get("max_consecutive_losses") or 0)

        add(
            "Consecutive losses", losses < max_losses,
            f"{losses} of {max_losses} consecutive losses.",
        )

        open_count = int(snapshot.get("open_positions") or 0)
        max_positions = int(
            getattr(config, "MT5_ROUTE_MAX_POSITIONS", 40)
        )

        # This gate is about an impossible book, not about being full.
        # Holding exactly the allowed number of positions is the normal
        # state after a fill; the refusal of a second entry is made in
        # may_open(), because that is a "no room right now" answer and
        # not a reason to stand the route down permanently.
        add(
            "Bot positions", open_count <= max_positions,
            f"{open_count} of at most {max_positions} bot-owned "
            "position(s).",
        )

        unexpected = list(snapshot.get("unexpected_positions") or [])

        add(
            "Unexpected positions", True,
            (
                f"{len(unexpected)} position(s) without this bot's magic "
                "(manual or other route). They are visible but do not "
                "block entries, count toward the cap, or get closed."
            ) if unexpected else "None.",
        )

        bot_pending = list(snapshot.get("bot_pending_orders") or [])

        add(
            "Pending orders", not bot_pending,
            (
                f"{len(bot_pending)} bot-owned pending order(s). "
                "The route refuses while any exist."
            ) if bot_pending else "None.",
        )

        failed = [c for c in checks if not c["pass"]]

        if not failed:
            return True, "All MT5 route risk gates passed.", checks

        reason = failed[0]["detail"]

        # The hard limits are written down, not merely returned. A
        # daily loss ceiling, a streak, a trade ceiling or a book that
        # cannot be true is a halt: the next preflight must refuse even
        # after a restart or a fresh terminal read.
        by_name = {c["name"]: c for c in failed}

        if snapshot.get("error"):
            self.halt(
                snapshot["error"]["reason"],
                snapshot["error"].get("code") or "DATA_UNAVAILABLE",
            )

        elif "Daily loss limit" in by_name:
            self.halt(
                (
                    f"Daily loss limit reached. {reason}"
                ),
                "DAILY_LOSS_LIMIT",
            )

        elif "Consecutive losses" in by_name:
            self.halt(
                (
                    f"{losses} consecutive losses. The route stands "
                    "down until the streak is reviewed."
                ),
                "CONSECUTIVE_LOSSES",
            )

        elif "Daily trades" in by_name:
            self.halt(
                (
                    f"{trades} bot trades today. The daily trade "
                    "ceiling is a stop for the route itself."
                ),
                "DAILY_TRADE_LIMIT",
            )

        elif "Bot positions" in by_name:
            self.halt(
                (
                    f"{open_count} bot-owned positions are open, but the "
                    f"route allows at most {max_positions}. Refusing to "
                    "add another until the book is reconciled."
                ),
                "POSITION_INCONSISTENT",
            )

        return False, reason, checks

    def status(self):
        """Ledger state with no broker read. Safe when unarmed."""
        return {
            "day": self.state.get("day"),
            "login": mask_login(self.state.get("login")),
            "server": self.state.get("server"),
            "day_start_balance": self.state.get("day_start_balance"),
            "day_start_equity": self.state.get("day_start_equity"),
            "realised": round(sum(
                float(c.get("net") or 0.0)
                for c in self.state.get("closures") or []
                if _today(float(c.get("time") or 0))
                == str(self.state.get("day"))
            ), 2),
            "consecutive_losses": int(
                self.state.get("consecutive_losses") or 0
            ),
            "opened_count": len(self.state.get("opened") or []),
            "closed_count": len(self.state.get("closures") or []),
            "used_setups": len(self.state.get("used_setups") or []),
            "first_order": self.state.get("first_order"),
            "first_order_confirmed": bool(
                self.state.get("first_order_confirmed")
            ),
            "halted": bool(self.state.get("halted")),
            "halt_reason": self.state.get("halt_reason"),
            "halt_code": self.state.get("halt_code"),
            "last_reconciled_at": self.state.get("last_reconciled_at"),
            "path": str(self.path),
        }


# ============================================================
# SINGLETON
# ============================================================

_ledger = None


def get_ledger():
    global _ledger

    if _ledger is None:
        _ledger = MT5Ledger()

    return _ledger


def reset_ledger():
    """Test helper and deliberate re-read after an operator edit."""
    global _ledger

    _ledger = MT5Ledger()

    return _ledger
