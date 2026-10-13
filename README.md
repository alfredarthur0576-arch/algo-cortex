# ALgO-CORTEX

A candlestick analysis and trading bot that runs against real market
data with no account, no API key, and no broker login.

Broker-agnostic by design. Four data providers implement one
interface, and the bot asks what is available rather than assuming.

**The bot never opens itself.** It boots disarmed with dry run on,
and `TRADING_ENABLED` is `False` in `config.py`. Arming is a
deliberate action from the Bot Control screen, and only after the
safety gates pass.

---

## Quick start

```
pip install -r requirements.txt
python run.py
```

Open http://127.0.0.1:8000

That is the whole setup. No signup, no keys, no terminal login.

To get the dashboard after a code change:

```
cd frontend
npm install
npm run build
```

---

## What it reads

Fourteen instruments, all confirmed live against free data:

| Group | Instruments | Provider |
|---|---|---|
| Major FX | EUR/USD, USD/JPY, GBP/USD, AUD/USD, NZD/USD, USD/CAD | Yahoo |
| Metals | Gold, Silver | Yahoo |
| Index | US Tech 100 | Yahoo |
| Crypto | Bitcoin, Ethereum | Binance (real-time) |
| Stocks | Apple, Alphabet, Amazon | Yahoo |

With a broker terminal connected through MetaTrader 5, the bot
prefers that instead and uses the broker's own pip values, contract
sizes, and lot limits. It works unchanged on Exness, IC Markets,
Pepperstone, XM, RoboForex, and others, because symbols are
discovered at runtime rather than hardcoded.

**The Admin screen shows exactly what was matched**, and what was
not, with the reason. Nothing is assumed.

### Timeframes

M1, M2, M3, M4, M5, M15, M30, M45, H1, H2, H4, H6, D1, W1.

Availability differs by provider. Yahoo has no M3, M4, M45, or H6,
and the UI hides options the active source cannot serve rather than
offering a request that returns nothing.

---

## Safety

Five independent gates, all of which must be open before a position
opens:

1. **`TRADING_ENABLED`** ships as `False`.
2. **`DRY_RUN`** ships as `True`. Positions are planned, sized, and
   logged, then discarded.
3. **Account mode match.** The bot reads what is actually attached
   and compares it to `ACCOUNT_MODE`. Config saying `DEMO` while a
   live account is attached makes it refuse to arm and say why. A
   stale setting cannot talk it into trading real money.
4. **Risk governor.** Daily loss ceiling, consecutive-loss limit,
   max positions, max trades per day. State persists to disk, so a
   restart does not reset the daily counter.
5. **Mandatory stop loss.** No order without a stop and target. The
   stop is checked against the broker's minimum stop distance, and
   against being on the correct side of price.

The kill switch is bidirectional. Disarming also blocks closing,
because if you engaged it because something looked wrong you do not
want the bot liquidating positions either.

There is no UI switch to LIVE. Changing account mode means editing
`config.py` and restarting. That friction is the point.

### Recommended order

1. `DRY_RUN = True`, disarmed. Watch Signals and Analyzer. Every
   plan is logged, so you see exactly what it would have done.
2. Arm on demo. Still dry run.
3. Dry run off. Trades for real, on demo.
4. Two weeks minimum before considering anything else.

---

## Patterns

37, split into three families. Every one records its bias,
category, trend context, position, and confidence score.

**Single candle (15)** — doji, dragonfly doji, gravestone doji,
long-legged doji, spinning top, hammer, hanging man, shooting star,
inverted hammer, bullish and bearish marubozu, bullish and bearish
pin bar, taker bullish and taker bearish.

**Two candle (12)** — bullish and bearish engulfing, bullish and
bearish harami, tweezer top and bottom, piercing line, dark cloud
cover, bullish and bearish kicker, bullish and bearish belt.

**Three candle (10)** — three white soldiers, three black crows,
morning star, evening star, rising and falling three methods,
bullish and bearish stick sandwich, three-star bullish and
three-star bearish.

### Why context matters

The same long lower wick is a **HAMMER** (bullish) after a downtrend
and a **HANGING MAN** (bearish) after an uptrend. The engine reads
the surrounding trend and decides which, and declines to call it
either in a range where the shape means nothing.

Every pattern is scored on shape, then adjusted for trend alignment,
swing position, and volume. A textbook shape at a swing low on heavy
volume scores far higher than the same shape mid-range on thin
volume.

Run the tests:

```
python tests/test_patterns.py
```

---

## Fill assumptions

Fills are pessimistic on purpose.

When one candle contains both a stop and a target, the stop is
assumed to have filled first. A candle gives no information about
the order of its high and its low, and assuming the favourable order
is how a strategy that loses money live looks profitable in a test.
When price gaps past a stop, the stop fills at the open rather than
the stop level.

Spreads come from per-instrument specs and slippage is added on top.
Both are estimates, labelled as such in the UI.

---

## Markets are not interchangeable

A US stock returns roughly 126 intraday bars where EUR/USD returns
464, because equities are closed most of the day. Filters branch on
asset class, so a stock cannot be traded through an overnight gap by
a rule written for FX.

Crypto trades continuously and cannot gap. Everything else can, and
a stop-loss does not protect against a gap: it becomes a market
order at whatever price the market reopened at. The Analyzer says so
on every instrument.

---

## Backtesting

The backtester runs the live signal chain over historical candles.
There is no second copy of the entry logic to drift out of sync, so
the number describes the system you actually have.

The Backtest screen reports win rate, profit factor, expectancy, and
maximum drawdown. Profit factor and drawdown matter more than net
profit: a strategy winning 90% of trades at 0.25R is losing money,
and one winning 30% at 3R is making it.

---

## AI analyst

Google Gemini, free tier, optional. Copy `.env.example` to `.env`
and add your key from https://aistudio.google.com/apikey

**The AI does not decide trades and cannot place them.** There is no
code path from `ai/` to an order. The pattern engine decides; the AI
reviews what it found, cross-checks the indicators, flags
contradictions, and explains the market in plain language.

This split is deliberate. A candle pattern has an exact geometric
definition, and a language model is both slower and
non-deterministic. Ask it the same question about the same candle
twice and you can get two different answers, which makes backtesting
meaningless. Arithmetic is precise and repeatable; interpretation is
what the model is for.

`AI_VETO_WEIGHT` is `0.0` by default, meaning the AI advises and
never blocks.

---

## Dashboard

White canvas, burgundy chrome, black type. Candles are orange
(bullish) and burgundy (bearish); the chart sits on a warm
off-white rather than pure white because a 1px orange wick on white
is about 2.3:1 contrast, which is genuinely hard to see.

**Market Intelligence** is the flagship: every instrument condensed
onto one card with price, spread, RSI, ATR, ADX, pip value,
patterns, and levels.

**Analyzer** is the depth view: live candle chart, candle anatomy
showing what share of the range went to each wick and the body,
every pattern with its context, indicators, confluence agreements
and disagreements, the full trade plan, and the AI read.

Also: Overview, Signals, Positions, Monitor, Bot Control, Settings,
Admin.

The header strip carries session clocks and scanner state rather
than an upsell banner, which would be SaaS chrome with no meaning
in a trading tool.

---

## Layout

```
run.py                entry point
config.py             every tunable and the safety switches
server.py             threaded HTTP server and JSON API
scanner.py            the background scan loop

core/
  guard.py            the safety gate
  session.py          sessions, spread, gaps, cooldowns
  signals.py          analysis to plan to paper position

providers/            the data source layer
  base.py             the interface every provider implements
  binance.py          crypto, real-time, no key
  yahoo.py            FX, metals, indices, stocks, no key
  mt5.py              any broker via MetaTrader 5
  resolver.py         which provider serves which instrument

data/fetcher.py       candles and quotes
indicators/           RSI, MACD, ATR, ADX, Bollinger, stochastic
patterns/             anatomy, single, double, triple, engine
analysis/             pipeline, structure, levels
risk/                 sizing and the daily governor
paper/                simulated broker and the fill simulator
backtest/engine.py    historical sweeps
ai/                   Gemini analyst
storage/db.py         SQLite
dashboard -> frontend/  React dashboard
tests/                422 assertions
```

---

## Tests

```
python tests/test_patterns.py     20   pattern geometry and context
python tests/test_pipeline.py     91   indicators, structure, levels
python tests/test_risk.py         88   sizing, governor, safety gates
python tests/test_paper.py        61   fills, P/L, performance
python tests/test_providers.py    74   live network, both APIs
```

The provider tests hit the network on purpose. A provider that
silently returns empty is worse than one that raises, because empty
looks identical to a market with no history.

---

## Troubleshooting

**"Frontend is not built."** Run `cd frontend && npm install && npm run build`.

**An instrument shows NOT MATCHED.** Its provider does not carry it.
The Admin screen gives the reason. Adding a keyword to that
instrument in `config.py` is usually enough.

**The AI panel says "No API key."** Expected. Copy `.env.example` to
`.env` and add your key. The bot works without it.

**"AI rate limit reached."** The Gemini free tier limits requests per
minute. Raise `AI_MIN_SECONDS_BETWEEN_CALLS` in `config.py`.

**No signals, ever.** Lower `MIN_SIGNAL_SCORE`, or read Monitor to
see which gate is blocking. Every WAIT states its reason.

**Order rejected for stops.** The stop is inside the broker's
minimum distance. Use a higher timeframe.

**Pages feel slow.** Yahoo is delayed and throttles per client, so
provider calls are serialised. Crypto via Binance is faster and
real-time.

---

## Not financial advice

This is analysis software. It will lose money. Backtest it, run it
on demo, and understand every number it shows before it touches
anything that matters.