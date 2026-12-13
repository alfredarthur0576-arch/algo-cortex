# Caps review — would the current caps ever bind? (2026-12-13)

Owner item 6 of the reliability layer: review the caps
(40 concurrent positions, 40 trades/day, 4% daily loss),
report whether any would realistically bind in normal
trading, propose changes expressed as total open risk % of
balance. **Nothing was tightened or changed.** This is a
proposal document only.

## Evidence

Computed from the ema_cross walk-forward equity curves
(`reports/ema_walkforward_{XAUUSD,BTCUSD}.csv`, pooled 3,817
trades, serial entries, 10k base) and the fully-concurrent
C9 simulation (`reports/c9_backtest.json`):

| Cap | Historical closest approach | Verdict |
|---|---|---|
| 40 trades/day | Max 7 exits on any pooled day (2,400 days); p99 = 4/day; per symbol max 4/day | Never binds; ~6× headroom over the worst day ever recorded |
| 4% daily loss | Worst pooled day −0.786%; **zero** of 2,400 days ≤ −4% | Never binds in backtest. Binds only under divergence, gaps or malfunction — which is its job |
| 40 concurrent positions | Serial walk-forward holds ≤1 by construction. Fully-concurrent C9 sim: episodes with ≥3 simultaneous positions totalled 1–3 (XAU) and 25–56 (BTC, depending on exit arm) across the entire multi-year history | Never binds; simultaneity ≥3 is itself rare because ema_cross holding periods rarely overlap |

The caps are therefore malfunction backstops, not trading
constraints — exactly what position-count caps should be.
They bind only if something is already wrong (loop,
duplicate-send failure, runaway re-entry), at which point
binding is the desired behaviour.

## Scale honesty

At the current demo scale (balance ~$676k, fixed 0.01 lots)
a single stop risks ~$2–35 — 0.0003–0.005% of balance — so
even the 4% daily-loss cap is unreachable by the bot's own
trades. All three caps are percentages/counts whose meaning
scales with lot size relative to balance; the backtest
figures above are on the 10k-base framing used throughout
the trial log. The proposals below are expressed in
risk-% terms precisely so they stay meaningful at any scale.

## Proposal (owner approval required; NOT implemented)

Replace the *meaning* of the position cap with a total
open-risk budget, keeping the counts as malfunction
backstops:

1. **Total open risk ≤ 2.0% of balance** (stop-distance risk
   summed over ALL positions on the account — bot, manual,
   sampler; one book, matching the exit manager). Rationale:
   the worst historical serial day lost 0.79%; 2% allows
   roughly 3 stacked worst-case stops before binding, and
   binds exactly when stacking/divergence makes the book
   fragile. ~6–20× a single backtest-sized stop risk.
2. **Per-symbol open risk ≤ 1.25% of balance** (a single
   symbol gapping cannot consume the whole budget).
3. **Positions without a broker stop** count at full
   notional toward a separate **unprotected sublimit of
   0.5% of balance** — unbounded-risk positions are visible
   in the exposure monitor today; this proposal gives that
   visibility a budget. (The 7 manual phone positions at
   deploy time had no SL; under this proposal they would
   consume the sublimit visibly instead of being invisible
   to risk caps.)
4. Keep: 40/day and 40 concurrent as pure malfunction
   backstops (unchanged numbers, unchanged role).
5. Keep the 4% daily-loss cap unchanged: at 2× the proposed
   total-risk budget it forms a coherent ladder (position
   risk → daily stop), and it is the last line under
   gap/divergence conditions the backtest cannot show.

If approved, implementation is a small addition to the
preflight/`may_open` checks using the exposure monitor's
arithmetic (`core/monitors.exposure_report`), preregistered
the same way as the drawdown tiers. Until then: no change.
