# MiG / ALgO-CORTEX — Upgrade Progress

Last updated: 2026-12-12 (Phase 1 build; Binance pull in progress)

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

- [ ] Binance long-history pull running (background) — counts/validation to be filled in on completion
- [ ] App restart + live verification of tick logger and candle archiving after the pull

## Next

### Phase 2 — Symbol profiles (consumption)
- [ ] Wire `config/symbols.yaml` profiles into the gates: session filter from profile windows (named TZs), spread limit as share of ATR, blackout windows from calendar + profile minutes. Phase 1 defines and validates the profiles; gates still read the legacy `config.SESSION` table until then

### Decisions made by owner (2026-12-12)
- **Demo route stays as paper mode.** Startup refuses a non-demo MT5 account; `LIVE_TRADING=False` is the only gate for any real-account path; internal paper broker kept for replays. Implemented: `config.LIVE_TRADING`, startup demo check in `run.py`, preflight "Live trading gate" check, reconcile halt on account-mode switch. Send-site demo proof (`verify_demo_at_send`) already existed.
- **YAML profile layer approved** with strict schema validation and merged config printed at startup; contract facts stay runtime-read from MT5. Implemented: `config/symbols.yaml` + `symbol_profiles.py` (unknown-key/type/range/timezone validation, DST-correct session windows in named IANA zones).

### Phase 1 build — done 2026-12-12
- [x] **Calendar 2027**: FOMC decision days fetched from the Federal Reserve calendar (Jan 27, Mar 17, Apr 28, Jun 9, Jul 28, Sep 15, Oct 27, Nov 17 2027); CPI/NFP 2027 (plus late-2026 tail) from official BLS schedules. Dated lists override recurrence rules. Optional `config/events.yaml` overrides (replace/remove/add) wired into `upcoming()`. Coverage state back to `ok`.
- [x] **BTCUSDz bid==ask**: terminal exposes **no commission field** on `symbol_info()` (verified field list; only spread/swap) — commission is server-side and API-invisible, modelled as config assumption `COMMISSION_PER_LOT_USD` (0.0, documented). `BTCUSD_ASSUMED_SPREAD_FLOOR = 5.0` USD for cost modelling only; zero-spread rows are logged as `anomaly=zero_spread` by the tick logger; the live spread gate still refuses untrustworthy spreads (not bypassed).
- [x] **Scanner archiving**: every heavy pass upserts fetched closed bars into `data/history` by timestamp (append fast path `history.append_rows` + in-memory cursor; `analyse_instrument(_return_candles=True)` opt-in, key popped before storage/serving).
- [x] **MT5 backfill**: `python -m data.backfill --days 3650` for both symbols, all TFs. Terminal depth caps: **M1 = 100,000 bars/symbol** (XAU from 2026-09-02, BTC from 2026-10-04), higher TFs from 2026-06-25. Store refreshed to 2026-12-11/12. Chunk-boundary duplicate first-bar artifact (118–119 rows) repaired by explicit dedupe; remaining "suspect" flags are the validator's closure calendar drifting in November (daily 21:57→23:00 break) plus BTC thin-liquidity minutes — reported, not hidden.
- [x] **Tick logger**: `data/tick_logger.py`, change-or-1s rows, daily UTC rotation, gzip CSV under `data/ticks/<SYMBOL>/`, started from `server.serve()` next to the signal feed.
- [x] **Binance extras**: funding rate, open interest, top-20 depth imbalance polled every 300s to `data/btc_extras/` (all endpoints verified reachable from this machine).
- [x] **Baseline failures**: `tests/baseline_failures.txt` (46 declared failures + 5 crash files from the 2026-12-12 full run at `c33e780`, all verified identical at HEAD).
- [x] **Dukascopy (checked, not pulled)**: free hourly `.bi5` tick feed at datafeed.dukascopy.com (LZMA, 20-byte records, stdlib-decodable, XAUUSD back to 2003). Usable for targeted ranges, but the server throttles hard after ~40 files (10–20s/file) — multi-year bulk pulls take hours. Verdict: keep as an option for a targeted gold tick study; broker history stays primary this phase.
- [ ] **Binance long history**: pull running (separate source `data/history_binance/`, validated against broker overlap on completion).
- [x] **New dependencies** (pip-installed into the environment 2026-12-12): `pyyaml` 6.0.4 (symbols.yaml parsing), `tzdata` (IANA zones on Windows). Reinstall with `pip install pyyaml tzdata` on a fresh machine.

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
