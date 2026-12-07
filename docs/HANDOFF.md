# HANDOFF — ALgO-CORTEX paper trading

Paper and guarded demo only. `MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, `ALLOW_CONTEST_ACCOUNT=False`, broker routing disabled. The guarded EXNESS DEMO route is implemented, tested and **OFF**; it has never sent an order.

**Section 0u is dated 2026-11-20, not 29 Oct** because the project was idle
for three weeks and the held study's forward bars only became available
then. The state box below describes 29 Oct and was **not** re-verified: the
MICRO_20 process was not queried, started or stopped.

**Current state 2026-10-29 10:30 UTC: MICRO_20 IS BUILT AND RUNNING AS ITS
OWN PROCESS. Paper only, 20.00 USD, fixed 0.01 lots, a 10-pip stop, a 25%
`MIN_LOT_RISK` ceiling, dashboard `127.0.0.1:8010`, run label
`MICRO_20_2026-10-29`. Autopilot ON, 0 open, 0 closed, balance 20.00,
governor budget 0.60. Its own data root `data/micro20/` holds the account,
database, governor, journals, control audit and logs; the live `data/` and
`db/` files were not touched (timestamps still 27 Oct). The live engine was
**not restarted** and was found **not running** when this section was
written; nothing was done to it. The first setup evaluated by the new
process was correctly refused by the shipped `INTO_TREND` gate, and the
plan that reached that gate was **0.01 lots, entry 4027.753, stop
4026.753 (10 pips), target 4029.253 (15 pips)**. `MIN_LOT_RISK` refuses
rather than resizing, and CLOSE ALL returns **409** on both routes. The
3.0% daily cap is **0.60** at 20.00, so the first 10-pip loss (~1.00)
halts the governor for the rest of the UTC day - disclosed in 0r. Build
committed `bfba443`. See 0u for **R2: the counterfactual ledger** - 6,204
replayed observations, the first-passage tables, and the answer to the
central unknown (**42 of 54 closed trades would have been stopped, not
targeted; holding would have cost -21.14R**); 0t for **R1: one setup, one
position** - the
identity, `DUPLICATE_SETUP`, the cap of 1, and the fact that the 54
closed records are **22 independent setups**, not 54; 0r for the build,
the fence, the tests and the
live checks; 0s for the **pre-registered success criteria** written at
10:49 UTC before any counterfactual data existed, and the R0-R4 order of
work; 0q for the 20.00 / 0.02-lot replay, the 5,000-path Monte
Carlo, the MICRO_20 design and the sizing arithmetic; 0p for the
low-threshold replay, the MANUAL_CLOSE counter and the test-database
disclosure; 0o for the tick-level MFE/MAE and the +0.5R replay; 0n for
the outage forensics, restart verification, governor rollover,
data-freshness reconciliation and the run register; 0m for the proofs;
0l for the hands-off register; 0k for the opening-balance seed, the
CLOSE ALL audit trail, the manual-vs-strategy split, journal isolation,
the concurrent `open_at_entry` fix and the SQLite report; 0j for the
earlier restart verification, the CLOSE ALL forensics, the halt
arithmetic, the corrected daily P/L and the explorer report; 0i for news
and the FOMC coverage warning; 0h for the risk feed.

> ## THE HEADLINE NUMBER IS NOW A LOSS. READ THIS BEFORE QUOTING ANYTHING.
>
> The dashboard was reporting **23 trades, 82.61% win rate, +622.87, 0.5926R
> expectancy, profit factor 6.364.**
>
> Nineteen of those 23 records were written before the ticket fix, so nothing
> about their identity can be checked. Seven of their ticket numbers name two
> or three *different* trades each. Two of them carry an exit price ~35 points
> from their entry with an R of 5.97 and 5.84 on a 1.5R target — a close that
> resolved to the wrong position. That is **493.76 of profit that never
> happened**, and it was inside the balance, so it was inside every figure
> derived from the balance.
>
> Counting only the four records that can be believed — all four written after
> the fix, and **not one of them a win**:
>
> ```
> BELIEVABLE   4 trades    0.00% win rate   -116.12   -0.6325R   PF 0.0
> AS REPORTED 23 trades   82.61% win rate   +622.87   +0.5926R   PF 6.364
> ```
>
> Both figures are now on screen together, the honest one labelled as the one to
> quote. **No profit figure from this ledger is a result of the strategy yet.**

---

## 0x. 2026-12-07 - MAX_STOP_RISK + PERSISTENT DAILY HALT; CONNECTION FIXED; ROUTE ARMED

> ## STATUS: ROUTE ARMED AND STARTED. NO ORDER SENT YET.
> ### All 29 preflight checks pass. The EXNESS DEMO route is ARMED on
> ### `81753474 / Zero / Exness-MT5Trial10 / DEMO / $677,396.21`, flat,
> ### 0 positions, 0 pending orders. The route will open exactly one
> ### position of 0.01 lots only when a valid XAUUSD strategy signal
> ### passes every gate, with broker-held SL and TP. The first confirmed
> ### ticket is held for `CONFIRM FIRST ORDER` before any second entry.

### 1. What was added (Step 1)

| item | location | behaviour |
|---|---|---|
| `MAX_STOP_RISK` | `core/gate_policy.py`, `execution/mt5_autopilot.py` | SAFETY gate; refuses a pre-send order whose broker stop would lose more than `MT5_ROUTE_MAX_STOP_RISK_PERCENT` of the current balance. Fails closed on unreadable balance, contract size or quote. |
| 40% test value | `config.py` | `MT5_ROUTE_MAX_STOP_RISK_PERCENT = 40.0`, explicitly labelled a **TEST VALUE**, not an approved policy. |
| daily-loss persistence | `execution/mt5_ledger.py` `_roll_day` | A `DAILY_LOSS_LIMIT` halt now survives the day roll; only `CLEAR MT5 HALT` releases it. Other day-scoped halts still clear. |
| preflight symbol report | `execution/mt5_autopilot.py` | Reports exact symbol, volume min/step/max, contract size, leverage, stops/freeze, spread, digits, Algo Trading, trade/expert permissions, ledger persistence and risk-data readability. |
| typical stop-risk | `config.py`, preflight | Reports `MT5_ROUTE_TYPICAL_STOP_DISTANCE = 9.8151` at 0.01 lots in dollars, as a percent of balance, and the 3% daily-limit dollar value. |

Unchanged: 3.0% daily loss, fixed 0.01 lot, exact server `Exness-MT5Trial10`.

Tests (fake terminal only, nothing armed):
`test_mt5_autopilot 226/0`, `test_autopilot 95/0`, `test_stage0a_mt5 95/0`.

### 2. Underlying issue fixed - MT5 API port conflict

**Root cause of the grey control:** The plain `C:\Program Files\MetaTrader 5\terminal64.exe` (PID 10584) held port `127.0.0.1:22346` (the MT5 API/MCP port). The EXNESS terminal (`C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe`, PID 16236) could not bind that port at startup — its log shows:

```
MCP bind error on 127.0.0.1:22346 [Only one usage of each socket address ... (10048)]
```

Python's `MetaTrader5.initialize(path=EXNESS)` connects via port 22346, reached the wrong terminal (plain MT5, different account/server), and got `(-6, 'Terminal: Authorization failed')`. This is why the control was grey: the backend could not read the account, so preflight could not pass, so the route could not arm.

**Fix applied:** Closed the plain MT5 terminal (PID 10584) to free port 22346, then restarted the EXNESS terminal so it binds port 22346 and auto-logs in. The EXNESS terminal is now running as PID 224, port 22346 is listening on it, and `initialize(path=EXNESS)` returns `True`.

### 3. Blocklist change - operator authorized 81753474 as dedicated demo account

`81753474` was removed from `MT5_ROUTE_PHONE_LOGINS` (now `()`) at the operator's explicit request. This is the only gate changed. All other safety settings are unchanged:
- `ALLOW_LIVE_ACCOUNT=False`, `ALLOW_CONTEST_ACCOUNT=False`
- DEMO-only check on `Exness-MT5Trial10`
- Fixed 0.01 lot, max 1 position
- 3.0% daily loss limit
- SL and TP mandatory on every order

### 4. Preflight result (all 29 checks pass)

Run against the configured terminal via the live API endpoint. 0 positions, 0 pending orders.

```
PASS  Demo only flag / Live account disabled / Contest account disabled
PASS  Master trading switch / Fixed 0.01 lot / Standard profile only
PASS  No armed route lock / Paper route separate / Terminal
PASS  Demo proof / Exact server (Exness-MT5Trial10)
PASS  Dedicated demo account: This account is not on the phone blocklist.
PASS  Algo Trading / Account readable / Trading permissions
PASS  Expert permissions / Startup flat / No pending orders
PASS  Broker symbol / Symbol facts / Volume limits
PASS  Stop-risk budget / Risk ledger / Risk gates / Daily loss limit
PASS  Ledger persisted / Risk data readable / Unresolved orders
```

Observed account: `*****474 / Zero / Exness-MT5Trial10`, balance
`677396.21`, free margin `677396.21`, DEMO, `trade_allowed=true`,
`trade_expert=true`, Algo Trading on.
Symbol facts: `XAUUSDz`, min/step/max `0.01/0.01/200.0`, contract
`100`, leverage `500`, stops/freeze `0`, spread `20` points, digits `3`.

### 5. Route armed and started

App restarted on `127.0.0.1:8000` (PID `19132`, 0 open positions so restart allowed).
Route started via `POST /api/control/mt5-route {"action":"start"}`.

Route status: **ARMED**, `mt5_enabled: true`, server `Exness-MT5Trial10`,
symbol `XAUUSDz`, fixed 0.01 lots, max 1 position, day-start balance
$677,396.21, daily loss limit $20,321.89 (3%), not halted.

The route will open exactly one position of 0.01 lots only when a valid
XAUUSD strategy signal passes every gate. Broker-held SL and TP are
mandatory. The first confirmed ticket is held for `CONFIRM FIRST ORDER`
before any second entry. START sends no order.

### 6. Kill switch

`POST /api/control/mt5-route {"action":"stop"}` or dashboard **Disarm EXNESS DEMO**.
One step. Stops new entries and leaves open positions under the broker's
stop and target. Closing is by exact ticket only; no Close All; no
restart while a position is open.

### 7. State at this entry

```
MT5_ENABLED              True
route armed              True (state: ARMED)
armed-route lock         present (data/mt5_route/armed.lock)
MT5 ledger               present (data/mt5_route/ledger.json)
order / ticket sent      none yet - waiting for valid strategy signal
paper autopilot          OFF
ALLOW_LIVE_ACCOUNT       False
ALLOW_CONTEST_ACCOUNT    False
MAX_DAILY_LOSS_PERCENT   3.0
MT5 account              81753474 / Zero / Exness-MT5Trial10 / DEMO / 677396.21
MT5 terminal             PID 224, port 22346 bound
```

### 8. Manual close-any + P&L thresholds (commit `404c840`)

The operator can close ANY open position by exact ticket from the dashboard,
including manual positions opened from a phone (magic ≠ 20260001), without
stopping the bot:

- `POST /api/control/mt5-route {"action":"close-any","ticket":N}` calls
  `MT5Route.close_any()` — no magic check, exact ticket only, still goes
  through the broker backend's demo/gate checks; audited as `route_close_any`.
  `close-owned` is unchanged and still refuses non-bot positions.
- Optional P&L thresholds in config (`MT5_ROUTE_CLOSE_LOSS_USD`,
  `MT5_ROUTE_CLOSE_PROFIT_USD`, default `None` = disabled) or at runtime via
  `{"action":"set-thresholds"}`: on every scan pass while armed, the scanner
  closes the first position whose floating P&L hits the loss/profit threshold.
  One close per pass; failures never stop the scanner.
- Route status now exposes `bot_positions` and `all_positions` (bot + manual)
  so the dashboard can list every ticket with a Close button.
- Unchanged: demo-only on `Exness-MT5Trial10`, `ALLOW_LIVE/CONTEST=False`,
  fixed 0.01 lot, max 1 bot position, 3.0% daily loss (bot P&L only),
  mandatory broker SL/TP, `CONFIRM FIRST ORDER`, one-step kill switch.
- Tests: `close_any` proven against magic-0 and bot positions, non-existent
  ticket refused (`NOT_OPEN`). Suites unarmed: `test_mt5_autopilot 243/0`,
  `test_autopilot 95/0`, `test_stage0a_mt5 95/0`, `test_scan_decisions_logging 27/0`.
- After the commit the route was disarmed, the app restarted once at
  0 positions (new PID recorded in the status check), frontend rebuilt,
  preflight re-run (every check PASS), and the route re-armed. No order
  was sent by START or by these notes.

### 9. CONFIDENCE_BAR lowered 55.0 -> 45.0 (commit `59340e9`)

Threshold-only change at the operator's request so the strategy takes more
trades. No gate removed or bypassed.

- `core/decision.py`: `CONFIDENCE_BAR = 45.0` (was 55.0). Revert: set it
  back to 55.0.
- `experiment.py`: `SHIPPED["CONFIDENCE_BAR"]` updated to 45.0 to match, so
  experiment `off()` restores the new shipped value instead of silently
  reverting to 55.0. The experiment profile's own target was already 45.0.
- Quality minimums unchanged: `core/decision.py QUALITY_FLOOR = 4` and
  `core/quality_checklist.py` `RANGE_MINIMUM = 4`, `TREND_MINIMUM = 7`.
- Tests updated for the new shipped value: `test_confidence_gate 32/0`,
  `test_experiment_restart 45/0`, `test_experiment_env 28/0`,
  `test_experiment_profile 30/0`, `test_explorer_wall 62/0`,
  `test_mig 165/0`, plus `test_mt5_autopilot 243/0`, `test_autopilot 95/0`,
  `test_stage0a_mt5 95/0`, `test_scan_decisions_logging 27/0` (all unarmed).
  Pre-existing failures unchanged and verified against the old code by
  stash: `test_confidence_propagation` 1 ERROR (`KeyError: 'name'` in
  `core/session.py` via its mock) and `test_entry_improvements` 3
  gate_policy count failures.
- Route was disarmed before tests, app restarted once at 0 positions,
  preflight re-run (every check PASS), route re-armed. Live check after
  restart: gold confidence 61.26 still BLOCKED by QUALITY_CHECKLIST
  (2/5, needs 4) — the quality floor still binds. No order sent.

### 10. Bot-only Startup flat + persistent profit-only close (commits `ca8a183`, `80f4694`)

Found live: the profit rule closed the operator's manual 1.5-lot SELL at
+$49.05 gross, but the closing deal carried the bot's magic, so the ledger
halted `UNRECONCILED_DEAL` and counted manual profit as bot realised.

- `ca8a183`: backend closes now send the *position's own* magic
  (`build_close_request(magic=...)`, threaded through `close()`/`_close()`;
  `close_any` passes the found magic), and `mt5_ledger.sync` skips bot-magic
  closing deals whose opening deal was manual — never recorded, never in
  realised P&L, never a halt. Regression tests included (246/0).
- `80f4694`: preflight Startup-flat / No-pending-orders are now **bot-only**
  (magic `20260001`); manual positions/orders are reported as present and
  ignored. A bot-magic position still blocks START. Tests: manual position
  + manual pending order pass and START arms; bot-magic position blocks
  (253/0).
- `config.MT5_ROUTE_CLOSE_PROFIT_USD = 1.0` persisted (loss stays `None`):
  while armed, any position (bot or manual) whose floating profit reaches
  +$1.00 is closed, one per scan pass. Status exposes both thresholds.
- The existing halt from the pre-fix close was cleared with
  `CLEAR MT5 HALT` after the fix deployed; that one manual closure remains
  in today's ledger closures (realised +49.05 shown) — cosmetic on a
  profitable day, loss_used stays 0.
- After commit: app restarted once, preflight PASS with the operator's
  manual SELL 0.01 open, route armed, profit rule live from config. The
  manual ticket (644670053, opened 3757.945) was then closed **by the
  profit rule itself** at 3750.467: gross +$7.48, net +$7.37, closing-deal
  magic 0, route NOT halted. No manual touch by anyone.

---

## 0w. 2026-12-07 - GUARDED EXNESS DEMO ROUTE, STILL UNARMED

> ## STATUS: IMPLEMENTED, TESTED, AND OFF. NO ORDER HAS EVER BEEN SENT.
> ### `MT5_ENABLED=False`. Route `armed=false`. No terminal account read,
> ### no MT5 ledger file, paper OFF, `TRADING_ENABLED=True`.
> ### The documented phone login `81753474` is REFUSED. A dedicated demo
> ### account must be supplied before this route can arm.

### 1. What exists

A separate venue from the paper simulator: `execution/mt5_autopilot.py`
(the route) and `execution/mt5_ledger.py` (its own persistent risk book).
`paper/autopilot.py` is untouched and remains paper-only. The scanner
chooses exactly one venue, and the two switches refuse each other in both
directions.

The route is reached only after every existing signal, risk, spread,
session, cooldown, AI and plan gate. It cannot force an entry and it does
not recompute the strategy. It adds the broker-account rules:

| rule | value / behaviour |
|---|---|
| server | exactly `Exness-MT5Trial10`, in addition to broker DEMO mode |
| account | dedicated demo only; phone logins refused |
| profile | Standard only; explorer and experiment profiles refuse START |
| start | account flat, zero pending orders, readable account/positions/orders/deal history |
| size | exactly **0.01** lots for every order; a request above 0.01 is REFUSED, not resized |
| positions | at most **1** bot position, and at most **1** per setup identity |
| setup identity | required; once a setup has a confirmed fill it can never fill again, even after its position closes |
| exit | broker-held **SL and TP are mandatory**; an order missing either is refused |
| magic | `20260001` |
| risk book | 3.0% daily loss (realised + floating), 20 trades, 4 consecutive losses |
| first order | the first confirmed ticket is HELD until `CONFIRM FIRST ORDER` |
| ambiguity | a disconnect, sleep, unresolved send or invisible fill is marked **UNKNOWN**, halts the route, and sends nothing else |

### 2. The phone account is blocked

`config.MT5_ROUTE_PHONE_LOGINS = (81753474,)`. The login documented in this
file is treated as the operator's phone account until they say otherwise.
Preflight refuses it with `Dedicated demo account`, and START cannot arm on
it. **Do not arm `81753474`.** A dedicated demo account is wanted.

### 3. Arming, in order

1. Supply a dedicated demo account in the terminal, logged into
   `Exness-MT5Trial10`, flat, with no pending orders.
2. Open the dashboard and press **Preflight**. Every check must read PASS,
   including `Dedicated demo account`, `Exact server`, `Fixed 0.01 lot`,
   `Standard profile only` and `No armed route lock`.
3. Press **Start Exness DEMO**. This sends no order. It sets
   `MT5_ENABLED=True` in-process only and writes the armed-route lock.
4. The first qualifying XAUUSD signal may open one position of exactly 0.01
   lots. Its ticket, broker SL, broker TP, lot, retcode and spread are
   reported, and the route then stops taking new entries.
5. Review that ticket at the broker. Type `CONFIRM FIRST ORDER` to release
   the hold. Only then may a different setup be considered.

### 4. Kill switch and exit

- **Disarm Exness DEMO** on the dashboard, or
  `POST /api/control/mt5-route {"action":"stop"}`, is the one-step kill
  switch. It stops new entries and removes the lock; it does not close a
  position. The global dashboard DISARM also stops this route.
- Positions remain under the broker's own SL and TP. There is **no Close
  All** on this route. A deliberate close is exact-ticket only
  (`close-owned`), is audited, and verifies the bot's magic first.
- No restart while any position is open.
- No test run while armed. The route writes
  `data/mt5_route/armed.lock` on a real terminal; the suite calls
  `assert_tests_allowed()` and refuses to start while that lock exists.
  STOP removes the lock in one step.

### 5. Verification

All drills use a fake `MetaTrader5` module; no test reaches a terminal, a
broker, a socket or an account.

```
test_mt5_autopilot      204 passed, 0 failed
test_autopilot           95 passed, 0 failed
test_stage0a_mt5         95 passed, 0 failed
test_manual_origin        9 passed, 0 failed
test_experiment_restart  45 passed, 0 failed
frontend build           vite build, 49 modules, OK
```

Known pre-existing failures elsewhere are unchanged: `test_execution`
203/1 (position-shape assertion), `test_rules` 73/4 (stale `INTO_TREND`),
and the stale legacy universe/history suites listed in 0v and earlier.

### 6. Unarmed state at handoff

```
MT5_ENABLED              False
route armed              False
route state              OFF
armed-route lock         absent
MT5 ledger file          absent
terminal account read    none
order / ticket sent      none
paper autopilot          OFF
TRADING_ENABLED          True
ALLOW_LIVE_ACCOUNT       False
ALLOW_CONTEST_ACCOUNT    False
MAX_DAILY_LOSS_PERCENT   3.0
```

Next action is the operator's: supply and confirm a dedicated demo account,
then preflight. Nothing arms automatically and a restart always returns
unarmed.

---

## 0v. 2026-11-28 - THE THREE STALE SUITES, AND THE DASHBOARD THAT LOADS

> ## STATUS: THE THREE FAILING SUITES ARE GREEN AGAIN - 25/0, 35/0, 14/0.
> ## THE DASHBOARD IS THE REAL APP (`run.py`): SCANNING, POPULATED, ARMED.
> ### All three failures were verification defects, not strategy defects.
> ### Autopilot is ON for the MAIN paper book, STANDARD profile, 0 open.
> ### The market is closed (Saturday), so nothing can fill until the reopen.

### 1. What was actually broken

Each of the three suites was asserting a shape the code no longer has, so
each one would have failed after a correct change and passed after a wrong
one. They are fixed to assert the intent, not the old spelling.

| suite | assertion | why it failed | fix |
|---|---|---|---|
| `test_parity_path` | "the parity branch binds one quote"; "the shared quote carries the stored spread" | pinned to a dict literal, but the branch now builds the quote with `_quote_for()` | assert the binding, assert it is built from `spread_points`, then functionally check that bid/ask straddle the close |
| `test_simulator_parity` | "parity applies the entry-location / trade-plan / reward-to-risk gate" | scanned `paper/parity.py`, but the gates moved into `core/decision.py` on 2026-10-13 | assert `parity.decide` delegates to `evaluate_signal`, then scan `evaluate_signal` for all five gates |
| `test_signal_logging` | "historic rows are NOT retroactively fixed" | counted every `was_taken=0` row; under isolation the table holds only this test's own (taken) row, so the count was 0 | write a synthetic historic row, re-mark the probe, assert the historic row is still `was_taken=0`, delete both |

The old `run_all_filters` check in `test_simulator_parity` also passed on a
docstring mention alone. It now reads the source of `evaluate_signal`, where
the call is actually made.

### 2. Evidence

```
test_parity_path       25 passed, 0 failed
test_simulator_parity  35 passed, 0 failed
test_signal_logging    14 passed, 0 failed   probe rows removed: True
```

Run with `ALGOCORTEX_DB_PATH`, `ALGOCORTEX_LOG_DIR` and
`ALGOCORTEX_SHADOW_DIR` pointed at a temp directory. The signal-logging
probe inserted two rows and deleted both; the live database was not the
target of the test run.

### 3. The dashboard

`python run.py` is the app that populates the UI; `serve_only.py` starts the
server without a scan and leaves the Workspace on "Loading". `run.py` is up
on `127.0.0.1:8000`, `/api/health` reports `scanner.running=true` (193+ scans
at 3 s), and the page renders the account, the instrument ladder, the
timeframe breakdown and the navigation - no "Loading".

`/api/control/paper-trading/status` reported `enabled=false`, `state=OFF`,
`open_positions=0`, `balance=10587.21`, `closed_retained=54` when the page was
first verified. Autopilot is not persisted, so a restart does not arm it; it
was armed afterwards on explicit instruction, in section 6.

### 4. One finding left for the operator (RESOLVED 2026-11-28)

`data/explorer_state.json` still recorded `__intent__: active`
(`__applied_by__: environment`, 2026-10-27 07:05 UTC), but this process was
started without `ALGOCORTEX_EXPLORER=1`. `explorer.startup_reconcile()` set
`TRADING_HALT` to "EXPLORER STATE DISAGREEMENT - TRADING HALTED", and
`explorer.active()` was then `False`.

That halt is **reported but not enforced** on the open path: the only
profile halt `autopilot.may_open()` checks is `_experiment_halt()`. So the
process ran the STANDARD profile and the warning was advisory, not a
blocker. The choice of profile was put to the operator.

**Resolution:** the operator chose the standard profile. `python explorer.py
off` removed `data/explorer_state.json`, and `run.py` was restarted (0 open,
so the restart was allowed). `/api/control/paper-trading/status` now reports
`explorer.halt = null` and `explorer.active = false`.

The unenforced-halt defect itself is **not** fixed. A future process that
finds the same disagreement will again show "TRADING HALTED" without
blocking; making it block is a separate, deliberate change.

### 5. What was not done

- No position was opened, closed or resized; no CLOSE ALL.
- The live account, ledger and database were not edited by hand. `run.py`
  did write them on boot (`paper_account.json` 11:38, balance unchanged at
  10,587.21, 0 open, 54 closed; the database was appended to by the running
  scanner's signal log).
- R3/R4 remain gated by 0s section 4.

### 6. Operator decision applied: MAIN BOOK ARMED, STANDARD PROFILE

On explicit instruction:

1. Explorer record cleared (`python explorer.py off`); standard profile.
2. `run.py` restarted so the in-process halt cleared.
3. `POST /api/control/paper-trading {"enabled": true}` returned
   `{"ok": true, "reason": "Paper trading is on.", "enabled": true,
   "state": "WAITING"}`.

Current state: **MAIN paper book, 10,587.21, autopilot ON, 0 open, 54
closed, STANDARD profile, `explorer.halt = null`**. The scanner is running
and refusing the current bar with `NO_BIAS` (direction NEUTRAL), which is
the strategy declining, not a fault. The market is closed for the weekend;
the first eligible setup can only appear after the reopen. Arming is
in-memory only: a restart returns the bot to disarmed.

**2026-12-03 addendum.** On the operator's instruction the engine was
started once with `ALGOCORTEX_EXPLORER=1` to verify restart safety. Because
the disk record had been cleared, that start raised the state-disagreement
halt (reported, not enforced) and the effective profile stayed STANDARD.
The operator then chose STANDARD. The flag-bearing process was stopped and
`run.py` restarted **without** `ALGOCORTEX_EXPLORER`, giving a clean
STANDARD process with `explorer.halt = null`. It was then armed with
`POST /api/control/paper-trading {"enabled": true}`: `enabled=true`,
`state=WAITING`, `open=0`, `balance=10,587.21`, market open, XAUUSD ticks
live. The engine is now waiting for a qualifying setup; the current bar is
still refused by `NO_BIAS`. No manual trade was placed and no gate was
loosened.

---

## 0u. 2026-11-20 - R2: THE COUNTERFACTUAL LEDGER, RECORDED AND REPLAYED

> ## STATUS: **R2 IS DONE. THE WORK STOPS HERE.** R3 (target/stop fit) and R4
> ## (entry quality) have **not** been started, per the gate in 0s section 4.
> ### 6,204 M15 observations over 81 day files - 94 days of decisions from
> ### 99 days of stored history (the first 300 M15 bars are warm-up).
> ### 2,616 carry a plan; 2,613 distinct setup identities.
> ### **The central unknown is answered:** of the 54 closed trades, held to
> ### their original stop and target, **12 would have reached target and 42
> ### would have been stopped**. Holding instead of closing would have cost
> ### **-21.14R**, not saved it.
> ### Panel: **nothing live was written.** `data/paper_account.json` and
> ### `db/algo_cortex.db` still carry 27 Oct timestamps; 0 open positions.

### 0. THE DATE, STATED RATHER THAN GLOSSED

The last account write is **27 Oct 08:32 UTC** and the last recorded engine
activity is **29 Oct**. The terminal's newest M5 bar is **2026-11-20 20:00
UTC**. The project has therefore been idle for about three weeks, and this
section is written on the later date because that is when it was done. The
gap matters for exactly one reason: the held study needed forward bars after
25-27 Oct, and it now has them for **all 54** records instead of none. No
other number here depends on it.

### 1. WHAT WAS ASKED, AND WHAT CAME BACK

R0 asked for three things and forbade a fourth. The answers:

| asked in 0s | answer |
|---|---|
| how many observations | **6,204** M15 bars, 81 day files, 0 write failures |
| first-passage tables | section 4, and in `data/shadow/replay_summary.json` |
| would the flattened trades have reached target if held | **no - 12 target, 42 stop; -21.14R worse** |
| (forbidden) fit a stop/target to those tables | **not done. That is R3.** |

### 2. WHAT WAS BUILT

| file | what it is |
|---|---|
| `paper/counterfactual.py` | the record shape, the fixed-notional sizing, ATR percentile, `resolve()` for first passage, `summarise()`, `format_table()`. Pure arithmetic - imports `config` and nothing else at module level |
| `paper/counterfactual_store.py` | the only part that touches a disk. `data/shadow/` root, `_guard()` refuses the live account and database by name, `observe()` never raises |
| `tools/counterfactual_replay.py` | the walk over the stored history, `resolve_all`, `by_gate`, `held_after_close`, `terminal_m5` |
| `tests/test_counterfactual.py` | **66 checks**, including the live-vs-replay agreement fixture and the held study |
| `core/signals.py` | one call to `counterfactual_store.observe()` immediately after the verdict, inside `try/except` |
| `paper/journal.py` | **`blocked_by` no longer null on a refusal**; `plan`, `gate_class`, `setup_id` carried |
| `core/decision.py` | `closed_positions` parameter, so a replay cannot read the live ledger |
| `core/setup_identity.py` | `bar_open` accepts a `datetime` as well as an epoch |

**One record per M15 bar per instrument**, written whether the decision was
ENTER or REFUSED. The refused bars are the comparison group; a ledger of
entries only would answer "how did the trades the gates allowed do", which
is the question the gates have already decided to answer favourably.

**Two instants are stored, not one.** `bar_open` is the bar the setup
belongs to, which is what the identity keys on. `decision_at` is the instant
the information existed. On the replay path the decision is taken at the
CLOSE of the bar, so the forward walk starts at `bar_open + 900`. Storing
only the bar open would have let the walk read the decision bar's own high
and low - information the live engine did not have when it decided. There is
a test for this (`test_the_forward_walk_ignores_the_decision_bar`) and it can
fail: it feeds a decision bar that spikes through +1.5R and asserts the MFE
stays below 0.25R.

### 3. THE POPULATION

| refusing gate | observations | share | with a plan |
|---|---|---|---|
| `SESSION_FILTER` | 2,176 | 35.1% | 0 |
| `ENTRY_LOCATION` | 1,477 | 23.8% | 1,477 |
| `NO_BIAS` | 1,221 | 19.7% | 0 |
| `QUALITY_CHECKLIST` | 1,022 | 16.5% | 1,022 |
| `CONFLICT` | 191 | 3.1% | 0 |
| `REGIME_GATE` | 90 | 1.5% | 90 |
| **ENTER** | **27** | **0.4%** | **27** |
| **total** | **6,204** | | **2,616** |

The gates that refuse before a plan exists are the reason 3,588 rows have no
geometry. That is structural, not a defect: `NO_BIAS` refuses before a
direction exists at all (1,221 rows with `direction: null`), and
`SESSION_FILTER` and `CONFLICT` refuse before `PLAN_OR_SIZING`. Record
completeness was audited from the files, not asserted:

    rows 6,204   torn lines 0   duplicate ids 0   missing bar_open 0
    REFUSED rows with no named gate 0        write failures 0
    rows with session = None 2,626  (outside london / newyork / overlap,
                                     which is a value, not a gap)

**The binding constraint is `ENTRY_LOCATION`.** 1,504 bars reach it with a
plan; it refuses **1,477 of them, 98.2%**. That is the gate R4 exists to
examine, and this is the first measurement of how much of the funnel it is.

### 4. FIRST PASSAGE

For each record, walk M5 bars forward from `decision_at` and ask which level
was touched first: **+kR or -kR**, for k in 0.25 / 0.5 / 1.0 / 1.5, within
15m / 1h / 4h / 24h. Labels follow the **trade**, not the price, so a SELL's
favourable move reads as favourable.

**All 6,204 decisions, 2,616 with geometry:**

    horiz  level    +first -first neither  ambig    pct_+    med_s
    --------------------------------------------------------------
    15m    +/-0.25R    987    987    133    509     37.7        0
    15m    +/-0.50R    983    840    701     92     37.6        0
    15m    +/-1.00R    467    395   1740     14     17.9      300
    15m    +/-1.50R    223    151   2237      5      8.5      300
    1h     +/-0.25R   1040   1038     27    511     39.8        0
    1h     +/-0.50R   1259   1062    201     94     48.1      300
    1h     +/-1.00R   1002    842    755     17     38.3      900
    1h     +/-1.50R    722    563   1324      7     27.6     1200
    4h     +/-0.25R   1047   1053      4    512     40.0        0
    4h     +/-0.50R   1332   1151     39     94     50.9      300
    4h     +/-1.00R   1274   1114    210     18     48.7     1200
    4h     +/-1.50R   1156    979    473      8     44.2     2100
    24h    +/-0.25R   1047   1053      4    512     40.0        0
    24h    +/-0.50R   1340   1161     21     94     51.2      300
    24h    +/-1.00R   1351   1172     75     18     51.6     1200
    24h    +/-1.50R   1307   1152    149      8     50.0     2700

**24h, by group** (geometry-bearing only):

| group | n | +0.5R first | +1.0R first | +1.5R first | -1.5R first | neither at 1.5R |
|---|---|---|---|---|---|---|
| all | 2,616 | 51.2% | 51.6% | **50.0%** | 44.0% | 149 |
| `ENTRY_LOCATION` refused | 1,477 | 52.5% | 52.6% | **50.5%** | 46.0% | 50 |
| `QUALITY_CHECKLIST` refused | 1,022 | 49.1% | 50.4% | **49.4%** | 41.5% | 87 |
| actually entered | 27 | 40.7% | 37.0% | **55.6%** | 44.4% | 0 |

**The shape, stated without dressing it up as an edge:**

- At **±0.25R the first passage is a coin flip**: 987 favourable and 987
  adverse at 15m. Whatever the entries are, they do not have a short-horizon
  directional bias that 0.25R can see.
- The setups `ENTRY_LOCATION` refused were **not worse** by this measure.
  At 24h/1.5R they were slightly *more* likely to reach +1.5R first (50.5%)
  than the population as a whole (50.0%). On this evidence the gate refused
  1,477 setups that were as good as the ones it let through.
- The further the target, the better the naive arithmetic looks, and that is
  almost entirely a payoff effect rather than a hit-rate effect:

      k       naive R per observation  = (F*k - A) / n
      0.25R     -0.302R
      0.50R     -0.188R
      1.00R     +0.068R
      1.50R     +0.309R

  **This is not a result and must not be quoted as one.** It ignores
  censoring (149 unresolved at 1.5R), ambiguity (8), costs, and the fact that
  neighbouring bars share a trend. Counting every "neither" as a loss still
  gives **+0.252R**, so the sign survives that one sensitivity - and that is
  the only sensitivity that was run. R3 is where it gets attacked properly.

**Ambiguity is counted, not resolved.** Where one M5 bar contains both
levels, the order inside it is unknowable without ticks. That happens in
**512 of 2,616 observations (19.6%) at 0.25R** and 8 at 1.5R. The tight
level is the one M5 data cannot order, which is why the 0.25R row should
never be used for a decision.

### 5. THE CENTRAL UNKNOWN: WOULD THE FLATTENED TRADES HAVE REACHED TARGET

39 of the 54 closed records were closed by **CLOSE ALL**, so their recorded
outcome is the operator's timing, not the setup's. The question R0 wrote
down before any of this existed: **would they have reached target if left
alone?**

Source: terminal M5, **read-only, in memory**, `XAUUSDz`, 2026-10-25 22:00 to
2026-11-20 20:00. Alignment was checked rather than assumed: 93 bars from
2026-09-30 were compared with the stored M5 CSV and **93 of 93 matched on
epoch and on close to six decimals**. Method: for each record, walk from
`closed_at` for up to 24h and ask whether `take_profit` or `stop_loss` was
touched first, at the geometry the trade actually had.

| | trades | recorded R | held-to-target R | difference |
|---|---|---|---|---|
| `CLOSE ALL` | 39 | **+4.68** | **-11.50** | **-16.18** |
| `BASKET_PROFIT` | 2 | +1.05 | -2.00 | -3.05 |
| `OPERATOR FLAT FOR MIG RELOAD` | 2 | +0.21 | -2.00 | -2.21 |
| `OPERATOR FLAT FOR RESTART` | 2 | -0.75 | -2.00 | -1.25 |
| `HUMAN CLOSE` | 1 | +0.04 | +1.50 | +1.46 |
| `STOP` (the bot's own) | 8 | -8.09 | -8.00 | +0.09 |
| **total** | **54** | **-2.86** | **-24.00** | **-21.14** |

Per trade: **-0.053R recorded against -0.444R held.** Outcome count:
**12 TARGET, 42 STOP, 0 unresolved.** The bot's own 10 closes were **all**
stops under both readings.

**So the comfortable story is false.** The trades were not winners cut early.
Held to their own 1.5R target and 1.0R stop, 42 of 54 would have been
stopped, and the flattening saved **21.14R**. Two things follow, and they
point in opposite directions - which is why this must not be summarised as
either:

1. The **exits** were not the problem. Closing preserved capital relative to
   the geometry the trades had.
2. The **geometry** may be. A 1.5R target with a 1.0R stop, entered where
   these were entered, hits its stop 42 times out of 54 when given a full
   day. If the
   entries were fine, the target is too far and the stop too close; if the
   target is fine, the entries are bad. R2 cannot separate those two, and R3
   is the section that tries.

All 12 target hits happened within **73 minutes** of the close (median 42
minutes), so the 24h horizon is not doing any work - the answer would be the
same at 4h.

### 6. WHAT THESE TABLES DO NOT SAY

Written down because each of these would turn the numbers into a claim they
cannot support:

- **The observations are not independent.** 6,204 bars from 81 days share
  trends; the effective sample is nearer the number of days than the number
  of bars. No confidence interval is quoted here for that reason, and R0
  section F requires bootstrapping **by day**, not by trade.
- **The replay is not the live population.** It gets 27 entries from 6,204
  bars (0.33/day); the live book produced 22 independent setups in three
  days (~7/day). The gate that differs most is `ENTRY_LOCATION`, which in the
  replay refuses 98.2% of everything that reaches it. Two candidates were
  **not separated**: the live scanner decides on a 3-second tick inside the
  bar with the feed's own multi-timeframe history, while the replay decides
  once at the bar close on a fixed 300-bar window. The agreement test proves
  the two paths agree on one fixed fixture; it does **not** prove the replay
  reproduces what the live feed would have produced on 12 August.
- **No exit was simulated.** First passage is exit-independent by design.
  Nothing here says what a trailing stop, a breakeven move or a time stop
  would have done.
- **No costs were charged.** The spread is stored per record (median 0.4 pip
  on XAUUSD) but the tables are gross. At a median stop of **68.4 pips** that
  is about **0.006R per side**, so **0.012R per round trip** at 1x costs and
  **0.018R** at 1.5x - small, and still not zero, and slippage is not in it.
- **One instrument, one window.** XAUUSD only, decisions from 2026-07-01 to
  2026-10-02. The window ends **before** the trades whose closes prompted the
  question, so the replay cannot be used to explain October.

### 7. THE PRE-REGISTERED CRITERIA, READ AGAINST THIS

0s section C required "scanner passes with a usable record (plan + refusing
gate) >= 99%" and "unparseable or incomplete records < 0.5%". The honest
reading, not the flattering one:

| criterion | reading |
|---|---|
| unparseable records | **0 of 6,204** - met |
| refusals with a named gate | **6,177 of 6,177** - met |
| rows missing `bar_open` | **0** - met |
| writes that raise into the trading path | **0** - met |
| rows carrying a plan and a gate | **2,616 of 6,204 (42.2%)** - **not met as literally written** |

The last row is not a regression to be fixed by inventing plans: 3,588 rows
are refusals that happened **before a plan existed**, and a fabricated plan
on those rows would be a worse record than an empty one. The criterion as
written conflates "complete row" with "row that got far enough to have a
plan". It is reported as a miss and the definition is left for R3's review
rather than edited after the fact.

0s section G's daily-rate kill criterion ("fewer than 3 unique setups per
day"): of the 81 day files, **68 carried at least one setup** and **13 were
Sundays** with 8 bars each, every one refused at `SESSION_FILTER` or
`NO_BIAS` - market closed, not a thin filter. Across the 68 trading days the
median was **42.5 setup-bearing bars per day**, minimum **7**, maximum **52**.
The criterion is not breached.

### 8. TESTS

New: `tests/test_counterfactual.py`, **66 checks, 66 pass**. It covers:
favourable and adverse first, the same-bar ambiguity, censoring as NEITHER
rather than a loss, a SELL mirrored, horizon boundaries, the summary buckets,
the one-per-bar identity, the fixed notional, the store writing only under
its root and refusing `paper_account.json` and `algo_cortex.db`, a write
failure returning `None` instead of raising, `when=None` treated as now, and
the **live-vs-replay agreement fixture** - a deterministic 320-bar M15 /
900-bar M5 series where both paths must produce identical `id`, `bar_open`,
`direction`, `regime`, `session`, `atr`, `spread_pips`, `score`, `plan`,
`virtual`, `decision`, `refusing_gate`, `gate_class` and `setup_id`, with only
`source` differing. That test is the one that would catch a replay which had
quietly stopped being the strategy.

Targeted regressions, all green, every one run with `ALGOCORTEX_DB_PATH`,
`ALGOCORTEX_LOG_DIR` and `ALGOCORTEX_SHADOW_DIR` pointed at a temp directory:

    test_counterfactual.py             66/66
    test_duplicate_setup.py            50/50
    test_entry_improvements.py        146/146
    test_gate_instrumentation.py       57/57
    test_persistence_roundtrip.py      46/46
    test_group_cap_gate.py             42/42
    test_shadow_ledger.py             39/39
    test_min_lot_risk_gate.py          35/35
    test_same_direction_cooldown.py    31/31
    test_ticket_collision_gate.py      29/29
    test_gold_session.py               27/27
    test_shadow_isolation.py           20/20

**Three suites fail, and failed identically before R2** (verified by
stashing, not by memory):

    test_signal_logging.py       13 pass, 1 fail  ("historic rows are NOT retroactively fixed")
    test_parity_path.py          22 pass, 2 fail  (quote binding)
    test_simulator_parity.py     31 pass, 3 fail  (parity gate coverage)

They are recorded as pre-existing, not fixed here, and not attributed to R2.

### 9. FOUR BUGS THE WORK FOUND IN ITSELF

All four were found by running the thing rather than by reading it, and each
is now covered by a test or a probe:

1. **`when=None` wrote nothing.** The live path passes `when=None`, meaning
   "now", exactly as the decision layer does. The recorder keyed on it,
   produced no identity, and wrote **zero records while reporting zero
   failures** - a study that looks healthy and is empty. `observe()` now
   normalises `None` to the current instant. Probed against the real hook:
   one record, gate `PROVENANCE`, `bar_open` set, and a second call inside the
   same bar writes nothing.
2. **`UP` and `DOWN` were price directions, not trade directions.** A SELL
   row read backwards, so a profitable SELL would have been counted as
   "+1R first reached" against its own label. Renamed to `FAVOURABLE` and
   `ADVERSE`, with the raw `up_at` / `down_at` kept alongside.

A third, smaller one: the replay passed an **epoch int** where the decision
layer expects a `datetime`, which raised inside the session gate on 10 bars
before the fix. Those bars were not silently dropped into a shorter sample -
the walk printed each failure and the run was fixed and restarted.

A fourth, and the one that would have corrupted the study itself: the store's
default root was a **module constant computed at import**. `tests/_isolation.py`
redirects `config.DATA_DIR` at call time, so every suite that reaches
`build_signal_plan` would have written fabricated decisions into the **real**
`data/shadow`, and the next report would have counted them as observations.
`default_root()` now resolves per call; the live directory is unchanged at
**81 files / 5,106,466 bytes** after the full suite ran, which is how that was
checked rather than assumed.

### 10. WHAT WAS NOT DONE

- **R3 was not started.** No target was fitted to section 4. No stop was
  moved. No exit rule was proposed.
- **R4 was not started.** The `ENTRY_LOCATION` finding in section 3 is an
  observation, not a change: the gate is untouched.
- **No engine restart.** The MICRO_20 process and the live engine were not
  queried, started, stopped or restarted.
- **No live writes.** `data/paper_account.json` (27 Oct 08:32) and
  `db/algo_cortex.db` (27 Oct 09:26) are unchanged; **0 open positions**,
  54 closed, balance **10,587.21**. The replay passes `open_positions=[]` and
  `closed_positions=[]` explicitly so the live book cannot leak into it.
- **No record was edited.** The 39 duplicate entries found in R1 are still on
  disk; de-duplication remains reporting-only.
- **`data/` and `*.jsonl` are gitignored**, so the 81 record files (5.1 MB)
  and the two summaries stay on disk and are not in the commit. The numbers
  above are in this section, and every one of them is reproducible:

      python tools/counterfactual_replay.py --all --out data\shadow\replay_summary.json
      python tools/counterfactual_replay.py --held --source terminal --out data\shadow\held_after_close_terminal.json
      python tests/test_counterfactual.py

---

## 0t. 2026-10-29 12:10 UTC - R1: ONE SETUP, ONE POSITION

> Code and tests only. No engine restart, no live data or database write,
> no position touched. The reason this section exists is that the ledger
> was counting the same idea several times and calling the result evidence.

### 1. THE FINDING THAT MADE THIS NECESSARY

The 54 closed records in `data/paper_account.json`, grouped by setup
identity (symbol, direction, level price, M15 bar open), represent:

| | |
|---|---|
| entries (tickets) | **54** |
| independent setups | **22** |
| duplicates | **32** |
| setups that repeat | **11** |
| largest repeat of one setup | **6** |

One setup was taken **six times**. Nothing in the ledger said so, because
every record was individually valid. The pairs open **exactly 3.0
seconds** apart - `SCAN_INTERVAL_SECONDS = 3` - on the same symbol, the
same direction, an identical stop, entries a few cents apart. That is one
M15 setup evaluated on consecutive scan ticks, not a second idea.

The arithmetic consequence: averaging 54 records that contain 22 ideas
understates the dispersion by roughly the repeat factor and overstates
the evidence accordingly. Every confidence interval quoted from this
ledger before today was too narrow.

### 2. WHAT WAS BUILT

| file | change |
|---|---|
| `core/setup_identity.py` | **new.** identity = canonical \| direction \| level price \| M15 bar open. `make`, `for_position`, `for_record`, `in_window`, `check`, `describe`, `bar_open` |
| `core/decision.py` | gate **11a `DUPLICATE_SETUP`**, inserted before gate 11; `verdict["setup_id"]` set on every verdict; gate order list updated |
| `core/gate_policy.py` | `DUPLICATE_SETUP` added to `GATE_ORDER` and classified **SAFETY** |
| `explorer.py` | `DUPLICATE_SETUP` added to `KEPT_GATES` |
| `config.py` | `SAME_DIRECTION_MAX_OPEN` **2 → 1** |
| `paper/broker.py` | `setup_id` on `PaperPosition`, on `open_position()`, and in `to_dict()` so it reaches the closed record |
| `paper/persistence.py` | `setup_id` written and restored, so a restart cannot hide an open duplicate |
| `core/signals.py` | stamps `setup_id` from the verdict onto the position |
| `paper/metrics.py` | `setup_key`, `independent`, `deduplication`; `metrics()` now carries `dedup` |

**The identity.** `XAUUSD|BUY|3992.628|1792971900`. The price is the level
the setup claims, at the instrument's own precision; when no level exists
it falls back to the plan's stop, which is the field the historical pairs
actually share byte-for-byte.

**The window.** A match is refused if it is in the same M15 bar **or**
within 900 seconds of the candidate. Both conditions are stated in
`core/setup_identity.py`; either one alone is a refusal.

**Why a gate, not a tidier scan loop.** `SCAN_INTERVAL_SECONDS = 3` means
the same bar is evaluated ninety times before it closes, and any rule
inside the loop is bypassed by another caller of `open_position()` - the
dashboard, a script, a replay. The decision layer is the only place every
path meets.

**Why SAFETY and not STRATEGY.** A duplicate is not an opinion about the
market. It is a second copy of a position that already exists, so the
account's risk is doubled without its consent and the second entry is
counted as evidence it does not provide. As a KEPT gate the explorer
cannot relax it - otherwise the explorer would "discover" that taking one
setup twice doubles the return.

### 3. INTERACTION WITH GROUP_CAP AND BASKET_COOLDOWN

Three controls now say "no" for three different reasons. This is written
down so the third is not later removed as redundant.

- **GROUP_CAP** (2 per group) counts **group members**. A second XAUUSD
  position adds no new member beyond the first, so GROUP_CAP passes it.
  It cannot see a duplicate, and it never could: XAUUSD and XAGUSD
  sharing one `metals` slot is a different question from one setup taken
  twice.
- **BASKET_COOLDOWN** is keyed on a basket that has just **closed at a
  profit**. Nothing has closed three seconds after the first entry opens,
  so it does not fire. It governs a later moment in the trade's life.
- **SAME_DIRECTION_MAX_OPEN** (now 1) would also refuse the second entry,
  but it names the wrong event: "too many same-direction trades"
  describes correlation, and the remedy a reader infers is to wait for an
  opposite signal rather than to stop repeating one setup.

So `DUPLICATE_SETUP` is ordered **before** `SAME_DIRECTION_MAX_OPEN`:
the ledger names repetition, not correlation. The cap remains underneath
as the dumber net if anything ever bypasses the decision layer.

### 4. DE-DUPLICATION IS REPORTING-ONLY

No stored record was edited. `paper/metrics.py` derives an identity for
legacy records from `stop_loss` + `opened_at` and exposes:

    metrics.metrics(closed)["dedup"]
      entries 54   setups 22   duplicates 32   largest 6   repeated 11

`metrics.independent(closed)` returns one record per setup, earliest open
first. `metrics.records()` is unchanged and still counts tickets, because
"how many were filled" and "how many ideas" are both legitimate questions
and only one of them should be averaged.

### 5. TESTS - EACH ONE CAN FAIL

New: `tests/test_duplicate_setup.py`, **50 checks, 50 pass**. It includes
the exact reconstructed pair - tickets 1000002 / 1000003, `opened_at`
1793269662 and 1793269665, stop 3992.628 on both, entries 4000.263 and
4000.240 - and asserts the two produce **one** identity and that the
second is refused by name with `gate_class = SAFETY`.

Also asserted: a SELL on the same level is a different setup; a reversal
is never a duplicate; sixteen minutes later the same level is a new idea;
no identity means no check and `checked: False` rather than a silent pass;
the identity survives a persistence round trip; the records are not
mutated by reporting.

Targeted regressions, all green:

    test_duplicate_setup.py            50/50
    test_entry_improvements.py        146/146   (19 gates, not 18)
    test_rule_name_agreement.py        26/26
    test_explorer_wall.py              62/62
    test_group_cap_gate.py             42/42
    test_persistence_roundtrip.py      46/46
    test_micro20_profile.py            52/52
    test_min_lot_risk_gate.py          35/35
    test_same_direction_cooldown.py    31/31
    test_gate_instrumentation.py       57/57
    test_ticket_collision_gate.py      29/29

Two suites had assertions that encoded the OLD policy and were updated,
not deleted:

- `test_explorer_wall.py` asserted the shipped cap is 2. It now asserts
  **1**, with a comment saying a change back to 2 must fail.
- `test_same_direction_cooldown.py` asserted "one open ALLOWS a second".
  That is now false by policy. It asserts "one open REFUSES a second", and
  separately raises the cap to 2 inside the test to prove the gate is
  still a **count** and not a clock. Section 6 of that suite was already
  broken before R1 - it read `paper/parity.py` for strings that had moved
  to `core/decision.py` when the gate was unified - and now reads the file
  that actually refuses.

**Two suites fail, and failed identically before this change**
(verified by stashing R1 and re-running):

    test_parity_path.py        22 pass, 2 fail   quote binding
    test_simulator_parity.py   31 pass, 3 fail   parity gate coverage

They are recorded here as pre-existing, not fixed in R1, and not
attributed to it.

### 6. WHAT WAS NOT DONE

- No engine restart. `data/` and `db/` still carry 27 Oct timestamps.
  MICRO_20 was not restarted; the live engine was not started.
- No live or paper position was opened, closed or modified. Open
  positions at the time of writing: **0**.
- The 20.00 book is untouched by R1; the cap of 1 applies to whatever
  the code does next, not to its history.
- `tests/_isolation.py` still does not redirect `config.DATABASE_PATH`.
  Every suite above was run with `ALGOCORTEX_DB_PATH` and
  `ALGOCORTEX_LOG_DIR` pointed at a temp directory, so the live database
  was never opened for writing.
- No counterfactual data exists yet. R2 has not started.

---

## 0s. 2026-10-29 10:49 UTC - PRE-REGISTERED SUCCESS CRITERIA (R0)

> ## WRITTEN BEFORE ANY COUNTERFACTUAL DATA EXISTS.
> ### No shadow observation has been recorded, no first-passage table has been computed, and no replay has been run at the time of this writing. These thresholds are therefore not fitted to a result. They are the bars the later work has to clear, and they may not be moved afterwards without a new dated section saying so and why.

### 1. WHY THIS SECTION EXISTS

The previous four weeks produced one measured result per week and, each
time, a new explanation for it. The purpose of writing the bar down first
is to make "the result was disappointing" a finding rather than a reason
to change the question.

The failure mode being guarded against: a study is run, the number is
disappointing, a threshold is relaxed, the study is run again, and the
second number is reported as the result.

### 2. THE CRITERIA

**A. Duplicate entries**

| criterion | threshold |
|---|---|
| Paired tickets opening inside one 15-minute window on the same symbol, one direction, one level | **0** |
| Every opened position carries a setup identity | **100%** |

**B. Entry quality**

| criterion | threshold |
|---|---|
| Entries on the wrong side of the level the setup claims | **0** |
| Entries on the right side | **>= 95%** |
| Clearance: target distance divided by distance to the first opposing level | **<= 0.50 on >= 80% of entries** |

**C. Ledger completeness**

| criterion | threshold |
|---|---|
| Scanner passes with a usable record (plan + refusing gate) | **>= 99%** |
| Unparseable or incomplete records | **< 0.5%** |
| Writes that raise into the trading path | **0** |

**D. Promoting an exit rule**

An exit variant is promoted only if **all** of these hold on the held-out
final 20%:

- mean improvement over baseline **>= +0.15R**;
- 95% confidence interval lower bound **> 0**;
- **>= 90** independent (de-duplicated) trades;
- the improvement sits on a **contiguous plateau**, not a single cell;
- costs charged at **1.5x** the measured spread and slippage.

**E. Promoting an entry rule or a stop/target geometry**

- expectancy **>= +0.10R after 1.5x costs** on the held-out set;
- maximum drawdown **<= 10R** over the same set;
- same sample, interval and plateau requirements as D.

**F. How much evidence is enough**

| claim | minimum |
|---|---|
| Anything is said about a cell at all | 30 independent trades |
| Any live behaviour is changed | 90 independent trades |
| A pair of variants is compared | 90 per arm, bootstrapped by **day**, not by trade |

The 30 floor matches `analysis/setups.py MIN_TRADES`; the 90 figure comes
from the observed dispersion in R (SD near 0.48R, which needs 90
observations to resolve +0.10R at 95% confidence). If the dispersion turns
out larger, the floor rises, not falls.

**G. Kill criteria - stated now so they cannot be renegotiated later**

- After **90 de-duplicated out-of-sample trades**, a mean below **+0.05R**
  ends the strategy. It is not re-tuned, re-sliced or re-labelled.
- If the entry filter leaves fewer than **3 unique setups per day**, the
  20.00 book cannot reach 90 trades inside a quarter. That is reported as
  the finding: at this size the instrument is uneconomic, regardless of
  edge.
- If the de-duplicated sample shows the same-direction cap was doing no
  work at all, that is reported too, not quietly kept.

### 3. WHAT IS *NOT* A SUCCESS

- A higher win rate with a lower expectancy.
- A positive number on the full sample that is negative on the held-out
  slice.
- Any result whose confidence interval includes zero being described as
  "promising".
- Any cell with fewer than 30 trades being ranked at all.

### 4. THE ORDER THE WORK RUNS IN

    R0  these criteria                       done, this section
    R1  setup identity, DUPLICATE_SETUP, cap 1
    R2  record-only counterfactual ledger, offline replay
    --> STOP and report observation count, first-passage tables,
        and whether the flattened trades would have reached target
    R3  target/stop fit from forward first-passage      (after R2 data)
    R4  entry quality: side, confirmation, clearance    (only after review)

R3 and R4 are gated on review. They are not started by R2 finishing.

---

## 0r. 2026-10-29 10:30 UTC - MICRO_20 built and started: 20.00 USD, 0.01 lots, 10-pip stop, own process on 8010

> ## RUN STATUS: **BUILT, TESTED AND STARTED. PAPER ONLY. THE LIVE ENGINE WAS NOT RESTARTED AND WAS FOUND NOT RUNNING; ITS `data/` AND `db/` WERE NOT TOUCHED.**
> ### PROCESS: `python -u run_micro20.py`, started 10:27:07 UTC, dashboard `127.0.0.1:8010`. Autopilot **ON**, scanner running, 0 open, 0 closed, balance **20.00**, equity **20.00**, leverage 1:1000.
> ### FIRST PLAN EVALUATED: **0.01 lots, entry 4027.753, stop 4026.753 (10 pips), target 4029.253 (15 pips), R:R 1.5** - refused by the shipped **`INTO_TREND`** gate (`STRATEGY`), not by `MIN_LOT_RISK`.
> ### `MIN_LOT_RISK` AT 25% OF EQUITY: passes at 20.00 (1.00 risk against a 5.00 ceiling), refuses outright above the ceiling, and never resizes.
> ### CLOSE ALL: **409 `CLOSE_ALL_BLOCKED`** on both `/api/control/close-all` and `/api/execution/close-all`.
> ### DAILY CAP: 3.0% of 20.00 is **0.60**, so the first 10-pip loss (~1.00) halts the governor for the rest of the UTC day. Disclosed in section 7; the rule was not changed.
> ### COMMIT: `bfba443` - "MICRO_20: separate 20.00 paper book, 10-pip stop, MIN_LOT_RISK, CLOSE ALL fence".

### 1. WHAT IS RUNNING

One process, separate from every other book:

```
python -u run_micro20.py              started 2026-10-29 10:27:07 UTC
dashboard  http://127.0.0.1:8010
data root  data/micro20/
database   data/micro20/algo_cortex.db
logs       data/micro20/logs/
account    data/micro20/paper_account.json (written on the first change)
state      data/micro20/micro20_state.json
run label  MICRO_20_2026-10-29
```

The profile record on disk:

```json
{
  "__intent__": "active",
  "__applied_by__": "environment",
  "run_label": "MICRO_20_2026-10-29",
  "starting_balance": 20.0,
  "fixed_lots": 0.01,
  "stop_pips": 10.0,
  "risk_cap_percent": 25.0,
  "data_root": "...\\data\\micro20",
  "database_path": "...\\data\\micro20\\algo_cortex.db",
  "log_dir": "...\\data\\micro20\\logs"
}
```

The live book was checked, not touched:

| path | last write |
|---|---|
| `data/paper_account.json` | 27 Oct 08:32 |
| `data/explorer_state.json` | 27 Oct 07:05 |
| `db/algo_cortex.db` | 27 Oct 09:26 |

No Python process other than the two entries for `run_micro20.py` was
running when this section was written. **The live engine was found not
running.** It was not restarted, stopped or otherwise touched; the
instruction was not to restart it, and that was followed.

### 2. WHAT WAS BUILT

| file | change |
|---|---|
| `micro20.py` | new. Profile constants, `force_stop()`, `run_label()`, `min_lot_risk_check()`, `close_all_blocked()`, `configure()` fence, disk record, `on/off/status` |
| `run_micro20.py` | new. Sets every root/port before `config` is imported, refuses a busy 8010, records intent on a first boot, then `run.main()` |
| `config.py` | `ALGOCORTEX_DATA_ROOT`, `DB_ROOT`, `DB_PATH`, `LOG_DIR`, `API_PORT` overrides; defaults unchanged; `parents=True` mkdirs |
| `risk/sizing.py` | `build_trade_plan()` replaces the structural stop with the 10-pip stop **only while `micro20.active()`** |
| `core/decision.py` | gate 5b `MIN_LOT_RISK`, scoped to `micro20.active()` |
| `core/gate_policy.py` | `MIN_LOT_RISK` in `GATE_ORDER` and `GATE_CLASSES` as **SAFETY** |
| `explorer.py` | record path resolved from `config.DATA_DIR` at call time; `MIN_LOT_RISK` added to `KEPT_GATES` |
| `paper/broker.py` | `MICRO_20` tag, `run_label` stamped at open, profile precedence |
| `paper/persistence.py` | `run_label` round-tripped |
| `paper/metrics.py` | `MICRO_20` excluded from the sample; `micro20_report()` grouped by run label |
| `server.py` | CLOSE ALL refused on both routes, `phase=refused` written to the control audit |
| `tests/` | two new suites; `test_entry_improvements.py` gate count corrected (see section 8) |

### 3. THE FENCE

`micro20.configure()` refuses to start when any of these is true:

- `MT5_ENABLED` is True, or `ALLOW_LIVE_ACCOUNT` is True;
- `config.DATA_DIR` is the live `data/` directory;
- `config.DATABASE_PATH` is the live `db/algo_cortex.db`;
- paper leverage is below 1:500;
- the paper account was constructed with a starting balance other than
  20.00 (which would mean the constants were applied too late).

The constants are written into `config` **before the broker is first
constructed**, because `PaperBroker.__init__` captures
`PAPER_STARTING_BALANCE` and a 20.00 profile trading a 10,727.75 book
would scale its 25% ceiling to the wrong number.

The record and the environment flag must agree. A plain `python` process
started with `ALGOCORTEX_PROFILE=MICRO_20` but no record halts; a record
with no flag halts. On a truly first boot `run_micro20._boot_profile()`
writes the record once and reruns the reconciliation. After that, the
only way to change the intent is `python micro20.py off` (with the
profile's environment set) or deleting the record.

### 4. MIN_LOT_RISK

```
risk_usd = stop_pips x pip_value x lots
ceiling  = 25% x equity
pass     = risk_usd <= ceiling
```

It reuses `plan["sizing"]["actual_risk"]`, which `build_trade_plan()`
recomputes after the fixed lot size and the instrument cap, so the gate
measures the position the planner actually produced.

At the start: 10 pips x 0.10/pip x 0.01 lots = **1.00** against **5.00**.
It starts refusing when equity falls below **4.00**, because 25% of 4.00
is 1.00 and the next stop still costs 1.00. That is intended: the
ceiling is a real ceiling, not a suggestion.

It **refuses**; it never shrinks the position. A smaller size would be
one the sizing never approved, the same rule `OPEN_RISK_CAP` follows.
The refusal names the risk and the ceiling:

> This plan risks 5.01 (25.1% of a 20.00 equity) against the MICRO_20
> ceiling of 25% (5.00). Refused outright - a position shrunk to fit is
> a size the sizing never approved.

Unmeasurable equity or an unmeasurable plan risk **refuses**. A gate that
cannot run must not read as a gate that passed.

The gate is scoped. `evaluate_signal()` imports `micro20` and consults
it only when `micro20.active()` is true; the shipped chain is unchanged.

### 5. CLOSE ALL

MICRO_20 has no CLOSE ALL. Both routes return HTTP **409** with
`code="CLOSE_ALL_BLOCKED"`; the control route also writes a
`phase="refused"` line to `data/micro20/logs/control/control-<day>.jsonl`.
Verified live:

```
/api/control/close-all      409 {"ok": false, "code": "CLOSE_ALL_BLOCKED", ...}
/api/execution/close-all    409 {"ok": false, "code": "CLOSE_ALL_BLOCKED", ...}
```

A single position may still be closed individually; the ban is on the
flat-everything control.

### 6. LIVE VERIFICATION

The armed process, before any entry:

| item | value |
|---|---|
| account | SIMULATED / Paper, USD |
| balance / equity | 20.00 / 20.00 |
| leverage | 1:1000 (paper) |
| open / closed | 0 / 0 |
| autopilot | ON, state WAITING |
| passes | 22 |
| governor day | 2026-10-29 |
| governor opening balance | 20.00 |
| daily budget | 0.60 of 0.60 remaining |
| trades today | 0 of 20 |
| halted | false |
| MT5_ENABLED / ALLOW_LIVE_ACCOUNT | false / false |

The first plan the scanner evaluated:

```
XAUUSD BUY
entry        4027.753
stop_loss    4026.753     exactly 1.000 = 10 pips
take_profit  4029.253     exactly 1.500 = 15 pips
lots         0.01
risk_reward  1.5
blocking_rule  INTO_TREND   (STRATEGY)
```

`INTO_TREND` is a later gate than `MIN_LOT_RISK`, so the plan passed the
25% ceiling on its way to being refused by the shipped strategy. That is
the designed behaviour: this profile keeps every shipped gate and does
not lower a threshold.

No entry has been opened yet. The absence of a trade is the shipped
strategy refusing setups, not a fault in the profile.

### 7. THE 0.60 DAILY CAP VERSUS THE 1.00 STOP

The 3.0% limit is unchanged, as instructed. At 20.00 it is **0.60**.

```
first loss  ~1.00  >  0.60   -> governor halts further opens for the UTC day
first win   ~1.50  <  ...    -> no loss, the day continues
```

Consequences, stated plainly:

- A losing day can contain **one** entry. Every later setup that day is
  refused by the governor, not by the strategy.
- The 10-trade counterfactual from 0q.11 (net -5.65, breakeven 42.6%
  against the 20% the bot delivered) therefore takes **at least ten
  losing days**, and a 54-trade sample takes months.
- This is not a bug in the profile and it was not worked around. It is
  the shipped 3% rule applied to a 20.00 book. If the intent was to let
  a 20.00 account take several losses a day, the percentage would have
  to change - and that was explicitly not approved.

### 8. TESTS RUN

Targeted suites, temp directories, no full-suite run:

| suite | result |
|---|---|
| `test_micro20_profile.py` (new) | 52 / 52 |
| `test_min_lot_risk_gate.py` (new) | 35 / 35 |
| `test_explorer_wall.py` | 62 / 62 |
| `test_rule_name_agreement.py` | 26 / 26 |
| `test_sample_wall.py` | 23 / 23 **with `ALGOCORTEX_LOG_DIR` in a temp dir** |
| `test_persistence_roundtrip.py` | 46 / 46 |
| `test_close_attribution.py` | 70 / 70 (with `ALGOCORTEX_DB_PATH` and `LOG_DIR` in a temp dir) |
| `test_entry_improvements.py` | 145 / 145 |
| `test_group_cap_gate.py` | 42 / 42 |
| `test_version_counter.py` | 16 / 16 |

Two pre-existing isolation defects surfaced and were NOT "fixed" by
editing live state:

1. `tests/_isolation.py` still does not redirect `config.DATABASE_PATH`.
   `test_close_attribution.py` calls `signals.close_position`, so it was
   run with `ALGOCORTEX_DB_PATH` pointing into a temp directory. Without
   that, it would write fabricated `outcomes` rows into the live
   database - the same hole disclosed in 0p section 9.
2. `test_sample_wall.py` does not isolate the governor. With the live
   governor at 20 trades today it fails six checks with "20 trades
   today"; with `ALGOCORTEX_LOG_DIR` redirected it passes 23/23. The
   failure is the environment, not the profile.

`test_entry_improvements.py` carried stale arithmetic: it asserted the
gate table held **17** names, while it held **22** unique names at HEAD
(23 entries with `STATE_CONSISTENCY` twice). `MIN_LOT_RISK` makes 23
unique. The test now lists the **18** decision gates plus the **five**
gates other layers refuse with (`GROUP_CAP`, `OPEN_RISK_CAP`,
`LEARNING_ADJUSTMENT`, `MANDATORY_STOP_LOSS`, `MANDATORY_TAKE_PROFIT`)
and asserts the set exactly. It had been failing before this change; it
now reflects the table.

### 9. KNOWN RISKS AND WHAT NOT TO DO

- **Do not restart the live engine to "pick up" this work.** It was not
  running; restarting it is a separate decision and was not authorised.
- **Do not touch** `data/paper_account.json`, `data/explorer_state.json`,
  `db/algo_cortex.db`, the live governor or the live journals. MICRO_20
  reads none of them and must not start.
- **Paper leverage is 1:1000 against the terminal's 1:500.** At 0.01 lots
  the margin is about 4.00 in paper and about 8.00 on the terminal. Both
  fit 20.00, but the paper figure is not the broker's.
- **The edge has not improved.** 0.01 lots and a 10-pip stop make the
  loss small; they do not make the strategy profitable. The 10-trade
  counterfactual is -5.65 with a 42.6% breakeven requirement.
- **`MIN_LOT_RISK` will refuse below 4.00 equity**, and the daily cap
  means reaching that needs at least sixteen losing days.
- **Run labels have date precision only.** Two runs on the same UTC day
  share `MICRO_20_<date>`; `micro20_report()` says so.
- The profile state on disk, the environment flag and the run label are
  the only things that identify a MICRO_20 trade. A copied
  `paper_account.json` with no record halts the profile rather than
  trading under an uncertain attribution.
- **No CLOSE ALL, ever, on this book.** 409 on both routes; do not add a
  bypass to "flatten for a restart". Stop and target are mandatory on
  every position and the broker enforces them.

---

## 0q. 2026-10-27 08:38 UTC - 20.00 USD at 0.02 lots: replay, 5,000-path Monte Carlo, MICRO_20 design, sizing arithmetic

> ## RUN STATUS: **MEASUREMENT ONLY. NO LEDGER, DATABASE, CONFIG OR ORDER WAS TOUCHED. NO RESTART. NOTHING FROM STEP 3 WAS BUILT.**
> ### START 20.00 / FIXED 0.02 LOTS / XAUUSD: **RUINED ON THE 8TH CLOSE** (`1000009`). RAW PATH ENDS AT **-9.76** (REAL) / **-11.44** (HARSH).
> ### MARGIN AT 1:500: **$15.98 PER 0.02 LOT**, so only one position fits and only 4 of 54 closes are reachable; at 1:100 the margin is **$79.92**, so no trade opens at all.
> ### MONTE CARLO: **P(HIT ZERO) = 100% WITHIN 20, 50 AND 100 TRADES**; median and p10/p90 ending balance are all **0.00**.
> ### THE BOT'S 8 STOPS RISK **44%-119% OF THE 20.00 ACCOUNT** EACH. THE 40% CHECK FAILS ON EVERY ONE.
> ### MICRO_20 + `MIN_LOT_RISK` AT 25% OF BALANCE IS DESIGNED BELOW AND WOULD **REFUSE ALL 10 RECORDED BOT TRADES AT $20.00**. THAT IS THE GATE WORKING, NOT A BUG.

### 1. WHAT WAS REPLAYED, AND HOW

The user asked for the earlier set, the current run, and the operator
closes kept separate. The replay uses two frozen snapshots and touches
no live file:

| Item | Value |
|---|---|
| Earlier set | `paper_account_rating_20261027_080153.json`, saved 2026-10-27T08:00:34Z, 46 closed (`1000002-1000047`) |
| Current run | the 8 closes after that snapshot, `1000048-1000055`, read from `data/paper_account.json` at 08:38Z |
| Total replayed | **54 closes**, ordered by `closed_at`; split **10 bot / 44 operator**; earlier 8 bot / 38 operator, current 2 bot / 6 operator |
| Start / size | 20.00 USD, fixed **0.02 lots** on every trade, no compounding of size |
| Contract / pip | 100 oz, pip 0.10, `pip_value` 10.00/lot -> **2.00 USD per 1.00 of price**, 0.20 per pip, 0.002 per tick |
| Real costs | recorded `profit` scaled by `0.02 / 0.07`; the recorded entry and exit already carry the spread and slippage. The eight bot stop fills (six `STOP`, two `STRATEGY_EXIT` at the stop) calibrate the exit leg at **0.13 USD** per 0.02 lot (implied 0.126-0.131) |
| Harsh costs | spread 0.75 pips (was 0.50) and slippage 0.8 pips (was 0.4) per leg -> **0.21 USD extra per trade** at 0.02 lots |
| 1R | `abs(entry - stop) / 0.10 * 10.00 * 0.02` = `stop_dist * 2.00`, plus the 0.13 exit leg for a stop |
| Margin | `lots * contract * price / leverage`, and `mt5.order_calc_margin` as the check |
| Terminal | login 81753474, `Exness-MT5Trial10`, leverage **500**, margin mode 2, USD, contract **100**, tick value **0.1**, tick size **0.001**, min lot **0.01**, step **0.01** |
| Stop-out | the terminal reports `margin_so_call=30.0%`, `margin_so_so=0.0%`; treated as a 30% margin call and **no forced stop-out**. These are account-reported values, not confirmed Exness policy |
| Not modelled | swap, commission, requotes, and the real account's leverage (all items for the user to check) |

The values above are the module's own: `config.INSTRUMENTS["XAUUSD"]`
sets `pip=0.10`, `pip_value=10.0`, `contract=100`, `point=0.001`,
`tick_size=0.001`, `tick_value=0.1`, and `risk/margin.py` computes
`lots * contract * price / leverage`. The platform agrees with both the
margin and the P/L formulas to the cent (section 8).

### 2. PER-TRADE REPLAY AT 20.00 / 0.02 LOTS

Ordered by close time. `stop risk` is the full stop loss at 0.02 lots,
including the 0.13 exit leg; `% of 20` is that loss against the starting
account. `bal real` / `bal harsh` are the arithmetic account paths, not
a broker balance.

| # | ticket | set | who | exit | stop dist | stop risk | % of 20 | net real | net harsh | bal real | bal harsh |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1000002 | earlier | operator | CLOSE ALL | 7.63 | 15.40 | 77% | +3.77 | +3.56 | 23.77 | 23.56 |
| 2 | 1000003 | earlier | operator | CLOSE ALL | 7.61 | 15.35 | 77% | +3.82 | +3.61 | 27.59 | 27.17 |
| 3 | 1000004 | earlier | operator | CLOSE ALL | 9.48 | 19.09 | 95% | +0.40 | +0.19 | 27.99 | 27.36 |
| 4 | 1000005 | earlier | operator | CLOSE ALL | 9.57 | 19.28 | 96% | +0.21 | +0.00 | 28.21 | 27.37 |
| 5 | 1000006 | earlier | operator | OPERATOR FLAT FOR RESTART | 9.17 | 18.46 | 92% | -6.71 | -6.92 | 21.50 | 20.45 |
| 6 | 1000007 | earlier | operator | OPERATOR FLAT FOR RESTART | 9.35 | 18.82 | 94% | -7.07 | -7.28 | 14.43 | 13.17 |
| 7 | 1000008 | earlier | bot | STOP | 5.99 | 12.12 | 61% | -12.12 | -12.33 | 2.31 | 0.84 |
| 8 | 1000009 | earlier | bot | STOP | 5.97 | 12.07 | 60% | -12.07 | -12.28 | **-9.76** | **-11.44** |
| 9 | 1000010 | earlier | operator | CLOSE ALL | 9.51 | 19.15 | 96% | +5.04 | +4.83 | -4.72 | -6.61 |
| 10 | 1000011 | earlier | operator | CLOSE ALL | 9.51 | 19.15 | 96% | +8.13 | +7.92 | 3.41 | 1.31 |
| 11 | 1000012 | earlier | operator | OPERATOR FLAT FOR MIG RELOAD | 9.51 | 19.15 | 96% | +2.30 | +2.09 | 5.71 | 3.40 |
| 12 | 1000013 | earlier | operator | OPERATOR FLAT FOR MIG RELOAD | 9.51 | 19.15 | 96% | +1.78 | +1.57 | 7.49 | 4.97 |
| 13 | 1000014 | earlier | operator | CLOSE ALL | 9.51 | 19.15 | 96% | +4.38 | +4.17 | 11.87 | 9.14 |
| 14 | 1000015 | earlier | operator | CLOSE ALL | 9.51 | 19.15 | 96% | +4.17 | +3.96 | 16.05 | 13.11 |
| 15 | 1000016 | earlier | operator | CLOSE ALL | 3.78 | 7.70 | 38% | +3.07 | +2.86 | 19.12 | 15.97 |
| 16 | 1000017 | earlier | operator | CLOSE ALL | 3.89 | 7.91 | 40% | +2.86 | +2.65 | 21.97 | 18.61 |
| 17 | 1000018 | earlier | operator | CLOSE ALL | 4.90 | 9.93 | 50% | +2.02 | +1.81 | 24.00 | 20.43 |
| 18 | 1000019 | earlier | operator | CLOSE ALL | 5.16 | 10.45 | 52% | +0.80 | +0.59 | 24.80 | 21.02 |
| 19 | 1000020 | earlier | bot | STOP | 5.60 | 11.34 | 57% | -11.34 | -11.55 | 13.46 | 9.47 |
| 20 | 1000021 | earlier | bot | STOP | 5.20 | 10.53 | 53% | -10.53 | -10.74 | 2.93 | -1.27 |
| 21 | 1000022 | earlier | operator | CLOSE ALL | 9.83 | 19.79 | 99% | +6.34 | +6.13 | 9.27 | 4.86 |
| 22 | 1000023 | earlier | operator | CLOSE ALL | 9.83 | 19.79 | 99% | +6.77 | +6.56 | 16.04 | 11.42 |
| 23 | 1000024 | earlier | operator | CLOSE ALL | 10.54 | 21.21 | 106% | +2.49 | +2.28 | 18.53 | 13.70 |
| 24 | 1000025 | earlier | operator | CLOSE ALL | 9.84 | 19.80 | 99% | +3.89 | +3.68 | 22.42 | 17.38 |
| 25 | 1000026 | earlier | bot | STOP | 11.87 | 23.86 | 119% | -23.86 | -24.07 | -1.44 | -6.69 |
| 26 | 1000027 | earlier | bot | STOP | 11.68 | 23.48 | 117% | -23.48 | -23.69 | -24.92 | -30.38 |
| 27 | 1000028 | earlier | operator | CLOSE ALL | 7.03 | 14.18 | 71% | +4.88 | +4.67 | -20.04 | -25.71 |
| 28 | 1000029 | earlier | operator | CLOSE ALL | 7.03 | 14.18 | 71% | +4.88 | +4.67 | -15.16 | -21.04 |
| 29 | 1000030 | earlier | operator | CLOSE ALL | 9.27 | 18.67 | 93% | +1.62 | +1.41 | -13.53 | -19.62 |
| 30 | 1000031 | earlier | operator | CLOSE ALL | 9.24 | 18.61 | 93% | +1.12 | +0.91 | -12.41 | -18.71 |
| 31 | 1000032 | earlier | operator | CLOSE ALL | 9.91 | 19.95 | 100% | -0.25 | -0.46 | -12.66 | -19.17 |
| 32 | 1000033 | earlier | operator | CLOSE ALL | 10.03 | 20.19 | 101% | -0.48 | -0.69 | -13.14 | -19.86 |
| 33 | 1000034 | earlier | operator | CLOSE ALL | 9.92 | 19.96 | 100% | -0.22 | -0.43 | -13.37 | -20.30 |
| 34 | 1000035 | earlier | operator | CLOSE ALL | 10.00 | 20.13 | 101% | -0.39 | -0.60 | -13.76 | -20.90 |
| 35 | 1000036 | earlier | bot | STRATEGY_EXIT (stop) | 4.39 | 8.91 | 45% | -8.91 | -9.12 | -22.67 | -30.02 |
| 36 | 1000037 | earlier | bot | STRATEGY_EXIT (stop) | 4.36 | 8.85 | 44% | -8.85 | -9.06 | -31.52 | -39.08 |
| 37 | 1000038 | earlier | operator | MANUAL_CLOSE | 9.78 | 19.69 | 98% | +0.33 | +0.12 | -31.19 | -38.96 |
| 38 | 1000039 | earlier | operator | MANUAL_CLOSE | 9.78 | 19.69 | 98% | +0.55 | +0.34 | -30.64 | -38.62 |
| 39 | 1000040 | earlier | operator | MANUAL_CLOSE | 4.79 | 9.71 | 49% | +1.20 | +0.99 | -29.44 | -37.63 |
| 40 | 1000041 | earlier | operator | MANUAL_CLOSE | 4.76 | 9.66 | 48% | +1.25 | +1.04 | -28.19 | -36.59 |
| 41 | 1000042 | earlier | operator | MANUAL_CLOSE | 5.84 | 11.82 | 59% | +1.08 | +0.87 | -27.11 | -35.72 |
| 42 | 1000043 | earlier | operator | MANUAL_CLOSE | 5.82 | 11.77 | 59% | +1.13 | +0.92 | -25.99 | -34.81 |
| 43 | 1000045 | earlier | operator | MANUAL_CLOSE | 6.34 | 12.81 | 64% | +0.48 | +0.27 | -25.50 | -34.53 |
| 44 | 1000044 | earlier | operator | MANUAL_CLOSE | 6.68 | 13.48 | 67% | -6.49 | -6.70 | -31.99 | -41.23 |
| 45 | 1000046 | earlier | operator | MANUAL_CLOSE | 9.99 | 20.11 | 101% | +2.33 | +2.12 | -29.66 | -39.11 |
| 46 | 1000047 | earlier | operator | MANUAL_CLOSE | 10.29 | 20.71 | 104% | +1.73 | +1.52 | -27.93 | -37.59 |
| 47 | 1000048 | current | operator | MANUAL_CLOSE | 5.49 | 11.11 | 56% | +0.23 | +0.02 | -27.71 | -37.58 |
| 48 | 1000049 | current | operator | MANUAL_CLOSE | 5.58 | 11.29 | 56% | +0.04 | -0.17 | -27.66 | -37.74 |
| 49 | 1000050 | current | operator | MANUAL_CLOSE | 5.45 | 11.04 | 55% | +0.02 | -0.19 | -27.64 | -37.93 |
| 50 | 1000051 | current | operator | MANUAL_CLOSE | 5.59 | 11.32 | 57% | -0.26 | -0.47 | -27.90 | -38.40 |
| 51 | 1000052 | current | bot | STRATEGY_EXIT (basket) | 4.14 | 8.41 | 42% | +3.68 | +3.47 | -24.22 | -34.93 |
| 52 | 1000053 | current | bot | STRATEGY_EXIT (basket) | 3.71 | 7.55 | 38% | +4.54 | +4.33 | -19.68 | -30.60 |
| 53 | 1000054 | current | operator | MANUAL_CLOSE | 5.90 | 11.93 | 60% | -0.50 | -0.71 | -20.18 | -31.31 |
| 54 | 1000055 | current | operator | MANUAL_CLOSE | 5.61 | 11.35 | 57% | +0.02 | -0.19 | -20.16 | -31.50 |

Rows 9-54 are arithmetic after the account is already negative. A real
broker would not have accepted them; section 4 shows what margin does.

### 3. TOTALS BY GROUP

Real costs:

| Group | n | W/L | win % | avg win | avg loss | net | PF | break-even win % | path end | lowest |
|---|---|---|---|---|---|---|---|---|---|---|
| All 54 | 54 | 37/17 | 68.5 | +2.52 | -7.86 | **-40.16** | 0.70 | 75.7% | -20.16 | -31.99 |
| Earlier 46 | 46 | 31/15 | 67.4 | +2.74 | -8.85 | **-47.93** | 0.64 | 76.4% | -27.93 | -31.99 |
| Current 8 | 8 | 6/2 | 75.0 | +1.42 | -0.38 | +7.77 | 11.23 | 21.1% | 27.77 | 20.00 |
| **Bot 10** | 10 | **2/8** | **20.0** | **+4.11** | **-13.89** | **-102.94** | **0.07** | **77.2%** | -82.94 | -91.16 |
| Earlier bot 8 | 8 | 0/8 | 0.0 | - | -13.89 | -111.16 | 0.00 | n/a (no wins) | -91.16 | -91.16 |
| Operator 44 | 44 | 35/9 | 79.5 | +2.43 | -2.49 | +62.78 | 3.81 | 50.5% | 82.78 | 14.43 |

Harsh costs (spread +50%, slippage doubled):

| Group | net | PF | break-even win % | path end | lowest |
|---|---|---|---|---|---|
| All 54 | **-51.50** | 0.63 | 73.1% | -31.50 | -41.23 |
| Earlier 46 | -57.59 | 0.58 | 78.2% | -37.59 | -41.23 |
| Current 8 | +6.09 | 4.54 | 11.7% | 26.09 | 19.19 |
| Bot 10 | -105.04 | 0.07 | 78.3% | -85.04 | -92.84 |
| Operator 44 | +53.54 | 3.16 | 45.8% | 73.54 | 13.17 |

Notes:

* The current 8 flip from 6W/2L to 3W/5L under harsh costs: three
  operator scalps (+0.23, +0.04, +0.02) become losses at 0.21 extra.
  That is the whole "edge" of those three.
* The operator group is profitable because the operator closes early
  and often. It is **not** the bot's edge, and it is not tradable
  without the person.
* The bot's two wins are +0.44R and +0.60R, not +1R. At a 0.30
  payoff ratio, the break-even win rate is 77%, not 50%.

### 4. RUIN, MARGIN, MARGIN CALL AND THE 40% CHECK

**Raw arithmetic path (all 54 closes, no margin constraint):**

```
20.00 -> 23.77 -> 27.59 -> 27.99 -> 28.21 -> 21.50 -> 14.43 -> 2.31 -> -9.76
                                                                        ^ close #8, 1000009
lowest -31.99 at close #44 (1000044); harsh: ruin at #8, ends -31.50, lowest -41.23
```

If only the bot trades are taken from 20.00, the account is ruined on
the **second** bot stop: 20.00 - 12.12 - 12.07 = -4.19.

**Margin at 0.02 lots (verified, not assumed):**

| Leverage | Margin per 0.02 lot | Free margin at 20.00 | Can a trade open? |
|---|---|---|---|
| 1:500 (this demo) | **15.98** | 4.02 | one position only |
| 1:100 | **79.92** | -59.92 | **no; not even one** |

`mt5.order_calc_margin(BUY, XAUUSDz, 0.02, 3995.96)` returned **15.98**,
and the formula `0.02 * 100 * 3995.96 / 500` gives 15.98. Peak recorded
concurrency is **2 positions**, which needs 31.96 of margin: more than
the whole account. The recorded baskets cannot be reproduced at $20.

**Margin-feasible replay** (free-margin check at each open, 1:500,
closes applied in recorded order):

* Accepted: **4 of 54** (`1000002`, `1000004`, `1000006`, `1000008`);
  refused: **50** for insufficient free margin.
* End: **5.35** real / **4.51** harsh. The account is not negative, but
  after `1000008` its balance is below the 15.98 margin for one 0.02
  lot, so **it can never open another trade**. That is a dead account,
  not a surviving one.
* The tie-break matters little: `1000002` and `1000003` are concurrent
  and nearly identical (+3.77 / +3.82).

**Margin call / stop-out.** The terminal reports `margin_so_call=30%`
and `margin_so_so=0.0%`. On the first trade the stop loss is 15.40, so
equity at the stop is 4.60 against a 30% call level of 4.79: **the first
stop is already a margin-call event**. With stop-out at 0% there is no
forced liquidation on these prices; the loss is taken at the stop and
the account is left below one position's margin. If the real account
enforces a 50% stop-out instead, the forced close comes earlier and the
account is smaller still. **Confirm the real account's margin call and
stop-out levels; the 30% / 0% pair is what this terminal reports, not a
policy this document can verify.**

**The 40% check.** 51 of 54 stops risked more than 40% of the 20.00
start. All 8 bot stops did:

| | min | median | max |
|---|---|---|---|
| Bot stop risk, USD | 8.85 | 11.71 | 23.86 |
| % of 20.00 | **44.2%** | **58.5%** | **119.3%** |
| Bot all 10 (including the two wins' stops) | 7.55 (37.7%) | 10.94 (54.7%) | 23.86 (119.3%) |

At the broker's **minimum** 0.01 lots the same stops risk **3.71-11.87
USD = 18.5%-59.3% of 20.00** (median 38.1%). There is no lot size the
broker will accept that makes a typical stop small against $20.

**The 3% daily cap.** `MAX_DAILY_LOSS_PERCENT=3.0` at 20.00 is
**0.60 USD**. A median bot stop is 11.71 (19.5x the cap), the smallest
is 8.85 (14.8x) and the widest is 23.86 (39.8x). The cap is a halt
after a realised loss, not a per-trade stop, so it cannot bound that
loss: the first losing trade takes 44-119% of the account, then the day
stops. The risk framework and the position size are arithmetically
incompatible at $20.

### 5. MONTE CARLO, 5,000 PATHS PER CELL

Each path draws N trades with replacement from the pool, applying that
trade's recorded dollar result at 0.02 lots (the R multiple and the stop
risk come from the same trade, so this is a resample of net dollars).
Ruin means the balance reached zero or below; the path stops there.
Real costs shown; harsh costs in the note.

| Pool | N | P(hit zero) | median end | p10 | p90 | median ruin trade |
|---|---|---|---|---|---|---|
| Bot 10 | 20 | **100.00%** | 0.00 | 0.00 | 0.00 | 2 |
| Bot 10 | 50 | **100.00%** | 0.00 | 0.00 | 0.00 | 2 |
| Bot 10 | 100 | **100.00%** | 0.00 | 0.00 | 0.00 | 2 |
| Earlier bot 8 | 20/50/100 | **100.00%** | 0.00 | 0.00 | 0.00 | 2 |
| All 54 | 20 | 55.72% | 0.00 | 0.00 | 40.48 | 8 |
| All 54 | 50 | 80.74% | 0.00 | 0.00 | 33.49 | 13 |
| All 54 | 100 | 92.92% | 0.00 | 0.00 | 0.00 | 15 |
| Operator 44 | 20 | 0.28% | 48.75 | 30.20 | 65.54 | 11 |
| Operator 44 | 50 | 0.52% | 91.43 | 62.88 | 118.69 | 12 |
| Operator 44 | 100 | 0.46% | 162.43 | 122.08 | 199.71 | 11 |

Harsh costs do not change the bot result (still 100% at all three
horizons) and move All 54 to 59.88% / 86.06% / 95.84%.

**How to read this.** The 100% is not an estimate of the bot's edge. It
is a statement about size: 8 of 10 bot draws are -1R, the dollar risk
per draw is 7.55-23.86 against a 20.00 balance, and two losses exceed
the account. Any losing trade above roughly 30% of the account makes
ruin the base case regardless of win rate. The sample is **10 bot
closes, 8 of them losses**, and the 44 operator closes are the
operator's decisions, not the strategy's: resampling All 54 or the
operator set produces paths that survive and grow, and that is the
contamination, not a second opinion about the bot.

### 6. BREAK-EVEN WIN RATE

| Pool | avg win | avg loss | break-even win % | actual win % |
|---|---|---|---|---|
| Bot 10 | +4.11 | -13.89 | **77.2%** | 20.0% |
| Earlier bot 8 | no wins | -13.89 | n/a; 77% at the recorded 0.30 payoff | 0.0% |
| All 54 | +2.52 | -7.86 | **75.7%** | 68.5% |
| Operator 44 | +2.43 | -2.49 | 50.5% | 79.5% |

At a 1:1 payoff the bot would need 50%; at its recorded 0.30 payoff
(avg win 30% of avg loss) it needs 77%. It delivered 20%. The gap is
the result, and it is larger than any cost assumption in this replay.

### 7. MICRO_20 AND `MIN_LOT_RISK` - DESIGN ONLY, NOT BUILT

The user asked for a design, not an implementation. Nothing below is
built, and **nothing should be built until the balance/lot question in
7.4 is settled**, because the profile as specified opens no trades.

#### 7.1 The profile

| Property | Design |
|---|---|
| Name / tag | `MICRO_20` (uppercase, stamped at open, never re-stamped) |
| Balance | 20.00 USD, its own starting balance; never mixed with the 10,587.21 book |
| Size | fixed **0.02 lots** on every trade, TP and SL mandatory (the broker already refuses a position without either) |
| Run label | `MICRO_20_<YYYY-MM-DD>`, stamped at open (not close, so a midnight-spanning trade keeps its opening day) and persisted |
| Own data files | `data/micro20/paper_account.json`, `data/micro20/micro20_state.json`, `data/micro20/algo_cortex.db`; selected by `ALGOCORTEX_PROFILE=MICRO_20` + `ALGOCORTEX_DATA_ROOT=data/micro20` at process start, so it is a **separate process**, not a flag on the live one |
| Sample exclusion | `paper.metrics.EXCLUDED_PROFILES += ("MICRO_20",)` and a `run_label` filter; the Version 1 counter, the explorer report and the dashboard never include it |
| No Close all | the server's CLOSE ALL handler and `tools/autopilot_watch.py` refuse with 409 when the profile is `MICRO_20`; the dashboard hides the button; the guard is server-side, not cosmetic |
| Unchanged | `MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, stops, 3% daily cap, every gate threshold. No strategy relaxation |
| Safety fence | process refuses to start if `MT5_ENABLED` or `ALLOW_LIVE_ACCOUNT` is true, if leverage is below 1:500, or if the data root is the live `data/` |

#### 7.2 `MIN_LOT_RISK`

* **Placement:** new gate 5b in `core/decision.py`, immediately after
  `PLAN_OR_SIZING` has produced entry, stop and lots, before
  `REWARD_RISK`. It needs no market data beyond the plan.
* **Formula:** `risk_usd = abs(plan["entry"] - plan["stop_loss"]) /
  economics["pip_size"] * economics["pip_value"] * plan["lots"]`; refund
  if `risk_usd > config.MICRO20_RISK_CAP_PERCENT / 100 * equity`.
* **Limit proposed:** **25% of equity** (`5.00` at the 20.00 start).
* **Refusal name:** `MIN_LOT_RISK`, class **SAFETY** in
  `core/gate_policy.py` (it is a position-size ceiling, not a market
  opinion), added to `GATE_ORDER` and `GATE_CLASSES`.
* **Refuse, never shrink:** resizing to fit would create a position the
  sizing never approved, the same rule `OPEN_RISK_CAP` follows.
* **Record:** the verdict carries `risk_usd`, `risk_percent` and the
  limit, so a refusal is auditable.

#### 7.3 Files (planned)

| File | Change |
|---|---|
| `micro20.py` (new) | profile module: `active()`, `run_label()`, `fixed_lots()`, `risk_cap_percent()`, `startup_reconcile()`, env flag, state file |
| `config.py` | `MICRO20_STARTING_BALANCE=20.00`, `MICRO20_FIXED_LOTS=0.02`, `MICRO20_RISK_CAP_PERCENT=25.0`; `DATA_DIR`/`DB_DIR` env override |
| `paper/broker.py` | `MICRO_20` profile tag, run label stamp, CLOSE ALL refusal hook |
| `paper/persistence.py` | `run_label` in the position schema and the round trip |
| `paper/metrics.py` | `MICRO_20` in `EXCLUDED_PROFILES`; `run_label` filter; `micro20_report()` |
| `paper/autopilot.py` | separate `micro20` status block; never added to `sample` |
| `core/decision.py` | gate 5b `MIN_LOT_RISK` |
| `core/gate_policy.py` | `MIN_LOT_RISK` in `GATE_ORDER` and as `SAFETY` |
| `server.py` | CLOSE ALL 409 in MICRO_20; status fields |
| `tools/autopilot_watch.py` | show profile/run label; no CLOSE ALL for MICRO_20 |
| `tests/test_micro20_profile.py` (new) | isolation, fixed lots, run label, no CLOSE ALL, leverage fence |
| `tests/test_min_lot_risk_gate.py` (new) | formula, boundary at exactly 25%, refusal, no resize |
| `tests/test_sample_wall.py` | new excluded profile and run label |
| `tests/test_rule_name_agreement.py` | the new gate name is classified |
| `tests/test_persistence_roundtrip.py` | `run_label` survives save/load |
| `tests/test_close_attribution.py` | CLOSE ALL refused in MICRO_20 |
| `tests/test_dashboard_figures.py` | the new block does not enter the standard figures |

#### 7.4 The arithmetic that decides the design

25% of 20.00 is **5.00**. The recorded bot trades risk **7.55-23.86**,
so **all 10 are refused**. The gate would be doing exactly its job, and
the profile would sit idle.

| To pass the 25% gate at... | smallest bot stop | median bot stop | largest bot stop |
|---|---|---|---|
| 0.02 lots | 30.18 | **43.74** | **95.45** |
| 0.01 lots (broker minimum) | 14.84 | 30.48 | 47.46 |

So the options are:

1. **Fund the profile at ~100.00** with 0.02 lots and the 25% gate: the
   largest recorded stop (23.86) fits, margin is 15.98, and the profile
   can actually trade. This is the only option that preserves the
   user's lot size *and* a meaningful risk cap.
2. **Keep 20.00 and drop to 0.01 lots**: margin falls to 7.99, but the
   median stop is still 38.1% of the account, so the 25% gate refuses
   most trades. A 60% cap would pass them, which is not a risk profile
   worth running: two stops still end the account.
3. **Keep 20.00 and 0.02 with a cap above 120%**: the gate stops
   meaning anything.
4. **Change the instrument or the stop policy**: out of scope and
   against the instruction that stops stay.

**Recommendation: do not build MICRO_20 at 20.00 / 0.02. If it is
built, fund it at 100.00 or set the cap and lot size to a combination
that can pass; do not lower the gate to make the account "work".**

### 8. SIZING ARITHMETIC, FROM THE MODULES

`risk/sizing.py` derives the per-lot money values:
`pip_value = tick_value * (pip_size / tick_size) = 0.1 * (0.1 / 0.001)
= 10.00` per lot. `risk/margin.py` computes
`margin = lots * contract * price / leverage`.

| Quantity | Formula | 0.02 lots | Check |
|---|---|---|---|
| Money per 1.00 price move | `100 * lots` | **2.00** | `order_calc_profit(..., +1.00)` = 2.00 |
| Money per 5.00 move | `500 * lots` | **10.00** | `order_calc_profit(..., +5.00)` = 10.00 |
| Money per pip (0.10) | `pip_value * lots` | **0.20** | 1.00 / 0.10 * 0.20 = 2.00 |
| Money per tick (0.001) | `tick_value * lots` | **0.002** | 1000 ticks = 2.00 |
| Stop 1000008 | `5.995 / 0.10 * 10 * 0.02` | **11.99** | + 0.13 exit = 12.12 actual |
| Margin, price 3995.96, 1:500 | `0.02 * 100 * 3995.96 / 500` | **15.98** | `order_calc_margin` = 15.98 |
| Margin, same price, 1:100 | `0.02 * 100 * 3995.96 / 100` | **79.92** | formula only; leverage is account-level |

What each input does:

* **Contract size (100 oz)** sets the P/L. `0.02 lots = 2 oz`, so a
  $1 move is $2. If the real account's contract were 10 oz, every
  dollar figure above would be one tenth and the account would look
  ten times safer. This is the single value most worth confirming.
* **Leverage** sets the **margin only**. 1:500 -> 15.98; 1:100 ->
  79.92. It does not change the P/L of a given price move, and it does
  not change the stop loss. Lower leverage does not make a trade
  safer; it makes the same trade unaffordable.
* **Fixed lots** bypass `RISK_PER_TRADE_PERCENT` in
  `risk/sizing.fixed_lots()`. The stop alone then decides the loss, so
  a wider stop is a proportionally larger dollar loss. That is the
  mechanism behind the 44-119% figures.

**Verified from the terminal** (login 81753474, Exness-MT5Trial10):
contract 100.0, tick value 0.1, tick size 0.001, digits 3, volume min
0.01, step 0.01, currency USD, leverage 500, margin mode 2. The margin
and profit calls agree with the formulas to the cent.

**Items to check in the Exness account (not assumed):**

1. Contract size on the **real** XAUUSD symbol (100 oz here; confirm
   the suffix the real account uses, e.g. XAUUSD vs XAUUSDz).
2. Account leverage on the real account (500 here; 1:100 would make
   0.02 lots impossible).
3. Margin call and stop-out levels: this terminal reports 30% / 0.0%.
   Confirm what Exness enforces and whether 0.0% means "no forced
   stop-out" or "not reported".
4. Whether margin is charged on bid or ask (immaterial at 0.02 lots but
   state it).
5. Commission and swap on gold, especially for positions held over
   rollover; neither is in this replay.
6. Whether the account is hedging or netting (`margin_mode=2` here);
   it decides whether two concurrent positions each need full margin.
7. Minimum lot and step on the real symbol (0.01 / 0.01 here).

### 9. WHAT WAS NOT DONE, AND THE NEXT DECISION

* No ledger, database, config, gate, threshold or order was changed.
  No restart while flat or otherwise. No CLOSE ALL. No manual trade.
* The 8 closes after the 0p snapshot are reported here; they were not
  edited, and the live balance (10,587.21) is untouched.
* Nothing from step 3 was built. `micro20.py` and the gate do not exist.
* The 21 fabricated `outcomes` rows (ids 135-155) from the earlier test
  runs are still in the live database; the isolation defect that let
  `config.DATABASE_PATH` escape `tests/_isolation.py` is still open.
  **Do not run tests that call `signals.close_position` until that is
  fixed**, or a MICRO_20 sample will inherit the same contamination.
* The decision the user owes: **fund ~100.00 at 0.02 lots, or keep
  20.00 and accept 0.01 lots (and a cap above 25%), or drop the
  profile.** At 20.00 / 0.02 the arithmetic says the account is ruined
  on the 8th close, and the 25% gate says it should never open the
  first one.

### 10. DECISION RECORDED 2026-10-27 08:45 UTC - 0.01 LOTS, A $0.30-$4.00 PROFIT BAND, 25% CAP, **NOT BUILT**

The user chose **0.01 lots** (not 0.1, which cannot open: 79.92 margin
against 20.00), a per-trade profit band of **0.30-4.00 USD**, and the
**25% of balance** gate, and answered **"No, not yet"** to building.
The parameters are recorded here; nothing was built. They still do not
fit the recorded stops:

| At 0.01 lots | Value |
|---|---|
| Money per 1.00 price move | **1.00** (0.10 per pip, 0.001 per tick) |
| Margin at 3995.96 | **7.99** at 1:500; **39.96** at 1:100 |
| Recorded stop risk | **3.71 / 7.62 / 11.87** (min/median/max) |
| Recorded take-profit value | **5.56 / 11.44 / 17.80** |
| Trades with TP inside 0.30-4.00 | **0 of 54** |
| Trades with stop <= 5.00 (25% cap) | **9 of 54** (4 of the 10 bot) |
| Break-even win rate | **77.2%** (unchanged; both sides halve) |

`MIN_REWARD_RISK=1.5` makes TP exactly 1.5x the stop on every recorded
trade. To keep TP at or below 4.00, the stop must be at or below
**2.67**; **none of the 54 recorded stops is** (the smallest is 3.71).
The four bot trades that pass the 25% cap have TPs of 5.56-6.59; capping
them at 4.00 gives reward:risk of 0.91-1.08, so `REWARD_RISK` refuses
them too. **All four rules together pass zero trades.**

Two readings, both recorded rather than guessed:

1. **If $0.30-$4.00 is a take-profit band**, it requires a new stop
   policy of roughly 3-40 pips (0.20-2.67 at RR 1.5). The instruction
   was that stops stay; this is a strategy change, not a gate tweak.
2. **If it is the expected per-trade P/L**, the recorded 0.01-lot wins
   are +1.84 and +2.27 (inside the band), but the losses are -4.43 to
   -11.93 (outside it, on the loss side). The band is met by the wins
   and missed by every stop.

Replaying at 0.01 lots does not rescue the edge: bot 10 sums **-51.47**
and is ruined on the **4th bot stop**; All 54 sums -20.08 and is ruined
at close 26. The 5,000-path Monte Carlo at 0.01 gives bot **100% ruin**
(median ruin trade 4) and All 54 **24.72% / 58.66% / 81.48%** within
20/50/100. Halving the lot delays ruin; it does not change a 20% win
rate against a 0.30 payoff.

**No build. No gate, stop, threshold or config change. No restart.**
The next decision is the stop/TP policy: accept the recorded 1.5R
targets at 0.01 lots (wins of 5.56-17.80), or authorise a tighter-stop
design that can produce a 0.30-4.00 band.

### 11. "ITS LOSS SHOULD BE VERY LOW" - WHAT THAT REQUIRES

At 0.01 lots the recorded stops lose **3.71-11.87 USD**, which is
**18.5%-59.3%** of 20.00 (median 38.1%). That is not low by any
reading. There is no smaller lot: 0.01 is the broker minimum. So a
lower loss needs one of two levers, and only one of them is a sizing
decision rather than a strategy change.

**Lever 1 - a bigger balance, same stops.** The dollar loss stays the
same; the fraction falls.

| One stop should be... | Balance needed at 0.01 lots (min / median / max stop) |
|---|---|
| within the existing 3% daily cap (0.60 at 20.00) | **123.67 / 254.00 / 395.67** |
| at most 5% of the account | 74.20 / 152.40 / 237.40 |
| at most 2% of the account | 185.50 / 381.00 / 593.50 |

At 0.02 lots every figure doubles. The 3% daily cap is the binding
constraint, and it is **8.3x stricter than the 25% gate**: at 20.00 it
allows a 0.60 loss, which at 0.01 lots is a **5.3-pip stop** after the
0.65 pips of spread and slippage. The recorded stops are 37-119 pips,
so the existing risk rule and the broker's minimum lot are 7-22x
apart. **Keeping the 3% cap and getting a low loss means funding
roughly 124-396 USD at 0.01 lots**, not changing the strategy.

**Lever 2 - a tighter stop at 20.00.** This is a stop-policy change,
which the original instruction said not to make. The MAE/MFE data
shows what it would have done, at 0.01 lots with the TP kept at 1.5x
the new stop (pessimistic order: stop first when both were touched):

| Stop | Loss per trade | Bot 10 net | Bot end | All 54 net | All 54 end |
|---|---|---|---|---|---|
| 10 pips (1.00) | **1.07 (5.3%)** | -5.65 | 14.35 | -12.51 | 7.49 |
| 20 pips (2.00) | 2.07 (10.3%) | -12.41 | 7.59 | -15.16 | 4.84 |
| 30 pips (3.00) | 3.07 (15.3%) | -20.41 | **-0.41 (ruin @7)** | -16.70 | 3.30 |
| 40 pips (4.00) | 4.07 (20.3%) | -28.41 | **-8.41 (ruin @5)** | -24.23 | -4.23 |

The 10-pip row is the best case: all **8 bot losses had MAE 42-117
pips**, so a 10-pip stop caps them at 1.07; the two wins had MFE 19.9
and 24.2 pips, so a 15-pip target still wins 1.43 each. Net is still
**-5.65 over 10 trades** (2 wins at +1.43, 8 losses at -1.07). The
break-even win rate is **42.6%**, and the bot delivered **20%**.

**The conclusion does not depend on size.** The bot's expectancy is
`(2 x 0.44R + 2 x 0.60R - 8 x 1R) / 10 = -0.696R` per trade. A smaller
lot, a tighter stop or a bigger balance changes how fast that is
realised; none of them changes its sign. "Very low loss" is achievable
as a **dollar or percentage** target, but not as a **positive
expectancy** target with this sample.

**No build. The missing definition is whether "very low" means a
percentage of the account (then fund 124-396 at 0.01) or the lowest
possible dollar loss at 20.00 (then authorise a 10-pip stop, which
still loses on the sample).**

---

## 0p. 2026-10-27 08:25 UTC - low-threshold replay, the record-only design, and a per-run MANUAL_CLOSE counter

> ## RUN STATUS: **NO LIVE CHANGE. NO RESTART. NO ORDER. NOTHING BUILT FROM ITEM 2.**
> ### BOOK FLAT: 0 open, 50 closed, balance 10,560.12. `RUN_AUTOPROFIT_2026-10-27` = 16 closes, **14 OPERATOR / 2 BOT** (87.5% contaminated).
> ### REPLAY VERDICT: **NO VARIANT HELPS. THE 8 BOT TRADES ARE UNCHANGED UNDER ALL FIVE. NO `RUN_BREAKEVEN`.**
> ### ITEM 3 IS BUILT: `source` now reads `closed_by`/`close_kind`, and a per-run MANUAL_CLOSE counter is on the Control panel and in the watcher status line. **It activates at the next restart.**

### 1. WHAT WAS REPLAYED, AND ON WHAT

The user asked for the 46-trade sample, so the replay used the frozen
08:00:34Z snapshot, not the live ledger. The ledger has since moved to
50 closes; the four later tickets are reported in section 5, not in the
replay.

| Item | Value |
|---|---|
| Snapshot | `paper_account_rating_20261027_080153.json`, saved 2026-10-27T08:00:34Z |
| Trades | 46 closed (1000002-1000035 = 34 earlier; 1000036-1000047 = 12 in the run) |
| Split by closer | **8 bot (STOP) / 38 operator** |
| Open at snapshot | 2 (`1000048`, `1000049`), balance 10,560.00 |
| 1R | `abs(entry - stop) / pip * pip_value * lots`, the `paper/metrics.py` definition |
| Path | read-only `mt5.copy_ticks_range(XAUUSDz, opened-5s, closed+5s, COPY_TICKS_ALL)`, mid = (bid+ask)/2 |
| Resting cost | `(spread_pips/2 + slippage_pips) * pip_value * lots` = **0.455** on 0.07 lots, the same formula `_close(slip=False)` uses; about **0.015R** on a 31-dollar 1R |
| Variants | BE at +0.20R/+0.25R/+0.30R; trailing 0.15R and 0.20R behind the best |
| Not touched | no order, no close, no config change, no restart, no edit to `paper_account.json` |

The rules, stated exactly because the results depend on them:

* **Breakeven** arms once the best price is `t` beyond entry, then moves
  the stop **once** to `entry ± cost_price`. It never moves back.
* **Trailing** keeps the stop at `best ∓ d` and only arms once the best
  is `d` beyond entry, so it starts at breakeven and is never tighter
  than the original stop on the entry side.
* A stop is resolved **before** a target on the same tick, which is the
  broker's own pessimistic ordering.
* When a variant does not fire, the trade keeps its booked result.
  MFE/MAE are measured only to the actual close: for an operator close,
  later movement is not counted, because the trade did not experience it.

### 2. RESULTS - THE ONLY CLEAN READ IS THE 8 BOT TRADES

**Bot-resolved, 8 trades (STOP only). Every variant is identical.**

| Variant | Trades | Win rate | Avg win | Avg loss | Net R | PF | Net $ |
|---|---|---|---|---|---|---|---|
| Original | 8 | **0.0%** | — | -1.011R | **-8.087R** | **0.00** | -389.06 |
| BE@0.20R | 8 | 0.0% | — | -1.011R | **-8.087R** | 0.00 | -389.05* |
| BE@0.25R | 8 | 0.0% | — | -1.011R | **-8.087R** | 0.00 | -389.05* |
| BE@0.30R | 8 | 0.0% | — | -1.011R | **-8.087R** | 0.00 | -389.05* |
| TRAIL@0.15R | 8 | 0.0% | — | -1.011R | **-8.087R** | 0.00 | -389.05* |
| TRAIL@0.20R | 8 | 0.0% | — | -1.011R | **-8.087R** | 0.00 | -389.05* |

\* one cent of rounding on two tickets (`-1.006` filled at the stop in
the simulation versus `-1.005` booked). **No variant fires on a bot
trade.** The best bot excursion in the book is **0.141R**, below the
lowest trigger (0.15R). The stops were reached before any threshold
was, so no stop-management rule on this list can change these eight
results at all.

**Operator-closed, 38 trades.** These numbers describe a person's exit
decisions, not the strategy. They are shown because the user asked for
the split, not because they are evidence about entries.

| Variant | Trades | Win rate | Avg win | Avg loss | Net R | PF | Net $ |
|---|---|---|---|---|---|---|---|
| Original | 38 | 81.6% | +0.177R | -0.185R | **+4.202R** | 4.24 | +221.30 |
| BE@0.20R | 38 | 81.6% | +0.163R | -0.185R | **+3.758R** | 3.90 | +191.04 |
| BE@0.25R | 38 | 81.6% | +0.177R | -0.185R | **+4.202R** | 4.24 | +221.30 |
| BE@0.30R | 38 | 81.6% | +0.177R | -0.185R | **+4.202R** | 4.24 | +221.30 |
| TRAIL@0.15R | 38 | 78.9% | +0.125R | -0.162R | **+2.442R** | 2.88 | +112.27 |
| TRAIL@0.20R | 38 | 78.9% | +0.159R | -0.163R | **+3.459R** | 3.65 | +171.74 |

**All 46 (mixed - included only so the arithmetic reconciles).**

| Variant | Trades | Win rate | Avg win | Avg loss | Net R | PF | Net $ |
|---|---|---|---|---|---|---|---|
| Original | 46 | 67.4% | +0.177R | -0.626R | **-3.885R** | 0.59 | -167.76 |
| BE@0.20R | 46 | 67.4% | +0.163R | -0.626R | **-4.328R** | 0.54 | -198.01 |
| BE@0.25R | 46 | 67.4% | +0.177R | -0.626R | **-3.885R** | 0.59 | -167.75 |
| BE@0.30R | 46 | 67.4% | +0.177R | -0.626R | **-3.885R** | 0.59 | -167.75 |
| TRAIL@0.15R | 46 | 65.2% | +0.125R | -0.587R | **-5.645R** | 0.40 | -276.79 |
| TRAIL@0.20R | 46 | 65.2% | +0.159R | -0.587R | **-4.628R** | 0.51 | -217.31 |

### 3. WHAT FIRED, AND WHY IT MADE THINGS WORSE

| Variant | Fires (real) | Improved | Worsened | Change |
|---|---|---|---|---|
| BE@0.20R | 2 | 0 | 2 | **-0.444R** |
| BE@0.25R | 0 | 0 | 0 | 0.000R |
| BE@0.30R | 0 | 0 | 0 | 0.000R |
| TRAIL@0.15R | 15 | 4 | 11 | **-1.760R** |
| TRAIL@0.20R | 5 | 0 | 5 | **-0.743R** |

Every fire is on an **operator-closed** trade. None is on a bot trade.
The individual cases, so the mechanism is visible:

* **BE@0.20** converted two winners into scratches:
  `1000012` +0.121R → 0.000R and `1000022` +0.323R → 0.000R.
* **TRAIL@0.15** cut the two best trades in the book:
  `1000011` +0.428R → +0.022R, and `1000028`/`1000029`
  +0.347R → +0.010R each.
* **TRAIL@0.20** still cut the leaders:
  `1000022` +0.323R → +0.026R, `1000023` +0.344R → +0.061R,
  `1000012` +0.121R → -0.005R.

The reason is structural, not bad luck: these trades were flattened by
the operator **before** they ran far, so their MFE is small and
one-sided. A trailing stop at 0.15-0.20R sits inside normal noise at
that size, and the book's median MFE is far below 0.5R. The thresholds
the user asked for are not "tight"; relative to this sample's excursion
distribution they are at the top of it.

**Verdict: no breakeven or trailing rule from this list is worth a live
change on this evidence. The bot-resolved sample is 8 losses, already
resolved, and every variant leaves it untouched. Nothing was changed.**

### 4. ITEM 2 - RECORD-ONLY DECISION CAPTURE (DESIGN ONLY, NOT BUILT)

The goal is to make steps 2 and 3 of the rating study judgeable without
changing a single decision. Everything below is a **persistence
change**, off by default, and must not be read by any gate.

**What is recorded, per trade**

```jsonc
{
  "ticket": 1000052, "signal_id": 5896, "run_label": "RUN_STANDARD_...",
  "decided_at": 1793084943.28, "direction": "SELL",
  "trigger_candle": {
    "M15": {"time": 1793084400, "open": 4001.2, "high": 4003.8,
            "low": 3999.9, "close": 4000.4, "age": 0},
    "M5":  {"...": "the bar the M5 pattern formed on, same shape"},
    "M1":  {"...": "the bar the M1 pattern formed on, same shape"}
  },
  "zone": {
    "level_id": "M15:FLIP:4000.119", "price": 4000.119, "type": "FLIP",
    "side": "above", "distance_price": 0.212, "distance_atr": 0.033,
    "touches": 2, "strength": 50, "source_timeframe": "M15"
  },
  "ltf": {
    "M1": {"available": true, "swing_high": 4002.4, "swing_low": 3998.1,
           "last_swing_high_time": 1793084340, "last_swing_low_time": 1793084280,
           "structure": "CHoCH", "structure_direction": "BEARISH",
           "broke": true, "trigger_close": 4000.4, "next_close": 3999.6},
    "M5": {"available": true, "...": "same fields"}
  },
  "path": [
    {"t": 1793084943.3, "mid": 4000.31, "r": 0.00, "mfe_r": 0.00, "mae_r": 0.00},
    {"t": 1793084946.3, "mid": 3999.90, "r": 0.12, "mfe_r": 0.12, "mae_r": 0.00}
  ],
  "exit": {"t": 1793085120.0, "price": 3999.1, "reason": "STOP",
           "closed_by": "bot", "r": -0.98},
  "costs": {"spread_pips": 0.5, "slippage_pips": 0.4, "exit_cost": 0.46}
}
```

Field notes that matter:

* `age` already exists in the in-memory pattern dict (the detector
  stamps it) and is thrown away when only the name is written. The
  recorder keeps it **and** the candle it refers to.
* `zone.level_id` must be minted (`"{source_timeframe}:{type}:{price:.3f}"`)
  because `key_levels.all_levels` has **no id field**. Without one, two
  tests of the same price cannot be told apart from two different
  zones at the same price.
* `ltf.broke` is `true` only for a BOS/CHoCH **in the trade's
  direction**; a break the other way is recorded as `false` plus the
  event, so the field cannot be read as "some break happened".
* Missing data is `available: false` / `null`, never `false`. This is
  the defect the current schema has: an absent M1 series would
  otherwise look like "no break".
* The top-level `analysis["structure"]` is built from **H1** candles
  (`analysis/__init__.py:551-552`), not M1/M5. The LTF structure has to
  be computed per timeframe and carried in `timeframes[tf]["structure"]`.

**Files, and exactly what changes**

| File | Change |
|---|---|
| `config.py` | `RECORD_DECISIONS = False`, `RECORDING_DIR = data/recording`, `RECORDING_MAX_POINTS = 5000` |
| `analysis/__init__.py` | `analyse_timeframe()` (line 25) adds `last_candle` (OHLC+time) and `structure` (`structure.read_structure(candles)`) to every timeframe payload. No provider call, no gate reads it |
| `patterns/engine.py` | `detect()` / `_pattern()` attach `candle` = the OHLC of the bar the pattern formed on, beside the existing `age` |
| `paper/recording.py` | **new**: `mint_level_id()`, `pick_zone()`, `capture_entry(analysis, signal)`, `path_point()`, `append_path()`, `write_decision()`, `storage_report()`. Pure, no decisions |
| `core/signals.py` | `open_position()` (line ~601) passes `decision_record=recording.capture_entry(...)` to the broker; `update_all()`/`enforce_exits()` pass the mark through |
| `paper/broker.py` | `PaperPosition` gains `decision`/`path`; `update()` appends a point (cap enforced); `_close()` appends the exit point and flushes; `to_dict()` carries both |
| `paper/persistence.py` | `position_to_dict()` whitelist adds `decision`/`path`; `position_from_dict()` defaults them for old snapshots |
| `tests/test_decision_recording.py` | **new**, 11 checks, below |

**Tests that can fail** (each names the defect it catches):

1. `trigger candle matches the pattern bar` - OHLC at `age=a` equals
   `candles[-1-a]`; fails if the wrong bar is stamped.
2. `age survives to the record` - integer 0-5, not `None`; fails on
   today's names-only path.
3. `zone is the level on the trade side` - BUY picks the nearest
   support at/below, SELL the nearest resistance at/above; distance in
   ATR uses the same ATR the gate used; a wrong-side entry records a
   negative distance and `side="wrong"` instead of being dropped.
4. `no levels is recorded as none` - `zone=None` + a reason string, no
   exception.
5. `LTF break is directional` - synthetic M1 closes below the last
   swing low: `broke=true` for a SELL, `false` for a BUY; fails if any
   break counts.
6. `missing LTF is unavailable, not false` - `available=false`,
   `broke=null`.
7. `path has every mark and the exit` - N updates produce N+1 points
   (entry included), the last equals the close price and reason, and
   stop-before-target ordering survives.
8. `path cap truncates and says so` - 6,000 updates -> 5,000 points,
   `truncated=true`, `dropped=1000`.
9. `persistence round-trip keeps the record` - save/load preserves
   `decision` and `len(path)`; a pre-recorder snapshot loads with
   `{}`/`[]`.
10. `recording does not change the decision` - with it on and off,
    plan/lots/stop/target/decision are identical, and a deep-copy of
    `analysis` before/after `capture_entry` proves no mutation.
11. `recording off writes nothing` - no directory, no bytes.

**Storage cost** (measured against the 46-trade durations)

| Item | Size |
|---|---|
| Entry snapshot | ~1.1-1.4 KB (zone, three trigger candles, M1/M5 swings) |
| Path point | ~90-140 B (`t`, `mid`, `r`, `mfe_r`, `mae_r`) |
| Median trade, 174 s at the 3 s scan cadence | **58 points, ~8 KB** |
| Mean trade, 501 s | 168 points, ~24 KB |
| Longest trade, 3,556 s | 1,186 points, ~166 KB |
| Whole 46-trade book | 7,713 points, **~1.05 MB** at 140 B |
| 50-trade run | **~0.5-1.5 MB** |
| Per-trade cap, 5,000 points | ~700 KB; truncation flagged |
| A year at 20 trades/day | ~100-300 MB |

JSONL, one `decisions.jsonl` per run plus `paths/<ticket>.jsonl`, so a
crash loses at most the last line and nothing needs a migration. SQLite
would add ~20% and a schema; the data is append-only, so JSONL is the
cheaper shape.

**Cost of the change, stated plainly:** it touches the analysis payload
and the broker's update path, which are on the trading path. The
mitigation is the purity test (#10), the default-off flag, and the rule
that no gate may read any of these fields. It is still not free, and it
is not approved.

### 5. ITEM 3 - THE MANUAL_CLOSE COUNTER (BUILT, ACTIVATES AT RESTART)

The defect, measured: the running server's `/api/paper/activity` says

```
OPEN=0 CLOSED=50 BOT=50 MANUAL=0
```

for a ledger whose own records say **42 operator closes and 8 bot
stops**. The classifier inferred `source` from whether a pattern name
contained `"MANUAL"`. A CLOSE ALL is `closed_by=operator` while every
pattern name is a strategy pattern, so 42 hand closes were credited to
the strategy and the panel's 67% win rate was an artefact.

What changed:

| File | Change |
|---|---|
| `server.py` | `_paper_close_source()` reads `closed_by`, then `close_kind`, then the reason list, then the old pattern-name test only for pre-`closed_by` rows. Returns `bot` / `manual` / `unknown`. Summary now carries `manual_closed`, `unknown_closed`, `run_label`, `run_closed`, `run_bot_closed`, `run_manual_closed`, `contaminated`. Rows carry `closed_by`/`close_kind` |
| `server.py` | `_paper_run_marker()` / `_in_paper_run()` read `storage/session_run.json` - the same boundary the watcher uses for the 50-trade count, so the two cannot disagree. `first_ticket` is the boundary, with `started_at` as fallback |
| `tools/autopilot_watch.py` | `manual=<n>` added to the one-line status and console summary; a `RUN CONTAMINATED: n operator close(s) of m` alert |
| `frontend/src/views/Control.jsx` | `Operator closes (run)` stat, red when non-zero, **`-` when the server cannot report it** (a 0 would claim a clean run it never checked); note text corrected from "manual trades" to operator closes and points at the run |
| `frontend/dist` | rebuilt (gitignored), so the panel change is live on refresh |
| `tests/test_close_attribution.py` | section 7: 3 tests, 22 checks. **70 passed, 0 failed.** `tests/test_exposure.py` still **52 passed, 0 failed** |

Correct classification of the live ledger, using the new function
against the snapshot and the run marker:

| Set | Closes | Bot | Operator | Contaminated |
|---|---|---|---|---|
| Frozen 08:00Z snapshot | 46 | 8 | 38 | run 10/12 |
| Live 08:22Z | 50 | 8 | 42 | **run 14/16** |
| Pre-run (1000002-1000035) | 34 | 6 | 28 | yes |
| `RUN_AUTOPROFIT_2026-10-27` | 16 | 2 | **14** | **yes** |

The Close-all button is untouched. No gate, threshold or risk setting
was altered.

**Activation:** the Python change is in the file, not in the running
process. Until the next restart the API still returns `BOT=50
MANUAL=0`, and the new panel shows `-` for the run counter rather than
a false zero. The watcher line shows `manual=?` until that process is
also restarted. **The book is flat now, so the restart is permitted -
it was not performed, because it was not asked for.**

The live run's 4 latest closes are all operator CLOSE ALL:
`1000048` +0.79 (0.02R), `1000049` +0.15 (0.00R), `1000050` +0.08
(0.00R), `1000051` -0.90 (-0.02R). They are outside the 46-trade
replay, and they are four more operator exits.

### 6. ITEM 4 - RECOMMENDATION: A STANDARD-PROFILE RUN, STARTED AT THE NEXT FLAT RESTART

The 46 trades being rated are **all `profile=EXPLORER`**, and all 46
carry a non-empty `would_have_blocked` list. `ENTRY_LOCATION` is in
`explorer.RELAXED_GATES`, and `config.ENTRY_LOCATION_ATR = 0.35` - the
exact threshold the rating study used. So the explorer book cannot
answer the location question by construction: the gate that would
refuse a far or wrong-side entry was computed and ignored.

Recommendation, in this order, **only after approval**:

1. Confirm 0 open positions (true at 08:22Z; re-check immediately
   before acting).
2. `python explorer.py off`; confirm `ALGOCORTEX_EXPLORER` is unset
   and `data/explorer_state.json` is cleared. Explorer and experiment
   must not both be active - the engine halts if they are.
3. Write a new `storage/session_run.json`:
   `run_label="RUN_STANDARD_2026-10-27"`, `first_ticket` = the next
   ticket, `started_at`, `baseline_closed=50`, `baseline_balance`.
4. Restart, then verify the first new trade is `profile=STANDARD` with
   `would_have_blocked=[]`.
5. Leave `RECORD_DECISIONS=False` until the recorder in section 4 is
   approved.

Labelling rules for every later report:

* `profile=EXPLORER` (the 50 closes here, 16 of them in
  `RUN_AUTOPROFIT_2026-10-27`) is **one book**;
* `profile=STANDARD` is **another**;
* the Version-1 50-trade sample excludes explorer trades by design
  (`explorer.py` docstring), and the two must never be pooled;
* within either book, only `bot` closes count for strategy statistics;
  `manual` closes are counted and reported beside them.

Set expectations honestly: on the last 46 entries, the 0.35 ATR rule
would have refused **37 of 46** (27 farther than 0.35 ATR, 10 on the
wrong side of the level). The 9 that passed were **-1.728R net with
three full stops**, so "fewer trades" is not automatically "better".
A standard run will take far longer to reach 50 closes, and the
counter will show whether a person contaminated it.

Keep `MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, the stops, the
3.0% daily loss limit and the sizing exactly as they are.

### 7. LIMITS OF THIS ROUND - STATED, NOT BURIED

* **46 trades, one instrument, one day, 5 distinct level pairs, 10
  distinct ATR values.** Group sizes are 8 and 38. A single trade moves
  a group's net R by a full point.
* **38 of 46 exits were chosen by a person.** The operator-book results
  measure exit behaviour as much as setup quality. The only clean
  strategy sample is 8 stops.
* **No fills between ticks.** The path is sampled from the tick
  archive; a stop and a target inside one gap resolve stop-first, and
  the stop is assumed filled at the level. Real slippage on a gap would
  be worse.
* **Breakeven is modelled once, to entry ± cost**, not trailed after
  arming. A different BE implementation would produce different
  numbers; this one is the conservative, standard reading.
* **The 4 closes after 08:00Z are not in the replay.** The ledger is
  now 50, not 46.
* **The replay is measurement only.** No threshold, gate, stop, size or
  risk setting was changed; no `RUN_BREAKEVEN` was created.

### 8. WHAT WAS DONE TO THE REPO

* `server.py`: `_paper_close_source`, `_paper_run_marker`,
  `_in_paper_run`; activity rows and summary per section 5.
* `tools/autopilot_watch.py`: `manual=` in the status line and console
  summary; run-contamination alert.
* `frontend/src/views/Control.jsx`: run operator-close stat and
  corrected note; `frontend/dist` rebuilt.
* `tests/test_close_attribution.py`: section 7 (3 tests, 22 checks) and
  a `_fresh()` hygiene fix that drops a leaked `_risk_gate` override.
* `docs/HANDOFF.md`: this section.
* **Not done:** the recorder (item 2), any restart, any order, any
  gate/threshold/risk change, any CLOSE ALL.

### 9. SIDE EFFECT OF THIS ROUND - 21 TEST ROWS IN THE LIVE `outcomes` TABLE

This is disclosed because it changes a figure the watcher prints, and
because it was avoidable.

`tests/_isolation.py` redirects `config.DATA_DIR`, the audit dir, the
journal dir, the control dir and the governor state. It does **not**
redirect `config.DATABASE_PATH`, which is a module constant bound when
`config` is imported. Three executions of `tests/test_close_attribution.py`
(sections 1-2 call `signals.close_position`, which calls
`db.record_outcome`) therefore wrote fabricated rows into the LIVE
`data/algo_cortex.db`:

| Item | Value |
|---|---|
| Rows | **21**, ids **135-155** |
| Written at | 08:17:30Z, 08:18:18Z, 08:18:32-33Z (three runs of the file) |
| Tickets | `1000002`, `1000003` - pre-run tickets whose real closes are 2026-10-24..26 |
| Profit | the test fixtures: -0.45, -56.91, 83.09 |
| Origin | `bot` |

**What it affects:** `tools/autopilot_watch.py` counts
`outcomes WHERE closed_at >= run start`, so the 08:22 status line reads
`closed_this_run=37` for a run that has 16 closes. 16 real + 21 test
rows. **What it does not affect:** the broker, the balance, the ledger
(`data/paper_account.json`) and the dashboard activity panel all read
the snapshot, not `outcomes`; no strategy statistic in this document
comes from `outcomes`. The engine's governor keeps its own state file,
which was redirected during the tests.

**Not cleaned up.** Deleting rows from a live database is a state
change, so it needs the user's word even though the rows are known to be
fabricated. If approved:

```sql
DELETE FROM outcomes
 WHERE id BETWEEN 135 AND 155
   AND ticket IN (1000002, 1000003)
   AND closed_at >= 1793084943.27;   -- storage/session_run.json started_at
```

then `SELECT COUNT(*) FROM outcomes WHERE ticket IN (1000002,1000003)
AND closed_at >= 1793084943.27` must return 0, and the watcher's next
pass should report `closed_this_run=16`.

**Prevention, also not done in this round:** `tests/_isolation.py`
should point `config.DATABASE_PATH` at `Path(_TEMP)/"algo_cortex.db"`
and drop any cached `storage.db` singleton, so a targeted test cannot
write to the live database. That edit changes a helper shared by the
whole suite, and this round was limited to targeted tests, so it is
proposed rather than applied.

---

## 0o. 2026-10-27 07:45 UTC - MFE/MAE, STOP-threshold reach, and the breakeven/trailing replay

> ## RUN STATUS: **NO LIVE CHANGE. NO RESTART. NOTHING BUILT.**
> ### RUN_AUTOPROFIT_2026-10-27 IS **CONTAMINATED**: 8 OF 10 CLOSES ARE OPERATOR CLOSES
> ### REPLAY VERDICT: **INERT - 0/44 TRADES REACHED +0.5R. NO `RUN_BREAKEVEN` RECOMMENDED.**
> The 07:44:20 snapshot is flat: 0 open, balance 10,545.78, 44 closed
> (34 earlier + 10 in the run). The only strategy exits in the run are
> `1000036` and `1000037`, both STOP. Everything else in the run was
> closed by a person from the dashboard.

### 1. WHAT WAS MEASURED, AND HOW

Two questions only: how far each closed trade actually ran in its
favour and against it, and whether moving the stop at +0.5R would have
helped.

| Item | Value |
|---|---|
| Sample frozen at | 2026-10-27T07:44:20Z, `paper_account.json` copied to a temp snapshot |
| Trades | 44 closed (1000002-1000035 = 34 earlier; 1000036-1000045 = 10 in this run) |
| Open | 0 - the book was flat when the snapshot was taken |
| 1R | `abs(entry - stop) / pip * pip_value * lots`, the same definition `paper/metrics.py` uses |
| Net R | booked `profit / 1R`. Entry cost already sits inside the entry price, so a clean stop-out is about **-1.01R**, not -1.00R |
| Price path | read-only `mt5.copy_ticks_range(XAUUSDz, opened-5s, closed+5s, COPY_TICKS_ALL)`, mid = (bid+ask)/2 |
| Coverage | **44/44 trades** had ticks spanning their whole life |
| Protection | **44/44** carried a non-null `stop_loss` and `take_profit`; no trade was opened without them |
| Costs | a resting exit is charged `(spread_pips/2 + slippage_pips) * pip_value * lots`, the same formula `_close()` uses when `slip=False`. The 36 operator closes show `exit_cost=0` because the cost is already inside the market exit price |
| Not touched | no order, no close, no config change, no restart, no edit to `paper_account.json` |

MFE and MAE are measured on the **mid** from the first tick at or after
the open to the last tick at or before the close. That is the same
price `enforce_exits()` feeds to `broker.update_all()`.

### 2. PER-TRADE MFE / MAE, CLOSE AND COST

`OP` = closed by a person from the dashboard; `BOT` = the bot's own
protective order. `cost $` is the booked `exit_cost`; `in px` means the
market close already paid the spread and the ledger records none
separately. `(a)` and `(b)` are defined in section 5.

| # | ticket | dir | close / by | entry | stop | target | cost $ | MFE R | MAE R | orig R | (a) BE R | (b) trail R |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1000002 | BUY | CLOSE ALL / OP | 4000.263 | 3992.628 | 4011.717 | in px | 0.22 | 0.03 | 0.25 | 0.25 | 0.25 |
| 2 | 1000003 | BUY | CLOSE ALL / OP | 4000.240 | 3992.628 | 4011.659 | in px | 0.22 | 0.03 | 0.25 | 0.25 | 0.25 |
| 3 | 1000004 | BUY | CLOSE ALL / OP | 4002.106 | 3992.628 | 4016.324 | in px | 0.17 | 0.79 | 0.02 | 0.02 | 0.02 |
| 4 | 1000005 | BUY | CLOSE ALL / OP | 4002.201 | 3992.628 | 4016.562 | in px | 0.16 | 0.80 | 0.01 | 0.01 | 0.01 |
| 5 | 1000006 | BUY | OPERATOR FLAT FOR RESTART / OP | 4001.865 | 3992.699 | 4015.614 | in px | 0.03 | 0.25 | -0.37 | -0.37 | -0.37 |
| 6 | 1000007 | BUY | OPERATOR FLAT FOR RESTART / OP | 4002.046 | 3992.699 | 4016.067 | in px | 0.01 | 0.27 | -0.38 | -0.38 | -0.38 |
| 7 | 1000008 | BUY | STOP / BOT | 3998.694 | 3992.699 | 4007.687 | 0.46 | 0.14 | 0.97 | -1.01 | -1.01 | -1.01 |
| 8 | 1000009 | BUY | STOP / BOT | 3998.667 | 3992.699 | 4007.619 | 0.46 | 0.14 | 0.97 | -1.01 | -1.01 | -1.01 |
| 9 | 1000010 | BUY | CLOSE ALL / OP | 3991.718 | 3982.210 | 4005.981 | in px | 0.27 | 0.25 | 0.26 | 0.26 | 0.26 |
| 10 | 1000011 | BUY | CLOSE ALL / OP | 3990.171 | 3980.663 | 4004.434 | in px | 0.43 | 0.08 | 0.43 | 0.43 | 0.43 |
| 11 | 1000012 | BUY | OPERATOR FLAT FOR MIG RELOAD / OP | 3994.407 | 3984.899 | 4008.670 | in px | 0.20 | 0.07 | 0.12 | 0.12 | 0.12 |
| 12 | 1000013 | BUY | OPERATOR FLAT FOR MIG RELOAD / OP | 3994.667 | 3985.159 | 4008.930 | in px | 0.18 | 0.10 | 0.09 | 0.09 | 0.09 |
| 13 | 1000014 | BUY | CLOSE ALL / OP | 3995.356 | 3985.848 | 4009.619 | in px | 0.18 | 0.28 | 0.23 | 0.23 | 0.23 |
| 14 | 1000015 | BUY | CLOSE ALL / OP | 3995.457 | 3985.949 | 4009.720 | in px | 0.17 | 0.29 | 0.22 | 0.22 | 0.22 |
| 15 | 1000016 | BUY | CLOSE ALL / OP | 3996.498 | 3992.715 | 4002.174 | in px | 0.22 | 0.34 | 0.41 | 0.41 | 0.41 |
| 16 | 1000017 | BUY | CLOSE ALL / OP | 3996.605 | 3992.715 | 4002.441 | in px | 0.19 | 0.35 | 0.37 | 0.37 | 0.37 |
| 17 | 1000018 | BUY | CLOSE ALL / OP | 3997.615 | 3992.715 | 4004.966 | in px | 0.06 | 0.01 | 0.21 | 0.21 | 0.21 |
| 18 | 1000019 | BUY | CLOSE ALL / OP | 3997.874 | 3992.715 | 4005.614 | in px | 0.01 | 0.04 | 0.08 | 0.08 | 0.08 |
| 19 | 1000020 | BUY | STOP / BOT | 3998.318 | 3992.715 | 4006.724 | 0.46 | 0.07 | 0.99 | -1.01 | -1.01 | -1.01 |
| 20 | 1000021 | BUY | STOP / BOT | 3997.916 | 3992.715 | 4005.719 | 0.46 | 0.12 | 0.99 | -1.01 | -1.01 | -1.01 |
| 21 | 1000022 | BUY | CLOSE ALL / OP | 3990.811 | 3980.983 | 4005.554 | in px | 0.36 | 0.77 | 0.32 | 0.32 | 0.32 |
| 22 | 1000023 | BUY | CLOSE ALL / OP | 3990.598 | 3980.770 | 4005.341 | in px | 0.38 | 0.75 | 0.34 | 0.34 | 0.34 |
| 23 | 1000024 | BUY | CLOSE ALL / OP | 3993.768 | 3983.228 | 4009.578 | in px | 0.22 | 0.13 | 0.12 | 0.12 | 0.12 |
| 24 | 1000025 | BUY | CLOSE ALL / OP | 3993.064 | 3983.228 | 4007.818 | in px | 0.31 | 0.03 | 0.20 | 0.20 | 0.20 |
| 25 | 1000026 | BUY | STOP / BOT | 3995.094 | 3983.228 | 4012.893 | 0.46 | 0.06 | 1.10 | -1.01 | -1.01 | -1.01 |
| 26 | 1000027 | BUY | STOP / BOT | 3994.904 | 3983.228 | 4012.418 | 0.46 | 0.07 | 1.10 | -1.01 | -1.01 | -1.01 |
| 27 | 1000028 | BUY | CLOSE ALL / OP | 4012.733 | 4005.706 | 4023.274 | in px | 0.36 | 0.15 | 0.35 | 0.35 | 0.35 |
| 28 | 1000029 | BUY | CLOSE ALL / OP | 4012.733 | 4005.706 | 4023.274 | in px | 0.36 | 0.15 | 0.35 | 0.35 | 0.35 |
| 29 | 1000030 | BUY | CLOSE ALL / OP | 4015.133 | 4005.865 | 4029.036 | in px | 0.11 | 0.11 | 0.09 | 0.09 | 0.09 |
| 30 | 1000031 | BUY | CLOSE ALL / OP | 4015.106 | 4005.865 | 4028.968 | in px | 0.11 | 0.11 | 0.06 | 0.06 | 0.06 |
| 31 | 1000032 | BUY | CLOSE ALL / OP | 4015.777 | 4005.865 | 4030.646 | in px | 0.03 | 0.02 | -0.01 | -0.01 | -0.01 |
| 32 | 1000033 | BUY | CLOSE ALL / OP | 4015.895 | 4005.865 | 4030.941 | in px | 0.02 | 0.03 | -0.02 | -0.02 | -0.02 |
| 33 | 1000034 | BUY | CLOSE ALL / OP | 4015.780 | 4005.865 | 4030.653 | in px | 0.03 | 0.12 | -0.01 | -0.01 | -0.01 |
| 34 | 1000035 | BUY | CLOSE ALL / OP | 4015.865 | 4005.865 | 4030.866 | in px | 0.02 | 0.12 | -0.02 | -0.02 | -0.02 |
| | | | **RUN_AUTOPROFIT_2026-10-27** | | | | | | | | | |
| 35 | 1000036 | SELL | STOP / BOT | 4000.331 | 4004.723 | 3993.743 | 0.46 | 0.01 | 0.97 | -1.01 | -1.01 | -1.01 |
| 36 | 1000037 | SELL | STOP / BOT | 4000.365 | 4004.723 | 3993.828 | 0.46 | 0.02 | 0.97 | -1.01 | -1.01 | -1.01 |
| 37 | 1000038 | SELL | CLOSE ALL / OP | 4004.790 | 4014.570 | 3990.120 | in px | 0.18 | 0.32 | 0.02 | 0.02 | 0.02 |
| 38 | 1000039 | SELL | CLOSE ALL / OP | 4004.896 | 4014.676 | 3990.226 | in px | 0.19 | 0.31 | 0.03 | 0.03 | 0.03 |
| 39 | 1000040 | SELL | CLOSE ALL / OP | 4004.153 | 4008.943 | 3996.968 | in px | 0.32 | 0.31 | 0.13 | 0.13 | 0.13 |
| 40 | 1000041 | SELL | CLOSE ALL / OP | 4004.179 | 4008.943 | 3997.033 | in px | 0.33 | 0.31 | 0.13 | 0.13 | 0.13 |
| 41 | 1000042 | SELL | CLOSE ALL / OP | 4003.099 | 4008.943 | 3994.333 | in px | 0.12 | 0.07 | 0.09 | 0.09 | 0.09 |
| 42 | 1000043 | SELL | CLOSE ALL / OP | 4003.123 | 4008.943 | 3994.393 | in px | 0.13 | 0.05 | 0.10 | 0.10 | 0.10 |
| 43 | 1000045 | SELL | HUMAN CLOSE / OP | 4002.605 | 4008.943 | 3993.098 | in px | 0.08 | 0.01 | 0.04 | 0.04 | 0.04 |
| 44 | 1000044 | SELL | CLOSE ALL / OP | 4002.267 | 4008.943 | 3992.253 | in px | 0.03 | 0.53 | -0.49 | -0.49 | -0.49 |

Note the run block: **8 of the 10 entries in
`RUN_AUTOPROFIT_2026-10-27` were closed by a person**, 7 with the
dashboard `CLOSE ALL` button and 1 with `HUMAN CLOSE`. Those eight rows
are not strategy results and are excluded from every strategy claim
below.

The engine was **not** stopped for this analysis, so it kept trading: at
07:56:58Z/07:57:01Z it opened `1000046` and `1000047` (SELL 0.07, stop
4008.882). They are outside the frozen snapshot and are not in any figure
here; a later reader should treat this section as "as at 07:44:20Z".

### 3. THE STOP LOSSES: HOW FAR THEY EVER GOT

There are **8 STOP exits** in the whole 44-trade book - six earlier
(1000008/9/20/21/26/27) and two in this run (1000036/37).

| Threshold | STOP losses that reached it | Trades (all 44) that reached it |
|---|---|---|
| +0.25R | **0 / 8** | 9 / 44 |
| +0.50R | **0 / 8** | **0 / 44** |
| +0.75R | **0 / 8** | **0 / 44** |
| +1.00R | **0 / 8** | **0 / 44** |

The nine trades that reached +0.25R were all closed by the operator, and
every one of them stopped there: the largest is `1000011` at **0.43R**.
The nearest a STOP loss ever came to the arm level was **0.14R**.

Per STOP trade, tick-derived:

| Ticket | MFE R | MAE R | Net R | Best favourable price |
|---|---|---|---|---|
| 1000008 | 0.136 | 0.966 | -1.01 | never got past +0.14R |
| 1000009 | 0.141 | 0.966 | -1.01 | never got past +0.14R |
| 1000020 | 0.067 | 0.991 | -1.01 | never got past +0.07R |
| 1000021 | 0.123 | 0.991 | -1.01 | never got past +0.12R |
| 1000026 | 0.057 | 1.100 | -1.01 | never got past +0.06R |
| 1000027 | 0.074 | 1.102 | -1.01 | never got past +0.07R |
| 1000036 | 0.009 | 0.974 | -1.01 | **one tick, then straight to the stop** |
| 1000037 | 0.017 | 0.974 | -1.01 | one tick, then straight to the stop |

The shape is the finding: **these trades did not go into profit and
then give it back.** They went to the stop almost immediately, with a
best favourable excursion of at most 0.14R and an adverse excursion of
roughly a full 1R. A stop that moved to breakeven at +0.5R would not
have been armed on a single one of them.

Worst case in the other direction: the maximum MFE of *any* trade in
the sample is **0.43R** (`1000011`, closed by the operator at 0.43R).
No trade, stopped or not, ever reached +0.5R.

### 4. THE PRICE PATH IS NOT STORED - WHAT IS MISSING, AND THE SMALLEST FIX

What the ledger keeps per trade is `mfe` and `mae` in **pips, rounded
to 0.1**, beside `opened_at`, `closed_at`, entry, exit, stop and
target. What it does not keep:

* **no timestamps on the excursion.** You cannot tell whether +0.3R came
  before or after -0.8R, so "did it ever reach +0.25R *before* the stop?"
  is unanswerable from our own data.
* **no ordering and no path.** Two trades with the same MFE/MAE can have
  opposite shapes: a grind up then a reversal, or a straight drop then a
  bounce. Breakeven and trailing rules care about exactly that
  difference.
* **sampled only at the exit check.** The stored value moves only when
  `update()` is called (~3s), so it misses intrabar spikes; the tick
  replay found stored and tick MFE disagreeing by a mean of 0.03R and a
  maximum of 0.20R (`1000016`: stored 0.42R, tick 0.22R). Neither
  changes the verdict here, but it means the stored number is not a
  substitute for a path.

The replay above did **not** use our ledger for the path. It rebuilt the
path from the terminal's tick archive, read-only. That archive is the
broker's, not ours: it is pruned on the broker's schedule, it depends on
the terminal being installed and logged in, and it is not available at
all if the account is moved. Good enough to answer today's question, not
good enough to be the record.

**Smallest safe way to record it, proposed and not built:**

* a JSONL file per ticket, `logs/paths/<ticket>.jsonl`, one line per
  existing exit-check pass (the same ~3s cadence that already calls
  `update()` - no new timer, no new thread):
  `{"ts":..., "bid":..., "ask":..., "mid":..., "stop":..., "target":..., "mfe":..., "mae":...}`
* appended and flushed as each line is written, so a crash loses at most
  one line rather than the file;
* hard cap ~5,000 lines (~4 hours at 3s) and the file closed on exit;
* the closed record gains one string field, `path_file`, pointing at it -
  a reference, not the samples, so `paper_account.json` does not grow;
* a write failure is logged once per ticket and then the recorder
  disables itself for that ticket. Recording must never raise into
  `enforce_exits()`; a diagnostic that can block a stop-out is worse than
  no diagnostic.

Cost: ~120 bytes per line, ~80 lines for a four-minute trade, ~600KB
worst case. No behaviour change, no new dependency.

### 5. REPLAY - ORIGINAL, (a) BREAKEVEN, (b) TRAILING

Rules, applied to the tick path with the real cost model:

* **(a) breakeven**: when the trade first reaches **+0.5R**, set the stop
  to **entry +/- the round-trip cost** (never to raw entry - that would
  book a loss on a "breakeven" exit). One move only.
* **(b) trailing**: when the trade first reaches **+0.5R**, set the stop
  **0.5R behind the best price since entry**, and keep tightening it as
  the best improves, never loosening.
* pessimistic ordering on every tick: **stop before target**.
* if neither rule fires before the real close, the real close stands.

| Set | Rule | Trades | Win % | Avg win | Avg loss | Net R | PF (R) | Net money |
|---|---|---|---|---|---|---|---|---|
| earlier 34 | original | 34 | 64.7% | +0.217R | -0.572R | **-2.098R** | 0.69 | -118.16 |
| earlier 34 | (a) BE | 34 | 64.7% | +0.217R | -0.572R | -2.098R | 0.69 | -118.15 |
| earlier 34 | (b) trail | 34 | 64.7% | +0.217R | -0.572R | -2.098R | 0.69 | -118.15 |
| run 10 | original | 10 | 70.0% | +0.076R | -0.839R | **-1.987R** | 0.21 | -63.81 |
| run 10 | (a) BE | 10 | 70.0% | +0.076R | -0.839R | -1.987R | 0.21 | -63.81 |
| run 10 | (b) trail | 10 | 70.0% | +0.076R | -0.839R | -1.987R | 0.21 | -63.81 |
| combined 44 | original | 44 | 65.9% | +0.183R | -0.626R | **-4.085R** | 0.56 | -181.97 |
| combined 44 | (a) BE | 44 | 65.9% | +0.183R | -0.626R | -4.085R | 0.56 | -181.96 |
| combined 44 | (b) trail | 44 | 65.9% | +0.183R | -0.626R | -4.085R | 0.56 | -181.96 |
| **strategy exits only** | original | **8** | **0.0%** | n/a | **-1.011R** | **-8.087R** | **0.00** | **-389.06** |
| strategy exits only | (a) BE | 8 | 0.0% | n/a | -1.011R | -8.087R | 0.00 | -389.05 |
| strategy exits only | (b) trail | 8 | 0.0% | n/a | -1.011R | -8.087R | 0.00 | -389.05 |

The `+0.01` on (a)/(b) is rounding of the modelled resting exit cost,
not an improvement.

**The three columns are the same column.** Every one of the 44 replays
exited at the same reason and price as the original, because the +0.5R
arm condition was never satisfied. A rule with zero activations is
neither supported nor refuted by this sample; it is simply **untested**.

The 44-trade line is also not a strategy result: 36 of those trades were
closed by a person. Split by who closed:

| Closer | Trades | Money | Net R |
|---|---|---|---|
| operator | 36 | **+207.09** | +4.001R |
| bot (all STOP) | 8 | **-389.06** | -8.087R |

So the ledger's small overall loss is 36 discretionary closes that
scratched small profits against 8 strategy stops that each lost a full
R. The strategy sample is 0 wins from 8.

**Limitations, stated plainly:**

* **Tiny sample.** 8 real strategy exits, 0 wins. No exit rule can be
  judged on that, with or without a replay.
* **The arm condition never fires**, so (a) and (b) were evaluated on
  zero trades. This is an absence of evidence, not evidence of absence.
* **A replay cannot model fills between quotes.** The path is the
  broker's tick stream, but our fills are hypothetical: a resting stop
  needs the market to trade *through* the level, and a fast move can gap
  past it. The replay assumes the stop fills exactly at the stop plus
  the modelled cost. In a live engine a gap fills worse, never better.
* **No spread widening, no slippage beyond the fixed model, no queue.**
  Gold at 07:09Z is not the same book as gold at the London fix.
* **MFE/MAE depend on the tick archive**, not on our record (section 4).
* **36/44 "original" trades are operator decisions**, so the original
  baseline is not a strategy baseline either.

### 6. WHAT THE NUMBERS SAY

1. **Exit management is not the problem in this sample.** Every loser had
   already given up almost the whole R before any exit rule could arm.
   The lever is entry selection, not the stop.
2. **+0.5R is above the sample's ceiling.** The best trade of 44 reached
   0.43R. A 0.5R arm can never be tested here; even a 0.25R arm would
   have fired on 0 of the 8 stops.
3. **The 70% win rate in the current run is an artifact of the
   dashboard.** 8 of its 10 closes are human. Its honest strategy content
   is two stop-outs for -62.16.
4. **The daily loss limit was never approached** (worst run drawdown
   -63.81 against a 3% limit of ~318), so nothing here argues for
   loosening a safety.

### 7. PROPOSAL ONLY - HOW BREAKEVEN / TRAILING WOULD WORK LIVE

Not built. No code changed. This is the design I would implement after
approval, with the parts that must not be got wrong called out.

**7.1 Where it hooks.** In `core/signals.py::enforce_exits()`, immediately
**before** `broker.update_all(prices)`:

```python
broker.manage_stops(prices)     # moves stops toward profit, never away
broker.update_all(prices)       # unchanged: stop before target, BOT, slip=False
```

`manage_stops()` lives in `paper/broker.py` beside `update_all()`. It is
a no-op unless `config.STOP_MANAGEMENT_ENABLED` is true, so the default
build behaves exactly as today and the current run is unaffected.

**7.2 State, per position, persisted.** `initial_stop_loss` (the stop at
open, never changed), `stop_reason` (`None` = original stop,
`"STOP_BREAKEVEN"`, `"STOP_TRAIL"`), `trail_best` (best price seen since
open, in the trade's favour), `be_armed` (bool). There are **two**
schemas and both must carry all four: `PaperPosition.to_dict()` for the
closed record, and `position_to_dict()` in `paper/persistence.py` for
the open book - that one is an explicit whitelist, and it has silently
dropped new fields before (uid, profile, version, session). A reloaded
position that forgets `initial_stop_loss` is the bug this section exists
to prevent: it would make the basket target and the open-risk cap read a
breakeven stop as zero risk.

**7.3 Invariants - each one is a test.**

* **One way only.** BUY: new stop > old stop. SELL: new stop < old stop.
  Anything else is refused, logged at debug, and the old stop stays.
  This applies across restarts too: the loaded stop is a floor, not a
  suggestion.
* **SL and TP always present.** A position never enters
  `manage_stops()` without both; if either is missing it is skipped and
  reported, exactly as `open()` already refuses a trade with no stop.
* **No size change, no partial, no re-entry, no new order type.** The
  stop is a field on the paper position, same as today. TP is untouched.
* **`mark_to_market()` stays read-only.** It may re-price, it may never
  move a stop; the dashboard's refresh path must not be able to tighten
  a stop just by being viewed.
* **Checked at the existing exit-check interval** (~3s, the scan
  heartbeat), in the same pass that can close the position - not on a
  new timer, and not in the heavy/600s path.
* **Target wins over a moved stop on the same tick? No.** `update()`
  already resolves stop before target pessimistically and that ordering
  is not changed.

**7.4 The two places that must keep using the ORIGINAL stop.** This is
the part that would silently break the risk system:

* `risk/basket.py::_adaptive_target()` sums `abs(entry - stop_loss)` to get
  the basket's dollar risk, then sets the target to
  `max($0.40, 0.5 * risk_total)`. Move one stop to breakeven and that
  risk goes to ~0, the basket target collapses to the $0.40 floor, and
  `unrealised()/dollar_risk` explodes as a denominator. The basket would
  start flattening everything on the first uptick.
* `explorer.py::_position_risk_money()` measures the 2.0% open-risk cap
  the same way. A moved stop lowers measured open risk and **loosens the
  cap**, admitting more positions than the cap allows.

Both must read `initial_stop_loss` when present (a single
`position.risk_stop` property is the smallest change). `initial_stop_loss`
is therefore not bookkeeping; it is the number the safety limits depend
on.

**7.5 Ledger and reporting.** Extend `CLOSE_REASONS` with
`STOP_BREAKEVEN` and `STOP_TRAIL`, and extend the `close_kind()` BOT arm
to include them - otherwise they classify as `OTHER_EXIT` and vanish
from strategy statistics. Close with `slip=False, closed_by=BOT` so the
existing resting-exit cost is charged. `paper/metrics.py` and the
dashboard should show the three stop kinds separately; `STOP` keeps its
current meaning (the original stop was hit), so the comparison between
runs stays meaningful.

**7.6 Defaults.** Off. `STOP_MANAGEMENT_ENABLED = False`,
`BREAKEVEN_AT_R = 0.5`, `TRAIL_DISTANCE_R = 0.5`, all in `config.py`
beside the other paper settings, so a run is switched on by config and
not by editing logic.

**7.7 Tests that can fail.** Each is written to fail against a plausible
buggy implementation, not to confirm the happy path:

1. `test_stop_never_moves_away` - BUY, stop 3992, price 4004 (arms), then
   price 3996; the stop must still be the armed level, not 3992.
2. `test_be_arms_exactly_at_half_r` - at +0.49R unchanged; at +0.50R the
   stop is `entry + cost` for a BUY (and `entry - cost` for a SELL, the
   sign-error guard).
3. `test_be_exit_is_not_a_full_loss` - arm, then trade back through the
   stop: `close_reason == "STOP_BREAKEVEN"`, `close_kind == "STRATEGY_EXIT"`,
   `closed_by == "BOT"`, `exit_cost > 0`, `-0.05 <= r_multiple <= 0.05`.
4. `test_trail_locks_in_profit` - price to +2.0R then back 0.5R: closes
   `STOP_TRAIL` at about +1.5R minus cost (`1.3 <= R <= 1.6`).
5. `test_target_still_fires` - after the stop has moved, a target touch
   still closes `TARGET` at the target price; TP was never altered.
6. `test_basket_target_uses_initial_stop` - arm one position, then assert
   `_adaptive_target()` risk and the basket target are unchanged from
   before the move. This is the regression that stops the $0.40 collapse.
7. `test_open_risk_cap_uses_initial_stop` - arm a position, assert
   `_open_risk_check()["open_risk_money"]` is unchanged, i.e. the cap did
   not loosen.
8. `test_persistence_roundtrip` - save, reload, assert all four fields
   survive and a reloaded position still refuses a loosening move.
9. `test_flag_off_is_bit_for_bit_today` - with the flag off, the +0.5R
   path then retrace closes `STOP` at the original stop with the same
   money; this is the guard that the current run's semantics do not move
   under it.
10. `test_mark_to_market_never_moves_a_stop` - call only
    `mark_to_market()` at a favourable price and assert the stop is
    untouched (the read-only display path).
11. `test_manage_stops_ignores_positions_without_sl_or_tp` - no crash,
    no close, position reported as skipped.

Targeted files only (`tests/test_stop_management.py`, plus the existing
basket/explorer/persistence tests that must keep passing). No full suite.

**7.8 Rollout, if approved.** Land the code with the flag off, run the
targeted tests, then start a labelled `RUN_BREAKEVEN_<date>` at the next
planned restart **with the book flat**, same caps, same 3% daily limit,
same size, same basket rule. Compare on `STOP` vs `STOP_BREAKEVEN` vs
`STOP_TRAIL` counts, net R and PF, over at least 20 strategy exits.

### 8. RECOMMENDATION - **DO NOT START `RUN_BREAKEVEN` ON THIS EVIDENCE**

The replay supports no run:

* the arm never fired, so the rule is untested, not validated;
* the honest strategy sample is 0 wins from 8, which cannot carry a
  change;
* the observed failure mode is entry quality (MAE ~1R with MFE ~0.1R),
  which a stop rule cannot fix. A breakeven stop on these trades would
  have changed nothing - they never got to breakeven.

What would justify reconsidering: **at least 20 strategy exits, with
either >= 30% reaching +0.5R before the stop, or >= 15 trades showing
MFE >= 0.5R**. The cheapest path there is section 4's path recorder
(no behaviour change), two or three hands-off sessions, then this same
analysis on our own data instead of the broker's archive.

If the entries improve and trades start reaching +0.5R, (b) trailing is
the more interesting of the two: it is the only variant that can convert
a give-back into a locked gain. (a) breakeven mostly converts a small
win into a scratch, and on a 0.18R average win it would have to stop a
lot of full-R losses to pay for itself - which this sample never lets us
observe.

### 9. OPERATOR CLOSES IN THIS RUN - CONTAMINATION, NOT PERFORMANCE

The 8 human closes in `RUN_AUTOPROFIT_2026-10-27`:

| Ticket | Reason | Via | Money | R |
|---|---|---|---|---|
| 1000038 | CLOSE ALL | dashboard button | +1.17 | +0.02 |
| 1000039 | CLOSE ALL | dashboard button | +1.91 | +0.03 |
| 1000040 | CLOSE ALL | dashboard button | +4.20 | +0.13 |
| 1000041 | CLOSE ALL | dashboard button | +4.38 | +0.13 |
| 1000042 | CLOSE ALL | dashboard button | +3.77 | +0.09 |
| 1000043 | CLOSE ALL | dashboard button | +3.94 | +0.10 |
| 1000044 | CLOSE ALL | dashboard button | -22.71 | -0.49 |
| 1000045 | HUMAN CLOSE | - | +1.69 | +0.04 |

No agent close and no agent trade was issued in this run. These eight
are recorded as `closed_by=operator`, `close_kind=MANUAL_CLOSE`, and are
excluded from every strategy figure above. The run's -63.81 is **seven
scratches worth +21.06, one loss taken by hand of -22.71** (operator net
-1.65), against **2 bot stops worth -62.16**.

For the record: a labelled run is only comparable if nobody presses
Close. An emergency flatten is legitimate; it needs a note in this file
when it happens, because the ledger cannot tell an emergency from a
scratch.

### 10. WHAT WAS NOT DONE

No engine restart, no config change, no live behaviour change, no code
change, no order, no close, no edit to `data/paper_account.json` or the
governor. The basket rule `max($0.40, 0.50 x basket dollar risk)` with
70% near a level and 60% after 2.0 ATR, the 12-bar cooldown, the stops
and the 3.0% daily loss limit are all unchanged. The only writes were the
temp snapshot and the replay/tick
reads, plus this document. No test suite was run because nothing was
changed; the analysis itself is a read-only script
(`replay_analysis.py`) whose output is frozen in `replay_results.json`.

---

## 0n. 2026-10-27 07:05 UTC - ENGINE OUTAGE, ROLLOVER, RUN_AUTOPROFIT_2026-10-27

> ## RUN STATUS: **LIVE - 2 CLOSED, 2 OPEN at 07:18Z**
> ### MANUAL_CLOSE IN THIS RUN: **0**
> The governor rolled to 2026-10-27 at the restart and allows trading.
> Entries were enabled at 07:08Z. The first two trades hit their stops;
> the second pair is open. Operator-close alert: **CLEAR**.
>
> **This box is the 07:18Z snapshot. By 07:44Z the same run had 8 operator
> closes and is flat - the alert is no longer CLEAR. See 0o.**

### 1. WHY THE ENGINE WAS STOPPED - OS POWER TRANSITION, NOT A CRASH

The previous process was last seen at 2026-10-26 20:25Z. The Windows
System log shows the cause:

| Time (UTC) | Event | Meaning |
|---|---|---|
| 2026-10-26 20:25:16 | User32 **1074** | `Explorer.EXE` initiated a **power off** of DESKTOP-4S8SBCF, reason Other (Unplanned), type `power off` |
| 20:25:18 | Application Popup | `SystemSettingsBroker.exe - Application Error` |
| 20:25:30 | Kernel-Power **105** | power source change |
| 20:25:33 | Winlogon **7002** | user log-off notification |
| 20:25:34 | Kernel-Power **187** | a user-mode process called `SetSuspendState`/`SetSystemPowerState` |
| 20:25:36 | Kernel-Power **42** | system entering sleep |
| next | Kernel-Power **107** | system resumed |

`LastBootUpTime` is still **2026-10-24T08:59:04Z**, so the machine did
**not** reboot. Nothing restarted the engine after the power transition.
The engine's error log contains only client `ConnectionResetError` noise;
there is no Python traceback at the moment the process disappeared. The
engine was terminated by the OS transition, not by a code defect.

### 2. BOOK FLAT BEFORE THE RESTART

From `data/paper_account.json` (saved 2026-10-26 06:19:58):

| Field | Value |
|---|---|
| Open positions | **0** |
| Closed | 34 |
| Balance | 10,609.59 |
| Starting balance | 10,727.75 |
| `next_ticket` | 1000032 (live next ticket after the 34th close: 1000036) |

### 3. RESTART AND SAFETY VERIFICATION

Restarted **once** at **2026-10-27T07:05:18Z** with
`ALGOCORTEX_EXPLORER=1`:

| Check | Observed |
|---|---|
| Launcher / worker PID | **11484 / 26272** |
| Logs | `logs/engine_20261027_070518.{out,err}.log` |
| `can_reach_broker` | **false** |
| `mt5_enabled` | **false** |
| `allow_live_account` | **false** |
| Account mode | **DEMO**, `mode_ok=true` |
| Scanner | running, passes rising |
| Open positions | 0 |
| MiG heartbeat | `engine_up=true`, `scanner_running=true` |
| News | **OK 3/4** sources (FRED unconfigured, no key); `blocks_trading=false` |
| Caps | 8 open / 4 same-direction / 2.0% open risk / 0.5% risk per trade / **3.0% daily loss** / min R:R 1.5 |
| Execution | `paper`; MT5 backend disabled |

### 4. GOVERNOR ROLLOVER - CLEARED AUTOMATICALLY, NOT BY HAND

Before the restart, `logs/governor.json` still held 2026-10-26:
`halted=true`, 4 consecutive losses, 14 trades. `Governor.__init__`
calls `_roll_day_if_needed()` (risk/governor.py line 172), so the new
process rolled the day on start. After the restart:

| Field | Value |
|---|---|
| `allowed` | **true** |
| `halted` | **false** |
| `day` | **2026-10-27** |
| `consecutive_losses` | 0 |
| `trades_taken` | 0 |
| `realised_pnl` | 0.0 |
| `starting_balance` | **10,609.59** |
| `halt_reason` | null |

`resume()` was **not** called and `logs/governor.json` was **not**
edited. The halt cleared because the local date rolled, which is the
designed path.

### 5. DATA FRESHNESS - HEALTH SAYS DEGRADED, THE DECISION PATH IS FRESH

`/api/health` reports `status=degraded`, `stale=true`, `age_hours=586.4`,
"market is open but the newest bar is 586h old". That block is built
by `server.py::_data_freshness_payload()` from the **backtest CSV store**
`data/history/XAUUSD/*.csv`:

| Series | Bars | Last bar | Last file write |
|---|---|---|---|
| M15 | 6,504 | 2026-10-02 20:45 (`1790973900`) | 2026-10-04 00:41 |
| H1 | 1,627 | 2026-10-02 20:00 | 2026-10-04 00:41 |
| H4 | 440 | 2026-10-02 20:00 | 2026-10-04 00:41 |

The live decision path does **not** read that store. The scanner calls
`analysis.analyse_instrument()` -> `data.fetcher.full_instrument()` ->
the assigned provider's live `candles()` call. At 07:08Z
`/api/analyze/XAUUSD` returned:

| Timeframe | Bars | Newest open | Age | `stale` |
|---|---|---|---|---|
| D1 | 300 | 1792972800 | 427.9 min | false |
| H4 | 300 | 1793059200 | 187.9 min | false |
| H1 | 300 | 1793080800 | 7.9 min | false |
| M15 | 300 | 1793083500 | 7.9 min | false |
| M5 | 300 | 1793084400 | 2.9 min | false |
| M1 | 300 | 1793084760 | 0.9 min | false |

`/api/candles/XAUUSD?timeframe=M15` also returned fresh bars through
`1793083500`. **Conclusion: the decision data is sound; the `degraded`
flag is a reporting gap in `/api/health` (it reads the stale backtest
store, not the live feed). No trading defect was found and no engine
code was changed for it.** It is recorded here so the flag is not
mistaken for a reason to stop the run.

### 6. RUN REGISTER - RUN_AUTOPROFIT_2026-10-27

| Field | Value |
|---|---|
| Label | `RUN_AUTOPROFIT_2026-10-27` |
| Declared / sampling started | **2026-10-27T07:08Z** (entries enabled) |
| Mode | EXPLORER, hands-off; basket profit taking ON; no operator closes |
| Baseline balance / equity | 10,609.59 / 10,609.59 |
| Baseline open / closed | **0 / 34** (all 34 are PRE-RUN and excluded) |
| First ticket / next ticket | **1000036** / 1000036 |
| Journal lines | Today's file 0 at declaration; 26th file 982 |
| Engine restart | 2026-10-27T07:05:18Z, commit `edbfc2f`, PIDs 11484/26272 |
| Entries enabled | **2026-10-27T07:08Z** (`enabled=true`, `state=WAITING`) |
| Planned sampling window | **2026-10-27T07:10Z - 11:10Z** (3-4 h) |
| Ledger P/L before the run | **-118.16** (34 pre-run trades) |
| Pre-run close causes | **28 manual / 6 strategy / 0 other** |
| Pre-run win/loss | 22 wins +261.69 / 12 losses -379.85; costs 2.76 |
| Largest pre-run win / loss | 1000011 +28.46 / 1000026 -83.52 |

`RUN_AUTOPROFIT_2026-10-26` sampled **0** trades (the halt never cleared
while that process was alive) and is **superseded**. The 34 pre-run
trades are not part of this run.

### 7. PER-TRADE REPORT - FIRST TRADES

| ticket | opened | session | dir | entry | stop | target | close reason | net R | costs | cooldown before next entry | would_have_blocked_by |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1000036 | 2026-10-27 07:09:03Z | asia | SELL | 4000.331 | 4004.723 | 3993.743 | **STOP** | -1.01 | 0.46 | none (stop, not basket) | ENTRY_LOCATION, INTO_TREND, QUALITY_CHECKLIST, SESSION_TIME |
| 1000037 | 2026-10-27 07:09:06Z | asia | SELL | 4000.365 | 4004.723 | 3993.828 | **STOP** | -1.02 | 0.46 | none (stop, not basket) | ENTRY_LOCATION, INTO_TREND, QUALITY_CHECKLIST, SESSION_TIME |
| 1000038 | 2026-10-27 07:13:06Z | asia | SELL | 4004.790 | 4014.570 | 3990.120 | **OPEN** | — | — | — | INTO_TREND, QUALITY_CHECKLIST, SESSION_TIME |
| 1000039 | 2026-10-27 07:13:09Z | asia | SELL | 4004.896 | 4014.676 | 3990.226 | **OPEN** | — | — | — | INTO_TREND, QUALITY_CHECKLIST, SESSION_TIME |

Both closed trades hit their **stop**, not a target: the stop was
4.392 / 4.358 away and the target 6.588 / 6.537 away, a 1.50 R:R.
`close_reason=STOP`, `closed_by=bot`, `close_kind=STRATEGY_EXIT`,
`exit_cost=0.46` each. No operator close has occurred.

### 8. RUNNING STATISTICS AT 07:18Z

| Metric | Value |
|---|---|
| Closed in this run | **2** |
| Wins / losses | 0 / 2 |
| Gross win / gross loss | 0.00 / -61.25 |
| Net | **-62.16** |
| Net R | **-2.03** |
| Average win | **undefined (0 wins)** |
| Average loss | **31.08** |
| Break-even win rate at the 1.5R target | **40.0%** |
| Costs | **0.92** |
| Balance / equity | 10,547.43 / ~10,553 at 07:18Z (2 open) |
| MANUAL_CLOSE contamination | **0** |

The break-even rate is the arithmetic floor at a 1.5R target: a 40%
win rate is required before costs. Two losses cannot estimate the
strategy's win rate; this table is a running scorecard, not a verdict.

### 9. WATCHER STATUS LINE

`tools/autopilot_watch.py` now rewrites **`logs/watcher_status.txt`**
every 60 seconds, healthy or not:

```
2026-10-27T07:18:05Z  ENGINE UP  balance=10547.43  equity=10566.47  open=2  passes=253  opened=4  closed_this_run=2  loss=-0.18%  alerts=0
```

When the dashboard is unreachable the same line becomes
`ENGINE DOWN reason=...`. The UTC timestamp is the freshness proof: a
line that stops advancing means the **watcher** died, which is a
different failure and is visible for the same reason. The dashboard is
served by the engine, so it cannot show its own death; this file is the
surviving record. Alerts still append to `logs/session_alerts.log`.

Watcher started 2026-10-27T07:10:04Z, PID **14104**, `--minutes 240
--interval 60` (runs to ~11:10Z). `RUN_AUTOPROFIT_2026-10-27` is
registered in the watcher's run marker with baseline 10,609.59 and
first ticket 1000036; the stale 2026-10-12 marker was replaced so
`closed_this_run` counts only this run.

### 10. CODE CHANGES AND TESTS

- Only the requested watcher status line was added
  (`tools/autopilot_watch.py`), committed as `f3d23f2`.
- `python -m py_compile tools/autopilot_watch.py` -> OK.
- `python tools/autopilot_watch.py --once` -> healthy, 0 alerts.
- No engine, broker, basket or governor code was changed. No full suite
  was run.

---

## 0m. 2026-10-26 06:17 UTC - RUN_AUTOPROFIT_2026-10-26, and proof of mandatory protection, basket profit taking and the bar cooldown

> ## RUN STATUS: **NOT LIVE - 0 TRADES SAMPLED**
> ### MANUAL_CLOSE IN THIS RUN: **0**
> The governor is still HALTED. Entries read `enabled=true` but every
> entry is refused, so no position has opened and no per-trade statistic
> may be quoted. Operator-close alert: **CLEAR**.

### 1. GOVERNOR HALT - CONFIRMED, NOT CLEARED

Read at 2026-10-26T06:15Z from `/api/governor`, `/api/control/paper-trading/status`,
`/api/health`, `/api/mig/status` and `logs/governor.json`:

| Field | Value |
|---|---|
| `allowed` | **false** |
| `halted` | **true** |
| `consecutive_losses` | 4 |
| `trades_taken` | 14 |
| `day` | 2026-10-26 |
| `starting_balance` | 10,668.00 |
| `realised_pnl` | +107.30 (ledger for the day is -134.95) |
| `halt_reason` | "4 consecutive losses. Halting until you review the setup." |
| Next automatic clear | **2026-10-27T00:00:00Z** (machine clock is GMT/UTC+0) |

`resume()` was **not** called and `logs/governor.json` was **not** edited.
The halt clears when the governor's local date rolls to 2026-10-27.

### 2. ENTRIES - PRE-ARMED AT 06:25:52Z, STILL REFUSED BY THE HALT

Before the restart entries were observed as `enabled=true`, `state=WAITING`;
they were not toggled by me. A restart always boots the autopilot OFF, so
after the 06:19:56Z restart they read `enabled=false`, `state=OFF`. At the
operator's request they were then **pre-armed at 2026-10-26T06:25:52Z**
(`POST /api/control/paper-trading {"enabled": true}` -> `ok=true`,
`enabled=true`, `state=WAITING`). Pre-arming does not clear the halt and
does not open anything: the governor still refuses every fill, and after the
enable the engine reported `opened=0`, `open=0`, journal unchanged at 238.
The halt clears automatically at **2026-10-27T00:00:00Z**; because the switch
is already ON, sampling starts with the first EXPLORER entry after that
moment, with no further operator action.

Safety confirmed from the engine API at 06:26Z:

| Check | Observed |
|---|---|
| `can_reach_broker` | **false** |
| `mt5_enabled` | false |
| `allow_live_account` | false |
| Execution backend | `paper`; MT5 backend disabled (`MT5_DISABLED`) |
| Open positions | 0 |
| `MAX_DAILY_LOSS_PERCENT` | **3.0** |
| Explorer caps | `MAX_OPEN_POSITIONS=8`, `SAME_DIRECTION_MAX_OPEN=4`, `OPEN_RISK_CAP=2.0%`, risk/trade 0.5%, min R:R 1.5 |
| MiG | `engine_up=true`, `scanner_running=true`, `entries_enabled=true`, `state=WAITING`; no ERROR/red state |

The first EXPLORER entry after 00:00Z is the run's
`sampling_started_at`. The planned observation window is
**2026-10-27T00:00:00Z to 04:00:00Z** (3-4 hours); no operator action is
required at the rollover, only verification that `allowed=true`.

### 3. MANDATORY STOP AND TARGET - PROVEN

Enforced at **four** layers, each with a named refusal:

| Layer | Missing stop | Missing target |
|---|---|---|
| `paper/broker.py::open_position` | `MANDATORY_STOP_LOSS` | `MANDATORY_TAKE_PROFIT` |
| `core/manual.py::validate_order` | refused (existing) | refused (new) |
| `execution/paper_backend.py::place` | refused (existing) | refused (new) |
| `core/signals.py::open_position` | forwards `blocking_rule` instead of flattening to `RISK_GOVERNOR` | same |

Both rules are declared `SAFETY` in `core/gate_policy.py`. The broker also
refuses a leg on the wrong side of the **fill** (BUY stop above entry, BUY
target below entry, and the mirrors), because presence alone is not
protection. A refused order is rejected **before a ticket is issued**.

Proof: `python tests/test_autoprofit_protection.py` -> **55 passed, 0 failed**.
It asserts the `None` return, the named rule, the unchanged ticket
counter, the manual and execution refusals, and the signal's forwarding.

### 4. THE STOP IS NEVER MOVED

The broker has no trailing or stop-modification path. Proven twice:
runtime (stop and target unchanged across five re-prices and rescans) and
by AST (no assignment to `position.stop_loss` or `position.take_profit`
anywhere in `paper/broker.py` outside construction). Both checks are in
the same 55-test file.

### 5. BASKET PROFIT TAKING - THE EXISTING RULE, NOW ACTUALLY RUNNING

The rule is unchanged: close at
`max($0.40, 0.50 x basket dollar risk)`, pulled to **70%** within 1.0 ATR
of a level, to **60%** after 2.0 ATR consumed, then a **12-bar cooldown**.
Constants were not edited (`PROFIT_TAKE_MIN_FLOOR=0.40`,
`PROFIT_TAKE_MIN_R=0.5`, `PROFIT_TAKE_LEVEL_PULLBACK=0.70`,
`PROFIT_TAKE_MOMENTUM_PULLBACK=0.60`, `RESHOT_COOLDOWN_BARS=12`).

Three defects were found while proving it, and fixed:

1. **The close reason was `CLOSE ALL`.** A bot basket exit was
   indistinguishable from a person pressing CLOSE ALL. It now closes with
   `reason="BASKET_PROFIT"` and `closed_by=BOT`; `close_kind` classifies it
   `STRATEGY_EXIT`, and `by_close_cause` counts it with the strategy
   results rather than under "other".
2. **The scanner passed the wrong shape to `evaluate()`.** It passed
   `{analysis, signal}` envelopes, so `_atr()` saw no ATR and
   `nearest_level()` saw no levels. The 70% and 60% pullbacks were
   silently never applied live. The scanner now passes the analyses
   themselves (`basket.evaluate(broker, analyses)`).
3. **The momentum check divided dollars by ATR.** `abs(unrealised()) / atr`
   mixed money with price, so almost any profit looked like more than
   2 ATR and the 60% pull fired on trades that had barely moved. It now
   measures `abs(current - entry) / atr`, in price.

Proof: the same 55-test file covers the 70% level pull, a 0.4 ATR move
that must **not** trigger the 60% pull, a 2.1 ATR move that must, the
`BASKET_PROFIT`/BOT record and its `STRATEGY_EXIT` class, and the scanner's
`close_all(reason="BASKET_PROFIT", closed_by=BOT)` call.

### 6. THE COOLDOWN IS 12 BARS, NOT 12 SCAN PASSES

`scanner.py` ran every 3 seconds and called `basket.tick()` once per pass,
so the "12-bar" cooldown expired after about **36 seconds**, not 12 setup
bars. That is fixed: `basket.observe()` now advances each instrument by
the setup-timeframe bars that have actually closed, using
`timeframe_health[setup]["last_close"]` and `["span_seconds"]`. Partial
bars do not count, and a weekend with no printed bars does not advance it.
`tick()` remains for callers that advance a bar count directly.

No re-entry is allowed inside the cooldown: `core/decision.py` refuses with
the named rule `BASKET_COOLDOWN` before any plan is built. When a re-entry
is blocked the status shows the remaining bars in the refusal reason.
Proof: 11 closed bars leave 1 bar and still block; the 12th clears it; a
partial bar does not advance; the decision gate and scanner wiring are
asserted.

After the cooldown clears, a new entry still passes the **same** gates:
mandatory SL/TP, the lot cap, the risk governor (daily loss, position
count, loss streak), `GROUP_CAP` and the open-risk cap. The test forces
each of those after a cleared cooldown and confirms they still refuse.

### 7. RUN REGISTER - RUN_AUTOPROFIT_2026-10-26

| Field | Value |
|---|---|
| Label | `RUN_AUTOPROFIT_2026-10-26` |
| Declared | 2026-10-26T06:15:06Z (epoch 1792995306) |
| Sampling started | **null - blocked by the governor halt** |
| Mode | EXPLORER, hands-off; basket profit taking ON; no operator closes |
| Baseline balance / equity | 10,609.59 / 10,609.59 |
| Baseline open / closed | 0 / 34 (all 34 are PRE-RUN and excluded) |
| Next ticket | 1000036 |
| Journal lines at declaration | 238 |
| Engine restart (rules loaded) | 2026-10-26T06:19:56Z, commit `bd07730`, PID 12788/1492 |
| Entries pre-armed | **2026-10-26T06:25:52Z** (`enabled=true`, `state=WAITING`, 0 opened) |
| Planned sampling window | **2026-10-27T00:00:00Z - 04:00:00Z** (3-4 h) |
| Ledger P/L for 2026-10-26 before the run | -134.95 |
| Pre-run close causes (by_close_cause) | 28 manual / 6 strategy / 0 other |

The 34 pre-run trades are **not** part of this run. They are the
contaminated sample the two runs exist to replace.

### 8. PER-TRADE REPORT SCHEMA

| ticket | opened | session | dir | entry | stop | target | close reason | net R | costs | cooldown before next entry | would_have_blocked_by |
|---|---|---|---|---|---|---|---|---|---|---|---|

- **close reason** is one of `STOP`, `TARGET`, `BASKET_PROFIT`, `MANUAL`.
- **net R** is `paper.metrics.records()`' recomputed R, not the broker's
  1-decimal field.
- **costs** is `exit_cost` on the closed record.
- **cooldown before next entry** is the `BASKET_COOLDOWN` refusal (bars
  remaining) if one applied, otherwise `none`. It is not inferred.
- **would_have_blocked_by** is the record's own list, or `none`.

No rows exist yet. Nothing from the 34 pre-run trades is reported here.

### 9. OPERATOR-CLOSE ALERT

**STATUS: CLEAR - 0 operator closes since the run was declared.**

Detection: any closed record with `closed_at > 1792995306` and
(`close_kind == "MANUAL_CLOSE"` or `closed_by == "operator"`). A match
means:

```
RUN_AUTOPROFIT_2026-10-26: CONTAMINATED - N operator close(s), tickets ...
```

and the run must be restarted with a new date label. The current check is
0; there are no open positions, so no close of any kind can occur while
entries are refused.

### 10. COMPARISON WITH RUN_HANDS_OFF_2026-10-26

`RUN_HANDS_OFF_2026-10-26` (0l) leaves stops and targets alone and has no
basket profit taking. `RUN_AUTOPROFIT_2026-10-26` leaves the same stops and
targets alone but lets the existing basket rule close the whole basket at
its adaptive profit target, then applies the 12-bar cooldown. Compare the
two on: number of trades, stop/target R, `BASKET_PROFIT` R, total costs,
and the count of operator closes (must be 0 in both). Neither run may be
quoted until its `sampling_started_at` is non-null.

### 11. DEPLOYMENT - RESTARTED ON THE PROVEN RULES AT 06:19:56Z

The running process (PID 10060/17268, started 05:51:49 UTC) still had the
**old** modules loaded. It was stopped while the book was flat and the
engine was restarted **once** at **2026-10-26T06:19:56Z** (launcher PID
12788, worker 1492) on commit `bd07730`, with `ALGOCORTEX_EXPLORER=1`.

Verified after the restart:

| Check | Result |
|---|---|
| `/api/health` | online, scanner running (12 scans), open=0, `can_reach_broker=false`, `mt5_enabled=false`, `allow_live_account=false` |
| `/api/governor` | `allowed=false`, `halted=true`, streak=4, trades=14, starting 10,668.00, realised +107.30 - halt intact |
| `/api/control/paper-trading/status` | at restart `enabled=false`, `state=OFF`; **pre-armed at 06:25:52Z** -> `enabled=true`, `state=WAITING`, `last_error=''` |
| `/api/mig/status` | `engine_up=true`, `scanner_running=true`, `entries_enabled=true` (after pre-arm), open=0, `can_reach_broker=false` |
| `/api/paper/activity` | open=0, closed=34, balance 10,609.59, `manual_closed=0` |
| `/api/performance.paper.by_close_cause` | 28 manual / 6 strategy / 0 other; `other` label now `"other exits (order path, unknown)"` - the NEW code, proving the restart loaded it |
| `data/explorer_state.json` | `__intent__=active`, `__applied_by__=environment`, applied 06:19:56Z, caps 8 / 4 / 2.0% |
| Journal | unchanged at 238 lines |
| Start-up log | `logs/engine_20261026_061956.out.log` (4,922 bytes); `.err.log` has only client `ConnectionResetError` tracebacks, no application error |

The governor still blocks entries until 2026-10-27T00:00:00Z, so the first
sampled trade will run on the proven rules. The entries switch is now ON and
requires no further action at rollover; the halt alone is what expires.

### 12. TEST RESULTS

- `python tests/test_autoprofit_protection.py` -> **55 passed, 0 failed**
- `tests/test_paper.py` -> 92 passed
- `tests/test_autopilot.py` -> 89 passed
- `tests/test_rule_name_agreement.py` -> 26 passed
- `tests/test_governor_feed.py` -> 26 passed
- `tests/test_close_cause_report.py` -> all passed
- `tests/test_close_attribution.py` -> 48 passed
- `tests/test_rules.py` -> 73 passed, **4 failed**: the two `INTO_TREND`
  refusal assertions and their two code-name assertions. `risk/entry.py`
  and `tests/test_rules.py` are untouched by this change, so those four
  are pre-existing at `ea3457a`. No full-suite run was performed, per the
  brief.

---

## 0l. 2026-10-26 05:57 UTC - RUN_HANDS_OFF_2026-10-26 registered, BLOCKED by the governor halt

> ## RUN STATUS: **NOT LIVE - 0 TRADES SAMPLED**
> ### MANUAL_CLOSE IN THIS RUN: **0**
> The governor is still HALTED, so entries remain OFF. No observation trade
> has occurred. The run is registered and waiting; it starts sampling at the
> first position opened after entries are re-enabled.

### 1. GOVERNOR HALT CONFIRMED - NOT CLEARED

Checked at 2026-10-26T05:57:02Z from `/api/governor` and `logs/governor.json`:

| Field | Value |
|---|---|
| `allowed` | `False` |
| `halted` | `True` |
| `consecutive_losses` | `4` |
| `trades_taken` | `14` |
| `day` | `2026-10-26` |
| `starting_balance` | `10668.0` |
| `realised_pnl` | `107.30` |
| `halt_reason` | "4 consecutive losses. Halting until you review the setup. This is a stop-loss for the bot itself." |

The halt has **not** cleared at a rollover. `_roll_day_if_needed()` only
clears a halt when the local date changes, and the state's day is already
today. The machine runs on GMT (UTC+0), so the next automatic clear is
**2026-10-27T00:00:00Z**, roughly 18 hours from this note. `resume()` was not
called and `logs/governor.json` was not edited.

### 2. ENTRIES NOT RE-ENABLED - THE PRECONDITION IS FALSE

Step 2 was conditional on the governor allowing trading. It does not.
`POST /api/control/paper-trading` was **not** called. Current switch:

```
GET /api/control/paper-trading/status
  enabled=False   state=OFF   last_error=''
  detail="1 signal(s) found, all blocked by the risk and spread filters."
```

So there is no "exact moment" to report yet: entries were not re-enabled,
because the governor would refuse every entry anyway. When the halt clears
at 2026-10-27T00:00Z, the switch command is:

```
POST /api/control/paper-trading   {"enabled": true}
```

The engine was started with `ALGOCORTEX_EXPLORER=1`, so the EXPLORER profile
is the one that will trade. The exact enable moment must be recorded in this
section (or a successor) when it happens.

### 3. RUN REGISTER

| Field | Value |
|---|---|
| Label | `RUN_HANDS_OFF_2026-10-26` |
| Declared | 2026-10-26T05:57:02Z (epoch 1792994222) |
| Sampling started | **null - blocked by the governor halt** |
| Mode | EXPLORER, hands-off; no operator closes |
| Policy | trades must close only at their own stop or target |
| Baseline balance / equity | 10,609.59 / 10,609.59 |
| Baseline open / closed | 0 / 34 (all 34 are PRE-RUN and excluded) |
| Next ticket | 1000036 |
| Journal lines at declaration | 238 |
| Ledger P/L for 2026-10-26 before the run | -134.95 |

### 4. PER-TRADE REPORT - NONE YET

No position has opened since the run was declared, so the table is empty.
The report format below is fixed now so there is no later discretion about
which fields count:

| ticket | opened | session | dir | entry | stop | target | close reason | close kind | net R | costs | would_have_blocked_by |
|---|---|---|---|---|---|---|---|---|---|---|---|

- **net R** is `metrics.records()`' recomputed `r_multiple` (money / initial
  risk), not the broker's rounded 1dp field.
- **costs** is `exit_cost` from the closed record (spread + slippage already
  charged on the exit).
- **would_have_blocked_by** is the list of gate names in the record's
  `would_have_blocked`, or `none` for a standard-profile trade.
- **close kind** is `STRATEGY_EXIT` only for STOP/TARGET fills by the bot.
  Anything else is counted separately below and does not enter the strategy
  statistics.

Nothing in the 34 pre-run trades is reported as part of this run. They are
the contaminated sample the run exists to replace: 28 of them were closed by
an operator, which is why the split in 0k reads 28 manual vs 6 strategy.

### 5. OPERATOR-CLOSE ALERT

**STATUS: CLEAR - 0 operator closes since the run was declared.**

Detection rule for every future status check:

```
record.closed_at > 1792994222
AND (record.close_kind == "MANUAL_CLOSE" OR record.closed_by == "operator")
```

If any record matches, the status must read:

```
RUN_HANDS_OFF_2026-10-26: CONTAMINATED - N operator close(s), tickets ...
```

and the run must be restarted with a new date label. The current check
returns 0; there are no open positions, so no close of any kind can happen
while entries remain OFF.

### 6. UNBLOCK CONDITION

The run only becomes live when all of these are true:

1. The governor's day rolls to 2026-10-27 and `halted` becomes `False`
   (automatic, 2026-10-27T00:00Z), or the operator explicitly resumes it.
2. The governor's first gate check seeds the new day's opening balance from
   the account (the 0k fix), before any loss.
3. `POST /api/control/paper-trading {"enabled": true}` is accepted and
   `/api/control/paper-trading/status` reads `enabled=true`.
4. The first EXPLORER entry after that moment opens - this is the run's
   `sampling_started_at`.

Until then, the observation sample is zero and no per-trade statistics may
be quoted for this run.

---

## 0k. 2026-10-26 05:51 UTC - opening balance, CLOSE ALL audit, manual vs strategy, and journal isolation

Six follow-up fixes, then one flat-book restart. Paper only throughout:
`MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, entries OFF, governor halt
untouched, no CLOSE ALL, no manual trade.

### 1. THE DAY'S OPENING BALANCE IS SEEDED BEFORE ANY LOSS

The 3% daily ceiling is a percentage of the balance the day **opened** at.
The governor seeded that figure lazily at the first gate check, so a close
that happened first put the loss in **both** places: the balance used as the
baseline was already reduced, and `realised_pnl` also contained the loss. On
a 10,000 account down 1,000 the ceiling becomes 3% of 9,000 (270) instead of
3% of 10,000 (300) - it tightens exactly as the day goes badly.

`risk/governor.py:ensure_opening_balance()` already existed and already
refuses to overwrite a set figure. What was missing was a caller at the right
moment. `core/signals.py` now calls it at the top of every close path
(`close_position`, `close_all`, `enforce_exits`), and `scanner.scan_once()`
calls it before any pass work. The balance is captured while it is still the
pre-close one, once.

`tests/test_opening_balance_seed.py` is the failing-before test: it closes a
position through `signals.close_position()` with a governor whose provider is
the live balance, then asserts the baseline is the PRE-close 10,000, the loss
is in exactly one place, and the ceiling reads 300 rather than 297. All 8
checks pass after the fix.

### 2. `/api/control/close-all` NOW LEAVES AN AUDIT TRAIL

New `paper/control_audit.py` writes append-only JSONL under `logs/control/`
(`ALGOCORTEX_CONTROL_DIR` overrides it). The endpoint writes a `request` line
**before** closing and a `completed` line after, each carrying the source
(`dashboard_button` or `api_call`), UTC timestamp, client address, user agent
and the outcome. The ledger keeps `closed_by=operator` plus the sub-reason in
`closed_via`, so a dashboard click and a script posting to the same URL are
now distinguishable. The button was not removed.

`POST /api/control/close-all` is the only caller of this audit; the scanner
basket path still passes `closed_by=bot` and is not a control request.

### 3. MANUAL CLOSES ARE TAGGED AND REPORTED SEPARATELY

A trade left to reach its own stop or target is evidence about the strategy. A
trade a person closes by hand is a decision about that trade. They are now
tagged and never pooled.

- `paper/broker.py`: `MANUAL_CLOSE` / `STRATEGY_EXIT` / `OTHER` constants and
  a `close_kind(reason, closed_by)` helper. A breached stop that fills as
  `STOP` by the bot stays a strategy exit even when a person asked for the
  close, because the protective order is what filled. `closed_via` and
  `close_kind` are carried on `PaperPosition` and into the closed record.
- `paper/metrics.py`: `close_kind()` (reads the stored field, re-derives it for
  older records) and `by_close_cause()`, which reports `strategy`, `manual` and
  `other` as separate labelled populations.
- `server.py`: `_paper_performance()` exposes `by_close_cause` beside the
  pooled figures.

Live split of the 34 explorer trades, post-restart:

| Group | n | Win % | Net | Expectancy | PF |
|---|---:|---:|---:|---:|---:|
| left to stop/target | 6 | 0.00 | -326.90 | -1.0095R | 0.00 |
| closed by hand | 28 | 78.57 | +208.74 | +0.1414R | 4.9422 |
| other | 0 | - | 0.00 | - | - |

The pooled 64.71% / -118.16 figure is the average of those two populations and
describes neither. Quote the split.

### 4. THE LIVE JOURNAL IS ISOLATED, AND THE 16 FAKE LINES ARE QUARANTINED

`paper/journal.py` bound `ROOT` at import time and ignored test redirection.
`tests/_isolation.py` isolated the order audit and governor but not the
decision journal, so `tests/test_close_attribution.py` and
`tests/test_governor_feed.py` appended fabricated EXIT lines to the live file
while closing positions on the reset broker singleton.

Fix: `paper/journal.py` resolves its root at call time and honours
`ALGOCORTEX_JOURNAL_DIR`. `tests/_isolation.py` now sets both
`ALGOCORTEX_JOURNAL_DIR` and `ALGOCORTEX_CONTROL_DIR` alongside the existing
audit override. The append-only journal was **not** edited.

Verified: the live journal stayed at **238 lines** before and after re-running
`test_close_attribution.py` (48 passed) and `test_governor_feed.py` (26
passed). The 16 suspect lines (tickets 1000002/1000003, 04:47-05:12 UTC, none
of them in the ledger) are recorded in
`logs/journal/quarantine_2026-10-26.json`, with the source tests named.

### 5. `open_at_entry` NOW COUNTS CONCURRENT POSITIONS

`paper/broker.py` stamped `open_at_entry=len(self.positions)`, but
`self.positions` retains closed positions, so the number was cumulative opens
(0-21) rather than the true concurrency. It now uses
`len(self.open_positions())`. `tests/test_open_at_entry.py` opens two, closes
one, opens a third and asserts the third records **1**; all 6 checks pass.

The misleading `core/signals.py` docstring that attributed the 00:18 closes to
the scanner's basket rule is corrected: they came from
`POST /api/control/close-all`, and the 3-second re-entries prove the basket
cooldown never ran.

The fix is forward-only. The 34 historical trades still carry the old
cumulative field; the reconstructed true concurrency in 0j remains 1 or 2.

### 6. SQLITE `cannot commit - no transaction is active` - REPORT ONLY

Reproduced, not fixed. `storage/db.py` opens one
`sqlite3.connect(..., check_same_thread=False)` connection and shares it
across the HTTP request threads with no lock. Two threads inserting into the
same connection reproduce the live error inside one attempt:

```
2 x OperationalError: cannot commit - no transaction is active
```

A 3-thread variant also produces `cannot start a transaction within a
transaction`, and its mirror is confirmed in isolation:

```
sqlite3.connect(...); c.execute("COMMIT")
-> OperationalError: cannot commit - no transaction is active
```

Root cause: `BEGIN` is implicit on the first write, and one thread's `commit()`
clears or commits another thread's transaction, so the second thread's commit
has nothing to commit. A safe fix needs a connection lock or a per-thread
connection; neither was applied, per the report-only instruction. Live
`paper-trading/status` currently shows `last_error=''`.

### 7. RESTART AND VERIFICATION

Book confirmed flat (`open=0`), then PID 12400/6888 stopped and the engine
started **once** at **2026-10-26 05:51:49 UTC** (launcher PID 10060, worker
17268) with `ALGOCORTEX_EXPLORER=1`.

| Check | Result |
|---|---|
| `/api/positions` | open=0, closed=34, balance/equity 10,609.59, floating 0 |
| `/api/health` | online, scanner running, `can_reach_broker=False`, `mt5_enabled=False`, `allow_live_account=False` |
| `/api/control/paper-trading/status` | `enabled=False`, `state=OFF`, `last_error=''` |
| `/api/mig/status` | `entries_enabled=False`, `state=OFF`, `open_count=0`, `can_reach_broker=False` |
| `/api/news/v2` | status OK, 3 of 4 sources healthy (`fred=unconfigured/0`, `bls=ok/1`, `bea=ok/48`, `fed=ok/20`), `next=0`, `headlines=0` |
| FOMC warning | `FOMC coverage EXPIRES on 2026-12-09 (44 days)`, `blocks_trading=False` |
| `/api/governor` | `allowed=False`, `halted=True`, `streak=4`, `trades_taken=14`, `starting_balance=10668.0`, `realised_pnl=107.30` - halt intact |
| `/api/performance` | `paper.by_close_cause` present with the three groups above |

### 8. TESTS RUN

Targeted only, all on temporary directories. The full suite was not run
because it writes to the live journal.

| Test | Result |
|---|---|
| `tests/test_opening_balance_seed.py` | 8 passed (new) |
| `tests/test_open_at_entry.py` | 6 passed (new) |
| `tests/test_close_cause_report.py` | 19 passed (new) |
| `tests/test_close_attribution.py` | 48 passed |
| `tests/test_governor_feed.py` | 26 passed |
| `tests/test_daily_loss_governor.py` | 123 passed, 1 failed - only the known unrelated `trading universe is the three named instruments` |
| `tests/test_daily_loss_governor_integration.py` | 19 passed, 0 failed |

Live journal line count unchanged at 238. `frontend` rebuilt cleanly
(`index-x2ni0VpU.js`); `dist/` is gitignored.

### 9. STILL OPEN

1. `FRED_API_KEY` is unset, so `/api/news/v2` has no scheduled events
   (`next=0`) and only the RSS sources deliver headlines.
2. The live governor still stores `realised_pnl=107.30` against a ledger of
   -134.95; the stop-out feed fix is forward-only.
3. The SQLite shared-connection defect has **no** code fix applied.
4. The quarantine sidecar and the control audit log live under gitignored
   `logs/`; they are evidence on disk, not tracked artifacts.

---

## 0j. 2026-10-26 05:21 UTC - flat-book restart, the CLOSE ALL forensics, and the 4-loss halt

### 1. RESTART AND VERIFICATION

Paused entries first, confirmed `open=0` from `/api/positions`, stopped PID
1792, and started PID 12400 with `ALGOCORTEX_EXPLORER=1`. Nothing was
closed and no manual trade was placed.

| Check | Result |
|---|---|
| `/api/positions` | open=0, balance 10,609.59, equity 10,609.59, floating 0 |
| `/api/health` | online, scanner running, `can_reach_broker=False`, `mt5_enabled=False`, `allow_live_account=False` |
| `/api/mig/heartbeat` | amber, `entries=False`, `open=0`, caption "MiG - paused, entries off, last scan 0s ago" |
| `/api/mig/status` | `news=OK`; sources `fred,bls,bea,fed`; `would_block.code=NEWS_CLEAR`; calendar `expiring`, `blocks_trading=False` |
| `/api/news/v2` | status OK, 3 of 4 sources healthy (`fred=unconfigured/0`, `bls=ok/1`, `bea=ok/48`, `fed=ok/20`), `next=0`, `headlines=0` |
| FOMC warning | `FOMC coverage EXPIRES on 2026-12-09 (44 days)` |
| `/api/governor` | `allowed=False`, `halted=True`, `streak=4`; halt reason unchanged |
| `/api/control/paper-trading/status` | `enabled=False`, `state=OFF`, `last_error=''` (the 05:20 SQLite error is not present after restart) |

The feed fix is loaded, but no stop-out has occurred since the restart, so
the live counter has not yet been exercised. The 26 assertions in
`tests/test_governor_feed.py` already prove the path.

### 2. WHAT CLOSED THE FOUR SMALL LOSSES

**It was not the bot's basket take-profit. It was `POST
/api/control/close-all`, the dashboard "Close all" button, i.e. a person or
an external caller flattening the book.** It has no profit threshold: it
closes every position at market (`respect_stop=true`).

| Time UTC | Tickets | Net | Net R | Ledger reason | Ledger `closed_by` |
|---|---|---|---:|---|---|
| 04:56:49 | 1000032 / 1000033 | -0.87 / -1.69 | -0.01 / -0.02 | `CLOSE ALL` | `operator` |
| 04:59:46 | 1000034 / 1000035 | -0.78 / -1.38 | -0.01 / -0.02 | `CLOSE ALL` | `operator` |

The proof is timing, not the label:

1. The scanner's basket path calls `basket.record_close(...)`, which calls
   `start_cooldown(canonical)` with `RESHOT_COOLDOWN_BARS = 12`, and
   `core/decision.py` refuses a re-entry with `BASKET_COOLDOWN`.
2. After the 04:56:49 close, 1000034/1000035 were opened at 04:56:50 and
   04:56:53 - **1 to 4 seconds later**. A 12-bar cooldown cannot expire in
   that time. The same thing happened at 04:52:02 -> 04:52:05/08 and at
   00:18:24 -> 00:18:27/30.
3. The basket branch cannot close a negative basket at all. `evaluate()`
   returns `TAKE_PARTIAL` below `PROFIT_TAKE_MIN_FLOOR = $0.40`; the two
   baskets were **-2.56** and **-2.16**.
4. `server.py:1488` calls `signal_engine.close_all(...)` with no
   `closed_by`, so `core/signals.py` uses its documented default
   `OPERATOR`. That is why the stamp says operator: for this endpoint the
   stamp is correct. The scanner now passes `BOT` (commit 5d3670c).

The server does not log the caller of `close-all`, so the records cannot
identify the person. That is an audit gap, not an attribution failure.

**The bot's profit-taking rule, for the record (it did not fire):**

- trigger: `basket_profit >= target`
- `target = max($0.40, 0.50 x basket dollar risk)`
- pulled to 70% of target when price is within 1.0 ATR of the level that
  would stop it; pulled to 60% when the move has consumed 2.0 ATR
- on a close it starts a 12-bar cooldown per instrument.

**All 34 closes in the trailing 24 hours** (22:40 UTC 25th to 04:59 UTC
26th). "Cost" is `exit_cost`; only stop-outs carry it.

| Time UTC | Tickets | Reason | By | Net | Net R | Cost |
|---|---|---|---|---|---:|---:|---:|
| 22:40:32 | 1000002/3 | CLOSE ALL | operator | +13.20 / +13.36 | +0.25 / +0.25 | 0 |
| 23:39:58 | 1000004/5 | CLOSE ALL | operator | +1.41 / +0.75 | +0.02 / +0.01 | 0 |
| 23:42:09 | 1000006/7 | OPERATOR FLAT FOR RESTART | operator | -23.48 / -24.75 | -0.37 / -0.38 | 0 |
| 23:46:08 | 1000008/9 | STOP | bot | -42.42 / -42.23 | -1.01 / -1.01 | 0.46 each |
| 23:48:26 | 1000010/11 | CLOSE ALL | operator | +17.63 / +28.46 | +0.26 / +0.43 | 0 |
| 23:53:00 | 1000012/13 | OPERATOR FLAT FOR MIG RELOAD | operator | +8.06 / +6.24 | +0.12 / +0.09 | 0 |
| 23:56:10 | 1000014/15 | CLOSE ALL | operator | +15.32 / +14.61 | +0.23 / +0.22 | 0 |
| 23:57:31 | 1000016/17 | CLOSE ALL | operator | +10.75 / +10.00 | +0.41 / +0.37 | 0 |
| 23:57:43 | 1000018/19 | CLOSE ALL | operator | +7.08 / +2.80 | +0.21 / +0.08 | 0 |
| 00:01:49 | 1000020/21 | STOP | bot | -39.68 / -36.86 | -1.01 / -1.01 | 0.46 each |
| 00:18:24 | 1000022/23 | CLOSE ALL | operator | +22.20 / +23.70 | +0.32 / +0.34 | 0 |
| 00:18:58 | 1000024/25 | CLOSE ALL | operator | +8.70 / +13.63 | +0.12 / +0.20 | 0 |
| 01:00:07 | 1000026/27 | STOP | bot | -83.52 / -82.19 | -1.01 / -1.01 | 0.46 each |
| 04:52:02 | 1000028/29 | CLOSE ALL | operator | +17.09 / +17.09 | +0.35 / +0.35 | 0 |
| 04:56:27 | 1000030/31 | CLOSE ALL | operator | +5.68 / +3.93 | +0.09 / +0.06 | 0 |
| 04:56:49 | 1000032/33 | CLOSE ALL | operator | -0.87 / -1.69 | -0.01 / -0.02 | 0 |
| 04:59:46 | 1000034/35 | CLOSE ALL | operator | -0.78 / -1.38 | -0.01 / -0.02 | 0 |

Net of all 34 = **-118.16**; six stop-outs cost **2.76** in total
(0.46 each), all other closes **0.00**.

### 3. THE 4-CONSECUTIVE-LOSSES HALT (UNCHANGED)

`MAX_CONSECUTIVE_LOSSES = 4`. `Governor.record_trade_closed(profit)`:

- `profit < 0` -> `consecutive_losses += 1`
- `profit > 0` -> `consecutive_losses = 0`
- `profit == 0` -> neither

`check_consecutive_losses()` halts at `>= 4` and persists `halted=true` in
`logs/governor.json`, so a restart cannot reset it. A `close_all` counts
**each position**, not each batch.

**-0.78 is a loss.** It is negative, so it incremented the streak. The last
four closes -0.87, -1.69, -0.78, -1.38 are the four consecutive losses that
triggered the halt at 04:59:46. The earlier +34.18 and +9.61 had reset the
streak to zero, and the four stop-outs before that never reached the
governor because the feed was broken at the time.

**How it clears:** there is no time-out during the day. It clears
(a) automatically on the next local-midnight rollover - `_roll_day_if_needed`
sets `halted=false`, `consecutive_losses=0` - or (b) manually through
`resume()` on Bot Control, which also zeroes the streak. The halt text says
"until you review the setup", but the day rollover clears it whether or not
anyone reviewed it. That mismatch is existing behaviour and was NOT changed.

### 4. DAILY P/L AGAINST THE 3% LIMIT

The governor day is 2026-10-26, local time = UTC here.

```
16 closes since 00:00 UTC:
  four stop-outs          -39.68 -36.86 -83.52 -82.19  = -242.25
  twelve other closes     +22.20 +23.70 +8.70 +13.63
                          +17.09 +17.09 +5.68 +3.93
                          -0.87 -1.69 -0.78 -1.38       = +107.30
  true day P/L                                         = -134.95

3% of opening balance 10,668.00 = 320.04
loss used 134.95 / 320.04 = 42.2% of the ceiling
room remaining = 320.04 - 134.95 = 185.09
```

The governor currently stores `realised_pnl = +107.30`, because it only saw
the twelve non-stop closes. The four stop-outs happened before the 0h feed
fix was loaded, so the stored figure is **optimistic by exactly 242.25**.
It does not report a daily-loss breach. The corrected figure does not breach
the limit either, so **the halt is the consecutive-loss rule, not the daily
loss rule**.

One further measurement point: `starting_balance` was seeded lazily at
00:01:49 at **10,668.00**, which is the balance *after* the first two
stop-outs. The balance at midnight was **10,744.54**, so the day actually
lost 134.95 from a 10,744.54 open. Measuring balance minus the governor's
stored opening gives -58.41; that is not the day's P/L, it is an artefact of
seeding after the losses. See defect 2 in section 6.

### 5. EXPLORER REPORT (34 closed EXPLORER trades)

Every one of the 34 ledger trades is `profile=EXPLORER`,
`version=v1.1-gates`, `origin=internal autopilot`; all have session,
`position_uid` and `would_have_blocked`. No control trades (every trade was
blocked by at least one gate), so the report has no baseline.

Overall: 34 trades, **64.71% win rate, -118.16, -2.0979R total,
-0.0617R expectancy, PF 0.6889, max drawdown 185.95.**

**By would-have-been-blocked gate** (groups overlap; they do not sum to 34):

| Gate | n | Win % | Net | Net R | Expectancy R | PF | Max DD |
|---|---:|---:|---:|---:|---:|---:|---:|
| QUALITY_CHECKLIST | 34 | 64.71 | -118.16 | -2.0979 | -0.0617 | 0.6889 | 185.95 |
| SESSION_TIME | 34 | 64.71 | -118.16 | -2.0979 | -0.0617 | 0.6889 | 185.95 |
| REGIME_GATE | 16 | 37.50 | -237.19 | -3.6854 | -0.2303 | 0.2180 | 276.26 |
| ENTRY_LOCATION | 13 | 53.85 | -0.99 | +0.0649 | +0.0050 | 0.9813 | 48.23 |
| INTO_TREND | 8 | 50.00 | +39.07 | +0.7757 | +0.0970 | 9.2775 | 4.72 |
| **control (blocked by nothing)** | **0** | - | - | - | - | - | - |

**By session:** all 34 are `asia` (the whole run 22:40-04:59 UTC):
64.71% win, -118.16, -2.0979R, PF 0.6889. No London/New York sample.

**By positions open at entry:** the raw field groups 0-21 (each bucket 1-3
trades) because `open_at_entry` counts cumulative opens, not concurrent
ones - the known `paper/broker.py:1054` defect. Reconstructed from the
open/close timestamps, the true concurrency is much simpler:

| Actually open at entry | n | Win % | Net | Net R |
|---|---:|---:|---:|---:|
| 1 | 17 | 64.7 | -63.63 | -1.0400 |
| 2 | 17 | 64.7 | -54.53 | -1.0500 |

**Version 1 count:** **0 of 50** for the current `v1.1-gates` chain. 0
legacy-untagged, 0 earlier versions. All 34 are held out because they are
EXPLORER trades, and all 34 fall inside the explorer report, not the
Version 1 sample. The 16 suspect journal EXIT lines (defect 1) are not in
the ledger and are not counted.

**Costs:** total `exit_cost` **2.76** over 34 trades = **0.0812 per trade**;
0.46 per stop-out (six of them) and 0.00 on the other 28. Gross -115.42 vs
net -118.16. Recorded spread is 0.5 pip on every trade (17 pips total).

### 6. DEFECTS FOUND, NOT FIXED

1. **The live journal was polluted by test/direct calls.** 16 extra EXIT
   records for already-closed tickets 1000002/1000003 were written at
   04:47:59, 04:48:47, 04:48:54 and 05:12:45, with contradictory reasons
   (`HUMAN CLOSE`, `ORDER CLOSE`, `RISK OFF FLATTEN`, `STOP`) and prices.
   They are not in `broker.closed`; the ledger is authoritative. This is
   the same isolation failure as 4a/4d. Fix the test redirects before
   trusting any journal-derived figure.
2. **Opening balance can be seeded after the day's first losses.** On a day
   where a stop-out lands before the first gate check, `record_trade_closed`
   rolls the day and counts the loss, then `ensure_opening_balance` seeds
   the post-loss balance. The same loss is then inside both the baseline
   and `realised_pnl`, so the 3% ceiling is effectively halved. It did not
   bite today because the four stop-outs predate the feed fix, but the
   current code can do it. Seed the opening balance at rollover instead.
3. **SQLite error on the risk-blocked path.** `mark_signal_taken` raised
   `sqlite3.OperationalError: cannot commit - no transaction is active`
   (`storage/db.py:243` via `core/signals.py:655`, BLOCKED_BY_RISK) at
   05:20. It is gone after the restart (`last_error=''`), so it needs a
   reproduction before being called a live defect.
4. **`POST /api/control/close-all` has no caller audit.** It takes no
   actor, writes no request log, and defaults `closed_by=operator`. The
   ledger cannot distinguish a person from a script.
5. **`open_at_entry` is cumulative, not concurrent** (`paper/broker.py:1054`).
   The explorer's raw 0-21 grouping must not be quoted as stacking.
6. **The comment in `core/signals.py:843-849` is wrong.** It attributes the
   00:18 closes to the scanner's basket rule; the 3-second re-entries show
   the cooldown never ran, so they came from the dashboard endpoint.

### 7. STATE NOW

Entries OFF, book flat, halt intact. No code was changed except this
document. To resume, the halt has to be cleared deliberately (Bot Control
resume, or the next UTC midnight rollover); turning entries ON alone will
not bypass it. Do not turn entries on until you have decided that.

---

## 0i. 2026-10-26 - Stage A news is read-only, and the FOMC list now warns

The instruction was Stage A only: fetch, classify, log, expose, and answer
MiG read-only. **No import from `core/decision.py`. No gate change. No
restart while a position is open.** Both holds were kept.

### 1. THE FOMC LIST WAS RUNNING OUT IN SILENCE

`data/calendar.py` carries `FOMC_2026` as a literal list ending 2026-12-09.
On this date that is **44 days away**. Nothing warned, and a calendar with
no future FOMC dates is indistinguishable from one that knows there are no
meetings.

`fomc_coverage(when=None, warn_days=60)` now returns `state`:
`ok` / `expiring` / `expired` / `unknown`, plus `next`, `last_known`,
`days_to_expiry`, a human `warning`, and `blocks_trading=False`. It reads
every `FOMC_*` literal in the module, so adding `FOMC_2027` needs no second
edit.

It is carried in three places:

- `calendar.check()` - as `fomc` and `warning` **beside** the verdict. The
  existing `pass`/`reason` are untouched.
- `GET /api/health` - as `calendar`.
- `GET /api/mig/status` and MiG's status reply - as `calendar`, printed as
  `Calendar warning: ...`.

Today it says:

```
FOMC coverage EXPIRES on 2026-12-09 (44 days). Add the next year's
announced dates before then. This warning does not block trading.
```

### 2. THE NEWS PACKAGE (`news/`)

Sources are FRED, BLS, BEA and the Federal Reserve, and nothing else.
Reuters has no public RSS and needs a licence; X is pay-per-use and off;
Kitco has no confirmed official feed; FXStreet is off until its terms are
accepted. All of that is asserted by name in the test, so a later addition
has to be deliberate.

| File | What it is |
|---|---|
| `news/model.py` | `NewsEvent`, validation, ISO-8601 UTC times |
| `news/classify.py` | versioned impact table keyed by EVENT NAME |
| `news/store.py` | append-only JSONL under `logs/news/` |
| `news/sources/base.py` | injected transport; the only socket in the package |
| `news/sources/fred.py` | scheduled release dates (needs a key) |
| `news/sources/rss.py` | BLS / BEA / Fed official feeds |
| `news/pipeline.py` | fetch, dedupe, snapshot, background loop |
| `news/gate.py` | `NEWS_RISK` verdict - **not wired in** |
| `news/status.py` | read-only summary for MiG and the dashboard |
| `tests/test_news_stage_a.py` | 79 assertions |
| `tests/test_fomc_expiry.py` | 26 assertions |

Rules that are enforced by tests, not by intent:

- **Structured only.** Every record validates source, impact, currency and
  timestamps. An invalid record is dropped and counted, never shown.
- **Text is inert.** `news/gate.py` and `news/status.py` are parsed and
  fail if the field name `headline` appears in them *at all*. A record whose
  text shouts "BUY XAUUSD NOW" cannot change a verdict, because impact comes
  from the event-name table, not from the words.
- **Only confirmed scheduled events could ever block.** An RSS item is a
  publication, marked `confirmed=False` and `impact="low"` by construction.
  An alarming Fed headline cannot gate.
- **Fail-safe.** Every source raising produces `NEWS_FEED_DOWN`,
  `pass=True`, `blocked=False`, and the reason says trading continues. The
  test drives exactly that.
- **No decision import.** `core/decision.py` is parsed and must not mention
  `news` or `NEWS_RISK`.
- **Append-only.** `logs/news/events-YYYY-MM-DD.jsonl`; mode is `"a"`; the
  test parses `store.py` for any truncate/delete path. The same event is
  logged once; a repeat refresh writes nothing.
- **Secrets from environment only.** `FRED_API_KEY` is read from the
  environment; the test proves the key never reaches a recorded event or a
  log line.

FRED gives a DATE, not a time. Scheduled events carry
`time_confidence="assumed"` - 12:30 UTC for US data, 19:00 UTC for an FOMC
statement - rather than pretending the time is confirmed.

### 3. WHAT IS EXPOSED

- `GET /api/news/v2` - status, per-source health, next confirmed events,
  the inert publications list, and the FOMC coverage warning. It triggers a
  **non-blocking** background refresh and returns the current snapshot.
- `GET /api/mig/status` - gains `news`, `headlines` and `calendar`.
- `GET /api/health` - gains `calendar`.
- MiG: **"what news is coming"** and **"why are you standing aside"**.
  Both answer from the in-memory snapshot, open no file and change nothing.
  MiG still cannot mute, dismiss, or trade on news.

The existing `data/news.py` (Forex Factory mirror) is untouched and still
serves only the legacy Ideas panel. It does not gate trading and it was
already returning `feed_error='rate-limiting'` live.

### 4. TESTS AND WHAT THEY PROVED

```
python tests/test_fomc_expiry.py       26 passed, 0 failed
python tests/test_news_stage_a.py      79 passed, 0 failed
python tests/test_mig.py              165 passed, 0 failed
python tests/test_governor_feed.py     26 passed, 0 failed
python tests/test_gold_session.py      27 passed, 0 failed
python tests/test_pipeline.py          97 passed, 0 failed
```

Unrelated failures left alone, all predating this change and none touching
the news or calendar paths: `test_dashboard` (history API returns 40 rows
while the DB holds 577), `test_multitimeframe` (`D1` in `SCAN_TIMEFRAMES`
has no weight), `test_ideas` (session-hours assertions run at 05:00 UTC
when London/New York are closed), `test_history_and_exits` and
`test_daily_loss_governor` (a three-instrument universe on an install with
only XAUUSD), `test_signal_logging` (historic-row fixture).

### 5. WHAT IS NOT DONE, ON PURPOSE

- **Not loaded.** PID 1792 predates all of this. The background news loop
  starts only when `serve()` next starts, and the coverage warning appears
  only in the new code. Nothing was restarted with 1000028/1000029 open.
- **No gate.** `NEWS_RISK` exists as a function and is not registered in
  `decision.py`, `gate_policy.py`, `session.py` or `quality_checklist.py`.
  The derived calendar still gates exactly as before.
- **Stage B (shadow) and Stage C (wire the gate)** need separate approval.
  Stage C also has to decide whether the derived calendar stays as an
  offline fallback or is retired.

### 6. WHAT YOU NEED TO PROVIDE

Only one key, and only for the scheduled half:

| Source | Key | Where to get it |
|---|---|---|
| FRED | `FRED_API_KEY` | https://fredaccount.stlouisfed.org/apikeys - free account, key created immediately |
| BLS | none (official RSS) | - |
| BEA | none (official RSS) | - |
| Federal Reserve | none (official RSS) | - |

Set it in the environment before starting the engine, never in git:

```powershell
$env:FRED_API_KEY = "your-key"
```

Without the key, FRED reports `unconfigured` (not `down`), the RSS sources
still deliver, and trading is unaffected.

### 6b. A REPOSITORY NOTE

`.gitignore` ignores `data/` because it was written for the live paper
snapshot, but `data/calendar.py` is hand-written code that lives there. The
coverage fix is therefore force-added (`git add -f data/calendar.py`) so it
is actually reviewable and revertable. This does not change the ignore rule
for the data files themselves. The same trap still applies to any future
edit under `data/`, and is worth fixing deliberately rather than by force
each time.

### 7. THE RESTART, WHEN THE BOOK IS FLAT

The usual cycle: pause entries, do not close anything, wait for the book to
close itself, verify `open=0`, stop the process, start
`python -u run.py` with `ALGOCORTEX_EXPLORER=1`, verify
`/api/news/v2` and `/api/mig/status`, then re-enable entries. Do not use
CLOSE ALL and do not place a manual trade to get there.

---

## 0h. 2026-10-26 - the risk governor is asked, but it was not being told

### THE QUESTION

"Does it use the risk management engine?"

**For entries, yes.** `paper/broker.py:1412` builds the trading broker as
`PaperBroker(governed=True)`. `open_position()` calls `_risk_gate()` as the
last step before a position exists (`paper/broker.py:699`), and a governor it
cannot reach is a refusal, not permission (`paper/broker.py:703-715`). The
gates are the daily-loss ceiling (3.0%), consecutive losses (4), open
positions (6; 8 under explorer) and trades today (20). MiG cannot bypass any
of this: it can only flip the autopilot switch, and every fill after that
still passes the gate.

**For the daily ceiling, no — not as it was running.** The governor measures
closed trades, and the bot's own stop-outs never reached it.

### THE DEFECT

There were two, one behind the other.

**1. `enforce_exits` returned an empty list, always.**

```python
for ticket in before:
    position = broker.positions.get(ticket)      # keyed by position_uid
```

`broker.positions` is keyed by `position_uid`, not by ticket
(`paper/broker.py:1062`), so `.get(ticket)` always found `None`. `closed`
stayed empty, `if closed:` never ran, and the scanner's
`stopped = enforce_exits()` was always false. Nothing downstream of that
block — the outcome write, and later any risk notification — could run.

**2. Nothing told the governor about a stop.**

Only `signals.close_position()` and `close_all()` reach `_record_outcome()`,
and `_record_outcome()` is the only caller of
`governor.record_trade_closed()`. `enforce_exits()` closed through
`broker.update_all()` and never called either. So stop-outs and target hits
were invisible to the daily ceiling and to the consecutive-loss halt.

### THE PROOF, FROM THE LIVE LEDGER

Day 2026-10-26 held eight closes:

```
00:01  #1000020  STOP/bot       -39.68
00:01  #1000021  STOP/bot       -36.86
00:18  #1000022  CLOSE ALL      +22.20   basket profit rule
00:18  #1000023  CLOSE ALL      +23.70   basket profit rule
00:18  #1000024  CLOSE ALL       +8.70   basket profit rule
00:18  #1000025  CLOSE ALL      +13.63   basket profit rule
01:00  #1000026  STOP/bot       -83.52
01:00  #1000027  STOP/bot       -82.19
```

`GET /api/governor` said `realised_pnl = +68.23`, which is exactly the four
basket closes. The four stop-outs, **-242.25**, were absent. The gate then
reported:

```
Daily loss budget remaining: 385.35 of 317.12.
```

More room than the budget — arithmetic that cannot mean anything. Against the
governor's own opening balance of 10,668.00 the real day was **-97.48**, and
the realised balance was 10,570.52. A losing day driven by stops could have
passed 3% without the ceiling moving.

### THE THIRD THING: WHO CLOSED THE BASKET

All four 00:18 closes said `closed_by=operator`. Nobody clicked: the scanner's
basket rule called `signal_engine.close_all()`, which had no `closed_by`, so
`PaperBroker.close_all`'s default `OPERATOR` was written. The explorer report
separates strategy results from interruptions by reading that field, so the
bot's own profit-taking was being recorded as a human act.

### THE FIX (ON DISK, NOT LOADED)

- `core/signals.py::enforce_exits` reads the records this call appended to
  `broker.closed` instead of looking tickets up in the uid-keyed map, and
  calls `governor.record_trade_closed()` for each one. A governor that raises
  is printed to the engine log and does not stop the remaining stops from
  being honoured — silent is not an option, because a ceiling fed nothing
  reads as healthy.
- `core/signals.py::close_all` takes `closed_by`; the default stays
  `OPERATOR`, so the dashboard CLOSE ALL is unchanged.
- `scanner.py` passes `closed_by=BOT` on its basket call.
- `tests/test_governor_feed.py` — 26 assertions: stop and target reach the
  governor once, with the record's own profit; a raising governor is reported
  and both positions still close; the basket says BOT and the dashboard says
  OPERATOR; the scanner's call carries `closed_by=BOT` (parsed with AST, not
  grepped); the governor's total equals the ledger's. **15 of them failed on
  the old code.** The corrected defects were found by writing the test, not by
  reading the file twice.

Existing suites re-run: `test_close_attribution` 48/48, `test_paper` 92/92,
`test_daily_loss_governor_integration` 19/19. Two unrelated assertions fail in
`test_history_and_exits` and `test_daily_loss_governor` because they expect
`config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"]` and this
installation has only XAUUSD enabled; `test_signal_logging` fails on a
historic-row fixture in the temp database. None of them touches the changed
code.

### WHAT IS STILL WRONG

- **The fix is not loaded.** The engine running now still has both defects.
  Every stop-out until the next restart is invisible to the ceiling. Loading
  it needs the usual flat-book cycle: pause entries, close nothing, wait for
  the book to close itself (or an authorised operator close), verify `open=0`,
  stop the process, start `python -u run.py` with `ALGOCORTEX_EXPLORER=1`,
  verify, re-enable entries.
- **Today's governor figure was not rewritten.** It still records +68.23 for a
  day that was -97.48. The operator chose "fix the feed" over "reconcile the
  stored state", so `logs/governor.json` is untouched. The 3% ceiling for the
  rest of this day is therefore optimistic by 165.71 (roughly 1.55% of the
  opening balance). A restart does not correct it; the stored realised total
  persists across restarts for the same day.
- **MiG still does not report the governor.** `/api/mig/status` has no
  `governor` field, and a `RISK_GOVERNOR` refusal lands in the decision row's
  `reason` with `blocking_rule` null, so MiG can say "not blocked by any gate"
  while the risk engine is the thing refusing.
- **`open_at_entry` counts cumulative opens, not concurrent ones.**
  `broker.positions` keeps closed positions (keyed by uid), and
  `paper/broker.py:1054` uses `len(self.positions)`. Observed: two positions
  stopped out, `len(positions) == 2`, and the next entry recorded
  `open_at_entry=2`. That field is explorer attribution, not a risk limit, but
  it overstates concentration. Not fixed here.

---

## 0e. 2026-10-24 - the ledger was cleared on purpose, at 10,727.75

The operator asked for the realised figure to be cleared and the account to
open at **10,727.75**. Done, with the whole old ledger archived first.

### WHAT WAS ARCHIVED

`backup_reset_20261024_110753/` (gitignored, on disk only):

```
paper_account.json          24 closed, 0 open, balance 10685.19
paper_account_after_reset.json   the coherent 10000 reset, kept for the audit
algo_cortex.db              57 signals, all trades
algo_cortex_after_reset.db
governor.json               the 2026-10-15 state, streak 27, cumulative 1153.28
legacy_records.json         the LEGACY/SUSPECT classification of all 23
decisions-2026-10-24.jsonl  the day's decision journal
```

The archived `paper_account.json` SHA256 begins `D45FD86D7B9B2748`; the copy and
the original hashed identically before the reset.

**What the cleared ledger said, and what it does not say any more:**

```
BELIEVABLE   4 trades   0.00% win rate   -116.12   -0.6325R   PF 0.0
AS REPORTED 23 trades  82.61% win rate   +622.87   +0.5926R   PF 6.364
```

Those are historical. **The live account has no trades and no result.** Do not
quote either figure as current, and do not treat the fresh 10,727.75 as a
starting point from which the old strategy "broke even" — the two ledgers are
not continuous.

### THE RESET WAS TWO STEPS, AND THE SECOND ONE IS THE LESSON

`POST /api/control/reset {"confirm":"RESET"}` cleared the book, closed records
and the DB. It produced a coherent account — but at **10000**, not 10727.75.

`PaperBroker.reset()` sets `balance = starting_balance`, and `starting_balance`
is restored by `paper/persistence.py` from the SNAPSHOT, not from config. So
changing `config.PAPER_STARTING_BALANCE` alone never reaches a running account
that has a snapshot on disk; the snapshot's own baseline wins.

That matters beyond this reset: `total_profit` is `balance - starting_balance`.
Resetting the balance without moving the baseline would have shown a phantom
**+727.75 of profit on an account with zero trades** — a fabricated gain created
by a housekeeping action, which is the exact class of error this project has
spent the week removing.

So the baseline was moved too, and **only after asserting the book was empty**:

```python
assert not open_rows   and not closed_rows        # refuses otherwise
acct["balance"] = acct["starting_balance"] = 10727.75
```

Now: `balance 10727.75, starting_balance 10727.75, total_profit 0.0, equity
10727.75, 0 trades, 0 signals, 0 trades in the DB`.

`config.PAPER_STARTING_BALANCE` is **10727.75** and carries a comment saying it
is a baseline, not a running total, and why it has to move with the account.

### THE GOVERNOR FILE WAS REMOVED, NOT EDITED

`logs/governor.json` was archived, then deleted. A missing state file is a
supported, documented state: `_load()` returns the default — today, zero streak,
not halted, no starting balance, cumulative 0. That is a genuinely fresh risk
ledger, rather than a new account carrying `cumulative_realised_pnl = 1153.28`
for trades that no longer exist. It was **not** hand-edited to look clean while
keeping the old numbers.

### A DEFECT THE RESET EXPOSED, NOT FIXED

At 10:52:27 a **BTCUSD** trade was opened from the dashboard's Trade screen and
closed 22 seconds later for -0.27. It is in the archived ledger as ticket
1000110, uid `e1a4c176…`. The close is correct — `HUMAN CLOSE` / `closed_by
operator`, which is the new attribution working. The OPEN is mislabelled:
`origin` is `"bot"` for a trade a person placed from that screen.

`Trade.jsx:390` builds `idempotency_key = canonical|side|lots`, which is how it
is identifiable; the order goes through `execution/paper_backend`, which takes
`origin` from the broker default. A person's order is recorded as the bot's.

Left alone: no further code changes without a defect, and the record it affected
has been archived. **Worth fixing before the next manual order**, because
`origin` is what separates "the strategy did this" from "a human did this".

## 0f. 2026-10-25 — the engine traded, and the audit was reading another bot's log

The market opened at Sun 22:00 UTC. The engine was restarted, entries were
re-armed, and it traded. Then every further entry was refused, not by a market
gate but by `STATE_CONSISTENCY`.

### WHAT WAS TRADED

```
1000002 XAUUSD BUY 0.07 @ 4000.263  -> CLOSE ALL / operator   +13.20  R 0.25
1000003 XAUUSD BUY 0.07 @ 4000.240  -> CLOSE ALL / operator   +13.36  R 0.25
1000004 XAUUSD BUY 0.07 @ 4002.106  SL 3992.628  TP 4016.324  OPEN  uid 90fce801…
1000005 XAUUSD BUY 0.07 @ 4002.201  SL 3992.628  TP 4016.562  OPEN  uid c2be388e…
```

Balance 10,754.31, figures 2 closed, net +26.56. `session=asia`,
`profile=EXPLORER`, `would_have_blocked` on 1000004 names ENTRY_LOCATION,
QUALITY_CHECKLIST and SESSION_TIME — all three are explorer-relaxed by name,
and the SAFETY one (`SESSION_TIME`) is a declared override. `GROUP_CAP` then
stopped a third metals position (2 of 2), which is the cap working.

### THE DEFECT: THE AUDIT WAS RIGHT, THE RECORD WAS WRONG

`paper/simulator.state_audit_paths()` pointed `session_trades` at
`logs/paper_session_trades.jsonl` — the log of the **external** paper session,
a separate process whose last write was 2026-10-12. The in-process engine has
never written a line to it.

So the first time the engine opened its own position, the audit found tickets
1000004/1000005 in `data/paper_account.json`, found no ENTRY for them in a log
that only ever described a different bot, and blocked. Correctly: given the
record it was reading, the account really did hold unexplained exposure.

### THE FIX

* `paper/trade_log.py` — an ENTRY/EXIT line per event in the shape
  `state_audit._tickets()` already reads. Path resolved from
  `config.DATA_DIR` **at call time**, so `tests/_isolation.py` redirects it
  exactly as it redirects `paper_account.json`.
* `PaperBroker.open_position` / `_close` write to it, after `_changed()` so the
  snapshot is never delayed by the log. A write failure is swallowed: losing an
  audit line must not stop a fill.
* Only the live singleton records. `on_change is None` on every other broker, so
  tests and backtests cannot append to the live log.
* `reset()` TRUNCATES the log. Ticket numbers restart at 1000001 on reset, so old
  lines would describe a different trade on the same number.
* The empty log is created in `autopilot.restore()` on the live boot path, **not
  at import**. An import-time side effect left a `data/paper_account_trades.jsonl`
  behind whenever a test imported the broker without isolating `DATA_DIR` — the
  same class of write that `tests/_isolation.py` exists to prevent.
* `state_audit_paths()` now points at that log, and returns
  `session_snapshot=None`. The snapshot exists to cross-check a SECOND book; the
  internal engine has one book, and comparing the account with itself reported
  every position as a duplicate.

### TWO LATENT BUGS THE FIX EXPOSED

1. **`_classify_positions` could never return `OPEN`.** The branch was
   `elif session_alive or ticket in account_tickets: UNRESOLVED`, so any
   position the live account actually held was "unresolved" and blocked every
   entry made while ANY position was open. The docstring describes the correct
   behaviour; the code did not implement it. It was invisible while the account
   was empty — which it was every time it ran until this session. Now: in the
   account → `OPEN`; live session with no account row → `UNRESOLVED`; dead
   session → `HISTORICAL`.
2. **The "two books" duplicate check fired on one book.** `DUPLICATE_EVENT` was
   reported whenever an open account ticket appeared in the log — which, now
   that the log is the account's own history, is every position. It is only an
   inconsistency when a second book was actually supplied, so it is gated on
   `session_snapshot` being present.

`tests/test_account_trade_log.py` (30 assertions) pins the whole chain, and the
third case is the one that can fail: **delete the ENTRY line and the audit must
block and name the ticket.** Without that, the passing cases could be reading a
file the audit ignores.

### WHAT IS NOT DONE

The fix is on disk and committed, **not loaded**. The engine cannot be
restarted while 1000004/1000005 are open, and those two positions predate the
log, so they will still be "unexplained" the moment the new code boots. Once
the book is flat — stop, target, or an operator close — restart with
`ALGOCORTEX_EXPLORER=1` and `STATE_CONSISTENCY` clears.

## 0g. 2026-10-25 — MiG: a heartbeat you can see and a front door with two keys

The operator asked for MiG: a face in the top-left that says whether the
engine is alive, an offline chat that answers only from what the engine already
knows, and a front door whose two allowed actions are enforced in code. No AI,
no API key, no reading `data/` or `storage/` from the chat.

### THE FILES

```
mig/status.py    heartbeat(), latest_verdict(), blocking_of()   pure, no I/O
mig/chat.py      Pending, respond()                             pure, no I/O
mig/actions.py   ALLOWED_ACTIONS, perform()                     the only effects
mig/audit.py     record(), recent() -> logs/mig_actions.jsonl
tests/test_mig.py                                               162 assertions
frontend/src/components/MiGHead.jsx   inline SVG head, no assets
frontend/src/views/MiG.jsx            status strip + chat
```

`server.py` gains `_mig_snapshot()` (built from the scanner's `last_scan` and
results, the autopilot's `last_decisions`, and the broker's book), three read
routes (`/api/mig/status`, `/api/mig/heartbeat`, `/api/mig/actions`) and one
POST (`/api/mig/chat`). The entries switch was extracted into
`_apply_paper_trading()` so the dashboard buttons and MiG cannot diverge; the
handover-to-manual rule now exists once.

### THE HEAD

State comes from `scanner.last_scan`, never from the reply text:

```
engine down              RED    still    "MiG - OFF"
entries paused           AMBER  still    "MiG - paused, entries off, last scan Ns ago"
no scan / >=180s         RED    still    "MiG - OFF"
<180s                    GREEN  blinking "MiG - alive, last scan Ns ago"
```

Precedence is engine-down, then paused, then age, then alive. A dead engine is
never amber just because entries happened to be paused. The eyes are an SVG
circle pair with a CSS `scaleY` blink; no image, no icon font, no network. The
blink is suppressed under `prefers-reduced-motion`, where colour still carries
the state. The caption is the server's caption, so the face cannot disagree
with the API about the age of the last scan.

### THE CHAT

`respond(text, snapshot, pending)` is pure: no clock unless `now` is passed, no
I/O, and only the snapshot it is handed. It answers `status` (price, regime,
quality, the exact blocking rule and class, what that gate waits for, the open
book), `report` (closed/wins/losses/net/best/worst, balance, equity, scans) and
the greeting — "Hi MiG" is exactly "Hello Alfred, I'm here." It refuses
orders (naming the blocking gate and what it is waiting for), backtests, MT5,
live-account, risk, gates, thresholds, config and the ledger. Anything it does
not know is refused with "I don't know that one, and I won't guess."

### THE FRONT DOOR

`ALLOWED_ACTIONS = ("pause_entries", "resume_entries")`. Nothing else exists.
`perform()` checks the action **before** touching either callback, so an
unknown action cannot execute on its way to being rejected.
`tests/test_mig.py::test_perform_refuses_before_touching_a_callback` passes
counting callbacks and asks for `open_trade`, `close_all`, `force_entry`,
`None`, `""` and `17`; the counts must stay zero.

A pause or resume is offered with a token, valid for 120 seconds and single
use, held in memory so a restart voids it. The server executes only when
`respond()` returns an `execute`, then logs the action to
`logs/mig_actions.jsonl` with the entries state before and after. Pausing uses
the existing MANUAL handover: open positions stay open, keep stops and targets,
and become `origin="manual"` — and the offer says so before you confirm.

### WHAT THE TESTS CAUGHT

* `mig.audit.record()` had no way to be pointed at a directory, so the audit
  test wrote one fabricated row into the live `logs/mig_actions.jsonl`. That
  row was deleted, `record(..., log_dir=...)` was added, and the test now
  asserts the live file's mtime is unchanged. The test can fail in the
  direction that matters: it proves the write is redirected, not just that a
  row appeared.
* Reading `mig/chat.py` for file access by grep would fail: `data/` and
  `storage/` appear there as words in the refusal list. The test parses the
  AST instead and fails on any import of `os`/`pathlib`/`io`/`shutil` or any
  call to `open()`, `exec`, `eval`, `compile`.

`python tests/test_mig.py` → **162 passed, 0 failed**. No other suite was run.

### THE RESTART, AND WHAT THE LIVE API SAID (23:42 UTC)

The operator authorised closing the two positions for the restart. Entries were
paused first — the scanner runs every 3 seconds, so a close with entries on
would have re-entered immediately — then 1000006/1000007 were closed
individually with `reason="OPERATOR FLAT FOR RESTART"`, `closed_by=operator`.
Both exited at 3998.51: −24.75 and −23.48. Balance 10,708.24, open 0.

The process was stopped (PID 2000) and started once with
`ALGOCORTEX_EXPLORER=1`. Verified from the API, in this order:

```
GET /api/mig/heartbeat
  state=amber  blinking=False
  caption='MiG - paused, entries off, last scan 0s ago'
  status.can_reach_broker=False  mt5_enabled=False  allow_live_account=False

POST /api/mig/chat {"message":"Hi MiG"}
  say="Hello Alfred, I'm here."  intent=greeting  refused=False
  execute=None  token=None      (nothing changed)

POST /api/control/paper-trading {"enabled": true}
  ok=True enabled=True state=WAITING  open=0 -> 1 within one scan

GET /api/mig/heartbeat (after enabling)
  state=green  blinking=True  caption='MiG - alive, last scan 0s ago'
```

The dashboard was reloaded and the head was confirmed by screenshot: green and
blinking in the header, and the MiG tab shows the head with
`MIG - alive, last scan Ns ago`, Entries ON, state WAITING, broker `paper`,
MT5 OFF, live account `not allowed`. The bot then opened 1000008/1000009, both
`profile=EXPLORER`, `session=asia`, `origin=internal autopilot`, with the three
explorer-relaxed gates recorded in `would_have_blocked`.

### A DEFECT FOUND LIVE, AND FIXED

The first real `status` question in the chat printed:

```
Regime {'regime': 'RANGING', 'direction': None, 'efficiency': 0.175, ...}
```

`scanner._decisions` carries the whole regime record under `regime`, not the
name, so `mig.chat` formatted a dict into a sentence. That is the engine's
insides, not an answer. `mig/chat.py` now has `_regime(row)`: a dict is reduced
to its `regime` key, a plain string is used as-is, and an absent value reads
`unread`. `tests/test_mig.py` gained a case that fails on a leaked dict and on
a broken plain string; the suite is **165 passed, 0 failed**.

The fix was loaded by a second flat-book restart at **23:53**. 1000012/1000013
were the open book at the time; both were in profit (+10.64 / +8.82 at the
mark), entries were paused, and they were closed individually with
`reason="OPERATOR FLAT FOR MIG RELOAD"` at 10,683.98. After the restart the
same question, from the API and through the UI, answered:

```
XAUUSD at 3993.18. Regime RANGING, quality 2/5, verdict SIGNAL. XAUUSD is
blocked by GROUP_CAP (SAFETY): ... It is waiting for an open position in that
group to close. Entries are ON. Open trades (2): #1000014 ... #1000015 ...
```

No `{`, no `efficiency`, no engine internals. Entries were re-enabled once:
`ok=True enabled=True state=WAITING`; heartbeat moved amber → green/blinking,
caption `MiG - alive, last scan Ns ago`. The dashboard was reloaded and the
head and the chat answer were confirmed by screenshot. `GET /api/mig/actions`
still has 0 rows: no pause or resume has been confirmed through MiG yet.

The bot then opened 1000014/1000015 (`profile=EXPLORER`, `origin=internal
autopilot`), balance 10,683.98.

## 0d. 2026-10-24 — the engine is back, and the weekend is doing the blocking

The machine was off for nine days. The engine was down, the book was empty, and
nothing was lost: `data/paper_account.json` still held **0 open positions, 23
closed, balance 10685.46, next ticket 1000106**.

Started once with `ALGOCORTEX_EXPLORER=1`, then verified from the engine's own
API rather than from the source:

```
enabled=true          state=WAITING        last_error empty
explorer.active=true  GROUP_CAP kept, not relaxed
same_direction_max_open 4   max_open_positions 8   open_risk_cap 2.0%
risk_per_trade 0.5%   max_daily_loss 3.0%   can_reach_broker FALSE
open rows 0   archived 1 (1000002 ARCHIVED_ABANDONED)   exposure groups {}
figures: 4 trades, 0W/4L, win 0.0%, net -116.12, -0.6325R, PF 0.0
```

The archive split is live: the stranded external row is returned under
`archived`, the exposure list is empty rather than holding three XAUUSD, and the
tiles read zero open.

### THE HALT CLEARED BY ROLLOVER, NOT BY ANYONE

`risk/governor.py::_roll_day_if_needed()` runs in the constructor. A state file
whose `day` is not today is reset — realised P&L to zero, trade count to zero,
**streak to zero and halted to false** — with the old realised figure moved into
`cumulative_realised_pnl`. So on 2026-10-24 the file reads:

```
day 2026-10-24   halted false   consecutive_losses 0   starting_balance null
cumulative_realised_pnl 1153.28
```

That is the documented behaviour, not a manual clear. **No safety control was
overridden to make trading possible.** The consequence is also that the polluted
streak of 27 evaporated with the day, so the contaminated counter no longer
matters for gating. What survives is `cumulative_realised_pnl = 1153.28`, which
is `1291.33 + (-138.05)` and therefore still contains the drifted figure; treat
that number as **not trustworthy**, and note that no gate reads it.

### WHAT IS BLOCKING NOW: THE SESSION FILTER, CORRECTLY

Every pass is refused:

```
decision BLOCKED   blocking_rule SESSION_FILTER   gate_class SAFETY
reason "Multi-timeframe disagreement ... ; Blocked by Market open."
```

It is Saturday. Gold does not trade. `SESSION_FILTER` classifies SAFETY, is in
`KEPT_GATES`, and is **not** in `RELAXED_GATES`, so the explorer cannot talk its
way past it. Nothing will be collected until the market reopens; there is no
defect here and nothing to fix.

---

## 2026-10-15: THE GOVERNOR WAS HALTED — and that was the bot working

> **Historical.** This halt cleared on 2026-10-24 when the day rolled over, with
> no human override. Kept because the reasoning and the contamination warning
> still matter. Current state is section 0d at the top.

```
logs/governor.json
  halted            : true
  halt_reason       : "4 consecutive losses. Halting until you review the
                       setup. This is a stop-loss for the bot itself."
  consecutive_losses: 27        (see the warning below)
MAX_CONSECUTIVE_LOSSES = 4
```

Four genuine consecutive losses, on the fixed code path:

| ticket | R | reason | closed by |
|---|---:|---|---|
| 1000102 | -1.01 | STOP | bot |
| 1000103 | -1.01 | STOP | bot |
| 1000108 | -0.21 | HUMAN CLOSE | operator |
| 1000109 | -0.30 | HUMAN CLOSE | operator |

That is above the limit on its own, before any inflation. **The halt has not
been cleared here.** Clearing a risk halt to make trading possible is the exact
thing the halt exists to prevent, the brief says the daily loss limit stays, and
the decision belongs to the operator. Every entry attempt is recorded as
`BLOCKED_BY_RISK` with `was_taken=0` — 74 of them today.

**The counter reads 27, not 4, and that is my fault.** Between finding the
test-isolation hole and fixing it I ran four suites against the governed
singleton, and each `open_position` incremented the *live* risk ledger. The fix
is in `tests/_isolation.py`, which repoints the governor at a temp file; the live
`logs/governor.json` MD5 is now unchanged across a full suite run. `realised_pnl`
drifted the same way. The halt itself is genuine and would stand regardless, but
the numbers around it are contaminated and should be treated as unknown until
someone decides what to do with them.

## A RISK REFUSAL USED TO CRASH THE ENGINE

`core/signals.open_position` stamped `position.attribution` and *then* tested
whether the object was `None`. The test was correct and unreachable.

`position` is `None` whenever the governor refuses — documented, normal, and not
an error. So the path a risk control deliberately takes was the one that raised:

```
AttributeError: 'NoneType' object has no attribute 'attribution'
```

The first time the governor halted, **every scan pass died** and the autopilot
went to `state: ERROR` and stayed there. Because the halt is permanent until a
human acts, it was not a transient that would clear itself: a safety control
working correctly had taken the bot down with it. The guard now precedes the
dereference, and the test proves the ordering by parsing the AST and comparing
line numbers — a comment or a reordering cannot satisfy it.

Verified live: `state WAITING`, `scanner.running true`, `scan_count` climbing,
`last_error` empty, XAUUSD ranked 1 and then refused.

## A CLOSE NOW SAYS WHO MADE IT

`signals.close_position` hardcoded `reason="MANUAL"` for every close that was
not a stop or a target, and both callers above it — `core/manual.py` and
`execution/paper_backend.py` — accepted a `reason` and **discarded it**. So the
word was constant, and a constant carries no information.

That is how two positions closed on 2026-10-15 came to read `MANUAL` with
nothing able to distinguish a person clicking Close from a routine doing it
unattended. Now `close_position` **requires** a reason and raises without one — a
default would look deliberate — and `closed_by` records WHO separately from
`close_reason`, which records WHAT: `bot`, `operator`, `order_path`. A breached
stop still fills as `STOP` by the `bot` whatever the caller asked, so a
protective fill is never recorded as a human's exit. `close_all` now selects by
uid, which was the last path still resolving a close by number.

## A TEST-ISOLATION HOLE THAT BROKE FOUR SUITES

`reset_broker()` hands back the `governed=True` **singleton**, and a governed
broker reads the real risk ledger in `logs/governor.json`. So every test that
opened a position through it inherited whatever the live bot recorded that day.
When the governor halted, `open_position` began returning `None` — a refusal,
not an error — and `test_group_cap_gate`, `test_persistence_roundtrip`,
`test_ticket_close_safety` and `test_explorer_wall` all failed with
`NoneType has no attribute 'ticket'`, for reasons unrelated to what they test.
All four had passed minutes earlier. `PaperBroker`'s own comment predicts
precisely this. `tests/_isolation.py` now repoints the governor at a temp file;
redirecting `config.LOG_DIR` cannot work, because the singleton captures its
path at import time.

## OPEN_RISK_CAP IS NOW DECLARED

It was absent from `gate_policy`'s table, so it fell through to
`DEFAULT_CLASS = SAFETY` — right by accident, and invisible. It is now declared
SAFETY, `unclassified()` returns `[]`, and the pre-existing cross-check in
`test_rule_name_agreement` that had been failing on it is green.

## EXTERNAL 1000002 IS ARCHIVED, NOT OPEN

`SELL 0.14 @ 4165.591, SL 4168.970, TP 4160.522` — an entry with no exit, in a
session stopped on 2026-10-12. It was merged into `open`, so the screen showed
three positions while the header said two, and the group-exposure list counted a
third XAUUSD against a cap of two. It is now `ARCHIVED_ABANDONED`, returned
under `archived`, shown in its own panel, and counted nowhere. **Not deleted.**

## THE API vs DATABASE MISMATCH — report only, not fixed

`test_dashboard` fails: "reported history matches the stored row count,
api=40 db=57". It is a **test defect, not a data inconsistency**.

`/api/signals` returns `history: db.recent_signals(limit=40)`, which is
`SELECT * FROM signals ORDER BY timestamp DESC LIMIT ?`. The cap is deliberate.
The test compares that capped response against an unbounded `COUNT(*)`, so it
can only hold while the table holds 40 rows or fewer. The table crossed 40 on
**2026-10-13** (35 -> 43), so this has been failing for two days and has nothing
to do with the engine running current code.

Left alone as instructed. The fix is to assert against the same limit, or to
compare the newest N rather than the whole table.

## ALSO PRE-EXISTING, NOT TOUCHED

`test_daily_loss_governor` fails one check: `trading_universe()` returns
`['XAUUSD']` because `config.INITIAL_TRADING_UNIVERSE` is a one-tuple, while the
test expects three. That constant was set in `3b315eb`, a post-merge snapshot,
long before this work.

---

## 0c. 2026-10-15 — uid/collision work, GROUP_CAP, and the figures

### DONE

**The 2 failing tests in `tests/test_ticket_close_safety.py` are fixed — the code
was right, the fixture was wrong.** 20 passed, 0 failed.

The open book is keyed by `position_uid`. The `Fresh.open_one` helper still wrote
`bk.positions[ticket] = position`, which is how the collision was forced back when
the book was keyed *by* ticket. Against a uid-keyed dict that line injects a stray
`int` key, and because the second position overwrote the first, it stored one
position **twice** — so `open_positions()` counted the duplicate as a third
position. Forcing the collision only requires duplicating the ticket number. No
assertion was weakened; the diff removes one fixture line.

Diagnosis method: both scenarios were run side by side, and both positions used
the **same** `PaperBroker` singleton and the **same** temp persistence path
(`<temp>/acct/paper_account.json`), so neither broker identity nor persistence was
the difference. The only difference was the fixture's dict write.

**Backup folders.** `backup_preB_20261015_015225/` is untracked (`git rm --cached`,
files kept on disk) and `backup_*/` is in `.gitignore`. **7 backup files in 4 other
`backup_*` directories are still tracked** — `.gitignore` does not untrack anything
already in the index. Left alone deliberately; say the word and they come out too.

### WHERE THE OLD OPEN 1000002 WENT (report only, nothing edited)

**It was never closed. It was deliberately stranded, and the audit trail survives.**

- **16:05:34 UTC** — opened by the **external** book (`tools/paper_session.py`, a
  second process), logged in `logs/paper_session_events.jsonl` pass 126.
- **16:21:44 UTC** — `tools/abandon_external_session.py` wrote a
  `SESSION_ABANDONED_OPEN` line to `storage/restart_adjustments.jsonl`
  (`book: external`, `closed: false`, `mark_profit: -0.39`) and then force-killed
  the external session, watcher and shim. Its own docstring: *"Stopping the process
  strands it — there is no exit, so no outcome row will ever be written for it."*

Verified absent from every close path: not in the 21 closed records, not in
`orders_2026-10-12.jsonl` (no close event after 16:05:34), no `outcomes` row with
entry 4165.591 or SL 4168.97, no `trades` row for it, and all four journal passes
naming it show `closed_this_pass=0`.

**The number 1000002 named at least three different trades** — the collision itself:
SELL 0.15 @ 4178.916 closed TARGET **+62.71**; BUY 0.13 @ 4173.575 closed
**+7.07**; and the stranded SELL 0.14. Plus 10 unrelated `trades`/`outcomes` rows
(USDCHF/GBPUSD/BTCUSD) sharing 1000002.

The −0.39 is a **mark, not a realised close**, so it is correctly out of P&L. And
because 1000002 is ambiguous, this trade **cannot be recovered by ticket number** —
it exists only as an audit record, surfaced by `tools/session_report.py::adjustments()`.

### RESOLVED — both blockers are fixed, and entries are re-armed

**Blocker 1 — `LEARNING_ADJUSTMENT` was misfiled by omission. FIXED (commit `845b46f`).**

It was added to `RELAXED_GATES` in `deac85c` but never added to `GATE_CLASSES`, so
`classify()` fell through to `DEFAULT_CLASS = SAFETY` and a **third**
safety-classified gate entered the relaxed set. This handoff's own guard exists to
catch exactly that, and it was firing.

Resolution: `"LEARNING_ADJUSTMENT": STRATEGY` added to `GATE_CLASSES`. It scales a
score by what patterns have historically done and touches no stop, no sizing, no
price, no account. It is STRATEGY on its merits. `GATE_CLASSES` is now complete —
`unclassified()` returns `[]`.

The `exactly six relaxed gates` assertion was **stale, not wrong**: the 7th gate is
relaxed on purpose (`deac85c`), so the count moved 6 → 7 and stays an exact equality.
A **set-equality** assertion was added beside it, which is *stricter* than the count:
swapping a named gate for an unnamed one at constant count now fails. Proven by
mutation — add a third safety gate → count fails; swap a gate → set-equality fails;
drop a named gate → count fails. The guard was not loosened.

**Blocker 2 — ticket collisions in the live ledger. NOW GATED (commit `78ca8e6`).**

`paper/state_audit.py` splits collisions by age, because `position_uid` stops new
collisions and repairs no history:

| | blocks? |
|---|---|
| two OPEN positions on one number | **BLOCKS** |
| two post-fix records (they carry a uid) on one number | **BLOCKS** |
| an OPEN position on a post-fix number | **BLOCKS** |
| collisions confined to pre-fix records | reported only |
| a post-fix record on a number a pre-fix record used | reported only |

A collision is the exact condition under which `close_position(ticket)` resolves to
the wrong position, so a live one stops new entries. A pre-fix one is history, it
can never be closed again, and no action can clear it — a permanent block is a block
people learn to ignore, so it is counted, named in the summary, and excluded from
every figure instead.

`LEGACY_TICKET_COLLISION` is deliberately absent from `BLOCKING_FINDINGS`.

**This also fixed a defect that made every check above necessary rather than merely
nice:** the audit read the open book under `open_positions`, but
`data/paper_account.json` and `data/paper_sessions/active.json` both spell it `open`.
So on every real file it saw an **empty book**. The old fixtures wrote the same
wrong key the reader wanted, so no test ever pointed it at a file the project
actually produces — and an auditor that cannot see the open book cannot check it
for anything.

`tests/test_ticket_collision_gate.py` — 29 assertions, each case asserting the
**opposite** of the one before it, so always-block and never-block both fail.
Proven by mutation: disabling the detector flips the blocking cases to
`may_trade=True`; making it always block flips the legacy case to `False`. It also
reproduces the live ledger's own 21 records and asserts they do **not** block.

**Ticket 1000102 / 1000103, the two with a post-fix record:**

| ticket | dir | lots | entry | exit | profit | R | reason | uid |
|---|---|---|---|---|---|---|---|---|
| 1000102 | SELL | 0.07 | 4188.426 | 4186.494 | +13.52 | 0.22 | CLOSE ALL | — |
| 1000102 | SELL | 0.03 | 4185.365 | 4184.981 | +1.15 | 0.11 | MANUAL | — |
| 1000102 | BUY | 0.07 | 4145.093 | 4139.053 | −42.73 | −1.01 | STOP | `f91d0730` |
| 1000103 | SELL | 0.07 | 4188.303 | 4186.494 | +12.66 | 0.20 | CLOSE ALL | — |
| 1000103 | BUY | 0.07 | 4145.006 | 4139.053 | −42.13 | −1.01 | STOP | `8cfef65d` |

**CORRECTION to the earlier report in this file.** It previously said two colliding
tickets. That was an **undercount**: it compared distinct `position_uid` values, and
the 19 pre-fix records have no uid at all, so most collisions were invisible to it.
The true figure is **seven tickets carrying two or three different trades each** —
1000098, 1000099, 1000100, 1000101, 1000102, 1000106, 1000107 — spanning 16 of the
19 pre-fix records. All 19 are LEGACY.

**3. 19 of 21 closed records carry no `position_uid`.** The backfill runs on restore
of **open** positions; already-closed records are untouched. Only the two newest
(`f91d0730`, `8cfef65d`) have one.

### THE SUSPECT RECORDS — 1000100 / 1000101 (+247 / +246) EXPLAINED

Both exited at the **same** price **4106.607**, ~35 points below their entries,
while every sibling trade exited ~2 points away. Gold was ~4145. A close resolved
to the wrong position wrote a price no sibling saw.

| ticket | dir | lots | entry | exit | profit | R | exit_cost |
|---|---|---|---|---|---|---|---|
| 1000100 | SELL | 0.07 | 4141.932 | **4106.607** | +247.27 | **5.97** | 0.0 |
| 1000101 | SELL | 0.07 | 4141.820 | **4106.607** | +246.49 | **5.84** | 0.0 |

R of 5.97 on a trade whose target was 1.5R. These are corruption, not results.
**They are LEGACY — excluded from every figure, never to be reported as wins.**
The two newest closes, on the fixed path, are coherent: −1.01R stop-outs with
`exit_cost 0.46` filled.

**All 19 records with no `position_uid` are LEGACY for the same reason.**

### THE LEGACY MARKER — `tools/legacy_records.py` (commit `62ce08b`)

A **sidecar**, never an edit. The account file is opened read-only and its MD5 is
asserted unchanged before and after (verified). A copy rather than a field, because
the writer cannot tell an already-corrupt record from a good one and would stamp
whatever it found — and because a marker that cannot be re-derived is a marker you
have to trust.

A record is pre-fix **iff it carries no `position_uid`**: the ticket fix gave every
record it created one, so the absence of the key dates it. Legacy is the *default*
for those, not a judgement about any single one. Each row carries a verbatim copy of
the record, its reasons, and `counts_as_result: false`, so a consumer cannot read
the profit without also reading that it means nothing.

```
data/legacy_records.json
  closed records            21
  post-fix (has uid)         2
  LEGACY (no uid)           19
    reused ticket           16 records across 7 tickets
    outlier exit             2 records, tickets 1000100 and 1000101
```

`--check` verifies the sidecar still matches the account and exits non-zero if it
does not, without writing. `data/` is gitignored, so the marker is live derived
state rather than a committed artefact that goes stale.

**THE MARKER IS NOT WIRED TO ANYTHING YET.** It is a file. The dashboard still lists
the 19 legacy records as ordinary closed trades with full profit figures, and
`/api/positions` reports `total_profit: 716.72`, which contains the 247.27 + 246.49
= **493.76 of fabricated profit**. Until the marker is consumed, the headline
balance movement is not a result.

### A FIELD-NAME TRAP — three of them, all verified

The exit price is stored under a different name at each layer. Getting this wrong
produces a false "close_price is missing" alarm:

| where | field | set at |
|---|---|---|
| `PaperPosition` object | `close_price` | `broker.py:1136` |
| persisted closed record | **`current`** | `to_dict()`, `broker.py:461` |
| `closed` list in memory | `close_price` is **absent** from `to_dict()` | — |

`current is None` on **0 of 21** records, so the exit price *is* persisted. What is
`None` is `exit_price`, which only appears in the server-down restore path.

## THE OPEN BOOK ON DISK IS MISSING ITS IDENTITY — live defect, not yet fixed

`paper/persistence.py::position_to_dict()` is a **second, older serialiser** used
for the `open` list in the snapshot. `PaperPosition.to_dict()` was extended with the
uid and the explorer attribution; this one was not. Verified on the two live
positions that opened after the fix:

```
ticket 1000108: position_uid=''  profile=''  session=''  would_have_blocked ABSENT
ticket 1000109: position_uid=''  profile=''  session=''  would_have_blocked ABSENT
```

…while `/api/positions` returns all of them correctly, because the dashboard reads
the in-memory broker. So the live view is right and the **file on disk is not**.

Why it matters, in order of severity:

1. **An open position cannot be closed by `position_uid` across a restart.**
   `load()` mints a fresh uid *and reissues a fresh ticket* (`_ensure_uid`,
   `_reissue_ticket`), keeping the old number in `ticket_alias`. The identity the
   whole collision fix rests on does not survive a restart — which is the exact
   failure the fix was made to end, arriving by a different door.
2. **Explorer attribution is destroyed for any open position on restart.**
   `session` and `would_have_blocked` are the entire reason the explorer exists,
   and they are not persisted. The handoff's own requirement 4 — attribution proven
   on a real explorer trade — is satisfied live and lost on the next restart.
3. `profile` and `version` are lost the same way, so a trade could be reclassified
   in the metrics wall.

The fix is to emit those keys in `position_to_dict()`, or better, to stop
duplicating the schema and serialise the open book through `to_dict()`. Not done
here: it changes the persisted shape of live state while two positions are open.

### ONE REAL DEFECT FOUND, NOT FIXED

`paper/persistence.py:420` does `record.get("close_price")` on the dict returned by
`broker._close()`. That dict is built from `to_dict()`, which **never emits a
`close_price` key** — so that outcome always records `exit_price: None`. Narrow
(server-down restore only, not the live ledger) but wrong, and the key it wants is
`current`. Not touched, as instructed.

## THE RE-ARM — 2026-10-15, after every check passed

Engine restarted **exactly once**, then entries enabled.

```
==================== targeted suites, all green ====================
tests/test_ticket_close_safety.py        20 passed,  0 failed
tests/test_parity.py                     59 passed,  0 failed
tests/test_explorer_wall.py              62 passed,  0 failed
tests/test_state_audit.py                38 passed,  0 failed
tests/test_ticket_collision_gate.py      29 passed,  0 failed
                                                    208 assertions, 0 failed
```

**One trap before the restart:** the engine must be started with
`ALGOCORTEX_EXPLORER=1`, because `data/explorer_state.json` records the intent as
active and `startup_reconcile()` halts on disagreement between the disk record and
the env flag. Started without it the engine halts rather than trading.

`data/explorer_state.json` also still listed **six** relaxed gates from before
`deac85c` added the seventh. Nothing reads that field — `relaxed()` consults the
code — so it could not halt, but it would have misled a reader. Refreshed with the
project's own CLI (`explorer.py off` then `on`), which rewrites the list from
`RELAXED_GATES`.

### Verified from the engine API after the restart

```
GET /api/control/paper-trading/status
enabled / state         : True / WAITING   INTERNAL AUTOPILOT: ON
experiment_halt         : null
explorer.active         : True    halt: null
relaxed_gates           : 7  (the 6 + LEARNING_ADJUSTMENT)
caps same_direction_max_open   4        (want 4)
caps max_open_positions        8        (want 8)
caps open_risk_cap_percent     2.0      (want 2.0)
risk_per_trade_percent         0.5      (want 0.5)
max_daily_loss_percent         3.0      (want 3.0)
min_reward_risk                1.5
mt5_enabled                    False    (want False)
allow_live_account             False    (want False)
can_reach_broker               False    (want False)
balance / equity               10716.72 / 10734.14
state_audit may_trade          True
  blocking collisions          none
  legacy collisions            1000098 1000099 1000100 1000101 1000102 1000106 1000107
  post-fix collisions          none
```

**Ticket allocation proven, not assumed.** The persisted `next_ticket` reads
`1000101`, *lower* than the highest ticket in the ledger, because
`persistence.load()` stores a high-water mark (`stored_next - 1`). The number that
matters comes from `_next_ticket()`, which recomputes against the live ledger on
every issue. Verified against a temp copy through the real load path:

```
closed records restored : 21
highest ticket in ledger: 1000107
next ticket it would issue: 1000108   then 1000109, 1000110, 1000111
```

An earlier probe of mine wrongly reported `1000102`; it had reset the broker before
copying the account, so it was reading an empty ledger. The corrected probe uses the
real `persistence.load()`.

### THE FIRST TRADES AFTER RE-ARM

Two positions opened 3 seconds apart, both fully attributed. Reported from
`/api/positions`, which is what the dashboard reads.

**Trade 1 — ticket 1000108**

| | |
|---|---|
| `position_uid` | `d91977f245f54e6aa2eb5278b336d889` |
| instrument | XAUUSD (Gold, metals) |
| direction / lots | BUY / 0.07 |
| entry | 4148.313 |
| stop | 4140.192 (risk 8.121) |
| target | 4160.495 (reward 12.182) |
| R:R | 1.5001 |
| `profile` | EXPLORER |
| `session` | asia |
| `open_at_entry` | 0 |
| `would_have_blocked` | 5 gates |

**Trade 2 — ticket 1000109**

| | |
|---|---|
| `position_uid` | `32ac5653659743a28ec5280c27f6c536` |
| direction / lots | BUY / 0.07 |
| entry | 4149.472 |
| stop | 4140.192 (risk 9.280) |
| target | 4163.392 (reward 13.920) |
| R:R | 1.5000 |
| `profile` | EXPLORER |
| `session` | asia |
| `open_at_entry` | 1 |
| `would_have_blocked` | 4 gates |

`would_have_blocked` on trade 1, the control group of the experiment:

```
ENTRY_LOCATION     [STRATEGY]  entry 0.30 ATR from resistance, inside the 0.35 tolerance
INTO_TREND         [STRATEGY]  BUY into a confirmed downtrend
REGIME_GATE        [STRATEGY]  TRENDING_DOWN, price below D1 and H4 EMA, 80% efficiency
QUALITY_CHECKLIST  [STRATEGY]  4 of 9, confidence 49 against a bar of 55
SESSION_TIME       [SAFETY]    outside London and New York hours
```

This is the attribution working end to end for the first time on live data, which
is what the explorer exists to collect. Note the one SAFETY-classified gate in the
list: it is relaxed by name, and `gate_policy` still calls it safety, so any report
grouped by gate class counts it correctly.

### A KEPT CONTROL FIRED — and it should be recorded as a success

The third pass was refused with:

```
"Exposure protection: group 'metals' already has 2 open position(s); maximum is 2."
```

A group cap that is **not** in the relaxed set, doing its job, refusing a third
concurrent gold position. It is a KEPT gate. This is the first evidence in the
session that a non-relaxed safety control actually stops a trade.

### THE DASHBOARD: THREE POSITIONS, TWO BOOKS, TWO BALANCES

The Positions tab shows all three rows, correctly labelled:

```
Gold BUY  0.07 @ 4,148.31 · ticket 1000108 · SL 4,140.19 · TP 4,160.50 · +14.75
Gold BUY  0.07 @ 4,149.47 · ticket 1000109 · SL 4,140.19 · TP 4,163.39 · +6.64
Gold SELL 0.14 @ 4,165.59 · ticket 1000002 · external paper session · -0.39
```

The third row is the **stranded external position from 2026-10-12** — the one that
"disappeared" in the earlier investigation. It is correctly marked
`source: external`, `stranded: true`, `session_running: false`, `closable: false`,
and carries an **empty `position_uid`**. The header shows `SAFE - MT5 DISABLED`.

**But the summary tiles contradict both the top bar and the rows beneath them:**

| where | balance | open | floating |
|---|---|---|---|
| top bar / `paper-trading/status` | **10,716.72** | **2** | 17.42 → −67.39 |
| Positions panel tiles | **10,000.00** (`balance_origin: external paper session`) | **3** | **0.00** |

So the Positions panel's BALANCE, OPEN, FLOATING and REALISED tiles are reading the
**external session's** account, not the internal one the bot trades on. Two balances
on one screen, and FLOATING reads 0.00 directly above rows showing +14.75 and +6.64.
`exposure.groups.metals` also lists three XAUUSD against `max_per_group: 2`, so the
external row consumes group exposure budget while the header excludes it from the
open count. This is the two-books problem the external session was killed to end,
still visible in the UI. **Not fixed here** — it is a display-source bug in the
dashboard and out of scope for this pass.

### NOT DONE

- **The close of the first trade was still being watched when this was written.**
  Both positions were drifting toward their stop at 4140.192 with floating −67.39
  against a 3% daily cap of ~321. No CLOSE ALL was issued and no manual trade was
  placed; the exits are the bot's own stop or target.
- **The open-book persistence defect above is unfixed** — the two serialisers.
- **The LEGACY marker is not consumed by anything.** The dashboard still shows the
  19 legacy records, and `total_profit` still contains ~493.76 of fabricated profit.
- **`data/paper_account.json` and `db/algo_cortex.db` were copied to
  `backup_prework_20261015_020216/` before any work**, plus a copy of the account
  immediately before the restart. MD5 `0C07C3A582BED6D358B08AC42E1BCE58` was
  unchanged across every test run. It moved only when the engine restarted and
  rewrote its own snapshot, which is expected — compare balance and counts, not the
  hash.
- **7 tracked backup files in 4 other `backup_*` directories were left alone**, as
  instructed. `backup_*/` in `.gitignore` does not untrack anything already indexed.

## THE FOUR THINGS DONE SINCE THAT LIST WAS WRITTEN

All four items above are now done. Details and commits:

1. **The LEGACY marker is wired in** — `paper/legacy.py`, and it is the only
   classifier. The tool, the server and the tests all call it, so they cannot
   each hold a different opinion of the same ledger.
2. **`position_to_dict()` is fixed** — it now writes `position_uid`, `profile`,
   `version`, `session`, `open_at_entry`, `would_have_blocked` and
   `ticket_alias`, and `_rebuild` reads them back. `load()` needed no change:
   `_ensure_uid` and `_reissue_ticket` were already no-ops for a post-fix
   position, which is what made this a save-side defect only.
3. **The tiles read the live book** — the server no longer overwrites the
   account block with the dead external session's figures.
4. **External 1000002 is still displayed, still not counted.** It remains a
   decision, not a fix: it cannot be closed from the screen, carries an empty
   uid, and its number has named three different trades.

## THE GROUP CAP — now a named SAFETY gate (decision taken)

`MAX_POSITIONS_PER_GROUP` was a bare `= 2` in scanner.py. It refused a real
trade and left only a sentence in a `skipped` field: no gate name, no gate
class, no `gate_policy` entry, no appearance in any report grouped by gate. A
report cannot show a refusal it cannot name.

**Kept at 2, now named `GROUP_CAP`:**
- value moved to `config.MAX_POSITIONS_PER_GROUP`; scanner keeps the old
  attribute as an alias, config is the single source of truth
- written to `blocking_rule` with `gate_class: SAFETY`, not only to `skipped`
- classified `SAFETY` in `gate_policy`, and in `explorer.KEPT_GATES` — so it is
  explicitly KEPT rather than being the omission the explorer warns about
- named only when the signal would otherwise have been tradeable; a signal
  already refused for another reason keeps that reason

**Gold is capped at 2 per instrument group, whatever the same-direction cap
says.** XAUUSD and XAGUSD are both `metals`, so `GROUP_CAP` refuses the third
position *before* the explorer's raise from 2 to 4 can be reached. The
explorer's advertised same-direction cap of 4 can therefore only ever be
exercised across *different* groups, never on one instrument. That is now
stated in config.py, in the explorer comments, in the refusal text itself, and
asserted by a test.

## THE TWO TRADES THAT OPENED, AND HOW THEY CLOSED

Opened 3s apart, both fully attributed (`session: asia`, 5 and 4
`would_have_blocked` gates, `open_at_entry` 0 and 1, R:R 1.50). A third
concurrent gold position was refused by `GROUP_CAP`.

They did **not** close on their own stops or targets. Price never reached
4140.192 (closest 4142.40) or the targets, and the operator closed both by
hand, so `close_reason` is `MANUAL` and they are **not attributable to the
strategy** — the wall holds them out, which is correct. Pausing had already
handed the book over, so `origin` is `manual`.

Every attribution field survived the close: `close_price` filled (it travels as
`current`), `exit_cost` present, and `position_uid`, `profile`, `session`,
`would_have_blocked` all intact. Both are post-fix records and both are
counted in the believable four.

**A gap worth naming:** `core/signals.py:760` hardcodes `reason="MANUAL"` for
every close through the normal path, and there is no order journal for paper
closes at all. So a human click and an automated routine are indistinguishable
in the record. Not fixed.

## WHAT A READER SHOULD DO NEXT

1. **Restart once the book is flat.** The trade-log fix (0f) is committed but not
   loaded; the engine still runs the old audit. Do not restart while 1000004 or
   1000005 is open. When flat, start with `ALGOCORTEX_EXPLORER=1` and confirm
   `STATE_CONSISTENCY` no longer blocks. Then report the first post-fix trade
   with its entry, stop, target, lots, ticket, `position_uid`, session and
   `would_have_blocked`, against the Positions tab and the header.
2. **Fix `origin` for orders placed from the Trade screen.** They are recorded as
   `origin: "bot"` when a person sent them. `Trade.jsx:390` makes them
   identifiable, so the fix is small, but it is a code change and should be
   decided deliberately.
3. **Decide what to do with external ticket 1000002.** Archived and counted
   nowhere, but still on screen with an empty uid, on a number that named three
   different trades. It survived the reset, because it lives in the external
   event log rather than the paper account.
4. **Fix the two pre-existing test defects named above** — the history-count
   assertion in `test_dashboard`, and `INITIAL_TRADING_UNIVERSE` against the
   three-instrument expectation in `test_daily_loss_governor`. Neither is a
   product fault; both are red for reasons that predate this session.
3. **Declare `OPEN_RISK_CAP` in `gate_policy`.** `test_rule_name_agreement`
   reports it unclassified, so it falls through to the fail-closed SAFETY
   default. Same defect class as `LEARNING_ADJUSTMENT` was, left for a decision
   because whether it should be declared SAFETY is a call about what it protects.
4. **Investigate the API/DB history mismatch.** `test_dashboard` reports
   "reported history matches the stored row count, api=40 db=57". Pre-existing;
   the engine was still running pre-change code when it was observed.
5. **Close the audit gap for paper closes** — no order journal is written, and
   `signals.close_position` hardcodes `reason="MANUAL"`.
6. Then collect explorer trades. All four believable trades so far are losses;
   the sample is 4 of 50.

### TO PAUSE AGAIN

`POST /api/control/paper-trading {"enabled": false}`. `may_open()` is the last gate
before an entry and its first check is `if not self.enabled: return False`, so
nothing can be opened while paused, independent of every other gate. The engine
keeps running so the heartbeat and dashboard stay readable.

**To restart, the env flag is not optional:**

```
ALGOCORTEX_EXPLORER=1 python -u run.py
```

`data/explorer_state.json` records the intent as active, and
`explorer.startup_reconcile()` halts on disagreement between that record and the
flag. Without it the engine halts instead of trading — by design, and the same
shape as the experiment's two-switch rule.

---

# 2026-10-14 HANDOFF (superseded by section 0c, kept as history)

Written 2026-10-14 ~02:00 UTC, before the 08:00–12:00 UTC observation window.

---

## 0b. EXPLORER PROFILE — ACTIVE (2026-10-14 08:52 UTC)

The CONFIDENCE_BAR experiment is **off**. `python experiment.py off` restored
0.35 / 4 / 55.0 and verified them, then cleared `data/experiment_originals.json`.
Only one profile may run at a time, and `explorer.startup_reconcile()` halts if
both records claim to be active.

**Verified from the engine API:**

```
explorer.active                = True        halt = none
same_direction_max_open        = 4    (shipped 2 — config.py untouched)
max_open_positions             = 8    (shipped 6 — config.py untouched)
open_risk_cap_percent          = 2.0
risk_per_trade=0.5  daily_loss=3.0  min_reward_risk=1.5   UNCHANGED
mt5_enabled=False  allow_live_account=False             UNCHANGED
can_reach_broker=False
Version 1 sample = 9/50 counted, 2 held out — UNCHANGED
```

**Relaxed (still computed and recorded on every pass):**
`SESSION_TIME`, `QUALITY_CHECKLIST`, `REGIME_GATE`, `INTO_TREND`,
`ENTRY_LOCATION`, `CONFIDENCE_BAR`

**Kept:** market-open and time-to-close, quote freshness, provenance, spread
trust, stop loss, take profit, sizing, daily loss, drawdown, integrity,
broker routing.

### Two of the six are SAFETY-classified — deliberately

`core/gate_policy.py` calls **`SESSION_TIME` SAFETY**, and calls
**`CONFIDENCE_BAR` SAFETY** by the fail-closed default for unknown names. Both
are relaxed anyway, because the instructions for this profile were explicit.

The override is made **by name** in `explorer.SAFETY_OVERRIDES` rather than by
reclassifying either gate. `gate_policy.py` is left alone, so any report over
gate classes still counts `SESSION_TIME` as safety. A test fails if a *third*
safety gate ever enters the relaxed set.

### OPEN_RISK_CAP

New, explorer only. Combined stop-loss risk across all open positions plus the
proposed trade, against 2.0% of balance. Refused outright rather than shrunk —
silently reducing a stop to fit a cap would create a position sizing never
approved. A position with **no stop** is counted at the full per-trade size, so
removing a stop can never make the cap easier to pass.

### Attribution and the wall

Every explorer position carries `session` (asia/london/newyork/overlap),
`open_at_entry` (how many were already open), and `would_have_blocked` (list of
gate names with reasons) — stamped **at open**.

`EXPLORER` trades are excluded from the Version 1 counter, win rate, PF and
expectancy, exactly like `EXPERIMENT`. They are reported in their own section,
grouped by would-have-blocked gate, by session, and by open count, with
**"blocked by nothing" as the control**. The gate groups **overlap** — a trade
blocked by several gates counts under each — so they do not sum to the total;
that is stated in the payload.

`tests/test_explorer_wall.py`: **59 passed, 0 failed**, run with
`config.DATA_DIR` and `ALGOCORTEX_AUDIT_DIR` redirected to a temp dir and the
journal and account MD5s verified unchanged before and after.

### SESSION_TIME removal from the explorer — verified (2026-10-14 09:05 UTC)

| # | Requirement | State |
|---|---|---|
| 1 | `SESSION_TIME` must not block in explorer | **done** — in `RELAXED_GATES`; `relaxed()` returns `True` with the explorer on, `False` with it off |
| 2 | market-open, time-to-close, quote, provenance, spread kept | **done** — none of `SESSION_FILTER`, `QUOTE_MISMATCH`, `NO_QUOTE`, `PROVENANCE`, `PLAN_OR_SIZING`, `STATE_CONSISTENCY`, `MARKET_CLOSED`, `STOP_LOSS`, `DAILY_LOSS` appear in `RELAXED_GATES` |
| 3 | standard profile unchanged | **done** — with the explorer off, `relaxed("SESSION_TIME")` is `False`; the gate still refuses |
| 4 | gate computed every pass; session + would-have-blocked recorded | **done in code, proven by test; not yet exercised by a live explorer trade** |
| 5 | confirm from the API, update handoff, commit | **done** |

### Two defects found and fixed while doing it

**`verdict["session"]` was only set when the session gate FAILED.** An
explorer trade taken *inside* London hours passed the gate, so nothing was
recorded and the position reported `session=None` — the exact information the
explorer exists to collect. It is now set on **every** pass, alongside
`session_active` and `session_gate_passed`.

**`core/signals.py` never passed the attribution to the broker.** The broker
accepted `session`, `open_at_entry` and `would_have_blocked`, but the live call
site did not send them, so an explorer trade would have opened with
`session=None` and an empty list — the gate ran, said what it would have done,
and the record was dropped between the verdict and the position. This is the
**fourth** instance of the same shape in this codebase (after `gate_class`, the
missing `close`, and the experiment fields): `core/signals.py` copies verdict
fields one at a time, so a new verdict field does not appear by being
calculated.

`scanner.py` was **not** touched. The dashboard decision row therefore still
does not show `session`; the attribution is verified on the position and the
closed record instead.

### Positions 1000100 and 1000101 are not a tagging failure

They were opened at **08:43:11 and 08:46:23 UTC**, before the explorer became
active at 08:52 and under an engine that predates the tagging code. Their
`profile`, `session` and `would_have_blocked` are `None` because those fields did
not exist yet — correct, not broken. The tagging applies to trades opened after
08:52, and none has been opened since.

---

`explorer.report.trades = 0` — no explorer trade has opened or closed since the
profile became active at 08:52 UTC. Requirement 4 (session and
would-have-blocked recorded on a real explorer trade) is proven by
`tests/test_explorer_wall.py` (59 passed, 0 failed) but **not yet exercised on
live data**. The first explorer entry is the thing to watch.

Two `EXPERIMENT` trades (tickets 1000098, 1000099) closed at 09:36-ish with
reason **`CLOSE ALL`**, profit +11.73 and +13.75, taking the balance from
10,172.79 to **10,198.27**. I did not place or close them. One `MANUAL` position
(ticket 1000102, 0.03 lots, +1.15) also appeared. All three are correctly held
out of the Version 1 sample.

### A defect found and NOT fixed

`data/paper_account.json` was observed with `open` empty while the broker held
open positions. Worth investigating: if the open book is not persisted, a crash
loses live paper positions along with their stops.

---

Paper trading **disarmed**. `INTERNAL AUTOPILOT: OFF`, state `OFF`, 0 open,
balance 10,172.79. The engine process is still running so the heartbeat and
dashboard stay readable; only the ability to open a position was removed.

`may_open()` is the last gate before an entry and its first check is
`if not self.enabled: return False, "Paper trading is off."` Nothing can be
opened while disarmed, independent of every other gate.

### To wake it tomorrow

1. Confirm the window. `SESSION_FILTER` is a SAFETY gate; London is 08:00–17:00
   UTC. Nothing before 08:00 UTC counts, and nothing should be forced.
2. Start the engine **with** `ALGOCORTEX_EXPERIMENT=1`. The disk record says the
   experiment should be active, so a start *without* the flag halts by design.
3. `POST /api/control/paper-trading {"enabled": true}`
4. Verify before trusting anything:
   - `experiment_halt` empty
   - `profile.changed` is exactly `{CONFIDENCE_BAR: 55.0 -> 45.0}`
   - `entry_location_atr` 0.35, `quality_floor` 4
   - `can_reach_broker` False, `mt5_enabled` False, `allow_live_account` False

### To abandon the experiment instead

`python experiment.py off` — restores 0.35 / 4 / 55.0, verifies, clears the
record. Restart the engine afterwards; a running process keeps its in-memory
profile until it is restarted.

---

**One variable. `CONFIDENCE_BAR` 55.0 → 45.0.** Nothing else moves.

| Setting | Shipped | Active | Changed? |
|---|---|---|---|
| `ENTRY_LOCATION_ATR` | 0.35 | 0.35 | no |
| `QUALITY_FLOOR` | 4 | 4 | no |
| `CONFIDENCE_BAR` | 55.0 | 45.0 | **yes** |

### Why the profile was narrowed

The first profile carried three changes. Two pulled in opposite directions,
and one was not a relaxation at all:

`ENTRY_LOCATION_ATR` 0.35 → 0.60 **tightens** the gate. The tolerance is the band
*inside which entries are refused*, so widening it captures more bars and refuses
more. Measured, identical bars:

| Fold | 0.35 | 0.60 |
|---|---:|---:|
| 1 | 37 trades | 17 |
| 2 | 32 | 13 |
| 3 | 19 | 7 |

~60% fewer trades. The header of `experiment.py` had called this "the gate most
worth collecting data on", which read as a relaxation. Corrected, with the fold
numbers written in so it cannot be misread again.

`CONFIDENCE_BAR` was kept because it is continuous rather than a cliff, and it
responds to how much independent evidence agrees.

**Honest expectation: three prior relaxations all lost money** (floor 7→4 final
test +0.2418R → −0.0908R; dedup lines 2 trades → 0; ATR variants reversed the
fold 1–2 trend in fold 3). This experiment collects data. If it loses money,
that is the useful result and must be reported as such.

---

## 2. RESTART SAFETY (DONE)

Two switches must **agree** before anything trades:

- **disk record** — `data/experiment_originals.json`, field `__intent__`
- **env flag** — `ALGOCORTEX_EXPERIMENT=1`

| Agree | Outcome |
|---|---|
| both active | profile applied, record written |
| both inactive | shipped strategy, nothing written |
| **disagree** | **HALT — trading refused** |

The halt is enforced at `paper/autopilot.py::may_open()`, the last gate before an
entry, and surfaced as `experiment_halt` in the heartbeat.

**Why this was needed:** the env flag lives only in the shell that set it. Nothing
on disk recorded the operator's intent, so a restart without the flag silently
reverted to the shipped strategy while the operator believed the experiment was
running. Verified in both directions on the live engine.

**Restore:** `python experiment.py off` — restores exactly 0.35 / 4 / 55.0,
verifies against the `SHIPPED` table, **raises** rather than reporting a false
success, and clears the record.

---

## 3. THE WALL (DONE)

Every position is stamped at open and never re-stamped:

- `profile` = `STANDARD` | `EXPERIMENT`
- `origin` = `bot` | `manual`

`paper/metrics.py::sample()` counts **only** `STANDARD` + `bot`. Exclusions are
listed with a reason (`metrics.excluded`), never silently dropped.

The tag is stamped **at open**, not read at report time — a trade opened under the
experiment and closed after `off` stays `EXPERIMENT`. It is also carried in
`to_dict()`, because `_close()` builds the closed record from it; a tag living only
on the object would work for open positions and fail for every closed one.

**Known gap:** `/api/performance` still shows the **unfiltered** ledger. Filtering
it needs one line in `server.py::_paper_performance()`, which was out of scope under
the standing rule not to touch `server.py`. Filtering inside
`simulator.report()` was rejected: it is shared with backtest and walkforward,
where trades carry no profile and would have been wrongly excluded. The filtered
figures **are** available at `/api/control/paper-trading/status` under `sample`.

---

## 4. BASELINE HASHES

| File | MD5 | Balance | Open | Closed |
|---|---|---:|---:|---:|
| `data/paper_account.json` | `9BBFB78FE60E` | 10,172.79 | 0 | 9 |

Earlier in this session the same file was `95373831FB7A`. **This hash moves on
every legitimate restart** — the ticket counter advances. Compare the balance and
position counts, not the hash alone.

---

## 4a. THE ORDER JOURNAL WAS POLLUTED — quarantined, not deleted

**1,468 fabricated order events were written into the live, append-only,
day-dated journal `storage/orders/orders_2026-10-14.jsonl`.**

Cause: `execution/audit.py:66` bound the journal path at **import** time, and no
test redirected it. Running the 64-suite isolation audit therefore journalled
every paper order those tests placed into the real file.

```
backend=test-fake  1443
backend=paper        22
backend=None          3
backend=mt5            0     <- none
events: demo_verified 364 · place_attempt 347 · place_rejected 187 ·
        place_refused 132 · place_filled 66 · place_blocked 45 · close_attempt 33
windows: 02:49:50–03:06:48 (the audit) and 03:07:53–03:11:04 (verifying the fix)
```

**No order reached any broker.** Three independent lines of evidence:

1. **Code path** — `selector.backend("mt5")` refuses to construct the MT5 backend
   while `MT5_ENABLED=False` (`blocked_code: MT5_DISABLED`), so
   `mt5_backend.place()` is unreachable. `order_send` at `mt5_backend.py:826`
   was therefore never reached with a real terminal object.
2. **The audit's own marker** — `audit._fake_binding_active()` checks
   `sys.modules["MetaTrader5"].__is_fake__` and rewrites `backend` to
   `test-fake`. 1,443 records carry it; **zero** carry `mt5`.
3. **The terminal's own history** — read-only, via the connection the engine
   already holds for quotes:

   ```
   terminal: MetaTrader 5 EXNESS   login 81753474   Exness-MT5Trial10
   history_orders_get(02:45, 03:10)  -> 0
   history_deals_get (02:45, 03:10)  -> 0
   history_deals_get (all time)      -> 0
   ```

   The terminal is running (pid 2600) and the account is real and connected, so
   this is a genuine absence of broker activity, not an absent terminal.

### The quarantine

The journal was **not edited**. `storage/orders/quarantine_2026-10-14.json` names
all 1,468 records by their `at` value, and `audit.tail()`, `audit.read_today()`
and `selector.recent_attempts()` skip them. The file still contains every line.

Identity is the `at` float rather than a line number: both are stable under
append-only, but line numbers break on any rotation or restore, and a
silently-wrong index would hide *real* orders rather than fake ones.

`audit.write_manifest()` refuses to overwrite an existing manifest — that
manifest is the only record of what was excluded and why.

### Fixed going forward

`LOG_DIR` honours `ALGOCORTEX_AUDIT_DIR`, and 20 suites call
`tests/_isolation.py` before any project import. Verified: 348 tests across the
three heaviest suites leave the journal byte-identical.

**Running the isolation audit is not read-only.** It spawns every suite, and
before the fix each of them wrote to the live journal.

---

## 4b. Account overwrite (earlier, same session)

`tests/test_sample_wall.py` initially overwrote `data/paper_account.json`:
balance 10,172.79 → 10,000.00, history 9 → 0. Cause: `persistence.state_path()`
resolves `config.DATA_DIR` **at call time**, so `os.chdir` into a temp directory
does nothing. Restored from `backup_prerestart_20261014_013418/` and verified
against the running engine.

**Any test that constructs a broker must redirect `config.DATA_DIR`.** Chdir is
not sufficient.

---

## 4c. Strategy version tagging

The 9 trades in the ledger predate the gate changes and were opened by an
earlier chain. They are tagged `legacy-untagged` and reported separately:

```json
"by_version": {
  "current_version": "v1.1-gates",
  "current": <n>, "older": {"legacy-untagged": 9}, "older_total": 9
}
```

Headline metrics describe the **current** version only. Nothing is deleted.

---

## 4d. `test_execution.py` — 1 pre-existing failure

```
FAIL  every paper position key is present in the mt5 shape
      missing: ['origin', 'profile']
```

**Asserts** that `MT5Backend.positions()` returns every key present in
`PaperPosition.to_dict()`, because the dashboard reads one set of keys.

**Fails because** `mt5_backend.py` emits neither key. `origin` was added to
`to_dict()` before this session's wall work and `MT5Backend` was never updated —
that half is genuinely pre-existing (verified against `857e01f~1`). **`profile`
is mine**: I added it to `to_dict()` today without teaching the MT5 backend to
emit it, so I extended a pre-existing failure by one key. Not fixed, as
instructed.

---

## 5. OPEN ITEMS

### a. `blocking_rule=None` on a 5/5 WAIT
Re-capture one live pass and show the internal verdict beside the API row. Open
question: is `regime=TRENDING_DOWN` scored out of 5 or 9, and why the two differ.

### b. The 2,844 Spread blocks
Exact refusal text and which sub-check produced them. The stated hypothesis —
limit 6.0 pips = 600 points, widest bar 303 — needs checking, because 303 < 600
means the limit alone cannot explain the blocks.

### c. Shadow ledger for refused signals
Simulate the outcome of refused signals as if taken, same stop/target/costs,
labelled `SHADOW`, grouped by blocking gate. Measurement only.

### d. Test-isolation audit
`tests/test_isolation_audit.py` hashes `data/` and `storage/` around every suite
and reports which write. Run it before trusting any green suite: a suite that only
reads is indistinguishable from one that never ran.

### e. `test_confidence_propagation` accepted-path
Fails on the accepted path because the test mocks `core.session.run_all_filters`,
but `decision.py` holds its own module reference, so the mock never takes effect.
A **fixture** defect, not a product defect.

### f. `QUALITY_SCORE` origin
Never found in source; `core/gate_policy.py` only aliases it to
`QUALITY_CHECKLIST` on emission.

### g. `analysis_regime` vs `regime_gate_regime`
Different concepts (ADX trend strength vs price vs D1/H4 EMA). Documented, not
reconciled, deliberately.

---

## 6. FILES CHANGED THIS SESSION

```
experiment.py            startup_reconcile(), STARTUP_OUTCOME, SHIPPED table,
                         one-variable RELAXATIONS, off() verifies + raises
paper/autopilot.py       may_open() halt check, experiment_halt,
                         experiment_profile, sample in the heartbeat
paper/broker.py          profile tag on PaperPosition + to_dict()
paper/metrics.py         in_sample(), sample(), excluded()
run.py                   guarded import of experiment (import-time side effect)
core/decision.py         read-only experiment fields in the verdict
core/signals.py          copies those fields onto the signal
tests/test_experiment_restart.py   new, 45 tests
tests/test_sample_wall.py          new, 23 tests
tests/test_isolation_audit.py      new
tests/test_experiment_env.py       updated to the one-variable profile
tests/test_experiment_profile.py   updated + a guard that can fail
```

`config.py`, `scanner.py` and `server.py` are **untouched** beyond the
instrumentation already authorised earlier in the session. `config.py` still reads
`ENTRY_LOCATION_ATR = 0.35` on disk.

---

## 7. TEST TOTALS

```
test_experiment_restart   45 passed,  0 failed
test_sample_wall          23 passed,  0 failed
test_experiment_profile   30 passed,  0 failed
test_experiment_env       28 passed,  0 failed
```

---

## 8. THE WINDOW

```
London 08:00-17:00 UTC     New York 13:00-22:00 UTC
```

`SESSION_FILTER` is a **SAFETY** gate and refuses everything outside those hours.
The permitted observation window is **08:00–12:00 UTC**. Nothing before 08:00
counts. Do not force entries; if no setup qualifies, report the blocking rule with
evidence and record the trade as UNRESOLVED rather than closing it.

---

## 0w. 2026-12-03 - DEFECT REGISTER AND FIX ORDER (report only)

**Scope.** Read-only except this section. No position opened or closed, no
CLOSE ALL, no manual trade. The account, ledger and database were not edited;
only SELECTs and file reads were used. `MT5_ENABLED=False`,
`ALLOW_LIVE_ACCOUNT=False`; stops and the 3% daily limit are unchanged. Git was
clean at `b51915a` before this section. No restart was performed.

### 1. Corrections to the brief, from the evidence

1. **The +493.76 is not in the current ledger.** It was in the pre-reset ledger
   archived on 2026-10-24 (`0e`, `backup_reset_20261024_110753/`). The current
   account holds 54 closed records (tickets 1000002-1000055), all carrying a
   `position_uid`. `paper.legacy.figures` returns **54 trusted / 0 untrusted**,
   net **-140.55**; `balance 10,587.21 = starting_balance 10,727.75 - 140.54`.
   Tickets 1000100/1000101 are absent. The stale artifacts are
   `data/legacy_records.json` (23 closed / 19 legacy / 4 trusted) and the
   `paper/legacy.py:8-21` docstring ("19 of the 21"). The 10,727.75 baseline is
   an operator-chosen reset point (`config.py:860-864`), not a figure that
   contains the 493.76.
2. **`signals` holds 8,107 rows, not 577.** The API returns 40 by design
   (`server.py:441,518`); `test_dashboard` compares that to `COUNT(*)`
   (`tests/test_dashboard.py:347-353`), so the test is the defect.
3. **`outcomes` is worse than "duplicated".** 159 rows / 48 distinct tickets;
   ticket 1000002 has 87 rows and 1000003 has 26, including contradictory
   results (-0.45, -56.91, +83.09) for the same ticket and entry. Raw
   `SUM(profit)` is **-683.04**; the ledger is **-140.55**. Six closed trades
   are missing from the table entirely (all STOP, **-326.90**).

### 2. Real defects

| id | defect | file:line | severity | evidence | effort | depends | restart |
|---|---|---|---|---|---|---|---|
| D01 | Stale legacy marker and docstring; the 493.76 is archived, not current | `paper/legacy.py:8-21`; `data/legacy_records.json`; `config.py:860-864` | REPORT - misleads; would hide untrusted records if they returned | 54/54 trusted; marker says 23/19/4; balance reconciles to -140.55 | S | none | no |
| D02 | Overview and `/api/performance` aggregate the polluted `outcomes` table | `server.py:522-543` (performance at 532), `server.py:1119-1125`; `storage/db.py:488-540` | MONEY - live and visible | Overview: 159 trades, 29.6%, -683.04, PF 0.63. Ledger: 54, 68.5%, -140.55, PF 0.70. `total_pips` absent, so that tile is always blank | M | none | yes |
| D03 | `log_outcome` is a non-idempotent INSERT; one close is written many times | `storage/db.py:459-487`; callers `core/signals.py:985,1156` | MONEY / HIDES - root cause of D02 | 1000002 x87, 1000003 x26; same ticket/entry with -0.45 / -56.91 / +83.09; 0 new rows since run start | M | D02 | yes |
| D04 | Duplicate EXIT records in the append-only journal, with contradictory reasons | `paper/journal.py:186-225`; callers `core/signals.py:978-983,1153+`; `paper/state_audit.py:50,58-69` | HIDES - forensics and attribution | 2026-10-25 ticket 1000002 has 13 EXITs; 4 at 22:52:34 read HUMAN CLOSE / ORDER CLOSE / RISK OFF FLATTEN / STOP. 2026-10-26 has 28 EXITs for 14 entries. `DUPLICATE_EVENT` is a blocking audit state | S | D03 | yes |
| D05 | One SQLite connection shared across threads, no lock | `storage/db.py:182-194,240-248` | INTEGRITY - could lose or corrupt rows | `check_same_thread=False`, timeout 15, commit per call; documented "cannot commit - no transaction is active" (`HANDOFF.md:3166`) | M | D03 | yes |
| D06 | Explorer/standard state-disagreement halt is reported but not enforced | `explorer.py:248-294`; `paper/autopilot.py:339-341` | SAFETY / HIDES - trades can open under an ambiguous profile | Dashboard said TRADING HALTED while `may_open()` checked only `_experiment_halt()` (`HANDOFF.md:132-144`) | S | none | yes |
| D07 | Parity assertion is unwired; 10 of 12 fixtures disagree | `core/parity_assert.py:25-45,354-377`; no caller in `run.py` or `server.py` | HIDES - research integrity; walk-forward may measure a different strategy | Temp-dir run: `DISAGREE on 10 of 12`. SCORE_GATE, BASKET_COOLDOWN, REWARD_RISK and SAME_DIRECTION_MAX_OPEN did not trip; SESSION_FILTER, NO_QUOTE, ENTRY_LOCATION, REGIME_GATE, QUALITY_CHECKLIST and SESSION_TIME disagree | L | D13 | yes if wired |
| D08 | `/api/health` reads the stale CSV cache, not the live feed | `server.py:182-262,1734-1754`; `data/history.py:353` | HIDES - a dead feed can read as healthy | XAUUSD M15 newest epoch 1790973900 (~2026-10-02), file mtime 2026-10-04, today 2026-12-03; 8 instruments are 96-100% zero spread | M | D09 | yes |
| D09 | Backtest and counterfactual use raw zero-spread bars; the simulator models them | `data/history.py:534`; `paper/simulator.py:44-68,145-170`; `tools/counterfactual_replay.py:240-241` | MONEY / HIDES - backtest validity | XAUUSD 0.1% zero; AUDUSD/EURUSD/GBPUSD 96-100%; BTC/ETH 100%. Simulator docstring: 47% zero and 2,844 refusals | M | none | no |
| D10 | Pre-existing failing tests | `tests/test_dashboard.py:347-353`; `tests/test_multitimeframe.py:51-54` vs `analysis/__init__.py:127-132`; `tests/test_history_and_exits.py:512` and `tests/test_daily_loss_governor.py:141-143` vs `config.py:507`; `tests/test_execution.py:1148` vs `execution/mt5_backend.py:1274-1330`; `tests/test_ideas.py:135-151`; `tests/test_confidence_propagation.py:86-90,181-188` | HIDES - known red masks new red | One is a real contract gap: MT5 shape is missing `origin` and `profile` | S-M | D08, D13 | no |
| D11 | Seven tracked backup files | `backup_preA_.../paper_account.json` and six more | HYGIENE / HIDES - stale snapshots look current | `git ls-files` returns 7; `.gitignore` does not untrack | S | none | no |
| D12 | FOMC coverage expires 2026-12-09; FRED unset; NEWS_RISK unwired | `data/calendar.py:152-161`; `news/gate.py:2,35`; `config.py` (FRED) | SAFETY / HIDES - event risk through stops | Six days to expiry; `fomc_coverage` warns; `NEWS_RISK` docstring says "NOT wired"; `FRED_API_KEY` unset | M | none | yes if wired |
| D13 | Five gate classes are missing from `GATE_ORDER`; `RISK_GOVERNOR` fallback | `core/gate_policy.py:46-65` vs `106-211`; duplicate key at 116/120; `core/signals.py:680` | REPORT / HIDES - refusals lose their class and order | Order 19, classes 24. Extra: MANDATORY_STOP_LOSS, MANDATORY_TAKE_PROFIT, GROUP_CAP, OPEN_RISK_CAP, LEARNING_ADJUSTMENT | S | D07 | yes |
| D14 | Manual orders are recorded as `origin="bot"` | `execution/paper_backend.py:203-212`; default `paper/broker.py:1051-1053` | ATTRIBUTION - human and bot trades cannot be separated | Ticket 1000110 (`HANDOFF.md:3840-3854`) | S | none | yes |
| D15 | `/api/execution/close-all` and MT5 `close_all` write no aggregate `close_all` audit | `server.py:1668-1672,2274-2313`; `execution/selector.py:175-204`; `execution/paper_backend.py:271-286`; `execution/mt5_backend.py:1132-1156` | AUDIT / HIDES - a bulk flatten is not one auditable event | Paper path records `close_all`; MT5 path has only per-ticket entries | S | none | yes |
| D16 | Governor cumulative 186.35 vs account net -140.54 | `logs/governor.json`; `risk/governor.py:225-267,358-385,577-589` | MONEY / RISK - the risk ledger disagrees with the account | `cumulative_realised_pnl=186.35`, `realised_pnl=0.0`; account net -140.54; stored state survives restart | M | D03, D17 | no for state; yes for code |
| D17 | Opening balance can be seeded after the day's first loss | `risk/governor.py:225-267` (roll clears), `358-385` (close records first), `288-340` (seed later) | RISK / MONEY - the 3% ceiling can be halved | `HANDOFF.md:3436-3444`; code order reproduces it | S | D16 | yes |
| D18 | MiG status omits the governor | `server.py:546-700` (`_mig_snapshot`), `1162-1164` | HIDES - the read-only status view cannot see a risk halt | Return dict has no `governor`; `HANDOFF.md:3755` | S | D16 | yes |
| D19 | Six of 54 closed trades are missing from `outcomes`; all STOP, -326.90 | `core/signals.py:1136-1151` (old `broker.positions.get` bug); `storage/db.py:459` | MONEY / REPORT - DB performance understates losses | Missing 1000008, 1000009, 1000020, 1000021, 1000026, 1000027; journal has ENTRY, no EXIT | S | D03 | yes |
| D20 | `total_pips` is absent from `db.performance()`, so the Overview tile is always blank | `storage/db.py:527-540`; `frontend/src/views/Overview.jsx:73` | REPORT | No key in the returned dict | S | D02 | no |
| D21 | Duplicate `STATE_CONSISTENCY` key in `GATE_CLASSES` | `core/gate_policy.py:116,120` | HYGIENE | Duplicate dict key; last wins, same value today | S | D13 | no |
| D22 | Test isolation imports `risk.governor` before redirecting its state, so a test run can roll and rewrite the live `logs/governor.json` and clear a live halt | `tests/_isolation.py` (`_isolate_governor`); `risk/governor.py` (`Governor.__init__` -> `_roll_day_if_needed` -> `_save`) | RISK / MONEY - a test run can silently lift the daily-loss halt on the live risk ledger | A run on 2026-12-06 rewrote live state to `day=2026-12-06`, `starting_balance=null`, `cumulative_realised_pnl=186.35`, `halted=false`; the import happens before `state_path` is redirected | S | none | no |

### 3. Strategy problems, not defects

| id | item | evidence | why it is not a defect |
|---|---|---|---|
| S01 | No demonstrated edge | Held study **-21.14R**; 42 of 54 closed trades stopped; PF 0.6993; expectancy -2.60/trade | The code did what it was told; the strategy has not earned a live book |
| S02 | Unreachable 1.5R geometry | 12 of 54 reached target; 42 stopped | Design choice, not a code error. The stop is hit before the target |
| S03 | `ENTRY_LOCATION` refuses almost everything | 98.2% refusal; 2,844 spread blocks in the replay | A strict gate doing its job; the question is whether the threshold is useful |
| S04 | Historical duplicate setups | 32 duplicate setups; now `SAME_DIRECTION_MAX_OPEN=1` | Already fenced by R1; the remaining question is whether one setup should ever have two legs |
| S05 | Gold-only universe concentrates event risk | `config.py:507`; FOMC expiry in six days | Deliberate, evidence-based choice (only XAUUSD has a trustworthy spread); it is a risk concentration, not a bug |
| S06 | High win rate, negative expectancy | 68.5% wins, -140.55 net | The payoff is inverted (wins small, losses large). A strategy result, not a reporting error |

### 4. Fix order (one defect per batch, highest risk first)

Each batch: a failing test first, then the smallest code change, then the
targeted test, then this file and a commit. Rollback for every batch is
`git revert <commit>`; no batch edits the account, ledger or database.

| batch | defect | test that proves it | rollback |
|---|---|---|---|
| 1 | **D02** - headline performance from the ledger, not `outcomes` | New `tests/test_overview_performance.py`: seed 2 closed records and 5 outcome rows in temp; assert `_overview_payload()["performance"]` reports 2 trades and the ledger net, and that `/api/performance` exposes the DB view separately | revert |
| 2 | **D17** - seed the opening balance before the first close | New case in `tests/test_daily_loss_governor.py`: roll the day, record a loss, then the first gate check; assert the ceiling uses the pre-loss balance | revert |
| 3 | **D06** - enforce the explorer halt | New case in `tests/test_experiment_restart.py`: set `explorer.TRADING_HALT`, assert `may_open()` is False with the halt text | revert |
| 4 | **D03** - make `log_outcome` idempotent per close | New `tests/test_outcome_idempotence.py`: write the same ticket+closed_at twice; assert one row | revert |
| 5 | **D05** - SQLite lock or per-thread connection | New `tests/test_db_concurrency.py`: two threads write 50 rows each; assert 100 rows and no exception | revert |
| 6 | **D08** - separate feed health from cache freshness | New `tests/test_health_freshness.py`: old CSV plus a live quote; assert `data.stale` and `feeds` are separate and neither is called live when it is not | revert |
| 7 | **D07** - repair the 12 fixtures and wire the boot gate | `python core/parity_assert.py` reports 12/12; a deliberately broken fixture refuses boot | revert |
| 8 | **D12** - FOMC expiry and `NEWS_RISK` | `tests/test_fomc_expiry.py` at a six-day window; assert the warning; `NEWS_RISK` is either in `GATE_ORDER` or explicitly disabled with an alarm | revert |
| 9 | **D09** - one spread model for both replay paths | `tests/test_counterfactual.py`: a zero-spread bar gets a modelled spread; the two paths agree | revert |
| 10 | **D19** - report the six missing outcomes | A read-only reconciliation test: every closed ticket has one outcome, or is named as missing | revert |
| 11 | **D10** - the six known test failures | Each test, one at a time; no full suite | revert |
| 12 | **D13** - every gate class is ordered or explicitly exempt | New `tests/test_gate_policy.py`: no class is missing from the order without an exemption; no fallback name | revert |
| 13 | **D14** - manual order `origin` | `tests/test_execution.py`: a manual order is `origin="manual"` | revert |
| 14 | **D15** - one close-all audit entry | `tests/test_execution.py`: close-all writes one `close_all` entry on both backends | revert |
| 15 | **D18** - MiG sees the governor | `tests/test_mig.py`: snapshot includes `governor` | revert |
| 16 | **D16** - governor reconciliation is reported, not asserted | `tests/test_daily_loss_governor.py`: status carries both the stored cumulative and the ledger reconciliation | revert |
| 17 | **D20/D21** - `total_pips` and the duplicate key | `tests/test_dashboard_figures.py` and `tests/test_gate_policy.py` | revert |
| 18 | **D11** - untrack the seven backups | `git ls-files` contains no `backup_*` | `git reset` / restore |
| 19 | **D01** - regenerate or delete the stale marker; correct the docstring | `tests/test_dashboard_figures.py`: the marker matches the account, or is absent | revert |

**Recommended first fix: D02.** It is the only defect that is both live and
visibly wrong about money on the main screen, and it can be fixed code-only
without touching the account, ledger or database. The 493.76 is not current, so
D01 is a documentation batch, not a money batch.

### 5. What was not done

- No code changed except this section.
- No position opened, closed or resized; no CLOSE ALL; no manual trade.
- The account, ledger and database were not edited; only SELECTs and reads.
- No restart.
- No full suite. Only targeted read-only checks, one temp-dir parity run, and
  the SQL/file reads recorded above.
- D16 and D17 were not reproduced by executing the governor; they are read from
  the stored state and the code order. That is why their tests are listed as
  failing tests to write, not as tests already run.

---

## 0x. 2026-12-04 - D02: the Overview headline now reads the closed book

**Defect fixed:** D02 only. The Overview and `/api/performance` were reporting
money from `storage.db.performance()`, which aggregates the append-only
`outcomes` event log. On 2026-12-03 that log held 159 rows for 48 tickets
(1000002 x87, 1000003 x26), with contradictory results for the same entry and
six closed stop-outs missing. The Overview showed **159 trades, 29.6%,
-683.04, PF 0.63**; the account's 54 closed records are **54 trades, 68.5%,
-140.55, PF 0.70**.

**Test first.** `tests/test_overview_performance.py` was written before the
change. It failed at import (`cannot import name 'performance' from 'paper'`),
which is the expected red state. It now passes 17/17. It asserts:

- the headline counts two closed records, not five outcome rows;
- the net is the sum of the closed book;
- `total_pips` is present (it was absent from `db.performance()`, so the tile
  was always blank);
- the pattern table groups the closed book, not the event log;
- the raw database view is still available under its own name;
- `server.py` wires the headline into `_overview_payload` and
  `/api/performance`.

**What changed.**

| file | change |
|---|---|
| `paper/performance.py` (new) | `headline(closed)` adapts `simulator.report` to the keys `db.performance()` returned, plus `total_pips`, `source`, `max_drawdown`, `censored` and `by_reason`. `by_pattern(closed)` is the ledger equivalent of `db.performance_by_pattern()`. |
| `server.py:522-...` | New `_headline_performance()`; `_overview_payload()` now calls it instead of `db.performance()`. |
| `server.py:1133-...` | `/api/performance` returns `performance` and `by_pattern` from the closed book, and keeps the raw event-log view as `database_performance` and `database_by_pattern`. The change is additive; existing keys keep their names. |
| `tests/test_overview_performance.py` (new) | The failing test described above. |

**Live figures, read-only.** The new headline over the current account:
`54 trades, 37W/17L, 68.5%, net -140.55, gross +326.83/-467.38, PF 0.70,
expectancy -2.60, total pips -195.4, max drawdown 210.69`. This matches
`paper.legacy.figures` and the balance movement (`10,587.21 - 10,727.75 =
-140.54`, one cent of rounding).

**Tests run.**

```
python tests/test_overview_performance.py    17 passed, 0 failed
python tests/test_dashboard_figures.py       46 passed, 0 failed
```

**What was not done.**

- No account, ledger or database edit. The historical duplicate rows and the
  six missing outcomes are still there; this fix stops the headline reading
  them, it does not rewrite them. D03 and D19 remain open.
- `db.performance()` is unchanged. `database_performance` still returns the raw
  event-log figures, by design, so the difference is visible.
- No restart. No process was listening on 8000/8010 when this was written, and
  the account has 0 open / 54 closed. The new endpoint is not loaded into a
  running engine; start it flat when you want the dashboard to serve it.
- No full suite.
- No second defect started.

**Rollback.** `git revert <this commit>`. The new module and test are additive;
reverting `server.py` alone restores the old headline.

**Commit.** `git log --grep='D02: Overview headline'`.

---

## 0y. 2026-12-06 - D17: the day's first close no longer becomes the loss baseline

**Defect fixed:** D17 only. `_roll_day_if_needed()` clears `starting_balance`
at midnight and `record_trade_closed()` counts the day's first close. The
baseline was seeded lazily on the next gate check, from the provider's
*current* balance - which had already moved by that close. The same loss then
sat inside both the baseline and `realised_pnl`:

| first event of the day | account | old baseline | old ceiling | correct ceiling |
|---|---|---|---|---|
| -150.00 | 9,850.00 | 9,850.00 | 295.50 | 300.00 |
| +200.00 | 10,200.00 | 10,200.00 | 306.00 | 300.00 |
| -400.00 | 9,600.00 | 9,600.00 | 288.00 | 300.00 |

The loss direction shrinks the 3% ceiling by 3% of the amount already lost
(a 1,000 first loss on a 10,000 account gives 270 instead of 300). The win
direction is worse: it hands back room the day never had. Neither is what
"3% of the balance the day opened at" means.

**Test first.** New section 11 in `tests/test_daily_loss_governor.py`: roll the
day, move the provider balance by the first close, call
`record_trade_closed()`, then the first `check_daily_loss()`. It asserts the
baseline is 10,000, the ceiling is 300.00, a -150 day is still allowed with
150.00 of room, a +200 day is still measured against 300.00, and a -400 first
close still halts naming 300.00. Before the fix: **125 passed, 7 failed**
(six of the new checks; one pre-existing). After: **131 passed, 1 failed** -
the same pre-existing assertion.

**What changed.**

| file | change |
|---|---|
| `risk/governor.py` (`ensure_opening_balance`) | When the balance comes from the provider and today's `realised_pnl` is non-zero, subtract it from the live balance before storing it as `starting_balance`: `opening = live - realised`. An explicit `balance` argument is not adjusted - it is already the opening figure its caller means. |
| `tests/test_daily_loss_governor.py` | New section 11 (8 checks). Section 6's rollover fixture now moves its provider balance with the close instead of returning a constant. |

Why not seed at rollover, as the register's evidence note suggested: the
singleton is constructed at import time, before `paper.persistence` restores
the account, so a balance read in the constructor is the 10,000 default.
Recovering the opening figure at first use works on every path, including a
close that lands before any gate check. Only the provider's figure is
adjusted; explicit callers keep their number.

The section 6 fixture had to change because a constant provider is not an
account: it returned 10,000 after a -200 close, so the reconstruction
correctly said 10,200. Moving the fixture's balance with the close keeps the
test measuring the governor rather than a stale fixture.

**Live state, read-only.** Account 0 open / 54 closed, balance 10,587.21.
`logs/governor.json`: day 2026-12-04, `starting_balance` 10,587.21,
`realised_pnl` 0.0, `cumulative_realised_pnl` 186.35, `trades_taken` 0, not
halted. It was last written by the engine at 00:04 on 2026-12-04 and was not
touched by this batch. No process is listening on 8000/8010.

**Tests run** (targeted; governor state files under `tempfile.mkdtemp()`):

```
python tests/test_daily_loss_governor.py              131 passed, 1 failed (pre-existing)
python tests/test_daily_loss_parity.py                 45 passed, 0 failed
python tests/test_daily_loss_governor_integration.py   19 passed, 0 failed
python tests/test_risk.py                              92 passed, 0 failed
python tests/test_governor_feed.py                     26 passed, 0 failed
python tests/test_lifecycle.py                         52 passed, 0 failed
```

The one failure is `the trading universe is the three named instruments`:
`config.trading_universe()` now returns `['XAUUSD']` for the gold-only paper
test. It fails identically at `f4715f1` (baseline for this file: 123 passed,
1 failed), so it is not caused by this batch and is not fixed here.

**What was not done.**

- No account, position, journal or database edit. `logs/governor.json` was
  read only.
- D16 is still open: the stored `cumulative_realised_pnl` (186.35) still
  disagrees with the account's net (-140.54). D17 fixes the ceiling's
  baseline, not the cumulative record.
- No restart and no engine started, so nothing is running this change yet.
- No full suite. No second defect started. The pre-existing universe
  assertion is left as found.

**Rollback.** `git revert <this commit>`. Reverting `risk/governor.py` alone
restores the old seeding; the new test section then fails again.

**Commit.** `git log --grep='D17: opening balance'`.

---

## 0z. 2026-12-06 - MT5 DEMO STAGED DESIGN (design only; nothing built or enabled)

> **Status: DESIGN ONLY. Nothing in this section has been built, configured or
> sent.** `MT5_ENABLED` is still `False`, `ALLOW_LIVE_ACCOUNT` and
> `ALLOW_CONTEST_ACCOUNT` are still `False`, `TRADING_ENABLED` is still `True`,
> `ACCOUNT_MODE` is still `DEMO`, and no MT5 terminal was connected. The
> paper account remains 0 open / 54 closed at 10,587.21. Starting point for
> this design is commit `02b4021`, tree clean.

**Goal.** The bot places its trades as real orders on the Exness **DEMO**
account, so the broker holds the history and the trades are visible on the
phone and PC. Never a live account, never a contest account.

**The one fact that changes the plan.** `MT5_ENABLED=True` does not make the
bot trade MT5. The scanner and autopilot call `paper.broker` directly
(`core/signals.py:622`, `paper/autopilot.py`); only the dashboard's manual
order endpoint reaches `execution.selector` (`server.py:2175-2262`). Config
says so at `config.py:1078-1081`: selecting MT5 does not cause automatic
trading. A new routing layer is therefore the core of this project, not a
flag flip.

### 1. Stage 0 blockers

Two different bars: what must be true before the **one controlled manual
0.01 order**, and what must be true before **the bot sends orders by itself**.
The second bar is the real Stage 0.

| id | blocker | why it must be fixed before an automatic order | size | estimate |
|---|---|---|---|---|
| S0-1 | **D03** `log_outcome` is a non-idempotent INSERT | One close can be written many times; the closed book that reconciliation and performance read would disagree with the broker. Observed 159 rows for 48 tickets. | M | 0.5-1 d |
| S0-2 | **D05** one SQLite connection shared across threads | The engine, dashboard and a reconcile job would write concurrently; the known "cannot commit - no transaction is active" can lose the order intent row or a close. | M | 0.5-1 d |
| S0-3 | **D06** explorer/standard disagreement halt not enforced | `paper/autopilot.py:339` checks only `_experiment_halt()`, not `explorer.TRADING_HALT`. The bot can open under an ambiguous profile. | S | 2-4 h |
| S0-4 | **S0-new** MT5 idempotency and ambiguity | `OrderRequest.idempotency_key` exists but `MT5Backend` ignores it. `_send` re-sends on REQUOTE/PRICE_CHANGED with no check that the first attempt filled; `_confirm_fill` falls back to "any position with our magic", which can confirm a different concurrent order. On timeout (10012) or an exception the result is unknown and a caller retry would double. | M | 1-2 d |
| S0-5 | **S0-new** broker book of record | No ticket/deal mapping, no `history_deals_get` reconciliation, no restart re-attach. `positions_get` is read for display only. Without this, "the broker holds the history" is not true in our own records. | M-L | 2-3 d |
| S0-6 | **S0-new / D16** governor measures the paper account | `_paper_balance()` (`risk/governor.py:53-63`) reads `paper.broker`. The 3% daily limit, max positions and consecutive-loss halt would all be computed on the wrong book once orders are real. | M | 1-2 d |
| S0-7 | **D14** manual orders recorded `origin="bot"` | Manual/phone trades must be labelled manual and kept out of bot statistics. The paper backend defaults to bot; the MT5 path writes no origin at all. | S | 2-4 h |
| S0-8 | **D19 / D16** missing outcomes and cumulative mismatch | Six closed stops (-326.90) absent from `outcomes`; governor cumulative 186.35 vs account net -140.54. Reconciliation must start from a known disagreement, not hide it. | S | 0.5 d |
| S0-9 | **D13 + D21** gate order/classes | Report-only, but a refusal that loses its class cannot be audited. Fix before relying on "which gate stopped this order". | S | 2-4 h |
| S0-10 | **D07** parity 10/12 disagree | Research integrity. Not a plumbing blocker; must be fixed before the strategy's automatic orders are trusted. Can follow Stage 2. | L | 2-3 d |
| S0-11 | **D15** close-all has no aggregate audit | Not a blocker for entries. A blocker for any bulk close. This design does **not** use CLOSE ALL. | S | 2-4 h |

**Stage 0 total, excluding D07/D15:** roughly **6-10 engineer-days**, plus
30% contingency = **8-13 days**. The manual 0.01 test needs only a subset
(~1 day: TP requirement, send-site kill switch, symbol/contract reporting,
one idempotent intent row), but it is still gated on written approval.

Duplicate paired entries (the 3-second twins, S04) are already fenced by
`setup_identity.check` (`core/decision.py:1061-1099`) plus
`SAME_DIRECTION_MAX_OPEN = 1` (`config.py:1243`). The remaining duplicate
risk is not the strategy: it is the retry/confirmation path above, and the
fact that the gate reads **paper** positions while the orders would live at
the broker. Stage 3 must run the identity and direction caps against
broker positions carrying our magic.

### 2. What exists

**What `MT5_ENABLED=True` would turn on today**

| turns on | does not turn on |
|---|---|
| `selector.backend("mt5")` becomes constructible; `select("mt5")` can succeed (`execution/selector.py:53-147`) | scanner/autopilot routing: they never call the selector |
| the dashboard manual order endpoint can route to `MT5Backend` (`server.py:2199-2243`) | automatic entries; `core/signals.open_position` still calls `paper.broker` |
| MT5 manual close / close-by-symbol endpoints | broker-sourced statistics, reconciliation, restart re-attach |

**Manual path, decision to `order_send`**

`POST /api/execution/order` (`server.py:2175`) → `TRADING_ENABLED` check
(`server.py:2220`) → `OrderRequest` (comment/ magic / idempotency key) →
`selector.place` → `MT5Backend.place` (`execution/mt5_backend.py:727`) →
`assert_may_submit()` → `_place` → `mt5_account.demo_account()` →
`_broker_symbol()` → `symbol_info` / `_validate` / `_check_volume` →
`build_market_request` → `_send` → `order_send` → `_confirm_fill` →
`OrderResult` → audit JSONL.

**Close path:** endpoint → `selector.close` → `MT5Backend.close` → gate →
`positions_get` → `build_close_request` (must know position type and volume)
→ `order_send` → result. `close_all` is scoped by magic.

**Checks that already exist, in order:** account `trade_mode == DEMO`
(`mt5_account._verify_demo`, and independently
`platform_gate.may_submit_live_order`); `trade_allowed` / `trade_expert`;
optional expected-server string (currently `None`); `MT5_ENABLED`; backend
identity; symbol exists; direction; **stop loss present**; lots > 0; absolute
lot cap; live bid/ask; stop on the losing side; minimum stop distance in pips;
broker `volume_min` / `volume_max` / `volume_step`; filling-mode selection;
deviation; retcode table with retryability; fill confirmation; magic filter
on reads and close-all; append-only audit (`storage/orders/orders_<date>.jsonl`).

**Gaps in that chain:** no take-profit requirement (TP is optional); no
broker `trade_stops_level` / `trade_freeze_level` check; no spread cap; no
margin check (`order_calc_margin` / `margin_free`); no contract-size or
leverage reporting at order time; `TRADING_ENABLED` is checked by the
dashboard but **not** inside `MT5Backend`; no idempotency; no pre-send check
against broker positions for the same setup; no deal-history write.

**What has never been executed.** The retained order journal (17 daily
files, ending 2026-11-28) contains no MT5 order attempt, only paper and test
events. No automatic scanner→MT5 path has ever existed. `history_deals_get`
is called only in fill confirmation. Broker close-all, retry against a real
requote, restart re-attach and deal reconciliation are all unexecuted. The
round-trip script `tests/demo_order_roundtrip.py` exists, but no run is
recorded in this handoff; the module's own history mentions six real demo
orders at some earlier point, which is not enough evidence to treat the
pipe as proven now.

### 3. Demo-only guard

**Already structural.** `_verify_demo` (`execution/mt5_account.py:292-375`)
reads `account_info().trade_mode` and refuses anything that is not
`ACCOUNT_TRADE_MODE_DEMO`; `account_info() is None` is refused
(`NO_ACCOUNT`), as is an unreadable/unknown mode. `DemoAccount` is frozen
and has no public constructor, so `build_market_request` /
`build_close_request` cannot be reached without proof. `platform_gate`
repeats the check on `trade_mode_code == 0` and refuses `-1`/UNKNOWN.
`ALLOW_LIVE_ACCOUNT` and `ALLOW_CONTEST_ACCOUNT` are **inert**: nothing reads
them to permit an order, and they stay `False`.

**What to add.**
1. One `verify_demo_at_send()` call immediately before **every**
   `order_send`, including each retry and every close, not only before the
   payload is built. Any exception or `None` account → refuse, no payload.
2. Keep both layers (gate + proof object) so a future edit to one cannot
   open the path.
3. The automatic router calls the same gate, never a shortcut.

**Test that can fail with a simulated live account.** Extend the fake
binding in `tests/test_execution.py` (it already models `trade_mode=REAL`
and asserts `NOT_DEMO`) with a send-count assertion: with REAL, and with
`account_info()` returning `None`, the backend returns `ok=False` with
`NOT_DEMO` / `NO_ACCOUNT` **and `order_send` is called zero times**. Add the
same case against the new automatic router; the failure mode to prove is a
router that refuses in words but still sends.

### 4. Magic number and tagging

`MT5_MAGIC = 20260001` (`config.py:1003`) is set on every open and close.
`positions()` flags `managed = magic == MT5_MAGIC`
(`execution/mt5_backend.py:1359`), and close-all is scoped by it. Manual /
phone orders carry magic 0 → `managed: False`.

**Design.** Keep one fixed magic. The comment is human-readable on the
phone, not the identity: MT5 truncates comments (31 chars used here,
`build_market_request`). Propose `AC:<setup_tag>` where `setup_tag` is the
first 8 hex of a hash of the full `setup_id` (or `signal_id`), plus a
monotonic short order tag if needed: `AC:1f3a9c2b`. The **full** identity
lives in a local `broker_orders` row: `signal_id`, `setup_id`,
`idempotency_key`, `broker_symbol`, `order_ticket`, `position_id`,
`deal_tickets`, `magic`, `comment`, `retcode`, timestamps.

**Statistics.** Bot statistics include only positions/deals carrying the
magic **and** a mapped `signal_id`/`setup_id`. Anything else is `manual`,
listed separately and never counted as a bot trade. The dashboard and MiG
must show both counts, not a merged one.

### 5. Broker as book of record

**Sources.** `account_info()` for balance/equity/margin/leverage;
`positions_get()` for open; `history_deals_get(from, to)` (and
`history_orders_get` where needed) for closed; `symbol_info()` for contract
terms. The paper account becomes a research ledger only.

**New tables (additive, idempotent).**
- `broker_orders`: one row per intent, written **before** send, keyed by
  `idempotency_key`; carries the full setup identity and the resolved
  symbol/volume/contract terms.
- `broker_positions`: `position_id` → `signal_id`, `setup_id`, ticket,
  magic, comment, opened_at, sl, tp, lots, status.
- `broker_deals`: `deal_ticket` unique, `position_id`, profit, commission,
  swap, time, entry/exit; one logical close per `position_id` after
  aggregating partials.
- Extend `trades`/`outcomes` only additively (`broker`, `position_id`,
  `deal_ticket`), never by rewriting history.

**Ticket mapping.** On a confirmed fill, bind `position_id` (and order
ticket) to the intent row. On a partial or renumbered position,
`(magic, comment tag, symbol, direction, lots, ±60 s)` is the match window,
and it must resolve to exactly one candidate. Zero or more than one →
**halt**, do not guess.

**Mismatch detection and named halt.** A reconcile pass (after every fill,
on a timer, and at boot):
- broker has a managed position with no local row → `BROKER_POSITION_UNMAPPED`;
- local open row with no broker position → query deals; if closed, close it
  once with broker P/L; if no deal, `BROKER_POSITION_MISSING`;
- lots/direction/symbol/SL/TP differ → `BROKER_POSITION_MISMATCH`;
- two local rows for one `position_id` → `BROKER_DUPLICATE_MAPPING`.
Any of these sets a governor halt with the code and detail; **no new entries**
until the operator resolves it. Reconciliation never closes, never "repairs"
by minting a ticket, and never falls back to paper.

**Restart re-attach.** On boot: restore account state from `account_info`,
list broker positions, and match each to a `broker_positions` row by
`position_id` first, then magic+comment tag. A match re-attaches the same
ticket to the same signal; no new ticket, no new order. Unmatched/ambiguous →
halt as above. The paper snapshot's ticket counter is irrelevant to broker
identity.

### 6. Order rules

| rule | current | required |
|---|---|---|
| fixed lot | `FIXED_LOT_SIZE=0.07` for paper; manual MT5 takes the request | start at **0.01**, explicit per-order, no percentage sizing |
| SL | mandatory (`_validate`) | keep mandatory |
| TP | optional (`build_market_request` sends 0) | **mandatory for bot orders**; refuse `NO_TAKE_PROFIT`; send both SL and TP with the order |
| broker stop levels | only `MT5_MIN_STOP_PIPS` | also `trade_stops_level` and `trade_freeze_level` from `symbol_info`; refuse inside either |
| symbol name | resolver `_broker_symbol`, fallback canonical | log and display the resolved name; refuse `UNKNOWN_SYMBOL`; confirm `XAUUSDz` (or the account's suffix) |
| min lot / step / max | `_check_volume` | keep; normalize to the step; report the values used |
| contract size / leverage | read by `providers`, not by order validation | read `trade_contract_size`, account `leverage`, `margin_mode`; store and report them with every order |
| margin | none; broker rejects `NO_MONEY` | pre-check `order_calc_margin` against `margin_free` with a buffer |
| spread | none at send | read `symbol_info.spread`; refuse above a configured cap; report it |
| slippage | deviation 30 points, market price 0.0 | keep; record the actual fill vs quote |
| requote / retry | max 2, re-sends the payload | same cap, but **check for a fill first**; retry only explicit REQUOTE/PRICE_CHANGED/PRICE_OFF/LOCKED |
| timeout / unknown | returns failure with a warning | never resend; mark UNKNOWN; reconcile; halt if unresolved |
| duplicate for one setup | `setup_id` + direction cap on paper positions | same gate against broker positions with our magic; one intent row per `idempotency_key`; never two sends for one key |

Symbol facts to report before the first order: exact name, `volume_min`,
`volume_step`, `volume_max`, `trade_contract_size`, `trade_stops_level`,
`trade_freeze_level`, `filling_mode`, account `leverage`, `margin_mode`,
`currency`, and `spread` at that moment.

### 7. Kill switch, daily loss, disconnect

- **Kill switch:** `TRADING_ENABLED` must be read at the send site, not only
  in the dashboard endpoint. Stopping entries must be immediate; existing
  positions are left open, protected by broker-side SL/TP. **No CLOSE ALL.**
- **Daily 3.0%:** the governor must read the **broker** balance and the
  broker's realised day (deals with our magic, aggregated once) once routed.
  The day boundary is the broker server's day, not local UTC. Until S0-6 is
  done, the ceiling measures paper money and Stage 0 is not met.
- **Max open positions:** count bot-managed broker positions (magic) for the
  bot cap; report total including manual separately. Never count a manual
  trade as a bot slot, never let it hide bot exposure.
- **MT5 disconnect / PC sleep / engine death:** SL and TP are broker-side
  and remain live; this is the main reason both must be sent with the order.
  If `positions_get`/`account_info` fails N times, set
  `BROKER_UNREACHABLE`; refuse new entries; do **not** try to close while
  blind. On restart, reconcile before any new order. If the engine dies with
  positions open, the broker still holds the stops; the next boot must
  re-attach, not re-open.

### 8. First-order test plan (one 0.01 lot, opened and closed on purpose)

Preconditions: account reports DEMO through both gates; the paper book is
untouched; no bot positions; `ALLOW_LIVE_ACCOUNT=False`; symbol and contract
terms captured; spread under cap; free margin sufficient; **written approval
for this stage**.

1. Send one `XAUUSDz BUY 0.01`, SL and TP both set at least the broker's
   minimum distance away, magic `20260001`, comment `AC:TEST0001`.
2. Assert: retcode `DONE`; `_confirm_fill` finds exactly this position;
   broker shows one position with the magic, comment, SL and TP; `trade` row
   bound to `position_id`; reconcile reports `agree` (zero mismatches).
3. Close by the exact `position_id`/ticket with the same gate; assert the
   position is gone, a deal exists for the exit, P/L = profit + swap +
   commission matches the balance delta, and exactly one closed record was
   written (no duplicate).
4. Abort/halt criteria: any retcode other than DONE; a second position; a
   missing SL or TP; a reconcile mismatch; any resend after an ambiguous
   result. On abort: do not retry, do not close-all, write the halt code and
   stop.
5. Drills on the fake binding first: REQUOTE → one order; TIMEOUT → no
   resend and a halt; disconnect after send → adopt on reconcile; restart
   with an open position → same ticket re-attached, no new order.

### 9. Monitoring

**Dashboard (today):** reads the paper broker — `broker.summary()`,
`broker.open_positions()`, paper closed records
(`server.py:549-558`). **MiG (today):** `_mig_snapshot` reads paper balance,
paper open positions and paper "today" (`server.py:561-720`); it already
reports `mt5_enabled` and `allow_live_account`.

**Required when routed:** a broker block with source (`mt5`/`paper`), login
(masked), server, `is_demo`, balance, equity, margin/free margin, leverage,
margin mode; open positions from `positions_get` with `managed`; closed
history from deals for today/all; a reconciliation state (`agree` or the
halt code); bot vs manual counts and P/L separately. MiG must answer from
the same snapshot without opening files or writing.

**Manual vs bot:** bot = our magic + a mapped `signal_id`/`setup_id`; manual
= everything else. Manual trades appear, are labelled, and are excluded from
bot statistics. No merged "total profit" that mixes the two without saying so.

### 10. Risks, unknowns, and what to verify in Exness

**Risks.**
- The strategy has no demonstrated edge (S01-S06: -21.14R study, PF 0.70).
  A demo will lose virtual money; a good-looking demo week would still not
  be evidence.
- Two books (paper research vs broker) can diverge; the router must have
  exactly one active source of truth, and paper autopilot must be off when
  MT5 routing is on.
- Partial fills, position renumbering and netting accounts can merge orders;
  the mapping must handle them or halt.
- Comment truncation and broker-specific retcodes; the magic is the reliable
  filter, the comment is only a label.
- Day-boundary timezone: the 3% limit must use the broker's day.
- A reconcile halt will stop the bot; the operator needs a clear, deliberate
  resume path (never automatic).
- Windows-only binding, terminal must stay running, multiple terminal
  installs (`MT5_PATH` is fixed to the Exness terminal, `config.py:818`).

**Must verify in the Exness account before Stage 1:** account number and
server; `trade_mode` really DEMO; exact symbol name/suffix (`XAUUSDz`?);
`volume_min` / `volume_step` / `volume_max`; `trade_contract_size`; leverage;
margin mode (hedging vs netting); `trade_stops_level` / `trade_freeze_level`;
supported filling modes; commission and swap; server time offset; whether
the demo expires; Algo Trading enabled in the terminal.

### 11. Stages and approval gates

| stage | content | exit criteria | approval |
|---|---|---|---|
| 0 | Fix S0-1 … S0-9; build intent/mapping/reconcile; broker-sourced governor | targeted tests green; reconcile agrees on an empty book | **this document** |
| 1 | Read-only shadow: read broker account/positions/deals, map nothing, place nothing | dashboard/MiG show broker truth; zero orders sent | written |
| 2 | One manual 0.01 round trip (section 8) | all checks in section 8 pass; halt drills pass | written |
| 3 | Automatic routing for one setup/instrument, 0.01, paper autopilot off | one bot order maps and reconciles; duplicate drills pass | written |
| 4 | Full automatic demo operation within 3% / max positions | a week of reconciled demo history with no mismatch | written |

**Nothing beyond this document is authorised.** No code, no config change,
no MT5 connection, no order, no restart was performed for this design.

**Estimates.** Stage 0: 8-13 days. Stage 1: 1-2 days. Stage 2: 0.5 day plus
the manual test window. Stage 3: 3-5 days. Stage 4: observation only.

**Commit.** `git log --grep='MT5 demo staged design'`.
---

## 0za. Stage 0a item 1 - S0-3: the explorer halt is enforced at `may_open`

> **Stage 0a, item 1 of 4.** `MT5_ENABLED` stayed `False`; no MT5
> connection, no order, no config change, no restart. Working tree was
> clean at `0b30c67` before this item.

**Defect.** `paper/autopilot.py` `may_open()` checked `self.enabled`,
`config.TRADING_ENABLED` and `_experiment_halt()`, but not
`explorer.TRADING_HALT`. The two profiles are independent: the
experiment guard protects the strategy values, the explorer guard protects
profile attribution. A process whose explorer disk record and
`ALGOCORTEX_EXPLORER` flag disagreed (or where both profiles claimed to be
active) could therefore still open a paper position whose profile could not
be established.

**Change.** Added `_explorer_halt()` beside `_experiment_halt()`: it imports
`explorer` lazily and defensively, returns `explorer.halt_reason()`, and
returns `None` if the import fails so a broken guard cannot take the engine
down. `may_open()` now checks the explorer halt immediately after the
experiment halt and refuses with the halt text.

**Files.** `paper/autopilot.py`, `tests/test_autopilot.py`.

**Test that can fail.** `tests/test_autopilot.py` now sets
`explorer.TRADING_HALT` to a simulated disagreement, asserts
`may_open()` returns `False` with `TRADING HALTED` in the reason, restores
the global, then asserts `may_open()` is permitted again. On the old code
the first assertion fails because the explorer halt was never read.

**Result.** `python tests/test_autopilot.py` -> 92 passed, 0 failed.
`python tests/test_experiment_restart.py` -> 45 passed, 0 failed (no
regression in the experiment halt).

**Commit.** `git log --grep='S0-3'`.

---

## 0zb. Stage 0a item 2 - S0-7: manual orders are tagged `origin="manual"`

> **Stage 0a, item 2 of 4.** `MT5_ENABLED` stayed `False`; no MT5
> connection, no order, no config change, no restart.

**Defect.** `execution/paper_backend.py` `place()` called
`broker.open_position(...)` without an `origin`, so every dashboard/order-path
fill inherited the broker's default `origin="bot"`. `core.manual` already
tagged its own fills `manual`, but the order path did not. A manual trade was
therefore counted as evidence about the strategy for its whole life,
including after it closed.

**Change.** `PaperBackend.place()` now passes `origin="manual"`. The broker
carries `origin` into `to_dict()` and into the closed record, so the tag
survives the close. No change to the sample rule was needed:
`paper.metrics.in_sample()` already requires `origin == bot` and treats an
untagged record as bot (historical records keep counting).

**Why the paper path specifically.** The scanner and autopilot call
`paper.broker` directly and never route through the execution selector. Every
order that reaches `PaperBackend` comes from the dashboard's order endpoint,
i.e. a person.

**Files.** `execution/paper_backend.py`, new `tests/test_manual_origin.py`.

**Test that can fail.** `tests/test_manual_origin.py` drives the real
`PaperBackend.place()` against an in-memory broker with an injected quote,
asserts the open position is `manual`, closes it, asserts the closed record
inherits `manual`, and asserts `metrics.in_sample` excludes it while a
bot-opened control still counts and an untagged record still counts as bot.
On the old code the first origin assertion fails (`bot`).

**Result.** `python tests/test_manual_origin.py` -> 9 passed, 0 failed.
`python tests/test_autopilot.py` -> 92 passed, 0 failed.

**Pre-existing failure confirmed, not caused here.** `python
tests/test_execution.py` reports 197 passed, 1 failed: "every paper position
key is present in the mt5 shape", missing `origin`, `profile`, `version`,
`setup_id`, etc. The same run at `0b30c67` in a detached worktree produced
197 passed, 1 failed with the same list. Filling those keys requires the
broker-to-intent mapping (S0-5), because an MT5 position's origin cannot be
inferred from its magic: the dashboard sets `MT5_MAGIC` on manual orders too.

**Commit.** `git log --grep='S0-7'`.

---

## 0zc. Stage 0a item 3 - S0-4: send-site guards, pre-send report, unresolved-order halt

> **Stage 0a, item 3 of 4.** `MT5_ENABLED` stayed `False`. No MT5
> connection was opened, no order was sent, no config value was changed,
> no process was restarted. Every drill here runs against an in-process
> fake binding; nothing reaches a terminal, a broker or a network.

Five guards, all at the point where the order leaves this process.

**(a) The take profit is mandatory on the MT5 path.** `_validate` now
refuses a request with no take profit (`NO_TAKE_PROFIT`) and a target on
the losing side (`TAKE_PROFIT_WRONG_SIDE`), checked against the same
reference the entry uses (ask for BUY, bid for SELL). The rationale is
that the broker must hold the whole exit, so the position stays
protected if this process dies, sleeps or loses the terminal. A target
managed only by this process is not protection.

**(b) `TRADING_ENABLED` is checked inside the backend.** `_place` checks
it before building anything, and `_send` re-reads it immediately before
every attempt, so disarming during a requote retry stops the next one.
Entries only: a close is never blocked by the kill switch, because
reducing exposure must always be allowed.

**(c) The demo proof is re-read before every `order_send`.**
`execution/mt5_account.verify_demo_at_send()` is a separate name from
`demo_account()` so the call site is explicit. `_send` calls it before
each attempt, including retries; `_close` calls it before the close send.
A REAL account or `account_info() is None` produces **zero** sends: the
proof re-reads the account rather than trusting the proof obtained when
the request was built. The backend also refuses at `_place` when the
proof fails, and the drills patch the proof to prove the caller is the
backend and that nothing is sent.

**(d) An intent row exists before the send, and an ambiguous send is
never resent.** `execution/intents.py` writes `order_intent` through the
existing append-only audit journal, before the first `order_send`. An
ambiguous result - a timeout, a lost connection, an exception, `None`, or
an acknowledged order that never appears - is marked `order_unknown`,
reconciled against open positions and entry deals, and:

  * exactly one match: adopted as filled, `order_resolved`, no halt;
  * zero or more than one: `ORDER_INTENT_UNRESOLVED`, new entries halted;
  * a close whose position is still open: `CLOSE_INTENT_UNRESOLVED`.

No ambiguous attempt is ever retried. The halt is process-local; a
restart clears it. That is deliberate for Stage 0a (one manual round
trip) and is the reason durable reconciliation remains Stage 0b: the
UNKNOWN intent stays in the journal for the operator.

**(e) The pre-send report and its refusals.** `build_market_request` now
returns `(payload, report)`. Before sending, `_pre_send_report` reads the
broker's own symbol and account snapshot and records a `pre_send_report`
event: symbol, contract size, leverage, margin mode, volume
min/step/max, stops level, freeze level, spread in points and pips,
`order_calc_margin` and free margin. It refuses on an unmeasurable spread
(`SPREAD_UNKNOWN`), a spread above the asset-class ceiling
(`SPREAD_TOO_WIDE`), a stop or target inside the broker's stops/freeze
level (`STOPS_LEVEL`/`STOPS_FROZEN`), an unknown margin
(`MARGIN_UNKNOWN`) or insufficient margin (`MARGIN_INSUFFICIENT`). A 5%
margin buffer must remain unused after the order.

**Files.** `execution/intents.py` (new), `execution/mt5_backend.py`,
`execution/mt5_account.py`, `tests/test_execution.py`, new
`tests/test_stage0a_mt5.py`.

**Tests that can fail.** `tests/test_stage0a_mt5.py` is the S0-4 drill
file: missing/wrong-side take profit, `TRADING_ENABLED=False`, REAL and
`account_info()=None`, a proof that fails at send time, a proof that
fails only on a retry (one send, not two), a close with a failed proof,
the intent row present at the moment `order_send` runs, timeout/exception/
`None` ambiguity (exactly one send, UNKNOWN, halt), reconcile-to-position
and reconcile-to-deal adoption, two candidates treated as ambiguous,
spread/margin/stops refusals with zero sends, and the pre-send report
fields. On the old code the take-profit drill fills, the kill-switch
drill sends, and the ambiguity drills either resend or report a plain
failure instead of UNKNOWN + halt.

`tests/test_execution.py` gained the explicit take-profit refusals
(missing, wrong side, `NO_TAKE_PROFIT` code) and every success path that
now requires a target carries one.

**Result.** `python tests/test_stage0a_mt5.py` -> **81 passed, 0 failed**.
`python tests/test_execution.py` -> **203 passed, 1 failed**. The single
failure is the pre-existing "every paper position key is present in the
mt5 shape" (missing `origin`, `profile`, `version`, `setup_id`, ...);
the same failure was confirmed at `0b30c67` in a detached worktree
(197 passed, 1 failed, same list). Filling those keys needs the
broker-to-intent mapping in S0-5, which cannot infer origin from magic
because the dashboard sets `MT5_MAGIC` on manual orders too.

**Commit.** `git log --grep='S0-4'`.

---

## 0zd. Stage 0a item 4 - magic 20260001 and the `AC:<8 hex>` identity tag

> **Stage 0a, item 4 of 4.** `MT5_ENABLED` stayed `False`. No MT5
> connection, no order, no config value changed, no restart.

**Defect.** The MT5 payload carried `config.MT5_MAGIC` unchecked, so a
config edit could change the magic and quietly break `close_all`, which
scopes itself by that number. The comment was the caller's text only, so
an order could not be tied back to the setup/attempt that produced it
from the broker's own history.

**Change.** In `execution/mt5_backend.py`:

  * `MT5_MAGIC_EXPECTED = 20260001`. `_check_magic()` refuses to build a
    request when `config.MT5_MAGIC` differs, with code
    `MAGIC_MISMATCH`. Both `build_market_request` and
    `build_close_request` call it.
  * `_identity_tag(request)` returns `AC:<8 hex>`, the first eight hex
    digits of a SHA-256 over the order identity. The idempotency key is
    used when present; otherwise `CANONICAL|DIRECTION|LOTS`. The same
    attempt therefore always has the same tag.
  * `_order_comment(request)` puts the tag first and the human comment
    after it, within MT5's 31-character limit, so truncation can only cut
    the human part. A caller-supplied comment no longer replaces the
    tag; it follows it.

The wire payload now carries `magic == 20260001` and a comment matching
`^AC:[0-9a-f]{8}( .*)?$`.

**Files.** `execution/mt5_backend.py`, `tests/test_stage0a_mt5.py`.

**Tests that can fail.** In `tests/test_stage0a_mt5.py` section 9: the
shipped magic equals `20260001` and the constant; the wire magic is the
same; the comment matches the tag regex and stays within 31 characters;
the same identity key gives the same tag and a different key gives a
different one; an order with no key still gets a deterministic tag; a
200-character human comment is truncated while the tag survives; and a
drifted `config.MT5_MAGIC` is refused with zero sends. On the old code the
comment carried no `AC:` tag and a drifted magic would have been sent.

**Result.** `python tests/test_stage0a_mt5.py` -> **95 passed, 0 failed**.
`python tests/test_execution.py` -> 203 passed, 1 failed, the same
pre-existing MT5-shape failure recorded in 0zc (S0-5 scope).

**Commit.** `git log --grep='magic+tag'`.
