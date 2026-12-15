"""
Weekly forward-test review (Master Brief Item 4).

Writes reports/forward_test_weekly_<ISO-week>.md with:
live vs backtest (per symbol + pooled), shadow 1%-risk
curve vs the preregistered Monte Carlo band, slippage vs
modelled assumption, reluctance meter (week), journal
A/B/C filled counts, guard tier, and anomalies. Verdict
lines follow docs/FORWARD_TEST.md exactly (MATCHES /
FAILS / INCONCLUSIVE); <20 pooled trades can never read
as MATCHES.

Usage: python tools/forward_test_review.py
"""

import datetime
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from analysis import journal
from core import uptime as uptime_mod
from core.reliability import get_reliability, read_outages
from tools.analysis_journal_report import bars_for

TAG = getattr(config, "STRATEGY_VERSION_TAG", "")
# Shadow-DD MC band (gold+BTC C3, middle stress, 1% risk):
# docs/FORWARD_TEST.md.
MC_BAND = {"p50": 11.03, "p80": 14.33, "p95": 18.92}


def _pf(rows):
    gp = sum(float(r["net"]) for r in rows if float(r["net"]) > 0)
    gl = -sum(float(r["net"]) for r in rows if float(r["net"]) < 0)
    if gl == 0:
        return 99.9 if gp > 0 else 0.0
    return gp / gl


def _stats(rows):
    if not rows:
        return {"trades": 0}
    rs = [float(r["r"]) for r in rows if r.get("r") is not None]
    return {
        "trades": len(rows),
        "net_pf": round(_pf(rows), 3),
        "win_rate": round(
            sum(1 for r in rows if float(r["net"]) > 0) / len(rows), 3),
        "avg_r": round(statistics.mean(rs), 3) if rs else None,
        "net_usd_001": round(sum(float(r["net"]) for r in rows), 2),
    }


def _shadow(rows):
    eq = 10000.0
    peak = eq
    worst = 0.0
    used = 0
    for r in sorted(rows, key=lambda x: float(x.get("at") or 0)):
        if r.get("r") is None:
            continue
        used += 1
        eq *= (1.0 + 0.01 * float(r["r"]))
        peak = max(peak, eq)
        if peak > 0:
            worst = max(worst, (peak - eq) / peak * 100)
    return {"used": used, "final": round(eq, 2),
            "net_pct": round((eq / 10000.0 - 1) * 100, 2),
            "max_dd_pct": round(worst, 3)}


def main():
    service = get_reliability()
    trades = service.live_trades(TAG)
    pooled = _stats(trades)
    per_symbol = {}
    for sym in ("XAUUSD", "BTCUSD"):
        per_symbol[sym] = _stats(
            [r for r in trades if r.get("symbol") == sym])
    shadow = _shadow(trades)
    ranges = (getattr(config, "BACKTEST_RANGES", {}) or {}).get(TAG)

    slippage = service.slippage.weekly_summary(7)

    today = datetime.datetime.now(datetime.timezone.utc).date()
    week_start_ts = datetime.datetime.combine(
        today - datetime.timedelta(days=7), datetime.time.min,
        tzinfo=datetime.timezone.utc).timestamp()
    week = {"signals": 0, "opened": 0, "blocked": 0}
    gate_week = {}
    for offset in range(7):
        day = (today - datetime.timedelta(days=offset)).isoformat()
        snap = service.meter.snapshot(day)
        week["signals"] += snap["signals"]
        week["opened"] += snap["opened"]
        week["blocked"] += snap["blocked_total"]
        for gate, row in (snap.get("per_gate") or {}).items():
            gate_week[gate] = gate_week.get(gate, 0) + int(row["count"])

    uptime_week = uptime_mod.uptime_report(
        read_outages(), days=7)
    outage_rows = [r for r in read_outages()
                   if float(r.get("ts") or 0) >= week_start_ts]
    outage_starts = {}
    outage_durations = {}
    for row in outage_rows:
        kind = row.get("kind") or "?"
        if row.get("event") == "start":
            outage_starts[kind] = outage_starts.get(kind, 0) + 1
        elif row.get("event") == "end" and row.get("duration_s"):
            outage_durations[kind] = round(
                outage_durations.get(kind, 0.0)
                + float(row["duration_s"]), 1)

    fill_rows = service.slippage.rows(since=week_start_ts)
    fill_hours = []
    for row in fill_rows:
        if row.get("at"):
            fill_hours.append(datetime.datetime.fromtimestamp(
                float(row["at"]), datetime.timezone.utc).hour)
    fill_deviation = {
        "fills": len(fill_rows),
        "median_fill_utc_hour": (
            statistics.median(fill_hours) if fill_hours else None),
        "share_outside_00z": (
            round(sum(1 for h in fill_hours if h != 0)
                  / len(fill_hours), 3) if fill_hours else None),
    }

    rows = journal.read_rows()
    symbols = sorted({r.get("symbol") for r in rows if r.get("symbol")})
    filled = journal.fill_forward(
        rows, {s: bars_for(s) for s in symbols})
    grades = journal.grade_report(filled)
    filled_counts = {
        "%dd" % d: sum(1 for r in filled
                       if (r.get("horizons") or {}).get("%dd" % d))
        for d in journal.HORIZONS_DAYS}

    guard = service.guard.snapshot()

    # Verdict per FORWARD_TEST.md (counting rules stated).
    reasons = []
    verdict = "INCONCLUSIVE"
    n = pooled.get("trades", 0)
    pf = pooled.get("net_pf")
    avgr = pooled.get("avg_r")
    if n >= 30 and pf is not None and pf < 0.70:
        verdict = "FAILS"
        reasons.append("live PF < 0.70 at >=30 trades")
    elif n >= 20 and (pf is not None and pf < 1.0
                      or (avgr is not None and avgr <= 0)):
        verdict = "FAILS"
        reasons.append(">=20 trades with PF < 1.0 or avgR <= 0")
    elif shadow["max_dd_pct"] > MC_BAND["p95"]:
        verdict = "FAILS"
        reasons.append("shadow DD %.2f%% > MC p95 %.2f%%"
                       % (shadow["max_dd_pct"], MC_BAND["p95"]))
    elif (slippage.get("orders", 0) >= 10
          and slippage.get("avg_modelled_spread_usd")
          and slippage.get("avg_adverse_usd") is not None
          and slippage["avg_adverse_usd"]
          > 2 * slippage["avg_modelled_spread_usd"]):
        verdict = "FAILS"
        reasons.append("avg adverse slippage > 2x modelled spread")
    elif (n >= 20 and pf is not None and pf >= 1.30
          and avgr is not None and avgr > 0
          and shadow["max_dd_pct"] <= MC_BAND["p95"]):
        verdict = "MATCHES THE BACKTEST"
        reasons.append("all protocol match lines satisfied")
    else:
        reasons.append("n=%d pooled trades (<20) or PF in "
                       "1.0-1.3 intermediate band: inconclusive, "
                       "no edge claim" % n)

    iso = today.isocalendar()
    out_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "reports",
        "forward_test_weekly_%04d-W%02d.md"
        % (iso[0], iso[1]))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    lines = [
        "# Forward-test weekly review — %04d-W%02d (%s)"
        % (iso[0], iso[1], today.isoformat()),
        "",
        "Strategy tag: `%s` · logic: `%s`"
        % (TAG, getattr(config, "LIVE_LOGIC_VERSION", "")),
        "**Verdict so far: %s** — %s" % (verdict, "; ".join(reasons)),
        "",
        "## Live vs backtest",
        "",
        "- pooled: %s" % pooled,
        "- XAUUSD: %s" % per_symbol["XAUUSD"],
        "- BTCUSD: %s" % per_symbol["BTCUSD"],
        "- backtest range (%s): %s" % (TAG, ranges),
        "- shadow 1%% curve: %s (MC band p50 %.2f / p80 %.2f / "
        "p95 %.2f)" % (shadow, MC_BAND["p50"], MC_BAND["p80"],
                       MC_BAND["p95"]),
        "",
        "## Slippage (7d)",
        "",
        "- %s" % slippage,
        "",
        "## Reluctance meter (7d)",
        "",
        "- signals=%s opened=%s blocked=%s"
        % (week["signals"], week["opened"], week["blocked"]),
        "- today: %s" % service.meter.snapshot(),
        "",
        "## Analysis journal",
        "",
        "- rows=%d filled=%s" % (len(rows), filled_counts),
        "- grades: %s" % {g: (s["rows"], s["7d_n"]) for g, s
                          in grades.items()},
        "",
        "## Outages (heartbeat monitor log, 7d)",
        "",
        "- incidents started by kind: %s" % outage_starts,
        "- closed duration_s by kind: %s" % outage_durations,
        "- kinds: mig_scanner / mt5_sync / internet_or_healthchecks "
        "(VPS-decision evidence after 4-6 weeks of log)",
        "",
        "### Uptime % per day (MiG / MT5 / any-up)",
        "",
        ] + [
            "- %s: MiG %s%% · MT5 %s%% · route %s%% · any-up %s%% "
            "(down %ss)"
            % (d["date"],
               d["mig_scanner"]["uptime_pct"],
               d["mt5_sync"]["uptime_pct"],
               d["route"]["uptime_pct"],
               d["any_uptime_pct"], d["any_down_seconds"])
            for d in uptime_week
        ] + [
        "",
        "## Missed/blocked signals by gate (7d)",
        "",
        "- %s" % dict(sorted(gate_week.items(),
                             key=lambda kv: -kv[1])[:6]),
        "",
        "## Fill-time deviation from the backtest midnight fill",
        "",
        "- %s (backtest fills at 00:00 next open; live fills at "
        "the first gate-passing scan — usually the London open — "
        "and the price cost of that delay is the slippage above)"
        % fill_deviation,
        "",
        "## Guard / anomalies",
        "",
        "- drawdown tier: %s (%.2f%%)" % (guard.get("tier"),
                                          float(guard.get("dd_pct") or 0)),
        "- telegram configured: %s · healthchecks configured: %s"
        % (service.alerter.configured, service.pinger.configured),
        "- monitor healthy: %s · last monitor: %s"
        % (service.last_healthy, service.last_monitor_at),
        "",
        "Protocol: docs/FORWARD_TEST.md. Clock starts when the "
        "owner arms the route with the frozen config; trades "
        "before that (if any) under this tag are noted here "
        "with counts, not hidden.",
    ]
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("\nwrote", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
