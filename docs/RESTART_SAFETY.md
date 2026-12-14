# Restart-safe Practice Mode management — DESIGN (not built)

Status: **proposal only**, awaiting owner approval to build
(asked 2026-12-14). Until built, the operational rule is:
**restarts/deployments only when flat** (no open practice
positions), batched, and outside H1 entry windows — see
CHANGELOG 2026-12-14. No H1 decisions may be lost to a
mid-day restart.

## Problem (observed live 2026-12-14)

The route's flat-start preflight refuses START while any
bot-owned position is open, and the first-order hold also
blocks it. A restart therefore disarms the route until the
position exits at the broker; meanwhile the practice
manager (BE/trail/fast-basket) does not run — the position
is protected only by its broker SL/TP. Manager peaks
(ExitManager basket/single) are in-memory and would reset.

## Proposed design (Option A: guarded resume)

1. **Config gate** (default OFF until approved):
   `PRACTICE_RESUME_WITH_OPEN_POSITIONS = False`.
2. **Resume preflight** (`route.start_resume()`, separate
   from start()): all normal preflight checks EXCEPT
   "Startup flat", replaced by:
   - every open bot-magic position's ticket exists in
     ledger `opened` with `strategy_version="practice"`;
   - each such position carries broker SL > 0 and TP > 0
     and (best-effort) matches ledger stop/target within
     rounding — a trailed stop counts as valid (profit-
     direction of the original; backend modify history is
     the audit);
   - no bot pending orders; no bot position absent from
     the ledger (unexpected → refuse, keep flat-start);
   - first order confirmed OR the open position IS the
     held first order and the resume action itself carries
     the confirmation phrase (same deliberate operator act);
   - ledger not halted; demo verified; fresh reconcile.
3. **On resume**: armed=True, armed-lock written, audit
   `route_resumed` with ticket list. Scanner practice
   manager rehydrates: per-ticket BE/trail state from
   `data/practice_positions.json` (persisted today);
   ExitManager peaks seeded at current net per position/
   basket (peaks cannot be reconstructed — giveback is
   measured from resume forward; documented on every
   resumed position's audit trail).
4. **Failsafes**: any check fails → refuse resume (flat-
   start rules unchanged otherwise); resume never sends
   orders itself; first new entry still goes through every
   lane + route gate.

## Alternatives considered

- **B: close-on-shutdown.** Rejected: loses live trades on
  every deploy; owner trades are meant to persist.
- **C: status quo flat-start + batching.** Works today;
  chosen until/unless A is approved. Cost: deploys wait
  for flat moments (positions can live for days).

## Build/test plan if approved

Fake-terminal tests: resume passes with ledger-matched
practice position + confirmed hold; refuses unmatched
ticket, missing SL/TP, unconfirmed first order, pending
orders; manager continues BE/trail after resume; peaks
seed correctly; normal flat START unchanged. Then deploy
in a flat batch like every other change.
