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

# The sample the strategy is being judged on. Reported so "how far
# along are we" needs no external tally.
SAMPLE_TARGET = 50


def _explorer_status(closed):
    """The explorer profile's own state and report."""
    try:
        import explorer
        from paper import metrics
    except Exception as error:
        return {"error": "%s: %s" % (type(error).__name__, error)}

    state = {
        "active": False,
        "halt": explorer.halt_reason(),
        "relaxed_gates": list(explorer.RELAXED_GATES),
        "position_caps": dict(explorer.POSITION_CAPS),
    }
    try:
        state["active"] = bool(explorer.active())
    except Exception:
        pass

    # The caps the engine will actually enforce right now, so the
    # screen cannot show 4 while the code is enforcing 2.
    state["effective"] = {
        "same_direction_max_open": (
            explorer.cap_for("same_direction_max_open")
            if state["active"]
            else getattr(config, "SAME_DIRECTION_MAX_OPEN", None)),
        "max_open_positions": (
            explorer.cap_for("max_open_positions")
            if state["active"]
            else getattr(config, "MAX_OPEN_POSITIONS", None)),
        "open_risk_cap_percent": (
            explorer.open_risk_cap_percent() if state["active"] else None),
        "risk_per_trade_percent": config.RISK_PER_TRADE_PERCENT,
        "max_daily_loss_percent": config.MAX_DAILY_LOSS_PERCENT,
        "min_reward_risk": config.MIN_REWARD_RISK,
        "mt5_enabled": config.MT5_ENABLED,
        "allow_live_account": config.ALLOW_LIVE_ACCOUNT,
    }
    state["report"] = metrics.explorer_report(closed)
    return state


def _sample_status(broker):
    """
    The Version 1 sample: what counts, and what is held out of it.

    Counts only profile=STANDARD and origin=bot, which is what the
    50-trade counter, win rate, profit factor and expectancy are
    supposed to describe. Everything else is listed with its reason
    rather than dropped, because a filter whose effects cannot be
    seen is a filter nobody can audit.
    """
    try:
        from paper import metrics
        closed = list(getattr(broker, "closed", []) or [])
        kept = metrics.sample(closed)
        dropped = metrics.excluded(closed)
    except Exception as error:
        return {"error": "%s: %s" % (type(error).__name__, error)}

    summary = metrics.metrics(kept)
    current = metrics.current_version_trades(closed)

    # The headline count is the CURRENT version only.
    #
    # It used to be len(kept), which also counted PRE_EXPLORER trades -
    # bot trades taken before the version tag existed. The dashboard then
    # showed "13/50" while the current-version figure was 4, and the two
    # numbers described different things under the same label.
    #
    # Older-version trades are reported separately below rather than
    # dropped. They are real trading history and are not being discarded;
    # they simply are not evidence about the gates that are running now.
    breakdown = metrics.version_breakdown(closed)

    return {
        "counted": len(current),
        "target": SAMPLE_TARGET,
        "counted_all_versions": len(kept),
        "earlier_version": {
            "count": len(kept) - len(current),
            "by_version": breakdown["older"],
        },
        "held_out": len(dropped),
        "held_out_trades": dropped,
        "metrics": metrics.metrics(current),
        "by_version": breakdown,
        # The explorer section. Separate from `sample` on purpose: these
        # trades are excluded from the Version 1 figures above, and
        # showing them in the same block would invite adding them.
        "explorer": _explorer_status(closed),
    }


def _experiment_halt():
    """
    The experiment restart-safety halt, or None.

    Read at the last gate before an open rather than once at startup,
    so a disagreement raised mid-session also stops trading at once.

    Imported lazily because `experiment` rewrites the working directory
    at import; every other module here is happy with whatever the
    current directory happens to be. If the import fails for any
    reason the halt is None, which is the pre-existing behaviour -
    the function is a guard, and a broken guard must not by itself
    take the engine down.
    """
    try:
        import experiment
    except Exception:
        return None
    return experiment.halt_reason()


def _explorer_halt():
    """
    The explorer restart-safety halt, or None.

    `explorer.TRADING_HALT` is raised at import by
    `explorer.startup_reconcile()` when the disk record and the
    environment flag disagree, or when both profiles claim to be
    active. It is a DIFFERENT halt from the experiment one: the
    experiment guards the strategy values, the explorer guards the
    profile attribution. A process in that state does not know which
    strategy it is running, so it must not open.

    Read at the last gate before an open, like `_experiment_halt()`, so
    a disagreement raised mid-session also stops trading immediately.

    Imported lazily and defensively for the same reason as
    `_experiment_halt()`: importing `explorer` runs its own
    `startup_reconcile()`, and a broken guard must not itself take the
    engine down.
    """
    try:
        import explorer
    except Exception:
        return None
    return explorer.halt_reason()


def _experiment_profile():
    """
    The live experiment profile, or None when the shipped strategy runs.

    Reported so the header can show which values are in force without
    anybody having to remember whether the switch is on. `changed`
    lists only the settings that differ from the shipped table, so an
    empty list means "shipped, unambiguously".
    """
    try:
        import experiment
        import config
        from core import decision as dec
    except Exception:
        return None

    live = {
        "ENTRY_LOCATION_ATR": config.ENTRY_LOCATION_ATR,
        "QUALITY_FLOOR": dec.QUALITY_FLOOR,
        "CONFIDENCE_BAR": dec.CONFIDENCE_BAR,
    }
    changed = {
        key: {"shipped": experiment.SHIPPED[key], "active": value}
        for key, value in live.items()
        if experiment.SHIPPED.get(key) != value
    }
    return {
        "active": bool(changed),
        "applied_by": "environment",
        "changed": changed,
    }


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

        # One venue at a time. The guarded EXNESS DEMO route raises
        # MT5_ENABLED in-process while it is armed; it is the only
        # thing in the project that sets that flag at runtime. The
        # scanner already prefers the route over the paper autopilot,
        # but a switch that reads ON while the other venue is trading
        # is a misleading screen, and a misleading safety screen is
        # worse than no screen. Refuse the second one outright.
        if bool(getattr(config, "MT5_ENABLED", False)):
            self.enabled = False
            self.state = OFF
            self.status_detail = (
                "The EXNESS DEMO route is armed. Stop it before "
                "enabling autonomous paper trading: the two venues "
                "must not run at once."
            )

            return False, self.status_detail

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

        # Experiment restart safety. Checked HERE, at the last gate
        # before an open, rather than once at startup - so a halt
        # raised mid-session also stops trading immediately.
        #
        # The halt exists because the profile is applied by an
        # environment variable that lives only in one shell. If the
        # disk record and the flag disagree, this process does not
        # know which strategy it is running, and every trade it opened
        # would be unattributable. Refusing is the only safe answer.
        halt = _experiment_halt()
        if halt:
            return False, halt

        # The explorer's own restart-safety halt. The experiment and
        # the explorer are separate profiles with separate records;
        # checking only the experiment one left a process free to open
        # while the explorer record and its environment flag disagreed.
        # That is the same class of failure - an open that cannot be
        # attributed to a profile - so the same refusal applies.
        explorer_halt = _explorer_halt()
        if explorer_halt:
            return False, explorer_halt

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
            # Experiment restart safety, surfaced in the heartbeat so a
            # disagreement is visible without reading the log. `halt`
            # is non-empty exactly when this process must not trade.
            "experiment_halt": _experiment_halt(),
            "experiment_profile": _experiment_profile(),
            # The 50-trade counter, and what it is deliberately not
            # counting. Reported together rather than as two panels so
            # the exclusions can never be further from the number than
            # the number is from the eye.
            "sample": _sample_status(broker),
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

    # Create the account's trade log before anything reads it. The state
    # audit distinguishes "this account has recorded no trade" from "this
    # record is missing", and only the first is a normal state for a fresh
    # ledger. Done here, on the boot path, rather than at import: importing
    # a module must never write to live state, or a test that imports the
    # broker leaves a file in the real data directory.
    #
    # Only on the live path. A caller that passes its own `root` is loading
    # an account somewhere else - a test, a copy - and must not be handed a
    # file in the live data directory.
    if root is None:
        try:
            from paper import trade_log

            trade_log.ensure()

        except Exception:
            # A bookkeeping file must never keep the engine from booting.
            pass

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