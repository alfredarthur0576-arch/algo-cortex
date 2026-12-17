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

# Correction round results (2026-12-12, after the units fix above)

The first Track A block above is **superseded** on costs only: it
used +10/+25/+50 USD per round trip at the 0.01 traded lot
(~1-3R/trade), which the owner corrected to price terms per unit
(gold +0.25/+0.50/+1.00 per oz; BTC +10/+25/+50 per BTC, pass line
at the middle level, on top of measured commission and the BTC
5.0 spread floor). Signals/exits are unchanged; only the stress
denomination changed. Trial count now stands at ~115 variants
logged (incl. neighbours and reruns), so the GATES.md penalty tier
for anything from here is PF >= 1.5 plus positive every year.

## 2026-12-12 — Track A rerun, corrected stress (base / middle shown)
- C1 H4 Donchian: XAU 317t base +4.32% PF1.078, @+0.50/oz +2.73%
  PF1.049. BTC 593t base +4.94% PF1.131, @+25 +3.46% PF1.089.
  Phases (XAU): bull avgR +0.183, range -0.002, bear +0.104.
  FAIL: PF < 1.5 tier on both symbols.
- C2 Donchian D1: XAU(Yahoo) 251t base +19.79% PF1.502,
  @+0.50 +18.54% PF1.462 avgR 0.123. BTC 115t base +5.72%
  PF1.348, @+25 +5.43% PF1.327. Phases XAU: bull +0.361R,
  range -0.020R, bear -0.126R (phase-split FAIL on gold range/bear).
  BTC count: 115 trades and 9.4 daily years - fails BOTH count
  alternatives. FAIL overall (phase + count + penalty tier).
- C3 Donchian long-only +200DMA D1: XAU 165t base +21.26%
  PF1.927, @+0.50 +20.43% PF1.874 avgR 0.306; count passes via
  26 years of daily data; phases bull +0.385R / range +0.216R,
  no bear trades by construction. BTC 63t base +2.10% PF1.245,
  @+25 +1.95% PF1.224; count FAILS (63 trades, 9.4 daily years),
  PF fails the >=1.5 tier. FAIL overall (both-symbols clause).
  Pooled gold+BTC @base: 228 trades, PF 1.741, avgR 0.341.
  Sizing (pooled): Calmar @1% risk 0.258, MC-shuffle maxDD p95
  @1% = 15.3%, longest underwater ~1,884 days; min account at
  median stop risk $1,838 @1% / $919 @2% (p90 stop: $5,257/$2,629).
- C4 Donchian long-only H4: XAU 187t base PF1.254 @+0.50 PF1.218;
  BTC 320t base PF1.125 @+25 PF1.081. FAIL (PF tier both).
- C5 Trend pullback H4: XAU 447t PF1.017 base, @+0.50 PF0.988
  (negative at middle stress); BTC 796t PF1.072 base, @+25
  PF1.036 avgR -0.041. FAIL.
- C6 Structure+levels H4: XAU 200t base +14.75% PF1.423,
  @+0.50 +13.75% PF1.389; phases all positive avgR
  (bull .418 / range .079 / bear .108). BTC 347t base +2.27%
  PF1.081, @+25 PF1.049. FAIL (BTC PF; penalty tier).
  Note: one interim C6 rerun briefly dropped the 3xATR risk cap
  in the driver (247t); caught by trade-count mismatch vs the
  preregistered run, fixed, and rerun to the exact preregistered
  numbers above (200t / 347t restored).
- ema_cross rerun (corrected harness): XAU 876t @base PF0.879,
  @+0.50 PF0.794. BTC Binance 2,941t @base PFnet 0.833
  (PFgross 0.956 - the 5.0 floor is material on zero-spread
  bars), @+25 negative. Unlevered B&H: XAU +123.5%, BTC +1018.9%
  gross. Verdict unchanged: FAIL, no edge.

## 2026-12-12 — Neighbour grids C2/C3/C6 (one-factor-at-a-time)
- C2 gold (D1 Yahoo): entry 20/30/40/80 PF 1.25-1.61, exits
  10/20/30 PF 1.38-1.51, ATR pairs PF 1.28-1.61 - all positive at
  base AND @+0.50. C2 BTC: entries PF 1.13-1.40, exits PF 1.23-1.34,
  ATR PF 1.10-1.32 - all positive, none >= 1.5.
- C3 gold: entries PF 1.75-2.17, exits PF 1.81-1.94, ATR PF
  1.76-1.89 - robustly positive. C3 BTC neighbours PF 1.07-1.83
  (entry80 PF1.80 on 98 trades), all positive at base and @+25.
- C6 gold: fractal 3/7, target 2.5/3.5, cap 2/4, filter on/off -
  base PFs 1.10-1.64 (filter-on 1.64), all positive @base/@+0.50.
  C6 BTC neighbours positive but PF <= 1.23.
- Verdict: neighbours are broadly profitable - **the C2/C3 gold
  results are not a single-setting spike** (neighbour clause
  passes for gold). BTC neighbours pass directionally but below
  the PF tier and short on trade count. All ~66 neighbour
  variants counted in the trial penalty.

## 2026-12-12 — Cross-market frozen C2/C3 (no tuning)
Markets: XAG, XPT (Yahoo futures daily), ETH (Binance daily),
EURUSD/GBPUSD/USDJPY (broker D1), SPX500/NDX100/DJI30 (Yahoo
daily), plus XAU/BTC rows from the reruns. 11 markets each.
- C2: profitable @base in 8/11 markets; pooled 2,787 trades,
  PF 1.249, avgR 0.142. Failures: XPT (PF 0.90), EURUSD (0.83),
  GBPUSD (0.77). At middle stress XAG collapses (+0.50/oz is
  large vs silver ATR at contract 5000).
- C3: profitable @base in 9/11 markets; pooled 1,729 trades,
  PF 1.385, avgR 0.253. Failures: EURUSD, GBPUSD.
- Indices/FX % returns are contract-convention dependent in this
  harness (unknown canonicals default contract=1) - PF/R are the
  comparable cross-market metrics, % is not.
- Verdict: Donchian's edge generalises beyond gold/BTC at base
  costs (pooled PF > 1.2 in both pooled runs), which SUPPORTS
  treating BTC as more than provisional for C2 (BTC C2 passes
  middle stress), but C3-on-BTC remains count-failing and FX
  (EUR/GBP) does not work. Cross-market supports the gold
  Donchian family; it does not rescue the both-symbols clause.

## 2026-12-12 — C7 pyramid and C8 re-entry
- C7 (C3 + pyramiding, max 4 units, BE stop after first add):
  XAU 178 chain trades @base +37.18% PF1.920 avgR 0.386;
  @+0.50 +34.93% PF1.839. BTC 70 chains @base -2.94% PF0.803 -
  pyramiding HURTS on BTC (adds stopped at breakeven in chop).
  FAIL both-symbols clause.
- C8 (C3 + 10-bar re-entry window): **identical results to C3 on
  both symbols** (165t / 63t, same PFs to 3 decimals) - the
  window never binds differently under serial simulation, so C8
  is mechanically C3 here. Recorded as a null variant; counted
  as trials.

## 2026-12-13 — Portfolio research results (Master Brief Item 1)

Harness `tools/portfolio_research.py`, output
`reports/portfolio_research.json` (gitignored; numbers here
are the record). Frozen C2/C3, 11 markets, P1/P2 as
preregistered. Common buy-hold window 2021-01-03→2026-12-11.

**Pooled (R-unit PF; dollar sums across harness contracts
are not comparable and are not used):**
- C2 base PF 1.217 (CI 1.113–1.326); **middle PF 0.711
  (CI 0.625–0.806)** — fails PF tier and CI clause.
- C3 base PF 1.408 (CI 1.260–1.571) — passes family tier
  1.3 at base; **middle PF 0.849 (CI 0.726–0.982)** — fails
  both. MC p95 DD at 1% risk: base 29.0%, middle 97.6%.
- Ex-silver sensitivity (silver middle stress is >1.6R per
  trade at contract 5000 — stated harness artefact): C3
  middle PF 1.028 but CI lower bound 0.876 — **still fails
  the CI clause**; C2 middle PF 0.876 fails outright.
  Silver is a contributor, not the cause.
- **Gold+BTC only:** C3 middle PF 1.502 (CI 1.155–1.916) —
  passes family tier + CI clause pooled; C2 middle PF
  1.230 (CI 1.011–1.474) — CI passes, PF tier fails.
  But BTC C3 has 63 trades over ~9.5y daily: fails the
  ≥200-trades-or-≥15-years clause. Under variant counting
  (PF ≥1.5 + positive every year) both fail on losing
  years (plenty, both eras).

**Portfolios at 1% risk (realised curve):** C3 base P1
CAGR 7.45% / DD 32.6% / Calmar 0.23 / underwater 2,972d;
P2 CAGR 6.04% / DD 24.6% / Calmar 0.25 (vol-target + 6%
cap + de-risk cut DD ~8pts for ~1.4pts CAGR). C2 base P1
DD 52.9%, P2 DD 37.2%. **At middle stress the 11-market
portfolios are ruinous** (C2 P1 −100%, C3 P1 −92%, P2
−78%) while gold+BTC-only survives (C3 P1 +93% DD 13.7%;
C2 P1 +66% DD 19.2%). Equal-weight buy-and-hold 2021–26:
+49.2%, CAGR 4.76%, DD 39.8%, Calmar 0.12 (shorter span;
context only). Correlations: indices 0.78–0.96 with each
other, XAU–XAG 0.78, BTC ≤0.13 vs everything.

**Splits:** pooled C3 middle PF pre-2021 0.787 / from-2021
1.116. Gold splice (Yahoo→broker at 2021-01-01): C3 middle
pre-2021 PF 1.350 (132t), from-2021 PF 2.483 (43t) — gold
alone passes middle stress in both eras; breadth is what
breaks under stress (EUR 0.53 / GBP 0.39 / XAG 0.18 at
middle for C3).

**Tradable on this Exness terminal (all 11 matched):**
XAUUSDz (0.01, 100), BTCUSDz (0.01, 1), XAGUSDz (0.01,
5000), XPTUSDz (0.01, 100), ETHUSDz (0.1, 1), EURUSDz /
GBPUSDz / USDJPYz (0.01, 100000), US500z (0.14, 1),
USTECz (0.05, 1), US30z (0.05, 1). Minimum account for 1%
risk at minimum lot (median stop): XAU $1,901; BTC $1,729;
XAG $2,257; XPT $2,112; ETH $1,296; EUR $997; GBP $1,191;
USDJPY ~$955 (JPY-converted; harness prints $148k before
the /155 FX conversion); SPX $224; NDX $50; DJI $929.
So $2k/$5k virtual accounts are feasible at 1% risk for
most markets at min lot (NDX/SPX easily; XAG marginal).

**C7 addendum (pooled XAU+BTC chains, 248):** base PF
1.619, maxDD 5.77%, Calmar 0.19, MC p95 13.0%; middle PF
1.556, maxDD 5.96%, MC p95 14.0% — pyramiding survives
middle stress pooled (gold-driven; BTC chains still hurt
as logged before).

**Analysis journal:** built (`analysis/journal.py`, scanner
H1 + chat hooks, deduped hourly), live from 2026-12-13
(first rows logging). Filled horizons: 0 — 1d grades start
maturing 2026-12-14, 7d on 2026-12-20. A-vs-B-vs-C verdict:
**not yet measurable**; no backfilled claim made.

**VERDICT (Item 1): NO — a slow multi-market (11-market)
trend portfolio is not worth running.** It fails the
amended gate at middle stress under both counting rules
(CI lower bound < 1.0 even excluding the silver artefact),
and its middle-stress portfolios lose 78–100%. The
gold+BTC-only C3 portfolio is the sole construction
passing the family-tier PF + CI clauses pooled at middle
stress, but it fails the trade-count clause (BTC) and
the variant-tier every-year clause, so it is **not
gate-passed** either. It is recorded as the least-bad
candidate for the owner's Item-4 freeze decision, with
eyes open: gold Donchian is the durable part (splice
PF 1.35/2.48 at middle stress); BTC remains provisional.

## 2026-12-13 — Stress calibration correction (supersedes Item-1 stress for non-gold/BTC)

The Item-1 portfolio results above used `scenarios_for`
stress: gold oz-levels misapplied to silver/platinum
(+0.50/oz at contract 5000 = >1.6R/trade on XAG) and
% -of-median-close for FX/indices (EUR mid = 11.6x its
realistic round trip; SPX mid = 0.69x). Those middle-stress
figures for the nine non-gold/BTC markets are **superseded**
by the multiples-of-realistic-cost calibration in
docs/GATES.md Amendment 2026-12-13 (2) (per-market RT
table: measured broker spreads EUR/GBP/JPY/USTEC,
documented typicals XAG/XPT/ETH/SPX/DJI, $0/lot commission
assumed non-BTC; low 1.5x / mid 3x / high 6x). Gold and BTC
stress unchanged. Rerun with frozen C2/C3 + P1/P2 follows
this entry; the Item-1 numbers are kept alongside for the
record and marked superseded. This is the last portfolio
test per owner instruction.

## 2026-12-13 — Corrected-stress portfolio rerun (LAST portfolio test): FAIL

Frozen C2/C3 + P1/P2, corrected multiples-of-RT stress
(GATES Amendment 2026-12-13 (2), commit 37d165f before
running). Output `reports/portfolio_corrected.json`.
Item-1 stress numbers for the nine non-gold/BTC markets
are superseded (see correction entry above).

**Pooled at corrected middle (3x RT):** C2 PF 0.749,
CI [0.642, 0.863]; C3 PF 0.867, CI [0.718, 1.031], MC p95
DD 96.5%. Both fail the family PF tier (1.3) and the CI
lower-bound > 1.0 clause. 11-market portfolios at 1% risk
lose 79–100% at corrected middle (C3 P2 −79.3% DD 88.5%;
C2 P2 −98.1%). Per-market corrected-mid PF (C3): XAU
1.504, BTC 1.497, ETH 1.633, USDJPY 1.439, DJI 1.288 pass;
XAG 0.897, XPT 0.843, EUR 0.593, GBP 0.424, SPX 0.613,
NDX 0.661 fail. ETH improved materially under realistic
stress (0.943→1.633); SPX/NDX worsened because their old
stress was *below* realistic cost (0.69x RT). FX fails at
base too (PF 0.62/0.46 at ~zero modelled cost) — the
failure is not a stress artefact. Effective independent
markets: **4.5** (eigenvalue participation) / 3.2
(avg-corr 0.241) of 11 — indices and metals cluster.

**Buy-and-hold, same periods (price index, 1x):** Gold
2000–2026 B&H +1,266.8% CAGR 10.46% DD 44.4% Calmar 0.236
vs C3 gold (harness sizing) +21.3% Calmar 0.280 — a
marginal Calmar edge at ~1/60th of the return, i.e. no
convincing risk-adjusted win. Broker span 2021–26: B&H
Calmar 0.333 vs C3 1.001 (43 trades, gold bull — small
sample). BTC: B&H Calmar 0.355 (full) / 0.599 (strategy
span) vs C3 BTC 0.150 — C3 clearly worse than holding.

**Gold C3 by year (base, 165 trades, total +58.07R):**
pre-2011 +20.70R (35.7%), **2011–2015 +5.85R (10.1%,
18 trades, zero trades in 2013)**, 2016+ +31.51R (54.3%).
Time in market 18.1%, avg hold 10.0 days. B&H gold
2011–2015 was −25.5% (DD 44.4%): the 200DMA long-only
filter sat out most of the collapse. The result is not
mainly a 2011–15 artefact, but by construction it only
harvests above-200DMA bull regimes — 54% of net R came
from 2016+, including the 2024–26 gold bull.

**Gold+BTC C3 "+93%" exact span:** P1 1% at (unchanged)
middle stress = +93.39%, CAGR 2.66%, DD 13.7%, from
**2001-08-20 (first XAU entry) to 2026-09-28 (last BTC
exit)**, 228 trades (XAU 165, 2001–2026; BTC 63,
2019-04-03→2026-09-28). A 25-year, mostly-gold figure —
not a recent or BTC-driven result.

**FINAL VERDICT (corrective round): FAIL. Trend-portfolio
research STOPS here per owner instruction.** The corrected
calibration fixes the stress artefacts (silver especially)
and the 11-market portfolio still fails the amended gate
at middle stress under both counting rules, with ruinous
middle-stress drawdowns. Nothing in this round rescues
breadth: Donchian loses after realistic costs on
EUR/GBP/XAG/XPT/SPX/NDX even at 3x RT. Gold+BTC C3
remains the least-bad construction (unchanged by this
correction) but was already not gate-passed (BTC count
clause, every-year clause). Whether gold-only C3 merits
a forward test is an Item-4 owner decision, recorded
separately — it is not a portfolio-research continuation.

## Preregistration — Item 5 second family: band-fade mean reversion (2026-12-13, before running)

Family 7 (counted in GATES). Mechanism intentionally
opposite to Donchian trend: fade statistical extremes.

- Data/signals (D1, close-based, frozen): bands = SMA20
  ± 2.0 x population-stdev of last 20 closes (signal bar
  included). BUY when close < lower band; SELL when close
  > upper band. No trend filter.
- Exits (frozen): ATR14 stop 1.5x / target 2.0x from entry
  (next open), OR mean-cross exit — long exits at next
  open after a close above SMA20, short mirrored — whichever
  first (harness order: open-gap stop, mean-cross at open,
  intrabar stop, intrabar target).
- Datasets: XAUUSD-yahoo-D1, BTCUSD-binance-D1 (same as C3
  for comparability). Scenarios: base + middle stress
  (gold +0.50/oz, BTC +25, harness `_base_and_middle`).
- Neighbours (preregistered, counted as variants): band
  mult {1.5, 2.5} at base exits; ATR pairs {(1.25, 1.75),
  (2.0, 2.5)} at band 2.0; no-mean-exit variant at
  (2.0, 1.5/2.0).
- Gate evaluation exactly as amended: per-symbol + pooled
  PF at base/middle, block-bootstrap CI (5000, block 20,
  seed 20261213) at middle with lower-bound > 1.0 clause,
  ≥200 trades OR ≥15y daily per symbol, neighbours broadly
  profitable, phase splits; verdicts under BOTH counting
  rules (family tier 7 → PF ≥ 1.3; variant tier → PF ≥ 1.5
  + positive every year). Correlation with C3 reported
  (daily realised-return correlation + signal-day agreement).
  No tuning beyond the grid above; no live wiring whatever
  the result without a separate owner decision.

## Preregistration — Item 5 meta-label feasibility (2026-12-13, before running)

Conditional study (brief: meta-labeling only if a
rule-based edge exists; C3 gold+BTC is the rule base,
research only — nothing here wires into live decisions).
Walk-forward honesty: train on C3 trades entered before
2021-01-01, test on trades entered from 2021-01-01
(pooled XAU+BTC, base-cost Rs frozen from Track A harness).

- Features at signal bar (no future data): atr_pct
  (ATR14/close), extension_atr = (close − prior55 high)/ATR14,
  sma200_dist_atr = (close − SMA200)/ATR14, sma50_slope_atr
  = (SMA50 − SMA50[20 bars ago])/ATR14, RSI14, weekday/4,
  is_btc flag. Standardised on train; numpy logistic
  regression, L2 lambda 1.0, full-batch GD lr 0.1 x 500 iters,
  seed fixed. Keep-filter: predicted P(profitable) ≥ 0.5.
- Report: OOS filtered vs unfiltered PF/avgR/win/n, and the
  same split at middle stress. Secondary sensitivity:
  train gold-only, test BTC-only. If OOS filtering does not
  improve PF and avgR, meta-labeling is closed.

## 2026-12-13 — Item 5 results: band-fade FAILS, meta-labeling CLOSED

**Band-fade mean reversion (family 7, frozen preregistration
above; `tools/bandfade_research.py`):** every config loses
at base costs — base PF 0.87 pooled (XAU 0.897 / BTC 0.815),
band1.5 0.846, band2.5 0.717, atr1.25/1.75 0.848,
atr2.0/2.5 0.826, no-mean-exit 0.834. At middle stress all
CIs sit entirely below 1.0 (base config CI [0.696, 0.952]).
Losing years at base: 15 of 26 (incl. 2018–2020, 2022–2026
run). It IS uncorrelated with C3 (daily realised-R
correlation −0.178; 0% direction agreement on 329 shared
signal days) — decorrelation without edge is still no edge.
**FAIL under both counting rules; family 7 closed, not
promoted, no live wiring.**

**Meta-label feasibility (preregistered above;
`tools/meta_label_study.py`):** pooled train<2021 (159
trades) → test ≥2021 (69): filtering at P≥0.5 keeps 27
trades and *hurts* — base PF 1.719→1.358, avgR 0.387→0.214;
middle PF 1.695→1.336, avgR 0.378→0.203. Gold-train→BTC-test
keeps 0 of 36 trades (degenerate transfer). **Meta-labeling
CLOSED: no out-of-sample improvement; the brief's condition
(a proven rule edge worth filtering) is not met by the
filter either.**

**News context (shadow):** built (`news/context.py`,
`/api/news-context`, refresh endpoint, Monitor panel) —
LLM summaries of official-source headlines logged with
prices, HIGH-escalation Telegram alerts, `would_veto`
recorded as data only. Dormant until AI keys exist in
`.env`; forward scoring begins when summaries exist. No
veto is wired into decisions (Item-4 freeze intact).

## 2026-12-13 — Gold Intraday Lab lane registered; behaviour study done; candidates NOT yet preregistered

Lane: `gold_intraday_lab` tag/mode (`lab_intraday`), XAUUSD
only, DISABLED in config. Frozen C3 forward test untouched
(same tag, modes, detector; running process not restarted
for this round). Lab trades are practice only, never
forward-test evidence, until a candidate passes GATES.md.

Behaviour study (`tools/gold_behaviour_study.py` →
`docs/GOLD_PLAYBOOK.md`, broker H1 2021–2026 / M15
2022–2026, ATR-zigzag structure engine): impulse legs
median ~2.3–2.6 ATR in every regime/direction; with-trend
pullbacks ~0.92–0.94 of impulse vs ~1.05 counter-direction.
BOS continuation (first ±1 ATR in 24h) 49.4% H1 (n=1124,
CI includes 50%); CHoCH 48.6% (n=1643); sweep-reclaim
51.6%/50.9% (CIs include 50%); scored-level bounce 49.8%
(n=636 touched; support 53.1% vs resistance 46.5%,
high-score tercile 53.8% — subgroup CIs in the JSON).
Volatility peaks 13:00 UTC (1.63 ATR median) and 14:00
(1.51); quietest 20:00–22:00 (~0.5). No measured intraday
effect is established beyond noise at the preregistered
CI standard — BOS continuation by year flips around 50%
(2021: 44.9% … 2026: 52.8%).

Candidates: **none preregistered yet.** Weakest-signal
sketches (support-touch bounce in the 12–16 UTC window;
sweep-reclaim only at high-score levels) are recorded as
proposals in the Item report only. Next round may
preregister 2–4 exact candidates from these numbers
before any test. Trade-review module built additive
(`core/trade_review.py`, MAE/MFE + verdicts + weekly
aggregate; proposals-only stop suggestions) — not yet
deployed into the running process.

## 2026-12-14 — Send-path fix + plumbing proofs (zero forward trades at fix time)

Diagnosis (live, order_check via manual path): XAUUSD manual
order filled (ticket 668353711, SL/TP attached); BTCUSD
refused SPREAD_UNKNOWN — BTCUSDz permanently reports
spread 0 and `_pre_send_report` refused unknown-cost orders
for every symbol, while backtests/manual cost gates already
price BTC at the 5.0 floor. Fix: backend applies the floor
for BTCUSD only (forward-test-3-sendfix). Dashboard gained
explicit `mt5_send` readiness (auto/manual + plain reason);
the old header badge keyed on live-account
`can_reach_broker` and therefore always read disabled on
demo. Tagging: manual fills carry bot magic at the broker
with comment `manual-demo`; adopted openings now tag
`untagged_bot` (never the frozen tag) — two plumbing proof
rows (668353711 XAU −$1.20 net, 668376623 BTC $0.00) purged
from reliability live-trade state. **Zero forward-test
trades existed at the time of the fix** (opened_today 0,
live trades 0 before proofs); all proof trades are
`plumbing_test`/`manual_plumbing` tagged and excluded from
forward evidence. C3 detector, sizing, caps and clock
continuity unaffected (no qualifying C3 signal had fired).

## 2026-12-14 — Adopted-positions manager built (OFF, not deployed); zero forward trades at build

Separate lane for the 7 pre-existing manual XAUUSDz tickets
(owner amendment: trail 1.5xATR(H1) broker-side via
position_modify never-widen; BE+buffer $2.50 on profitable
SELLs; basket floor −40% from adoption peak even before
target; $250 target with 30% peak trailing; net after
costs and swap). Manager defaults OFF
(`ADOPTED_MANAGEMENT_ENABLED=False`), code committed but
NOT deployed into the running process (no restart this
round) — placements require separate owner confirmation.
Zero forward-test trades existed at build time (opened 0,
live fwd trades 0); C3 tag/modes/detector unchanged.
Observed before enablement: the single BUY ticket was
client-closed by the owner 2026-12-14T08:49Z at −$33.06
(deal reason CLIENT), leaving six SELLs (net ≈ +$174 at
build check). Entry commission on XAU deals observed
−$0.11 per 0.01 lot (config assumes $0 — flagged, not
changed; exit deals charged $0).

## 2026-12-14 — Entry-path trace + chat manual orders built; plumbing proofs excluded

Owner goal: prove every entry path + make non-entry reasons
unmistakable. Built (forward-test-5-entrytrace-chat):
`/api/entry-trace` (ordered auto gates with pass/fail/
reason/hint from the scanner's latest decision + live route/
guard state; manual/chat/lab readiness lines), Workspace
"Why no trade?" panel, combined structure+200-day-regime
badge. Chat gained manual orders via confirmation token
delegating to the existing manual gates (mig/actions third
action `manual_order`); previously chat refused all trades
by design. Proofs (all demo, 0.01, SL/TP, all closed,
plumbing/manual-tagged, excluded from forward evidence):
manual panel SELL XAU ticket 668525379 filled @3693.864
SL3728.96/TP3623.94; chat SELL XAU ticket 668530391 filled
@3695.293 SL3729.65/TP3624.63 after `confirm <token>`.
order_check (terminal, no send): auto/manual/chat shapes
all retcode 0 "Done" for XAU buy/sell + BTC buy; lab n/a
(disabled). Zero forward trades at build time; C3 tag,
detector and clock unchanged.

## 2026-12-14 — Practice follow-ups: per-H1 reluctance counting, checkpoint tool, daily report v2

Owner follow-ups (no strategy changes): reluctance meter
now counts once per H1 decision opportunity via
DecisionCounter (finalise at fill/window-expiry/next bar;
last in-window refusal stage wins), with per-gate
breakdown (neutral bias, hour/daily caps, spread,
weekend, position cap, ATR/route) as % of opportunities -
Monitor already renders per_gate. Checkpoint tool
tools/practice_checkpoint.py preregisters the 30-closed
report incl. plain 1.5x/2.0x same-entries simulation
(pessimistic same-bar rule, M15 bars, 45d horizon) with a
plain helping/hurting verdict; live at deploy:
PRELIMINARY 0/30, no verdict yet. Daily automation
v2 (aut_274489400001YTG7KC7CCjyf54) adds open-position
live P/L, next H1 decision time, last decision reason
incl. skips, checkpoint line and reluctance breakdown.
Deploy incident (honest record): restart to deploy the
counting hit the route flat-start preflight refusal -
ticket 668847754 open + first-order hold pending - so
START refused and the route is OFF until flat +
owner-confirmed. No gate was weakened to force it. The
position is protected by broker SL 3706.563 / TP 3645.725
throughout. Tests: practice 54/54 (incl. counter
sequences), checkpoint 19/19.

## 2026-12-14 — Practice Mode owner-confirmed (practice-2): fast-basket lane exits + Friday weekend rule; first order filled

Owner confirmed with: bias source overall; adopted-style
$250/40% basket REPLACED by preregistered fast-basket rule
scoped to practice tickets (global XAUUSD mode stays
trend; isolation test-proven); BE+buffer + 1.5xATR trail
kept; no entries at/after Friday 20:00 UTC and full
practice flatten then. PRACTICE_PARAMS_CONFIRMED=True,
logic practice-2-fastbasket-weekend, deployed (restart,
preflight, re-arm, sync green). First practice order
11:00:01Z: SELL 0.01 XAUUSDz ticket 668847754 @3680.736,
detector entry 3680.244 (H1 close 3681.018, overall
BEARISH vs view neutral, ATR14H1 17.382, spread 20pts/
0.2pips), broker SL 3706.563 / TP 3645.725 verified by
independent MT5 read-back (retcode 10009), trade-review
row captured (tag practice, session london). Fill became
ledger first order: held for dashboard CONFIRM FIRST
ORDER (no second entry until owner confirms). Daily
summary at fill: opened 1, closed 0, win rate n/a,
avg R n/a (unrealised ~0R at fill), costs spread $0.02
expected, commission XAU measured $0. Reluctance meter
counts practice refusals per scanner pass (846 by first
check, signals denominator excludes the separate lane).
Daily automation practice-daily-report
(aut_274364d770012LeWlH1GxLi1xC) replaces the C3 one.
Tests: practice 46/46 incl. fast-basket scenarios,
weekend flatten, non-practice isolation.

## 2026-12-14 — C3 forward test STOPPED at 0 trades (owner decision); Practice Mode replaces it live

Owner decision recorded before building: frozen C3
(c3_donchian_goldbtc_fwd1) forward test stopped at
0 trades; donchian_c3 disabled by
config.DONCHIAN_C3_ENABLED=False (code, selection map and
tag retained; re-enable only with a fresh tag/clock
amendment - the stopped clock never resumes). Practice
Mode (logic practice-1-gold-h1bias) is the live auto
opener, gold only, tag "practice", excluded from all
evidence: H1-close entry window 300s, analysis bias
("overall" source; both readings recorded) bullish/bearish
only, fixed 0.01 lot, stop 1.5xATR14(H1 closed series),
target 2.0x, caps max 3 open / 1 per UTC clock hour /
10 per UTC day, no sizing up after losses, no averaging
into losers. Adopted-style management (BE+buffer $2.50,
1.5xATR trail, basket $250 + 30% trailing, 40% floor) and
trade-review capture included. Hard gates unchanged at
route/backend (demo proof, mandatory stop+target, daily
loss cap, halt/kill, spread ceiling metals 6.0 pips);
the checklist reward:risk strategy gate does not run on
this separate lane (owner RR is 1.33) - disclosed here
and in the confirmation parameters. First automatic
order is held by PRACTICE_PARAMS_CONFIRMED=False until
the owner confirms the parameters in the delivery
report, then a flip + restart. Zero forward trades at
build and deploy time; preflight ready, route re-armed,
sync green. Tests: test_practice_mode 33/33,
test_donchian_c3 20/20 (switch pinned on in-process
there), test_entry_trace 8/8, test_mig 186/186.
(test_dashboard has one pre-existing data-scale failure:
API history page 40 vs 8107 stored rows; untouched by
this change.)

## 2026-12-14 — Status clarity deployed (display/text only; -6 live for the first time)

Owner round: restart safely (book flat), preflight, re-arm,
confirm sync + version; explain/redesign the MiG strip into
MT5 DEMO ROUTE vs PAPER ENGINE blocks; remove stale
cannot-trade copy; expiring pending buttons with countdown;
one plain-English "Is MiG trading?" line under the banner.
No entry/exit logic, gate, frozen tag or clock touched.
Root cause of the confusion: heartbeat/strip read only the
paper autopilot (entries OFF = normal while the route is
armed) and `can_reach_broker` is the live-account sense
(always false on demo). Snapshot gained mt5_route +
paper_engine blocks; heartbeat is GREEN for an armed,
send-ready route. Stale phrase sweep over mig/ + frontend/src
is clean. Live expiry proof: "sell gold" proposal button
"Confirm manual order (115s left)" greyed to "Expired — ask
MiG again" at 120s; never confirmed, no order placed.
Deployed: version in use forward-test-6-chat-shortforms,
preflight ready, route ARMED, sync green, positions 0,
forward trades still 0. Tests: test_mig 186/186,
test_entry_trace 8/8, test_reliability 65/65,
test_dashboard_overlays 9/9, test_mt5_modify 4/4 (mock-scope
test fix only).

## 2026-12-14 — Chat short-form orders built (06-chat); live proof plumbing-tagged

Parser generalised (token scan: direction, optional lots
default 0.01, symbol gold/xau/btc synonyms, optional stop/
target). Missing levels proposed at offer time from live
quote + ATR14(H1) (stop 1.5x, target 3.0x, risk $ and % of
snapshot balance shown); ATR/price unavailable -> exact
refusal + explicit-levels fix. Bare yes/confirm works only
with exactly one pending proposal (Pending.count/latest);
several pending requires the code. Incomplete order-like
phrases refuse with parse reason + format fix (never bare).
Live proof: "sell gold" -> proposal (stop 3721.556, target
3641.039, risk $26.84 = 0.25% of snapshot balance) -> "yes"
-> ticket 668567846 SELL 0.01 @3695.293, broker SL verified,
closed. Plumbing-tagged, excluded from forward evidence
(live fwd trades remain 0). Zero forward trades existed at
build time; C3 unchanged.

## Preregistration — Track B analysis layer (2026-12-12, before building)

Exact parameters for Items B-F and the Item H ablation. Frozen
before any run; changing any number below after seeing results
requires a new dated entry here and counts as a new variant.

### F. Confluence score (equal weights, 0/1/2 per component, max 10)
1. Trend alignment (from C): 2 = aligned with the trade direction
   and |alignment| >= 0.6; 1 = direction matches weakly or trend
   is range; 0 = opposed.
2. Level proximity: 2 = nearest scored level in the entry
   direction within 0.5xATR; 1 = within 1.0xATR; 0 = farther.
3. Pattern (E): 2 = aligned trigger pattern at a scored level in
   the HTF trend direction; 1 = aligned pattern anywhere; 0 = none
   or opposing.
4. Regime: 2 = TRENDING aligned with direction; 1 = RANGING;
   0 = opposite trend or chaos.
5. Costs: 2 = effective spread <= 0.25xATR; 1 = <= 0.5xATR;
   0 = wider. (BTC effective spread = max(measured, 5.0 floor).)

### B. Bias / grade / tradeable
- Bias: bullish if alignment score > +0.2, bearish if < -0.2, else
  neutral (alignment from C, signed -1..1).
- Grade: A = confluence >= 8; B = 5-7; C = <= 4.
- tradeable_now: mirrors the latest gate verdict when a decision
  row exists (ok/pass), else False with reason "no verdict yet".
  "wait" (C grade / NO_SETUP) is a valid answer; nothing forces a
  trade. B/F are analysis-only: **no automatic decision changes**
  on the basis of this layer unless the owner approves after the
  ablation (owner rule 6).

### C. Structure engine v2 (NEW candidate family, not C6)
- Swing multiple: **1.0 x ATR(14)** zigzag retracement on the same
  timeframe. A swing high confirms when a later bar closes at
  least 1.0xATR below the running extreme (mirror for lows).
  Swings are usable only from their confirmation bar onward.
- Labels: successive confirmed highs = HH/LH, lows = HL/LL.
- Trend per timeframe from the last two confirmed pivots of each
  type (HH+HL up, LL+LH down, else range), read on D1, H4, H1.
- Alignment score = (2*D1 + 2*H4 + 1*H1 signed values) / 5,
  each +1 up / -1 down / 0 range.
- BOS: close beyond last confirmed swing in trend direction.
  CHoCH: close beyond last confirmed swing against the trend.
- The Track A C6 fractal-5 rules remain a frozen historical
  trial; its numbers are never reused for this engine.

### D. Key levels
- Previous UTC day/week/month high/low from daily bars.
- Round numbers: gold step 50 (major 100), BTC step 1000
  (major 5000), nearest two above and below price.
- Swing clusters within 0.25xATR (setup timeframe).
- Score = touches x recency, recency = 1 / (1 + age_days/30) from
  the last touch timestamp. Zones are the cluster ranges.

### E. Candlestick patterns (ATR-relative, exact)
range_vs_atr = bar range / ATR(14) on the same timeframe.
- doji: body <= 0.10 x range AND range >= 0.5 x ATR
- hammer: lower wick >= 2 x body, upper wick <= 0.5 x body,
  range >= 0.5 x ATR (body 0 falls to pin bar)
- shooting star: mirrored hammer
- pin bar: dominant wick >= 60% of range, body <= 40% of range,
  range >= 0.5 x ATR
- engulfing: body fully engulfs prior body (opposite colours),
  range >= 0.8 x ATR
- inside bar: high < prior high AND low > prior low (strict)
Trigger rule (confluence component 3): a pattern counts as a
trigger only at a scored level (within 1.0xATR) AND in the
higher-timeframe trend direction; elsewhere it is logged as
informational only.

### H. Ablation protocol (structure -> +levels -> +patterns)
- S0 structure-only: entries on BOS/CHoCH-aligned swing breaks
  from the v2 engine (spec at build time, frozen in the run log).
- S1 = S0 + level filter (entry within 1.0xATR of a scored level).
- S2 = S1 + pattern trigger required (E rules above).
- Datasets: XAUUSD broker H4, BTCUSD Binance H4. Costs: corrected
  price-terms stress, base + middle levels reported. Metrics per
  amended GATES.md incl. phase splits. Every S-variant counts as
  a trial; the penalty tier at ablation start is >25 variants
  (PF >= 1.5 and positive every year) per GATES.md.
- Neighbours for the v2 engine (swing multiple 0.75 / 1.25) run
  ONLY if a base variant first passes the amended gate.

## 2026-12-12 — Ablation S0/S1/S2 (new ATR structure engine, Item H)
Engine: analysis/structure.py ATR zigzag (1.0xATR, preregistered),
reconciled to ONE implementation (charts pivots keep their fractal
mode inside the same function - forcing zigzag there broke chart
patterns 58/58 -> 38/58, then restored). C6 fractal-5 numbers above
remain frozen history and were NOT reused. Datasets XAU H4 broker,
BTC Binance H4. Costs: corrected price-terms stress.
- S0 structure-only: XAU 263t base +13.92% PF1.323 avgR0.151,
  @+0.50 +12.61% PF1.287. BTC 499t base -2.42% PF0.934,
  @+25 -3.67% PF0.902.
- S1 +levels filter (entry within 1xATR of a scored level):
  XAU 246t +12.74% PF1.305 (WORSE than S0); BTC 475t -2.99%
  PF0.918 (worse). **Levels filter adds nothing on either symbol
  - ablation FAILS the layer; levels stay informational (chat/
  view), not an entry requirement.**
- S2 +patterns trigger: XAU 95t +8.22% PF1.551 avgR0.228
  (@+0.50 PF1.509) - patterns improve per-trade quality on gold
  (PF 1.31 -> 1.55 vs S1) but cut trade count below 200 and total
  net. BTC 212t -0.11% PF0.993 @base (@+25 PF0.961) - patterns
  rescue BTC from 0.918 to ~breakeven, no edge.
- Verdict: **no layer combination passes the amended gate**
  (trial count now ~121 variants, tier PF>=1.5 + every-year:
  S2 gold PF clears 1.5 but fails count (95 H4 trades, 5.8y) and
  both-symbols; S0 gold fails tier and BTC). Patterns stay as a
  confluence component (they improve avgR on both symbols);
  levels stay informational. Route remains OFF.

## Preregistration — C9 basket profit-exit rule (2026-12-12, before testing)

Owner-specified exact numbers, frozen before any C9 run. Config
keys in `config.py` (all scaled per 0.01 lot by
`total_lots / 0.01`, so thresholds stay meaningful at other sizes):

- Basket = >= 3 open positions on one symbol (ALL positions on
  the account count - bot, manual and sampler magics alike;
  magic is a reporting tag only, never a permission).
- Basket profit close: combined NET profit >= **$1.00** x scale.
- Basket trailing accept: if the basket's observed peak net
  profit has reached >= **$0.70** x scale and current net profit
  has fallen back from that peak while remaining >= $0.70 x
  scale, close the basket (accept the pullback win).
- Never close a basket at a net loss under this rule: both
  triggers require net >= +0.70 scale by construction.
- Single position: arm its trailing exit at net >= **$2.00** x
  scale; once armed, close if net falls back **30%** from its
  observed peak; hard close at net >= **$8.00** x scale.
- NET profit = MT5 position profit (fills at ask/bid, swap
  included by the terminal) minus measured commission
  (`COMMISSION_PER_LOT_USD` x lots). The broker-side stop loss
  is never removed or widened by this rule; closing is the only
  action. Total open-risk caps and the daily loss cap still
  apply unchanged (the rule only ever reduces exposure).

### C9 backtest protocol (preregistered)
- Entries: the existing ema_cross signals (unchanged), allowed to
  overlap concurrently (the basket rule needs concurrency to be
  testable at all; serial one-at-a-time results are reported as
  the comparator from the harness baselines).
- Comparator: identical concurrent entries with the plain
  1.5x/3.0x ATR stop/target exits and NO profit-exit rule.
- C9 exits replace the profit target only: SL 1.5xATR unchanged;
  basket/single profit rules above evaluated at each bar close
  on close-price nets; intrabar SL fills pessimistically first.
- Datasets/costs: XAUUSD broker M15, BTCUSD Binance M15, corrected
  price-terms stress (base + middle levels), measured commission.
- Report: win rate, average win, average loss, profit factor,
  max drawdown %, largest single loss $, and the share of basket
  episodes that end by stop-out rather than profit exit - for
  both arms, honestly, including if C9 is worse.

## Plumbing test run (2026-12-12) — EXCLUDED FROM EVIDENCE
- Owner-instructed demo plumbing test: route armed briefly to
  verify end-to-end order flow. Every order from this run is tagged
  `strategy_version="ema_cross_plumbing_test"` on the signal, the
  route ledger record and the audit journal.
- **Excluded from all research evidence**: not counted in any
  variant, trial count outcome, or gate evaluation. ema_cross has
  already failed the gate (above); plumbing fills prove only that
  orders, stops, caps and the exit manager work mechanically.

## Preregistration — Portfolio research (Master Brief Item 1, 2026-12-13, before running)

Frozen candidates (no tuning, harness `tools/tracka_candidates.py`
+ `tools/ema_walkforward.simulate`): **C2** Donchian-55 both
directions, **C3** Donchian-55 long-only with signal-bar close
above the 200-bar SMA; ATR14 stop 1.5x / target 3.0x; serial
per-market simulation; `scenarios_for` costs (base + middle
stress, price-terms/%-of-median-close as already implemented).

Markets (11): XAUUSD-yahoo-D1, BTCUSD-binance-D1, XAGUSD-yahoo,
XPTUSD-yahoo, ETHUSD-binance, EURUSD/GBPUSD/USDJPY-broker-D1,
SPX500/NDX100/DJI30-yahoo (all D1).

### Portfolio constructions (applied to the frozen per-market
trade lists, merged by entry time; overlapping trades allowed)
- **P1 equal risk:** every trade risks the same % of current
  realised equity, applied to the trade's net R at exit.
  Reported at 0.5% / 1% / 2% per trade.
- **P2 volatility-targeted:** per-trade risk = 1% base scaled by
  `clip(expanding_median_atr_pct / atr_pct_at_signal, 0.5, 2.0)`
  where atr_pct = ATR14/close at the signal bar and the median
  is expanding-to-date per market; **total open-risk cap 6%**
  of equity (new trades scaled down to fit, skipped when the
  cap is already reached); **de-risk:** while realised equity
  is >10% below its realised peak, new sizes are halved until
  a new realised high. Also reported at 0.5/1/2% base scalings
  of the same construction (cap and de-risk unchanged).
- Comparators: (a) the same P1/P2 on gold+BTC only; (b)
  equal-weight buy-and-hold over the stated common window
  (first date all 11 markets have bars → last common date),
  1x unlevered, costs at base scenarios, read in %.

### Reporting (per candidate x construction x scenario)
CAGR %, max drawdown %, longest underwater (days), Calmar,
trade count, net PF + block-bootstrap 95% CI (GATES amendment:
5000 resamples, block 20, seed 20261213, at middle stress),
Monte Carlo p95 max drawdown (5000 iid trade-R resamples at
1% risk), per-market PF/R table, phase splits (existing
labels), per-year net %, correlation matrix of per-market
daily realised returns on the common window, and the
pre-2021 vs 2021+ split (gold spliced Yahoo→broker-D1 by
date at 2021-01-01 for the tradable rerun; other markets
split on their own series where the span allows).

### Tradable-subset rerun
Exness terminal symbol list queried read-only (symbol, min
lot, contract size); rerun P1/P2 at 1% on tradable markets
only, broker spreads/contracts where broker bars exist,
middle stress as implemented; minimum account for 1% risk
at minimum lot = median stop-risk-at-min-lot / 0.01 per
market. Virtual $2k/$5k accounts: % curves are scale-free
by construction except min-lot feasibility, so the
minimum-account table is the $2k/$5k answer (stated, not
simulated with fake fractional lots).

### C7 addendum
C3+pyramiding (frozen preregistration above) on XAU+BTC
pooled: max drawdown %, Calmar, Monte Carlo p95 at base and
middle stress.

### Analysis journal (build now, grade when filled)
Every H1-close MiG analysis and every chat "analyse" appends
one JSONL row (bias, grade, components, tradeable, symbol,
price, ATR) to `data/analysis_journal.jsonl`; a filler adds
+1/+3/+7-day price changes in ATR units as bars mature.
Grading report compares A vs B vs C on filled rows only,
with counts stated (small-n honesty applies).

Pass lines for the verdict: amended GATES (family tier
PF ≥ 1.3 pooled + CI lower bound PF > 1.0 at middle stress),
reported under both counting rules (variant tier PF ≥ 1.5 +
every-year-positive shown alongside). Drawdown/Calmar have
no preregistered pass line; they inform the verdict.

## Execution-realism checks (2026-12-12)
- Signals use closed bars only: donor generators read bar[i]
  close at bar i; entries fill at bar i+1 open. Stored broker
  bars exclude the forming bar (backfill drops it); Yahoo daily
  bars are completed exchange days.
- Gap slippage: a gap through the stop fills at the open in the
  simulator (pessimistic, as live).
- Daily timezone consistency: broker D1 bars stamp midnight UTC;
  Yahoo GC=F stamps the exchange-day boundary (04:00/05:00 UTC,
  DST-shifted). Each source is internally consistent; cross-source
  joins must use dates, not epochs.
- Yahoo GC=F vs broker D1 overlap 2021-2026 (1,496 common days):
  median close diff 0.36%, p95 1.49%, 59.8% within 0.5%. 37 days
  where the two feeds' 1-day moves disagree by >1.5% - these
  cluster in adjacent-day pairs, i.e. day-boundary misalignment
  on big-move days dominates; futures-roll jumps cannot be cleanly
  separated from that misalignment in this data. Treat Yahoo
  daily levels as research-grade (basis ~0.4%), not tick-true.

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

## 2026-12-16 � Entry-model Stage 2 ablation L0-L5 (dev only, holdout untouched)

Preregistered in docs/ENTRY_MODEL_PLAN.md (E), run after owner
approval of the Stage 1 report. Tool: tools/entry_ablation.py.
Walk-forward over development M15 (94,365 bars / 1,244 days,
2022-09-19..2026-09-17); locked holdout (2026-09-17..12-16)
excluded by construction. Costs $0.20 spread + $0.11 commission
per 0.01; fills next open + 0.05xATR adverse; seed 20261216,
5,000 day-cluster bootstraps.

| rung | signals/day | cap refusals | avgR net [95% CI] | net $ | maxDD %virt |
|---|---|---|---|---|---|
| L0 sweep | 2.879 | 156 | -0.286 [-0.368,-0.203] | -3,275.92 | 170.5 |
| L1 +MSS | 0.988 | 772 | -0.188 [-0.391,+0.031] | +52.34 | 34.5 |
| L2 +FVG | 0.565 | 413 | -0.417 [-0.639,-0.173] | -738.62 | 41.4 |
| L3 +OTE | 0.057 | 0 | +0.133 [-0.532,+0.857] | -44.84 | 7.4 |
| L4 +HTF | 0.006 | 0 | -1.066 [-1.097,-1.045] | -42.51 | 2.1 |
| L5 +KZ | 0.000 | 0 | no signals | 0.00 | 0.0 |

Paired deltas vs previous rung (Holm across 5): L1 +0.652
[+0.356,+0.979] p_holm 0.000 -> KEPT (mechanically; L1 avgR
itself is still negative). L2 +0.045 [-0.232,+0.326] p 1.0 ->
not kept. L3 +0.081 [-0.001,+0.262] p 0.479 -> not kept.
L4 -1.200 (diff-of-means) p_holm 0.154 -> not kept (negative).
L5 no signals -> not kept. Per the keep-rule, the failed L2
rung bars L3-L5 from promotion. Months-to-evidence at
Delta 0.10R (paired sigma): L1 ~397, L2 ~3,219, L3 ~254 -
promotion evidence is NOT feasible at these signal rates and
sigmas. Chase-skip never triggered (0 in all rungs). Not
promoted; no live shadow started. Holdout untouched.

## 2026-12-16 � Challenger (e) sweep/MSS/FVG/OTE: PARKED

Owner decision recorded 2026-12-16 (urgent preregistration/
reporting fixes). The Stage 2 ablation (dev data only, see
the 2026-12-16 ablation entry) found: +MSS kept mechanically
(paired +0.652R, Holm p=0) but its own avgR still negative;
+FVG, +OTE, +HTF, +kill-zone not kept; L5 zero signals.
Expected months to evidence at Delta 0.10R are decades-to-
centuries at observed signal rates and paired sigmas -
promotion evidence is infeasible as specified. Challenger (e)
is therefore PARKED: no live shadow, no promotion path on
this configuration. The locked holdout (2026-09-17..12-16,
sha256 in docs/ENTRY_MODEL_PLAN.md) remains untouched and
unexamined. Any new entry concept requires a NEW
preregistration and a fresh out-of-sample plan; no parameter
tuning on the development period used here.

## 2026-12-17 � Shared daily trade cap 10 -> 17 (owner-approved)

Amendment recorded 2026-12-17T09:12:35Z before deploy (full
text in docs/CHANGELOG.md). Old cap bound on 1 of 4 days
(2026-12-16, 10 trades, 8 refusals). Closed lane trades at
amendment: 15. Checkpoint reports before/after split at the
amendment timestamp. Hourly own daily cap (10) unchanged.

## 2026-12-17 � Hourly own daily cap 10 -> 17 (owner-approved, staged)

Amendment recorded 2026-12-17T09:19:16Z before deploy
(CHANGELOG entry has the full text). Reason: cap-10 bound
2026-12-16 13:45-15:30 NY overlap. Closed lane trades at
amendment: 15. Deploy staged awaiting owner approval.
