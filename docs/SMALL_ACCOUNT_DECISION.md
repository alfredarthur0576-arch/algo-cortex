# Small-account decision record (2026-12-17)

Owner decision following the small-account readiness study
(read-only report, 2026-12-17):

1. **The study is accepted.** At the lane's actual stop
   distances, a **$30 standard account is not viable** for the
   current lane: the mean XAUUSDz stop risk at minimum lot
   ($24.65) is 82% of the balance, `MAX_STOP_RISK` (40% of real
   balance) refuses every such order, and one stop-out leaves
   ~$5 — less than the $7.36 margin a replacement position
   needs. $100 is marginal (one stop-out = −25%, DD-guard
   pause); $500 is the smallest size at which the current
   rules remain arithmetically sane (mean stop ≈ 4.9%).

2. **If a second demo account is created, it will be a
   Standard demo with $2,000** (the design/virtual basis),
   running a **distinct entry variant as a live A/B
   challenger** — built ONLY after the entry-quality shadow
   lab report is reviewed and the owner approves. It is not
   built now. The main $676k demo run stays untouched to
   protect its evidence either way.

3. **Evidence note:** R outcomes are lot-size invariant (same
   entry, stops and targets in ATR/R terms at any balance),
   while small-account dollar P&L is dominated by lot quantum
   and cost drag as a share of balance. Small-account dollar
   P&L is therefore **not evidence about the main run's
   strategy**, and main-run evidence does not transfer to a
   small account's survival arithmetic. Any second instance
   is a separate evidence stream under its own preregistration.

4. **Robustness work accompanying this decision** (no
   strategy/risk/exit changes): symbol specs sourced from
   `symbol_info` via one cache (config fallback with a loud
   warning); magic number single-sourced from config; broker
   server+login pinned on the main instance
   (`MT5_EXPECTED_SERVER` / `MT5_EXPECTED_LOGIN`) so the demo
   proof fails closed on any other account, with the ledger's
   existing login/server binding unchanged.
