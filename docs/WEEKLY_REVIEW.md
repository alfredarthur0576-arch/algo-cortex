# Weekly Review Template (Forward Test, Item 4/5)

Generated weekly by:

```
python tools/forward_test_review.py
```

Writes `reports/forward_test_weekly_<ISO-year>-W<week>.md`
(local artifact under the gitignored `reports/`). Run it
every week during the forward test, read it against the
verdict lines in `docs/FORWARD_TEST.md`, and keep the files
as the test's evidence trail.

## Sections (in generated order)

1. **Verdict so far** — MATCHES / FAILS / INCONCLUSIVE per
   the preregistered lines (protocol is the authority;
   the tool only counts).
2. **Live vs backtest** — pooled + per-symbol live PF /
   win rate / avgR for the frozen tag, the registered
   backtest range, and the shadow 1%-risk curve.
3. **Slippage (7d)** — orders tracked, avg adverse vs avg
   modelled spread (the backtest cost assumption), worst fill.
4. **Reluctance meter (7d)** — signals / opened / blocked,
   today + week.
5. **Analysis journal** — rows logged, horizons filled
   (1/3/7d), A/B/C grade counts with filled 7d n.
6. **Outages (heartbeat log, 7d)** — incident starts and
   closed durations by kind: `mig_scanner` (MiG down or
   stalled), `mt5_sync` (MT5 unreachable / RED sync),
   `internet_or_healthchecks` (ping delivery failed).
   Source: `data/reliability/outages.jsonl`, written by the
   monitor thread on every transition. After 4–6 weeks the
   by-kind totals are the data behind the VPS decision:
   frequent mig_scanner/internet incidents argue for the
   VPS; clean logs argue the home setup is sufficient.
7. **Missed/blocked signals by gate (7d)** — which gates
   refused the most signals this week, with counts.
8. **Fill-time deviation from the backtest midnight fill** —
   fill count, median fill UTC hour, share of fills outside
   the 00:00–00:59 UTC window. The backtest fills at the
   next D1 open (00:00); live entries wait for the session
   gate (typically the 08:00 London open for gold). This
   section sizes that known deviation; its price cost is
   in the slippage section.
9. **Guard / anomalies** — drawdown tier, alert-channel
   configuration, monitor health, and the clock note
   (clock starts at owner arm; pre-arm rows under the tag
   are counted, not hidden).

## Cadence

Generate every Monday (or any fixed weekly slot), skim
sections 1/6/9 for anomalies daily-worthy of attention,
and record any protocol-relevant event (arm, resume,
breach, config change) in `docs/TRIAL_LOG.md` the same day.
