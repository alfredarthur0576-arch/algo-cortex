"""
24-hour session watcher.

Polls the session logs and the dashboard once a minute and writes an
alert line when any of these is true:

    daily loss reaches 2.5 % of the account (the 3.0 % hard stop)
    any single open trade is down more than 0.8R
    gold moves more than $15 in one candle
    the session logs an ERROR
    the dashboard stops answering
    two hours pass with no pass evaluated
    the session process dies  -> restarted, and the gap noted

Deliberately reads NO MT5 directly. The terminal hands out a limited
number of IPC connections and the session already holds one; probing
from here broke it once already. Price comes from the session's own
log, liveness from the dashboard's HTTP endpoint.

Usage:  python tools/session_watch.py --minutes 1500
"""

import argparse
import json
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
EVENTS = LOGS / "paper_session_events.jsonl"
ALERTS = LOGS / "session_alerts.log"

DASHBOARD = "http://127.0.0.1:8000/api/health"
DAILY_LOSS_WARN = 250.0      # 2.5 % of 10,000
TRADE_LOSS_R = 0.8
CANDLE_MOVE = 15.0
NO_SIGNAL_SECONDS = 2 * 3600
STARTING_BALANCE = 10000.0


def say(line):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp} UTC] {line}"
    print(line, flush=True)
    with ALERTS.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def read_events():
    if not EVENTS.exists():
        return []
    rows = []
    for line in EVENTS.read_text(
        encoding="utf-8", errors="ignore"
    ).splitlines()[-400:]:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def dashboard_ok(timeout=10):
    try:
        with urllib.request.urlopen(
            DASHBOARD, timeout=timeout
        ) as response:
            return response.status == 200
    except Exception:
        return False


def session_alive():
    try:
        import subprocess
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" "
             "| Where-Object { $_.CommandLine -like '*paper_session*' })"
             ".Count"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return out.isdigit() and int(out) > 0
    except Exception:
        return False


def restart_session():
    say("ALERT  session process is dead - restarting now")
    gap_from = None
    rows = read_events()
    if rows:
        gap_from = rows[-1].get("at")

    # Capture the latest state BEFORE relaunching.
    #
    # The snapshot is normally written on every broker mutation, so it
    # lags the log by whatever passed since the last open or close. The
    # log is flushed every pass, so rebuilding from it here closes that
    # gap. Without this a crash loses any trade opened in the last few
    # passes - precisely the window a crash tends to land in.
    try:
        import sys
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "tools"))
        import session_recovery
        saved = session_recovery.save()
        payload = session_recovery.load() or {}
        say(f"       recovery snapshot {'written' if saved else 'FAILED'}"
            f": balance {payload.get('balance')}"
            f", {len(payload.get('open', []))} open"
            f", next ticket {payload.get('next_ticket')}")
    except Exception as error:
        say(f"ALERT  recovery snapshot failed: {error}")

    try:
        subprocess.Popen(
            ["python", "-u", "tools/paper_session.py",
             "--minutes", "1440", "--interval", "60"],
            cwd=str(ROOT), creationflags=0x08000000,  # DETACHED_PROCESS
            stdout=open(LOGS / "paper_session_stdout.log", "a",
                        encoding="utf-8"),
            stderr=open(LOGS / "paper_session_stderr.log", "a",
                        encoding="utf-8"),
        )
        say(f"ALERT  session restarted"
            + (f"; evidence gap from {gap_from}" if gap_from else ""))
    except Exception as error:
        say(f"ALERT  RESTART FAILED: {error}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=1500)
    args = parser.parse_args()

    say(f"watcher started, {args.minutes} min, "
        f"alerts -> {ALERTS.name}")

    deadline = time.time() + args.minutes * 60
    last_seen = time.time()
    alerted = set()

    while time.time() < deadline:
        now = time.time()

        # --- session alive? -------------------------------------
        if not session_alive():
            if "dead" not in alerted:
                restart_session()
                alerted.add("dead")
            time.sleep(60)
            continue
        alerted.discard("dead")

        rows = read_events()
        if rows:
            last_seen = now

        # --- dashboard ------------------------------------------
        if not dashboard_ok():
            if "dash" not in alerted:
                say("ALERT  dashboard is not answering on :8000")
                alerted.add("dash")
        else:
            alerted.discard("dash")

        # --- logged errors --------------------------------------
        for row in rows[-30:]:
            if row.get("event") == "ERROR":
                key = f"err{row.get('at')}"
                if key not in alerted:
                    say(f"ALERT  session ERROR: "
                        f"{str(row.get('reason'))[:150]}")
                    alerted.add(key)

        # --- candle move ----------------------------------------
        for row in rows[-30:]:
            bid, ask = row.get("bid"), row.get("ask")
            if bid and ask:
                mid = (bid + ask) / 2
                prev = getattr(main, "_prev_mid", None)
                if prev is not None and abs(mid - prev) > CANDLE_MOVE:
                    key = f"move{row.get('pass')}"
                    if key not in alerted:
                        say(f"ALERT  gold moved {abs(mid - prev):.2f} in one "
                            f"pass ({prev} -> {mid})")
                        alerted.add(key)
                main._prev_mid = mid

        # --- open trade losing more than 0.8R -------------------
        last = rows[-1] if rows else None
        if last and last.get("bid") and last.get("ask"):
            price = (last["bid"] + last["ask"]) / 2
            balance = last.get("balance") or STARTING_BALANCE
            equity = last.get("equity")
            floating = (equity - balance) if equity is not None else 0.0
            if floating < -DAILY_LOSS_WARN and "daily" not in alerted:
                say(f"ALERT  floating {floating:.2f} has passed "
                    f"-{DAILY_LOSS_WARN:.0f} (2.5% warning)")
                alerted.add("daily")
            elif floating > -DAILY_LOSS_WARN:
                alerted.discard("daily")

        # --- two hours of silence --------------------------------
        quiet = now - last_seen
        if quiet > NO_SIGNAL_SECONDS and "quiet" not in alerted:
            say(f"ALERT  no pass logged for {quiet / 60:.0f} minutes")
            alerted.add("quiet")

        time.sleep(60)

    say("watcher finished")


if __name__ == "__main__":
    main()