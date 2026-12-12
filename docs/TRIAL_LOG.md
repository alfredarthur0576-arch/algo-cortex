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

---

# Correction round (2026-12-12, committed before re-running)

The +10/+25/+50 **USD-per-round-trip-at-0.01-lot** stress used in
the Track A entries above was a units error (owner correction):
at minimum lot it equals ~1-3R per trade and no strategy could
pass it. Those runs are **superseded** by the price-terms stress
in amended GATES.md (gold +0.25/+0.50/+1.00 per oz; BTC +10/+25/
+50 per BTC; pass line at the middle level), applied on top of
measured commission and the BTC 5.0 spread floor. All Track A
candidates and ema_cross are re-run under the corrected stress;
old entries above stay for the record.

## Neighbour protocol (preregistered before running)
One-factor-at-a-time around each base, per candidate per symbol.
Every variant counts toward the trial-count penalty.

- C2/C3 (Donchian D1): entry length {20, 30, 40, 55(base), 80};
  exit channel {10, 20, 30} replacing the ATR target (exit at next
  open after close beyond the opposite exit channel; ATR stop
  unchanged); ATR pairs {(1.25, 2.5), (1.5, 3.0 base), (1.75, 3.5)};
  200DMA filter {off, on} for C2 (C3 is on-by-definition).
- C6 (structure H4): fractal window {3, 5(base), 7}; target
  multiple {2.5, 3.0(base), 3.5}; structural-risk cap {2, 3(base),
  4} x ATR; 200-bar filter {off, on} (longs only above, shorts
  only below the 200-bar MA).
- A candidate whose neighbours are not broadly profitable fails
  the neighbour clause even if the base setting passes.

## Cross-market protocol (preregistered)
Frozen C2 and C3 rules, no tuning, applied to: XAG (Yahoo SI=F
daily), XPT (Yahoo PL=F daily), ETH (Binance ETHUSDT daily),
EURUSD / GBPUSD / USDJPY (broker D1), and equity indices ^GSPC,
^IXIC, ^DJI (Yahoo daily). Report % of markets profitable, pooled
PF and per-market PF at base costs and at the middle stress
level. BTC's own results are marked **provisional** unless this
cross-market picture supports treating Donchian as a general
edge rather than a BTC/gold-specific artefact.

## C7 - C3 + Turtle-style pyramiding (preregistered)
Base = C3 (Donchian 55 long-only + 200DMA filter, D1). Adds of
1 unit (0.01 lot each) when price closes beyond initial entry +
{0.5, 1.0, 1.5} x ATR14 (at the initial signal bar). Max 4 units
total. Chain stop: the initial ATR stop until the first add
fills, then breakeven (initial entry) for all units. Target:
initial entry + 3.0 x ATR for all units. Total risk at inception
is therefore capped at the single-unit risk once breakeven is
armed; gaps can exceed it (recorded honestly if they occur).

## C8 - C3 with immediate re-entry after stop-out (preregistered)
Base = C3. Difference: after a stop-out, the next qualifying
breakout is taken at the same size **only if it occurs within
10 bars of the exit**; a later breakout is treated as a fresh
entry (no penalty, no size change). No martingale, no size-up.
Implemented as a re-entry window inside the serial simulator -
the mechanical difference from C3 is preregistered here so the
comparison is meaningful.

---

# Track A preregistration (written 2026-12-12, BEFORE any Track A run)

Owner decisions applied first: GATES.md amended (trade-count rule,
phase split, trial-count penalty, fixed-cost stress, R-multiples,
unlevered buy-and-hold); route disarmed until a candidate passes;
ema_cross harness fixed (BTC spread floor restored to a
conservative 5.0 USD until weekday cost samples exist; stress =
base / +10 / +25 / +50 USD per round trip at 0.01 lot).

Common protocol for every candidate below:
- Entry at the next bar's open after the signal bar closes.
- Serial one-position-at-a-time; pessimistic fills (stop first
  when one bar contains both stop and target; gaps fill at open).
- Stops/targets: 1.5x / 3.0x ATR(14) on the signal timeframe from
  the entry price, unless the candidate states otherwise.
- Costs: stored spread (BTC: floor 5.0 USD price units whenever
  the stored spread is 0) + 10% slippage per side + measured
  commission (`config.COMMISSION_PER_LOT_USD`), at fixed size
  0.01 lot; scenarios base / +10 / +25 / +50 USD per round trip.
- Metrics: avg R, win rate, gross PF, net PF (primary); net % on
  a 10,000 base (secondary); split by phase (bull/range/bear per
  GATES.md definition) and by year; pooled and per symbol.
- Baselines on identical windows/costs: buy-and-hold (unlevered
  1x AND fixed-lot) and MA50/200 cross with the same ATR exits.

## C1 - Donchian breakout 55/20, H4, both directions
Signal bar closes beyond the prior 55-bar high (long) or below
the prior 55-bar low (short). Donchian channel excludes the
signal bar. Entry next open. ATR stop/target as common protocol.

## C2 - Donchian breakout 55/20, D1, both directions
Same rule on daily bars. Gold daily from Yahoo (longest available
history); BTC daily from Binance (2017+); broker series used for
overlap validation only.

## C3 - Donchian long-only, D1, above-200-day filter
C2 long signals only, and only when the signal-bar close is above
its 200-day moving average.

## C4 - Donchian long-only, H4, above-200-bar filter
C1 long signals only, and only when the signal-bar close is above
its 200-bar (H4) moving average.

## C5 - Trend pullback, H4
Uptrend: close > EMA50 and EMA50 above its value 5 bars ago.
Pullback touch: bar low <= EMA20 while close > EMA50. Entry next
open long. Downtrend mirror (close < EMA50, EMA50 below its value
5 bars ago, bar high >= EMA20, close < EMA50) for shorts.
1.5x/3.0x ATR exits.

## C6 - Market structure + levels (exact rules), H4
Swings are 5-bar fractals (centre bar highest/lowest of 5).
Structure is UP when the last two confirmed swing highs are
rising AND the last two confirmed swing lows are rising (DOWN
mirrored). Entry: next open after a close beyond the last
confirmed swing high (long, structure up) or below the last
confirmed swing low (short, structure down). Stop: the last
confirmed opposite swing (low for longs, high for shorts); skip
the trade if that structural risk exceeds 3x ATR(14). Target:
entry ± 3.0x ATR(14) (not the next swing - fixed multiple keeps
the exit rule uniform across candidates).

Datasets: XAUUSD H4 broker (2021+) / D1 Yahoo long history;
BTCUSD H4+D1 Binance (2017+) with broker-window validation runs.
No parameter is fitted; 55/20, 200, 50/20/5 and fractal-5 are the
preregistered values. Neighbour checks (±20%) only for a candidate
that first passes on base parameters.
