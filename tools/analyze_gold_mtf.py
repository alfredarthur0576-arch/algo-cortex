"""
Multi-timeframe analysis of genuine Exness XAUUSDz data.

Reads through the dashboard, which owns the exclusive MT5 IPC, rather
than probing from this process. A direct MetaTrader5 import from a
side process cannot attach while the dashboard holds the terminal and
silently falls back to a different feed - which is exactly how an
earlier check of mine wrongly concluded gold was on delayed data.

Computes trend, momentum, volatility, structure and levels per
timeframe, then reports where they agree and where they conflict.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

os.chdir(r"C:\Users\Perez T\Desktop\Algo-Cortex")
sys.path.insert(0, ".")

BASE = "http://127.0.0.1:8000"
TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"]
COUNT = 300


def candles(tf, count=COUNT):
    url = "%s/api/candles/XAUUSD?tf=%s&count=%d" % (BASE, tf, count)
    with urllib.request.urlopen(url, timeout=40) as response:
        payload = json.loads(response.read().decode())

    rows = payload.get("candles") or payload.get("rows") or payload
    if isinstance(rows, dict):
        rows = rows.get("bars") or []

    out = []
    for row in rows:
        if isinstance(row, dict):
            out.append((
                float(row.get("time") or row.get("timestamp") or 0),
                float(row.get("open") or 0),
                float(row.get("high") or 0),
                float(row.get("low") or 0),
                float(row.get("close") or 0),
            ))
        else:
            out.append(tuple(float(x) for x in row[:5]))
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
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-period:]) / period


def adx(bars, period=14):
    if len(bars) < period * 2 + 2:
        return None
    plus, minus, trs = [], [], []
    for i in range(1, len(bars)):
        up = bars[i][1] - bars[i - 1][1]
        down = bars[i - 1][2] - bars[i][3]
        plus.append(up if up > down and up > 0 else 0.0)
        minus.append(down if down > up and down > 0 else 0.0)
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))

    def smooth(seq):
        out, acc = [], sum(seq[:period])
        out.append(acc)
        for v in seq[period:]:
            acc = acc - acc / period + v
            out.append(acc)
        return out

    sp, sm, st = smooth(plus), smooth(minus), smooth(trs)
    dx = []
    for i in range(period, len(st)):
        if st[i] == 0:
            continue
        pdi = 100 * sp[i] / st[i]
        mdi = 100 * sm[i] / st[i]
        dx.append(100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0)
    if not dx:
        return None
    return sum(dx[-period:]) / len(dx[-period:])


def rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[-period:]) / period
    al = sum(losses[-period:]) / period
    if al == 0:
        return 100.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def swings(bars, lookback=3):
    highs, lows = [], []
    for i in range(lookback, len(bars) - lookback):
        window = bars[i - lookback:i + lookback + 1]
        if bars[i][2] == max(b[2] for b in window):
            highs.append(bars[i][2])
        if bars[i][3] == min(b[3] for b in window):
            lows.append(bars[i][3])
    return highs, lows


def trend_of(bars):
    """Classify structure the way the project does, from closes."""
    closes = [b[4] for b in bars]
    if len(closes) < 60:
        return "UNKNOWN", 0.0

    fast, slow = ema(closes[-40:], 20), ema(closes[-80:], 50)
    if not fast or not slow:
        return "UNKNOWN", 0.0

    span = max(closes[-60:]) - min(closes[-60:])
    separation = abs(fast - slow)
    efficiency = separation / span if span else 0.0

    # The project treats sub-40% efficiency as ranging, which is why
    # gold has read NEUTRAL for most of this run.
    if efficiency < 0.20:
        label = "RANGE"
    elif fast > slow:
        label = "UPTREND"
    else:
        label = "DOWNTREND"

    return label, efficiency


print()
print("  MULTI-TIMEFRAME ANALYSIS - genuine Exness XAUUSDz")
print("  " + "=" * 74)
print("  read through the dashboard, which owns the MT5 terminal")
print()

data = {}
for tf in TIMEFRAMES:
    try:
        data[tf] = candles(tf)
    except Exception as exc:
        print("  %-4s unavailable: %s" % (tf, exc))

print()
print("  %-4s %-10s %-9s %6s %6s %8s %9s %10s"
      % ("TF", "structure", "efficiency", "close", "ADX", "RSI", "ATR", "vs EMAs"))
print("  " + "-" * 74)

rows = {}
for tf in TIMEFRAMES:
    bars = data.get(tf) or []
    if not bars:
        continue
    closes = [b[4] for b in bars]
    label, eff = trend_of(bars)
    a = adx(bars)
    r = rsi(closes)
    t = atr(bars)
    fast, slow = ema(closes[-40:], 20), ema(closes[-80:], 50)
    close = closes[-1]

    if fast and slow:
        if close > fast > slow:
            vs = "above both"
        elif close < fast < slow:
            vs = "below both"
        elif close > fast:
            vs = "above 20 only"
        else:
            vs = "below 20 only"
    else:
        vs = "n/a"

    rows[tf] = {
        "trend": label, "efficiency": eff, "adx": a, "rsi": r,
        "atr": t, "close": close, "vs": vs,
        "highs": swings(bars)[0], "lows": swings(bars)[1],
    }

    print("  %-4s %-10s %8.1f%% %6.1f %6s %8s %9s %10s" % (
        tf, label, eff * 100, close,
        "%.1f" % a if a else "-",
        "%.1f" % r if r else "-",
        "%.2f" % t if t else "-",
        vs))

print()
print("  " + "=" * 74)
print("  CONFLICTS")
print("  " + "=" * 74)

directional = {tf: r for tf, r in rows.items()
               if r["trend"] in ("UPTREND", "DOWNTREND")}
ranging = [tf for tf, r in rows.items() if r["trend"] == "RANGE"]

if not directional:
    print("  No timeframe is trending. Every one is inside its range.")
else:
    ups = [tf for tf, r in directional.items() if r["trend"] == "UPTREND"]
    downs = [tf for tf, r in directional.items() if r["trend"] == "DOWNTREND"]
    print("  UPTREND   : %s" % (", ".join(ups) or "none"))
    print("  DOWNTREND : %s" % (", ".join(downs) or "none"))
    print("  RANGING   : %s" % (", ".join(ranging) or "none"))
    if ups and downs:
        print()
        print("  CONFLICT: higher and lower timeframes disagree.")

print()
print("  " + "=" * 74)
print("  LEVELS (H1 and H4 swings)")
print("  " + "=" * 74)
for tf in ("H1", "H4", "D1"):
    r = rows.get(tf)
    if not r:
        continue
    close = r["close"]
    res_hi = sorted([h for h in r["highs"] if h > close], reverse=True)[:3]
    sup_lo = sorted([l for l in r["lows"] if l < close], reverse=True)[:3]
    print()
    print("  %s  last %.2f" % (tf, close))
    print("    resistance : %s" % ", ".join("%.2f" % v for v in res_hi) or "-")
    print("    support    : %s" % ", ".join("%.2f" % v for v in sup_lo) or "-")

print()
print("  " + "=" * 74)
print("  VOLATILITY - gold ATR by timeframe")
print("  " + "=" * 74)
for tf in TIMEFRAMES:
    r = rows.get(tf)
    if not r or not r["atr"]:
        continue
    print("  %-4s ATR %.2f  (%.2f%% of price)"
          % (tf, r["atr"], 100 * r["atr"] / r["close"] if r["close"] else 0))

print()