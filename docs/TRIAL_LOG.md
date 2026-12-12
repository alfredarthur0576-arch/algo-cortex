# Trial Log — every strategy/parameter variant tested

Append-only. One entry per variant run, including failures.
Newest at the bottom. Metrics are out-of-sample, net of costs
unless stated otherwise. See `docs/GATES.md` for the pass bar.

Format:

## YYYY-MM-DD — <short name>
- Strategy / parameters:
- Data: source, symbols, timeframe, window
- Costs: spread/slippage/commission basis, multiplier
- Method: walk-forward folds / in-sample
- Result (per symbol): trades, net %, max DD %, PF, avg R, longest losing streak
- Baselines on same window:
- Verdict vs GATES.md: pass / fail (which clause)

---

## 2026-12-12 — log created
- No variants run yet at creation time. Entries follow in run order.

## 2026-12-12 — ema_cross base (20/50, SL 1.5×ATR / TP 3.0×ATR), XAUUSD broker
- Strategy: live detector maths via tools/ema_walkforward.py
  (equivalence vs entry_strategy.observe() checked, 0 mismatches;
  serial one-at-a-time; pessimistic stop-first fills)
- Data: broker BTCUSDz-equivalent gold feed, XAUUSDz M15,
  2022-09-19..2026-12-11 (100,000 bars, terminal depth limit),
  H1 for the EMA200 filter. Fixed parameters - yearly slices are
  reporting folds, nothing was fitted.
- Costs: stored spread crossed entry+exit, 10% slippage/side,
  commission config (XAUUSD $0 assumed - no fills sampled yet),
  multipliers 1x/2x/4x. Fixed 0.01 lot on a 10,000 base.
- Result @1x: 876 trades, net -5.45%, max DD 7.95%, PF 0.879,
  win 33.1%, avg R -0.016, longest losing streak 12.
  By year @1x: 2022 +0.50%/PF1.42 (60, partial), 2023 +0.14%/1.03,
  2024 +0.15%/1.03, 2025 -0.44%/0.96, 2026 -5.80%/0.73.
  @2x: -5.65%, PF 0.875. @4x: -6.05%, PF 0.866.
- Baselines same window/costs: MA50/200 @1x -5.68%, PF 0.834;
  buy-and-hold +20.6% (1670.05 -> 3731.88).
- Verdict vs GATES.md: **FAIL** - negative net, PF < 1.3, negative
  at 2x costs, and far behind buy-and-hold. No edge on gold.

## 2026-12-12 — ema_cross base (20/50, 1.5/3.0), BTCUSD broker validation
- Data: broker BTCUSDz M15, 2024-02-04..2026-12-12 (99,999 bars,
  terminal depth limit), H1 filter. Same method/costs; commission
  $9/lot measured (data/cost_samples.csv).
- Result @1x: 884 trades, net -1.04%, max DD 1.79%, PF 0.955,
  win 33.8%, avg R -0.027, streak 11.
  By year @1x: 2024 +0.15%/1.02, 2025 -0.57%/0.94, 2026 -0.62%/0.90.
  @2x: -2.18%, PF 0.909. @4x: -4.46%, PF 0.825.
- Baselines: MA50/200 @1x -0.73%, PF 0.956; buy-and-hold +0.47%.
- Verdict vs GATES.md: **FAIL** - negative net, PF < 1.3, negative
  at 2x costs. No edge on BTC (broker window).

## 2026-12-12 — ema_cross neighbours, XAUUSD broker
- ema16/40 @1x: 1,094 trades, -0.28%, PF 0.995. @2x -0.54%.
- ema24/60 @1x: 735 trades, -4.28%, PF 0.884.
- ATR 1.25/2.5 @1x: 898 trades, -4.45%, PF 0.883.
- ATR 1.75/3.5 @1x: 864 trades, -5.24%, PF 0.898.
- Verdict: **FAIL neighbour clause** - no neighbouring parameter
  set is profitable; the base result is not a spike, the whole
  neighbourhood is at/below zero.

## 2026-12-12 — ema_cross neighbours, BTCUSD broker
- ema16/40 @1x: 1,093 trades, -2.10%, PF 0.927. @2x -3.49%.
- ATR 1.25/2.5 @1x: 900 trades, -1.06%, PF 0.946.
- ATR 1.75/3.5 @1x: 850 trades, -1.31%, PF 0.950.
- Verdict: **FAIL neighbour clause** (same as gold).

## 2026-12-12 — ema_cross base (20/50, 1.5/3.0), BTCUSD Binance long history
- Data: Binance BTCUSDT M15 2019-01-01..2026-12-12 (278,369 bars,
  separate research source, data/history_binance), H1 filter.
  Overlap vs broker BTCUSDz M15 closes: 99,999 common bars,
  median abs diff 0.044%, p95 0.136%, 84.3% within 0.1% - the
  sources agree closely enough for research use.
- Costs: Binance bars carry no spread (0); cost = 10% slippage
  model on top of stored spread (i.e. near-zero spread) +
  commission $9/lot measured, at 1x/2x/4x. This UNDERSTATES real
  Binance/Broker spread cost, so @1x here is optimistic - the
  strategy still loses, which makes the verdict conservative.
- Result @1x: 2,544 trades, net -3.77%, max DD 3.87%, PF 0.910,
  win 33.3%, avg R -0.110, longest losing streak 21.
  By year @1x PF: 2019 0.60, 2020 0.84, 2021 0.91, 2022 0.90,
  2023 0.82, 2024 1.01 (+0.05%), 2025 0.91, 2026 0.93 - no year
  with a real edge.
  @2x: -6.06%, PF 0.860. @4x: -10.64%, PF 0.771.
- Baselines: MA50/200 @1x -0.51%, PF 0.982 (also no edge);
  buy-and-hold +4.40% at the fixed 0.01-lot economics used here.
- Neighbour ema16/40 @1x: 3,156 trades, -4.84%, PF 0.907. FAIL.
- Verdict vs GATES.md: **FAIL every clause** - negative on 8 years
  of research data, PF < 1.3, negative at 2x costs, neighbours
  negative. Combined with the broker-window and gold results:
  **ema_cross as specified has no demonstrable edge on either
  symbol. It must not be promoted; Phase 2/3 work should treat
  replacing it (regime-matched strategies) as the default, with
  this log as the baseline to beat.**
