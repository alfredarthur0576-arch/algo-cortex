"""
Scanner
=======

The loop that ties everything together.

One pass:
  1. Analyse every enabled instrument
  2. Ask Gemini for a second opinion on anything interesting
  3. Log every signal, taken or not
  4. Open paper positions if armed and every gate passes
  5. Mark positions to market

Runs in a daemon thread so the dashboard stays responsive.

Why signals are logged before they are acted on
-----------------------------------------------
The old CSV log in the previous project was almost all WAIT with no
explanation attached, which made it useless for working out whether
the filters were too strict or the strategy had no edge. Here every
signal is stored with its score, its patterns, and the specific
reason it was or was not taken.
"""

import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

import config
from analysis import analyse_instrument
from ai import analyst as ai_analyst
from core import signals as signal_engine
from core import session as session_filters
from core import ranking
from paper import journal
from risk.basket import get_manager as get_basket_manager
from paper.autopilot import get_autopilot
from paper.broker import BOT, get_broker
from providers import resolver
from storage.db import get_db
from execution.mt5_autopilot import get_route
from core import scan_decisions


# ============================================================
# LATENCY RECORD
# ============================================================

# What the scanner knows about its own timing, per instrument.
#
# This exists because "the scan takes five minutes" is not a useful
# thing to know on its own. What is useful is that one instrument
# decided on a quote 344 ms old and another decided on one 43 seconds
# old, and that the difference was not the market but the queue in
# front of it.
#
# Each entry records the whole journey of one instrument through one
# pass: the tick the broker published, when ALgO received it, how old
# it was by then, when the analysis began, how long it ran, when the
# decision was made, and the total latency from the broker's own
# timestamp to that decision.

_latency = {}
_latency_lock = __import__("threading").Lock()


def latency_report():
    """Per-instrument latency for the most recent pass."""
    with _latency_lock:
        return dict(_latency)


def latency_summary():
    """
    The headline numbers, for the status panel and for the audit.

    max_data_age_ms is the one that matters for trading: the oldest
    quote any decision in the pass was made on. If that climbs, a
    decision is being taken on a market that has already moved.
    """
    with _latency_lock:
        entries = list(_latency.values())

    if not entries:
        return {
            "instruments": 0,
            "max_data_age_ms": None,
            "max_tick_to_decision_ms": None,
            "median_total_ms": None,
        }

    def pick(key):
        return sorted(
            e[key] for e in entries if e.get(key) is not None
        )

    ages = pick("data_age_ms")
    latencies = pick("tick_to_decision_ms")
    totals = pick("total_ms")

    return {
        "instruments": len(entries),
        "max_data_age_ms": ages[-1] if ages else None,
        "max_tick_to_decision_ms": (
            latencies[-1] if latencies else None
        ),
        "median_total_ms": totals[len(totals) // 2] if totals else None,
    }


# ============================================================
# SHARED STATE, WARMED ONCE
# ============================================================

def _warm_shared_state():
    """
    Build the process-wide caches before the scan fans out.

    The learned pattern weights and the runtime tuning table are
    module-level and lazily built. Left alone, nine workers arriving
    at an empty cache together all decide to build it, so the work
    happens nine times at once on the same inputs - wasteful, and a
    chance for two workers to disagree about a value mid-trade.

    Building them once, here, before any worker starts, is cheaper
    and removes the race entirely.
    """
    try:
        from learning import patterns

        patterns.weights(force=False)
    except Exception:
        pass

    try:
        from core import tuning

        tuning.value_for("forex")
    except Exception:
        pass


# ============================================================
# CORRELATION / EXPOSURE PROTECTION
# ============================================================

# Track open positions by instrument group, so the bot does not fill
# the account with highly correlated bets (e.g. EURUSD + EURJPY + EURGBP
# all long at the same time).  The dashboard shows "open positions" and
# "exposure" so a human can see and override if desired.
#

# Mapping: canonical -> group, from the instrument spec.
INSTRUMENT_GROUP = {}
for k, v in config.INSTRUMENTS.items():
    INSTRUMENT_GROUP[k] = v.get("group", "other")


def _group_exposure(group, canonical_candidate):
    """
    Return the number of currently open positions in *group*,
    excluding *canonical_candidate* (so a new position in the same
    group is counted only after it is opened).
    """
    count = 0
    for pos in get_broker().open_positions():
        if INSTRUMENT_GROUP.get(pos.canonical) == group:
            count += 1
    return count


# The per-group concentration cap is a NAMED SAFETY gate.
#
# It used to be a bare `MAX_POSITIONS_PER_GROUP = 2` defined right here,
# with no name, no gate_policy entry, and no dashboard row. It refused a
# real trade on 2026-10-15 - the third concurrent gold position - and the
# only record was a sentence in `skipped`. A cap that cannot be named
# cannot be counted, classified, or grouped in a report, and it silently
# defeated the explorer's same-direction raise from 2 to 4 because
# metals is capped at 2 regardless.
#
# The VALUE now lives in config.py, next to the caps it constrains, and
# it is named. Kept at 2 by decision.
GROUP_CAP = "GROUP_CAP"

# Kept as a module attribute so existing importers of
# scanner.MAX_POSITIONS_PER_GROUP keep working. config.py is the single
# source of truth; this is an alias, not a second definition.
MAX_POSITIONS_PER_GROUP = config.MAX_POSITIONS_PER_GROUP


def may_open_with_exposure(canonical):
    """
    Return (allowed, reason).  allowed is False if opening a position
    in the same group would exceed config.MAX_POSITIONS_PER_GROUP.

    An instrument with no known group is refused rather than allowed
    through. Nothing in the current call path can produce one — the
    scanner iterates config.enabled_instruments() — so this branch is
    unreachable today. It exists because the alternative failure is
    silent: an unrecognised instrument would find no group, match no
    open positions, and sail past a cap that is supposed to account
    for every position the account holds. Refusing costs a trade that
    was never going to happen anyway; allowing costs an unaccounted
    position.
    """
    if not canonical:
        return False, (
            "GROUP_CAP: no instrument was supplied, so its exposure "
            "cannot be counted."
        )

    group = INSTRUMENT_GROUP.get(canonical)

    if not group:
        return False, (
            f"GROUP_CAP: {canonical} has no known group, so its "
            "exposure cannot be counted against the limit."
        )

    existing = _group_exposure(group, canonical)

    if existing >= config.MAX_POSITIONS_PER_GROUP:
        return False, (
            f"GROUP_CAP: group '{group}' already has {existing} open "
            f"position(s); maximum is "
            f"{config.MAX_POSITIONS_PER_GROUP}. Gold and silver are "
            f"both 'metals', so metals stays capped at "
            f"{config.MAX_POSITIONS_PER_GROUP} whatever the "
            f"same-direction cap allows."
        )

    return True, None


def record_group_cap_refusal(decisions, canonical, signal, reason):
    """
    Write a GROUP_CAP refusal onto the decision row, in the fields the
    dashboard and the gate reports actually read.

    It used to be written only to `skipped`, which is a sentence with
    no name in it. On 2026-10-15 this cap refused the third concurrent
    gold position and left nothing behind that could be counted,
    classified, or grouped by gate: a report cannot show a refusal it
    cannot name, and core/gate_policy.py had no entry to classify it
    against.

    `blocking_rule` and `gate_class` are set ONLY when the signal would
    otherwise have been tradeable. A signal already refused for another
    reason keeps that reason, because GROUP_CAP is moot when nothing was
    going to be opened anyway, and overwriting the real cause would
    hide it.

    The row's `blocking_rule` stays forwarded verbatim from the signal,
    which remains authoritative for every refusal the decision layer
    makes. This names the one refusal that happens after it said yes.
    """
    if not isinstance(decisions, dict) or canonical not in decisions:
        return False

    row = decisions.get(canonical) or {}
    already_refused = (row.get("decision") not in (None, "SIGNAL")
                       or bool(row.get("blocking_rule")))

    if already_refused:
        return False

    from core import gate_policy

    reasons = list(row.get("all_reasons") or []) + ([reason] if reason
                                                     else [])

    decisions[canonical] = dict(
        row,
        blocking_rule=GROUP_CAP,
        gate_class=gate_policy.classify(GROUP_CAP),
        skipped=reason,
        all_reasons=reasons,
        reasons=reasons,
    )

    if isinstance(signal, dict) and signal.get("decision") == "SIGNAL":
        signal["blocking_rule"] = GROUP_CAP
        signal["gate_class"] = gate_policy.classify(GROUP_CAP)

    return True


def _round_score(value):
    """A score for display, without the float-accumulator tail."""
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return value


# ============================================================
# AUTOMATIC P&L THRESHOLD CLOSE
# ============================================================

class Scanner:
    def __init__(self):
        self.running = False
        self.last_scan = None
        self.last_error = None
        self.scan_count = 0
        self.duration = None
        self.results = {}
        self.thread = None
        self._stop = False
        self._decisions = {}

        # In-flight AI reviews, and the ones that landed, so the
        # dashboard can show an opinion as arriving rather than as
        # being absent. Kept only as strong references to dead
        # threads, pruned each pass; a review that never returns is
        # worse than useless if it is also never forgotten.
        self._ai_threads = []
        self._ai_pending = {}

        # Local model commentary. Separate thread list and separate
        # pending map from the remote AI, so a slow local call cannot
        # be mistaken for a slow remote one and neither can cancel or
        # starve the other.
        self._local_ai_threads = []
        self._local_ai_pending = {}
        self._local_ai_scan = 0

        # The last basket take-profit verdict, for the dashboard.
        self._basket = None

        # Positions closed by a stop or target on the last pass.
        self._exits = 0

    # -------------------------------------------------------
    # LIFECYCLE
    # -------------------------------------------------------

    # -------------------------------------------------------
    # TWO-TIER LOOP STATE
    # -------------------------------------------------------
    #
    # The heartbeat and the full pass are deliberately separate. The
    # heartbeat is cheap and runs every SCAN_INTERVAL_SECONDS; the
    # full pass pulls history and runs the multi-timeframe analysis,
    # and runs only when the heartbeat sees movement or the
    # SCAN_HEAVY_MIN_INTERVAL_SECONDS floor has passed.
    #
    # `_in_scan` is the overlap guard. The loop is sequential so it
    # cannot re-enter itself, but the flag is set explicitly so the
    # dashboard reports whether a pass is genuinely in progress rather
    # than inferring it.
    _in_scan = False
    last_tick = None
    missed_intervals = 0

    # -------------------------------------------------------
    # START / STOP
    # -------------------------------------------------------

    def start(self, interval=None):
        """Start scanning in the background."""
        import threading

        if self.running:
            return False, "The scanner is already running."

        self.running = True
        self._stop = False

        if interval is None:
            interval = config.SCAN_INTERVAL_SECONDS

        self.thread = threading.Thread(
            target=self._loop,
            args=(interval,),
            daemon=True,
            name="algo-cortex-scanner",
        )

        self.thread.start()

        return True, f"Scanner started, one pass every {interval}s."

    def stop(self):
        self._stop = True
        self.running = False

        return True, "Scanner stopping."

    def _loop(self, interval):
        # Resolve providers once before the first pass.
        try:
            resolver.resolve()
        except Exception:
            pass

        time.sleep(1)

        last_heavy = 0.0
        last_tick_time = None
        last_price = None
        seen_ticks = 0
        missed = 0

        while not self._stop:
            started = time.time()

            try:
                # ---- cheap: is anything actually happening? ----
                # A single tick read. No history, no indicators, no
                # pattern scan. This is what runs every `interval`
                # seconds, and it has to stay that cheap or the change
                # to 3s is a change that hammers the terminal.
                moved, tick_price, tick_time = self._heartbeat(
                    last_tick_time, last_price
                )

                seen_ticks += 1

                if config.SCAN_TICK_LOG:
                    self._log_tick(
                        seen_ticks, tick_price, tick_time, moved,
                        started,
                    )

                # ---- expensive: only if something moved ----------
                due = (
                    (started - last_heavy)
                    >= config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
                )

                if moved or due:
                    # The overlap guard. The loop is sequential, so
                    # this cannot be re-entered from within itself -
                    # but the flag is what the dashboard reads to say
                    # honestly whether a pass is in progress, and it
                    # is set around the call rather than inferred.
                    if self._in_scan:
                        missed += 1
                    else:
                        self._in_scan = True
                        try:
                            self.scan_once()
                            last_heavy = started
                            missed = 0
                        finally:
                            self._in_scan = False

                self.missed_intervals = missed

            except Exception as error:
                self.last_error = {
                    "message": str(error),
                    "trace": traceback.format_exc(),
                    "time": time.time(),
                }

                # Reported to the dashboard as ERROR rather than left
                # for someone to notice in a log. A switch reading ON
                # while silently failing every pass is the worst state
                # this system can be in.
                try:
                    get_autopilot().record_error(error)

                except Exception:
                    pass

            # Wake detection: a loop iteration that returns far
            # later than its interval means the host slept (or
            # was frozen). Log the gap once and alert; entries
            # stay governed by the 300s H1 window, so nothing
            # stale can be placed after wake.
            _now_loop = time.time()
            _expected = started + interval
            _gap = _now_loop - _expected
            if _gap > float(getattr(
                    config, "WAKE_GAP_THRESHOLD_SECONDS", 300) or 300):
                try:
                    from core import practice_decision_log as _pdl_wake

                    _pdl_wake.append_decision({
                        "ts": _now_loop,
                        "decision": "host_asleep_gap",
                        "stage": "infrastructure",
                        "gate": "PRACTICE_INFRASTRUCTURE",
                        "reason": (
                            "Host asleep/frozen gap detected: loop "
                            "returned %.0fs late (last iteration "
                            "started %s). Missed H1 closes in the "
                            "gap are marked host asleep; no stale "
                            "entries (300s window rule kept)."
                            % (_gap, time.strftime(
                                "%Y-%m-%d %H:%M:%SZ",
                                time.gmtime(started)))),
                        "gap_seconds": round(_gap, 1),
                        "app_running": True,
                        "route_armed": bool(getattr(
                            self, "_route_armed_last", False)),
                        "mt5_connected": None,
                    })
                    from core.reliability import get_reliability

                    get_reliability().alert_health_once(
                        "host_sleep_gap",
                        "MiG host asleep/frozen gap: loop returned "
                        "%.0fs late. H1 closes in the gap were "
                        "missed (host asleep); no stale entries "
                        "will be placed (300s window kept)."
                        % _gap,
                        cooldown=3600)
                except Exception:
                    pass

            # Sleep in slices so stop() is responsive, and so a 3s
            # interval is quantised to something coarser.
            remaining = interval - (time.time() - started)

            while remaining > 0 and not self._stop:
                time.sleep(min(0.25, remaining))
                remaining = interval - (time.time() - started)

    # -------------------------------------------------------
    # THE CHEAP HALF
    # -------------------------------------------------------

    def _heartbeat(self, last_tick_time, last_price):
        """
        One tick read. Did price move, or has a bar closed?

        Returns (moved, price, tick_time). Reads one tick and nothing
        else - no candles, no indicators, no patterns. That is what
        makes a 3-second interval affordable; everything expensive is
        behind the decision this returns.
        """
        import MetaTrader5 as mt5

        # Gold is the instrument this system is pointed at, and the
        # heartbeat is a single symbol read - watching all of them
        # would be a scan by another name. config is the source of
        # truth rather than a list held on the scanner, which has no
        # instrument list of its own.
        canonical = "XAUUSD"

        symbol = self._symbol_for(canonical)

        # symbol_info_tick, NOT copy_ticks_from(symbol, 0, 1).
        #
        # copy_ticks_from takes a START time, and 0 means "the
        # beginning of history", so asking for one tick from there
        # returns the OLDEST tick the broker still holds. Measured on
        # live XAUUSDz it returned July 15th at 4053.048 while the
        # market was at 4185.938 - a 132-point gap, and a heartbeat
        # that would never see a move because the timestamp never
        # changed.
        tick = mt5.symbol_info_tick(symbol)

        if tick is None:
            return False, last_price, last_tick_time

        # Ticks carry bid and ask, not a mid. Deriving it is also the
        # honest comparison, since every downstream price in this
        # system is a mid.
        try:
            price = (float(tick.bid) + float(tick.ask)) / 2.0
            stamp = int(tick.time_msc // 1000)
        except (AttributeError, TypeError, ValueError):
            return False, last_price, last_tick_time

        moved = False

        if last_tick_time is None:
            moved = True                      # first reading
        elif stamp != last_tick_time:
            # A new print. Whether that matters is a size question.
            pip = (
                (config.INSTRUMENTS.get(canonical) or {}).get("pip")
                or 0.0001
            )
            threshold = config.SCAN_TICK_MOVE_PIPS * pip

            if last_price is None or abs(price - last_price) >= threshold:
                moved = True

        return moved, price, stamp

    def _heartbeat_ok(self):
        """Last heartbeat succeeded. Read by the dashboard."""
        return bool(self.last_tick and self.last_tick.get("px"))

    def _symbol_for(self, canonical):
        try:
            provider = resolver.get_provider_for(canonical)
            if provider and hasattr(provider, "broker_symbol"):
                return provider.broker_symbol(canonical)
        except Exception:
            pass

        return canonical

    def _log_tick(self, index, price, stamp, moved, at):
        """One line per heartbeat, so the cadence is verifiable."""
        line = {
            "t": round(at, 3),
            "i": index,
            "px": price,
            "tick": stamp,
            "moved": bool(moved),
        }

        try:
            from tools import scan_log
            scan_log.write(line)
        except Exception:
            pass

        self.last_tick = line

    # -------------------------------------------------------
    # CANDLE ARCHIVING (store stays fresh while MiG runs)
    # -------------------------------------------------------

    def _archive_candles(self, canonical, candles_by_timeframe):
        """
        Append freshly fetched closed bars to data/history.

        Append-only fast path on an in-memory per-series cursor
        (seeded once per process from disk), so a pass costs one
        small append per series instead of a full rewrite. Runs in
        the instrument's worker thread; each series is touched only
        by its own instrument's sequential passes. Never raises:
        archiving must not break a scan - failures are dropped
        here and the deep backfill remains the repair path.
        """
        if not candles_by_timeframe:
            return 0

        try:
            from data import history as history_store
        except Exception:
            return 0

        cursors = getattr(self, "_archive_cursors", None)
        if cursors is None:
            self._archive_cursors = cursors = {}

        added = 0

        for timeframe, rows in (candles_by_timeframe or {}).items():
            key = (canonical, timeframe)

            try:
                last = cursors.get(key)

                if last is None:
                    last = history_store.last_epoch(
                        canonical, timeframe) or 0

                fresh = [
                    r for r in (rows or [])
                    if int(r.get("time") or 0) > last
                ]

                if fresh:
                    added += history_store.append_rows(
                        canonical, timeframe, fresh)
                    cursors[key] = max(int(r["time"]) for r in fresh)
                else:
                    cursors[key] = last

            except Exception:
                continue

        return added

    # -------------------------------------------------------
    # ONE INSTRUMENT, IN FULL
    # -------------------------------------------------------

    def _analyse_one(self, canonical, resolution):
        """
        Everything one instrument needs, from quote to decision.

        Runs inside a worker thread, so it touches only its own
        instruments' data and its own return value. It writes
        nothing shared, opens nothing, and mutates no position.

        The quote is read here, at the moment this instrument's
        decision is being made, rather than fetched up front for all
        nine and handed out later. That is the whole point of the
        redesign: in a serial scan the last instrument decided on a
        quote the first instrument had already made stale, and the
        only way to avoid that was to either cache (wrong price) or
        go slow. Reading inside the worker means every decision is
        made on data that is current for that decision.

        The timestamp the broker published is captured before the
        read and again after the decision, so the record shows the
        age of the data the decision was actually made on.
        """
        entry = {
            "canonical": canonical,
            "symbol": None,
            "tick_msc": None,
            "quote_received": None,
            "data_age_ms": None,
            "analysis_start": None,
            "analysis_ms": None,
            "decision_at": None,
            "total_ms": None,
            "tick_to_decision_ms": None,
            "error": None,
        }

        started = time.time()

        try:
            # The quote this decision will act on, read now.
            provider = resolver.get_provider_for(canonical)

            quote = provider.quote(canonical) if provider else None

            received = time.time()

            entry["symbol"] = (quote or {}).get("symbol") or canonical
            entry["quote_received"] = received

            tick_msc = (quote or {}).get("time_msc") or 0

            if tick_msc:
                entry["tick_msc"] = tick_msc
                entry["data_age_ms"] = (
                    received - tick_msc / 1000.0
                ) * 1000.0

            # The analysis, which fetches its own candles for every
            # timeframe it needs, straight from the terminal.
            entry["analysis_start"] = time.time()

            stage = time.time()

            _archive = bool(
                getattr(config, "CANDLE_ARCHIVE_ENABLED", False))

            analysis = analyse_instrument(
                canonical, resolution, _return_candles=_archive)

            entry["analysis_ms"] = (time.time() - stage) * 1000.0

            if analysis.get("error"):
                entry["error"] = analysis["error"]
                entry["decision_at"] = time.time()

                return entry, {"error": analysis["error"]}

            if _archive:
                _raw_candles = analysis.pop(
                    "_candles_by_timeframe", None)

                if _raw_candles:
                    # Stash for the v2 shadow resolver (the
                    # analysis dict itself carries no candles;
                    # without this, resolution starved silently).
                    _stash = getattr(self, "_last_raw_candles", None)
                    if _stash is None:
                        self._last_raw_candles = _stash = {}
                    _stash[canonical] = _raw_candles
                    self._archive_candles(canonical, _raw_candles)

            signal = signal_engine.build_signal_plan(analysis)

            analysis["signal"] = signal

            decided = time.time()

            entry["decision_at"] = decided

            if tick_msc:
                entry["tick_to_decision_ms"] = (
                    decided - tick_msc / 1000.0
                ) * 1000.0

            return entry, {"analysis": analysis, "signal": signal}

        except Exception as error:
            entry["error"] = f"{type(error).__name__}: {error}"
            entry["decision_at"] = time.time()

            return entry, {
                "error": entry["error"],
                "traceback": traceback.format_exc(),
            }

        finally:
            entry["total_ms"] = (time.time() - started) * 1000.0

    # -------------------------------------------------------
    # THE PARALLEL PHASE
    # -------------------------------------------------------

    def _analyse_all(self, resolution, universe):
        """
        Analyse every instrument at once, and record the timing.

        The wall clock of this phase is bounded by the slowest single
        instrument rather than by their sum, which is the entire
        reason the scan got faster.
        """
        _warm_shared_state()

        collected = {}

        with _latency_lock:
            _latency.clear()

        workers = max(1, min(config.MAX_SCAN_WORKERS, len(universe)))

        if workers == 1 or len(universe) <= 1:
            # A single instrument has nothing to overlap with, and a
            # pool would only add a thread.
            for canonical in universe:
                if self._stop:
                    break

                entry, payload = self._analyse_one(
                    canonical, resolution
                )

                collected[canonical] = payload

                with _latency_lock:
                    _latency[canonical] = entry

            return collected

        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="scan"
        ) as pool:
            futures = {
                pool.submit(
                    self._analyse_one, canonical, resolution
                ): canonical
                for canonical in universe
            }

            for future in as_completed(futures):
                canonical = futures[future]

                try:
                    entry, payload = future.result()

                except Exception as error:
                    entry = {
                        "canonical": canonical,
                        "error": f"{type(error).__name__}: {error}",
                        "total_ms": None,
                    }
                    payload = {"error": entry["error"]}

                with _latency_lock:
                    _latency[canonical] = entry

                if self._stop:
                    # The pool is shut down on the way out of the
                    # with-block. Cancelling here would leave a
                    # half-finished worker holding a terminal read.
                    continue

                collected[canonical] = payload

        return collected

    # -------------------------------------------------------
    # THE AI REVIEW, OFF THE CRITICAL PATH
    # -------------------------------------------------------

    def _dispatch_ai(self, canonical, analysis):
        """
        Ask the AI without waiting for it.

        The review writes three annotation fields and decides
        nothing. It was costing sixteen seconds a call, serially,
        in front of every instrument behind it - 99% of the scan,
        for commentary. It is now dispatched and forgotten, and it
        lands in the record when it arrives.

        Failures are swallowed on purpose. A missing opinion must
        never be able to fail a scan, because the opinion was never
        load-bearing.
        """
        import threading

        def run():
            try:
                from ai import review

                outcome = review(analysis, analysis.get("quote"))

                self._ai_pending[canonical] = outcome

            except Exception:
                self._ai_pending[canonical] = None

        try:
            thread = threading.Thread(
                target=run,
                name=f"ai-{canonical}",
                daemon=True,
            )

            self._ai_threads.append(thread)
            thread.start()

        except Exception:
            # No thread means no review. Not a scan failure.
            pass

    def _dispatch_local_ai(self, canonical, analysis):
        """
        Ask the local model without waiting for it.

        The same shape as _dispatch_ai above, and for the same
        reasons: a language model on a two-core machine can take
        seconds, the scan must not wait behind it, and a failure must
        never reach the caller.

        It runs on its own daemon thread rather than competing with
        the remote review, because on this hardware the two would
        fight over the same cores and the local call - CPU-bound, with
        no network latency to hide behind - would cost the scan
        exactly the freshness the provenance gate then refuses on.

        LOCAL_AI_EVERY_N_SCANS throttles it further. A commentary that
        describes a state which has since changed is worse than none.

        Nothing here decides anything. The result lands in
        _local_ai_pending and is attached to an annotation, which is
        the only place it can go.
        """
        if not config.LOCAL_AI_ENABLED:
            return

        self._local_ai_scan += 1

        every = max(1, int(config.LOCAL_AI_EVERY_N_SCANS))

        if self._local_ai_scan % every:
            return

        import threading

        def run():
            try:
                from ai import local as local_ai

                outcome = local_ai.commentary(analysis)

                self._local_ai_pending[canonical] = outcome

            except Exception:
                # Same reasoning as above, and the same conclusion.
                # The model said nothing useful; the scan continues.
                self._local_ai_pending[canonical] = None

        try:
            thread = threading.Thread(
                target=run,
                name=f"local-ai-{canonical}",
                daemon=True,
            )

            self._local_ai_threads.append(thread)
            thread.start()

        except Exception:
            pass

    def _reap_ai(self):
        """
        Drop finished review threads and attach their opinions to the
        analyses they belong to, so the record the dashboard shows
        eventually matches what was asked.
        """
        import threading

        self._ai_threads = [
            t for t in self._ai_threads if t.is_alive()
        ]

        for canonical, opinion in list(self._ai_pending.items()):
            analysis = (self.results or {}).get(canonical)

            if analysis is not None:
                analysis["ai"] = opinion

        if not self._ai_threads:
            self._ai_pending = {}

        # The same for local commentary.
        self._local_ai_threads = [
            t for t in self._local_ai_threads if t.is_alive()
        ]

        for canonical, note in list(self._local_ai_pending.items()):
            analysis = (self.results or {}).get(canonical)

            if analysis is not None:
                analysis["ai_local"] = note

        if not self._local_ai_threads:
            self._local_ai_pending = {}

    def ai_review_pending(self):
        """How many reviews are still in flight."""
        return len(self._ai_threads)

    def local_ai_pending(self):
        """How many local commentary calls are still in flight."""
        return len(self._local_ai_threads)

    def scan_once(self):
        """
        A single full pass over every instrument.
        """
        started = time.time()

        # Capture the day's opening balance BEFORE anything in this pass
        # can close a position. The daily loss ceiling is a percentage
        # of the balance the day opened at; seeding it lazily at the
        # first gate check reads a balance that already includes any
        # loss taken earlier in the pass, and that loss is then counted
        # twice - once in the smaller baseline, once in realised_pnl.
        # No-op once the figure is set.
        try:
            signal_engine.ensure_opening_balance()
        except Exception:
            pass

        resolution = resolver.get_resolution()
        db = get_db()
        autopilot = get_autopilot()

        # The guarded MT5 route is an alternative venue, never a
        # second one. When it is armed the scanner analyses exactly the
        # one instrument it is allowed to trade, and every paper-only
        # action below (exposure caps, basket taking, paper exits) is
        # skipped. The broker holds the MT5 position's stop and target,
        # so this process does not need to, and must not, run the paper
        # exit manager against it.
        route = get_route()
        route_armed = route.is_armed()
        self._route_armed_last = bool(route_armed)

        # Keep-awake while armed (idle sleep only; lid/manual
        # sleep still override). Released on disarm.
        try:
            from core import power_guard as _power

            if route_armed and getattr(
                    config, "KEEP_AWAKE_WHILE_ARMED", True):
                _power.acquire()
            elif not route_armed:
                _power.release()
        except Exception:
            pass

        if route_armed:
            try:
                route.reconcile()
            except Exception:
                pass

        results = {}
        executed = []
        candidates = []
        signals = 0
        self._decisions = {}
        self._ranking = []

        # The trading universe, not the configured instrument list.
        #
        # Twenty-one instruments are configured and all twenty-one
        # resolve to live broker symbols. Configured is not the same
        # as permitted to trade, and iterating the wider list here
        # would mean a data fault on an instrument that was never
        # meant to be live could quietly influence the scan.
        #
        # Deferred instruments stay configured, resolvable and
        # visible. They are simply not offered to the trading path.
        #
        # While the MT5 route is armed the universe is exactly the
        # instruments that route is allowed to trade (MT5_ROUTE_SYMBOLS:
        # XAUUSD and BTCUSD, each with its own entry brain). Analysing
        # the other nineteen would spend time and AI calls on markets
        # the route cannot act on, and any paper entry from them would
        # mix two books in one pass.
        universe = (
            [
                str(s).upper() for s in (
                    getattr(config, "MT5_ROUTE_SYMBOLS", None)
                    or (config.MT5_ROUTE_SYMBOL,)
                )
            ] if route_armed
            else config.trading_universe()
        )

        # ---- PHASE 1, PARALLEL -----------------------------------
        #
        # Quote, candles, indicators, analysis, plan and score for
        # every instrument, all at once.
        #
        # This phase only reads. It opens nothing, writes nothing to
        # the database and touches no position, so running it
        # concurrently cannot change what any instrument decides -
        # only how long it takes to find out.
        #
        # It is also where the quote for each instrument is read, so
        # every decision is made on a quote that is current for that
        # decision, rather than on one that was fresh when the pass
        # began and stale by the time the queue reached it.
        payload = self._analyse_all(resolution, universe)

        # ---- PHASE 2, SERIAL -------------------------------------
        #
        # Ranking, gating, journaling and execution, in universe
        # order, with every instrument's data already in hand.
        #
        # This part is deliberately not parallel. It reads and writes
        # the account - open positions, the exposure caps, the
        # position limit, the journal - and the order in which
        # candidates are considered decides which of them gets the
        # last slot. Parallelising it would make the account's risk
        # depend on thread scheduling, which is not something to
        # build on.
        for canonical in universe:
            if self._stop:
                break

            entry = payload.get(canonical) or {}

            if entry.get("error"):
                results[canonical] = {
                    "canonical": canonical,
                    "error": entry["error"],
                }

                continue

            analysis = entry.get("analysis")
            signal = entry.get("signal") or {}

            if analysis is None:
                continue

            # AI, dispatched and not waited on.
            #
            # The review writes three annotation fields and decides
            # nothing, so it has no business standing between a
            # market and the decision about it. It used to: sixteen
            # seconds a call, taken here, serially, for every
            # instrument behind it in the queue.
            if config.AI_ENABLED and self._should_ask_ai(analysis):
                if config.SCAN_AI_ASYNC:
                    self._dispatch_ai(canonical, analysis)

                else:
                    try:
                        from ai import review

                        analysis["ai"] = review(
                            analysis, analysis.get("quote")
                        )
                    except Exception:
                        analysis["ai"] = None

            # Local model commentary, same arrangement.
            #
            # Only dispatched for a signal the engine would actually
            # consider, so the machine is not asked about a market
            # that was never going to be traded.
            if config.LOCAL_AI_ENABLED and self._should_ask_ai(analysis):
                self._dispatch_local_ai(canonical, analysis)

            if signal.get("decision") == "SIGNAL":
                signals += 1

            # The autopilot is only asked about positions it would
            # open, so the decision record stays readable rather than
            # carrying an entry for every instrument on every pass.
            self._decisions[canonical] = {
                "decision": signal.get("decision"),
                # Rounded for display. The raw score carries
                # float-accumulator noise from the learned weighting and
                # the regime multiplier, and 39.330000000000005 on a
                # dashboard column reads as a broken number rather than
                # as a score.
                "score": _round_score(signal.get("score")),
                "base_score": _round_score(
                    signal.get("base_score")
                ),
                "bias": signal.get("bias"),
                "timeframe_band": (
                    signal.get("timeframe_grade") or {}
                ).get("band"),
                "direction": (signal.get("plan") or {}).get(
                    "direction"
                ) or signal.get("direction"),
                "reason": "; ".join(signal.get("reasons") or [])[:200],
                "all_reasons": list(signal.get("reasons") or []),
                # The entry quality checklist, forwarded so it is
                # visible on the dashboard and not only in a backtest.
                #
                # This row is built by hand, field by field, so a new
                # piece of the decision does not appear here by being
                # calculated - it has to be added. The gate was live
                # and refusing correctly while showing nothing at all,
                # which is the hardest kind of bug to notice: the
                # system looked idle when it was busy refusing.
                "quality_score": signal.get("quality_score"),
                "quality_maximum": signal.get("quality_maximum"),
                "quality": signal.get("quality"),
                "blocking_rule": signal.get("blocking_rule"),
                # SAFETY or STRATEGY, so a refusal on the dashboard can
                # be read for what it is. Without it, an opinion gate
                # and a money protection print identically and are
                # counted identically.
                #
                # READ-ONLY instrumentation: nothing here can change a
                # decision, and gate_policy is imported for its table
                # only. The authoritative value still travels on the
                # signal itself, set by core/decision.py at the moment
                # of refusal; this copies it onto the display row.
                "gate_class": signal.get("gate_class"),
                # The filter block, in full.
                #
                # This row carried `blocking_rule: SESSION_FILTER` and
                # nothing else, so the dashboard named a gate that had
                # no idea which of its own sub-rules had refused. The
                # checks, the blocked_by list and the per-check
                # reasons are what turn "the session filter blocked
                # it" into "trading session refused: market closed".
                "filters": signal.get("filters"),
                # Both regime readings, separately named.
                "analysis_regime": signal.get("analysis_regime"),
                "regime_gate_regime": signal.get("regime_gate_regime"),
                "confidence": signal.get("confidence"),
                # Proof the RUNNING engine loaded the experiment.
                "experiment_active": signal.get("experiment_active"),
                "entry_location_atr": signal.get("entry_location_atr"),
                "quality_floor": signal.get("quality_floor"),
                "confidence_bar": signal.get("confidence_bar"),
                # True once the assessment has seen the real
                # reward-to-risk. False means it was taken before the
                # plan existed, so the reward_risk factor scored
                # absent - which is a smaller number, not a guess.
                "confidence_is_final": signal.get(
                    "confidence_is_final"),
                "scan_id": signal.get("scan_id"),
                "regime": (signal.get("regime") or {}).get("regime"),
            }

            # Persistent, throttled logging of the scan decision.
            # Never raises: a failure here cannot stop the scanner.
            try:
                quality = self._decisions[canonical].get("quality") or {}
                confidence = self._decisions[canonical].get("confidence") or {}
                raw_decision = self._decisions[canonical].get("decision")

                scan_decisions.write({
                    "timestamp": time.time(),
                    "instrument": canonical,
                    "direction": self._decisions[canonical].get("direction"),
                    "score": self._decisions[canonical].get("score"),
                    "confidence": confidence.get("score") if isinstance(confidence, dict) else None,
                    "confidence_bar": self._decisions[canonical].get("confidence_bar"),
                    "decision": "PASSED" if raw_decision == "SIGNAL" else "BLOCKED",
                    "blocking_rule": self._decisions[canonical].get("blocking_rule"),
                    "quality": quality,
                    "missing_factors": quality.get("missing") if isinstance(quality, dict) else None,
                })

            except Exception:
                pass

            # Log the scan either way.
            try:
                setup_tf = config.TF_ROLES.get("setup", "M15")
                setup = (analysis.get("timeframes") or {}).get(setup_tf, {})
                indicators = setup.get("indicators") or {}

                db.log_scan({
                    "canonical": canonical,
                    "bias": signal.get("bias"),
                    "score": signal.get("score"),
                    "agreement": signal.get("agreement"),
                    "rsi": (indicators.get("rsi") or {}).get("value"),
                    "atr": (indicators.get("atr") or {}).get("value"),
                    "spread_points": (analysis.get("quote") or {}).get(
                        "spread_points"
                    ),
                    "decision": signal.get("decision"),
                })

            except Exception:
                pass

            if signal.get("decision") == "SIGNAL":
                # Reluctance meter (observe-only): count every
                # SIGNAL decision seen. Blocks below are metered
                # per gate; route-level refusals are additionally
                # Telegram-alerted centrally in the route.
                try:
                    from core.reliability import get_reliability

                    get_reliability().meter.record_signal()
                except Exception:
                    pass

                if route_armed:
                    # The route gate replaces the paper autopilot and
                    # the paper group-exposure cap. It has its own
                    # one-position cap, its own broker-account checks
                    # and its own ledger, and none of them may be
                    # bypassed by an exposure calculation made against
                    # a different book.
                    allowed, blocked_reason, _route_checks = route.may_open()
                    exposed, exposure_reason = True, ""

                else:
                    # ---- Autopilot gate ------------------------------------------
                    allowed, blocked_reason = autopilot.may_open()

                    # ---- Exposure / correlation protection -----------------------
                    exposed, exposure_reason = may_open_with_exposure(
                        canonical
                    )

                # Allow if BOTH gates pass.  The exposure gate is checked
                # second so its reason is the one displayed when the
                # autopilot is on but nothing opens because of limits.
                if not allowed:
                    # Reluctance meter + deduped Telegram alert:
                    # pre-check blocks never reach the route, but
                    # the brief asks for every rejection to be
                    # alerted - once per (day, gate, reason), not
                    # once per scanner pass.
                    try:
                        from core.reliability import get_reliability

                        get_reliability().observe_block(
                            "route_gate" if route_armed
                            else "autopilot_gate",
                            blocked_reason, symbol=canonical)
                    except Exception:
                        pass

                    self._decisions[canonical] |= {
                        "skipped": blocked_reason,
                    }
                elif not exposed:
                    # Reluctance meter + deduped alert: exposure block.
                    try:
                        from core.reliability import get_reliability

                        get_reliability().observe_block(
                            "exposure_gate", exposure_reason,
                            symbol=canonical)
                    except Exception:
                        pass

                    # Named, not just a sentence. A refusal the reports
                    # cannot name is a refusal nobody can learn from.
                    record_group_cap_refusal(
                        self._decisions, canonical, signal, exposure_reason,
                    )
                else:
                    # Collected, not opened.
                    #
                    # Opening here would decide the account's risk
                    # from the order of config.INSTRUMENTS, so the
                    # position limit would be filled by alphabetical
                    # position rather than by merit. Everything that
                    # passed the gates is gathered first, ranked by
                    # score, and opened in that order below.
                    candidates.append({
                        "canonical": canonical,
                        "analysis": analysis,
                        "signal": signal,
                    })

                    self._decisions[canonical] |= {
                        "queued": True,
                        "reason": "Passed every gate, awaiting rank.",
                    }

            results[canonical] = analysis

            # Analysis journal (observe-only, Master Brief Item 1):
            # one row per symbol per H1 hour (deduped inside the
            # journal), with bias/grade/components/tradeable for
            # later A/B/C grading against realised 1/3/7d moves.
            try:
                from analysis.journal import record_from_analysis
                from analysis.view import build_view as _journal_view

                record_from_analysis(
                    "scanner_h1", canonical, analysis,
                    _journal_view(
                        analysis,
                        decision=self._decisions.get(canonical)))
            except Exception:
                pass

            # Record the refusal, with the complete reason list.
            #
            # Every pass writes one of these for every instrument that
            # did not trade. That is the overwhelming majority of
            # decisions the engine makes, and logging only fills would
            # produce a record that is silent about almost all of them.
            if signal.get("decision") != "SIGNAL":
                try:
                    journal.rejected(
                        canonical, analysis, signal,
                        signal.get("decision"),
                        extra=self._decisions.get(canonical),
                    )
                except Exception:
                    pass

        # ---- Rank, then trade -------------------------------------
        #
        # The strongest qualifying setups first, subject to the
        # autopilot switch, the exposure cap and the position limit
        # re-checked at the moment of opening.
        ordered = ranking.rank(
            candidates,
            already_held=(
                set() if route_armed else {
                    p.canonical for p in get_broker().open_positions()
                }
            ),
        )

        self._ranking = ranking.explain(ordered)

        broker = get_broker()

        for entry in ordered:
            canonical = entry["canonical"]

            if route_armed:
                if not route.is_armed():
                    break

                # The route re-reads the broker and applies the
                # one-position, pending-order and ledger gates inside
                # open_position. No paper count or exposure check is
                # consulted here.
                outcome = signal_engine.open_position(
                    entry["analysis"], route=route,
                )

            else:
                if not autopilot.is_on():
                    break

                if len(broker.open_positions()) >= config.MAX_OPEN_POSITIONS:
                    self._decisions[canonical] |= {
                        "skipped": (
                            f"Rank {entry['rank']} but the account already "
                            f"holds {config.MAX_OPEN_POSITIONS} positions."
                        ),
                    }
                    continue

                exposed, exposure_reason = may_open_with_exposure(
                    canonical
                )

                if not exposed:
                    record_group_cap_refusal(
                        self._decisions, canonical, signal, exposure_reason,
                    )
                    continue

                outcome = signal_engine.open_position(
                    entry["analysis"]
                )

            entry["analysis"]["execution"] = outcome
            executed.append(outcome)

            # Reluctance meter for the attempt outcome. Route
            # refusals (blocked_by set) are already counted and
            # Telegram-alerted centrally in MT5Route._refusal, and
            # route opens are counted in on_opened - so only the
            # remaining outcomes are metered here: pre-route
            # decisions (WAIT/DISARMED/BLOCKED/AI_VETOED/DRY_RUN...)
            # and paper opens (no central hook on that path).
            try:
                from core.reliability import get_reliability

                _rel = get_reliability()
                if outcome.get("opened"):
                    if not route_armed:
                        _rel.meter.record_opened()
                elif not outcome.get("blocked_by"):
                    _rel.observe_block(
                        str(outcome.get("decision") or "no_open"),
                        str(outcome.get("reason") or ""),
                        symbol=canonical)
            except Exception:
                pass

            self._decisions[canonical] |= {
                "opened": bool(outcome.get("opened")),
                "rank": entry["rank"],
                "score": _round_score(entry["score"]),
                "outcome": outcome.get("decision"),
                "reason": str(outcome.get("reason") or "")[:200],
            }

        # ---- Basket profit taking ------------------------------
        #
        # Runs after every instrument has been analysed, so the
        # decision uses the whole picture rather than whatever was in
        # hand when a position opened, and before the next scan, so a
        # basket close is never immediately followed by a re-entry
        # into the market it was just shaken out of.
        #
        # PAPER ONLY. The MT5 route's exit is the stop and target the
        # broker holds; the basket manager reads the paper book and
        # must never be allowed to reason about, or close, a broker
        # position.
        if route_armed:
            self._basket = {
                "action": "HOLD",
                "reason": (
                    "Paper basket profit taking is disabled while the "
                    "EXNESS DEMO route is armed."
                ),
            }

        else:
            try:
                basket = get_basket_manager()

                # A cooldown is measured in SETUP-TIMEFRAME BARS, not scan
                # passes. The scan runs every 3 seconds, so calling
                # basket.tick() once per pass made a 12-bar M15 cooldown
                # expire after 36 seconds. The analysis already carries the
                # newest CLOSED bar and its span, so advance each cooldown
                # by the bars that have actually printed.
                setup_tf = config.TF_ROLES.get("setup", "M15")
                bar_clock = {}
                analyses = {}

                for canonical, entry in (results or {}).items():
                    analysis = (entry or {}).get("analysis") or {}
                    health = (
                        (analysis.get("timeframe_health") or {}).get(
                            setup_tf
                        ) or {}
                    )
                    last_close = health.get("last_close")
                    span = health.get("span_seconds")

                    if analysis:
                        analyses[canonical] = analysis

                    if last_close is not None and span:
                        bar_clock[canonical] = (last_close, span)
                        basket.observe(canonical, last_close, span)

                broker = get_broker()

                if broker.open_positions():
                    # The ANALYSES, not the {analysis, signal} envelopes.
                    # The adaptive target reads ATR and key levels out of
                    # each analysis, and an envelope has neither, so the
                    # 70%-near-a-level and 60%-after-2-ATR pullbacks were
                    # silently never applied in the live path.
                    verdict = basket.evaluate(broker, analyses)

                    self._basket = verdict

                    if verdict["action"] == "CLOSE_ALL":
                        # The reason names the rule that closed the basket,
                        # and BOT names who decided. Without both, a basket
                        # exit was indistinguishable from a person pressing
                        # CLOSE ALL in the ledger.
                        records = signal_engine.close_all(
                            reason="BASKET_PROFIT", closed_by=BOT,
                        )

                        basket.record_close(
                            broker, records, "BASKET_PROFIT",
                            bar_clock=bar_clock,
                        )

            except Exception as error:
                # Take-profit failing must never stop the scanner or
                # prevent a stop loss being honoured. The open positions
                # are still protected by their own stops.
                self._basket = {
                    "action": "HOLD",
                    "reason": (
                        f"Profit taking could not be evaluated: {error}"
                    ),
                }

        # Mark positions to market, and honour paper stops and targets.
        #
        # Both are PAPER ONLY. A broker position is marked by the
        # terminal and exited by its own SL/TP, and the route's
        # reconciliation records the deal. Running the paper exit
        # manager here would look for that ticket in a book that has
        # never heard of it.
        if not route_armed:
            try:
                signal_engine.refresh_positions()
            except Exception:
                pass

            try:
                stopped = signal_engine.enforce_exits()

                if stopped:
                    self._exits = len(stopped)
            except Exception:
                pass

        else:
            # The stop or target may have fired in the terminal while
            # this pass was running. Record it before the next scan so
            # the ledger and the cooldown are current.
            try:
                snapshot = route.reconcile()
            except Exception:
                snapshot = None

            # Availability watchdog (diagnostics only): when the
            # reconcile snapshot is missing, retry MT5 initialise
            # (idempotent; demo proof still runs at every send),
            # record a missed H1 decision once per bar, and alert
            # once per bar. Never arms or trades by itself.
            if not snapshot and getattr(
                    config, "PRACTICE_MT5_RECONNECT_ENABLED", True):
                try:
                    _now_wd = time.time()
                    _last_try = float(getattr(
                        self, "_practice_mt5_retry_at", 0) or 0)
                    if _now_wd - _last_try >= float(getattr(
                            config,
                            "PRACTICE_MT5_RECONNECT_INTERVAL_SECONDS",
                            60) or 60):
                        self._practice_mt5_retry_at = _now_wd
                        from execution.mt5_account import (
                            ensure_initialised as _ensure_mt5)

                        if _ensure_mt5():
                            try:
                                snapshot = route.reconcile()
                            except Exception:
                                snapshot = None
                except Exception:
                    pass
            _snap_error = None
            if snapshot and isinstance(snapshot, dict) and (
                    snapshot.get("error")
                    or snapshot.get("halted")):
                _snap_error = (
                    (snapshot.get("error") or {}).get("reason")
                    or snapshot.get("halt_reason")
                    or "route snapshot error/halted")
                try:
                    snapshot = None
                except Exception:
                    pass
            if not snapshot:
                try:
                    _now_wd = time.time()
                    _bxau = results.get("XAUUSD") or {}
                    _bblock = _bxau.get("practice") or {}
                    _bbar = _bblock.get("bar_time")
                    _missed_bar = getattr(
                        self, "_practice_missed_bar", None)
                    _in_planned_pause = False
                    try:
                        from core.practice_decision_log import (
                            is_planned_pause as _is_pp)

                        _in_planned_pause = _is_pp(int(_bbar) + 3600)
                    except Exception:
                        _in_planned_pause = False
                    if _bbar is not None and int(_bbar) != _missed_bar:
                        self._practice_missed_bar = int(_bbar)
                        if _in_planned_pause:
                            try:
                                from core import (
                                    practice_decision_log as _pdl_pp)

                                _pdl_pp.append_decision({
                                    "bar_time": int(_bbar),
                                    "decision": "missed",
                                    "stage": "planned_pause",
                                    "gate": "PRACTICE_INFRASTRUCTURE",
                                    "reason": (
                                        "planned internet pause "
                                        "(owner data bundle off "
                                        "04:10-10:00 UTC) - excluded "
                                        "from coverage failures, "
                                        "missed-decision alerts and "
                                        "shadow sample"),
                                    "app_running": True,
                                    "route_armed": bool(route_armed),
                                    "mt5_connected": False,
                                })
                            except Exception:
                                pass
                            _bbar = None
                    if _bbar is not None:
                        _reason_wd = (
                            "Practice Mode missed H1 decision at %s: "
                            "MT5/route snapshot unavailable (%s). "
                            "Fix: open MT5, log in to the demo "
                            "account, enable Algo Trading; the lane "
                            "reconnect-retries every %ss and "
                            "resumes automatically. No stale entry "
                            "is placed (300s window kept)."
                            % (time.strftime(
                                "%Y-%m-%d %H:%M:%SZ",
                                time.gmtime(int(_bbar) + 3600)),
                               _snap_error or "reconcile failed",
                               int(getattr(
                                   config,
                                   "PRACTICE_MT5_RECONNECT_INTERVAL_SECONDS",
                                   60) or 60)))
                        from core import practice_decision_log as _pdl

                        _pdl.append_decision({
                            "bar_time": int(_bbar),
                            "decision": "missed",
                            "stage": "infrastructure",
                            "gate": "PRACTICE_INFRASTRUCTURE",
                            "reason": _reason_wd,
                            "app_running": True,
                            "route_armed": bool(route_armed),
                            "mt5_connected": False,
                        })
                        if getattr(
                                config,
                                "PRACTICE_MISSED_DECISION_ALERT_ENABLED",
                                True):
                            from core.reliability import (
                                get_reliability)

                            get_reliability().observe_block(
                                "PRACTICE_INFRASTRUCTURE", _reason_wd,
                                symbol="XAUUSD")
                except Exception:
                    pass

            # ---- Risk guard phase 1: emergency stop sweep -----
            # EVERY open position on the account (any magic,
            # manual included) that has no broker SL gets one at
            # 1.5xATR14(H1) from the current price. Positions with
            # a stop are never touched. Runs before the exit
            # managers so protection precedes profit-taking.
            if snapshot:
                try:
                    _rg_positions = (
                        snapshot.get("all_positions")
                        or snapshot.get("positions")
                        or ((snapshot.get("bot_positions") or [])
                            + (snapshot.get("unexpected_positions")
                               or [])))
                    if _rg_positions:
                        _atr_map = {}
                        for _canon, _entry in (results or {}).items():
                            try:
                                _analysis = (
                                    (_entry or {}).get("analysis")
                                    if isinstance(_entry, dict)
                                    else None)
                                if not isinstance(_analysis, dict):
                                    _analysis = _entry or {}
                                _h1b = ((_analysis.get("timeframes")
                                         or {}).get("H1") or {})
                                _v = (((_h1b.get("indicators") or {})
                                       .get("atr") or {}).get("value"))
                                if _v:
                                    _atr_map[str(_canon).upper()] = float(_v)
                            except Exception:
                                pass
                        # Fallback for symbols the analysis pass did
                        # not cover (e.g. BTCUSDz manual positions):
                        # ATR14(H1) from the on-disk H1 history.
                        try:
                            from execution.mt5_autopilot import (
                                canonical_for_broker_symbol as _canon_for)
                        except Exception:
                            _canon_for = lambda s: s      # noqa: E731
                        for _pos in _rg_positions:
                            _canon = None
                            try:
                                _canon = _canon_for(
                                    (_pos or {}).get("symbol"))
                            except Exception:
                                _canon = None
                            _canon = str(
                                _canon or (_pos or {}).get("canonical")
                                or "").upper()
                            if _canon and _canon not in _atr_map:
                                try:
                                    from data import history as _hist
                                    from indicators import atr as _atr_fn

                                    _rows = (_hist.read_rows(
                                        _canon, "H1") or [])[-80:]
                                    _series = _atr_fn(_rows, 14) or []
                                    _vals = [x for x in _series
                                             if x is not None]
                                    if _vals:
                                        _atr_map[_canon] = float(_vals[-1])
                                except Exception:
                                    pass
                        _rgactions = route.emergency_stop_sweep(
                            _rg_positions, _atr_map)
                        for _raction in _rgactions:
                            print(
                                "  RISK GUARD emergency stop ticket "
                                "%s (%s %s magic %s): %s -> %s ok=%s"
                                % (_raction.get("ticket"),
                                   _raction.get("direction"),
                                   _raction.get("symbol"),
                                   _raction.get("magic"),
                                   _raction.get("old_stop"),
                                   _raction.get("new_stop"),
                                   _raction.get("ok")), flush=True)

                        # Averaging-down flag (alert/banner only,
                        # never blocks): a NEW position opened in
                        # the same direction as an existing loser.
                        # Outcomes appended when flagged tickets
                        # disappear (weekly review reads the file).
                        try:
                            from execution import risk_guard as _rg2

                            _rg_seen_prev = getattr(
                                self, "_rg_seen_tickets", None) or {}
                            _rg_attached = {
                                int(_a.get("ticket"))
                                for _a in _rgactions if _a.get("ok")}
                            _rg_flags = _rg2.detect_averaging_down(
                                _rg_seen_prev, _rg_positions,
                                stops_attached_tickets=_rg_attached)
                            _rg_open_flagged = getattr(
                                self, "_rg_flagged_open", None)
                            if _rg_open_flagged is None:
                                self._rg_flagged_open = (
                                    _rg_open_flagged := {})
                            for _flag in _rg_flags:
                                _rg2.note_averaging_down(_flag)
                                _rg2.append_averaging_record(_flag)
                                _rg_open_flagged[int(
                                    _flag["new_ticket"])] = _flag
                                try:
                                    from execution import audit as _aaudit

                                    _aaudit.record(
                                        "averaging_down_flag",
                                        extra=dict(_flag))
                                except Exception:
                                    pass
                                try:
                                    from core.alerts import (
                                        TelegramAlerter as _TAlerter)

                                    _TAlerter().send(_flag["reason"])
                                except Exception:
                                    pass
                                print("  " + _flag["reason"], flush=True)
                            _rg_present = {
                                int(_p.get("ticket") or 0)
                                for _p in _rg_positions}
                            for _ft in list(_rg_open_flagged):
                                if _ft not in _rg_present:
                                    _rg2.append_averaging_record({
                                        "event": "averaging_down_outcome",
                                        "at": time.time(),
                                        "new_ticket": _ft,
                                        "flagged": _rg_open_flagged.pop(_ft),
                                        "note": "flagged ticket no "
                                                "longer open; net in "
                                                "trade review / account "
                                                "P&L (deal-derived)",
                                    })
                            self._rg_seen_tickets = {
                                int(_p.get("ticket") or 0): {
                                    "symbol": _p.get("symbol"),
                                    "direction": _p.get("direction"),
                                }
                                for _p in _rg_positions
                                if int(_p.get("ticket") or 0) > 0}
                        except Exception:
                            pass
                except Exception:
                    # The emergency guard must never stop the scanner.
                    pass

            # ---- Exit manager (basket profit-exit rule) ----------
            #
            # One book: EVERY position on the account is evaluated -
            # bot, manual and sampler magics alike (magic is a
            # reporting tag here, never a permission). The rule
            # only ever closes whole positions at a NET profit and
            # never touches a broker stop loss. Master switch:
            # config.AUTO_CLOSE_ENABLED (runtime toggle via
            # POST /api/control/auto-close). Every action is
            # audit-logged with its reason.
            if snapshot:
                try:
                    from execution.exit_manager import ExitManager
                    from execution.mt5_autopilot import (
                        canonical_for_broker_symbol)

                    manager = getattr(self, "_exit_manager_obj", None)
                    if manager is None:
                        self._exit_manager_obj = manager = ExitManager()

                    positions = (
                        snapshot.get("all_positions")
                        or snapshot.get("positions")
                        or ((snapshot.get("bot_positions") or [])
                            + (snapshot.get("unexpected_positions") or []))
                    )

                    def _canonical_of(pos):
                        return (
                            canonical_for_broker_symbol(pos.get("symbol"))
                            or pos.get("canonical"))

                    actions = manager.evaluate(
                        positions,
                        close_fn=lambda t, r: route.close_any(t, reason=r),
                        canonical_of=_canonical_of)

                    for action in actions:
                        try:
                            from execution import audit

                            audit.record(
                                "auto_close", extra=dict(action))
                        except Exception:
                            pass
                        print(
                            "  AUTO-CLOSE ticket %s (%s): %s"
                            % (action.get("ticket"),
                               action.get("canonical"),
                               action.get("reason")), flush=True)

                        # Reliability alert for closes the ledger
                        # never records (manual/sampler magics are
                        # skipped by ledger.sync): alert every
                        # close with net + rule reason. Bot-magic
                        # closes are alerted from reconcile()
                        # instead, so nothing double-fires.
                        try:
                            _pos = next(
                                (p for p in positions
                                 if p.get("ticket")
                                 == action.get("ticket")), {})
                            _bot_magic = int(getattr(
                                config, "MT5_MAGIC", 20260001))

                            if int(_pos.get("magic") or 0) != _bot_magic:
                                from core.reliability import (
                                    get_reliability)

                                get_reliability().on_closed(
                                    action.get("canonical")
                                    or _pos.get("symbol"),
                                    "BUY" if _pos.get("type") == 0
                                    else "SELL",
                                    _pos.get("volume")
                                    or _pos.get("lots"),
                                    action.get("net"),
                                    action.get("reason"),
                                    ticket=action.get("ticket"),
                                    version="manual",
                                    exit_price=_pos.get("price_current"))
                        except Exception:
                            pass

                except Exception:
                    # The exit rule must never stop the scanner.
                    pass

            # ---- Adopted positions manager (separate lane) -------
            # Disabled by default (config.ADOPTED_MANAGEMENT_ENABLED);
            # a no-op for frozen C3 either way: trend-mode routed
            # symbols and the C3 detector are untouched by it. It
            # manages only the explicitly adopted manual tickets.
            if snapshot:
                try:
                    from execution.adopted_manager import AdoptedManager

                    _adopted = getattr(self, "_adopted_manager_obj", None)
                    if _adopted is None:
                        self._adopted_manager_obj = _adopted = (
                            AdoptedManager())

                    if _adopted.enabled:
                        _xau_analysis = results.get("XAUUSD") or {}
                        _h1_block = ((_xau_analysis.get("timeframes")
                                      or {}).get("H1") or {})
                        _atr_h1 = (((_h1_block.get("indicators")
                                     or {}).get("atr") or {})
                                    .get("value") or 0)
                        _apositions = (
                            snapshot.get("all_positions")
                            or snapshot.get("positions")
                            or ((snapshot.get("bot_positions") or [])
                                + (snapshot.get("unexpected_positions")
                                   or [])))
                        _aactions = _adopted.evaluate(
                            _apositions,
                            modify_fn=lambda t, s, r: (
                                route.backend.modify_stop(
                                    t, s, reason=r)),
                            close_fn=lambda t, r: route.close_any(
                                t, reason=r),
                            atr_h1=_atr_h1)

                        for _action in _aactions:
                            try:
                                from execution import audit as _audit

                                _audit.record(
                                    "adopted_action",
                                    extra=dict(_action))
                            except Exception:
                                pass
                            print(
                                "  ADOPTED ticket %s (%s): %s"
                                % (_action.get("ticket"),
                                   _action.get("action"),
                                   _action.get("reason")), flush=True)
                except Exception:
                    # The adopted lane must never stop the scanner.
                    pass

            # ---- Practice Mode lane (gold only) ------------------
            # Owner instruction 2026-12-14: C3 disabled by config,
            # Practice Mode is the live auto opener. Adopted-style
            # management runs first (existing practice positions),
            # then the lane evaluates a fresh H1-close entry.
            # route.open()/backend still enforce every hard gate;
            # PRACTICE_PARAMS_CONFIRMED=False refuses all sends
            # with that exact reason until the owner confirms.
            if snapshot and getattr(
                    config, "PRACTICE_MODE_ENABLED", False):
                try:
                    from execution.practice_lane import (
                        execute as _practice_execute,
                        practice_open_positions as _practice_open_positions,
                    )
                    from execution.practice_manager import (
                        PracticeManager as _PracticeManager,
                    )

                    _pmanager = getattr(
                        self, "_practice_manager_obj", None)
                    if _pmanager is None:
                        self._practice_manager_obj = _pmanager = (
                            _PracticeManager())

                    _ppositions_all = (
                        snapshot.get("all_positions")
                        or snapshot.get("positions")
                        or ((snapshot.get("bot_positions") or [])
                            + (snapshot.get("unexpected_positions")
                               or [])))
                    _opened_records = []
                    try:
                        _opened_records = (
                            route.ledger.state.get("opened") or [])
                    except Exception:
                        _opened_records = []
                    _practice_positions = (
                        _practice_open_positions(
                            _ppositions_all, _opened_records))

                    if _pmanager.enabled and _practice_positions:
                        _pxau = results.get("XAUUSD") or {}
                        _ph1_block = ((_pxau.get("timeframes")
                                       or {}).get("H1") or {})
                        _patr_h1 = (((_ph1_block.get("indicators")
                                      or {}).get("atr") or {})
                                    .get("value") or 0)
                        _pactions = _pmanager.evaluate(
                            _practice_positions,
                            modify_fn=lambda t, s, r: (
                                route.backend.modify_stop(
                                    t, s, reason=r)),
                            close_fn=lambda t, r: route.close_any(
                                t, reason=r),
                            atr_h1=_patr_h1)
                        for _paction in _pactions:
                            try:
                                from execution import audit as _paudit

                                _paudit.record(
                                    "practice_action",
                                    extra=dict(_paction))
                            except Exception:
                                pass
                            print(
                                "  PRACTICE ticket %s (%s): %s"
                                % (_paction.get("ticket"),
                                   _paction.get("action"),
                                   _paction.get("reason")), flush=True)

                    _pxau_analysis = results.get("XAUUSD") or {}
                    if _pxau_analysis and not _pxau_analysis.get("error"):
                        _presult = _practice_execute(
                            route, _pxau_analysis, _opened_records,
                            _ppositions_all)

                        # Entry-quality decision-level shadow log:
                        # every directional-bias H1 close, once.
                        try:
                            _hs_close = ((_presult.get("plan") or {})
                                         .get("h1_close_time")
                                         or (_pxau_analysis.get("practice") or {}).get("h1_close_time"))
                            _hs_bias = str(
                                ((_pxau_analysis.get("overall") or {})
                                 .get("bias") or "")).upper()
                            if (_hs_close is not None
                                    and _hs_bias in ("BULLISH", "BEARISH")
                                    and int(_hs_close) != getattr(
                                        self, "_h1_shadow_last_close", None)):
                                self._h1_shadow_last_close = int(_hs_close)
                                from execution.practice_lane import (
                                    append_h1_shadow as _hs_append)
                                from execution.practice_lane import (
                                    h1_shadow_record as _hs_record)

                                _hs_append(_hs_record(
                                    int(_hs_close), _pxau_analysis,
                                    _presult))
                        except Exception:
                            pass

                        # Exit-geometry shadow logging (Part C):
                        # record X0-X4 parameters on every new
                        # hourly fill. Logging only, no orders.
                        if _presult.get("opened"):
                            try:
                                from execution.practice_lane import (
                                    exit_geometry_shadow_record
                                    as _eg_record)

                                _eg_outcome = _presult.get("outcome") or {}
                                _eg_ticket = _eg_outcome.get("ticket")
                                if _eg_ticket:
                                    from execution import (
                                        audit as _eg_audit)

                                    _eg_audit.record(
                                        "exit_geometry_shadow",
                                        extra=_eg_record(
                                            _eg_ticket,
                                            _presult.get("plan") or {}))
                            except Exception:
                                pass

                        # Hourly refusal logging (item 2): track the
                        # latest unopened H1 close; flush a blocked
                        # decision row at window end or supersede.
                        try:
                            _hr_bar = (_presult.get("plan") or {}).get(
                                "bar_time")
                            if _hr_bar is not None:
                                if _presult.get("opened"):
                                    self._hourly_pending_close = None
                                else:
                                    _pend_hr = getattr(
                                        self, "_hourly_pending_close", None)
                                    if (_pend_hr is not None
                                            and _pend_hr.get("bar_time") != int(_hr_bar)):
                                        # Superseded by a newer close:
                                        # flush the old refusal first.
                                        try:
                                            from core import (
                                                practice_decision_log as _pdl_hr0)
                                            from execution.practice_lane import (
                                                gate_class as _hr_gc0)
                                            from execution.practice_lane import (
                                                meter_gate_for_stage as _hr_mg0)

                                            _already0 = any(
                                                int(_r.get("bar_time") or -1) == int(_pend_hr["bar_time"])
                                                and _r.get("decision") == "blocked"
                                                for _r in _pdl_hr0.read_decisions(limit=300))
                                            if not _already0:
                                                _pdl_hr0.append_decision({
                                                    "bar_time": _pend_hr["bar_time"],
                                                    "decision": "blocked",
                                                    "stage": _pend_hr.get("stage"),
                                                    "gate": _hr_mg0(_pend_hr.get("stage")),
                                                    "class": _hr_gc0(_pend_hr.get("stage")),
                                                    "reason": _pend_hr.get("reason"),
                                                    "lane": "practice_hourly",
                                                    "app_running": True,
                                                    "route_armed": bool(route_armed),
                                                    "mt5_connected": True,
                                                })
                                        except Exception:
                                            pass
                                        _pend_hr = None
                                    if (_pend_hr is None
                                            or _pend_hr.get("bar_time") != int(_hr_bar)):
                                        _pend_hr = {
                                            "bar_time": int(_hr_bar),
                                            "stage": _presult.get("stage"),
                                            "reason": str(
                                                _presult.get("reason") or "")[:400],
                                        }
                                        self._hourly_pending_close = _pend_hr
                                    else:
                                        _pend_hr["stage"] = _presult.get("stage")
                                        _pend_hr["reason"] = str(
                                            _presult.get("reason") or "")[:400]
                                    if time.time() > int(_hr_bar) + 3900:
                                        from core import (
                                            practice_decision_log as _pdl_hr)
                                        from execution.practice_lane import (
                                            gate_class as _hr_gate_class)
                                        from execution.practice_lane import (
                                            meter_gate_for_stage as _hr_meter_gate)

                                        _already = any(
                                            int(_r.get("bar_time") or -1) == int(_hr_bar)
                                            and _r.get("decision") == "blocked"
                                            for _r in _pdl_hr.read_decisions(limit=300))
                                        if not _already:
                                            _pdl_hr.append_decision({
                                                "bar_time": _pend_hr["bar_time"],
                                                "decision": "blocked",
                                                "stage": _pend_hr.get("stage"),
                                                "gate": _hr_meter_gate(_pend_hr.get("stage")),
                                                "class": _hr_gate_class(_pend_hr.get("stage")),
                                                "reason": _pend_hr.get("reason"),
                                                "lane": "practice_hourly",
                                                "app_running": True,
                                                "route_armed": bool(route_armed),
                                                "mt5_connected": True,
                                            })
                                        self._hourly_pending_close = None
                        except Exception:
                            pass

                        _pdecision = self._decisions.get("XAUUSD")
                        if isinstance(_pdecision, dict):
                            _pdecision["practice"] = {
                                "eligible": bool(
                                    _presult.get("eligible")),
                                "stage": _presult.get("stage"),
                                "opened": bool(
                                    _presult.get("opened")),
                                "counts": _presult.get("counts"),
                                "plan": _presult.get("plan"),
                            }
                            if _presult.get("opened"):
                                _pdecision["opened"] = True
                                _pdecision["reason"] = str(
                                    _presult.get("reason") or "")[:200]
                            else:
                                _pdecision["skipped"] = str(
                                    _presult.get("reason") or "")[:300]
                                _pdecision["reason"] = str(
                                    _presult.get("reason") or "")[:200]
                        # ---- Practice v2 (shadow A/B -> live) --
                        # Runs beside the hourly lane on identical
                        # prices. Shadow rows always; live sends
                        # only after the preregistered gate.
                        try:
                            from core import practice_decision_log as _pv2log
                            from execution import practice_v2 as _pv2

                            _pblock_v2 = _pxau_analysis.get(
                                "practice_v2") or {}
                            _v2state = getattr(
                                self, "_practice_v2_state", None)
                            if _v2state is None:
                                from execution.practice_v2_manager import (
                                    V2State as _V2State)

                                self._practice_v2_state = _v2state = (
                                    _V2State())
                            _v2verdict = _pv2.evaluate_v2(
                                _pxau_analysis, _opened_records,
                                _ppositions_all)
                            # Daily canary (amendment (5)): once per
                            # UTC day inject a synthetic labelled
                            # signal through detect->log->resolve;
                            # never counted as evidence. Failure to
                            # produce an outcome -> banner + alert.
                            try:
                                from execution.practice_v2_manager \
                                    import append_shadow_event as _v2_app_canary
                                from execution.practice_v2_manager \
                                    import read_canary_state as _v2_rcs
                                from execution.practice_v2_manager \
                                    import session_of_bar as _sess_canary
                                from execution.practice_v2_manager \
                                    import write_canary_state as _v2_wcs2

                                _canary_today = time.strftime(
                                    "%Y-%m-%d", time.gmtime())
                                _cstate = _v2_rcs()
                                if (_cstate.get("status") == "injected"
                                        and _cstate.get("date") == _canary_today
                                        and time.time() - float(
                                            _cstate.get("injected_at") or 0) > 3600
                                        and not _cstate.get("alerted")):
                                    _cstate["alerted"] = True
                                    _cstate["status"] = "failed"
                                    _v2_wcs2(_cstate)
                                    _cmsg = (
                                        "V2 CANARY FAILED: today's "
                                        "synthetic test signal (%s) "
                                        "produced no outcome within "
                                        "1 hour. The detect->log->"
                                        "resolve path needs attention."
                                        % _cstate.get("signal_id"))
                                    _pv2log.append_decision({
                                        "decision": "watchdog",
                                        "stage": "v2_canary_failure",
                                        "lane": "practice_v2",
                                        "gate": None,
                                        "reason": _cmsg,
                                        "app_running": True,
                                        "route_armed": bool(route_armed),
                                        "mt5_connected": True,
                                    })
                                    try:
                                        from core.reliability import (
                                            get_reliability)

                                        get_reliability(
                                        ).alerter.alert_health(_cmsg)
                                    except Exception:
                                        pass
                                    print("  " + _cmsg, flush=True)
                                if _cstate.get("date") != _canary_today:
                                    _q_can = (_pxau_analysis.get("quote")
                                              or {})
                                    _mid_can = float(
                                        _q_can.get("mid")
                                        or _q_can.get("bid") or 0)
                                    _bar_can = _pblock_v2.get("bar_time")
                                    if _mid_can > 0 and _bar_can is not None:
                                        _can_block = {
                                            "ok": True, "name": "canary",
                                            "stage": "canary",
                                            "trigger": "canary",
                                            "direction": "BUY",
                                            "entry": _mid_can,
                                            "bar_time": int(_bar_can),
                                            "atr_m15": 1.0, "atr_h1": 1.0,
                                            "stop_m15": _mid_can - 0.5,
                                            "target_m15": _mid_can + 1.0,
                                            "stop_h1": _mid_can - 0.5,
                                            "target_h1": _mid_can + 1.0,
                                            "regime": {},
                                        }
                                        _pend_can = getattr(
                                            _v2state, "shadow_pending", None)
                                        if _pend_can is None:
                                            _v2state.shadow_pending = (
                                                _pend_can := [])
                                        _csid = "canary|%s" % _canary_today
                                        _pend_can.append({
                                            "signal_id": _csid,
                                            "block": _can_block,
                                            "day": _canary_today,
                                            "session": _sess_canary(
                                                int(_bar_can)),
                                            "canary": True,
                                            "done": {},
                                            "injected_at": time.time(),
                                        })
                                        _v2_app_canary({
                                            "event": "signal",
                                            "signal_id": _csid,
                                            "day": _canary_today,
                                            "session": _sess_canary(
                                                int(_bar_can)),
                                            "bar_time": int(_bar_can),
                                            "ts": time.time(),
                                            "canary": True,
                                            "retro": False,
                                            "block": _can_block,
                                        })
                                        _pv2log.append_decision({
                                            "bar_time": int(_bar_can),
                                            "signal_id": _csid,
                                            "decision": "canary",
                                            "stage": "canary",
                                            "lane": "practice_v2_canary",
                                            "gate": None,
                                            "reason": (
                                                "Daily canary synthetic "
                                                "signal injected "
                                                "(never counted as "
                                                "evidence)"),
                                            "app_running": True,
                                            "route_armed": bool(route_armed),
                                            "mt5_connected": True,
                                        })
                                        _v2_wcs2({
                                            "date": _canary_today,
                                            "status": "injected",
                                            "signal_id": _csid,
                                            "injected_at": time.time(),
                                        })
                            except Exception as _canary_err:
                                from execution.practice_v2_manager \
                                    import log_v2_error as _v2_log_canary

                                _v2_log_canary(
                                    _v2state, "scanner v2 canary",
                                    _canary_err)
                            _v2bar = _pblock_v2.get("bar_time")
                            _v2done = getattr(
                                self, "_practice_v2_last_bar", None)
                            if _v2bar is not None and int(
                                    _v2bar) != (
                                    int(_v2done) if _v2done else None):
                                self._practice_v2_last_bar = int(_v2bar)
                                # Every evaluated M5 bar logged
                                # (shadow row; heartbeat aggregate
                                # every 12th) via the shared helper
                                # (2026-12-16 fix; identical path
                                # covered by the integration test).
                                for _v2row in _v2state.note_v2_bar(
                                        _pblock_v2, _v2verdict,
                                        int(_v2bar), route_armed):
                                    _pv2log.append_decision(_v2row)
                                if _v2verdict.get("eligible"):
                                    _v2state.shadow_signals += 1
                                # Auto-enable gate (amendment
                                # 2026-12-16 (2)): >=20 UNIQUE
                                # eligible signal IDs AND >=20
                                # resolved shadow outcomes AND
                                # invariants held AND zero errors.
                                # Zero signals never satisfies it.
                                _v2_ids = getattr(
                                    _v2state, "shadow_signal_ids", None)
                                if _v2_ids is None:
                                    _v2state.shadow_signal_ids = _v2_ids = set()
                                _sig_id_now = (
                                    "practice_v2|%d|%s|%s" % (
                                        int(_v2bar),
                                        _pblock_v2.get("trigger") or "?",
                                        _pblock_v2.get("direction") or "?"))
                                # Unique-signal counting is
                                # ELIGIBLE-only (amendment (2)):
                                # every evaluated bar is logged,
                                # but only eligible signals count
                                # toward the 20.
                                if _v2verdict.get("eligible"):
                                    _v2_ids.add(_sig_id_now)
                                # Rehydrate durable pending/outcomes
                                # once per process (amendment (5)):
                                # restarts never lose shadow evidence.
                                if not getattr(self, "_v2_rehydrated", False):
                                    self._v2_rehydrated = True
                                    try:
                                        from execution.practice_v2_manager \
                                            import load_pending as _v2_load_pend
                                        from execution.practice_v2_manager \
                                            import load_shadow_evidence as _v2_load_ev

                                        _pend_r = _v2_load_pend()
                                        if _pend_r and not getattr(
                                                _v2state, "shadow_pending", None):
                                            _v2state.shadow_pending = _pend_r
                                        _ev_r = _v2_load_ev()
                                        _m15_r = []
                                        _h1_r = []
                                        for _o_r in _ev_r["outcomes"]:
                                            if _o_r.get("canary"):
                                                continue
                                            _rec_r = {
                                                "r": float(_o_r.get("r_net") or 0),
                                                "day": _o_r.get("day"),
                                                "session": _o_r.get("session"),
                                                "expired": bool(_o_r.get("expired")),
                                            }
                                            if _o_r.get("variant") == "m15":
                                                _m15_r.append(_rec_r)
                                            elif _o_r.get("variant") == "h1":
                                                _h1_r.append(_rec_r)
                                        _v2state.shadow_outcomes = _m15_r
                                        _v2state.shadow_outcomes_h1 = _h1_r
                                        _v2state.note_shadow_outcomes(_m15_r)
                                        for _sid_r, _srec_r in (
                                                _ev_r["signals"] or {}).items():
                                            if not _srec_r.get("canary"):
                                                _v2_ids.add(_sid_r)
                                    except Exception as _rehyd_err:
                                        from execution.practice_v2_manager \
                                            import log_v2_error as _v2_log_rehyd

                                        _v2_log_rehyd(
                                            _v2state,
                                            "scanner v2 rehydrate",
                                            _rehyd_err)
                                # Resolve pending shadow outcomes
                                # on later bars (costs incl.) and
                                # refresh the safety floor.
                                try:
                                    _pend = getattr(
                                        _v2state, "shadow_pending", None)
                                    if _pend is None:
                                        _v2state.shadow_pending = _pend = []
                                    if _v2verdict.get("eligible"):
                                        from execution.practice_v2_manager \
                                            import append_shadow_event as _v2_app_ev
                                        from execution.practice_v2_manager \
                                            import session_of_bar as _sess_of_bar2

                                        _sess_now = _sess_of_bar2(int(_v2bar))
                                        _day_now = time.strftime(
                                            "%Y-%m-%d",
                                            time.gmtime(int(_v2bar)))
                                        _pend.append({
                                            "signal_id": _sig_id_now,
                                            "block": _pblock_v2,
                                            "day": _day_now,
                                            "session": _sess_now,
                                            "canary": False,
                                            "done": {},
                                        })
                                        _v2_app_ev({
                                            "event": "signal",
                                            "signal_id": _sig_id_now,
                                            "day": _day_now,
                                            "session": _sess_now,
                                            "bar_time": int(_v2bar),
                                            "ts": time.time(),
                                            "canary": False,
                                            "retro": False,
                                            "block": _pblock_v2,
                                        })
                                    from execution.practice_v2_manager \
                                        import m5_bars_for_resolve as _m5_for_resolve

                                    _raw_now = (
                                        getattr(self, "_last_raw_candles", {})
                                        or {}).get("XAUUSD")
                                    _m5_cache = getattr(
                                        self, "_v2_m5_cache", None)
                                    if (_raw_now is None
                                            or not (_raw_now.get("M5") or [])):
                                        _now_c = time.time()
                                        if (_m5_cache is not None
                                                and _now_c - _m5_cache[0] < 300):
                                            _raw_now = {"M5": _m5_cache[1]}
                                        else:
                                            def _hist_loader():
                                                from data import history as _hist_mod

                                                return _hist_mod.read_rows(
                                                    "XAUUSD", "M5") or []

                                            _hist_bars = _m5_for_resolve(
                                                None, loader=_hist_loader)
                                            self._v2_m5_cache = (
                                                _now_c, _hist_bars)
                                            _raw_now = {"M5": _hist_bars}
                                    _m5_now = _m5_for_resolve(_raw_now)
                                    if _pend and not _m5_now:
                                        _nb_at = float(getattr(
                                            _v2state, "_nobars_logged_at", 0)
                                            or 0)
                                        if time.time() - _nb_at > 3600:
                                            _v2state._nobars_logged_at = (
                                                time.time())
                                            from execution.practice_v2_manager \
                                                import log_v2_error as _v2_log_err6

                                            _v2_log_err6(
                                                _v2state,
                                                "scanner v2 resolver: no M5 bars available",
                                                RuntimeError(
                                                    "shadow resolution "
                                                    "starved: raw candles "
                                                    "and history both empty"))
                                    _resolved_now = []
                                    _still = []
                                    for _item in _pend:
                                        _done = _item.setdefault("done", {})
                                        for _variant in ("m15", "h1"):
                                            if _done.get(_variant):
                                                continue
                                            _o = _pv2.shadow_outcome(
                                                _item["block"], _variant,
                                                _m5_now, span_seconds=300)
                                            if _o and _o.get("exit_kind") != "unresolved" \
                                                    and _o.get("r_net") is not None:
                                                _done[_variant] = True
                                                _orec = {
                                                    "r": float(_o["r_net"]),
                                                    "day": _item.get("day"),
                                                    "session": _item.get("session"),
                                                    "expired": bool(_o.get("expired")),
                                                }
                                                if _variant == "m15":
                                                    _resolved_now.append(_orec)
                                                else:
                                                    _h1_list = getattr(
                                                        _v2state,
                                                        "shadow_outcomes_h1",
                                                        None)
                                                    if _h1_list is None:
                                                        _v2state.shadow_outcomes_h1 = _h1_list = []
                                                    _h1_list.append(_orec)
                                                try:
                                                    from execution.practice_v2_manager \
                                                        import append_shadow_event as _v2_app_out

                                                    _v2_app_out({
                                                        "event": "outcome",
                                                        "signal_id": _item.get("signal_id"),
                                                        "variant": _variant,
                                                        "exit_kind": _o.get("exit_kind"),
                                                        "expired": bool(_o.get("expired")),
                                                        "net": _o.get("net"),
                                                        "r_net": _o.get("r_net"),
                                                        "day": _item.get("day"),
                                                        "session": _item.get("session"),
                                                        "canary": bool(_item.get("canary")),
                                                        "retro": bool(_item.get("retro")),
                                                        "resolved_at": time.time(),
                                                    })
                                                except Exception:
                                                    pass
                                                if _item.get("canary") and _variant == "m15":
                                                    try:
                                                        from execution.practice_v2_manager \
                                                            import write_canary_state as _v2_wcs

                                                        _v2_wcs({
                                                            "date": _item.get("day"),
                                                            "status": "ok",
                                                            "signal_id": _item.get("signal_id"),
                                                            "injected_at": _item.get("injected_at"),
                                                            "outcome_at": time.time(),
                                                            "exit_kind": _o.get("exit_kind"),
                                                        })
                                                    except Exception:
                                                        pass
                                        if not all(_done.get(_v) for _v in ("m15", "h1")):
                                            _still.append(_item)
                                    _v2state.shadow_pending = _still
                                    try:
                                        from execution.practice_v2_manager \
                                            import save_pending as _v2_save_pend

                                        _v2_save_pend(_still)
                                    except Exception:
                                        pass
                                    _all_res = list(getattr(
                                        _v2state, "shadow_outcomes", []) or [])
                                    _all_res.extend(_resolved_now)
                                    _v2state.shadow_outcomes = _all_res
                                    _v2state.note_shadow_outcomes(
                                        _all_res)
                                except Exception as _v2res_err:
                                    from execution.practice_v2_manager \
                                        import log_v2_error as _v2_log_err

                                    _v2_log_err(
                                        _v2state,
                                        "scanner v2 shadow resolve",
                                        _v2res_err)
                                _v2_resolved = int(getattr(
                                    _v2state, "shadow_resolved", 0) or 0)
                                # Safety floor (amendment (3)):
                                # selected variant net avg R after
                                # costs >= 0. Computed from logged
                                # shadow outcomes if present.
                                _v2_floor_avg_r = getattr(
                                    _v2state, "shadow_net_avg_r", None)
                                _v2_floor_ok = bool(
                                    _v2_floor_avg_r is not None
                                    and float(_v2_floor_avg_r) >= 0)
                                # Zero-errors condition reads the
                                # DECISION LOG (durable, includes
                                # analysis-path errors the scanner
                                # never sees) since evidence start,
                                # plus any in-process errors not yet
                                # logged. (2026-12-16 fix: the gate
                                # was blind because the analysis
                                # layer swallowed the exception.)
                                try:
                                    from execution.practice_v2_manager \
                                        import count_v2_errors as _v2_cnt_err
                                    from execution.practice_v2_manager \
                                        import evidence_start as _v2_ev_start

                                    _ev_ts_gate, _ = _v2_ev_start()
                                    _v2_errors_n = _v2_cnt_err(
                                        _pv2log.read_decisions(limit=5000),
                                        since_ts=_ev_ts_gate)
                                except Exception as _v2gate_err:
                                    from execution.practice_v2_manager \
                                        import log_v2_error as _v2_log_err2

                                    _v2_log_err2(
                                        _v2state,
                                        "scanner v2 flip-gate error count",
                                        _v2gate_err)
                                    _v2_errors_n = 999999
                                # Amendment (4) diversity + durable
                                # counts (amendment (5)): the gate
                                # reads the durable shadow log, not
                                # in-memory counters.
                                _v2_dc = {}
                                try:
                                    from execution.practice_v2_manager \
                                        import diversity_ok as _v2_diversity_ok
                                    from execution.practice_v2_manager \
                                        import durable_counts as _v2_durable_counts

                                    _v2_dc = _v2_durable_counts()
                                    _v2_div_ok, _v2_div_stats = (
                                        _v2_diversity_ok(
                                            _v2_dc.get("m15_outcomes") or []))
                                except Exception as _v2div_err:
                                    from execution.practice_v2_manager \
                                        import log_v2_error as _v2_log_err5

                                    _v2_log_err5(_v2state,
                                                 "scanner v2 diversity gate",
                                                 _v2div_err)
                                    _v2_div_ok, _v2_div_stats = False, {}
                                _v2_dc_floor = _v2_dc.get("floor_avg_r_m15")
                                _v2_floor_ok_dc = bool(
                                    _v2_dc_floor is not None
                                    and float(_v2_dc_floor) >= 0)
                                if (not getattr(
                                        config,
                                        "PRACTICE_V2_LIVE_ENABLED",
                                        False)
                                        and _v2_errors_n == 0
                                        and not _v2state.errors
                                        and _v2_div_ok
                                        and int(_v2_dc.get("unique") or 0) >= 20
                                        and int(_v2_dc.get("resolved_m15") or 0) >= 20
                                        and _v2_floor_ok_dc):
                                    config.PRACTICE_V2_LIVE_ENABLED = True
                                    _flip_msg = (
                                        "PRACTICE_V2 ACTIVE (demo "
                                        "account, not real money) "
                                        "at %s (shadow gate passed: "
                                        "%d signals, invariants "
                                        "held, zero errors)"
                                        % (time.strftime(
                                            "%Y-%m-%d %H:%M:%SZ",
                                            time.gmtime()),
                                           _v2state.shadow_signals))
                                    print("  " + _flip_msg, flush=True)
                                    try:
                                        import json as _json_flip
                                        import os as _os_flip

                                        _flip_path = _os_flip.path.join(
                                            str(getattr(
                                                config, "DATA_DIR",
                                                "data")),
                                            "practice_v2_live.json")
                                        _os_flip.makedirs(
                                            _os_flip.path.dirname(
                                                _flip_path),
                                            exist_ok=True)
                                        with open(_flip_path, "w",
                                                  encoding="utf-8") as _fh:
                                            _json_flip.dump({
                                                "live_since": time.time(),
                                                "shadow_signals": (
                                                    _v2state.shadow_signals),
                                                "errors": int(_v2_errors_n),
                                                "diversity": _v2_div_stats,
                                                "durable_unique": _v2_dc.get("unique"),
                                                "durable_resolved_m15": _v2_dc.get("resolved_m15"),
                                                "message": _flip_msg,
                                            }, _fh)
                                    except Exception:
                                        pass
                                    try:
                                        from core.reliability import (
                                            get_reliability)

                                        get_reliability(
                                        ).alerter.alert_health(_flip_msg)
                                    except Exception:
                                        pass
                            if (_v2verdict.get("eligible")
                                    and getattr(
                                        config,
                                        "PRACTICE_V2_LIVE_ENABLED",
                                        False)):
                                _cd_ok, _cd_reason = (
                                    _v2state.cooldown_ok())
                                if _cd_ok and _v2state.edge_state != "paused":
                                    _sig_v2 = _pv2.build_signal(
                                        _pxau_analysis,
                                        _v2verdict.get("plan") or {},
                                        variant="m15")
                                    _out_v2 = route.open(
                                        signal=_sig_v2,
                                        analysis=_pxau_analysis)
                                    if _out_v2.get("opened"):
                                        try:
                                            from execution import (
                                                audit as _vaudit)

                                            _vaudit.record(
                                                "practice_v2_action",
                                                extra={
                                                    "ticket": _out_v2.get(
                                                        "ticket"),
                                                    "action": "opened",
                                                    "variant": "m15",
                                                })
                                        except Exception:
                                            pass
                            # Silent-failure watchdog (2026-12-16):
                            # detector evaluated zero M5 bars for
                            # >2h while market open + armed + MT5
                            # connected -> banner row + alert.
                            try:
                                from execution.practice_v2_manager \
                                    import evidence_start as _v2_ev_wd
                                from execution.practice_v2_manager \
                                    import watchdog_due as _v2_wd_due

                                _ev_ts_wd, _ev_iso_wd = _v2_ev_wd()
                                _last_ev_wd = float(getattr(
                                    _v2state, "last_eval_at", 0) or 0)
                                if not _last_ev_wd and _ev_ts_wd:
                                    _last_ev_wd = float(_ev_ts_wd)
                                _mkt_open_wd = True
                                try:
                                    from data.provenance import (
                                        market_open as _mkt_open_fn)

                                    _mkt_open_wd = bool(_mkt_open_fn())
                                except Exception:
                                    pass
                                if _v2_wd_due(
                                        _last_ev_wd,
                                        market_open=_mkt_open_wd,
                                        armed=bool(route_armed),
                                        connected=snapshot is not None):
                                    _fired_wd = float(getattr(
                                        _v2state, "watchdog_fired_at", 0)
                                        or 0)
                                    if time.time() - _fired_wd > 7200:
                                        _v2state.watchdog_fired_at = (
                                            time.time())
                                        _wd_msg = (
                                            "V2 SILENT FAILURE WATCHDOG: "
                                            "the practice_v2 detector "
                                            "has evaluated zero M5 bars "
                                            "for over 2 hours (last "
                                            "evaluation %s, evidence "
                                            "start %s) while the market "
                                            "is open, MiG is armed and "
                                            "MT5 is connected. Check "
                                            "the v2 detector path; "
                                            "shadow evidence is NOT "
                                            "accumulating."
                                            % (time.strftime(
                                                "%Y-%m-%d %H:%M:%SZ",
                                                time.gmtime(_last_ev_wd))
                                               if _last_ev_wd else "never",
                                               _ev_iso_wd or "unrecorded"))
                                        print("  " + _wd_msg, flush=True)
                                        _pv2log.append_decision({
                                            "decision": "watchdog",
                                            "stage": "v2_silent_failure",
                                            "lane": "practice_v2",
                                            "gate": None,
                                            "reason": _wd_msg,
                                            "app_running": True,
                                            "route_armed": True,
                                            "mt5_connected": True,
                                        })
                                        try:
                                            from core.reliability import (
                                                get_reliability)

                                            get_reliability(
                                            ).alerter.alert_health(_wd_msg)
                                        except Exception:
                                            pass
                            except Exception as _wd_err:
                                from execution.practice_v2_manager \
                                    import log_v2_error as _v2_log_err3

                                _v2_log_err3(
                                    _v2state, "scanner v2 watchdog",
                                    _wd_err)
                        except Exception as _v2err:
                            try:
                                _vs = getattr(
                                    self, "_practice_v2_state", None)
                                if _vs is not None:
                                    from execution.practice_v2_manager \
                                        import log_v2_error as _v2_log_err4

                                    _v2_log_err4(
                                        _vs, "scanner v2 block", _v2err)
                            except Exception:
                                pass

                        # Reluctance counting per H1 decision (not
                        # per pass): the counter finalises one
                        # outcome per H1 bar - fill, or the last
                        # refusal stage when the window expires.
                        try:
                            from execution.practice_lane import (
                                DecisionCounter as _DecisionCounter)

                            _counter = getattr(
                                self, "_practice_counter", None)
                            if _counter is None:
                                self._practice_counter = _counter = (
                                    _DecisionCounter())
                            _pblock_now = (
                                _pxau_analysis.get("practice") or {})
                            _pstage_now = str(
                                _presult.get("stage") or
                                _pblock_now.get("stage") or "")
                            if _presult.get("eligible") and not (
                                    _presult.get("opened")):
                                _pstage_now = "route_gate"
                            _events = _counter.observe(
                                _pblock_now.get("bar_time"),
                                _pstage_now,
                                str(_presult.get("reason") or ""),
                                opened=bool(_presult.get("opened")))
                            if _events:
                                from core.reliability import (
                                    get_reliability)

                                _rel_meter = get_reliability()
                                for _event in _events:
                                    if _event[0] == "signal":
                                        _rel_meter.meter.record_signal()
                                    elif _event[0] == "opened":
                                        _rel_meter.meter.record_opened()
                                    elif _event[0] == "blocked":
                                        _rel_meter.observe_block(
                                            _event[1], _event[2],
                                            symbol="XAUUSD")

                            # Deadline check (owner 2026-12-14):
                            # after armed + first-order confirmed,
                            # by the second H1 close either a
                            # practice position opened or the
                            # exact blocking reason+fix was shown
                            # (trace/decision row) and alerted
                            # (observe_block above). Counted here
                            # from counter finalisations only.
                            _dl_active = bool(
                                getattr(config,
                                        "PRACTICE_PARAMS_CONFIRMED",
                                        False)
                                and (route.ledger.state or {}).get(
                                    "first_order_confirmed"))
                            _dl = getattr(
                                self, "_practice_deadline", None)
                            if _dl is None:
                                _dl = {
                                    "closes": 0, "opened": False,
                                    "alerted": False,
                                    "last_reason": "",
                                }
                                try:
                                    import json as _json_dl
                                    import os as _os_dl

                                    _dl_path = _os_dl.path.join(
                                        str(getattr(
                                            config, "DATA_DIR", "data")),
                                        "practice_deadline.json")
                                    if _os_dl.path.exists(_dl_path):
                                        with open(_dl_path, encoding="utf-8") as _fh:
                                            _saved_dl = _json_dl.load(_fh)
                                        if isinstance(_saved_dl, dict):
                                            _dl.update(_saved_dl)
                                except Exception:
                                    pass
                                self._practice_deadline = _dl
                            _dl["updated_at"] = time.time()
                            if _dl_active:
                                for _event in _events or []:
                                    if _event[0] == "signal":
                                        _dl["closes"] += 1
                                    elif _event[0] == "opened":
                                        _dl["opened"] = True
                                    elif _event[0] == "blocked":
                                        _dl["alerted"] = True
                                        _dl["last_reason"] = _event[2]
                            _dl_status = (
                                "met (position opened)"
                                if _dl["opened"] else
                                "met (blocked reason alerted)"
                                if _dl["alerted"] else
                                "pending (%d/2 H1 closes)"
                                % _dl["closes"])
                            _pdecision_practice = (
                                _pdecision.get("practice")
                                if isinstance(_pdecision, dict)
                                else None)
                            if isinstance(_pdecision_practice, dict):
                                _pdecision_practice["deadline"] = {
                                    "closes": _dl["closes"],
                                    "opened": _dl["opened"],
                                    "alerted": _dl["alerted"],
                                    "status": _dl_status,
                                    "last_reason": _dl["last_reason"],
                                }
                            try:
                                import json as _json_dl2
                                import os as _os_dl2

                                _dl_dir = str(getattr(
                                    config, "DATA_DIR", "data"))
                                _os_dl2.makedirs(_dl_dir, exist_ok=True)
                                _dl_tmp = _os_dl2.path.join(
                                    _dl_dir, "practice_deadline.json.tmp")
                                with open(_dl_tmp, "w", encoding="utf-8") as _fh:
                                    _json_dl2.dump(_dl, _fh)
                                _os_dl2.replace(
                                    _dl_tmp,
                                    _os_dl2.path.join(
                                        _dl_dir, "practice_deadline.json"))
                            except Exception:
                                pass
                            # Persistent per-H1 decision log.
                            try:
                                from core import (
                                    practice_decision_log as _pdl2)
                                from execution.practice_lane import (
                                    gate_class as _lane_gate_class)

                                for _event in _events or []:
                                    if _event[0] == "opened":
                                        _pdl2.append_decision({
                                            "bar_time": _pblock_now.get(
                                                "bar_time"),
                                            "decision": "opened",
                                            "stage": "ready",
                                            "gate": None,
                                            "reason": str(
                                                _presult.get("reason")
                                                or "")[:400],
                                            "app_running": True,
                                            "route_armed": bool(
                                                route_armed),
                                            "mt5_connected": True,
                                            "ticket": (
                                                (_presult.get("outcome")
                                                 or {}).get("ticket")),
                                        })
                                    elif _event[0] == "blocked":
                                        _pdl2.append_decision({
                                            "bar_time": _pblock_now.get(
                                                "bar_time"),
                                            "decision": "blocked",
                                            "stage": _pstage_now,
                                            "gate": _event[1],
                                            "class": _lane_gate_class(
                                                _event[1]),
                                            "reason": str(
                                                _event[2])[:400],
                                            "app_running": True,
                                            "route_armed": bool(
                                                route_armed),
                                            "mt5_connected": True,
                                        })
                            except Exception:
                                pass
                        except Exception:
                            pass
                except Exception:
                    # The practice lane must never stop the scanner.
                    pass

        # A new candle may have closed during this pass, so the
        # chart cache is dropped rather than served stale for its
        # full lifetime.
        try:
            from server import clear_candle_cache

            clear_candle_cache()
        except Exception:
            pass

        self.results = results
        self.last_scan = time.time()
        self.duration = round(time.time() - started, 2)
        self.scan_count += 1
        self.last_error = None

        # ---- Reap finished AI reviews ----------------------------
        #
        # After self.results is assigned, not before. Reaping earlier
        # meant attaching each opinion to the previous pass's
        # analysis - the instrument names line up, so it would have
        # looked like it worked while showing a stale verdict beside
        # a current score.
        try:
            self._reap_ai()
        except Exception:
            pass

        # Reliability daily summary (once per UTC day, incl. the
        # reluctance meter). Observe-only; never blocks the pass.
        try:
            from core.reliability import get_reliability

            _rel = get_reliability()

            def _daily_lines(day, _rel=_rel):
                import datetime as _dt

                _meter = _rel.meter.snapshot(day)
                _start = _dt.datetime.fromisoformat(
                    day).replace(
                    tzinfo=_dt.timezone.utc).timestamp()
                _net = sum(
                    float(r.get("net") or 0)
                    for r in _rel.live_trades()
                    if float(r.get("at") or 0) >= _start)
                _guard = _rel.guard.snapshot()
                lines = [
                    "Signals seen: %s | opened: %s | blocked: %s "
                    "(%s%% of signals)"
                    % (_meter["signals"], _meter["opened"],
                       _meter["blocked_total"],
                       _meter["blocked_pct_of_signals"]),
                    "Today realised net (current version): %+.2f USD"
                    % _net,
                    "Drawdown tier: %s (%.2f%% realised DD)"
                    % (_guard["tier"], _guard["dd_pct"]),
                ]
                for _gate, _row in list(
                        _meter["per_gate"].items())[:6]:
                    lines.append(
                        "  blocked by %s: %s (%s%%) - %s"
                        % (_gate, _row["count"], _row["share_pct"],
                           _row["last_reason"] or "no reason recorded"))
                if _meter["flagged_over_threshold"]:
                    lines.append(
                        "FLAGGED >%s%% blocked: %s"
                        % (_meter["flag_threshold_pct"],
                           ", ".join(f["gate"] for f in
                                     _meter["flagged_over_threshold"])))
                return lines

            _rel.maybe_daily_summary(_daily_lines)
        except Exception:
            pass

        if route_armed:
            # The paper autopilot's counters stay untouched, so the
            # dashboard can show one venue's activity without the
            # other's numbers moving underneath it.
            route.record_pass({
                "instruments": len(results),
                "signals": signals,
                "opened": sum(1 for e in executed if e.get("opened")),
                "decisions": dict(self._decisions),
            })

        else:
            autopilot.last_decisions = dict(self._decisions)
            autopilot.record_pass(
                self._outcome(len(results), signals, executed)
            )

        return {
            "ok": True,
            "duration": self.duration,
            "instruments": len(results),
            "signals": signals,
            "opened": sum(1 for e in executed if e.get("opened")),
        }

    def _outcome(self, instruments, signals, executed):
        return {
            "instruments": instruments,
            "signals": signals,
            "opened": sum(1 for e in executed if e.get("opened")),
            "executed": executed,
        }

    # -------------------------------------------------------
    # AI GATING
    # -------------------------------------------------------

    def _should_ask_ai(self, analysis):
        """
        Only spend an AI call when there is a real question.

        A scan walking fourteen instruments would exhaust the rate
        limit in a single pass, so neutral markets and distant scores
        are skipped.
        """
        if not config.AI_ENABLED:
            return False

        # Availability is decided by the analyst, which knows about
        # both providers and the fallback order. Gating on a single
        # provider's key here meant the scanner never asked the AI at
        # all once the primary moved to OpenRouter and Gemini had no
        # key: silent, total, and invisible. The AI panel would be
        # blank with nothing in the status saying why.
        if not ai_analyst._providers():
            return False

        overall = analysis.get("overall") or {}

        if overall.get("bias") not in ("BULLISH", "BEARISH"):
            return False

        if overall.get("conflicting"):
            return True

        # The score gate is disabled (MIN_SIGNAL_SCORE is None), so there is
        # no score floor for the 0.7 scaling to apply to. Directional
        # signals reach the AI the same way conflicting ones already do
        # above. Guarded because `None * 0.7` raised TypeError and
        # took down every scan on a directional, non-conflicting signal.
        threshold = config.MIN_SIGNAL_SCORE

        if threshold is None:
            return True

        return overall.get("score", 0) >= (threshold * 0.7)

    # -------------------------------------------------------
    # STATUS
    # -------------------------------------------------------

    def status(self):
        broker = get_broker()

        return {
            "running": self.running,
            "last_scan": self.last_scan,
            "duration": self.duration,
            "scan_count": self.scan_count,
            "last_error": self.last_error,
            "interval": config.SCAN_INTERVAL_SECONDS,
            "instruments_scanned": len(self.results),
            "open_positions": len(broker.open_positions()),
            "basket": self._basket,
            "basket_status": get_basket_manager().status(),
            "ranking": self._ranking,
            "ranking_note": ranking.note(),
            "latency": latency_summary(),
            "latency_by_instrument": latency_report(),
            "ai_pending": len(self._ai_threads),
            # Reliability visibility (observe-only): latest tick
            # read and heavy-pass misses, for stall detection.
            "last_tick": getattr(self, "last_tick", None),
            "missed_intervals": getattr(self, "missed_intervals", 0),
        }


_scanner = Scanner()


def get_scanner():
    return _scanner
