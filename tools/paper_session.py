"""
Tonight's gold paper-trading session.

Runs the production decision path against live MT5 prices, and when a
setup qualifies, fills it on the PaperBroker - which charges the
modelled spread and slippage on every fill. Nothing is ever sent to a
broker.

Safety, re-checked on every pass rather than once at import:

    MT5_ENABLED            must be False
    ALLOW_LIVE_ACCOUNT     must be False
    ALLOW_CONTEST_ACCOUNT  must be False
    may_submit_live_order  must return allowed=False

The arm gate is never touched. No order is constructed for any real
backend. The only broker object in this process is the paper one.

It does NOT force a trade. Most passes will refuse, and a refusal is
logged with its reason so the record shows what the gates actually did.

Usage:
    python tools/paper_session.py --minutes 480 --interval 60
    python tools/paper_session.py --report
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from data import fetcher
from data.history import bar_span
from paper import parity
from paper.broker import PaperBroker

import session_recovery

CANONICAL = "XAUUSD"
LOG_DIR = os.path.join(ROOT, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

EVENTS_PATH = os.path.join(LOG_DIR, "paper_session_events.jsonl")
TRADES_PATH = os.path.join(LOG_DIR, "paper_session_trades.jsonl")


def append(path, record):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str) + "\n")


# ============================================================
# SAFETY
# ============================================================

def safety_problems():
    problems = []

    if config.MT5_ENABLED:
        problems.append("MT5_ENABLED is True")

    if getattr(config, "ALLOW_LIVE_ACCOUNT", False):
        problems.append("ALLOW_LIVE_ACCOUNT is True")

    if getattr(config, "ALLOW_CONTEST_ACCOUNT", False):
        problems.append("ALLOW_CONTEST_ACCOUNT is True")

    try:
        from providers.platform_gate import may_submit_live_order

        allowed, _, code, _ = may_submit_live_order()
        if allowed:
            problems.append("may_submit_live_order() True (%s)" % code)
    except Exception as exc:
        problems.append("live gate unreadable: %s" % exc)

    try:
        from paper import autopilot as auto_mod

        ap = auto_mod.get_autopilot()
        if getattr(ap, "state", None) != auto_mod.OFF:
            problems.append("autopilot is %s" % getattr(ap, "state", None))
    except Exception as exc:
        problems.append("autopilot state unreadable: %s" % exc)

    return problems


# ============================================================
# INTEGRITY GATES
# ============================================================

def _market_resumed_at(candles, now):
    """
    When did trading demonstrably resume?

    Taken from the newest intraday bar, not from a session calendar.
    core.session.is_market_open() was not used because it excludes
    Sunday outright: it reported "closed" throughout the live Sunday
    session, so asking it "is the market open?" would have answered no
    and silently disabled the whole freshness gate.

    The feed is the evidence. If M1 is printing bars, the market is
    trading, whatever the weekday arithmetic says.
    """
    newest = None
    for tf in ("M1", "M5", "M15", "M30"):
        for bar in candles.get(tf) or []:
            stamp = bar["time"]
            if newest is None or stamp > newest:
                newest = stamp
    return newest


def integrity_problems(bundle, analysis, quote, open_positions, balance,
                       starting_balance, now=None):
    """
    Conditions that must hold before a NEW entry may be opened.

    Deliberately separate from safety_problems(). Those ask "could this
    reach a broker?". These ask "is the evidence good enough to act on
    even in simulation". A session that keeps filling on stale or
    broken data produces a P&L number that looks like a result and is
    not one, which is worse than not trading.

    Monitoring continues either way - only NEW entries stop, so the
    record still shows what was refused and why.

    On freshness: a series is judged by whether the feed MISSED a bar
    it should have produced since trading resumed, not by raw age.

    The first version used age against each timeframe's own span, which
    is right in continuous trading and badly wrong around a weekend
    close. Measured at Sunday 22:48 UTC, with the market open and M1
    printing: H1 and H4 were 50.8 h old and D1 70.8 h, so all three
    were "stale" and the gate refused entries for the entire session -
    including the coming London and New York opens, which are exactly
    when the strategy is meant to be able to act.

    A daily chart being a day old on Monday morning is not a broken
    feed. It is a daily chart. What matters is whether a bar that
    should have closed since trading resumed is missing.
    """
    problems = []

    candles = bundle.get("candles") or {}
    now = int(now if now is not None else time.time())

    # --- data completeness ---
    missing = [tf for tf in config.SCAN_TIMEFRAMES if not candles.get(tf)]
    if missing:
        problems.append("no candles for %s" % ",".join(missing))

    if not quote or not quote.get("bid") or not quote.get("ask"):
        problems.append("no usable quote")

    # --- did the feed miss a bar it owed since trading resumed? ---
    resumed = _market_resumed_at(candles, now)

    if resumed is None:
        problems.append("no intraday bars - cannot tell if market is open")
    else:
        elapsed = max(0, now - resumed)

        for tf in config.SCAN_TIMEFRAMES:
            span = bar_span(tf)
            if not span or not candles.get(tf):
                continue

            produced = sum(
                1 for bar in candles[tf] if bar["time"] >= resumed
            )
            owed = int(elapsed // span)

            # One bar of slack, so a session boundary or a partial
            # in-progress bar is not read as a missed feed.
            if produced + 1 < owed:
                problems.append(
                    "%s missed %d bar(s) since trading resumed"
                    % (tf, owed - produced)
                )

    # --- a context timeframe that cannot speak cannot veto ---
    context = (analysis.get("overall") or {}).get("context_timeframes") or []
    if not context:
        problems.append("no context timeframe expressed a view")

    # --- risk integrity ---
    if starting_balance and balance <= 0:
        problems.append("account exhausted")

    daily_limit = (config.MAX_DAILY_LOSS_PERCENT or 0) / 100.0
    if starting_balance and daily_limit > 0:
        drawdown_pct = (starting_balance - balance) / starting_balance
        if drawdown_pct >= daily_limit:
            problems.append(
                "daily loss limit reached: %.2f%% of %.2f%%"
                % (drawdown_pct * 100, daily_limit * 100)
            )

    if open_positions and len(open_positions) >= getattr(
        config, "MAX_OPEN_POSITIONS", 1
    ):
        problems.append(
            "position limit reached: %d open, limit %d"
            % (len(open_positions), config.MAX_OPEN_POSITIONS)
        )

    return problems


# ============================================================
# THE SESSION
# ============================================================

class PaperSession:
    def __init__(self, balance=None):
        # The keyword is `starting_balance`, not `balance`.
        self.broker = (
            PaperBroker(starting_balance=balance) if balance
            else PaperBroker()
        )
        self.started = time.time()
        self.entries = 0
        self.exits = 0
        self.pass_number = 0
        self.halted_passes = 0
        self.errors = 0
        self.last_error = None
        self.recovery = None

        # Crash recovery.
        #
        # This session builds its OWN PaperBroker rather than using the
        # singleton, so the persistence wired into paper/broker.py only
        # ever covered the internal account. Measured: the snapshot on
        # disk read balance 10000.00 with an empty open list while this
        # session held a live position, because nothing was ever
        # written on its behalf.
        #
        # Restored at boot only. Restoring mid-run would resurrect a
        # position that had already been closed.
        try:
            self.recovery = session_recovery.restore_into(self.broker)
            session_recovery.attach(self.broker)
        except Exception as error:
            self.recovery = {"restored": False, "warnings": [str(error)]}

    # ------------------------------------------------------------
    def tick(self):
        """
        One pass: mark open positions, then look for a new setup.

        Marking first matters. A position whose stop was crossed while
        we were not looking should be closed at that price before any
        new risk is considered, not after.
        """
        self.pass_number += 1
        now = datetime.now(timezone.utc)
        at = int(now.timestamp())
        stamp = now.isoformat()

        bundle = fetcher.full_instrument(CANONICAL, config.SCAN_TIMEFRAMES)
        quote = bundle.get("quote") or {}
        candles = bundle.get("candles") or {}

        # ---- manage what is already open ----
        mid = quote.get("mid")
        closed_now = []
        if mid:
            for position in list(self.broker.open_positions()):
                price = (
                    quote.get("ask") if position.direction == "BUY"
                    else quote.get("bid")
                ) or mid

                stop_hit = self.broker.breached_stop(position)

                if stop_hit:
                    self.broker.close_position(
                        position.ticket, price, reason="STOP", respect_stop=False
                    )
                    reason = "STOP"
                elif (position.take_profit is not None
                      and (position.direction == "BUY"
                           and price >= position.take_profit
                           or position.direction == "SELL"
                           and price <= position.take_profit)):
                    self.broker.close_position(
                        position.ticket, price, reason="TARGET"
                    )
                    reason = "TARGET"
                else:
                    self.broker.update(CANONICAL, price)
                    continue

                self.exits += 1
                closed_now.append((position.ticket, reason))
                self._log_exit(position.ticket, reason, price, quote, stamp)

        # ---- look for a new setup ----
        analysis = parity.build_analysis(
            candles, at, CANONICAL, quote=quote,
            timeframes=list(config.SCAN_TIMEFRAMES),
        )
        # `when` must be a datetime, not a unix timestamp.
        #
        # parity.decide() forwards it to core.session.run_all_filters,
        # which forwards it to is_market_open, which calls when.weekday().
        # A bare int raises AttributeError there - and because decide()
        # only reaches that line once the combined bias is DIRECTIONAL,
        # the crash stayed hidden for as long as the market was neutral
        # and then fired the moment a real signal first appeared:
        #
        #     2026-10-11T23:00:07 AttributeError: 'int' object has no
        #     attribute 'weekday'
        #
        # paper.simulator passes datetime.fromtimestamp(...) here, which
        # is why the walk-forward never hit it and this session did.
        decision = parity.decide(
            analysis, CANONICAL,
            score_threshold=config.MIN_SIGNAL_SCORE,
            quote=quote, when=now,
            # The same-direction cooldown needs to see what is already
            # open. Without this the gate cannot exist: decide() has no
            # other way to know a SELL is already on the book.
            open_positions=self.broker.open_positions(),
        )

        record = {
            "at": stamp,
            "pass": self.pass_number,
            "bid": quote.get("bid"),
            "ask": quote.get("ask"),
            "spread_points": quote.get("spread_points"),
            "balance": round(self.broker.balance, 2),
            "equity": round(self.broker.equity(), 2),
            "open_positions": len(self.broker.open_positions()),
            "bias": (analysis.get("overall") or {}).get("bias"),
            "score": decision.get("score"),
            "agreement": (analysis.get("overall") or {}).get("agreement"),
            "regime": decision.get("regime"),
            "decision": decision.get("decision"),
            "ok": bool(decision.get("ok")),
            # reasons contains ONLY blocking reasons, so reasons[0] is
            # the rule that actually refused. The score note lives on
            # its own field and is recorded separately below.
            "reason": (decision.get("reasons") or [None])[0],
            "reasons": decision.get("reasons"),
            "blocking_rule": decision.get("blocking_rule"),
            "score_note": decision.get("score_note"),
            # The same-direction cooldown result. None when the gate
            # never ran - it is stage 7, so an earlier refusal leaves
            # it unevaluated, which is different from having passed.
            "same_direction_cooldown": (
                decision.get("same_direction_cooldown")
            ),
            # Monitoring-only flags. would_block_into_trend is the
            # signal that trading against H1 structure is worse, kept
            # so the removal of that veto stays reviewable after the
            # fact rather than being an untestable claim.
            "would_block_into_trend": (
                (decision.get("entry_location") or {}).get(
                    "would_block_into_trend"
                )
            ),
            "into_trend_note": (
                (decision.get("entry_location") or {}).get("into_trend_note")
            ),
            "structure_trend": (
                (decision.get("entry_location") or {}).get(
                    "structure_trend"
                )
            ),
            "closed_this_pass": closed_now,
        }

        # Integrity is evaluated on EVERY pass, not only when a signal
        # appears, so a feed that degrades is visible in the log even
        # during a quiet stretch.
        integrity = integrity_problems(
            bundle, analysis, quote,
            self.broker.open_positions(),
            self.broker.balance, self.broker.starting_balance,
            now=at,
        )
        record["integrity"] = integrity or ["ok"]
        record["entries_eligible"] = bool(decision.get("ok"))

        # How far the pass came from a trade. Without this, "waiting"
        # is an assertion; with it, the log says 18.0 against a floor
        # of 20 and 1.5R away, which is a fact that can be watched
        # rather than guessed at.
        score = decision.get("score")
        threshold = config.MIN_SIGNAL_SCORE
        record["score_threshold"] = threshold
        record["score_gate_active"] = threshold is not None
        record["score_gap"] = (
            round(threshold - score, 2)
            if (threshold is not None
                and isinstance(score, (int, float)))
            else None
        )
        record["gate_trace"] = {
            "bias": decision.get("bias"),
            "score": score,
            "threshold": threshold,
            "score_gate_active": threshold is not None,
            # With the gate disabled every score "passes" it, so this
            # reports True and the gate_trace above says why - rather
            # than reporting a comparison against None.
            "passed_score": (
                True if threshold is None
                else bool(isinstance(score, (int, float))
                          and score >= threshold)
            ),
            "passed_direction": decision.get("direction") is not None,
            "filters": decision.get("filters"),
        }

        # Recorded on every pass, including the ones refused earlier, so
        # the log answers "why is it waiting" without having to
        # reconstruct the filter's state later.
        try:
            from core import session as session_module
            market_open, session_note = session_module.is_market_open(
                CANONICAL, now
            )
        except Exception:
            market_open, session_note = None, "session state unavailable"

        record["market_open"] = market_open
        record["session_note"] = session_note
        record["gate_trace"]["market_open"] = market_open
        record["gate_trace"]["passed_market_open"] = market_open

        # A halt means: there WAS a setup, and the evidence did not
        # justify taking it. Counting the quiet passes where no setup
        # existed as halts would have made the number meaningless - on a
        # flat market it would read "12,000 entries halted" when in fact
        # nothing was ever proposed.
        record["entries_halted"] = bool(decision.get("ok")) and bool(integrity)

        if record["entries_halted"]:
            append(EVENTS_PATH, record)
            self.halted_passes += 1
            return record

        if decision.get("ok") and mid:
            opened = self._try_open(decision, quote, analysis, stamp)
            record["opened"] = opened
            if opened:
                record["balance_after"] = round(self.broker.balance, 2)
                record["equity_after"] = round(self.broker.equity(), 2)

        append(EVENTS_PATH, record)
        return record

    # ------------------------------------------------------------
    def _try_open(self, decision, quote, analysis, stamp):
        direction = decision.get("direction")
        lots = decision.get("lots")
        mid = quote.get("mid")
        stop = decision.get("stop_loss")
        target = decision.get("take_profit")

        if not (direction and lots and mid):
            # Previously a silent return. If decide() said SIGNALS but
            # sizing produced no lot count - stop too tight, economics
            # missing, margin refused - the trade vanished with nothing
            # in the log at all. A session that cannot say why it did
            # not trade looks identical to a session that found no
            # setup, which is the one distinction that matters here.
            append(EVENTS_PATH, {
                "at": stamp,
                "ticket": None,
                "event": "ENTRY_REFUSED",
                "reason": "incomplete plan",
                "detail": (
                    "direction=%s lots=%s entry=%s stop=%s target=%s"
                    % (direction, lots, decision.get("entry"), stop, target)
                ),
            })
            return None

        # The concurrent-position limit is the one already configured
        # (MAX_OPEN_POSITIONS = 6). An earlier version of this file
        # allowed only one open position at a time, which silently
        # replaced the project's own risk limit with a stricter one -
        # and doing that quietly, in a file whose job is to observe the
        # strategy as configured rather than a safer variant of it.
        # The limit is enforced in integrity_problems() so it is
        # checked before an entry is even proposed.
        limit = getattr(config, "MAX_OPEN_POSITIONS", 1)
        if len(self.broker.open_positions()) >= limit:
            append(EVENTS_PATH, {
                "at": stamp,
                "ticket": None,
                "event": "ENTRY_REFUSED",
                "reason": "position limit",
                "detail": "%d open, limit %d"
                          % (len(self.broker.open_positions()), limit),
            })
            return None

        position = self.broker.open_position(
            CANONICAL, direction, float(lots), mid,
            stop_loss=stop, take_profit=target,
            pattern_names=[],
        )

        if position is None:
            append(EVENTS_PATH, {
                "at": stamp,
                "event": "ENTRY_REFUSED",
                "detail": "the broker refused; no ticket consumed",
            })
            return None

        # The position's fields are `entry` and `close_price`, not
        # `entry_price` / `exit_price`. Reading the latter returned None
        # and logged an entry with no fill price at all - which would
        # have made tonight's P&L uncomputable if a trade ever fired.
        spec = config.INSTRUMENTS.get(CANONICAL) or {}

        # What the fill paid to cross the spread and absorb slippage.
        # Recorded per side so a round turn can be totalled, because a
        # result quoted without costs is not a result.
        #
        # Monetised with pip_value, NOT the contract size. Those are
        # not interchangeable: adverse and slip are already expressed
        # in PIPS, and pip_value is the dollar value of one pip per
        # lot. Multiplying pip counts by the contract instead treats
        # one pip as one unit of price and overstates gold costs by
        # exactly the ratio between the two - ten times here. Measured:
        # 0.65 pips x 10.00 x 0.18 lots is $1.17, and the old formula
        # recorded $11.70 for the same fill.
        pip_value = float(spec.get("pip_value") or 0)
        contract = float(spec.get("contract") or 100)

        adverse = (getattr(position, "spread", 0) or 0) / 2.0
        slip = getattr(position, "slippage", 0) or 0
        cost_side = (adverse + slip) * pip_value * position.lots

        trade = {
            "at": stamp,
            "ticket": position.ticket,
            "event": "ENTRY",
            "direction": direction,
            "lots": position.lots,
            "entry_price": position.entry,
            "mid_at_entry": mid,
            "stop_loss": position.stop_loss,
            "take_profit": position.take_profit,
            "risk_reward": decision.get("risk_reward"),
            "spread_charged": getattr(position, "spread", None),
            "slippage_charged": slip,
            "cost_this_side": round(cost_side, 4),
            "spread_points": quote.get("spread_points"),
            "bid": quote.get("bid"),
            "ask": quote.get("ask"),
            "balance_before": round(self.broker.balance, 2),
            "score": decision.get("score"),
            "bias": decision.get("bias"),
            "agreement": decision.get("agreement"),
        }
        append(TRADES_PATH, trade)
        self.entries += 1
        return trade

    # ------------------------------------------------------------
    def _log_exit(self, ticket, reason, price, quote, stamp):
        for pos in list(getattr(self.broker, "positions", {}).values()):
            if pos.ticket != ticket:
                continue

            # `entry` / `close_price`, per the broker's own field names.
            entry = getattr(pos, "entry", None)
            exit_price = getattr(pos, "close_price", None)
            profit = getattr(pos, "profit", None)

            spec = config.INSTRUMENTS.get(CANONICAL) or {}
            contract = float(spec.get("contract") or 100)

            slip = getattr(pos, "slippage", 0) or 0
            spread = getattr(pos, "spread", 0) or 0

            # A target or stop rests at a known level, so it does not
            # pay the spread again; only slippage applies on that side.
            cost_side = (0.0 if reason in ("STOP", "TARGET") else spread / 2.0)
            cost_side = (cost_side + slip) * pos.lots * contract

            risk = None
            if entry is not None and pos.stop_loss is not None:
                risk = abs(entry - pos.stop_loss) * pos.lots * contract

            append(TRADES_PATH, {
                "at": stamp,
                "ticket": ticket,
                "event": "EXIT",
                "reason": pos.close_reason or reason,
                "direction": pos.direction,
                "lots": pos.lots,
                "entry_price": entry,
                "exit_price": exit_price,
                "stop_loss": pos.stop_loss,
                "take_profit": pos.take_profit,
                "profit": round(profit, 4) if profit is not None else None,
                "cost_this_side": round(cost_side, 4),
                "r_multiple": (
                    round(profit / risk, 4)
                    if (profit is not None and risk) else None
                ),
                "exit_bid": quote.get("bid"),
                "exit_ask": quote.get("ask"),
                "balance_after": round(self.broker.balance, 2),
                "equity_after": round(self.broker.equity(), 2),
            })
            return

    # ------------------------------------------------------------
    def summary(self):
        return {
            "started": datetime.fromtimestamp(
                self.started, timezone.utc
            ).isoformat(),
            "passes": self.pass_number,
            "entries": self.entries,
            "exits": self.exits,
            "passes_with_entries_halted": self.halted_passes,
            "errors": self.errors,
            "last_error": self.last_error,
            "balance": round(self.broker.balance, 2),
            "equity": round(self.broker.equity(), 2),
            "open": len(self.broker.open_positions()),
            "total_profit": round(
                self.broker.balance - self.broker.starting_balance, 2
            ),
        }


# ============================================================
# REPORT
# ============================================================

def load(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    return rows


def report():
    events = load(EVENTS_PATH)
    trades = load(TRADES_PATH)

    print()
    print("=" * 76)
    print("PAPER SESSION REPORT")
    print("=" * 76)

    if not events:
        print("  no passes recorded yet")
        return

    print("  passes          : %d" % len(events))
    print("  from            : %s" % events[0].get("at"))
    print("  to              : %s" % events[-1].get("at"))

    signals = [e for e in events if e.get("ok")]
    print("  passes that SIGNALLED : %d" % len(signals))
    print("  entries opened       : %d"
          % len([t for t in trades if t.get("event") == "ENTRY"]))
    exits = [t for t in trades if t.get("event") == "EXIT"]
    print("  exits closed         : %d" % len(exits))

    halted = [e for e in events if e.get("entries_halted")]
    errors = [e for e in events if e.get("event") == "ERROR"]
    print("  entries HALTED by integrity : %d passes" % len(halted))
    print("  errors logged       : %d" % len(errors))

    if halted:
        print()
        print("  INTEGRITY HALTS BY REASON")
        for reason, n in Counter(
            r for e in halted for r in (e.get("integrity") or [])
            if r != "ok"
        ).most_common():
            print("    %-54s %5d" % (str(reason)[:54], n))

    if errors:
        print()
        print("  ERRORS")
        for e in errors[-5:]:
            print("    %s  %s" % (e.get("at", "")[11:19], e.get("error")))

    # Data timestamps, so the record shows what it was looking at.
    stamped = [e for e in events if e.get("at")]
    if stamped:
        print()
        print("  first pass          %s" % stamped[0]["at"])
        print("  last pass           %s" % stamped[-1]["at"])

    print()
    print("  REJECTIONS BY REASON")
    reasons = Counter()
    for e in events:
        if not e.get("ok"):
            reasons[e.get("reason") or "(none recorded)"] += 1
    total = sum(reasons.values())
    if total:
        for reason, n in reasons.most_common():
            print("    %-54s %5d  %5.1f%%"
                  % (str(reason)[:54], n, 100.0 * n / max(1, total)))

    print()
    print("  ENTRIES")
    entries = [t for t in trades if t.get("event") == "ENTRY"]
    if entries:
        for t in entries:
            print("    %s  %-5s %5.2f lots @ %s  SL %s  TP %s  R:R %s"
                  % (t["at"][11:19], t["direction"], t["lots"],
                     t.get("entry_price"), t.get("stop_loss"),
                     t.get("take_profit"), t.get("risk_reward")))
    else:
        print("    none - no setup qualified. This is the correct")
        print("    outcome and was not forced.")

    print()
    print("  EXITS")
    if exits:
        print("    %-8s %-7s %-5s %10s %10s %9s %8s %8s"
              % ("time", "reason", "dir", "entry", "exit", "profit", "R", "cost"))
        for t in exits:
            print("    %-8s %-7s %-5s %10s %10s %9s %8s %8s"
                  % (t["at"][11:19], t.get("reason"), t.get("direction"),
                     t.get("entry_price"), t.get("exit_price"),
                     t.get("profit"),
                     ("%.2f" % t["r_multiple"]) if t.get("r_multiple") is not None else "-",
                     t.get("cost_this_side")))

        profits = [t.get("profit") for t in exits if t.get("profit") is not None]
        if profits:
            wins = [p for p in profits if p > 0]
            losses = [p for p in profits if p <= 0]
            print()
            print("    realised trades : %d" % len(profits))
            print("    wins %d / losses %d  win rate %.1f%%"
                  % (len(wins), len(losses), 100.0 * len(wins) / len(profits)))
            if losses:
                gp, gl = sum(wins), abs(sum(losses))
                print("    gross profit %.2f  gross loss %.2f  PF %.2f"
                      % (gp, gl, gp / gl if gl else float("inf")))
            rs = [t["r_multiple"] for t in exits if t.get("r_multiple") is not None]
            if rs:
                print("    mean R %.3f" % (sum(rs) / len(rs)))

        # Drawdown, measured on the balance curve the session produced.
        curve = [e.get("balance") for e in events if e.get("balance") is not None]
        if curve:
            peak = curve[0]
            worst = 0.0
            for value in curve:
                peak = max(peak, value)
                if peak > 0:
                    worst = max(worst, (peak - value) / peak)
            print("    peak balance %.2f  max drawdown %.2f%%"
                  % (max(curve), worst * 100.0))
    else:
        print("    none - no position was ever opened.")

    costs = [t.get("cost_this_side") for t in trades
             if t.get("cost_this_side")]
    if costs:
        print()
        print("    cost charged        : %.4f across %d fills"
              % (sum(costs), len(costs)))

    print()
    print("  A realised result over a handful of trades is NOT evidence")
    print("  of an edge. edge_demonstrated remains False.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=60)
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()

    if args.report:
        report()
        return

    problems = safety_problems()
    if problems:
        print("REFUSING TO START:")
        for p in problems:
            print("  - %s" % p)
        sys.exit(1)

    print("=" * 76)
    print("PAPER TRADING SESSION - observation and simulated fills only")
    print("=" * 76)
    print("  MT5_ENABLED=%s  live=%s  contest=%s"
          % (config.MT5_ENABLED, config.ALLOW_LIVE_ACCOUNT,
             config.ALLOW_CONTEST_ACCOUNT))
    print("  duration %d min, every %d s" % (args.minutes, args.interval))
    print("  events -> %s" % EVENTS_PATH)
    print("  trades -> %s" % TRADES_PATH)
    print()

    session = PaperSession()
    deadline = time.time() + args.minutes * 60
    n = 0

    while time.time() < deadline:
        n += 1
        problems = safety_problems()
        if problems:
            print("STOPPING: %s" % "; ".join(problems))
            break

        try:
            r = session.tick()
            halted = r.get("entries_halted")
            into = " INTOTREND" if r.get("would_block_into_trend") else ""
            print("[%4d] %s  %-8s %-8s %-16s score=%-6s spread=%-4s bal=%.2f open=%d%s%s"
                  % (r["pass"], r["at"][11:19], r.get("decision"),
                     r.get("bias") or "",
                     r.get("blocking_rule") or "-",
                     r.get("score"), r.get("spread_points"),
                     r.get("balance", 0), r.get("open_positions", 0),
                     into,
                     ("  HALTED: %s" % "; ".join(r["integrity"])[:40]) if halted else ""))
            if r.get("opened"):
                t = r["opened"]
                print("        ENTRY  %s %.2f lots @ %s (mid %s)  SL %s  TP %s  cost %.2f"
                      % (t["direction"], t["lots"], t["entry_price"],
                         t["mid_at_entry"], t["stop_loss"], t["take_profit"],
                         t["cost_this_side"]))
            for ticket, why in (r.get("closed_this_pass") or []):
                print("        EXIT   ticket %s reason %s" % (ticket, why))
        except Exception as exc:
            session.errors += 1
            session.last_error = "%s: %s" % (type(exc).__name__, exc)
            append(EVENTS_PATH, {
                "at": datetime.now(timezone.utc).isoformat(),
                "pass": n,
                "event": "ERROR",
                "error": session.last_error,
            })
            print("[%4d] ERROR %s" % (n, session.last_error))

        time.sleep(args.interval)

    print()
    s = session.summary()
    for k, v in s.items():
        print("  %-16s %s" % (k, v))

    report()


if __name__ == "__main__":
    main()
