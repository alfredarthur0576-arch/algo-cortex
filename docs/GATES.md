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
