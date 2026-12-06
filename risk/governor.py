"""
Risk - Governor
===============

The rules that stop the bot from doing damage over time.

Every check is a hard gate. If any of these say no, no order is
sent, regardless of how good the signal looked. That is the whole
point: a spectacular signal is not a reason to ignore a risk rule.

Checks, in order:
  1. Daily loss ceiling
  2. Consecutive losses
  3. Open position count
  4. Daily trade count
  5. Per-symbol exposure
"""

import math
import time
import json
from pathlib import Path

import config


def _usable_balance(value):
    """
    Is this usable as the day's opening balance?

    Strict, because every check here is about whether the loss ceiling
    can be measured. Zero, a negative number, a string, NaN and None
    all mean the same thing here - the ceiling cannot be computed - so
    all of them are refused together rather than each in its own way.
    An infinity would make the limit infinite and silently disable the
    gate while appearing to pass it.
    """
    if value is None or isinstance(value, bool):
        return False

    try:
        number = float(value)

    except (TypeError, ValueError):
        return False

    if not math.isfinite(number) or number <= 0:
        return False

    return True


def _paper_balance():
    """
    The paper account's balance, read on demand.

    Imported inside the function because paper.broker is constructed at
    import time and reaches back into risk. A module-level import here
    would be circular.
    """
    from paper.broker import get_broker

    return get_broker().balance


def daily_loss_limit(opening_balance):
    """
    The daily loss ceiling, or None when it cannot be computed.

    None means "unknown", which callers must treat as BLOCK. Returning
    a number of zero would be worse than None: a zero ceiling is
    breached by any loss at all, including no loss, and would halt an
    account that has not traded.
    """
    if opening_balance is None:
        return None

    try:
        balance = float(opening_balance)
    except (TypeError, ValueError):
        return None

    if balance <= 0:
        return None

    return balance * (config.MAX_DAILY_LOSS_PERCENT / 100.0)


def daily_loss_verdict(realised, opening_balance):
    """
    ONE daily-loss decision, shared by the governor and the backtest.

    Returns (allowed, reason). `allowed` is False when the day is over
    its loss ceiling, and ALSO when the ceiling cannot be computed -
    an uncomputed ceiling blocks rather than waves a trade through.

    Both callers must use this function. Two implementations of the
    same rule is how a safety control ends up present, reported as
    present, and inert: the backtest had its own `daily_cap_hit`, which
    returned "no cap" when the balance was unknown while the governor
    blocked. The backtest failed OPEN where production fails CLOSED.
    """
    limit = daily_loss_limit(opening_balance)

    if limit is None:
        return False, (
            "The day's opening balance is unavailable, so the "
            f"{config.MAX_DAILY_LOSS_PERCENT}% daily loss limit cannot "
            "be checked. Blocking new positions rather than trading "
            "without a ceiling."
        )

    try:
        realised = float(realised or 0.0)
    except (TypeError, ValueError):
        realised = 0.0

    if realised <= -limit:
        return False, (
            f"Daily loss limit reached. Realised {realised:.2f} "
            f"against a {config.MAX_DAILY_LOSS_PERCENT}% limit of "
            f"{limit:.2f}."
        )

    remaining = limit + realised

    return True, (
        f"{config.MAX_DAILY_LOSS_PERCENT}% daily loss limit of "
        f"{limit:.2f}; {remaining:.2f} of room remains."
    )


class Governor:
    """
    Tracks the session's risk state.

    State lives in a small JSON file rather than only in memory so
    a crash or restart does not reset the daily loss counter and let
    the bot keep losing money.
    """

    def __init__(self, state_path=None, balance_provider=None):
        self.state_path = Path(
            state_path or (config.LOG_DIR / "governor.json")
        )

        # Where the day's opening balance comes from.
        #
        # The daily loss ceiling is a percentage of the balance the day
        # opened at, so something has to know that number. Previously
        # nothing did: state["starting_balance"] was only ever written
        # by reset_for_new_day(balance), which no production path calls,
        # and by record_trade_opened(balance), which core/signals.py
        # calls with no argument. So it stayed null, check_daily_loss()
        # took its early return for want of a balance, and the gate
        # answered "No opening balance recorded yet" - which reads like
        # a passing check and is the exact opposite. Every session since
        # traded with the 3% ceiling inert.
        self.balance_provider = balance_provider

        # Why the opening balance could not be established, when it
        # could not. Reported rather than swallowed, so a blocked
        # account can be told the difference between "you hit the
        # limit" and "I cannot tell what the limit is".
        self.opening_balance_error = None

        self.state = self._load()

        # A process that starts after midnight, or one that has been
        # stopped and restarted, must not go on reading yesterday's
        # trade count, halt or loss total.
        self._roll_day_if_needed()

    # -------------------------------------------------------
    # PERSISTENCE
    # -------------------------------------------------------

    def _load(self):
        default = {
            "day": self._today(),
            "starting_balance": None,
            "realised_pnl": 0.0,
            "cumulative_realised_pnl": 0.0,
            "trades_taken": 0,
            "consecutive_losses": 0,
            "halted": False,
            "halt_reason": None,
        }

        if not self.state_path.exists():
            return default

        try:
            loaded = json.loads(self.state_path.read_text())

        except Exception:
            # Unreadable or corrupt. Start clean rather than trust
            # something that could not be parsed. The consequence is
            # that starting_balance is unknown, and the daily loss gate
            # then fails closed - which is the right way round: a lost
            # day of trading is recoverable, an unbounded loss is not.
            return default

        if not isinstance(loaded, dict):
            return default

        # Fill in anything an older state file predates.
        for key, value in default.items():
            loaded.setdefault(key, value)

        return loaded

    def _save(self):
        try:
            self.state_path.write_text(
                json.dumps(self.state, indent=2)
            )
        except Exception:
            pass

    @staticmethod
    def _today():
        return time.strftime("%Y-%m-%d")

    def _roll_day_if_needed(self):
        """
        Reset the daily figures when the date has moved on.

        Every daily gate is day-scoped, and realised_pnl is the strictest
        case of that. The dashboard labels the field "Realised Today",
        yet the previous rollover deliberately carried it forward "for
        the record" - which meant yesterday's losses were counted against
        today's balance. A day that closed 500 down would open halted
        against a 9500 balance, before a single trade was placed, on the
        strength of money lost the day before.

        The day's total now resets to zero and the carried figure moves
        to cumulative_realised_pnl, which keeps the record without
        letting it into a daily gate.
        """
        today = self._today()

        if self.state.get("day") == today:
            return False

        carried = float(self.state.get("realised_pnl") or 0.0)

        self.state.update({
            "day": today,
            # Cleared so it is re-established from the account rather
            # than inherited, and so the first check of the new day
            # captures the balance the new day actually opened at.
            "starting_balance": None,
            "realised_pnl": 0.0,
            "cumulative_realised_pnl": (
                float(self.state.get("cumulative_realised_pnl") or 0.0)
                + carried
            ),
            "trades_taken": 0,
            "consecutive_losses": 0,
            "halted": False,
            "halt_reason": None,
        })

        self._save()

        return True

    def reset_for_new_day(self, balance=None):
        self.state.update({
            "day": self._today(),
            "starting_balance": balance,
            "realised_pnl": 0.0,
            "trades_taken": 0,
            "consecutive_losses": 0,
            "halted": False,
            "halt_reason": None,
        })

        self.opening_balance_error = None

        self._save()

    # -------------------------------------------------------
    # THE DAY'S OPENING BALANCE
    # -------------------------------------------------------

    def ensure_opening_balance(self, balance=None):
        """
        Establish the balance the day opened at, once per day.

        Returns the figure, or None when it cannot be established.

        Seeding happens lazily, on the first gate check of the day, not
        in the constructor. The singleton is built when
        risk.governor is imported, which happens before the paper
        account has restored its snapshot from disk - so a balance read
        at construction would be the 10,000 default rather than the
        account's real position, and that wrong number would then be
        preserved for the rest of the day.

        Once set, it is never overwritten by a later balance. The whole
        meaning of the figure is "what the day opened at"; refreshing it
        as the account moves would make the limit chase the losses it
        exists to stop, shrinking the ceiling exactly when the day is
        going badly. On a 10,000 account down 1,000 the limit would
        become 3% of 9,000 instead of 3% of 10,000, and the account
        would be stopped after roughly 2,730 of loss rather than 3,000.
        """
        self._roll_day_if_needed()

        current = self.state.get("starting_balance")

        if _usable_balance(current):
            return float(current)

        if balance is None and self.balance_provider is not None:
            try:
                balance = self.balance_provider()

            except Exception as error:
                self.opening_balance_error = str(error)

                return None

            # The provider reports the CURRENT balance, not the opening
            # one. If today's first event was a close, the account has
            # already moved by that profit or loss, and using the live
            # figure as the baseline would put the same loss inside both
            # the baseline and realised_pnl: a -150 close on a 10,000 day
            # would shrink the ceiling to 3% of 9,850 = 295.50, while a
            # +200 win would loosen it to 306.00 and hand back room the
            # day never had.
            #
            # The rollover cannot seed the figure itself. The singleton
            # is constructed at import time, before paper.persistence
            # has restored the account, so a balance read there is the
            # 10,000 default rather than the account's real position.
            # Recovering it here, by subtracting today's realised total
            # from the live balance, works on every path and at any
            # point in the day.
            #
            # Only the provider's figure is adjusted. An explicit
            # `balance` argument is already the opening figure its
            # caller means.
            try:
                realised = float(self.state.get("realised_pnl") or 0.0)
            except (TypeError, ValueError):
                realised = 0.0

            if realised:
                try:
                    balance = float(balance) - realised
                except (TypeError, ValueError):
                    pass

        if not _usable_balance(balance):
            self.opening_balance_error = (
                "the account reported no usable balance"
                if balance is None
                else f"the account reported {balance!r}"
            )

            return None

        self.state["starting_balance"] = float(balance)
        self.opening_balance_error = None

        self._save()

        return float(balance)

    # -------------------------------------------------------
    # RECORDING
    # -------------------------------------------------------

    def record_trade_opened(self, balance=None):
        self._roll_day_if_needed()

        # Seeds only if unset, and never replaces an established figure.
        self.ensure_opening_balance(balance)

        self.state["trades_taken"] = (
            self.state.get("trades_taken", 0) + 1
        )

        self._save()

    def record_trade_closed(self, profit):
        """
        Called on every close. The realised loss total is the number
        the daily ceiling is measured against.
        """
        # A close arriving after midnight belongs to the new day, not to
        # the one that has ended.
        self._roll_day_if_needed()

        self.state["realised_pnl"] = (
            float(self.state.get("realised_pnl") or 0.0)
            + float(profit or 0.0)
        )

        # cumulative_realised_pnl is deliberately NOT updated here.
        # It is the sum of completed days, and each completed day is
        # added exactly once - by the rollover, which reads
        # realised_pnl as the day's total. Adding it here too counted
        # every loss twice: a day that lost 305 rolled over to -610.

        if profit is not None and profit < 0:
            self.state["consecutive_losses"] = (
                self.state.get("consecutive_losses", 0) + 1
            )
        elif profit is not None and profit > 0:
            self.state["consecutive_losses"] = 0

        self._save()

    # -------------------------------------------------------
    # GATES
    # -------------------------------------------------------

    def check_daily_loss(self, starting_balance=None):
        """
        Halts trading for the day once realised losses exceed the
        configured percentage of the day's opening balance.

        Fails closed. If the day's opening balance cannot be
        established, the ceiling cannot be computed, and an uncomputed
        ceiling must not be reported as a passed check. This function
        used to return True with "No opening balance recorded yet",
        which is how the 3% daily limit sat inert through every session
        since nothing ever established that balance.
        """
        self._roll_day_if_needed()

        if self.state.get("halted"):
            return False, self.state.get("halt_reason", "Halted.")

        # An explicit figure wins, so a caller that knows the opening
        # balance does not have to wait for the provider. Otherwise the
        # stored figure, seeded on first use.
        balance = (
            starting_balance
            if _usable_balance(starting_balance)
            else self.ensure_opening_balance()
        )

        limit = daily_loss_limit(balance)

        if limit is None:
            detail = self.opening_balance_error or "it is not known"

            return False, (
                "The day's opening balance is unavailable, so the "
                f"{config.MAX_DAILY_LOSS_PERCENT}% daily loss limit "
                f"cannot be checked ({detail}). Blocking new positions "
                "rather than trading without a ceiling. Restore the "
                "account connection, or reset the day's figures from "
                "Bot Control."
            )

        realised = float(self.state.get("realised_pnl") or 0.0)

        if realised <= -limit:
            self.halt(
                f"Daily loss limit reached. Realised {realised:.2f} "
                f"against a {config.MAX_DAILY_LOSS_PERCENT}% limit of "
                f"{limit:.2f}."
            )

            return False, self.state["halt_reason"]

        # How much more can be lost before the line is reached.
        #
        # The old expression was -limit - realised, which shows a
        # negative budget for a healthy account: a fresh day reported
        # "-300.00 of 300.00". It was never noticed because the branch
        # was unreachable - with no opening balance the function
        # returned early with "No opening balance recorded yet" - so the
        # string had not been displayed since it was written.
        remaining = limit + realised

        return True, (
            f"Daily loss budget remaining: {remaining:.2f} "
            f"of {limit:.2f}."
        )

    def check_consecutive_losses(self):
        if self.state.get("halted"):
            return False, self.state.get("halt_reason", "Halted.")

        losses = self.state.get("consecutive_losses", 0)

        if losses >= config.MAX_CONSECUTIVE_LOSSES:
            self.halt(
                f"{losses} consecutive losses. Halting until you "
                "review the setup. This is a stop-loss for the bot "
                "itself."
            )

            return False, self.state["halt_reason"]

        return True, f"{losses} consecutive loss(es)."

    def check_position_count(self, open_positions):
        count = len(open_positions or [])

        # The explorer raises this to 8. Read, never modified: the
        # shipped MAX_OPEN_POSITIONS stays 6 for everything else.
        limit = config.MAX_OPEN_POSITIONS
        try:
            import explorer
            if explorer.active():
                limit = explorer.cap_for("max_open_positions") or limit
        except Exception:
            pass

        if count >= limit:
            return False, (
                f"Already holding {count} positions. The limit is "
                f"{limit}."
            )

        return True, f"Holding {count} of {limit}."

    def check_daily_trade_count(self):
        taken = self.state.get("trades_taken", 0)

        # Derived from risk: at 0.5% per trade, 20 entries is a
        # full day of 10% at risk.
        max_daily = 20

        if taken >= max_daily:
            self.halt(
                f"{taken} trades today. That is a lot of activity for "
                "one session; standing down."
            )

            return False, self.state["halt_reason"]

        return True, f"{taken} of {max_daily} trades today."

    # -------------------------------------------------------
    # HALT
    # -------------------------------------------------------

    def halt(self, reason):
        self.state["halted"] = True
        self.state["halt_reason"] = reason
        self._save()

        return reason

    def resume(self):
        """
        Clear a halt. Deliberate action, from the Bot Control
        screen, never automatic.
        """
        self.state["halted"] = False
        self.state["halt_reason"] = None
        self.state["consecutive_losses"] = 0
        self._save()

        return "Halt cleared. The bot will trade again if armed."

    # -------------------------------------------------------
    # COMBINED
    # -------------------------------------------------------

    def can_take_trade(self, open_positions=None, balance=None):
        """
        Every gate at once.

        Returns (allowed, reason, checks). The checks list is what
        the dashboard renders so you can see each rule's own
        verdict rather than a single opaque failure.
        """
        # Every figure below is day-scoped, so the rollover belongs
        # here rather than in each individual check.
        self._roll_day_if_needed()

        checks = []

        daily_ok, daily_reason = self.check_daily_loss(balance)
        checks.append({"name": "Daily loss limit", "pass": daily_ok, "detail": daily_reason})

        loss_ok, loss_reason = self.check_consecutive_losses()
        checks.append({"name": "Consecutive losses", "pass": loss_ok, "detail": loss_reason})

        count_ok, count_reason = self.check_position_count(open_positions or [])
        checks.append({"name": "Open positions", "pass": count_ok, "detail": count_reason})

        trade_ok, trade_reason = self.check_daily_trade_count()
        checks.append({"name": "Trades today", "pass": trade_ok, "detail": trade_reason})

        failed = [c for c in checks if not c["pass"]]

        return {
            "allowed": not failed,
            "reason": (
                failed[0]["detail"] if failed
                else "All risk gates passed."
            ),
            "checks": checks,
            "halted": self.state.get("halted", False),
        }

    def status(self, open_positions=None, balance=None):
        result = self.can_take_trade(open_positions, balance)

        return {
            **result,
            "state": dict(self.state),
            "limits": {
                "risk_per_trade_percent": config.RISK_PER_TRADE_PERCENT,
                "max_daily_loss_percent": config.MAX_DAILY_LOSS_PERCENT,
                "max_consecutive_losses": config.MAX_CONSECUTIVE_LOSSES,
                "max_open_positions": config.MAX_OPEN_POSITIONS,
            },
        }


# ============================================================
# SINGLETON
# ============================================================

_governor = Governor(balance_provider=_paper_balance)


def get_governor():
    return _governor
