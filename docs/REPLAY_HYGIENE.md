# Replay hygiene rule (2026-12-17, owner instruction)

Mechanical validity rule for every hypothetical/shadow outcome
computed from stored bars, written before the next analysis
run. An outcome is marked **INVALID** and excluded from every
statistic (shown separately with its reason) if any of:

1. **Over-stop loss:** net loss exceeds 1.1x the planned stop
   risk (initial stop distance x contract x lots, before
   costs). Legitimate gap-through-stop fills can exceed the
   stop modestly; beyond 1.1x the simulated fill is not
   credible as a stop execution.
2. **Stale decision inputs:** the bar that defines the
   decision (e.g. the H1 bar for its close) is absent from
   the candle store at backfill time, so entry price/ATR do
   not correspond to that close.
3. **Store-gap path:** the first path bar starts more than
   2 bar-spans after the entry time, or the exit relies on
   bars past the store frontier (path truncated by missing
   data rather than by the exit rule).

Invalid outcomes are never deleted: they stay in the log,
are listed separately with the reason, and are excluded from
means, CIs, win rates and counts. The −$58.15 artefact for
the 2026-12-16 17:00 close (frozen inputs after the host
slept; candle store has no bars that evening) is the type
case: rules 2 and 3 both fire.
