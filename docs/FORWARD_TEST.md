# Forward Test Protocol — Item 4 (preregistered 2026-12-13)

> **STOPPED 2026-12-14 by owner decision at 0 trades.**
> `config.DONCHIAN_C3_ENABLED=False` disables donchian_c3 as
> the live entry source (code/tag retained). Practice Mode
> (`practice-1-gold-h1bias`, tag "practice") replaced it
> live. If C3 is ever re-enabled it starts a FRESH clock
> under a new tag/amendment per Change control below - this
> stopped test (0 trades) never resumes. See TRIAL_LOG
> 2026-12-14 entry and CHANGELOG practice-1-gold-h1bias.

Frozen candidate (owner choice 2026-12-13): **gold+BTC C3
portfolio**, strategy version tag `c3_donchian_goldbtc_fwd1`.
This protocol was written and committed before the frozen
config was enabled and before the test clock starts. The
clock starts on the first session after the owner arms the
MT5 demo route with the frozen config; until then the test
is prepared but not running, and no result is claimed.

## Frozen strategy (verbatim Track A C3, no retuning)

- Symbols: XAUUSD and BTCUSD only (route universe).
- Signal: on the last **closed D1** bar, close > highest
  high of the prior 55 D1 bars (signal bar excluded) **and**
  close > 200-bar SMA of closes. Long only.
- Entry reference: signal-bar close. Live entries occur at
  the first gate-passing scan while that signal bar is the
  newest closed D1 bar (existing session/spread/news/
  cooldown gates unchanged — a stated deviation from the
  backtest's next-open fill, measured by the slippage
  tracker). Signal expires at the next D1 close.
- Stop 1.5 x ATR14 (D1, at signal bar), target 3.0 x ATR14,
  both broker-side on every order, never widened/removed.
- Sizing: route fixed 0.01 lot (existing caps unchanged:
  40 concurrent / 40 per day / 4% daily loss). Evidence is
  measured in **R multiples**; the shadow portfolio curve
  compounds live Rs at 1% risk on a virtual $10,000 base
  (the Item-1 P1 construction). Actual demo-account % is
  reported separately and never mixed with shadow %.
- Mode: both symbols `trend` (Item 2) — the profit-exit
  rule never touches these positions.
- Venue: MT5 demo route only. Paper autopilot stays OFF
  during the test so venues never mix.

## Duration and sample honesty

Minimum 6 calendar months from clock start, **and** at
least 20 pooled closed forward trades; the test continues
to 24 months if neither FAIL nor MATCHES (below) has
triggered. Expected pace from history is ~7 trades/year
per symbol, so 6 months will very likely read
INCONCLUSIVE on trade count alone. That is stated now, not
discovered later: no edge claim may be made from <20 trades.

## Pass / fail lines (fixed in advance)

Backtest reference (gold+BTC C3, 228 trades): base PF
1.591 (95% CI 1.238–2.012), avgR 0.341; middle-stress PF
1.502 (CI 1.155–1.916), avgR 0.301, win rate 0.461.
Shadow-DD Monte Carlo band at 1% risk (5,000 iid resamples,
seed 20261213, middle-stress Rs): p50 11.03%, p80 14.33%,
**p95 18.92%**.

- **MATCHES THE BACKTEST** (all required): ≥20 pooled
  closed trades; net PF ≥ 1.30; avgR > 0; each symbol's PF
  > 1.0 where it has ≥8 trades (BTC leg marked inconclusive
  below that); shadow DD ≤ 18.92%; average adverse
  slippage ≤ average modelled spread over the test; zero
  protocol breaches (below).
- **FAILS** (any one): ≥20 trades with net PF < 1.0 or
  avgR ≤ 0; shadow DD > 18.92%; live PF < 0.70 at ≥30
  trades; avg adverse slippage > 2x modelled spread over
  ≥10 fills; any order reaching the broker without a
  stop; non-demo account proof failure; RED sync unresolved
  > 24h; scanner stall > 24h without heartbeat alert.
- **INCONCLUSIVE**: everything else, including PF
  1.0–1.3 at ≥20 trades ("not matching, not failed" — owner
  decides extend/stop; no promotion either way).

## Weekly review

`python tools/forward_test_review.py` writes
`reports/forward_test_weekly_<ISO-week>.md`: live vs
backtest (per symbol + pooled, shadow curve), slippage vs
modelled assumption, shadow DD vs the MC band, reluctance
meter (week), journal A/B/C filled counts, guard tier,
anomalies (top refusal reasons, sync/guard transitions,
credential dormancy). Journal and slippage tracker run
throughout, as built in Items 1/3.

## Change control

No logic or config changes during the test without ALL of:
new `STRATEGY_VERSION_TAG`, `LIVE_LOGIC_VERSION` bump,
`docs/CHANGELOG.md` entry, and a TRIAL_LOG amendment. Any
such change voids accumulated evidence unless the owner
explicitly grandfathers it in TRIAL_LOG. Safety-only fixes
that cannot affect entries/exits may be exempted the same
way, in writing, in TRIAL_LOG.

## Evidence rule

Only trades tagged `c3_donchian_goldbtc_fwd1` count.
Plumbing-tag (`ema_cross_plumbing_test`) trades never
count. The candidate has **not** passed the amended gate
(BTC count clause; variant-tier every-year clause) — this
forward test is the owner's chosen evidence-gathering
step, not a promotion.
