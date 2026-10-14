# HANDOFF — ALgO-CORTEX paper trading

Written 2026-10-14 ~02:00 UTC, before the 08:00–12:00 UTC observation window.
Paper only. `MT5_ENABLED=False`, `ALLOW_LIVE_ACCOUNT=False`, broker routing disabled.

---

## 1. THE ACTIVE EXPERIMENT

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
| `data/paper_account.json` | `95373831FB7A` | 10,172.79 | 0 | 9 |

**This hash moves on every legitimate restart** — the ticket counter advances.
Compare the balance and position counts, not the hash alone.

### An incident worth knowing about

`tests/test_sample_wall.py` initially overwrote the live account file: balance
10,172.79 → 10,000.00, trade history 9 → 0. Cause: `persistence.state_path()`
resolves `config.DATA_DIR` **at call time**, so `os.chdir` into a temp directory
does nothing. Restored from `backup_prerestart_20261014_013418/paper_account.json`
and verified against the running engine. The test now redirects `config.DATA_DIR`.

**Any test that constructs a broker must redirect `config.DATA_DIR`.** Chdir is
not sufficient.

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