"""
Reliability hub: one place that wires alerts, the drawdown
guard, reluctance meter, slippage tracker and the external
heartbeat monitor together. Observe-first: every handler here
is best-effort and swallows its own errors so a reliability
failure can never disturb trading. The ONLY blocking call in
this layer is the drawdown guard's entry_gate (consulted by
the route before a NEW entry; it cannot touch open positions).

The background monitor thread (start_background) runs the
dead-man's switch: pings Healthchecks every minute while
healthy, pings /fail on scanner stall / MT5 drop / RED sync,
alerts Telegram once per incident episode, and feeds the
drawdown guard the realised balance. Callbacks for scanner
status, sync status and balance are injected by server.serve()
so this module stays free of server imports.
"""

import datetime
import json
import os
import threading
import time

import config
from core import alerts as alerts_mod
from core import monitors as monitors_mod
from core import reluctance as reluctance_mod
from core.heartbeat import HealthchecksPinger
from execution.drawdown_guard import get_guard
from execution.exit_manager import symbol_mode


def _state_path():
    configured = getattr(config, "RELIABILITY_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "reliability", "state.json")


def outage_path():
    """Append-only outage log (VPS decision evidence, Item 5 of
    the pre-arm checklist): one JSONL row per incident start/end."""
    configured = getattr(config, "OUTAGE_LOG_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "reliability", "outages.jsonl")


def read_outages(path=None):
    rows = []
    try:
        with open(path or outage_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
    except OSError:
        return []
    return rows


def _utc_day(epoch=None):
    moment = datetime.datetime.fromtimestamp(
        time.time() if epoch is None else epoch,
        datetime.timezone.utc)
    return moment.date().isoformat()


class ReliabilityService:
    def __init__(self, alerter=None, guard=None, meter=None,
                 slippage=None, pinger=None, state_path=None):
        self.alerter = alerter or alerts_mod.TelegramAlerter()
        self.guard = guard or get_guard()
        self.meter = meter or reluctance_mod.get_meter()
        self.slippage = slippage or monitors_mod.SlippageTracker()
        self.pinger = pinger or HealthchecksPinger()
        self._path = state_path or _state_path()
        self._lock = threading.Lock()
        self._state = self._load()
        self.last_monitor_at = None
        self.last_healthy = None
        self.last_monitor_error = None
        self._health_alerts_at = {}   # kind -> epoch (in-memory dedupe)
        self._open_incidents = {}     # outage kind -> {"since", "detail"}
        self._block_alert_seen = set()  # (day, gate, reason) telegram dedupe
        self._monitor_thread = None
        self._monitor_stop = threading.Event()

    # -- persistence --------------------------------------------------

    def _load(self):
        defaults = {
            "live_closed": [], "last_daily_summary_day": None,
            "red_sync_active": False, "selftest_last": None,
        }
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                defaults.update(data)
        except Exception:
            pass
        return defaults

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, indent=1, default=str)
            os.replace(tmp, self._path)
        except Exception:
            pass

    # -- event handlers (called from route/scanner hooks) -------------

    def on_opened(self, symbol, direction, lots, entry, ticket,
                  stop=None, target=None, expected=None,
                  contract=None, spread_usd=None, mode=None,
                  regime_note=None):
        try:
            if expected is not None and contract:
                self.slippage.record(
                    symbol, direction, expected, entry, contract,
                    lots, spread_usd=spread_usd, ticket=ticket)
            self.meter.record_opened()
            self.alerter.alert_opened(
                symbol=symbol, direction=direction, lots=lots,
                entry=entry, ticket=ticket, stop=stop, target=target,
                mode=mode or symbol_mode(symbol),
                regime_note=regime_note)
        except Exception:
            pass

    def on_closed(self, symbol, direction, lots, net, reason,
                  ticket=None, r=None, version=None, at=None,
                  mode=None, exit_price=None):
        try:
            with self._lock:
                self._state["live_closed"].append({
                    "symbol": str(symbol or "").upper(),
                    "direction": str(direction or ""),
                    "lots": lots, "net": float(net or 0.0),
                    "r": r, "reason": str(reason or ""),
                    "version": version
                    or getattr(config, "STRATEGY_VERSION_TAG", None),
                    "mode": mode or symbol_mode(symbol),
                    "ticket": ticket,
                    "at": time.time() if at is None else at,
                })
                self._state["live_closed"] = \
                    self._state["live_closed"][-1000:]
                self._save()
            self.alerter.alert_closed(
                symbol=symbol, direction=direction, lots=lots,
                net_pnl=net, reason=reason, ticket=ticket,
                mode=mode or symbol_mode(symbol))

            # Trade review (additive recording only, Lab item 4).
            try:
                from core import trade_review as _trade_review

                _lab_tag = getattr(
                    config, "GOLD_INTRADAY_LAB_TAG", "gold_intraday_lab")
                _source = ("manual" if version == "manual"
                           else "lab" if version == _lab_tag else "bot")
                _trade_review.capture_exit(
                    _source, ticket, symbol, exit_price,
                    at if at is not None else time.time(),
                    reason, net=net, r=r)
            except Exception:
                pass
        except Exception:
            pass

    def on_rejection(self, symbol, reason, gate="route"):
        try:
            self.meter.record_blocked(gate, reason)
            self.alerter.alert_rejection(symbol=symbol, reason=reason)
        except Exception:
            pass

    def observe_block(self, gate, reason, symbol=None):
        """
        Scanner-side block: always metered; Telegram-alerted at
        most once per (day, gate, reason) so per-pass pre-check
        refusals inform without flooding. Route-level send
        refusals still alert every time via on_rejection.
        """
        try:
            self.meter.record_blocked(gate, reason)
            key = (_utc_day(), str(gate), str(reason or "")[:80])
            if key in self._block_alert_seen:
                return False
            self._block_alert_seen.add(key)
            return bool(self.alerter.alert_rejection(
                symbol=symbol or gate, reason=reason))
        except Exception:
            return False

    def on_tier_transition(self, event):
        try:
            self.alerter.alert_tier(
                event.get("tier"), event.get("dd_pct"),
                "drawdown tier changed from %s"
                % event.get("previous_tier"))
        except Exception:
            pass

    def check_red_sync(self, state, message):
        """Alert once per RED episode (edge-triggered)."""
        red = str(state or "").lower() == "red"
        with self._lock:
            was_active = bool(self._state.get("red_sync_active"))
            self._state["red_sync_active"] = red
            if red != was_active:
                self._save()
        if red and not was_active:
            try:
                self.alerter.alert_red_sync(message)
            except Exception:
                pass
        return red

    def alert_health_once(self, kind, message, cooldown=3600):
        now = time.time()
        last = self._health_alerts_at.get(kind) or 0
        if now - last < cooldown:
            return False
        self._health_alerts_at[kind] = now
        try:
            return bool(self.alerter.alert_health(message))
        except Exception:
            return False

    def maybe_daily_summary(self, build_lines, day=None):
        """
        Send the daily summary (incl. reluctance meter) once per
        UTC day. build_lines(day) -> list[str]; sending is
        claimed before building so a crash cannot double-send.
        """
        # Dormant alerter: do not consume the day. Once creds are
        # configured the summary can still send the same day.
        if not self.alerter.configured:
            return False
        key = _utc_day() if day is None else str(day)[:10]
        with self._lock:
            if self._state.get("last_daily_summary_day") == key:
                return False
            self._state["last_daily_summary_day"] = key
            self._save()
        try:
            lines = build_lines(key) or []
        except Exception:
            return False
        try:
            return bool(self.alerter.alert_daily_summary(lines))
        except Exception:
            return False

    # -- live stats ----------------------------------------------------

    def live_trades(self, version=None):
        version = version or getattr(
            config, "STRATEGY_VERSION_TAG", None)
        with self._lock:
            rows = list(self._state.get("live_closed") or [])
        return [r for r in rows if r.get("version") == version]

    def live_stats(self, version=None):
        version = version or getattr(
            config, "STRATEGY_VERSION_TAG", None)
        return monitors_mod.live_vs_backtest(
            self.live_trades(version), version)

    def live_pf(self, version=None):
        stats = self.live_stats(version)
        return stats.get("profit_factor"), int(stats.get("trades") or 0)

    # -- /status text (Telegram + dashboard share the shape) ----------

    def format_status(self, parts):
        lines = ["[ALgO-CORTEX %s] Status"
                 % self.alerter.version_prefix()]
        for label, value in parts or []:
            lines.append("%s: %s" % (label, value))
        return "\n".join(lines)

    # -- background monitor (dead-man's switch driver) -----------------

    def start_background(self, scanner_status_fn, sync_status_fn,
                         balance_fn, live_pf_fn=None):
        if self._monitor_thread and self._monitor_thread.is_alive():
            return self._monitor_thread
        self._monitor_stop.clear()
        thread = threading.Thread(
            target=self._monitor_loop,
            args=(scanner_status_fn, sync_status_fn, balance_fn,
                  live_pf_fn),
            daemon=True, name="algo-cortex-reliability-monitor")
        thread.start()
        self._monitor_thread = thread
        return thread

    def stop_background(self):
        self._monitor_stop.set()

    def _monitor_loop(self, scanner_status_fn, sync_status_fn,
                      balance_fn, live_pf_fn):
        interval = max(10, int(getattr(
            config, "HEARTBEAT_INTERVAL_SECONDS", 60) or 60))
        while not self._monitor_stop.is_set():
            try:
                self._monitor_cycle(scanner_status_fn, sync_status_fn,
                                    balance_fn, live_pf_fn)
            except Exception as error:
                self.last_monitor_error = str(error)
            self._monitor_stop.wait(interval)

    def _log_outage(self, kind, event, detail, ts, duration_s=None):
        row = {"ts": ts, "kind": kind, "event": event,
               "detail": str(detail or "")[:300]}
        if duration_s is not None:
            row["duration_s"] = round(float(duration_s), 1)
        try:
            path = outage_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
        except Exception:
            pass

    def _update_incidents(self, kinds, now):
        """Open/close outage incidents from this cycle's kinds.
        kinds: {kind: detail} currently unhealthy. Appends
        start/end rows to the outage log (VPS evidence)."""
        for kind in list(self._open_incidents):
            if kind not in kinds:
                since = self._open_incidents.pop(kind)["since"]
                self._log_outage(kind, "end", kinds.get(kind, ""),
                                 now, duration_s=now - since)
        for kind, detail in (kinds or {}).items():
            if kind not in self._open_incidents:
                self._open_incidents[kind] = {
                    "since": now, "detail": str(detail)}
                self._log_outage(kind, "start", detail, now)

    def _monitor_cycle(self, scanner_status_fn, sync_status_fn,
                       balance_fn, live_pf_fn=None):
        now = time.time()
        self.last_monitor_at = now
        problems = []
        kinds = {}

        scanner = {}
        try:
            scanner = scanner_status_fn() or {}
        except Exception as error:
            problems.append("scanner status unreadable: %s" % error)
            kinds["mig_scanner"] = problems[-1]
        stall_after = float(getattr(
            config, "SCANNER_STALL_ALERT_SECONDS", 300) or 300)
        if scanner:
            last_scan = scanner.get("last_scan")
            if not scanner.get("running"):
                problems.append("scanner is not running")
                kinds["mig_scanner"] = "scanner is not running"
            elif last_scan and now - float(last_scan) > stall_after:
                problems.append(
                    "scanner stalled: last pass %.0fs ago"
                    % (now - float(last_scan)))
                kinds["mig_scanner"] = problems[-1]
                self.alert_health_once(
                    "scanner_stall",
                    "Scanner stall: last completed pass %.0fs ago "
                    "(threshold %.0fs). MiG may be wedged."
                    % (now - float(last_scan), stall_after))

        sync = {}
        try:
            sync = sync_status_fn() or {}
        except Exception as error:
            problems.append("sync status unreadable: %s" % error)
            kinds["mt5_sync"] = problems[-1]
        if sync.get("state") == "red":
            message = sync.get("message") or "RED sync light."
            problems.append("RED sync: %s" % message)
            kinds["mt5_sync"] = message
            self.check_red_sync("red", message)
        elif sync:
            self.check_red_sync(sync.get("state"), "")

        balance = None
        try:
            balance = balance_fn()
        except Exception:
            balance = None
        if balance is not None:
            pf, closed_count = (None, 0)
            if live_pf_fn is not None:
                try:
                    pf, closed_count = live_pf_fn()
                except Exception:
                    pf, closed_count = None, 0
            else:
                pf, closed_count = self.live_pf()
            self.guard.evaluate(balance, live_pf=pf,
                                live_closed_trades=closed_count)

        healthy = not problems
        self.last_healthy = healthy
        if self.pinger.configured:
            sent = self.pinger.ping_ok() if healthy \
                else self.pinger.ping_fail()
            if sent is False:
                kinds["internet_or_healthchecks"] = (
                    "heartbeat ping delivery failed: %s"
                    % self.pinger.last_error)
        self._update_incidents(kinds, now)
        return healthy


_service = None
_service_lock = threading.Lock()


def get_reliability():
    global _service
    with _service_lock:
        if _service is None:
            service = ReliabilityService()
            # Route guard tier transitions into Telegram alerts.
            guard = service.guard
            if getattr(guard, "_on_transition", None) is None:
                guard._on_transition = service.on_tier_transition
            _service = service
        return _service
