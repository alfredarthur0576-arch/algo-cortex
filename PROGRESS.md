# MiG / ALgO-CORTEX — Upgrade Progress

Last updated: 2026-12-12 (Phase 1 build + pre-Phase-2 tasks 1-4, 6 done; awaiting owner go-ahead for Phase 2)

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

- [ ] Cost sampler spaced rounds running detached (60 rounds × 35 min from 2026-12-12 11:56 UTC, relaunched with sampler magic 777001, appending to `data/cost_samples.csv`) — weekday/XAU samples accumulate; revisit the BTC spread floor when they land
- [ ] **Route DISARMED by owner decision (2026-12-12)** until a candidate passes the research gate. Dashboard/paper/plumbing stay up; nothing trades live.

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
- [x] **Binance long history**: pulled to `data/history_binance/` (M1 365d, M5 730d, M15 from 2019-01-01, H1/H4/D1 from 2017-08-17). Overlap vs broker BTCUSDz M15: 99,999 common bars, median abs diff 0.044%, 84.3% within 0.1% — usable as a research source.
- [x] **New dependencies** (pip-installed into the environment 2026-12-12): `pyyaml` 6.0.4 (symbols.yaml parsing), `tzdata` (IANA zones on Windows). Reinstall with `pip install pyyaml tzdata` on a fresh machine.

### Pre-Phase-2 tasks (owner instruction 2026-12-12) — done except as noted
- [x] **1. Inventory + deep backfill**: earliest/count per symbol×TF in the final report. `data/backfill.py` gained `--from-date` (resume-forward logic could not deepen existing series). Terminal caps ≈100k bars/series; H1/H4/D1 serve from Jan 2021, M15 from Sep 2022 (XAU) / Feb 2024 (BTC).
- [x] **2. Measured demo costs** (`tools/cost_sampler.py` → `data/cost_samples.csv`): BTCUSDz round trips fill at the quoted zero spread with **$0.09 commission per 0.01 lot on entry, $0 exit, swap 0** → `COMMISSION_PER_LOT_USD BTCUSD = 9.0` (measured), `BTCUSD_ASSUMED_SPREAD_FLOOR 5.0 → 0.0` (measured quoted spread on the frozen Saturday feed). XAUUSD refused Saturday (market closed). Spaced sampler continues for weekday/XAU samples. All backtests below ran at 1×/2×/4× costs.
- [x] **3. `docs/GATES.md` + `docs/TRIAL_LOG.md`** — created and committed (`eb83161`) BEFORE any backtest ran. Ablation rule for Phase 2/3 gates recorded in GATES.md (task 5).
- [x] **4. ema_cross walk-forward with costs** (`tools/ema_walkforward.py`, equivalence-checked against the live detector):
  - XAUUSD broker 2022–2026: 876 trades, **−5.45% @1×, PF 0.879** (buy-and-hold +20.6%, MA50/200 −5.68%). Neighbours all ≤ breakeven. **No edge.**
  - BTCUSD broker 2024–2026: 884 trades, **−1.04% @1×, PF 0.955**. **No edge.**
  - BTCUSD Binance 2019–2026: 2,544 trades, **−3.77% @1×, PF 0.910**, no profitable year (2024 ≈ flat). Neighbour ema16/40 also negative. **No edge.**
  - Full per-variant numbers in `docs/TRIAL_LOG.md`. **ema_cross fails every GATES.md clause on both symbols.**
- [x] **6. Broker-side stop protection confirmed**: route refuses orders without SL (`NO_STOP`) or TP (`NO_TAKE_PROFIT`); backend payload always carries `sl`/`tp`; demo proof re-verified at send. If MiG disconnects/dies, open positions stay at the broker under their server-side SL/TP (GTC); route stop leaves them untouched; restart reconciles from the broker book. Paper broker likewise refuses no-stop positions (`MANDATORY_STOP_LOSS`) and persists them with SL/TP on disk.
- [ ] **7. Later (owner-deferred)**: fix validator closure-calendar drift (November daily-break mislabelled as missing data); start reducing the 46 baseline failures in `tests/baseline_failures.txt`.
- [x] **Dashboard improvements (2026-12-12, read-only, route OFF)**: chart overlays (MT5 + paper open/closed trade markers tagged by magic source, HH/HL/LH/LL pivot labels, BOS/CHoCH markers, scored ATR level zones, ATR pattern tags capped to latest 40); TF switcher (existing) now drives overlays + Trend & Alignment panel (D1/H4/H1 structure trends, alignment, bias/grade/tradeable); live analysis-events feed (grade/bias changes, structure breaks, pattern-at-level) in Workspace; sync light (`/api/sync-status`): green armed+matched, amber route-OFF info mode, red on mismatch/stale/non-demo — verified live (amber: 0 bot / 7 manual / 0 sampler positions, DEMO *****474); mode banner under the header showing route state + DEMO account + sync message. Manual MT5-app trades (non-MiG magic) are excluded from route ledger P/L/caps/journal by design (bot-magic filtering); the scanner's $1 manual-close rule is the one automatic touch on them when armed. Dashboard account/positions panels show the PAPER book; the MT5 book is shown via sync/banner/health route risk when armed. **Labelling (2026-12-12 follow-up):** every balance/P&L surface is explicitly PAPER BOOK or MT5 DEMO, a dedicated MT5 DEMO ACCOUNT panel lists broker positions with bot/manual/sampler source tags, and all returns are shown as % of their own account - paper and MT5 amounts are never summed or compared as one number.

### Owner decisions round 2 (2026-12-12) — applied
- [x] **Harness fixes**: buy-and-hold now reports unlevered 1× alongside risk-sized; metrics report avg R / win rate / gross PF / net PF; BTC cost stress is additive fixed USD (+10/+25/+50 per round trip) with the conservative 5.0 spread floor restored until weekday samples exist. Sampler trades carry magic `COST_SAMPLER_MAGIC=777001` + `cost-sample-v2` comment and are excluded from MiG P/L (ledger is bot-magic-filtered), caps, journal and reconcile; scanner manual-close rule skips the sampler magic explicitly.
- [x] **Route disarmed** until a candidate passes the research gate.
- [x] **GATES.md amended** before testing (`c8c3b5e`): trade-count "≥200 trades OR ≥15 years daily", phase splits (bull/range/bear, pooled + per symbol), trial-count penalty tiers, fixed-cost stress clause, R-multiples + unlevered baseline reporting.
- [x] **Long history**: gold daily from Yahoo GC=F (6,597 bars, 2000-08-30→2026-12-11, `tools/yahoo_gold_history.py`, overlap vs broker D1 median diff 0.36%); Binance BTC M15 extended to 2017-08 (326,250 bars total). Broker data remains the validation source.
- [x] **Track A preregistered + run** (C1–C6 in `docs/TRIAL_LOG.md`, committed before testing; driver `tools/tracka_candidates.py`). Verdicts at base costs: Donchian variants positive on several windows (C3 gold daily PF 1.93; C2 gold PF 1.50; C6 gold PF 1.42) but **every candidate fails the +25 fixed-cost stress at 0.01 lot**, and BTC replication is weak/short (C3 BTC only 63 trades / 9.4 daily years). **No candidate passes the amended gate. Route stays disarmed.** See TRIAL_LOG for per-candidate numbers.
- [x] **Track B (no live-logic change)**: chat gains per-symbol why-trade / why-not-trading / spread / weekly answers from the existing snapshot (extended in `server._mig_snapshot` with spread, tick-logger counters, week P/L, scanner decisions); greeting corrected to "Hello, I'm here."; structure/key-levels/candlestick/confluence modules verified already wired (analysis + quality checklist + timeframes grade); no frontend↔server API dead-ends found. Chat stays pure/no-I/O (test_mig 165/165).
- [ ] **Track C (gates/profiles)**: waiting for a passing candidate, then ablate each gate with/without out-of-sample per GATES.md.
- [x] **Track B analysis layer A–H (2026-12-12, owner spec)**: B/F view skeleton (bias/grade/tradeable + logged confluence components, additive only); A manual MT5 demo path (SOFT/HARD split, ATR stop/TP proposals, 60s server confirmations, price-move abort, one corrected-params retry, sampler-magic exclusion, market-closed pending/alert offer; rejection matrix extended to 12 cases in `reports/rejection_matrix.md`); C ATR-zigzag structure engine reconciled to one implementation (charts keep fractal mode in the same function; C6 frozen as historical trial) with no-lookahead truncation test; D period highs/lows + round numbers + ATR clustering + touch×recency scores; E ATR-relative trigger patterns incl. inside bar, 2-point confluence only at levels in trend direction; G chat `analyse <symbol>` / `why` score breakdown (pure, snapshot-fed). H ablation: levels filter adds nothing on either symbol (dropped as entry requirement, stays informational); patterns improve per-trade quality (gold PF 1.31→1.55) but no variant passes the amended gate — **route stays OFF**. See `docs/TRIAL_LOG.md`.
- [x] **test_manual crash fixed** (no-TP warning path in validate_order; ladder test compares at the panel's balance): 48/48 + new `tests/test_manual_mt5.py` 15/15, `test_structure_v2` 10/10, `test_levels_v2` 12/12, `test_phase1_data` 55/55, `test_mig` 165/165.
- [x] **Corrections round (2026-12-12, owner)**: stress redefined in price terms per unit (gold +0.25/+0.50/+1.00/oz, BTC +10/+25/+50/BTC, pass at middle) and GATES.md amended+committed before re-running; old USD-per-round-trip runs marked superseded in TRIAL_LOG. Harness: R-multiples (gross/net PF), unlevered B&H alongside risk-sized, BTC 5.0 floor restored, phase splits. Sampler trades tagged magic 777001 + excluded from P/L/caps/journal/reconcile/manual-close. Route **disarmed** until a candidate passes.
- [x] **Track A rerun + neighbours + cross-market + C7/C8**: NO candidate passes the amended gate. Closest: C3 gold daily (PF 1.93 base / 1.87 @+0.50, 26y daily count rule met, neighbours PF 1.75–2.17) and C2 gold (PF 1.50) / C6 gold (PF 1.42) — all fail the both-symbols clause (BTC weak or count-short) and the >25-trial penalty tier (PF ≥ 1.5). C7 pyramiding amplifies gold (PF 1.92) but loses on BTC; C8 ≡ C3 mechanically. Cross-market frozen C2/C3: profitable in 8/11 and 9/11 markets at base costs (pooled PF 1.25 / 1.39) — Donchian generalises, FX does not. Full numbers in `docs/TRIAL_LOG.md`.
- [x] **Sizing/MC (task 5)**: C3 pooled Calmar @1% risk 0.26, MC-shuffle maxDD p95 15.3% @1%, longest underwater ~5.2y at min lot; min account ≈ $1,838 at 1% (median stop) / $5,257 (p90 stop). C2 pooled similar (Calmar 0.15, MC p95 23.8%).
- [x] **Execution realism (task 6)**: closed-bars-only signals, next-open fills, gap-through-stop at open; broker D1 = UTC-midnight buckets vs Yahoo exchange-day buckets (04:00/05:00 UTC) — internally consistent per source, cross-source joins by date. Yahoo GC=F vs broker D1 2021–26: median diff 0.36%, 37 divergent-move days mostly day-boundary misalignment pairs.
- [x] **Rejection matrix (task 8)**: `tools/rejection_matrix.py` → `reports/rejection_matrix.md`. Seven scripted manual-order failures on demo, each with MiG's exact refusal and offered fix; zero fills. Backend pre-send checks confirmed working per case (spread unknown, market closed rc10018, lot bounds, stop distance, margin calc, filling mode rc10013, disconnect simulation).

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

### Reliability layer (2026-12-13, reliability-1)
Observe-first layer: Telegram alerts (opened/closed/refusals/RED sync/tiers/daily summary + `/status`/`/resume`; dormant until `.env` TELEGRAM_* set — `.env` absent at deploy), Healthchecks.io dead-man's switch (dormant until URL set), startup self-test (`/api/selftest`), exposure/slippage/live-vs-backtest monitors, reluctance meter (+ `tools/reluctance_check.py`), and the tiered drawdown guard (ONLY new blocking logic; thresholds preregistered in GATES.md f7c3a62/db5003c before enabling; entries only, never touches positions/stops). Caps review proposal (total open risk 2%) in `docs/CAPS_REVIEW.md` — not implemented. Route state untouched (stale Dec-12 armed.lock left as-is; boot never auto-arms). Known unfixed scanner heartbeat-locals bug flagged in `docs/CHANGELOG.md`.

## Master Brief Item 1 — portfolio research (2026-12-13, DONE, awaiting owner go for Item 2)
- GATES amended (56298c6): penalty by strategy FAMILY (6 families → PF≥1.3 tier; both counting rules always reported), block-bootstrap 95% CI (5000, block 20, seed 20261213), NEW clause: CI lower-bound net PF > 1.0 at middle stress. Portfolio preregistered (fdfc396) before running.
- `tools/portfolio_research.py` → `reports/portfolio_research.json`. VERDICT: NO for 11-market portfolio (C2 middle PF 0.711 CI≤0.806; C3 middle PF 0.849 CI≤0.982; ex-silver C3 CI lower 0.876 — still fails; middle-stress portfolios −78%…−100%). Gold+BTC-only C3 passes family PF+CI pooled at middle (PF 1.502, CI 1.155–1.916) but fails count clause (BTC 63t/~9.5y) and variant-tier every-year clause → NOT gate-passed; least-bad candidate for Item-4 freeze decision. Gold splice C3 middle: pre-2021 PF 1.350, 2021+ PF 2.483. C7 addendum: middle PF 1.556, MC p95 DD 14.0%. All 11 markets tradable on Exness terminal; min account for 1% risk at min lot mostly $1–2.3k (NDX $50).
- Analysis journal built (`analysis/journal.py` + scanner/chat hooks, tests 12/12), live since restart 2026-12-13; 0 horizons filled yet — A/B/C grading starts maturing 2026-12-14 (1d) / 2026-12-20 (7d). Tool: `tools/analysis_journal_report.py`.
- Next: Item 2 (strategy mode separation) — DO NOT start until owner says go.

## Master Brief Item 2 — strategy mode separation (2026-12-13, DONE, awaiting owner go for Item 3)
- `config.SYMBOL_STRATEGY_MODE` per symbol (XAUUSD/BTCUSD = fast_basket; SYMBOL_MODE_DEFAULT=fast_basket). Defaults preserve current behaviour exactly; flip to trend only when a candidate passes the amended gate (owner decision + changelog then).
- `execution.exit_manager.symbol_mode()` + evaluate(mode_of=...) skip: trend groups never basket/single-closed, no peak tracking. Mode shown on dashboard (Workspace MT5 position badges, Monitor reliability stat, /api/sync-status + /api/reliability payloads) and in Telegram open/close alerts. LIVE_LOGIC_VERSION → reliability-2-mode-separation + CHANGELOG entry.
- Tests: test_exit_manager 24/24 (section 5: trend basket/single never closed, mixed book, config-driven, defaults), test_reliability 58/58, test_mt5_autopilot 268/268, test_mig 165/165. App restarted to deploy; route OFF in-process, Dec-12 lock untouched, scanner + journal running.
- Next: Item 3 (reliability layer) — already built in the pre-brief reliability pass (see reliability-1/2 entries above); confirm scope with owner before Item 4 forward-test protocol.

## Master Brief Item 3 — reliability layer CONFIRMED (2026-12-13, done, awaiting go for Item 4)
Gap-confirmation pass, no rebuilds. Confirmed live: Telegram alerts (open/close/refusal/RED/daily + /status + /resume; DORMANT — .env absent, sole missing piece is owner credentials), Healthchecks dead-man's switch (monitor thread healthy, pings dormant w/o URL; /fail on stall/drop/stale/RED), startup self-test (6/8 — only credential checks fail), slippage tracker (0 orders, route OFF), exposure monitor (7 no-SL manuals flagged), live-vs-backtest, CHANGELOG/versions, tiered DD guard (green, preregistered f7c3a62 before enabling), reluctance meter, caps review (proposal only, nothing applied).
Three small gaps closed this pass (reliability-2.1-alert-gaps): scanner pre-check blocks now Telegram-alert deduped once/day/gate/reason (observe_block); slippage weekly now numeric vs modelled-spread assumption; daily summary no longer consumed while unconfigured. Tests: test_reliability 62/62, test_mig 165/165, scan-decisions 32/32. App restarted; route OFF, lock untouched, journal at 10 rows and counting.
Next: Item 4 forward-test protocol — needs owner freeze decision (candidate: gold-only C3 / gold+BTC C3 / none) before protocol can be committed.

## Master Brief Item 4 — forward test (2026-12-13, PREPARED — clock not started)
- Owner froze **gold+BTC C3**. Protocol preregistered in `docs/FORWARD_TEST.md` + GATES clause, committed (8d9b082) BEFORE enabling: Donchian-55 long-only + 200DMA D1, ATR 1.5/3.0, trend mode, fixed 0.01 lot + shadow 1%-risk accounting, ≥6mo AND ≥20 trades (expected ~7 trades in 6mo → INCONCLUSIVE likely), MATCHES/FAILS lines fixed (PF≥1.3+avgR>0+DD≤18.92% MC p95 band vs PF<1.0/DD>band/slippage>2x/breaches), change-control voids evidence without bump+changelog+TRIAL_LOG amendment.
- Implemented `donchian_c3` in core/entry_strategy (signal-close entry reference, valid until next D1 close, through-stop refusal), generic dispatch in analysis/signals, config frozen: both routed = donchian_c3, tag `c3_donchian_goldbtc_fwd1`, modes trend/trend, BACKTEST_RANGES registered, LIVE_LOGIC_VERSION=forward-test-1-c3 + CHANGELOG. Weekly review tool `tools/forward_test_review.py` (first file: INCONCLUSIVE n=0). Journal filler maturity bug found+fixed (no stale-bar fills; 13/13 tests).
- Tests: test_donchian_c3 16/16, test_ema_cross 63/63, test_exit_manager 24/24, test_reliability 62/62, test_mt5_autopilot 268/268, test_mig 165/165, test_analysis_journal 13/13.
- App restarted: frozen tag/modes live, journal logging, route OFF in-process, Dec-12 lock untouched. CLOCK STARTS ONLY when owner arms the demo route (+ first-order hold applies). Paper autopilot must stay OFF during test. .env creds still absent (alerts/heartbeat dormant) — recommended before arming.
- Next: Item 5 — DO NOT start until owner reviews Items 1-4 and says go.

## Pre-arm closing checklist (2026-12-13, DONE — awaiting owner arm)
1. ema_cross disabled on routed symbols (both donchian_c3 via config map; new frozen-config immunity tests in test_donchian_c3: trend baskets/single never closed under real config). Both symbols trend mode.
2. MT5 book: 0 bot, 7 manual, 0 sampler positions, ALL SL=0/TP=0, combined ≈ −$44.60 floating, notional $26,059.67 (3.85% of demo balance). Exit manager: trend mode → skipped entirely, never touches them, never adds stops.
3. Secrets: .env gitignored (line 26), untracked, absent from all 178 commits; targeted history scan (sk-or, ghp_/github_pat_, AKIA, private keys, telegram tokens, assigned secrets) = 0 hits excl. test fixtures/.env.example. No stop triggered. Remote = private GitHub repo.
4. `docs/WEEKLY_REVIEW.md` template + forward_test_review.py extended: outages, missed signals by gate, fill-time deviation vs midnight fill.
5. Outage log live: monitor transitions append start/end+duration rows to data/reliability/outages.jsonl by kind (mig_scanner/mt5_sync/internet_or_healthchecks); weekly tool summarises. 4–6 weeks → VPS evidence.
6. Arm-time summary via upgraded tools/prearm_checklist.py (PASSED exit 0; telegram/healthchecks INFO-dormant). Route NOT armed — awaiting owner arm action (stale Dec-12 lock still on disk).

## Gold Intraday Lab (2026-12-13/14, items 1+2+4 DONE — candidates deferred)
- Lane separated inertly: GOLD_INTRADAY_LAB_* config (disabled, tag gold_intraday_lab, mode lab_intraday, XAUUSD only). Frozen C3 running process untouched (no restart this round; passes climbing, ARMED).
- Behaviour study done: docs/GOLD_PLAYBOOK.md + reports/gold_behaviour.json. Headline: BOS/CHoCH continuation ≈49%, sweeps ≈51%, level bounce 49.8% — all CIs include coin-flip; impulses ~2.3–2.6 ATR all regimes; vol peaks 13–14 UTC. No established intraday edge in measured effects.
- Trade review module built additive (core/trade_review.py + hooks in autopilot/manual/reliability, tool tools/trade_review_report.py; 13/13 tests) — NOT deployed until next approved restart. Zero captured trades yet (module dormant in running process).
- Candidates NOT preregistered/tested/enabled this round (sketches in report only). Chat review commands (item 5) also deferred. Awaiting owner go-ahead.

## Post-arm follow-ups (2026-12-13 night)
- `tools/get_chat_id.py` built+tested (prints chat ids only, token never printed incl. failures). `.env.example` already carries the three variables empty (committed earlier).
- Exposure monitor: no-stop positions now display "undefined (no stop)" in red (total + per-symbol) instead of $0/0%.
- Drawdown-guard shadow-basis amendment DRAFTED (diff shown to owner, NOT applied): guard to feed on shadow 1% curve with C3 MC band 11.03/14.33/18.92 replacing ema tiers; zero trades existed at draft time (opened 0, live 0); new clock would start at application/re-arm date.
- .env still absent at last check → restart-and-test sequence (item 4) armed and ready, executes on owner's "added".

## Forward test ARMED (2026-12-13 evening UTC — clock started)
- Owner instructed arm+monitor. Pre-arm checklist PASSED (exit 0). Alert channels: mock-transport tests pass (telegram send captured, heartbeat ping/ping_fail captured); live delivery DORMANT — .env still absent, no real credentials to send with.
- Stale armed.lock (pid 19840, verified dead) moved aside to temp before START (recoverable); preflight 32/32 ready; route START ok → **ARMED**, sync GREEN (0 bot positions match ledger). No orders yet: XAU last D1 signal expired, BTC below SMA200 (no C3 longs). First fill will hit first-order hold (owner confirms in dashboard).
- Daily reports: automation `forward-test-daily-report` (aut_271a489c5001KY1E69a4zb1AnA) daily 09:00 UTC, expires 2026-12-21, read-only prompt (weekly tool + endpoints, all §3 items, self-deletes after final first-week report).
- Entry-trace + chat orders built (forward-test-5-entrytrace-chat): /api/entry-trace + Workspace "Why no trade?" panel (ordered gates + first blocker/fix per symbol, manual/chat/lab readiness), chat manual-order command via confirmation token → same manual gates, combined structure+200d-regime badge. UI proofs: Trade-panel SELL 668525379 + chat SELL 668530391 filled with broker stops, verified, closed; book flat, route ARMED, sync green, forward trades still 0. order_check retcode 0 on auto/manual/chat shapes (XAU buy/sell, BTC buy); lab disabled n/a.
- Chat short forms built (forward-test-6-chat-shortforms, version label applies next restart): "sell gold"/"buy btc 0.01"/"sell xau" parse, ATR14(H1) stop/target proposals with risk % shown, bare yes/confirm when single pending (code required if several), refusals always carry exact reason + fix. Live proof: "sell gold" → proposal (3721.556/3641.039, risk $26.84) → "yes" → ticket 668567846 filled/verified/closed (plumbing, excluded; fwd trades still 0). Snapshot gained atr_h1. Tests: test_mig 177/177.
- Status clarity deployed (display/text only, version still forward-test-6-chat-shortforms — now actually live after safe restart: book flat, preflight ready, re-armed, sync green, fwd trades 0): snapshot gained mt5_route + paper_engine blocks; heartbeat GREEN for armed/send-ready route ("MT5 demo route ARMED", never bare "paused" while route runs); MiG strip = MT5 DEMO ROUTE block (armed/send-ready/strategy/last signal/MT5 positions) + PAPER ENGINE block (state/entries/positions); stale cannot-trade copy purged from mig/ + frontend; pending buttons count down from server expires_at and grey out on expiry (live-proven with an unconfirmed "sell gold" proposal); plain-English "Is MiG trading?" line under the banner. Tests: test_mig 186/186, entry_trace 8/8, reliability 65/65, overlays 9/9, mt5_modify 4/4 (mock-scope test fix).
- C3 forward test STOPPED at 0 trades by owner decision 2026-12-14 (DONCHIAN_C3_ENABLED=False, code/tag/map retained, fresh clock+tag required on any re-enable). Practice Mode live (logic practice-1-gold-h1bias, tag "practice", gold only): H1-close bias rule, 0.01 fixed, SL 1.5xATR14(H1 closed)/TP 2.0x, 300s window, caps 3 open / 1 per UTC clock hour / 10 per UTC day, adopted-style manager (BE+$2.50, 1.5xATR trail, $250 basket +30% trail, 40% floor), trade-review capture. Separate lane via route.open (hard gates intact; checklist RR strategy gate N/A on this lane, disclosed). PRACTICE_PARAMS_CONFIRMED=False holds ALL sends until owner confirms parameters (item 7, awaiting). Deployed: restart+preflight+re-arm, sync green, positions 0, fwd trades 0. Trace: XAU first blocker = owner confirmation; BTC = disabled C3. Tests: practice 33/33, donchian 20/20, entry_trace 8/8, mig 186/186 (+1 pre-existing test_dashboard history-count failure, untouched files).
- Adopted manager BUILT default-off (forward-test-4-adopted-off): backend modify_stop (demo proof, never-widen, read-back verify), separate state, BE $2.50 / trail 1.5×ATR(H1) / target $250 + 30% trail / 40% floor, swap-inclusive net. NOT deployed (no restart); placements computed live and shown to owner for confirmation. BUY ticket client-closed by owner 2026-12-14 08:49Z (−$33.06) pre-enable; six SELLs remain (net ≈ +$174 at build check).
- Owner close-all executed 2026-12-14 09:02Z: first 3 SELLs closed via route close-any (owner instruction); adopted manager's 40% basket floor then closed remaining 3 (net fell below $108.37 floor after external closes) — audit adopted_action ×3. Book flat (0 positions, balance $676,408.47, sync green, exposure $0/no-stop 0). Adopted state closed=true (lane finished). MiG rescanning: both symbols WAIT (below SMA200) — no forced re-entries; next C3 entry only on fresh D1 breakout signal.
- ADOPTED ENABLED by owner confirmation 2026-12-14 (forward-test-4-adopted-on): config flag True, restart+preflight+re-arm, BE placements landing + read-back verified (see audit). Daily automation recreated (aut_273c610a800100zw2NrmkI11IZ) adding adopted-action reporting + immediate close flagging. C3 tag/clock unchanged, zero forward trades at enable.

## Send-path fix + real-order proofs (2026-12-14, forward-test-3-sendfix)
- Root cause: backend `_pre_send_report` refused every BTCUSDz order (spread permanently 0 on trial feed → SPREAD_UNKNOWN) on BOTH manual and auto paths, while backtests/manual cost gates already price BTC at the 5.0 floor. Fix: BTC-only floor in backend (ceiling still applies; non-BTC zero spread still refuses). Dashboard header badge keyed on live-account `can_reach_broker` (always false on demo) → replaced with server `mt5_send` readiness (auto/manual + plain-English reason) in banner + header pill.
- Evidence protocol hardened: adopted openings without recorded version tag `untagged_bot` (never frozen tag); 2 plumbing rows purged from reliability state. Zero forward trades existed at fix time; clock continuity preserved. All proof trades plumbing-tagged, excluded from evidence (live fwd trades still 0).
- Real proofs (demo, 0.01, SL/TP attached, all closed): manual XAU ticket 668353711 filled+closed; manual BTC pre-fix REFUSED (SPREAD_UNKNOWN, captured) then post-fix filled 668376623 + closed; auto-route XAU 668383957 filled→first-order hold→confirmed, BTC 668383966 filled, both closed via close_owned. Server route re-armed, sync GREEN, positions back to the 7 pre-existing manuals, mt5_send auto_ready=true. Tests: spread-floor 3/3, reliability 64/64, autopilot 268/268, manual_mt5 15/15, dashboard_overlays 9/9 (fixture tick-age calendar bug fixed).
- Manual test trades: plumbing by definition — MANUAL_DEMO_MAGIC 777002, excluded from forward evidence structurally (ledger counts bot magic only; reliability live_trades keyed to bot closures / version="manual" for exit-manager manual closes). No manual test trades placed by agent.
- App running (PID per restart log), scanner passing, journal logging, guard green. No logic changes were made to arm.

## Master Brief Item 5 (2026-12-13, DONE — queue complete)
- Second family preregistered+committed (8a7df5a) before running: band-fade mean reversion (family 7). **FAILS the gate**: all configs PF<1 at base (pooled 0.87), middle CIs entirely <1.0; uncorrelated with C3 (−0.178) but edgeless. Closed, not promoted.
- Meta-label feasibility (preregistered): train<2021 → test≥2021 filtering HURTS OOS (base PF 1.719→1.358; gold→BTC keeps 0 trades). **Meta-labeling CLOSED**, nothing wired live.
- News context SHADOW layer built (`news/context.py`, /api/news-context + refresh, Monitor panel, HIGH-escalation alerts; would_veto recorded never applied; decision.py untouched — verified by test). Dormant until AI keys in .env. Logic version forward-test-1-c3-news-shadow.
- VPS plan written (`docs/VPS_PLAN.md`): Windows 2vCPU/4GB, $25–35/mo tier researched 2026-12-13, Tailscale-only dashboard access, NSSM service, heartbeat-monitored. Nothing purchased.
- App restarted: frozen C3 tag/modes live, route OFF, Dec-12 lock untouched, journal logging. Queue complete pending owner decisions: arm forward test, restore .env keys, VPS go/no-go.

## Corrective round (2026-12-13, DONE — trend-portfolio research CLOSED)
- Stress calibration fix preregistered in GATES (37d165f) before rerun: non-gold/BTC stress = 1.5/3/6x realistic RT (measured EUR 0.000095/GBP 0.00018/JPY 0.012/NDX 0.68; documented XAG 0.02/XPT 0.80/ETH 1.00/SPX 1.29/DJI 2.00; commission $0/lot assumed non-BTC). Item-1 non-gold/BTC stress marked superseded in TRIAL_LOG (old EUR mid was 11.6xRT, SPX 0.69xRT, XAG >1.6R/trade).
- `tools/portfolio_corrected.py` → `reports/portfolio_corrected.json`. Corrected mid: C2 PF 0.749 CI≤0.863; C3 PF 0.867 CI [0.718,1.031] — both FAIL family tier + CI clause; 11-market P1/P2 −79%…−100% at mid. N_eff = 4.5 of 11. Failure is not a stress artefact (FX fails at base too).
- B&H same-period: gold C3 Calmar 0.280 vs B&H 0.236 at ~1/60th return (no convincing risk-adjusted win); BTC C3 0.150 vs B&H 0.355–0.599 (worse). Gold C3 by year: 2011–15 only +5.85R of +58.07R total (10.1%), time-in-market 18.1% — result mainly pre-2011 (35.7%) + post-2016 (54.3%) bull-harvesting by construction. "+93%" span: 2001-08-20→2026-09-28, 228 trades, mostly gold.
- VERDICT: FAIL → trend-portfolio research STOPPED per owner instruction. Item 2 NOT started. Reliability layer confirmed built (telegram/heartbeat code-complete but DORMANT — .env absent; slippage/tracker/guard/meter live; caps review doc-only by instruction).
