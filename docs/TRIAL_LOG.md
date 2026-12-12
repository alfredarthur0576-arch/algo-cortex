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
- No variants run yet. First entries will be the ema_cross
  walk-forward (broker history for XAUUSD validation, Binance long
  history for BTCUSD research) with buy-and-hold and 50/200 MA
  baselines, at 1×/2×/4× measured costs.
