# Practice v2 — Opportunity Engine (PREREGISTRATION / DESIGN)

Status: **DESIGN ONLY — awaiting owner confirmation. Nothing
in this document is built, enabled, or deployed.** The
current hourly practice lane (`practice-5-safeguards`, tag
`practice`) keeps running unchanged throughout Step 1 and,
if v2 is later built, alongside v2 for shadow A/B.

- Instrument: XAUUSD only. Venue: Exness MT5 **demo** only.
- New tag: **`practice_v2`** — never the frozen C3 tag
  (`c3_donchian_goldbtc_fwd1`), never `practice`. Checkpoint
  populations stay disjoint by tag forever (fireproof test
  to be added at build, mirroring the existing tag test).
- Lot: fixed **0.01** per position. No sizing-up, ever.
- Every position carries a broker-side stop from entry;
  trailing/scale-outs only ever move stops profit-direction.

## 0. Measured inputs (2026-12-15, `data.history`, live ticks)

All thresholds below are derived from these numbers, not
assumed. Re-run the measurement scripts before build; if
inputs moved materially, this preregistration is amended
*before* building, never after.

- **ATR14 percentiles (all-history):** M15 median **3.43**
  (p25 2.15 / p75 6.94 / p95 12.92); H1 median **5.59**
  (p25 4.12 / p75 10.36 / p95 22.73). **Last 30d:** M15
  median **9.61** (p25 8.29 / p75 11.24); H1 median
  **19.89** (p25 17.83 / p75 23.51). Current regime is a
  high-vol regime vs history — hence percentile-vs-30d
  (relative), never absolute ATR cutoffs.
- **Range/ATR (bar range ÷ ATR14):** M15 median 0.88;
  H1 median 0.85. Squeeze proxy = 20-bar range percentile
  vs trailing 500 bars (M15 median 16.4 price units).
- **Spread (live ticks, Dec15):** median **20 points**
  flat all day (0.20 pips ≈ 0.002× M15 ATR) — spread cost
  is negligible vs ATR distances; the binding cost is
  slippage/first-minute range, not quoted spread. Stored
  bar `spread` column is sparse/backfilled (40 pts) and
  must not be used for live gating; live quote spread
  gates as today (metals ceiling 6.0 pips, backend recheck).
- **First-minute effect (recent 30d M1):** range/ATR
  median by minute-of-hour: m0 **1.36** → m1 1.16 → m2
  1.11 → m3 1.02 → m4 0.93 → m5 0.98 → m8–9 ≈0.85–0.88.
  The first minute after the hour is ~55% wider than
  minutes 8–9. First M15 bar after H1 close: median
  adverse/favourable excursion ≈ **0.19–0.20 H1-ATR**
  (p75 ≈0.35, p95 ≈0.74). M1 history is dense only from
  Sep 2026 — long-history M1 studies must say so.
- **Gold study (`docs/GOLD_PLAYBOOK.md`, retrospective):**
  BOS continuation ≈ **0.49–0.50**, CHoCH ≈ **0.49**,
  sweep-and-reclaim success ≈ **0.50–0.52** — all CIs
  include coin-flip. Scored levels: bounce 0.498 overall;
  high-score tercile **0.538**, lows 0.483. Impulse
  median ≈2.3–2.6 ATR; pullback depth median ≈0.9–1.1 ATR.
  **Implication (honest):** no trigger here has a proven
  directional edge; v2 is a *measurement* vehicle. Grades
  and filters exist to control cost/risk and to learn,
  not because an edge is established.
- **Hourly-lane live baseline (n=4 closed, preliminary):**
  4W/0L, avg win $3.35, avg R +0.133, net +$13.42, exits
  BE/trail 1, single-giveback 2, hard-$8 1; 100% ≤5 min
  held. Too small to judge; it is the A/B control, nothing
  more.

## 1. Volatility regime engine (evaluated every M5 close)

All quantities on **closed** bars only.

- `atr_pct` = percentile rank of current ATR14(H1) within
  trailing **30d of H1 ATR14** (500 bars). Dead <20,
  compressed 20–40, normal 40–80, expanded 80–95,
  spike >95.
- `squeeze` = 20-bar M15 range percentile (trailing 500
  M15 bars) **≤20** → squeezed; **≥80** → stretched.
- `expansion` = last M15 range ≥ **1.5× ATR14(M15)**
  (measured: p75 of range/ATR ≈1.20, p90 ≈1.59 — so 1.5×
  is a genuine expansion, not noise).

**Stand-aside rules (no new v2 entries; existing positions
still managed):**
- **Dead market:** `atr_pct < 20` **and** M15 range/ATR
  (last bar) < 0.65 (p25) → skip. Rationale: costs and
  noise dominate when both vol level and realised range
  are bottom-quartile.
- **Spike:** `atr_pct > 95` **or** last M15 range ≥
  **2.5× ATR** (p99 ≈2.76) → skip *new* entries this M5
  bar (still allow scale-outs/trails). One-bar shock lag
  protection, not a regime call.
- **Squeeze without trigger:** squeeze alone never opens;
  it only *arms* the breakout trigger (§2B).

## 2. Opportunity scanner (every M5 close, gold only)

Entry reference = first quote after the M5 bar closes;
signal valid **only** for that M5 bar (no chasing into the
next bar). All distances in **ATR14(M15)** unless stated.

Grades (A/B/C) mirror the existing view confluence
(0–10, A≥8 / B≥5). **Only grade B or better may open.**
Grade components are recorded on every signal (shadow too).

- **A) Trend pullback to scored level:** H1 structure
  trend (UP/DOWN) **and** price within **0.25×ATR(M15)**
  of a scored support/resistance level (existing
  `levels.compute_levels`, score ≥3.0) **and** last M5
  close shows reclaim direction (close back inside after
  tagging, or pin/rejection bar per existing pattern
  detection) **and** pullback depth from impulse ≤
  **1.25×ATR(H1)** (measured median ≈1.0; deeper = trend
  questionable). Direction = trend direction.
- **B) Post-squeeze breakout:** squeeze (≤20th pct) for
  ≥3 consecutive M15 bars, then an M5 close beyond the
  20-bar range extreme **with** that bar's range ≥
  **1.2×ATR(M15)** (p75) and close in the breakout
  direction's outer third. Direction = breakout side.
- **C) Sweep-and-reclaim:** M5 wick beyond a scored level
  by ≥0.10×ATR(M15) **and** close back inside (reclaim)
  next bar or same bar; direction = reclaim side.
  (Study success ≈0.50 — included as a measured trigger,
  graded like the others; no edge claimed.)

Any trigger also requires: regime not dead/spike (§1),
spread within existing gates, **skip window §5**, and all
hard gates (§8).

## 3. Scale-in (max 3 open, fixed 0.01 each)

- **Position 1:** on trigger (grade ≥B). Initial stop
  **1.5×ATR(M15)** from entry (measured impulse/pullback
  scale; ≈0.7×ATR(H1) today), target **3.0×ATR(M15)**
  (RR 2.0 before costs). One position per setup_id
  (H1-close/M5-bar keyed, ledger-persisted like today).
- **Position 2:** only when position 1 is ≥ **+0.5×ATR(M15)**
  in profit (unrealised, broker profit) **and** structure
  intact (no opposite M5 close through the entry level;
  H1 trend unchanged) **and** grade still ≥B on a *fresh*
  M5 close. **Never add to a loser** — position 1 under
  water ⇒ no add, no exceptions.
- **Position 3:** only when the *basket* is ≥ **+1.0×ATR
  (avg entry)** and volatility not collapsing
  (`atr_pct` not falling through 20; last M15 range ≥
  0.65×ATR).
- **Risk invariant (hard):** on every add, earlier stops
  move to **breakeven or better** (entry ± buffer 0.10×
  ATR(M15) past entry, profit side) *before* the add is
  sent, via broker SLTP with read-back verify. Total
  basket risk at stop-out after any add ≤ risk before the
  add. If a stop move cannot be verified, **the add is
  refused** (existing positions unchanged).
- Never average down, never increase lot size, never add
  after a losing close on the same setup (setup is dead
  once position 1 closes).

## 4. Exits (broker-side stop on every position, always)

- **Scale-out:** first position reaching **+1R** (R =
  initial stop distance of that position) closes **one**
  position (the earliest entry). Remaining positions'
  stops → breakeven-or-better (as §3).
- **Chandelier trail:** remaining positions trail at
  **2.0×ATR(M15)** from the highest/lowest favourable
  excursion since entry (profit-direction only, SLTP,
  read-back verified; never widen, never remove).
- **Momentum-fade exit:** two consecutive M5 closes
  against the position direction **with** range <
  0.65×ATR(M15) (p25) after +0.5R → close remaining.
  (Quiet failure, not a stop-out.)
- **Time stop:** close remaining at **6h** from first
  entry (4h if grade was C-at-entry — but C never opens,
  so 6h uniform; recorded for completeness of the spec).
- **Basket exit:** close all when basket net ≥ **50% of
  peak basket net** giveback rule *replaces nothing* —
  concretely: if basket net has peaked ≥ +$8/0.01-lot
  unit and falls to ≤70% of peak, close all (30% giveback,
  same shape as hourly single rule, basket-level), plus
  hard close all at basket net ≥ **$24** (≈3× the hourly
  single hard close, scaled to 3×0.01 lots).
- Initial broker TP remains as backstop (3.0×ATR) even
  when trailed; SLTP never removes TP without replacing
  the stop logic above (backend invariant).

## 5. Cooldowns & hour-boundary skip (measured, not assumed)

- **Win:** 1 M15 bar cooldown (no new entry for 15 min),
  fresh trigger required after.
- **Loss (any v2 close at net <0):** 3 M15 bars (45 min).
- **3 consecutive v2 losses:** pause v2 entries until the
  next H1 close (max ~1h), then fresh trigger required.
- **Daily profit lock:** at ≥ **+$30** realised v2 net
  (UTC day) → no new v2 entries that day (300× the hourly
  lane's typical trade; ≈1R×10 trades — deliberately high
  so it binds only on exceptional days; amendable only by
  new preregistration).
- **Daily loss cap (v2 lane):** −**$25** realised v2 net
  (UTC day) → lane paused that day. (Route-level 4%
  ledger cap still applies on top, unchanged.)
- **Skip window after hour boundary:** measured M1
  range/ATR is elevated in minutes 0–2 (1.36 → 1.16 →
  1.11) and settles by minute ~4 (0.93). **Preregistered:
  no v2 *initial* entries in minute 0 after the hour**
  (M5 closes at :00 excluded); minutes 1–4 allowed.
  Scale-ins/exits unaffected. *This is the measured
  choice — not “skip the first 5 minutes” by assumption.*

## 6. Edge meter (rolling, auto-throttle)

- Rolling last **20 closed v2 trades**: win rate, avg R,
  PF, net after costs vs **expected** = break-even win
  rate implied by trailing avg win/loss (as checkpoint).
- **Throttle states:** `normal` (PF ≥1.0 or <20 trades);
  `reduced` (PF <1.0 at ≥20 trades → grade-A only);
  `paused` (PF <0.7 at ≥20 trades or avgR <0 at ≥30 →
  no new entries until PF recovers on shadow signals —
  shadow keeps measuring so recovery is observable).
- State is shown on the dashboard + in every v2 decision
  log row; transitions alert once per episode.

## 7. Shadow A/B (identical prices, honest comparison)

- Hourly lane unchanged, tag `practice`. v2 tag
  `practice_v2`. Both evaluate on the same live quotes/
  bars; v2 shadow mode records every would-be decision
  (trigger, grade, hypothetical entry/stop/target/exits
  marked on M1 path) **before** any live v2 enable.
- **Checkpoint at 30 closed v2 trades** (live) vs hourly
  lane checkpoint population: avg win $, avg loss $, win
  rate, stop-out share, net after costs, PF, avg R —
  quoted side-by-side only; neither summed into evidence.
- Verdict language preregistered: v2 is “helping/hurting”
  vs hourly only on the simulation + live checkpoint;
  n<30 ⇒ PRELIMINARY, no claim.

## 8. Hard gates (unchanged, never weakened)

Demo proof at send (backend), mandatory broker SL+TP,
route ledger daily-loss/halt/kill, DD guard, MAX_STOP_RISK,
spread ceiling (metals 6.0 pips) + SPREAD_UNKNOWN refusal,
one-fill-per-setup, fixed-lot route cap, first-order hold
for the first v2 fill (separate confirmation), weekend
flatten applies to v2 positions too (Friday ≥20:00 UTC),
keep-awake/coverage/missed-decision machinery applies
to v2 bars exactly as to the hourly lane.

## 9. Build invariants (Step 2, if confirmed)

Tests must prove: never add to a loser; total basket risk
never increases on an add (stop moves verified *before*
add send); stops never widen/remove (backend + manager);
grade-C never opens; dead/spike stand-asides; cooldowns;
edge-meter throttle transitions; v2 tag never equals the
frozen C3 tag or `practice`; shadow rows never send.
Deploy only flat, between H1 decisions, batched.

## Owner-confirmed amendments (2026-12-15, Step 2)

1. **Both stop variants shadow-tested** on identical
   signals: (a) 1.5×/3.0× ATR(M15), (b) 1.5×/3.0× ATR(H1).
   Live variant after shadow = better by **preregistered
   comparison: avg R first, then stop-out share (lower
   better), then net after costs** — stated in advance.
2. **Daily-break rule:** no new v2 entries in the last
   **30 min before** the daily break or first **15 min
   after reopen**, using MT5 session reality — measured
   from history: gaps start 20:xx–21:xx UTC, reopen 22:xx
   (869 overnight gaps; median |gap| 0.69 price units,
   p95 6.63, p99 20.65). Implemented from tick/bar
   staleness + schedule table derived below, not
   hard-coded hours alone. **Break carry proposal
   (do not apply without separate confirmation): KEEP
   positions through the weekday break** — median gap is
   tiny vs stops (≈0.7 vs typical 25+ unit stops), p99
   tail (20.7) is inside a 1.5×H1-ATR stop (≈30) but
   would exceed a 1.5×M15 stop (≈14) — so: keep only if
   stop distance > p99 realised gap; otherwise flatten.
   Revisit with live v2 data. Weekend flatten (Fri
   20:00Z) remains separate and unchanged.
3. Daily bounds **+$30 / −$25** on a **$2,000 virtual
   basis** (= +1.50% / −1.25%), shown as % too.
4. **Shadow-first ≤2 trading days or 30 shadow signals**
   (whichever first). Auto-enable live only if all
   invariants held and zero errors; otherwise stay
   shadow and report. Hourly lane unchanged throughout.
5. Dashboard MARKET CLOSED / REOPENS IN mm:ss banner
   segment from the same session machinery.

## Break-carry measurement (2026-12-15, proposal only)

History (M15, 2022–2026): 869 overnight gaps; median
|gap| **0.69** price units, p75 1.76, p90 4.02, p95
**6.63**, p99 **20.65**. Typical stops: 1.5×ATR(M15)
≈14 units (today’s regime), 1.5×ATR(H1) ≈30 units.
Proposal: **keep weekday-break positions only when stop
distance exceeds the p99 gap (≈21 units)** — i.e. the
H1 variant survives the break by measurement, the M15
variant often would not. Not applied: Friday weekend
flatten remains the only forced flatten. Revisit at the
30-trade checkpoint with live gap data.

## Dated amendment 2026-12-16 — evaluation criteria (BEFORE results)

Recorded before examining any practice_v2 shadow results
(none logged yet at amendment time). Owner-approved.

1. **Primary comparison (paired, identical signals):**
   v2 variant (a) 1.5×/3.0×ATR(M15) vs (b) 1.5×/3.0×
   ATR(H1) on the *same* shadow signals. Primary metric:
   mean paired ΔR (a−b). Secondary: stop-out share,
   net after actual costs (spread inside fills +
   per-deal commission + swap + signed slippage).
2. **Family for correction:** {variant comparison} ×
   {3 triggers} × {grades B, A} as tested — Holm–Bonferroni
   across the declared family at α=0.05. No criterion
   added after seeing results without a new amendment.
3. **Uncertainty:** day-cluster block bootstrap (blocks =
   UTC days, 5,000 resamples, seed 20261216) for ΔR CIs.
4. **Power:** σ(ΔR) measured from paired shadow
   differences (never assumed). Promotion threshold
   **ΔR = 0.10R (≈$2.60 at a $26 stop)**; also report
   n/weeks for 0.05R. Weeks use *measured* signal rates
   (eligible signals/day and closed trades/day, both
   lanes separately). Formula: n = ((z.975+z.80)·σ/δ)²,
   two-sided α=0.05, power 0.80.
5. **Cost accounting:** broker net embeds spread;
   gross = net + spread_est + |commission| + |swap|
   (components shown separately, never zero-filled when
   missing — flagged). XAUUSDz measured commission:
   −$0.11 per 0.01 lot on entry deals (2026-12-14/15
   deal history), swap $0.00 — config corrected to
   $11.00/lot; past checkpoint nets excluded it and are
   recomputed.
6. **Selection transparency:** every eligible v2 signal
   logged with `live_blocked`/`blocking_cap`; results
   reported (a) all-eligible and (b) live-would-take-only.
7. **Identity:** stable signal/setup IDs; config snapshot
   (version, params, caps) stored with each signal/trade;
   duplicate-record detection on (signal_id, ticket).

## Dated amendment 2026-12-16 (2) — auto-enable gate

Recorded BEFORE examining any shadow results (0 signals
logged at amendment time). v2 may flip ACTIVE only if
ALL hold: (a) ≥20 UNIQUE eligible signal IDs logged
(both stop variants share one signal, counted once);
(b) ≥20 of those have RESOLVED shadow outcomes;
(c) all invariants held (never-add-to-loser, risk
never-increases, never-widen — tested + live audit);
(d) zero errors. Zero signals can never satisfy
"invariants held". Otherwise shadow continues and the
daily report states distance to each condition. The
hourly lane keeps trading unchanged meanwhile. Detector
replay over Dec–2026 M5 data is EXPLORATORY ONLY: its
period is marked used/excluded from promotion evidence,
and no threshold may change from it without a new
dated amendment + fresh out-of-sample period.

## Dated amendment 2026-12-16 (3) — net-R safety floor

Recorded BEFORE examining live shadow results (0 logged
at amendment time). In addition to amendment (2)
(>=20 unique eligible + >=20 resolved + invariants +
zero errors), v2 may flip ACTIVE only if the shadow
**net average R after costs** (spread, commission
$11/lot measured, swap) of the *selected* stop variant
is **>= 0**, with the day-cluster bootstrap CI reported
alongside. The exploratory 60-day replay (marked used,
excluded from promotion) motivated this floor: both
variants averaged negative there. If the floor fails,
shadow continues and the daily report states why
(unique X/20, resolved Y/20, floor status). No detector
or risk change follows from the replay without a new
version + amendment + fresh out-of-sample period.

## Dated amendment 2026-12-16 (4) — evidence diversity requirement

Recorded at **2026-12-16T11:19:39Z**, BEFORE any v2 shadow
signal had resolved and before any v2 outcome was examined.
Proof record at amendment time: resolved = **0** (reliability
practice_v2_shadow.resolved; evidence start 2026-12-16T09:04:39Z,
the detector-fix deployment). LIVE_ENABLED=False confirmed at
amendment time and stays False until the owner explicitly
changes it.

In addition to amendments (2) and (3) (>=20 unique eligible
signals, >=20 resolved, invariants held, zero errors, shadow
net avg R after costs >= 0 with day-cluster CI), v2 may flip
to ACTIVE only if the resolved signals also satisfy ALL of:
(a) span at least **10 distinct trading days**;
(b) span at least **3 distinct sessions** (Asia / London / NY,
by signal bar time: Asia 00:00-06:59Z, London 07:00-12:59Z,
NY 13:00-18:59Z; evening-bar signals count toward days but
toward none of the three named sessions);
(c) **no single day contributes more than 25%** of resolved
signals.
Rationale: 20 signals from one or two days would be one market
episode counted twenty times; the floor in amendment (3)
must be earned across days and sessions, not within one.

## Dated amendment 2026-12-16 (5) — resolver alignment + evidence durability

Recorded **2026-12-17T08:14:32Z** (owner instruction, before
implementation and before any retro-resolution). Proof at
amendment time: resolved v2 shadow outcomes = **0** (live
reliability practice_v2_shadow.resolved = 0; no outcome had
ever resolved — the pre-fix resolver starved, and no eligible
signal entered pending after the fix deploy). LIVE_ENABLED
stays False.

Resolver rules (mechanical, identical for every signal):
(a) **Both stop variants resolved on every signal**: (a)
1.5x/3.0x ATR(M15) and (b) 1.5x/3.0x ATR(H1). The flip-gate
floor (amendment (3)) uses the selected variant (a) M15, as
wired; variant (b) is recorded for the preregistered
comparison (amendment 2026-12-16 evaluation criteria).
(b) **Costs deducted exactly as offline**: spread $0.20 +
commission $0.11 per 0.01 lot + swap ($0.00 measured) from
every outcome's net.
(c) **Conservative fills**: if a bar opens beyond the stop or
target, fill at the open; same-bar double touch = stop first.
(d) **Time expiry (preregistered choice)**: if neither stop
nor target is touched within 24 hours of the signal bar, the
outcome resolves as **"expired" at the last close at or
before signal+24h**, reported separately everywhere.
Expired outcomes count as resolved for gate counts and
diversity (they are complete net-R outcomes) but are always
broken out separately in reporting.

Durability: pending signals persist to disk and rehydrate on
startup; the flip gate reads durable log-derived counts
(unique eligible, resolved per variant, distinct days,
distinct sessions, max single-day share), never in-memory
counters alone.

Retro-resolution (stated BEFORE running it): the 13 unique
eligible signals logged live after the evidence start
(2026-12-16T09:04:39Z) will be retro-resolved mechanically
with this updated resolver over stored M5 bars, marked
"retro-resolved" in the durable log. **They COUNT toward
the flip gate** (unique, resolved, diversity), because they
were generated live after the evidence start and the rules
are mechanical — no discretion in their outcomes. Signals
appearing only in the exploratory replay never count.

Daily canary: once per UTC day a synthetic, clearly labelled
test signal (never counted as evidence) is injected through
detect -> log -> resolve; failure to produce an outcome
raises banner + alert. Canary status appears in the daily
report.

## Hypothesis registry (untested — no changes from these)

- **H-2026-12-16-SELL:** "SELL outperformed BUY in the
  replay window (gold downtrend regime)." Source: replay
  BUY avgR −0.372 CI[−0.659,−0.005] vs SELL +0.235
  CI[−0.183,0.689] (H1 variant, exploratory, used period).
  Status: UNTESTED hypothesis. Any test needs a new
  preregistered version, a dated amendment *before*
  testing, and a fresh out-of-sample period. No v2 change
  follows from it.

## Open decisions for owner confirmation

1. Initial stop/target **1.5×/3.0×ATR(M15)** (RR 2.0) —
   confirm, or prefer H1-ATR units (≈3.0×/6.0× M15 today)?
2. Minute-0 skip only (measured) vs none?
3. Daily lock/loss **+$30 / −$25** bounds?
4. Shadow-first period (recommended: shadow-only until
   30 shadow signals, then live) vs live immediately?
