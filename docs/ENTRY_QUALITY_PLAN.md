# Entry-quality shadow lab — preregistration (2026-12-17)

Written and committed BEFORE computing any result in this lab
(owner instruction). Analysis, logging and display only; no
change to the live hourly lane, v2, caps, stops or exit rules.
Everything is exploratory: the replay period is development
data and cannot be promotion evidence.

## 1. Reconciliation + parity (definitions fixed here)

- **Replay/live reconciliation:** fee-for-fee trade-by-trade
  comparison of the exit-geometry lab X0 replay (16 fills,
  net -$4.87) against live lane outcomes (deal-derived nets).
  Each fill classified: identical exit, or differs by
  (a) owner-close override (replay holds to rule exit),
  (b) intrabar-order/timing approximation, (c) trail-ATR
  fixed-at-entry vs live current ATR, (d) basket-vs-single
  rule scope, (e) entry-bar partial-minute inclusion.
- **Parity:** offline reconstruction (detector on truncated
  history-store bars at each logged decision) vs logged live
  decisions — hourly entries (direction, entry, stop, target)
  and v2 shadow rows (ok/stage/trigger/direction/bar_time).
  Every mismatch listed with cause: forming-candle inclusion,
  quote source (live mid vs history close), data timing
  (provider vs store bars), or parameter drift (code changed
  between live logging and reconstruction). No thresholds
  change from parity findings; a cause that is a code bug gets
  fixed, a data-timing cause gets documented.

## 2. Decision-level shadow log (all H1 closes, directional bias)

Universe: every H1 close since the lane started
(2026-12-14T11:00Z) whose overall bias is BULLISH or BEARISH,
whether or not the lane traded. One record per close:
stable decision ID `h1shadow|<close_ts>|<bias>`, overall +
view bias, D1/H4 structure trends, 200-day side and values
(D1 close, SMA200), session (Asia/London/NY/evening by close
hour), ATR14(H1), spread (measured 20pts = $0.20 at 0.01 lot),
lane action actually taken (ticket, or reason not traded:
hour cap / shared cap / window / neutral-fallback conflict /
market-closed-or-host-asleep era), hypothetical entry price
(H1 close price), and outcome under the CURRENT exit rule
(X0 of docs/EXIT_GEOMETRY_PLAN.md) with the same costs
($0.20+$0.11), gap-at-open fills and stop-first rule.
Backfilled rows are labelled `retro=true`; live rows are
appended by the scanner at each H1 close (logging only).
Outcomes resolve mechanically from stored M1 bars; expired
after 7 days of path = unresolved (reported).

## 3. Entry variants (exits unchanged X0; identical decisions)

- **Baseline:** every directional-bias decision traded as in
  section 2.
- **Y1 regime-aligned:** skip BUY when D1 close < SMA200 at
  the decision close; skip SELL when D1 close > SMA200.
- **Y2 confirmed entry:** do not enter at the H1 close. Wait
  up to 3 M15 bars for a CLOSED M15 candle in the bias
  direction (BUY: close > open; SELL: close < open); enter at
  the next M15 open with the standard 0.05xATR(H1) adverse
  charge (stop/target from the fill price, ATR(H1) at the
  decision close). Skip if, at the confirmation close, price
  has already moved >0.5xATR(H1) from the H1 close price in
  the bias direction (don't chase), or if the overall bias
  has flipped against the trade (checked against the bias
  series at the confirmation time; within 3 M15 bars no new
  H1 close occurs, so this is vacuous in-window and stated
  as such). No confirmation within 3 M15 bars -> skip.
- **Y1+Y2 combined:** both filters.
Comparisons: Y2 paired-by-decision vs baseline (entries
differ); Y1 and Y1+Y2 are filters, compared by day-cluster
difference-of-means (paired-on-common is degenerate for pure
filters). Day-cluster bootstrap 5,000, seed 20261216; Holm
across the 3 comparisons. Report per variant: n decisions,
n trades, win rate, avg win/loss, largest loss, stop-outs per
100 (initial-stop exits), expectancy/trade $, avg net R with
CI, paired/diff delta with CI, direction split, sample size
and months needed (sigma from the comparison's own deltas,
delta=0.10R planning).
**Independence warning (preregistered):** hypothesis
H-2026-12-16-SELL arose from the used exploratory replay
period, and the lane's live trades since then come from the
SAME falling-gold regime (D1 below SMA200). A Y1/Y2 pass on
this period is therefore NOT independent confirmation.
Independent confirmation is defined in advance as a later
period when D1 is ABOVE SMA200 (bull regime), evaluated
forward, untouched by this lab.

## 4. Display flags (no behaviour change)

COUNTER-REGIME flag on order/risk cards, alerts and trade
reviews whenever trade direction opposes the D1-vs-SMA200
regime at entry; regime line on the dashboard banner
(price vs SMA200 values + side). Computed from the analysis
regime200 block already present at entry.

## 5. Checkpoint additions

Daily checkpoint prints: stop-outs so far (lane), net in
stop-outs, and the three-view table (lane only / plus
MiG-opened owner closes / all-in account) — already partly
present; completed here as the standing daily format.
