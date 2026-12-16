# Standing rules for all work on MiG (ALgO-CORTEX)

Owner instruction, saved 2026-12-16 (Prompt 0). Obey in every task.

1. Demo only. LIVE_TRADING=False. Practice lanes are strategy tags on the Exness MT5 DEMO account; nothing is real money.
2. Never change live strategy parameters, risk settings, caps, or exit rules without explicit owner approval. Shadow first, evidence later.
3. Never restart, deploy, arm, disarm or clear a halt while any practice position is open. Deploy only while flat, between H1 decisions, and tell the owner before the next H1 close.
4. Preregister rules, thresholds and keep-rules in docs/ with a date BEFORE looking at any results. Do not tune on data that is later used as evidence; keep a ledger of development, holdout and used periods.
5. Net P&L comes only from MT5 deal fields (profit + commission + swap + fee, signed). Never zero-fill missing data; flag it. Report gross, spread, commission, swap and slippage separately.
6. Always report: what changed, files, tests run, current sample counts, what is uncertain. Say "not enough evidence" when it is true. Never describe a small sample as a finding.
7. Every position gets a broker-side stop. Never remove or widen a stop.
8. Stage code changes, show the diff and tests before deploying anything that touches the live path.
