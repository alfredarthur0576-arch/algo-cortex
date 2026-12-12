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
3. **≥ 200 trades per symbol** out-of-sample.
4. **Profit factor ≥ 1.3** per symbol out-of-sample.
5. **Neighbouring parameters also profitable** (e.g. ±20% around the
   chosen EMA lengths and ATR multiples) — a spike at one exact
   parameter set is treated as overfitting, not edge.
6. **Still positive at 2× costs.** Results are also reported at 1×
   and 4× costs; 2× is the pass line.

Results are expressed in **percent** (return %, drawdown %, average
R), never raw account dollars — the demo balance is not
representative of a real account.

## Reporting per run

Per symbol and combined: net return %, max drawdown %, profit
factor, win rate, average R, trade count, longest losing streak,
equity curve (saved CSV). Every run is compared against:

- **Buy-and-hold** over the same window, and
- a **50/200 moving-average cross** baseline with the same costs.

If MiG does not beat the baselines after costs, the report says so
plainly. No edge is not a failure of honesty; hiding it would be.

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
