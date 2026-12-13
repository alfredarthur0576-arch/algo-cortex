# Research Gates — when a strategy is allowed to trade

Written and committed **before** any walk-forward backtest of the
current approach (2026-12-12), so the criteria cannot be chosen
after seeing the results.

## The gate (all must pass)

A strategy variant may progress from research to paper-forward
testing only if, **net of costs** (spread + slippage + commission,
using measured demo-account costs from `data/cost_samples.csv`):

1. **Positive on BOTH symbols** (XAUUSD and BTCUSD) — an edge on one
   instrument only is not promoted as a two-instrument strategy.
2. **Multiple years** of out-of-sample evidence per symbol
   (walk-forward: optimise on one window, test on the next unseen
   window, repeat — no in-sample-only results).
3. **≥ 200 trades OR ≥ 15 years of daily data** per symbol
   out-of-sample (amended 2026-12-12: slow daily strategies cannot
   reach 200 trades on short histories; 15 years of daily bars is
   the equivalent evidence bar for them).
4. **Profit factor ≥ 1.3** per symbol out-of-sample — **and >= 1.4
   once more than 10 variants are in the trial log, >= 1.5 after 25**
   (trial-count penalty, below).
5. **Neighbouring parameters also profitable** (e.g. ±20% around the
   chosen EMA lengths and ATR multiples) — a spike at one exact
   parameter set is treated as overfitting, not edge.
6. **Still positive at the middle stress level, in price terms
   per unit** (corrected 2026-12-12 — the earlier "+10/+25/+50 USD
   per round trip" wording was ambiguous and, read at the 0.01
   traded lot, amounted to 1–3R per trade, which no min-lot
   strategy can survive; that reading is superseded):
   - Gold: **+0.25 / +0.50 / +1.00 USD per oz** round trip.
     Pass line: positive net at **+0.50**.
   - BTC: **+10 / +25 / +50 USD per BTC** round trip.
     Pass line: positive net at **+25**.
   Stress is *on top of* measured commission and, for BTC, the
   conservative 5.0 spread floor (until weekday cost samples
   replace it), converted to the actual lot size when applied:
   `stress_usd = stress_per_unit × contract_size × lots`.
   Multiplicative stress on a zero measured spread is meaningless
   for BTCUSDz (trial feed publishes bid == ask), which is why the
   stress is denominated in price per unit, not as a multiplier.

## Market-phase split (amended 2026-12-12)

Results must be split by market phase and must hold **both pooled
and per symbol** — a variant that only wins in one phase or on one
symbol has not passed.

Phase labels, fixed before testing at the entry bar on the signal
timeframe: **bull** = close more than 5% above its 200-bar moving
average; **bear** = close more than 5% below; **range** = otherwise.
The same definition applies to every candidate so phase results
are comparable across the trial log.

## Trial-count penalty (amended 2026-12-12)

Every logged variant is a draw from the lottery. The more variants
we have tried, the more likely a flattering result is luck, so the
bar rises with the count in `docs/TRIAL_LOG.md`:

- Variants 1–10: PF ≥ 1.3 (clause 4 as originally written).
- Variants 11–25: PF ≥ 1.4.
- Variant 26+: PF ≥ 1.5 **and** positive net in every yearly fold.

The count includes failures and neighbours, not just headline runs.

Results are expressed in **percent** (return %, drawdown %, average
R), never raw account dollars — the demo balance is not
representative of a real account.

## Reporting per run

Per symbol and combined: net return %, max drawdown %, profit
factor, win rate, average R, trade count, longest losing streak,
equity curve (saved CSV). Every run is compared against:

- **Buy-and-hold** over the same window, and
- a **50/200 moving-average cross** baseline with the same costs.

Baselines (amended 2026-12-12): buy-and-hold is reported on an
**unlevered 1× basis** (price return of the instrument itself,
net of the same cost model) *alongside* the fixed-lot
risk-sized figure, so a bull market cannot be mistaken for
strategy skill or vice versa. All strategies are reported in
**R-multiples** as the primary unit — average R, win rate, gross
profit factor (before costs) and net profit factor (after
costs) — with % return on the fixed 10,000 base as a secondary
figure only.

## Ablation rule (Phases 2–3)

Every gate (spread, volatility regime, session, event blackout,
profile rules) must pass an **ablation test**: walk-forward results
with the gate vs without it, out-of-sample, at 1× costs. A gate
that does not improve results (net return / drawdown / profit
factor) is removed, however principled it looks. Gates are not
kept on theory.

## Trial log

Every strategy/parameter variant tested is recorded in
`docs/TRIAL_LOG.md` — including failures — with data source,
window, costs, and headline metrics. A variant not in the log was
not tested; a variant in the log cannot be silently re-tuned
without a new entry.

## Cost model

- Demo lubrication first (see `data/cost_samples.csv`): fill price
  vs quote at send, deal commission and swap from
  `history_deals_get`, per symbol.
- Until measured values exist for a symbol/hour, backtests run at
  **1×, 2× and 4×** the modelled cost and the 2× line decides.
- BTCUSDz spread is currently untrustworthy (bid == ask on the
  trial server); the assumed floor in `config.py`
  (`BTCUSD_ASSUMED_SPREAD_FLOOR`) is replaced by measured values
  from cost sampling before any BTC result is quoted as final.

## Tiered drawdown response — PREREGISTERED 2026-12-13 (before enabling)

Owner-specified reliability rule (the ONLY new blocking logic in
the reliability layer; everything else observes). Preregistered
here and committed before the guard is enabled in code.

**Drawdown definition.** Realised drawdown on the account:
`(peak realised balance - current realised balance) / peak`
as a **percentage** (never nominal dollars). Current realised
balance = MT5 account balance (it moves only when trades close,
so it is exactly the realised curve, manual trades included —
one account, one book). Peak = highest realised balance the
guard has observed since it was initialised; the guard persists
its peak in `storage/drawdown_guard.json` so restarts cannot
reset the measurement.

**Threshold derivation (Monte Carlo, fixed before use).**
Bootstrap (iid resampling with replacement, seed 20261213,
10,000 paths) of the pooled per-trade net returns (% of the
10,000 base) from the ema_cross walk-forward equity curves
(`reports/ema_walkforward_XAUUSD.csv` 876 trades +
`reports/ema_walkforward_BTCUSD.csv` 2,941 trades = 3,817
trades, base costs), path length = 3,817 trades, statistic =
maximum peak-to-trough drawdown % per path. Resulting
percentiles, frozen as the operative thresholds:

- **YELLOW at the 50th percentile: DD >= 14.40%** — alert only.
- **ORANGE at the 80th percentile: DD >= 17.92%** — new position
  sizes halved + alert. "Halved" at the 0.01 broker minimum lot
  means alternate entries are withheld (deterministic 1-in-2),
  because 0.005 lots cannot be sent; the rule is recorded with
  its reason, never silently.
- **RED beyond the 95th percentile: DD > 21.34%** — pause NEW
  entries only. Also RED if live results are clearly below the
  backtest range: >= 30 closed live trades under the current
  strategy version AND live profit factor < 0.70 (the ema_cross
  backtest PFs were 0.838-0.894 base; 0.70 sits below that range
  with margin). Exits, broker stops/targets and the exit
  manager keep working on open positions at every tier; the
  guard is consulted only before sending a new entry and has
  no close/modify capability at all.

**Resume.** RED requires an explicit owner resume: dashboard
button or Telegram `/resume`. Auto-resume is OFF by default
(`DD_GUARD_AUTO_RESUME = False`) and stays off unless the owner
changes it in config. Resume returns the guard to evaluating
tiers normally; it does not reset the peak. The RED pause is
edge-triggered: it engages on an upward crossing of the p95
line and, once the owner resumes, does not re-engage until
drawdown has fallen back below the p95 line and crosses it
again (so a resume is a real override, not an instant re-pause,
while a fresh deterioration still pauses).

**Scale honesty.** The MC percentages come from the 10k-base /
0.01-lot backtests. On the current demo account (balance
~$676k, 0.01 lots) a 14-21% realised drawdown is not reachable
in practice; the thresholds are correct as percentages and
become operative wherever lot size is meaningful relative to
the account. This is recorded, not hidden.

## Amendment 2026-12-13 — penalty by strategy FAMILY + bootstrap CI

Owner instruction (Master Brief Item 1), written and committed
before the portfolio runs. This supersedes only the counting
basis in "Trial-count penalty" above; the tier thresholds
themselves are unchanged.

- **The trial penalty counts independent strategy FAMILIES,
  not neighbours.** A family is an independent signal
  mechanism. Families to date: (1) ema_cross, (2) Donchian
  breakout (C1/C2/C3/C4 signals incl. C7 pyramiding and C8
  re-entry variants), (3) pullback (C5), (4) structure/
  fractal (C6), (5) basket profit-exit overlay (C9),
  (6) the frozen pre-Track-A checklist (historical),
  (7) band-fade mean reversion (Item 5 candidate,
  preregistered 2026-12-13 before testing).
  Current family count: **7 → PF tier ≥ 1.3**. Neighbouring
  parameters within a family do not increment the count but
  must still satisfy the neighbour clause (clause 5).
- **Both counting rules are always reported.** The variant
  count (~121 logged variants incl. neighbours) implies the
  Variant-26+ tier (PF ≥ 1.5 and positive in every yearly
  fold). Family counting lowers the operative bar; reporting
  both keeps that loosening transparent and auditable.
- **Block-bootstrap confidence interval.** Every candidate
  verdict from now on carries a 95% CI for net PF and avgR
  from a circular block bootstrap over the trade R sequence:
  **5,000 resamples, block length 20 trades, seed 20261213**,
  computed **after the middle stress level**.
- **New pass clause:** the **lower bound of the 95% CI for
  net PF must be > 1.0 after the middle stress**, in addition
  to all existing clauses.
- Portfolio constructions (equal-risk / volatility-targeted
  sizings of frozen C2/C3 trades) are not new families; they
  inherit the Donchian family count and are judged at
  portfolio level: pooled net PF vs the family tier, plus
  the CI lower-bound clause at middle stress.

## Amendment 2026-12-13 (2) — stress calibration fix (non-gold/BTC)

Owner instruction (corrective round, last portfolio test),
preregistered before re-running. The Item-1 middle-stress
numbers for non-gold/BTC markets are **superseded** by this
calibration (gold/BTC values unchanged, see clause 6):

Why the old values were wrong: XAG/XPT inherited gold's
+0.25/+0.50/+1.00 per-oz levels — at silver's contract of
5,000 that is >1.6R of cost per trade, mechanically fatal.
FX/indices used % of median close, unanchored to any
traded cost: at the old middle level EURUSD stress was
11.6x its realistic round trip while SPX500 stress was
0.69x — simultaneously punitive and lax, by market.

**Definition.** For every market except XAUUSD/BTCUSD,
stress_price (per unit, added on top of the harness base
spread/commission) = multiple x RT, where RT = typical
round-trip cost per unit = typical Exness spread (price
units) + commission converted to price units. Commission
is $0/lot for all non-BTC markets on this account
(measured $0 on XAUUSD; documented assumption otherwise).
Multiples: **low 1.5x, middle 3x, high 6x**. Datasets carry
~zero modelled spread, so total modelled cost at each
level ≈ the multiple x RT (any nonzero bar spreads add
on top, conservative).

| Market | RT (spread price/unit) | Source | Low 1.5x | Mid 3x | High 6x | Old mid (superseded) |
|---|---|---|---|---|---|---|
| XAGUSD | 0.02 | documented typical Exness ~0.018 | 0.03 | 0.06 | 0.12 | 0.50 |
| XPTUSD | 0.80 | documented typical (assumed) | 1.20 | 2.40 | 4.80 | 0.50 |
| ETHUSD | 1.00 | documented typical (100 pts) | 1.50 | 3.00 | 6.00 | 25.0 |
| EURUSD | 0.000095 | measured: broker M15 nonzero-bar median spread 9.5 pts | 0.0001425 | 0.000285 | 0.00057 | 0.0011046 |
| GBPUSD | 0.00018 | measured: broker M15 nonzero median 18 pts | 0.00027 | 0.00054 | 0.00108 | 0.00130934 |
| USDJPY | 0.012 | measured: broker M15 nonzero median 12 pts | 0.018 | 0.036 | 0.072 | 0.145714 |
| SPX500 | 1.29 | documented typical US500z (129 pts) | 1.935 | 3.87 | 7.74 | 0.892 |
| NDX100 | 0.68 | measured: USTEC M15 nonzero median 68 pts | 1.02 | 2.04 | 4.08 | 1.55203 |
| DJI30 | 2.00 | documented typical US30z (assumed) | 3.00 | 6.00 | 12.00 | 11.62806 |

Gold (+0.25/+0.50/+1.00 per oz) and BTC (+10/+25/+50 per
coin, BTC spread floor + measured $9/lot commission) are
unchanged. The CI lower-bound > 1.0 clause and all other
gate clauses apply at the corrected middle level. This is
the LAST portfolio test: if the corrected middle-stress
verdict still fails, trend-portfolio research stops and
is reported as closed.

## Forward test (Master Brief Item 4) — preregistered 2026-12-13

Owner froze **gold+BTC C3** (`c3_donchian_goldbtc_fwd1`)
for a demo forward test after Item 1/portfolios closed.
The full protocol is `docs/FORWARD_TEST.md` (committed
before enabling): frozen Donchian-55 long-only + 200DMA
D1 rules, trend mode, fixed 0.01 lot with shadow 1%-risk
accounting, ≥6 months and ≥20 pooled trades, weekly
reviews. Pass/fail lines fixed in advance — **MATCHES**:
≥20 trades, PF ≥ 1.3, avgR > 0, per-symbol PF > 1.0 where
≥8 trades, shadow DD ≤ 18.92% (MC p95 band), slippage
≤ modelled; **FAILS**: PF < 1.0 or avgR ≤ 0 at ≥20 trades,
shadow DD > band, PF < 0.70 at ≥30 trades, slippage > 2x
modelled over ≥10 fills, or any protocol breach;
everything else INCONCLUSIVE (no edge claim). The
candidate has not passed the gate above (BTC count and
every-year clauses) — the forward test gathers evidence
under owner instruction; it is not a promotion. No logic
changes during the test without version bump + changelog
+ TRIAL_LOG amendment (voids evidence unless explicitly
grandfathered).
