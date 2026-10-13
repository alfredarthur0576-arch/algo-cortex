"""
Four-hourly report on the internal autopilot.
==============================================

What this used to report
------------------------

tools/session_report.py read logs/paper_session_events.jsonl, which is
the EXTERNAL book - abandoned on 2026-10-12. Run after that, it printed
a confident report about a dead process: "opened 1, open 1", listing
the SELL 0.14 that was stranded when the session was stopped and has
been frozen at -0.39 ever since.

It also reported a gate named SAME_DIRECTION_COOLDOWN, which stopped
existing as a rule when the cap replaced it. A report that counts a
gate which cannot fire, against a book nobody owns, is worse than no
report: it looks like evidence.

What it reports now
-------------------

The book that is actually running.

    data/paper_account.json   balance, equity, open positions
    db outcomes              every closed trade, with net profit and R
    storage/restart_adjustments.jsonl   reconciliations and stranded
                                         marks, kept separate from
                                         realised P&L rather than
                                         folded into it

Those last two are deliberately not summed together. Realised profit
is money the account earned. An adjustment is a correction to the
record, and a stranded mark is money that may or may not have been
lost. Adding them to one number would produce a P&L that is neither.

Run:
    python tools/session_report.py
    python tools/session_report.py --since 4
    python tools/session_report.py --checkpoint
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

import config  # noqa: E402

TRADE_TARGET = 50
DAILY_LOSS_WARN = 2.5


def utcnow():
    return datetime.now(timezone.utc)


def rule(char="-", width=74):
    return char * width


def load_snapshot():
    path = Path(config.DATA_DIR) / "paper_account.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def run_started_at():
    marker = Path("storage/session_run.json")
    if not marker.exists():
        return None
    try:
        return float(json.loads(marker.read_text(encoding="utf-8"))["started_at"])
    except Exception:
        return None


def run_start_equity():
    """
    Equity when the run began, recorded once at the marker.

    Written on first use rather than reconstructed, because the live
    account moves and the daily-loss reference must not move with it.
    """
    marker = Path("storage/session_run.json")
    data = {}
    if marker.exists():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    if "start_equity" in data:
        return float(data["start_equity"])

    snapshot = load_snapshot()
    equity = float(snapshot.get("equity") or snapshot.get("balance") or 10000.0)

    data["start_equity"] = equity
    data.setdefault("note", "24h paper run.")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return equity


def outcomes_since(since):
    path = Path(config.DATABASE_PATH)
    if not path.exists():
        return []
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        if since:
            rows = con.execute(
                "SELECT * FROM outcomes WHERE closed_at >= ? ORDER BY closed_at",
                (since,)).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM outcomes ORDER BY closed_at").fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def adjustments():
    path = Path("storage/restart_adjustments.jsonl")
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", type=float, default=None,
                        help="only trades closed after N hours ago")
    parser.add_argument("--checkpoint", action="store_true",
                        help="append a one-line checkpoint")
    args = parser.parse_args()

    since = run_started_at()
    if args.since is not None:
        since = (utcnow() - timedelta(hours=args.since)).timestamp()

    snapshot = load_snapshot()
    starting_equity = run_start_equity()
    trades = outcomes_since(since)
    notes = adjustments()

    balance = float(snapshot.get("balance") or 0)
    equity = float(snapshot.get("equity") or balance)
    open_positions = snapshot.get("open") or []

    # The daily-loss governor measures loss against where the DAY
    # started, not against inception.
    #
    # inception here is 10,000.00, but the book was reconciled to
    # 10,062.60 - realised gains plus a marked loss on two positions
    # the restart erased. Measuring from 10,000 made a profitable
    # account report "-62.60 of drawdown" and "-0.63% daily loss",
    # which is a gain wearing a loss's label. Anyone reading that would
    # conclude the bot is underwater when it is ahead.
    #
    # So the reference is the balance when this run began, and a gain
    # is floored at zero rather than reported as negative loss.
    reference = starting_equity if starting_equity else equity
    drawdown = max(0.0, reference - equity)
    loss_pct = (drawdown / reference * 100.0) if reference else 0.0

    inception = float(snapshot.get("starting_balance") or 10000.0)
    since_run = equity - reference

    wins = [t for t in trades if float(t.get("profit") or 0) > 0]
    losses = [t for t in trades if float(t.get("profit") or 0) <= 0]
    gross_win = sum(float(t.get("profit") or 0) for t in wins)
    gross_loss = sum(float(t.get("profit") or 0) for t in losses)

    print(rule("="))
    print("24-HOUR PAPER SESSION - INTERNAL AUTOPILOT")
    print(rule("="))
    print("  generated (UTC)   %s" % utcnow().strftime("%Y-%m-%d %H:%M:%S"))
    print("  account           paper only, no broker reachable")
    print("  run started       %s" % (
        datetime.fromtimestamp(since, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        if since else "unknown"))
    print("  trades since      %s" % ("run start" if args.since is None
                                     else "%d hours ago" % args.since))

    print(rule())
    print("CLOSED TRADES  (net of execution cost)")
    print(rule())
    if not trades:
        print("  none yet.")
    else:
        print("  %-6s %-9s %-20s %-5s %-9s %-7s %s"
              % ("ticket", "closed", "direction", "R", "net P&L", "result", "who"))
        for t in trades:
            when = datetime.fromtimestamp(
                float(t["closed_at"]), tz=timezone.utc).strftime("%m-%d %H:%M:%S")
            print("  #%-5s %-9s %-20s %-5.2f %+9.2f %-7s %s" % (
                t.get("ticket"), when, t.get("direction"),
                float(t.get("r_multiple") or 0), float(t.get("profit") or 0),
                t.get("result") or "-", t.get("origin") or "bot"))

    print(rule())
    print("OPEN POSITIONS")
    print(rule())
    if not open_positions:
        print("  none.")
    else:
        for p in open_positions:
            print("  #%-7s %-8s %-5s %-6s lots  entry %-10s SL %-10s TP %s"
                  % (p.get("ticket"), p.get("canonical"), p.get("direction"),
                     p.get("lots"), p.get("entry"), p.get("stop_loss"),
                     p.get("take_profit")))

    print(rule())
    print("TOTALS")
    print(rule())
    print("  balance           %10.2f" % balance)
    print("  equity            %10.2f" % equity)
    print("  open              %10d" % len(open_positions))
    print("  closed (run)      %10d" % len(trades))
    print("  wins / losses     %10d / %d" % (len(wins), len(losses)))
    print("  win rate          %10s" % (
        "%.0f%%" % (100.0 * len(wins) / len(trades)) if trades else "n/a"))
    print("  realised net P&L  %+10.2f" % sum(float(t.get("profit") or 0)
                                             for t in trades))
    print("  gross win         %10.2f" % gross_win)
    print("  gross loss        %10.2f" % gross_loss)
    print("  profit factor     %10s" % (
        "%.2f" % (gross_win / abs(gross_loss)) if gross_loss else "n/a"))
    print("  expectancy (R)    %10s" % (
        "%.3f" % (sum(float(t.get("r_multiple") or 0) for t in trades)
                   / len(trades)) if trades else "n/a"))
    print("  run P&L           %+10.2f  (since the run began)" % since_run)
    print("  inception equity  %10.2f  ->  now %.2f" % (inception, equity))
    print("  drawdown          %10.2f  (%.2f%% of the run's starting equity)"
          % (drawdown, loss_pct))
    print("  daily loss used   %10.2f%% of %.2f%% limit%s"
          % (loss_pct, config.MAX_DAILY_LOSS_PERCENT,
             "   <-- ABOVE 2.5% WARN" if loss_pct >= DAILY_LOSS_WARN else ""))

    print(rule())
    print("SAMPLE SIZE")
    print(rule())
    remaining = max(0, TRADE_TARGET - len(trades))
    bar = int(20 * len(trades) / TRADE_TARGET) if TRADE_TARGET else 0
    print("  %d / %d closed   [%s%s]"
          % (len(trades), TRADE_TARGET, "#" * bar, "." * (20 - bar)))
    print("  %d more needed before any conclusion is drawn." % remaining)

    # ---- who opened what ----------------------------------------
    #
    # Both kinds share one account, so the governor, the position cap
    # and the balance are genuinely shared - a manual trade can stop
    # the bot, and a bot trade can use up the room a manual one wanted.
    # That coupling is real and the combined figure above reflects it.
    #
    # What is not real is attributing the result to one cause. The bot
    # and a human are not one strategy, so the combined number alone
    # would answer a question nobody asked.
    bot = [t for t in trades if (t.get("origin") or "bot") == "bot"]
    human = [t for t in trades if (t.get("origin") or "bot") != "bot"]

    print(rule())
    print("WHO OPENED THEM")
    print(rule())
    print("  %-28s %6s %9s %8s" % ("", "n", "net P&L", "win%"))
    for label, rows in (("autopilot", bot), ("manual (you)", human)):
        if not rows:
            print("  %-28s %6d %9s %8s" % (label, 0, "-", "-"))
            continue
        wins_here = sum(1 for t in rows if float(t.get("profit") or 0) > 0)
        print("  %-28s %6d %+9.2f %7.0f%%" % (
            label, len(rows),
            sum(float(t.get("profit") or 0) for t in rows),
            100.0 * wins_here / len(rows)))

    if human:
        print()
        print("  Both sets are in the combined figures above because they")
        print("  share the account. Read them separately before deciding")
        print("  whether the STRATEGY works - a result here includes your")
        print("  own decisions, which are not a strategy.")

    if len(trades) < TRADE_TARGET:
        print()
        print("  NO VERDICT YET. The walk-forward result stands unchanged:")
        print("  313 trades, PF 0.76, expectancy -7.39R, edge NOT demonstrated.")

    if notes:
        print(rule())
        print("RECONCILIATIONS AND MARKS  (kept out of realised P&L)")
        print(rule())
        by_event = {}
        for note in notes:
            by_event.setdefault(note.get("event", "?"), []).append(note)
        for event, rows in sorted(by_event.items()):
            marks = [r for r in rows if r.get("mark_profit") is not None]
            total = sum(float(r.get("mark_profit") or 0) for r in marks)
            print("  %-24s %3d record(s)%s"
                  % (event, len(rows),
                     "   marked %.2f" % total if marks else ""))

    print(rule("="))

    if args.checkpoint:
        line = ("%s  bal %.2f  eq %.2f  closed %d/%d  open %d  dd %.2f%%"
                % (utcnow().strftime("%Y-%m-%d %H:%M"), balance, equity,
                   len(trades), TRADE_TARGET, len(open_positions), loss_pct))
        print("  checkpoint: %s" % line)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())