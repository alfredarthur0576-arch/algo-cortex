"""
Autonomous paper trading
========================

One switch that starts and stops the bot trading inside the virtual
paper account.

What this is
------------

A gate. When it is on, the existing scanner is allowed to open paper
positions on the signals the deterministic engine already produces. It
is not a second trading system and it does not make any decisions of
its own.

That distinction matters. The analysis, the scoring, the stop and
target placement and the exit logic all live in code that was already
working and already tested. Adding a parallel implementation would mean
two sets of rules disagreeing with each other, and only one of them
would be the one you are watching.

On the language model
---------------------

The scanner does ask the configured AI for a second opinion, and that
opinion is displayed. It does not decide anything. AI_VETO_WEIGHT is
0.0 and that is the intended state, for the reason set out in
ai/analyst.py: a language model asked the same question twice can
answer differently, which makes a backtest meaningless and a week of
paper trading uninterpretable. The deterministic engine decides. The
model comments.

Safety
------

This module imports paper.broker and nothing from execution. There is
no code path from here to order_send; the guarantee is structural, not
a flag someone can flip. A test asserts it by inspecting this file's
source for execution-layer references.

Switching OFF does not close open positions. "Stop trading" and "close
everything" are different instructions, and conflating them would mean
a switch meant as a brake also flattened live risk.
"""

import time
import traceback

import config
from paper import persistence
from paper.broker import get_broker


# ============================================================
# STATES
# ============================================================
#
# OFF              autonomous trading is disabled
# SCANNING         a pass is in progress
# WAITING          on, but no setup met the threshold
# TRADING          on, and a position was opened this pass
# ERROR            the last pass raised; the reason is reported
#
# The dashboard shows these verbatim, so they are part of the
# interface rather than an implementation detail.

OFF = "OFF"
SCANNING = "SCANNING"
WAITING = "WAITING"
TRADING = "TRADING"
ERROR = "ERROR"


class Autopilot:
    """The switch, and what the bot has been doing under it."""

    def __init__(self):
        self.enabled = False

        # Reported to the dashboard.
        self.state = OFF
        self.last_pass = None
        self.last_error = None
        self.passes = 0
        self.opened = 0
        self.rejected = 0
        self.status_detail = "Autonomous paper trading is off."

        # Per-instrument outcome of the most recent pass, so the panel
        # can say why something was not traded instead of showing a
        # bare count.
        self.last_decisions = {}

    # -------------------------------------------------------
    # THE SWITCH
    # -------------------------------------------------------

    def enable(self):
        """
        Turn autonomous paper trading on and start the scanner.

        Returns (ok, reason). Failing to start is reported rather than
        swallowed, because a switch that reads ON while nothing is
        scanning is worse than one that refuses to turn on.
        """
        from scanner import get_scanner

        self.enabled = True
        self.state = WAITING
        self.last_error = None
        self.status_detail = (
            "On. Scanning for setups and opening paper positions."
        )

        scanner = get_scanner()

        if not scanner.running:
            try:
                ok, reason = scanner.start()

            except Exception as error:
                self.enabled = False
                self.state = OFF
                self.status_detail = f"Could not start: {error}"

                return False, self.status_detail

            if not ok:
                self.enabled = False
                self.state = OFF
                self.status_detail = reason

                return False, reason

        return True, "Paper trading is on."

    def disable(self, reason=None):
        """
        Turn autonomous paper trading off.

        Open positions are left alone. Stopping the bot from opening
        more is not the same instruction as closing what it already
        has, and conflating them would make this switch dangerous
        rather than cautious.
        """
        self.enabled = False
        self.state = OFF
        self.status_detail = reason or (
            "Off. No new paper positions will be opened. Existing "
            "positions and all history are untouched."
        )

        return True, self.status_detail

    def is_on(self):
        return bool(self.enabled)

    # -------------------------------------------------------
    # PERMISSION
    # -------------------------------------------------------

    def may_open(self):
        """
        May a position be opened on this pass?

        Checked immediately before opening rather than once per scan,
        so switching OFF takes effect within the same pass instead of
        after the next one.
        """
        if not self.enabled:
            return False, "Paper trading is off."

        if not config.TRADING_ENABLED:
            return False, (
                "The bot is disarmed. Arm it from Bot Control first."
            )

        return True, None

    # -------------------------------------------------------
    # ONE PASS
    # -------------------------------------------------------

    def record_pass(self, outcome):
        """
        Fold a completed scanner pass into the reported state.

        `outcome` is what Scanner.scan_once returns. Kept separate from
        the scan itself so there is still exactly one loop in the
        project.
        """
        self.last_pass = time.time()
        self.passes += 1

        opened = int(outcome.get("opened") or 0)
        signals = int(outcome.get("signals") or 0)

        self.opened += opened

        if opened:
            self.state = TRADING
            self.status_detail = (
                f"Opened {opened} paper position(s) on the last pass."
            )

        elif signals:
            # Signals existed but the filters refused them. Worth
            # distinguishing from a market with nothing to say: one is
            # a risk limit working, the other is a quiet market.
            self.state = WAITING
            self.rejected += signals

            self.status_detail = (
                f"{signals} signal(s) found, all blocked by the risk "
                "and spread filters."
            )

        else:
            self.state = WAITING
            # A None threshold is the disabled gate, not a threshold
            # of "None". Printing the raw value told the reader a
            # score limit existed when none does, which is worse than
            # saying nothing.
            if config.MIN_SIGNAL_SCORE is None:
                self.status_detail = (
                    "No directional setup on this pass. The score gate "
                    "is DISABLED, so no score is being held back. "
                    "Waiting."
                )
            else:
                self.status_detail = (
                    f"No setup above the score threshold of "
                    f"{config.MIN_SIGNAL_SCORE}. Waiting."
                )

    def record_error(self, error):
        """Report a failed pass without stopping the switch."""
        self.state = ERROR
        self.last_error = {
            "message": str(error),
            "trace": traceback.format_exc(),
            "time": time.time(),
        }
        self.status_detail = f"Last pass failed: {error}"

    # -------------------------------------------------------
    # STATUS
    # -------------------------------------------------------

    def status(self):
        broker = get_broker()

        return {
            "enabled": self.enabled,
            "state": self.state if self.enabled else OFF,
            "label": self.paper_trading_label(),
            "ai_status": (
                "TRADING" if self.enabled and self.state == TRADING
                else "SCANNING" if self.enabled
                else "OFF"
            ),
            "detail": self.status_detail,
            "passes": self.passes,
            "opened": self.opened,
            "last_pass": self.last_pass,
            "last_error": self.last_error,
            "open_positions": len(broker.open_positions()),
            "balance": round(broker.balance, 2),
            "equity": round(broker.equity(), 2),
            "floating": broker.floating_profit(),
            "persistence": persistence.status(broker),
            "decisions": self.last_decisions,
            "note": (
                "Paper trading only. Orders go to the simulated account "
                "and never to a broker."
            ),
        }

    def paper_trading_label(self):
        """The two words the dashboard shows, verbatim.

        Named for the INTERNAL autopilot deliberately. This switch arms
        the in-process scanner, and it has nothing to do with the
        out-of-process paper session, which trades on its own and is
        reported through /api/paper/external-session. Two panels both
        reading "PAPER TRADING: OFF" while the external session holds an
        open position is indistinguishable from a broken bot.
        """
        return ("INTERNAL AUTOPILOT: ON" if self.enabled
                else "INTERNAL AUTOPILOT: OFF")


# ============================================================
# SINGLETON
# ============================================================

_autopilot = Autopilot()


def get_autopilot():
    return _autopilot


# ============================================================
# RESTORE
# ============================================================

def restore(root=None):
    """
    Load the paper account at boot and re-mark any open positions.

    Run before the scanner starts, so restored positions are priced
    before anything could act on them. Returns the persistence summary
    plus what happened to each position.
    """
    broker = get_broker()

    summary = persistence.load(broker, root)

    if not summary["restored"]:
        return summary | {"positions": []}

    quotes = {}

    for canonical in {
        p.canonical for p in broker.open_positions()
        if p.canonical
    }:
        try:
            from providers import resolver

            quote = resolver.quote(canonical)

            if quote and quote.get("mid"):
                quotes[canonical] = quote["mid"]

        except Exception:
            continue

    outcomes = persistence.remark_after_restart(broker, quotes)

    persistence.save(broker, root)

    return summary | {
        "positions": outcomes,
        "remarked": len(quotes),
    }