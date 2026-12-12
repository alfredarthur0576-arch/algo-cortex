# MiG / ALgO-CORTEX — Upgrade Progress

Last updated: 2026-12-12 (Phase 1 audit)

## How to use this file

If the session restarts, read this first and resume from **Next**.
Update after every meaningful step: move items between Done / In progress / Next.

---

## Done

### Pre-existing system (before this upgrade brief)
- [x] Dashboard + API server (`server.py`, stdlib HTTP, 127.0.0.1:8000), React frontend (`frontend/`, Vite built to `dist/`), MiG head with blinking eyes (`frontend/src/components/MiGHead.jsx`), chat (`mig/chat.py`, greeting/status/why-waiting/help intents)
- [x] Scanner (`scanner.py`) — analyzes all enabled instruments on timeframes **D1, H4, H1, M15, M5, M1** (`config.SCAN_TIMEFRAMES`), 300 bars each
- [x] Two entry brains behind `config.ENTRY_STRATEGY_BY_INSTRUMENT`: `ema_cross` (closed-M15 EMA20/50 cross, H1 EMA200 direction filter, 1.5×/3.0× ATR stops) and `checklist` (confluence + quality checklist). Both instruments currently run `ema_cross`
- [x] Decision layer (`core/decision.py`) — single gate chain shared by live and backtest (parity-asserted): provenance, session filters, basket cooldown, sizing, mandatory SL/TP, duplicate-setup, caps, daily loss
- [x] Risk (`risk/sizing.py`, `risk/governor.py`, `execution/mt5_ledger.py`): fixed 0.01 lot submitted, 0.03 request cap; route caps 40 concurrent positions / 40 trades per day / 4% daily loss (combined across both instruments)
- [x] MT5 demo route (`execution/mt5_autopilot.py`) trading **XAUUSDz + BTCUSDz** on Exness-MT5Trial10 demo account, armed, with preflight (both symbols verified), armed-route lock, first-order confirmation hold
- [x] Backtester exists: `backtest/engine.py`, `backtest/walkforward.py`, `paper/parity.py` (same decision chain as live), `paper/simulator.py`
- [x] Economic calendar (`data/calendar.py`): derived recurrence schedule (NFP first Friday, FOMC dates, CPI mid-month), no API key. NOTE: FOMC coverage in code expired 2026-12-09 (health endpoint warns; does not block trading)
- [x] `.env` already used for MT5 + AI keys (names in `.env.example`); no credentials in code
- [x] 95 test files; full suite 5,267 passed / 46 failed at last run — every remaining failure verified identical at git HEAD `74d6828` (universe pins, theme CSS, MAX_STOP_RISK table, provenance fixtures)

### Phase 1 — Audit (this phase)
- [x] Codebase structure mapped (see Audit findings below)
- [x] Broker symbol verification: terminal offers `BTCUSDz` (digits 2, contract 1.0, vol min/step 0.01, visible) — matches config, confirmed via `symbol_info()`, not assumed
- [x] Existing data inventory measured (CSV store ranges below)
- [x] This file created and committed

## In progress

- [ ] Phase 1 data-layer plan presented to owner (see **Next**); building starts only after approval

## Next

### Phase 1 build (pending owner approval of the plan in the chat report)
1. Extend the existing CSV store (`data/history.py`) rather than replacing it:
   - Add **M1** for both symbols (currently missing)
   - Backfill to **stale end date** (store currently ends 2026-10-02) and as far back as the broker serves via `copy_rates_range`
   - Auto-update command + gap report per symbol/timeframe
2. New **tick/spread logger**: while the app runs, append bid/ask/spread/time per symbol to `data/ticks/<SYMBOL>.csv` (or SQLite); derive spread-by-hour/weekday percentiles for Phase 3
3. **Binance BTC extras**: klines already available via `providers/binance.py` (candles + quote only). Funding rate, open interest, order-book depth are public REST endpoints — add a small `data/binance_extras.py` polling them on an interval into `data/btc_extras/`
4. **Gold context**: no DXY/yields feed exists in-tree. Research step inside the build: Yahoo `DX-Y.NYB` via existing Yahoo provider is the simplest candidate; verify reliability, skip if flaky
5. **Economic calendar**: keep derived schedule; add optional `config/events.yaml` manual overrides (none exists today) only if the derived dates need correction — FOMC 2027 dates must be added either way
6. `LIVE_TRADING` flag: add explicit `LIVE_TRADING = False` in config gating any future real-order path (see decision needed below)
7. Data-quality report command: bars per series, first/last bar, gap list, zero-spread/bad-tick counts

### Decisions needed from owner
- **Paper-only vs demo route:** this brief says paper trading only behind `LIVE_TRADING=false`. The current system has an *armed MT5 route on the Exness DEMO account* (no real money possible: `DEMO_ONLY=True`, `ALLOW_LIVE_ACCOUNT=False`). Does "paper only" mean (a) demo route is fine as the paper equivalent, or (b) disarm the route and trade only the internal paper broker? Nothing was changed in Phase 1 either way.
- **Symbol config location:** brief asks for `config/symbols.yaml`. Today all symbol facts live in `config.py` (`INSTRUMENTS`, `MT5_ROUTE_*`). Plan: introduce `config/symbols.yaml` as the Phase 2 profile layer (sessions, spread limits, ATR multiples, blackouts) read at startup with `config.py` defaults as fallback — not a wholesale migration of contract facts, which must come from MT5 `symbol_info()` anyway (ground rule 3).

---

## Audit findings (2026-12-12)

### Structure
- `run.py` entry point → `scanner.py` (loop) + `server.py` (dashboard/API, ~25 routes incl. `/api/mig/status`, `/api/mig/actions`, `/api/control/mt5-route/*`)
- `analysis/` per-instrument indicators over all timeframes; `core/` decision chain; `risk/` sizing+governor; `paper/` broker/simulator/parity/backtest ledger; `execution/` MT5 route+ledger+intents; `providers/` MT5/Binance/Yahoo + resolver; `mig/` chat/status/actions; `signalfeed/` read-only feed; `learning/` regime/patterns; `backtest/` engine + walk-forward

### How trades are decided
`scan_once` → `analysis.analyse_instrument` (all TFs) → `core.signals.build_signal_plan` (per-instrument strategy from `ENTRY_STRATEGY_BY_INSTRUMENT`) → `core.decision.evaluate_signal` (gate chain; safety gates always run) → paper broker **or** MT5 route (`route.open`) when armed. Route universe when armed = exactly `MT5_ROUTE_SYMBOLS` (XAUUSD, BTCUSD); paper universe remains XAUUSD only.

### How the dashboard gets data
`server.py` calls analysis/scanner state directly per request (no separate DB read path for screens); scanner caches decisions (`_decisions`) and logs scans to SQLite (`storage/db.py`) and scan-decision JSONL. MiG chat (`mig/chat.py`) answers from scanner/status state: greetings ("Hi MiG" → "Hello Alfred, I'm here." — note the name in the reply), status/what-are-you-doing reports, why-waiting, help. Front-end MiG head: `frontend/src/components/MiGHead.jsx`.

### Data inventory (measured)
| Series | Bars | Range (UTC) |
|---|---|---|
| XAUUSD M5 / M15 / H1 / H4 / D1 | 19,509 / 6,504 / 1,627 / 440 / 86 | 2026-06-25 → 2026-10-02 |
| BTCUSD M5 / M15 / H1 / H4 / D1 | 28,797 / 9,601 / 2,401 / 601 / 101 | 2026-06-25 → 2026-10-02 |
| CSV store | `data/history/<SYMBOL>/<TF>.csv` + `coverage.json` | M1 **missing** for both; store stale since Oct (live scanner fetches separately and does not write the CSV store) |

- Live data path: `data/fetcher.py` → `providers/resolver.py` → MT5 `copy_rates_from_pos` (skips forming bar), Binance klines, or Yahoo. BTCUSD resolves via MT5 → `BTCUSDz` with fresh bars.
- **Spread history:** per-scan spread is logged (DB `log_scan`), but there is **no continuous tick/spread logger** and no per-hour spread percentiles yet.
- **BTC extras:** Binance provider has candles+quote only — no funding rate, open interest, or order-book depth anywhere in-tree.
- **Gold context:** no DXY / US yields feed in-tree.
- **Calendar:** derived-schedule (`data/calendar.py`), no `events.yaml`; FOMC dates run out after 2026-12-09.
- **Known data caveat:** BTCUSDz on this trial server currently publishes bid == ask (spread 0, flagged untrustworthy) — the spread gate correctly refuses entries until a real spread appears.

### Symbol configuration today (vs brief's `config/symbols.yaml`)
All in `config.py`: `INSTRUMENTS` (label/group/keywords/pip/digits/contract/pip_value/spread_pips/enabled), `MT5_ROUTE_SYMBOLS`, `MT5_ROUTE_BROKER_SYMBOLS`, session table (`SESSION["crypto"]` = 24/7), route caps. Contract facts for XAUUSD verifiably match terminal `symbol_info()`; BTCUSDz likewise. No YAML config exists anywhere in the project yet.
