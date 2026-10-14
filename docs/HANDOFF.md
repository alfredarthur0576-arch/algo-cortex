# HANDOFF — ALgO-CORTEX paper trading

Written 2026-10-14 ~02:00 UTC, before the 08:00–12:00 UTC observation window.
Paper only. `MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, broker routing disabled.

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