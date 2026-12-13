"""
Item 5 meta-label feasibility study (preregistered in
docs/TRIAL_LOG.md 2026-12-13 before running). Research only:
nothing here wires into live decisions.

Train logistic regression (numpy, L2 lambda 1.0, full-batch
GD lr 0.1 x 500) on C3 trades entered before 2021-01-01 to
predict profitable (r>0) from signal-bar features; test on
trades from 2021-01-01 keeping predicted-probability >= 0.5.
Secondary sensitivity: train gold-only, test BTC-only.

Usage: python tools/meta_label_study.py
Writes reports/meta_label_study.json.
"""

import json
import math
import os
import sys
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from indicators import atr
from tools.ema_walkforward import _sma, simulate
from tools.portfolio_research import pf_of
from tools.tracka_candidates import (
    GENERATORS, _base_and_middle, load_dataset,
)

OUT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reports",
    "meta_label_study.json")
SPLIT_TS = 1609459200  # 2021-01-01T00:00Z
DATASETS = ("XAUUSD-yahoo-D1", "BTCUSD-binance-D1")

FEATURES = ["atr_pct", "extension_atr", "sma200_dist_atr",
            "sma50_slope_atr", "rsi14", "weekday", "is_btc"]


def rsi14(closes):
    out = [None] * len(closes)
    gains, losses = [], []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
        if i >= 14:
            g = sum(gains[-14:]) / 14.0
            l = sum(losses[-14:]) / 14.0
            out[i] = 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)
    return out


def collect(level_index):
    rows = []
    for ds in DATASETS:
        canonical, bars, _label = load_dataset(ds)
        signals = GENERATORS["C3"](bars)
        atr_series = atr(bars, 14)
        closes = [float(b["close"]) for b in bars]
        sma200 = _sma(closes, 200)
        sma50 = _sma(closes, 50)
        rsi = rsi14(closes)
        scenarios = _base_and_middle(canonical, bars)
        _suffix, mult, stress = scenarios[level_index]
        trades = simulate(bars, signals, atr_series, canonical,
                          1.5, 3.0, mult, stress_price=stress)
        chan = {}
        for idx, _direction in signals:
            prior = bars[idx - 55:idx]
            chan[idx] = max(float(b["high"]) for b in prior)
        for t in trades:
            sig = t["entry_idx"] - 1
            atr_val = float(atr_series[sig] or 0)
            if atr_val <= 0 or sma200[sig] is None or sma50[sig] is None \
                    or sma50[max(sig - 20, 0)] is None or rsi[sig] is None:
                continue
            close = closes[sig]
            rows.append({
                "symbol": canonical,
                "entry_time": float(t["entry_time"]),
                "r": float(t["r"]), "pnl": float(t["pnl"]),
                "profitable": 1 if float(t["r"]) > 0 else 0,
                "atr_pct": atr_val / close * 100.0,
                "extension_atr": (close - chan[sig]) / atr_val,
                "sma200_dist_atr": (close - sma200[sig]) / atr_val,
                "sma50_slope_atr": (sma50[sig]
                                    - sma50[max(sig - 20, 0)])
                / atr_val,
                "rsi14": rsi[sig],
                "weekday": datetime.fromtimestamp(
                    float(t["entry_time"]),
                    timezone.utc).weekday() / 4.0,
                "is_btc": 1.0 if canonical == "BTCUSD" else 0.0,
            })
    rows.sort(key=lambda r: r["entry_time"])
    return rows


def design(rows):
    X = np.array([[float(r[f]) for f in FEATURES] for r in rows],
                 dtype=float)
    y = np.array([r["profitable"] for r in rows], dtype=float)
    return X, y


def train_logreg(X, y, l2=1.0, lr=0.1, iters=500):
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    Xs = (X - mu) / sd
    Xs = np.hstack([Xs, np.ones((len(Xs), 1))])
    w = np.zeros(Xs.shape[1])
    n = len(y)
    for _ in range(iters):
        z = Xs @ w
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
        grad = Xs.T @ (p - y) / n
        grad[:-1] += l2 * w[:-1] / n
        w -= lr * grad
    return w, mu, sd


def predict(model, X):
    w, mu, sd = model
    Xs = (X - mu) / sd
    Xs = np.hstack([Xs, np.ones((len(Xs), 1))])
    z = Xs @ w
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def summarise(rows, label):
    if not rows:
        return {"label": label, "trades": 0}
    rs = [float(r["r"]) for r in rows]
    return {
        "label": label, "trades": len(rows),
        "net_pf_r": round(pf_of(rs), 3),
        "avg_r": round(sum(rs) / len(rs), 3),
        "win_rate": round(
            sum(1 for r in rows if r["profitable"]) / len(rows), 3),
    }


def evaluate(rows, train_rows, test_rows, label):
    Xtr, ytr = design(train_rows)
    Xte, _yte = design(test_rows)
    model = train_logreg(Xtr, ytr)
    probs = predict(model, Xte)
    kept = [r for r, p in zip(test_rows, probs) if p >= 0.5]
    return {
        "label": label,
        "train_trades": len(train_rows),
        "test_all": summarise(test_rows, "all"),
        "test_filtered": summarise(kept, "prob>=0.5"),
        "kept_share": round(len(kept) / len(test_rows), 3)
        if test_rows else None,
    }


def main():
    report = {}
    for level_index, level in ((0, "base"), (1, "mid")):
        rows = collect(level_index)
        train = [r for r in rows if r["entry_time"] < SPLIT_TS]
        test = [r for r in rows if r["entry_time"] >= SPLIT_TS]
        pooled = evaluate(rows, train, test, "pooled train<2021")
        gold_train = [r for r in train if r["symbol"] == "XAUUSD"]
        btc_test = [r for r in test if r["symbol"] == "BTCUSD"]
        transfer = evaluate(rows, gold_train, btc_test,
                            "gold-train -> BTC-test")
        report[level] = {"pooled": pooled, "gold_to_btc": transfer}
        print(level, json.dumps(report[level], indent=1))

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
