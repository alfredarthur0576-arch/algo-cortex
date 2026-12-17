# Exit-geometry shadow lab — preregistration (Part C)

Dated **2026-12-16**, written and committed **BEFORE** any replay
result is computed (owner instruction, loss diagnosis Parts A–D).
Offline analysis + shadow logging only. No change to the live
hourly lane, v2, caps, stops or exit rules. Everything here is
EXPLORATORY: the replay period is development data and cannot be
promotion evidence for any variant.

## Entries (identical for every variant)

All hourly-lane (tag `practice`, bot-opened) fills since the lane
started (2026-12-14). Entry price = actual broker fill; ATR =
ATR14(H1) on closed H1 bars at entry. Path data: M1 bars from the
entry minute forward (max 7 days per trade).

## Variants (at most 5, exactly as specified here)

Common conventions: gap-through-stop fills at the bar open;
same-bar stop+target touch -> stop first; costs deducted per
trade: spread $0.20 + commission $0.11 per 0.01 lot; R is net $
divided by the variant's initial stop risk $.

- **X0 — current rule (baseline).** Broker SL 1.5xATR(H1), TP
  2.0xATR(H1); breakeven+buffer stop (entry +/- $2.50 per 0.01
  lot, i.e. 2.50 price units) once price extends beyond it;
  trailing stop 1.5xATR(H1) from the best favorable price after
  BE arms, tightening only; single-position early exit: arms at
  net >= +$2.00, closes on 30% giveback from peak (at bar close),
  hard close at net >= +$8.00 (at bar close); Friday >=20:00Z
  flatten included.
- **X1 — plain broker-only.** SL 1.5xATR(H1), TP 2.0xATR(H1);
  no BE, no trail, no early exit.
- **X2 — current + time stop.** X0, plus: at the first M1 bar
  starting at/after entry+3h, if net at that bar's close <= 0,
  close at that close.
- **X3 — tighter initial stop.** SL 1.0xATR(H1), TP 2.0xATR(H1);
  X0 early-exit machinery otherwise unchanged.
- **X4 — R-based.** No $-based early exit. Initial SL 1.5xATR(H1);
  move stop to breakeven (entry price) once favorable excursion
  reaches +0.5R; then trail at 1.5xATR(H1) from best favorable
  price, tightening only; target 3R (3x initial risk distance).

Replay simplifications stated upfront: trail ATR is fixed at its
entry value (live uses current H1 ATR each pass); X0 basket
(3+ positions) rule is replayed per-trade as the single-position
rule; intrabar order per M1 bar: (1) adverse extreme vs active
stop, (2) favorable extreme updates peak/BE/trail for later
bars, (3) TP, (4) giveback/hard/time exits at bar close.
Friday flatten applies to all variants (live lane rule).

## Reporting (per variant)

n resolved, win rate, avg win, avg loss, largest loss,
expectancy/trade $, avg net R with day-cluster bootstrap CI
(5,000, seed 20261216, cluster = entry UTC day), paired delta
avgR vs X0 with day-cluster bootstrap CI, Holm correction
across the 4 comparisons (X1..X4 vs X0), max drawdown
(cumulative net $ curve), stop-outs per 100 trades (exits at
the initial stop level), unresolved count. Sample size/time
needed: paired sigma -> n for delta 0.10R at 80% power, and
months at the observed lane entry rate.

## Forward shadow logging

On every new hourly-lane fill, the scanner appends an
`exit_geometry_shadow` audit record with ticket, entry,
direction, ATR(H1) and each variant's initial SL/TP (X3/X4
differ) — logging only, no orders, no behaviour change.
Outcomes for forward entries are resolved later by this same
replay tool on identical signals. Deploy only while flat,
between H1 decisions.

## Amendment 2026-12-17 — X5 invalidation exit added (before computing)

Owner instruction (reissued loss-diagnosis prompt). X0-X4 above
are unchanged. One variant is ADDED, preregistered here before
any X5 result is computed; all six variants are then replayed
in one run for a consistent Holm family of 5 comparisons
(X1..X5 vs X0):

- **X5 — invalidation exit.** Disaster stop 1.5xATR(H1) and
  TP 2.0xATR(H1) as X0; current early profit exit retained
  (BE+buffer, 1.5xATR trail, giveback/hard-$8, Friday flatten,
  all as X0). PLUS two close-based invalidation exits at
  market, evaluated on closed bars only:
  (i) a CLOSED M15 candle breaks the last confirmed M15 swing
  (ATR-zigzag 1.0 engine, confirmed swings only) against the
  trade — long: close below last confirmed M15 swing low;
  short: close above last confirmed M15 swing high — exit at
  that M15 bar's close;
  (ii) the overall H1 bias (analysis overall vote at each H1
  close) flips to the opposite direction against the trade —
  long: becomes BEARISH; short: becomes BULLISH (NEUTRAL does
  not trigger) — exit at the next M1 bar open after that H1
  close. Entry bias is the overall bias at the entry H1 close.
Order within a bar: disaster stop / TP checks first (as X0),
then invalidation at bar close. Everything else identical.

## Decision rule for the recommendation (Part D)

If exactly one variant shows paired delta vs X0 with Holm-
adjusted CI entirely above 0, say so with uncertainty.
Otherwise: "no evidence of a better geometry". Recommendation
only in this round; nothing live changes without approval.
