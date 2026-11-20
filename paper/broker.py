"""
Paper - Simulated Broker
========================

A virtual account that trades real market data.

This is what makes ALgO-CORTEX useful with no broker connected. It
holds real candles, applies real risk rules, and produces a real P/L
figure from simulated fills. Everything except the fill comes from
the same code the live path uses, so what you see here is what would
happen, as far as the broker's own behaviour allows.

Fills are pessimistic on purpose
--------------------------------
When a single candle contains both a stop and a target, the stop is
filled first. Optimistic backtesting assumes the favourable order,
which is how a strategy that loses money on live data looks
profitable in a test. Pessimistic fills understate results, which is
the safe direction to be wrong in.

Spreads and slippage
--------------------
Spreads come from the per-instrument spec in config.INSTRUMENTS.
Slippage is added on top in pips. Both are estimates, not broker
quotes, and the dashboard labels them as such.
"""

import time
import itertools
import uuid

import config


# ============================================================
# PROFILE TAGGING
# ============================================================

def _ensure_uid(position):
    """
    Give a position a permanent identity if it lacks one.

    A position restored from a snapshot written before position_uid
    existed has no uid. It then cannot be closed by uid, and an open book
    keyed by uid cannot hold it - so it would simply disappear, which is
    worse than the duplicate it replaces.

    Muted once and never changed. Returns the uid.
    """
    if not getattr(position, "position_uid", None):
        position.position_uid = uuid.uuid4().hex

    return position.position_uid


def _reissue_ticket(broker, position):
    """
    Give a restored position a ticket number nothing else is using.

    The stored number is kept in `ticket_alias`. It is not overwritten
    silently: a number that named both a live position and a closed
    record is evidence, and the evidence has to survive the repair.
    """
    stored = getattr(position, "ticket", None)

    highest = broker._highest_ticket_in_use()
    collides = any(str(r.get("ticket")) == str(stored)
                   for r in (broker.closed or []))

    if stored is not None and not collides:
        return stored

    alias = list(getattr(position, "ticket_alias", None) or [])
    if stored is not None:
        alias.append(stored)

    position.ticket_alias = alias
    fresh = max(highest, broker._high_water) + 1
    broker._high_water = fresh
    position.ticket = fresh

    return fresh


STANDARD = "STANDARD"
EXPERIMENT = "EXPERIMENT"
EXPLORER = "EXPLORER"
MICRO_20 = "MICRO_20"

# ============================================================
# WHO CLOSED A POSITION
# ============================================================
#
# `close_reason` answers WHAT happened to the trade: it filled at the
# stop, at the target, or was flattened. These answer WHO did it, and
# the two are deliberately separate fields.
#
# The reason they are separate is a live lesson. On 2026-10-15 two
# positions were flattened and the record said `MANUAL`. They had been
# closed by a person clicking Close - but `signals.close_position`
# hardcoded `reason="MANUAL"` for EVERY close that was not a stop or a
# target, so the same word would have been written if an unattended
# routine had done it. There is no order journal for paper closes, so
# the ledger was the only account of what happened, and it could not
# answer the question.
#
# A word that is always the same carries no information. These are the
# values a caller may pass.
BOT = "bot"                 # the bot's own stop or target filled
OPERATOR = "operator"       # a person, from the dashboard
ORDER_PATH = "order_path"   # the execution layer closed it
RESTORE = "restore"         # closed at its stop while the server was down
UNKNOWN_CLOSER = "unknown"  # refused to guess

CLOSE_REASONS = (
    "STOP", "TARGET", "HUMAN CLOSE", "MANUAL_CLOSE", "ORDER CLOSE",
    "CLOSE ALL", "BASKET_PROFIT",
)

# How an exit is classified for reporting. The reason says WHAT filled
# the order; the closer says WHO initiated it. Statistics about a
# strategy may only be computed from trades that were left to reach
# their own stop or target. A hand close is a decision about the trade,
# not a result of the strategy, and averaging the two hides both.
MANUAL_CLOSE = "MANUAL_CLOSE"
STRATEGY_EXIT = "STRATEGY_EXIT"
OTHER_EXIT = "OTHER"


def close_kind(reason, closed_by):
    """
    Classify a close as manual, a strategy exit, or other.

    A breached stop fills as STOP by the BOT even when a person asked
    for the close, because the protective order is what actually
    filled. That is a strategy exit, and this ordering says so: the
    fill wins over the request.
    """
    if closed_by == OPERATOR:
        return MANUAL_CLOSE

    if reason == MANUAL_CLOSE:
        return MANUAL_CLOSE

    if closed_by == BOT and reason in ("STOP", "TARGET", "BASKET_PROFIT"):
        return STRATEGY_EXIT

    return OTHER_EXIT


def explorer_active():
    """Is the explorer profile in force right now?"""
    try:
        import explorer
    except Exception:
        return False
    try:
        return bool(explorer.active())
    except Exception:
        return False


def micro20_active():
    """Is the MICRO_20 profile in force right now?"""
    try:
        import micro20
    except Exception:
        return False
    try:
        return bool(micro20.active())
    except Exception:
        return False


def micro20_run_label():
    """
    The MICRO_20 run label to stamp at open, or None.

    None for every other profile, so the field stays absent rather
    than carrying a label from another run.
    """
    if not micro20_active():
        return None
    try:
        import micro20

        return micro20.run_label()
    except Exception:
        return None


# Which set of decision gates produced a trade.
#
# The sample is a count toward a claim about ONE strategy. The gate
# chain has changed under it - safety/strategy split, state audit,
# confidence bar, spread symmetry, daily-loss reconciliation - so the
# 9 trades already in the ledger were opened by earlier gates and are
# not evidence about the current ones. Averaging them together would
# report a number that describes no strategy that has ever run.
#
# Bumped by hand when the gates change, exactly like a schema version.
# Nothing is deleted: older trades stay in the ledger, counted under
# the version that opened them.
STRATEGY_VERSION = "v1.1-gates"


def current_version():
    return STRATEGY_VERSION


def experiment_active():
    """
    Is the experimental profile actually in force right now?

    Asked of `experiment`, which owns the answer, rather than reading
    the flag directly here. Two reasons:

      * the flag alone was not sufficient - a process can carry the
        flag while the disk record says otherwise, and in that case
        startup_reconcile() HALTS the engine. A halted engine must not
        stamp "EXPERIMENT" on trades, because the halt means it was
        not permitted to trade at all.
      * defaulting to False when the import fails keeps tagging a
        passive property of the position, not a new failure mode for
        the engine.
    """
    try:
        import experiment
    except Exception:
        return False
    try:
        if experiment.halt_reason():
            return False
    except Exception:
        return False
    return bool(getattr(experiment, "STARTUP_OUTCOME", None) == "applied"
                or experiment.intent_active())


def current_profile():
    """The profile tag for a position opened right now."""
    if micro20_active():
        return MICRO_20
    return EXPERIMENT if experiment_active() else STANDARD


def current_profile_or_explorer():
    """
    The profile tag for a position opened right now.

    MICRO_20 first, then the explorer, then the experiment. Those
    three cannot share a book in practice: MICRO_20 runs as its own
    process with its own data root and database, and the explorer
    halts the process if both profile records claim to be active.
    The order here is belt and braces, not policy.
    """
    if micro20_active():
        return MICRO_20
    if explorer_active():
        return EXPLORER
    return current_profile()


# ============================================================
# POSITION
# ============================================================

class PaperPosition:
    """One open position."""

    def __init__(self, ticket, canonical, direction, lots, entry,
                 stop_loss, take_profit, opened_at, spread, slippage,
                 pattern_names=None, signal_id=None, origin="bot",
                 profile=None, version=None,
                 session=None, open_at_entry=None,
                 would_have_blocked=None, position_uid=None,
                 closed_by=None, closed_via=None, run_label=None,
                 setup_id=None):
        self.ticket = ticket
        # WHO closed this position, as distinct from WHAT happened to it.
        #
        # `close_reason` says the trade filled at its stop, at its
        # target, or was flattened. `closed_by` says who initiated it:
        # a person clicking Close, the order path, or the bot's own
        # protective order. Those are different facts, and conflating
        # them makes a record unreadable - for years every close that
        # was not a stop or a target said MANUAL, whether a human
        # clicked it or a routine did, and nothing in the ledger could
        # tell the two apart.
        self.closed_by = closed_by
        # The sub-reason behind `closed_by=operator`: a dashboard button
        # or a direct API call. Both are a person in the same sense, and
        # the ledger used to say only "operator", which is also what an
        # unattended script calling the same URL would have said.
        self.closed_via = closed_via
        # Derived at close. None while the position is open.
        self.close_kind = None
        # A ticket number is a LABEL. It has been reused: the counter
        # fell behind the ledger and issued numbers that were already in
        # the closed history, so one number named two different trades
        # and a CLOSE ALL wrote a result against the wrong one.
        #
        # This is the real identity. A uuid4, assigned once, never
        # reused, never derived from the ticket - so two positions can
        # never share one no matter what the counter does. Every close
        # path selects on this.
        self.position_uid = position_uid or uuid.uuid4().hex
        self.canonical = canonical
        self.direction = direction      # BUY or SELL
        self.lots = lots
        self.entry = entry
        self.stop_loss = stop_loss
        self.take_profit = take_profit
        self.opened_at = opened_at
        self.spread = spread
        self.slippage = slippage
        self.pattern_names = pattern_names
        self.signal_id = signal_id

        # "bot" or "manual".
        #
        # Both kinds share one account deliberately: the daily-loss
        # governor, the position cap and the balance are shared, so a
        # manual trade really can stop the bot and a bot trade really
        # can consume the room a manual trade wanted. That coupling is
        # honest and should not be hidden.
        #
        # What must not be shared is attribution. Without this tag a
        # human's decision from the Trade Ideas menu lands in the same
        # outcomes table as the autopilot's, and the 50-trade sample
        # stops being able to answer the question it was collected for.
        self.origin = origin or "bot"

        # "STANDARD" or "EXPERIMENT", stamped at OPEN and never
        # changed afterwards.
        #
        # Decided at the moment of entry rather than read at report
        # time, because the report happens later and possibly after a
        # restart. A trade opened under the experimental profile and
        # closed after `experiment.py off` would otherwise be silently
        # relabelled as standard and counted towards the 50-trade
        # sample, which is exactly the contamination the tag exists to
        # prevent.
        #
        # None is read as STANDARD: trades already in the ledger have
        # no tag, and an untagged bot trade is an ordinary one.
        self.profile = (profile or current_profile()).upper()

        # Which gate chain opened it. Stamped at open for the same
        # reason as the profile: a trade must be judged by the strategy
        # that was running when it was taken, not by whatever runs when
        # it is finally reported.
        #
        # Untagged positions are LEGACY, not current. Every position in
        # the ledger predates this tag, and pretending they were opened
        # by today's gates would credit the current strategy with 9
        # trades it did not take.
        self.version = version or STRATEGY_VERSION

        # The MICRO_20 run this trade belongs to, stamped at OPEN and
        # carried to the closed record. None on every other profile.
        # The label is the run's date, not the close date, so a
        # position spanning midnight stays in the run that opened it.
        self.run_label = run_label

        # One setup, one position: canonical|direction|price|M15 bar.
        #
        # Stamped at OPEN from the verdict, so the gate that refused the
        # duplicate and the record that proves it was a duplicate are
        # talking about the same string. None only for a position built
        # by a caller that bypassed the decision layer.
        self.setup_id = setup_id

        # Explorer attribution, captured at open. None for every
        # non-explorer trade, which is what keeps them out of the
        # explorer report without filtering for them.
        self.session = session
        self.open_at_entry = open_at_entry
        self.would_have_blocked = list(would_have_blocked or [])

        self.current = entry
        self.closed = False
        self.close_price = None
        self.closed_at = None
        self.close_reason = None
        self.profit = 0.0
        self.max_favourable = 0.0     # MFE in pips
        self.max_adverse = 0.0        # MAE in pips

    # -------------------------------------------------------
    # VALUATION
    # -------------------------------------------------------

    def unrealised(self, price=None):
        """
        Current P/L in account currency.

        Driven by the instrument's pip value rather than a contract
        size calculation, because that is the number brokers report
        and the one that matches the contract specification.
        """
        spec = config.INSTRUMENTS.get(self.canonical, {})
        pip_value = float(spec.get("pip_value") or 0)
        pip_size = float(spec.get("pip") or 0.0001)

        if pip_value <= 0 or pip_size <= 0:
            return 0.0

        reference = price if price is not None else self.current

        # Mark the position at the price being valued. Without this
        # the reported P/L uses the new price while r_multiple(),
        # pips() and anything else reading self.current still see
        # the old one, so the position looks profitable and
        # simultaneously shows a zero R.
        if price is not None:
            self.current = price

        move = (
            reference - self.entry
            if self.direction == "BUY"
            else self.entry - reference
        )

        pips = move / pip_size

        self._track_excursion(pips)

        return pips * pip_value * self.lots

    def _track_excursion(self, pips):
        """
        Maximum favourable and adverse excursion, in pips.

        MAE is what tells you whether the stop was in the right
        place. If every loser hit MAE well before the stop, the
        stop was too wide and the position was under-risked for
        what it actually did.
        """
        if self.direction == "BUY":
            if pips > self.max_favourable:
                self.max_favourable = pips
            if -pips > self.max_adverse:
                self.max_adverse = -pips
        else:
            if pips > self.max_favourable:
                self.max_favourable = pips
            if -pips > self.max_adverse:
                self.max_adverse = -pips

    def observe(self, price):
        """
        Record how far this trade has gone in its favour or its
        against, without marking the position to that price.

        Separate from unrealised() because that one writes
        self.current, and a diagnostic that silently re-prices an open
        position is a diagnostic that can change a fill. The
        simulator walks a bar's high and low in turn, and marking to
        each would leave the position valued at whichever came last.

        Without this, MFE and MAE stay at zero through a whole
        backtest, because broker.update() assigns current directly and
        never calls unrealised(). The result is that a backtest cannot
        say how far a trade travelled before it closed - which is the
        first question anyone asks when trades keep failing to reach
        their target.
        """
        if price is None or self.closed:
            return 0.0

        spec = config.INSTRUMENTS.get(self.canonical, {})
        pip_size = float(spec.get("pip") or 0.0001)

        if pip_size <= 0:
            return 0.0

        move = (
            price - self.entry
            if self.direction == "BUY"
            else self.entry - price
        )

        self._track_excursion(move / pip_size)

        return move / pip_size

    def pips(self, price=None):
        spec = config.INSTRUMENTS.get(self.canonical, {})
        pip_size = float(spec.get("pip") or 0.0001)

        reference = price if price is not None else self.current

        move = (
            reference - self.entry
            if self.direction == "BUY"
            else self.entry - reference
        )

        return move / pip_size if pip_size else 0.0

    def r_multiple(self, price=None):
        """
        Result in R, where 1R is the distance to the original stop.

        The most honest way to compare trades of different sizes.

        Accepts an explicit price. Without one it reads the last
        marked price, which is only updated by unrealised() or
        update(). Reading it directly after a re-price without
        marking first returned zero, which reads as "no result yet"
        rather than an error.
        """
        if not self.stop_loss:
            return None

        risk = abs(self.entry - self.stop_loss)

        if risk <= 0:
            return None

        spec = config.INSTRUMENTS.get(self.canonical, {})
        pip_size = float(spec.get("pip") or 0.0001)
        pip_value = float(spec.get("pip_value") or 0)

        if pip_value <= 0 or pip_size <= 0:
            return None

        reference = price if price is not None else self.current

        move = (
            reference - self.entry
            if self.direction == "BUY"
            else self.entry - reference
        )

        # Money, not price.
        #
        # This used to be `move / risk`, a ratio of two price
        # distances. Arithmetically fine and completely blind to cost:
        # 4.093 against 2.728 reads 1.50R while the trade banked
        # 1.477R after the exit crossing. A result quoted in R and
        # then compared against a walk-forward expectancy in R has to
        # be the same R, so the cost goes in.
        money_per_unit = (pip_value * self.lots / pip_size
                          if pip_size else 0.0)

        gain = move * money_per_unit
        risk_money = risk * money_per_unit

        # Only a CLOSED position has paid an exit leg. A live one is a
        # running value; the exit has not happened yet.
        cost = (
            (getattr(self, "exit_cost", 0.0) or 0.0)
            if getattr(self, "closed", False) else 0.0
        )

        if risk_money <= 0:
            return None

        return round((gain - cost) / risk_money, 2)

    def to_dict(self):
        spec = config.INSTRUMENTS.get(self.canonical, {})

        # An open position's figure is its running value, not
        # self.profit.
        #
        # self.profit is written exactly once, in _close(), so reading
        # it for a live position returns 0.00 — which is why the
        # Positions screen showed every open trade at 0.00 while the
        # header above it reported the real floating total. Two
        # numbers, both on screen, one of them a fiction.
        #
        # Closed positions keep using self.profit, which is the
        # realised figure and the one that belongs in the history.
        if self.closed:
            profit = round(self.profit, 2)
        else:
            profit = round(self.unrealised(), 2)

        return {
            "ticket": self.ticket,
            "position_uid": self.position_uid,
            "canonical": self.canonical,
            "label": spec.get("label", self.canonical),
            "group": spec.get("group"),
            "direction": self.direction,
            "lots": self.lots,
            "entry": self.entry,
            "current": self.current,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "profit": profit,
            "realised": self.closed,
            # WHO closed it, beside WHAT happened to it.
            #
            # Carried here because _close() builds the closed record out
            # of this dict. A field that lived only on the object would
            # exist for the open position and be gone by the time anyone
            # reads the history - which is exactly when it is wanted.
            "closed_by": self.closed_by,
            # The sub-reason behind the closer, and the reporting class
            # derived from the pair. Both are carried into the closed
            # record so a report can keep hand closes out of the
            # strategy statistics without re-deriving the rule from
            # free-text reasons.
            "closed_via": self.closed_via,
            "close_kind": self.close_kind,
            "profit_pips": round(self.pips(), 1),
            "r_multiple": self.r_multiple(),
            "mfe": round(self.max_favourable, 1),
            "mae": round(self.max_adverse, 1),
            "spread_pips": self.spread,
            "slippage_pips": self.slippage,
            "pattern_names": self.pattern_names,
            # Shown on every position row so it is visible at the moment
            # it matters - when a human is deciding whether to add to a
            # trade, and needs to know the bot already has one on.
            "origin": self.origin,
            # Which strategy profile opened it: STANDARD or EXPERIMENT.
            #
            # Carried here, not only on the object, because _close()
            # builds the closed-trade record from to_dict(). A tag that
            # lived only on PaperPosition would stop existing at the
            # moment the trade closed - which is exactly when
            # broker.closed, the list the 50-trade counter reads, is
            # built. It would have worked for open positions and
            # silently failed for every closed one.
            "profile": self.profile,
            # Explorer attribution. Recorded only on explorer trades,
            # and it is the reason those trades can be interpreted:
            # which gates would have refused them, in which session,
            # and how many positions were already open when they went
            # in. Without this an explorer trade is just a trade.
            "session": self.session,
            "open_at_entry": self.open_at_entry,
            "would_have_blocked": self.would_have_blocked,
            # Carried here for the same reason as profile: _close()
            # builds the closed record from to_dict(), and a tag that
            # stopped existing at close would vanish from broker.closed
            # - the only list the counter reads.
            "version": self.version,
            # MICRO_20's run label, carried here for the same reason as
            # profile: _close() builds the closed record from to_dict(),
            # so a label that lived only on the object would be lost at
            # the moment the trade closed.
            "run_label": self.run_label,
            # One setup, one position. Carried here for the same reason
            # as profile and run_label: _close() builds the closed
            # record from to_dict(), so an identity that lived only on
            # the object would disappear at exactly the moment it
            # becomes useful - when the duplicate is being counted.
            "setup_id": self.setup_id,
            # The link back to the signal that authorised this trade.
            #
            # PaperPosition stored signal_id from the start and
            # paper/persistence.py writes it into every snapshot, so
            # open positions survived a restart carrying it. This dict
            # did not, which meant the link was lost at the exact
            # moment it mattered: _close() builds the closed-trade
            # record from to_dict(), so every entry in broker.closed -
            # the trade history you actually audit - had no signal_id.
            # core/signals.py also returns this dict as the execution
            # outcome, and the dashboard renders rows built from it, so
            # both showed a position with no way back to the score,
            # patterns and levels that produced it.
            #
            # The round trip was therefore broken: persist, restart and
            # restore put signal_id back on the object, but the moment
            # the position closed it was dropped from the record
            # forever.
            "signal_id": self.signal_id,
            "opened_at": self.opened_at,
            # closed_at was absent from this dict even though
            # duration_seconds, two lines below, is computed from it.
            # A restored history could therefore say how long a trade
            # was held but not when it ended, which makes the record
            # impossible to order by time or to line up against the
            # audit log — the two things you do with a trade history
            # when asking whether the sequence makes sense.
            "closed_at": self.closed_at,
            "duration_seconds": int(
                (self.closed_at or time.time()) - self.opened_at
            ),
            "closed": self.closed,
            "close_reason": self.close_reason,
        }


# ============================================================
# BROKER
# ============================================================

class PaperBroker:
    """
    The simulated account.

    Holds balance, equity, margin and positions. Fills are modelled,
    not matched to a real book.
    """

    def __init__(self, starting_balance=None, governed=False):
        self.starting_balance = (
            starting_balance
            if starting_balance is not None
            else config.PAPER_STARTING_BALANCE
        )
        self.balance = self.starting_balance
        self.positions = {}

        # KEYED BY position_uid, NOT BY TICKET.
    #
    # It used to be keyed by ticket, and that is why a lagging counter
    # was not merely a duplicate but a SILENT LOSS: two positions
    # cannot occupy one dict key, so a reused ticket overwrote the
    # earlier position - which then vanished from the open book while
    # still open, its stop nominally live and its risk uncounted.
    #
    # Keying by the uid makes that unrepresentable. Two positions may
    # carry the same ticket number and both stay open, both closable,
    # each by its own identity.
        self._uid_backfilled = 0
        self.closed = []
        self._tickets = itertools.count(1000001)
        self._high_water = 1000001
        # 1:1000, on instruction. Margin per unit falls tenfold.
        #
        # This changes MARGIN, not loss. A trade's loss is set by its
        # stop and its lot size; leverage decides how much of the
        # account is tied up while the position runs, and therefore how
        # far price must move before a liquidation. The practical
        # effect here is that instruments which were unaffordable
        # become fundable - 0.07 lots of USDJPY needed $10,430 of
        # margin at 1:100, more than the whole account, and $1,043
        # here.
        self.leverage = 1000
        # Whether the risk governor is consulted before a position is
        # created. Off by default, on for the singleton below.
        #
        # Off by default because a governed broker reads and writes the
        # real risk ledger on disk. Every ad-hoc broker - the ones in
        # tests, tools and backtests - would then inherit whatever the
        # live governor happened to have recorded that day, and a
        # backtest or a unit test could open all its positions today
        # and none tomorrow purely because the ledger changed.
        #
        # On for the singleton, because that is the only account the
        # scanner and the autopilot trade on, and it is the one the
        # daily loss ceiling is supposed to protect.
        self.governed = governed

        # The most recent refusal, so the caller and the dashboard can
        # say why nothing opened rather than showing a bare count.
        self.last_refusal = None

        # Set by the singleton below once persistence is wired in.
        # A no-op by default so every existing test and caller keeps
        # working unchanged.
        self.on_change = None

    def _risk_gate(self):
        """
        May a new position be opened right now?

        None means yes. A dict means no, and carries the governor's own
        reason plus each gate's individual verdict.

        Called from open_position() as the last step before a position
        exists, for the same reason the lot cap is applied here: the
        broker is the final point at which anything can be refused, so
        a check made anywhere earlier can be out of date by the time
        the position is created. Every one of these gates is
        time-varying - they depend on how many positions are open, how
        much has been lost today and whether a halt is in force - so
        "checked earlier in the pass" is not the same claim as
        "checked now".

        None when the broker is not governed. A backtest opens
        hundreds of positions by design, and the daily trade ceiling
        and the daily loss limit are statements about a real session,
        not about a historical one.
        """
        if not self.governed:
            return None

        try:
            from risk.governor import get_governor

            # balance is deliberately not passed.
            #
            # can_take_trade()'s `balance` parameter is forwarded to
            # check_daily_loss(starting_balance=...) - it is the day's
            # opening balance, not the current one. Handing it
            # self.balance here would measure the day's loss ceiling
            # against a balance that falls as the day goes badly, so the
            # limit would shrink exactly when it is most needed: on a
            # 10,000 account that lost 1,000 the ceiling would become
            # 3% of 9,000 rather than 3% of 10,000, and the position
            # count would not be the only gate tightening as the day
            # deteriorates.
            #
            # Left unset, the governor uses its own recorded
            # starting_balance, which is what MAX_DAILY_LOSS_PERCENT
            # is defined against.
            verdict = get_governor().can_take_trade(
                open_positions=self.open_positions(),
            )

        except Exception as error:
            # A governor that cannot be reached is not permission.
            # Failing closed here is the difference between an
            # unavailable risk check and an unbounded one.
            return {
                "allowed": False,
                "reason": (
                    f"The risk governor could not be consulted "
                    f"({error}). Nothing was opened."
                ),
                "checks": [],
                "error": str(error),
            }

        if verdict.get("allowed"):
            return None

        return verdict

    def _tickets_peek(self):
        """
        The next ticket that would be issued.

        Read without consuming it, so a snapshot can be written between
        opening a position and reading the account.
        """
        return self._high_water

    def _next_ticket(self):
        """
        The next ticket number, guaranteed above every number in use.

        The counter alone was not enough. It was seeded from the file and
        the file lagged the ledger, so it issued numbers that were
        already in the closed history - seven behind at one point - and
        two live positions shared their numbers with closed records. A
        CLOSE ALL then resolved a number to the wrong position and wrote
        a result against it: close_price None, exit_cost 0, R about 6.

        So the number is checked against reality on every issue, not
        trusted from the file. Open positions, closed records and the
        order journals are all scanned; anything at or above the counter
        pushes it past them. This is the belt to the persisted
        counter's braces: even if the file is stale or lost, a number
        already in use is never handed out again.
        """
        floor = max(self._highest_ticket_in_use(), self._high_water) + 1
        self._high_water = floor

        return self._high_water

    def _highest_ticket_in_use(self):
        """The largest ticket number anywhere in this broker's ledger."""
        highest = 0

        for position in (self.positions or {}).values():
            try:
                highest = max(highest, int(getattr(position, "ticket", 0)))
            except (TypeError, ValueError):
                pass

        for record in (self.closed or []):
            try:
                highest = max(highest, int(record.get("ticket")))
            except (TypeError, ValueError, AttributeError):
                pass

        return highest

    def _by_uid(self):
        """uid -> position, for every open position.

        Built on demand rather than cached, because a stale index is the
        exact class of bug this exists to remove. The open book is at
        most a handful of positions, so the scan is free.
        """
        return {
            p.position_uid: p
            for p in (self.positions or {}).values()
            if not p.closed and getattr(p, "position_uid", None)
        } or {
            p.position_uid: p for p in self.open_positions()
            if getattr(p, "position_uid", None)
        }

    def _changed(self):
        """
        Announce that the account changed, so it can be persisted.

        Deliberately swallows everything. Persistence failing must never
        stop a trade or a fill; the worst case is losing the history,
        which is recoverable, whereas a broker that refuses to work
        because a disk write failed is not.
        """
        if self.on_change is None:
            return

        try:
            self.on_change()

        except Exception:
            pass

    def _record_trade(self, event, position=None, record=None):
        """
        Write the ENTRY/EXIT line the state audit reconciles against.

        Only the LIVE singleton records. An ad-hoc broker - a backtest, a
        unit test, a throwaway - must not append to a log that describes
        the real account. `on_change` is None on every broker except the
        one wired to persistence, so that is the signal: if this book is
        being persisted as the live account, it is also being journaled.

        Failures are swallowed for the same reason `_changed()` swallows
        them. The snapshot is written first; losing an audit line must
        never stop a fill.
        """
        if self.on_change is None:
            return

        try:
            from paper import trade_log

            if event == "ENTRY":
                trade_log.entry(position)
            elif event == "EXIT":
                trade_log.exit(record)
            elif event == "RESET":
                trade_log.reset()

        except Exception:
            pass

    # -------------------------------------------------------
    # ACCOUNT
    # -------------------------------------------------------

    def floating_profit(self):
        return round(
            sum(p.unrealised() for p in self.open_positions()), 2
        )

    def equity(self):
        return round(self.balance + self.floating_profit(), 2)

    def used_margin(self):
        """
        Margin locked by open positions.

        margin = (lots * contract_size * price) / leverage
        """
        total = 0.0

        for position in self.open_positions():
            spec = config.INSTRUMENTS.get(position.canonical, {})
            contract = float(spec.get("contract") or 0)

            if contract <= 0 or self.leverage <= 0:
                continue

            total += (
                position.lots * contract * position.current
            ) / self.leverage

        return round(total, 2)

    def free_margin(self):
        return round(self.equity() - self.used_margin(), 2)

    def margin_level(self):
        used = self.used_margin()

        if used <= 0:
            return None

        return round((self.equity() / used) * 100, 1)

    def open_positions(self):
        return [p for p in self.positions.values() if not p.closed]

    def summary(self):
        """
        The account block the dashboard header shows.
        """
        return {
            "account": "SIMULATED",
            "broker": "Paper",
            "currency": config.PAPER_CURRENCY,
            "balance": round(self.balance, 2),
            "equity": self.equity(),
            "floating_profit": self.floating_profit(),
            "used_margin": self.used_margin(),
            "free_margin": self.free_margin(),
            "margin_level": self.margin_level(),
            "leverage": self.leverage,
            "open_positions": len(self.open_positions()),
            "starting_balance": self.starting_balance,
            "is_demo": True,
            "total_profit": round(self.balance - self.starting_balance, 2),
        }

    # -------------------------------------------------------
    # SPREAD
    # -------------------------------------------------------

    @staticmethod
    def spread_price(canonical, override_pips=None):
        """
        Half-spread in price units, for quoting.

        The full spread is shared evenly either side of the mid,
        which is how a real book is quoted.

        `override_pips` is the spread the CALLER measured, which in a
        backtest is the spread the historical bar actually carried. It
        wins over the configured value, because a static config number
        is a statement about the instrument while the bar is a
        statement about this moment.
        """
        spec = config.INSTRUMENTS.get(canonical, {})

        pip = float(spec.get("pip") or 0.0001)
        spread_pips = (
            float(override_pips)
            if override_pips
            else float(spec.get("spread_pips") or 1.0)
        )

        return (spread_pips * pip) / 2

    @staticmethod
    def slippage_price(canonical):
        spec = config.INSTRUMENTS.get(canonical, {})
        pip = float(spec.get("pip") or 0.0001)

        return config.PAPER_SLIPPAGE_PIPS * pip

    # -------------------------------------------------------
    # OPENING
    # -------------------------------------------------------

    def open_position(self, canonical, direction, lots, mid_price,
                      stop_loss=None, take_profit=None,
                      pattern_names=None, signal_id=None, origin="bot",
                      spread_pips=None, profile=None, version=None,
                      session=None, open_at_entry=None,
                      would_have_blocked=None, run_label=None,
                      setup_id=None):
        """
        Fill a position at the modelled spread plus slippage.

        A buy pays the ask, a sell receives the bid. Buying at the
        mid is the most common way a simulation flatters itself.

        `spread_pips` overrides the instrument's configured spread for
        this position, and ONLY this position. It exists because a
        backtest reads a spread off the historical bar, and that bar
        is the best available evidence about what the round trip cost
        at that moment. Without it the entry was filled at one spread
        and the exit charged another - entry used the bar, exit used
        config - which is the asymmetry this parameter removes.

        It is recorded on the position, so the exit charges the same
        number the entry did. One spread in, one spread out, plus slip
        on both sides.

        Returns None when the risk governor refuses, which happens only
        on a governed broker - the singleton. Callers on that broker
        must handle None; nothing has been created and no ticket has
        been consumed.
        """
        # ---- MANDATORY PROTECTION --------------------------------
        #
        # A position without a stop is unbounded loss. A position
        # without a target is a bet whose success was never defined.
        # Neither is a trade this engine is allowed to open, whichever
        # caller asked for it: the automatic path, a manual order, the
        # execution backend or a future caller. The check lives here
        # because the broker is the last point before a position
        # exists, and the refusal names the missing leg so the dashboard
        # and the journal can report the rule that actually applied.
        if stop_loss in (None, "", 0, 0.0):
            reason = (
                "A stop loss is required. No position is opened without "
                "one, because its loss would be unbounded."
            )
            self.last_refusal = {
                "canonical": canonical,
                "direction": direction,
                "blocking_rule": "MANDATORY_STOP_LOSS",
                "reason": reason,
                "checks": [{
                    "name": "MANDATORY_STOP_LOSS",
                    "pass": False,
                    "detail": reason,
                }],
                "time": time.time(),
            }
            return None

        if take_profit in (None, "", 0, 0.0):
            reason = (
                "A take profit is required. No position is opened "
                "without one, because its success would be undefined."
            )
            self.last_refusal = {
                "canonical": canonical,
                "direction": direction,
                "blocking_rule": "MANDATORY_TAKE_PROFIT",
                "reason": reason,
                "checks": [{
                    "name": "MANDATORY_TAKE_PROFIT",
                    "pass": False,
                    "detail": reason,
                }],
                "time": time.time(),
            }
            return None

        # The risk gate, immediately before the position exists.
        #
        # This is the last point at which a refusal is still cheap.
        # core/signals.py checks the account mode and the autopilot
        # checks its own switch, but neither of them asks the governor,
        # and both are evaluated before the ranking loop has finished
        # deciding which instruments to trade this pass. By the time
        # the winner is picked, the account holds positions it did not
        # hold when those checks ran.
        refusal = self._risk_gate()

        if refusal:
            self.last_refusal = {
                "canonical": canonical,
                "direction": direction,
                "reason": refusal.get("reason"),
                "checks": refusal.get("checks"),
                "time": time.time(),
            }

            return None

        self.last_refusal = None

        # One spread, used on both legs. Resolved once, here, and
        # stored on the position, so the exit cannot quote a different
        # number from the entry.
        position_spread_pips = (
            float(spread_pips)
            if spread_pips
            else float(
                (config.INSTRUMENTS.get(canonical) or {}).get(
                    "spread_pips", 1.0
                )
            )
        )

        half_spread = self.spread_price(canonical, position_spread_pips)
        slip = self.slippage_price(canonical)

        if direction == "BUY":
            entry = mid_price + half_spread + slip
        else:
            entry = mid_price - half_spread - slip

        digits = int(
            (config.INSTRUMENTS.get(canonical) or {}).get("digits", 2)
        )

        # Both legs must sit on the correct side of the FILL, not just
        # be present. A BUY stop above its entry is an instant loss and
        # a BUY target below it can never fill; either one is a
        # malformed plan, not a protection.
        wrong_side = None

        if direction == "BUY":
            if float(stop_loss) >= entry:
                wrong_side = (
                    "MANDATORY_STOP_LOSS",
                    f"A BUY stop must sit below the entry. Entry is "
                    f"{entry:.{digits}f}, stop is {float(stop_loss):.{digits}f}.",
                )
            elif float(take_profit) <= entry:
                wrong_side = (
                    "MANDATORY_TAKE_PROFIT",
                    f"A BUY take profit must sit above the entry. Entry "
                    f"is {entry:.{digits}f}, target is "
                    f"{float(take_profit):.{digits}f}.",
                )
        else:
            if float(stop_loss) <= entry:
                wrong_side = (
                    "MANDATORY_STOP_LOSS",
                    f"A SELL stop must sit above the entry. Entry is "
                    f"{entry:.{digits}f}, stop is {float(stop_loss):.{digits}f}.",
                )
            elif float(take_profit) >= entry:
                wrong_side = (
                    "MANDATORY_TAKE_PROFIT",
                    f"A SELL take profit must sit below the entry. Entry "
                    f"is {entry:.{digits}f}, target is "
                    f"{float(take_profit):.{digits}f}.",
                )

        if wrong_side:
            rule, reason = wrong_side

            self.last_refusal = {
                "canonical": canonical,
                "direction": direction,
                "blocking_rule": rule,
                "reason": reason,
                "checks": [{"name": rule, "pass": False, "detail": reason}],
                "time": time.time(),
            }

            return None

        # The cap is enforced here as well as at plan time.
        #
        # risk/sizing applies the instrument's lot ceiling before an
        # order is planned, but anything that reaches the broker
        # directly — a manual order, a restored snapshot, a future
        # caller — would otherwise bypass it. Two enforcement points
        # that can disagree are one too many, and the broker is the last
        # point before a position exists.
        from risk import caps as _caps

        applied = _caps.apply(canonical, lots)
        lots = applied["lots"]

        ticket = self._next_ticket()

        position = PaperPosition(
            ticket=ticket,
            canonical=canonical,
            direction=direction,
            lots=lots,
            entry=round(entry, digits),
            stop_loss=round(stop_loss, digits) if stop_loss else None,
            take_profit=round(take_profit, digits) if take_profit else None,
            opened_at=time.time(),
            spread=position_spread_pips,
            slippage=config.PAPER_SLIPPAGE_PIPS,
            pattern_names=pattern_names,
            signal_id=signal_id,
            origin=origin,
            profile=profile or current_profile_or_explorer(),
            version=version or STRATEGY_VERSION,
            session=session,
            # CONCURRENT positions, not cumulative opens.
            #
            # `self.positions` keeps closed positions too, keyed by uid,
            # so len(self.positions) counted every trade ever taken that
            # session and climbed to 21. The explorer's "positions open
            # at entry" grouping then described a number that was never
            # true concurrency. `open_positions()` excludes closed ones.
            open_at_entry=(len(self.open_positions())
                           if open_at_entry is None
                           else open_at_entry),
            would_have_blocked=would_have_blocked,
            run_label=run_label or micro20_run_label(),
            setup_id=setup_id,
        )

        position.current = position.entry

        # Keyed by uid, so a reused ticket can never orphan this position.
        self.positions[position.position_uid] = position

        if applied["capped"]:
            position.capped = True
            position.cap_reason = applied["reason"]

        self._changed()

        # After the snapshot, never instead of it: the account file is the
        # record of truth, this is the record the audit reads.
        self._record_trade("ENTRY", position=position)

        return position

    # -------------------------------------------------------
    # UPDATING
    # -------------------------------------------------------

    def update(self, canonical, price):
        """
        Re-price an open position and check whether it closed.

        Called with the latest traded price, which may be a candle
        high or low during backtesting and a quote live.
        """
        for position in self.open_positions():
            if position.canonical != canonical or price is None:
                continue

            position.current = price

            spec = config.INSTRUMENTS.get(canonical, {})
            digits = int(spec.get("digits", 2))

            # Pessimistic ordering: stop before target.
            hit_stop = (
                position.stop_loss is not None
                and (
                    (position.direction == "BUY"
                     and price <= position.stop_loss)
                    or
                    (position.direction == "SELL"
                     and price >= position.stop_loss)
                )
            )

            hit_target = (
                position.take_profit is not None
                and (
                    (position.direction == "BUY"
                     and price >= position.take_profit)
                    or
                    (position.direction == "SELL"
                     and price <= position.take_profit)
                )
            )

            if hit_stop:
                # The bot's own protective order. `closed_by` says so,
                # because a stop the market reached and a stop a human
                # closed by hand are the same price and a very different
                # decision.
                self._close(position, position.stop_loss, "STOP",
                            slip=False, closed_by=BOT)
                continue

            if hit_target:
                self._close(position, position.take_profit, "TARGET",
                            slip=False, closed_by=BOT)

    def update_all(self, prices):
        for canonical, price in (prices or {}).items():
            self.update(canonical, price)

    def mark_to_market(self, quotes):
        """
        Re-price everything from live quotes without checking exits.

        Separated from update() because a dashboard refresh should
        never close a position as a side effect of displaying it.
        """
        for position in self.open_positions():
            quote = quotes.get(position.canonical)

            if quote:
                position.current = quote

    # -------------------------------------------------------
    # CLOSING
    # -------------------------------------------------------

    def _close(self, position, price, reason, slip=True,
               closed_by=UNKNOWN_CLOSER, closed_via=None):
        spec = config.INSTRUMENTS.get(canonical_key := position.canonical, {})
        digits = int(spec.get("digits", 2))
        pip_value = float(spec.get("pip_value") or 0)
        pip_size = float(spec.get("pip") or 0.0001)

        exit_price = float(price)

        # A market close pays the spread and slips.
        if slip:
            # The SAME spread the entry was charged. Previously this
            # called spread_price(canonical), which fell back to the
            # configured value and ignored whatever the position was
            # opened with - so a position opened on a measured spread
            # was closed on a different one, and the round trip cost
            # 1.5 spreads instead of one.
            half_spread = self.spread_price(
                position.canonical, getattr(position, "spread", None)
            )
            slip_price = self.slippage_price(position.canonical)

            exit_price = (
                exit_price - half_spread - slip_price
                if position.direction == "BUY"
                else exit_price + half_spread + slip_price
            )

        exit_price = round(exit_price, digits)

        move = (
            exit_price - position.entry
            if position.direction == "BUY"
            else position.entry - exit_price
        )

        pips = move / pip_size if pip_size else 0.0

        gross_profit = pips * pip_value * position.lots

        # Charge the exit leg, always.
        #
        # The ENTRY cost already sits inside position.entry - open()
        # sets it to mid +/- half spread +/- slippage - so deducting it
        # again would count it twice. The EXIT cost was never charged
        # anywhere: when slip is False the fill is exactly the stop or
        # the target, so nothing in the price reflects crossing the
        # spread to get out. Every closed trade was reporting gross.
        #
        # A resting order still pays to be filled. It was resting at a
        # known level, not free.
        exit_cost = 0.0

        if not slip and pip_size:
            # The SAME spread the entry was charged, for the same
            # reason as in the slip branch above. This deducted the
            # CONFIGURED spread while the entry had used the position's,
            # so a resting order filled at a stop or a target paid a
            # different spread on the way out than on the way in.
            crossing_pips = (
                self.spread_price(
                    position.canonical, getattr(position, "spread", None)
                ) / pip_size
                + self.slippage_price(position.canonical) / pip_size
            )
            exit_cost = crossing_pips * pip_value * position.lots

        profit = gross_profit - exit_cost

        position.current = exit_price
        position.close_price = exit_price
        position.closed = True
        position.closed_at = time.time()
        position.close_reason = reason
        # WHO, beside WHAT. Never defaulted to a word that always fits:
        # a constant carries no information, which is the whole defect
        # this pair of fields exists to end.
        position.closed_by = closed_by
        position.closed_via = closed_via
        # Derived once, here, from the pair that actually describes the
        # fill. A breached stop records STOP/BOT even when a person
        # asked for the close, and is therefore a strategy exit, not a
        # hand close.
        position.close_kind = close_kind(reason, closed_by)
        position.profit = round(profit, 2)
        # Beside the net figure, so a reader sees the gap rather than
        # having to reconstruct it.
        position.gross_profit = round(gross_profit, 2)
        position.exit_cost = round(exit_cost, 2)

        # Realise into the balance.
        self.balance = round(self.balance + profit, 2)

        record = position.to_dict()
        record["gross_profit"] = position.gross_profit
        record["exit_cost"] = position.exit_cost
        self.closed.append(record)

        self._changed()
        self._record_trade("EXIT", record=record)

        return record

    def breached_stop(self, position):
        """
        Is this position's stop already through the current price?

        True means the market has reached the level you promised
        yourself an exit at, whether or not the fill has happened.
        """
        if position.stop_loss is None or position.current is None:
            return False

        if position.direction == "BUY":
            return position.current <= position.stop_loss

        return position.current >= position.stop_loss

    def close_position(self, ticket, price=None, reason="MANUAL",
                       respect_stop=True, position_uid=None,
                       closed_by=UNKNOWN_CLOSER, closed_via=None):
        """
        Close one position.

        When no price is given the current price is used. A stop or
        target fill ignores slippage, since the order was resting at
        a known level rather than crossing the spread.

        `respect_stop` decides what happens when the stop is already
        breached. A stop is a promise about a price; closing at some
        other price because the market has since moved further against
        you breaks it silently. This happened for real: a BTC buy with
        a stop at 84,925.14 closed manually at 84,910.95, realising
        roughly $15 more loss than the stop existed to prevent.

        With the flag on, such a position fills at its stop and records
        itself as a stop-out, because that is what it effectively was.
        With it off the old behaviour is available for callers that
        genuinely want the live price.
        """
        # ---- SELECT BY UID, NOT BY TICKET ------------------------
        #
        # A ticket number has been reused, so it is not an identity.
        # When a uid is given it is authoritative and the ticket is
        # never consulted; when it is absent the ticket is resolved to a
        # uid first, and only then to a position - and if the number
        # matches a CLOSED record as well as an open one, the close is
        # refused rather than guessed.
        if position_uid:
            position = self._by_uid().get(position_uid)
        else:
            # A ticket is a LABEL now, not an identity. Resolve it to a
            # position only when exactly one OPEN position carries it.
            # Zero means the number is dead or ambiguous; more than one
            # means the collision we just made representable, and a
            # bare ticket is not enough to say which one was meant.
            matches = [p for p in self.open_positions()
                       if str(p.ticket) == str(ticket)]

            if len(matches) > 1:
                return {
                    "ok": False,
                    "error": (
                        "REFUSED: %d OPEN positions carry ticket %s, so the "
                        "number does not identify one. Close by "
                        "position_uid. Nothing was closed."
                        % (len(matches), ticket)
                    ),
                }

            position = matches[0] if matches else None

            if position is None:
                # Not open under that number. A closed record with the
                # same number is the collision case: refuse loudly.
                if any(str(r.get("ticket")) == str(ticket)
                       for r in (self.closed or [])):
                    return {
                        "ok": False,
                        "error": (
                            "REFUSED: ticket %s is not open, but a closed "
                            "record carries the same number. The ticket "
                            "counter is behind the ledger, so this number "
                            "is ambiguous. Nothing was closed." % ticket
                        ),
                    }
                position = None

        if position is None or position.closed:
            return None

        if price is None:
            price = position.current

        if respect_stop and self.breached_stop(position):
            # A stop that is already breached wins over the requested
            # reason, and `closed_by` follows it to BOT: the protective
            # order is what filled, not the caller.
            return self._close(
                position, position.stop_loss, "STOP",
                slip=False, closed_by=BOT, closed_via=closed_via,
            )

        return self._close(position, price, reason, slip=True,
                           closed_by=closed_by, closed_via=closed_via)

    def close_all(self, price_map=None, reason="CLOSE ALL",
                  respect_stop=True, closed_by=OPERATOR,
                  closed_via=None):
        results = []

        for position in list(self.open_positions()):
            price = (price_map or {}).get(position.canonical)

            # Selected by UID, not by ticket. close_all is the one
            # remaining path that resolved a close by number, and a
            # number that once named two trades is exactly how a close
            # ended up written against the wrong position.
            record = self.close_position(
                position.ticket, price, reason,
                respect_stop=respect_stop,
                position_uid=position.position_uid,
                closed_by=closed_by,
                closed_via=closed_via,
            )

            if record:
                results.append(record)

        return results

    # -------------------------------------------------------
    # RESET
    # -------------------------------------------------------

    def reset(self, balance=None):
        """
        Clear the account.

        The snapshot is cleared too. Leaving a snapshot on disk after a
        reset would resurrect the old balance and positions on the next
        boot, which is the single worst outcome this module could have:
        a user who pressed "reset everything" would find their history
        back with no indication why.
        """
        self.balance = (
            balance if balance is not None else self.starting_balance
        )
        self.positions.clear()
        self.closed.clear()
        self._tickets = itertools.count(1000001)
        self._high_water = 1000001

        self._changed()

        # The book these lines described is gone, and ticket numbers
        # restart at 1000001. Leaving the log behind would describe a
        # different trade on the same number.
        self._record_trade("RESET")

        return True


# ============================================================
# SINGLETON
# ============================================================

_broker = PaperBroker(governed=True)

# The singleton is governed; ad-hoc brokers are not.
#
# This is the account the scanner trades and the autopilot reports on,
# and it is the one the daily loss ceiling, the consecutive-loss halt,
# the position count and the daily trade count exist to protect.
#
# Nothing was consulting it. core/signals.py called
# record_trade_opened() after opening, which is the bookkeeping half of
# the governor and none of the gating half: the daily loss ceiling, the
# consecutive-loss halt and the daily trade count were never evaluated
# before a position was created, on any code path. The position count
# was checked in scanner.py and paper/simulator.py, but against
# config.MAX_OPEN_POSITIONS directly rather than through the governor,
# so it was the only gate that happened to be enforced, and only in
# those two callers.

# Wire persistence into the broker. Every mutation now announces
# itself and the snapshot follows.
#
# The import is local because persistence imports PaperPosition back
# from this module; a module-level import here would be circular.
def _persist():
    try:
        from paper import persistence

        persistence.save(_broker)

    except Exception:
        # Never let a storage problem reach a trade.
        pass


_broker.on_change = _persist


def get_broker():
    return _broker


def reset_broker(balance=None):
    return _broker.reset(balance)
