"""
Watch the internal autopilot for the 24-hour paper run.
=======================================================

Why this exists
---------------

tools/session_watch.py watches tools/paper_session.py. That is the
EXTERNAL book, which was abandoned on 2026-10-12. The run in progress
is the internal autopilot inside the dashboard process, so the old
watcher was guarding a process that no longer exists and would have
reported the live system as fine no matter how badly it was failing.

This watches what is actually running:

    the dashboard process and the port it serves on
    whether the autopilot is still enabled
    the recovery snapshot, and how stale it is
    daily loss against the 2.5% warn and the 3.0% governor
    closed trades against the 50-trade minimum
    whether signals are still being evaluated at all

The last one is the quiet failure. A bot that has stopped thinking
looks exactly like a bot in a quiet market: no trades, no errors, no
output. Nothing crashes, so nothing alerts. Only a clock notices.

Auto-restart is OFF by default
-----------------------------

Restarting the dashboard is how the paper book was lost on
2026-10-12. It is also what tests/test_execution.py did, by writing
through the broker singleton. Both times the account came back empty.

So this alerts and waits by default. Pass --auto-restart to let it
restart the dashboard, and understand that it is trading the
availability of your evidence for unattended uptime. That is not a
trade this project should make on its own.

Run:
    python tools/autopilot_watch.py --minutes 1440
    python tools/autopilot_watch.py --minutes 1440 --auto-restart
    python tools/autopilot_watch.py --once          # status, no loop
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

import config  # noqa: E402

BASE = "http://127.0.0.1:8000"
LOGS = Path("logs")
ALERTS = LOGS / "session_alerts.log"

# One line, rewritten every pass, so a person can check whether the
# engine is alive without reading a log for alerts. The dashboard is
# served BY the engine, so when the engine dies the dashboard dies with
# it; this file is the record that survives. Its own timestamp is the
# second half of the check: a stale line means the WATCHER died, which
# is a different failure and equally worth seeing.
STATUS = LOGS / "watcher_status.txt"

# Warn before the governor fires, not at it. 3.0% stops trading;
# hearing about it at 2.5% leaves time to decide whether that is the
# strategy working or the strategy failing.
DAILY_LOSS_WARN = 2.5
DAILY_LOSS_STOP = float(config.MAX_DAILY_LOSS_PERCENT)

# The user's floor: no verdict on the strategy before this many closed
# trades. Seven is a sample, not evidence.
TRADE_TARGET = 50

# A quiet market and a dead scanner look identical from outside.
SIGNAL_STALE_MINUTES = 120

# The snapshot is written on every broker change. If it has not moved
# in this long with no open positions, something is wrong upstream.
SNAPSHOT_STALE_MINUTES = 30


def utcnow():
    return datetime.now(timezone.utc)


def say(line):
    stamp = utcnow().strftime("%Y-%m-%d %H:%M:%S")
    LOGS.mkdir(exist_ok=True)
    with ALERTS.open("a", encoding="utf-8") as handle:
        handle.write("%sZ  %s\n" % (stamp, line))
    print(line, flush=True)


def get(path, timeout=12):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def write_status(report, alerts):
    """
    Overwrite the one-line watcher status.

    Written on every pass, healthy or not. A status file that is only
    written when something is wrong cannot answer "is the engine up?"
    and a file that is never rewritten looks identical to a dead
    watcher. The UTC timestamp is the freshness proof.
    """
    engine = report.get("engine") or "DOWN"
    stamp = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

    if engine == "UP":
        line = (
            "%s  ENGINE UP  balance=%s  equity=%s  open=%s  passes=%s  "
            "opened=%s  closed_this_run=%s  manual=%s  loss=%s%%  alerts=%d"
            % (
                stamp,
                report.get("balance"),
                report.get("equity"),
                report.get("open"),
                report.get("passes"),
                report.get("opened"),
                report.get("closed_this_run", 0),
                (
                    "?"
                    if report.get("manual_this_run") is None
                    else report.get("manual_this_run")
                ),
                report.get("daily_loss_pct", 0.0),
                len(alerts),
            )
        )
    else:
        line = (
            "%s  ENGINE DOWN  reason=%s  alerts=%d"
            % (stamp, report.get("error") or "dashboard is not answering",
               len(alerts))
        )

    try:
        LOGS.mkdir(exist_ok=True)
        STATUS.write_text(line + "\n", encoding="utf-8")
    except Exception:
        pass


def snapshot_path():
    return Path(config.DATA_DIR) / "paper_account.json"


def recent_close_minutes():
    """
    Minutes since the last trade closed. Big number if none ever.

    Used to decide whether an unwritten snapshot is suspicious. A file
    that is untouched because nothing happened is correct; a file that
    is untouched while trades are closing is not.
    """
    import sqlite3

    path = Path(config.DATABASE_PATH)
    if not path.exists():
        return 1e9

    con = sqlite3.connect(str(path))
    try:
        row = con.execute(
            "SELECT MAX(closed_at) FROM outcomes").fetchone()
    except Exception:
        return 1e9
    finally:
        con.close()

    latest = row[0] if row else None
    if not latest:
        return 1e9

    return (time.time() - float(latest)) / 60.0


def closed_count():
    """
    Trades closed since THIS run started, and the lifetime total.

    Not just the total. The outcomes table holds every trade this system
    has ever recorded - 24 rows - including an abandoned external
    session and manual tests from previous days. Counting those would
    report a 50-trade sample two days into a run that has taken 7
    trades, which is precisely the false confidence the minimum exists
    to prevent.

    The start time is written once to storage/session_run.json and
    reused, so the count survives a restart instead of resetting.
    """
    import sqlite3

    path = Path(config.DATABASE_PATH)
    if not path.exists():
        return 0, 0

    marker = Path("storage/session_run.json")
    started = {}
    if marker.exists():
        try:
            started = json.loads(marker.read_text(encoding="utf-8"))
        except Exception:
            started = {}

    if "started_at" not in started:
        started["started_at"] = utcnow().timestamp()
        started["note"] = (
            "Start of the paper run. The 50-trade minimum counts from "
            "here, not from the whole outcomes table."
        )
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(started, indent=2), encoding="utf-8")

    con = sqlite3.connect(str(path))
    try:
        since = con.execute(
            "SELECT COUNT(*) FROM outcomes WHERE closed_at >= ?",
            (float(started["started_at"]),),
        ).fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0]
    finally:
        con.close()

    return since, total


def check(autopilot=False):
    """
    One pass. Returns a list of alert strings; empty means healthy.

    Every check reports a value even when it is fine, because a monitor
    that prints nothing is indistinguishable from a monitor that is not
    running.
    """
    alerts = []
    report = {}

    # ---- dashboard reachable ------------------------------------
    try:
        account = get("/api/account")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return (
            ["dashboard is not answering on :8000 (%s)" % exc],
            {"engine": "DOWN", "error": str(exc)},
        )

    report["engine"] = "UP"
    report["balance"] = account.get("balance")
    report["equity"] = account.get("equity")
    report["open"] = account.get("open_positions")

    # ---- daily loss ---------------------------------------------
    balance = float(account.get("balance") or 0)
    equity = float(account.get("equity") or 0)
    starting = float((account.get("safety") or {}).get("starting_balance")
                     or balance or 1)

    drawdown_pct = ((starting - equity) / starting * 100.0
                    if starting else 0.0)
    report["daily_loss_pct"] = round(drawdown_pct, 2)

    if drawdown_pct >= DAILY_LOSS_STOP:
        alerts.append(
            "DAILY LOSS LIMIT HIT: %.2f%% (limit %.1f%%). Trading governor "
            "should have stopped." % (drawdown_pct, DAILY_LOSS_STOP))
    elif drawdown_pct >= DAILY_LOSS_WARN:
        alerts.append(
            "DAILY LOSS %.2f%% approaching the %.1f%% limit."
            % (drawdown_pct, DAILY_LOSS_STOP))

    # ---- autopilot still on -------------------------------------
    try:
        status = get("/api/control/paper-trading/status")
    except Exception as exc:
        status = {}
        alerts.append("autopilot status unreadable (%s)" % exc)

    report["passes"] = status.get("passes")
    report["opened"] = status.get("opened")
    report["autopilot"] = status.get("label")

    if status and "ON" not in str(status.get("label") or "").upper():
        alerts.append("autopilot is not enabled: %s"
                      % status.get("label"))

    # ---- operator closes this run --------------------------------
    # A run flattened by hand is not a strategy sample. The count is
    # read from the same report the dashboard shows and printed in the
    # status line, so contamination is visible without opening a tab
    # and without the ledger having to be reconstructed afterwards.
    try:
        activity = get("/api/paper/activity")
    except Exception:
        activity = {}

    run_summary = activity.get("summary") or {}
    report["manual_this_run"] = run_summary.get("run_manual_closed")
    report["run_label"] = run_summary.get("run_label")

    if report["manual_this_run"]:
        alerts.append(
            "RUN CONTAMINATED: %s operator close(s) of %s in %s."
            % (report["manual_this_run"],
               run_summary.get("run_closed"),
               report["run_label"] or "this run"))

    # ---- trades against the 50 minimum --------------------------
    closed, lifetime = closed_count()
    report["closed_this_run"] = closed
    report["closed_lifetime"] = lifetime
    report["target"] = TRADE_TARGET
    report["remaining"] = max(0, TRADE_TARGET - closed)

    # ---- signals still being evaluated --------------------------
    # passes rising is the signal that the loop is alive and looking.
    previous = STATE.get("passes")
    if previous is not None and status.get("passes") is not None:
        if status["passes"] == previous:
            minutes = (utcnow() - STATE.get("at", utcnow())).total_seconds() / 60
            if minutes >= SIGNAL_STALE_MINUTES:
                alerts.append(
                    "NO SIGNAL PROGRESS for %.0f min: pass count stuck at "
                    "%s. Either the scanner is wedged or the market is "
                    "closed." % (minutes, previous))
    STATE["passes"] = status.get("passes")
    STATE["at"] = utcnow()

    # ---- MT5 connection -----------------------------------------
    safety = account.get("safety") or {}
    report["mt5_connected"] = safety.get("connected")
    report["can_reach_broker"] = safety.get("can_reach_broker")

    if safety.get("connected") is False:
        alerts.append("MT5 reports disconnected. Paper trading should "
                      "continue on cached data - confirm prices are fresh "
                      "before trusting any result.")

    # The interlock must never open, whatever else happens.
    if safety.get("can_reach_broker"):
        alerts.append("SAFETY BREACH: can_reach_broker is TRUE. No order "
                      "must ever reach a broker.")

    # ---- recovery snapshot --------------------------------------
    snap = snapshot_path()
    if not snap.exists():
        alerts.append("recovery snapshot missing at %s - a crash now "
                      "would lose the book." % snap)
    else:
        age = time.time() - snap.stat().st_mtime
        report["snapshot_age_min"] = round(age / 60, 1)
        # Staleness only matters when there is something to lose.
        #
        # The snapshot is written from the broker's on_change hook, so
        # it is rewritten when a position opens, changes state or closes
        # - and NOT while nothing is happening. An account with no
        # positions and no recent trades correctly leaves the file
        # untouched for hours.
        #
        # This check used to alert on age alone and fired every minute
        # for an hour on a perfectly healthy idle account. A monitor
        # that reports normal operation as a fault teaches you to stop
        # reading it, and then it misses the one alert that mattered:
        # daily loss crossing 2.5%.
        busy = (bool(report.get("open"))
                or recent_close_minutes() < SNAPSHOT_STALE_MINUTES)

        if age > SNAPSHOT_STALE_MINUTES * 60 and busy:
            alerts.append(
                "recovery snapshot is %.0f min old while the account is "
                "active - persistence may have stopped." % (age / 60))

    return alerts, report


STATE = {"passes": None, "at": utcnow()}


def restart_dashboard():
    """Last resort. See the module docstring before enabling this."""
    say("ACTION restarting the dashboard (--auto-restart)")
    subprocess.run(
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "Where-Object { $_.CommandLine -match 'run\\.py' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }",
        shell=True, capture_output=True, text=True)
    time.sleep(5)
    subprocess.Popen(
        [sys.executable, "-u", "run.py"],
        stdout=open(LOGS / "dashboard_stdout.log", "a", encoding="utf-8"),
        stderr=open(LOGS / "dashboard_stderr.log", "a", encoding="utf-8"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    say("ALERT  dashboard restart issued - verify the book restored")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=1440)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--auto-restart", action="store_true",
                        help="restart a dead dashboard instead of only "
                             "alerting. Off by default: a restart is how "
                             "the paper book was lost.")
    args = parser.parse_args()

    say("watching internal autopilot for %d min (every %ds)%s"
        % (args.minutes, args.interval,
           "  [auto-restart ON]" if args.auto_restart else ""))

    deadline = time.time() + args.minutes * 60
    raised, last_line = set(), None
    engine_state = None

    while True:
        alerts, report = check()
        write_status(report, alerts)

        if report.get("engine") == "DOWN":
            if engine_state != "DOWN":
                print("  ENGINE DOWN  %s" % (report.get("error") or ""),
                      flush=True)
            engine_state = "DOWN"
        else:
            if engine_state == "DOWN":
                print("  ENGINE BACK UP", flush=True)
            engine_state = "UP"

            summary = ("balance %.2f  equity %.2f  open %s  passes %s  "
                       "opened %s  closed %d/%d  manual %s  loss %.2f%%"
                       % (report.get("balance") or 0,
                          report.get("equity") or 0,
                          report.get("open"), report.get("passes"),
                          report.get("opened"),
                          report.get("closed_this_run", 0),
                          TRADE_TARGET,
                          report.get("manual_this_run"),
                          report.get("daily_loss_pct") or 0.0))

            if summary != last_line:
                print("  " + summary, flush=True)
                last_line = summary

        for alert in alerts:
            # Once per condition, not once per minute.
            key = alert.split(":")[0]
            if key not in raised:
                say("ALERT  " + alert)
                raised.add(key)
        for key in list(raised):
            if not any(a.split(":")[0] == key for a in alerts):
                raised.discard(key)

        if args.once:
            print()
            print("  alerts raised: %d" % len(alerts))
            return 1 if alerts else 0

        if args.auto_restart and any("dashboard is not answering"
                                     in a for a in alerts):
            restart_dashboard()

        if time.time() >= deadline:
            say("watch window closed after %d min" % args.minutes)
            return 0

        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
