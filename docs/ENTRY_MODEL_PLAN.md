# Entry Model Project — Stage 1 preregistration (display, logging, analysis only)

Dated **2026-12-16**, written and committed **BEFORE** the perception
detector runs on any data (owner Prompt 3). Shadow only; no live
changes to strategy, signals, risk or exits. Stage 2 (E) is plan-only
in this round; nothing in E/F runs without further owner approval.

## A. Perception module (pure, closed bars only)

New module `analysis/perception.py`. Inputs are closed candles only.
Look-ahead test mandatory: detector output at bar t with the full
series must be identical to output on the series truncated at t
(fixture test in `tests/test_perception.py`, gating).

- **Swings:** existing ATR-zigzag confirmed pivots
  (`analysis.structure.find_swings`, atr_multiple=1.0).
- **Equal highs/lows:** clusters of >=2 confirmed swings of the same
  kind within **0.10 x ATR14** (of the base timeframe of the series
  passed in). Level price = median of cluster members; touches =
  member count; last touch = latest member time.
- **Session pools:** prior-completed session high/low per window.
  Windows (UTC, measured from our data — see sensitivity note):
  Asia 00:00-06:59, London 07:00-12:59, NY 13:00-18:59.
  Kill-zone (Stage 2 rung input): 12:00-15:59Z.
  Sensitivity (run before this plan was locked, activity stats only):
  median-range and displacement peaks are at **13:00Z in both
  summer and winter** samples -> per the owner rule, windows stay in
  UTC. Secondary: London-open bump is 07:00Z summer / 08:00Z winter
  (=08:00 Europe/London local both seasons); recorded, not adopted.
  **Contamination note:** windows were measured on the full history
  including the holdout period below; the kill-zone rung is
  therefore reported as mildly contaminated.
- **FVG:** 3-candle definition. Bullish: low[i+1] > high[i-1], zone
  [high[i-1], low[i+1]]; bearish mirror. Size >= **0.25 x ATR14**
  (ATR at formation bar i+1... at bar i, the middle candle's index).
  Valid until a candle **CLOSES through** the zone (bullish: close <
  zone bottom) or **96 M15 bars** pass (expiry counted in bars of
  the series the detector runs on; Stage 2 base is M15).
  *Mitigated* = any later bar's range has overlapped the zone;
  *unmitigated* = untouched so far. Display list carries both
  mitigated and unmitigated still-valid zones, tagged; Stage 2
  requires unmitigated.
- **Displacement candle:** |close-open| >= **1.0 x ATR14**.
- **Unified level score:** TFweight x touches-factor x recency x
  (1 + overlap). TF weights: D1 1.0, H4 0.8, H1 0.6, M30 0.45,
  M15 0.3 (cluster takes the max weight among its sources).
  touches-factor = 0.4 + 0.6 x min(touches,5)/5. Recency =
  1/(1 + age_days/30) from last touch (existing house formula).
  Overlap types counted per cluster from {swing, period, session,
  equal}; bonus = min(0.5, 0.25 x (n_types - 1)) for n_types >= 1.
  Score is display/selection only; no gate reads it in Stage 1.

## B. Chart display

- Toggle remembered per browser (`localStorage`), **ON by default**
  for the owner's browser; clean (off) is the stored choice once
  toggled off. (A brand-new browser therefore starts ON; recorded
  as the owner-default interpretation.)
- Always draw **PDH/PDL** (broker-midnight-UTC day boundary,
  preregistered) when in chart range, even when the nearest-3
  selection would exclude them.
- Plus the **nearest 3 scored levels above and 3 below** current
  price (max ~8 labelled lines incl. PDH/PDL; ties/distance vs
  score: selection by distance, label shows score).
- FVG zones drawn as bands (still-valid zones only), capped at the
  6 nearest to price.
- **Sensitivity (reported, not adopted):** occurrence counts of
  PDH/PDL-type pools under the New York 17:00 close day boundary
  vs broker midnight UTC, on the development period.

## C. Occurrence audit (outcomes-free funnel first)

Development period only (see F). Stable occurrence IDs:
`sha1(kind|bar_time|price_milli)[:12]`. Report per-day occurrence
counts: each pool type (PDH/PDL/PWH/PWL/Asian-H/Asian-L/equal-H/
equal-L), FVG formations, displacement bars, sweep events
(trade-through + close back inside vs any pool, M15).
Over ALL occurrences (no subsets, no hand-picked examples):
- FVG hold-rate: share not closed-through within 96 bars.
- Displacement continuation: share followed within 4 bars by a
  close beyond the displacement bar's high (up) / low (down).
- Equal-pool sweep rate: share swept (trade-through + close back
  inside) within 20 bars of cluster completion.
- Reaction rate by level-score bucket (tertiles of the unified
  score): touch = a later bar's range intersects level
  +/-0.10xATR14; reaction = a close back inside (away from the
  level side) within 5 bars after the touch. Tests whether the
  score has predictive meaning at all; no threshold is tuned from
  this in Stage 1.

## D. Entry-timing diagnosis (descriptive until n is adequate)

Population: ALL closed practice trades (hourly lane; v2 shadow
signals when they exist; manual trades as context only, segregated).
Owner_close excluded from lane statistics. Features per entry:
existing classes — adverse excursion in first 15 minutes (MAE in R
over M1 bars), extension from last confirmed swing (ATR units),
time since last BOS/CHoCH, MAE/MFE over 4 and 12 M15 bars;
zone-based — distance to PDH/PDL (ATR units at entry), distance to
nearest unmitigated FVG (signed, ATR units), OTE position (% of
last displacement leg), session + kill-zone flags.
Report counts, avg R and net by class with bootstrap CIs; **state
plainly when n is too small and mark descriptive**. Includes:
specific explanation of the 2026-12-16 02:00 BUY (ticket
676231827) from its logged context and bars; and a 48-hour table of
overall/view bias per H1 close vs entries taken (why bias flips).

## E. Stage 2 plan ONLY (do not run in this round)

Challenger (e) "liquidity sweep -> MSS -> FVG/OTE retracement",
shadow only, M15 closed bars. Pools: PDH/PDL, PWH/PWL, prior Asian
H/L, equal H/L. Sweep = trade-through + close back inside.
MSS = close beyond last confirmed opposite swing with displacement
(body >= 1.0xATR14 M15; wicks never count). Leg = sweep extreme to
extreme through MSS bar; OTE zone = 62-79% retracement.
Entry only after a confirmation candle CLOSES in the zone and the
zone overlaps an unmitigated FVG; fill = next open + 0.05xATR14
adverse charge; skip if next open > 0.5xATR14 beyond zone far edge;
setup expiry 24 M15 bars after MSS. Stop beyond sweep extreme +
0.10xATR14, min distance 0.5xATR14(M15), refused if stop risk >
$30 on the $2,000 virtual basis (count refusals per rung).
Target = nearest opposite pool; require RR >= 1.5. Costs: spread
$0.20 + commission $0.11 per 0.01 lot. Ablation ladder L0 sweep
only -> L1 +MSS -> L2 +FVG -> L3 +OTE overlap -> L4 +HTF filter
(D1+H4 structure + 200-day side) -> L5 +kill-zone.
Keep-rule: layer kept only if paired delta net avgR vs previous
rung has day-cluster bootstrap (5,000) 95% CI entirely above 0
under Holm across the 5 comparisons; a failed rung bars higher
rungs from promotion. Order blocks deferred.

## F. Evidence plan (locked now, executed only after approval)

Holdout locked **2026-12-16**: most recent 3 months of XAUUSD M15,
window 2026-09-17T09:00Z..2026-12-16T09:00Z, 5,866 rows,
sha256 fed1312a9c92aeccd099f7fd764175df2f44e0872f765313d6c5b427074b4052
(serialised time|open|high|low|close lines). The window is not
examined for outcomes. Development period = all earlier M15 bars
(94,359 rows). Used periods ledger: the exploratory v2 60-day
replay (Oct-Dec 2026, marked used/excluded in docs/PRACTICE_V2.md);
session-window measurement (full history incl. holdout, activity
stats only, noted above). Ablation later: walk-forward on
development data, constants exactly as above, no tuning; holdout
used once at the end. Promotion: holdout pass, then forward shadow
under v2-style gates. Per rung report signals/day, expected months
to evidence, and whether promotion evidence is feasible at that
rate. **Nothing in E/F runs until the owner approves the Stage 1
report.**
