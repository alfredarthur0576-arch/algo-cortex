"""
Does the INTO_TREND veto reject valid opportunities?

The rule in risk/entry.py blocks a SELL when structure is UPTREND and
a BUY when structure is DOWNTREND. Its own comment asks for exactly
this test: "if trades taken while this was off were profitable after
costs, the veto would be wrong and this comment would be the
evidence."

So this is that test, on real Exness XAUUSDz data, with real spread and
real costs.

Method
------
Reconstruct the same trend classification the bot uses, walk real H1
and M15 bars, and at every bar take BOTH hypothetical trades - the one
the veto allows and the one it refuses. Each is a fixed stop/target in
ATR units, so both are judged on identical terms. Costs are charged on
both legs at the broker's real 40-point spread plus the project's
slippage.

The question is not "do counter-trend trades sometimes win". It is
whether they win often enough to be worth taking. A rule that blocks
a losing trade 80% of the time is useful even though it also blocks
some winners.
"""
import json
import os
import sys
import urllib.request

os.chdir(r"C:\Users\Perez T\Desktop\Algo-Cortex")
sys.path.insert(0, ".")

import config  # noqa: E402

BASE = "http://127.0.0.1:8000"


def candles(tf, count):
    url = "%s/api/candles/XAUUSD?tf=%s&count=%d" % (BASE, tf, count)
    with urllib.request.urlopen(url, timeout=60) as response:
        payload = json.loads(response.read().decode())
    rows = payload.get("candles") or payload.get("rows") or payload
    if isinstance(rows, dict):
        rows = rows.get("bars") or []
    out = []
    for row in rows:
        if isinstance(row, dict):
            out.append((float(row.get("open") or 0), float(row.get("high") or 0),
                        float(row.get("low") or 0), float(row.get("close") or 0)))
        else:
            out.append(tuple(float(x) for x in row[:4]))
    return out


def ema(values, period):
    if len(values) < period:
        return None
    k = 2.0 / (period + 1)
    e = sum(values[:period]) / period
    for v in values[period:]:
        e = v * k + e * (1 - k)
    return e


def atr(bars, period=14):
    if len(bars) < period + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i][1], bars[i][2], bars[i - 1][3]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-period:]) / period


def classify(closes):
    """Same rule as tools/analyze_gold_mtf.py and the project: below 20%
    efficiency is a range, otherwise fast-over-slow decides."""
    if len(closes) < 80:
        return None
    fast, slow = ema(closes[-40:], 20), ema(closes[-80:], 50)
    if not fast or not slow:
        return None
    span = max(closes[-60:]) - min(closes[-60:])
    eff = abs(fast - slow) / span if span else 0.0
    if eff < 0.20:
        return "RANGE"
    return "UPTREND" if fast > slow else "DOWNTREND"


def money(pips, lots):
    """Gold: 1 pip = 0.10 price, contract 100."""
    spec = config.INSTRUMENTS["XAUUSD"]
    return (pips * float(spec["pip_value"]) * lots)


SPREAD_POINTS = 40
PIP_SIZE = float(config.INSTRUMENTS["XAUUSD"]["pip"])      # 0.10
SLIPPAGE_PIPS = float(getattr(config, "PAPER_SLIPPAGE_PIPS", 0.0))
LOTS = float(config.FIXED_LOT_SIZE or 0.07)

# MIN_REWARD_RISK is the entry gate's minimum, and is what a real
# trade is held to. PROFIT_TAKE_MIN_R (0.5) is a different machine
# entirely - it is the basket's profit-taking floor, and using it here
# tests a strategy nobody would run. At 0.5R a strategy needs better
# than 67% wins just to cover costs, so everything loses and the test
# measures the constant rather than the veto.
RR = float(getattr(config, "MIN_REWARD_RISK", 1.5))

# Stop distance in ATR units. One ATR is the natural unit: it is what
# the volatility is actually doing right now, so both the trade the
# veto allows and the one it refuses are judged on identical terms.
STOP_ATR = 1.0

# Round-turn cost in pips: the spread is paid on entry and on exit.
COST_PIPS = 2 * (SPREAD_POINTS * 0.01 + SLIPPAGE_PIPS) / 1.0

results = {"allowed": [], "blocked": []}

for tf, want in (("H1", 3000), ("M15", 4000)):
    try:
        bars = candles(tf, want)
    except Exception as exc:
        print("  %s unavailable: %s" % (tf, exc))
        continue

    if len(bars) < 200:
        print("  %s: only %d bars" % (tf, len(bars)))
        continue

    for i in range(80, len(bars) - 1):
        closes = [b[3] for b in bars[:i + 1]]
        trend = classify(closes)
        if trend == "RANGE":
            continue

        entry = bars[i][3]
        a = atr(bars[:i + 1])
        if not a:
            continue

        stop_dist = STOP_ATR * a
        target_dist = RR * stop_dist

        for direction in ("BUY", "SELL"):
            blocked = ((trend == "UPTREND" and direction == "SELL")
                       or (trend == "DOWNTREND" and direction == "BUY"))

            stop = entry - stop_dist if direction == "BUY" else entry + stop_dist
            target = entry + target_dist if direction == "BUY" else entry - target_dist

            # Walk forward until stop or target, capped at 60 bars.
            outcome, exit_price = None, None
            for j in range(i + 1, min(i + 61, len(bars))):
                bh, bl = bars[j][1], bars[j][2]
                if direction == "BUY":
                    if bl <= stop:
                        outcome, exit_price = "LOSS", stop
                        break
                    if bh >= target:
                        outcome, exit_price = "WIN", target
                        break
                else:
                    if bh >= stop:
                        outcome, exit_price = "LOSS", stop
                        break
                    if bl <= target:
                        outcome, exit_price = "WIN", target
                        break

            if outcome is None:
                # Still open after 60 bars - close at last close.
                outcome = "TIMEOUT"
                exit_price = bars[min(i + 60, len(bars) - 1)][3]

            move = ((exit_price - entry) if direction == "BUY"
                    else (entry - exit_price))
            gross_pips = move / PIP_SIZE
            net_pips = gross_pips - COST_PIPS
            net = money(net_pips, LOTS)
            risk = money(stop_dist / PIP_SIZE, LOTS)

            results["blocked" if blocked else "allowed"].append({
                "net": net, "tf": tf, "trend": trend,
                "direction": direction, "outcome": outcome,
                "hit_target": outcome == "WIN",
                "r": (net / risk) if risk else 0.0,
            })

def summarise(rows):
    """Two different win rates, because they answer different questions.

    "hit target" is the price outcome. "net positive" is the money
    outcome after both legs of spread and slippage. When a target can
    be reached and still lose money, those two numbers disagree - and
    the money one is the only one that decides whether a rule belongs
    in the strategy.
    """
    if not rows:
        return None
    hit = sum(1 for r in rows if r["hit_target"]) / len(rows)
    won = sum(1 for r in rows if r["net"] > 0) / len(rows)
    gross_win = sum(r["net"] for r in rows if r["net"] > 0)
    gross_loss = sum(-r["net"] for r in rows if r["net"] < 0)
    return {
        "n": len(rows),
        "hit": hit, "won": won,
        "pf": (gross_win / gross_loss) if gross_loss else float("inf"),
        "exp": sum(r["net"] for r in rows) / len(rows),
        "mr": sum(r["r"] for r in rows) / len(rows),
        "net": sum(r["net"] for r in rows),
    }


print()
print("  INTO_TREND VETO - does it reject valid opportunities?")
print("  " + "=" * 76)
print("  real XAUUSDz  |  stop 1.0 ATR, target %.1fR  |  %.2f lots" % (RR, LOTS))
print("  round-turn cost %.2f pips (40pt spread + %.2f slippage, both legs)"
      % (COST_PIPS, SLIPPAGE_PIPS))
print()
print("  %-9s %6s %11s %11s %8s %9s %11s"
      % ("set", "n", "hit target", "net positive", "PF", "mean R", "expectancy"))
print("  " + "-" * 76)

summary = {}
for label in ("allowed", "blocked"):
    s = summarise(results[label])
    summary[label] = s
    if not s:
        print("  %-9s no samples" % label.upper())
        continue
    print("  %-9s %6d %10.1f%% %10.1f%% %8s %+9.3f %+11.2f" % (
        label.upper(), s["n"], s["hit"] * 100, s["won"] * 100,
        ("%.2f" % s["pf"]) if s["pf"] != float("inf") else "inf",
        s["mr"], s["exp"]))

print()
allowed, blocked = summary.get("allowed"), summary.get("blocked")

if allowed and blocked:
    print("  " + "=" * 76)
    print("  VERDICT")
    print("  " + "=" * 76)
    print("    WITH trend  (veto allows)  net positive %5.1f%%  expectancy %+8.2f  meanR %+.3f"
          % (allowed["won"] * 100, allowed["exp"], allowed["mr"]))
    print("    INTO trend  (veto refuses) net positive %5.1f%%  expectancy %+8.2f  meanR %+.3f"
          % (blocked["won"] * 100, blocked["exp"], blocked["mr"]))
    print()

    if blocked["exp"] > 0 and blocked["exp"] > allowed["exp"]:
        print("    The veto is REFUSING PROFITABLE trades, and better ones than")
        print("    it permits. That is a genuine logic error.")
    elif blocked["exp"] > 0:
        print("    Counter-trend trades profit, but less than with-trend ones.")
        print("    The veto costs some edge; it is not backwards.")
    else:
        print("    Counter-trend trades LOSE money after costs, and lose more")
        print("    than with-trend trades. The veto is doing its job.")

print()
print("  " + "=" * 76)
print("  BLOCKED TRADES, BROKEN DOWN")
print("  " + "=" * 76)
for tf in ("H1", "M15"):
    for trend in ("UPTREND", "DOWNTREND"):
        rows = [r for r in results["blocked"] if r["tf"] == tf and r["trend"] == trend]
        if not rows:
            continue
        s = summarise(rows)
        print("    %-4s in %-10s n=%-5d net positive %5.1f%%  expectancy %+8.2f"
              % (tf, trend, s["n"], s["won"] * 100, s["exp"]))
print()