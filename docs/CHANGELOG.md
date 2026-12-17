# Live logic changelog

Every live logic change gets a version tag, date and reason
here. The current tag is `config.LIVE_LOGIC_VERSION`; strategy
version tags (`config.STRATEGY_VERSION_TAG`) are separate and
stamp trades/signals.

## 2026-12-17 — hourly lane own daily cap 10 -> 17 (owner-approved)

Dated amendment, recorded 2026-12-17T09:19:16Z, BEFORE the
change is deployed (deploy staged, awaiting owner approval
of the diff). Reason: on 2026-12-16 the cap of 10 bound and
refused entries from 13:45 to 15:30 (the NY overlap),
truncating the sample at gold's most active hours. Old
value: PRACTICE_MAX_DAILY_TRADES = 10. New value: 17.
Unchanged: 1-new-per-clock-hour limit, 3 combined open
positions, $40 shared open-risk cap, -$25 shared daily loss
stop, all stops/exit rules, LIVE_ENABLED=False for v2.
Closed lane trades at the moment of this amendment: 15.
The checkpoint splits results before/after this timestamp
(in addition to the shared-cap split of 2026-12-17T09:12:35Z).
Truncation record (from the decision-level shadow log):
2026-12-16 cap-refused H1 decisions with valid inputs were
the 14:00, 15:00 and 16:00 closes (all BEARISH; hypothetical
X0 outcomes +$0.93 GIVEBACK, +$9.86 HARD8, +$1.93 managed SL
— all in the NY-overlap window). Later evening closes that
day have no valid bar inputs (host asleep; candle store gap)
and are excluded, not counted as refusals.

## 2026-12-17 — shared daily trade cap 10 -> 17 (owner-approved)

Dated amendment, recorded 2026-12-17T09:12:35Z, BEFORE the
change is deployed. Reason: owner instruction to raise the
shared (hourly + v2 combined) daily trade cap. Old value:
PRACTICE_SHARED_MAX_DAILY_TRADES = 10. New value: 17.
Nothing else changes: hourly 1-new-per-clock-hour limit,
hourly lane's own daily cap, 3 combined open positions,
$40 (2%) shared open-risk cap, -$25 shared daily loss stop,
all stops and exit rules, v2 LIVE_ENABLED=False.

Binding analysis (from logs, at amendment time): practice
openings per UTC day were Dec-14: 3, Dec-15: 3, Dec-16: 10,
Dec-17: 1 (so far). The old cap of 10 actually bound on
exactly one day (2026-12-16, reached at the 13:00 entry;
8 shared-cap refusals logged 13:45-15:30 that afternoon).
Closed lane trades at the moment of this amendment: 15.
Note the hourly lane's own daily cap
(PRACTICE_MAX_DAILY_TRADES = 10) is unchanged by this
amendment, so the hourly lane's effective daily maximum
remains 10 until/unless the owner separately approves
raising it; the shared cap of 17 binds only the combined
envelope (relevant once/if v2 goes live, and as headroom).

Reporting: the 30-trade checkpoint will report results
split into "before" and "after" this change (split at the
amendment timestamp 2026-12-17T09:12:35Z), and the daily
report adds trades-today / cap / daily-loss-stop pause
counts.

## 2026-12-16 — v2 detector fix + housekeeping (practice-8-v2detectorfix)

Audit find (Prompt 1): observe_practice_v2 never evaluated live
since the v2 build (12ffe38) - nested _closed/_no shadowed the
module functions and recursed (TypeError swallowed by analysis).
Fix: capture module helpers, bar_time on every return path.
No silent failures in the v2/shadow path: analysis + scanner
exceptions now log traceback rows (decision=error) counted by
the flip gate's zero-errors condition (was blind); silent-
failure watchdog (>2h zero M5 evaluations while open/armed/
connected -> banner + alert); reliability practice_v2_shadow
status (last evaluated bar, bars today, unique, errors).
Evidence start = this fix's deployment time (data/
v2_evidence_start.json); no shadow evidence exists before it.
Replay parity: the 60-day replay (632 signals) ran on a
pre-port prototype in an ad-hoc script (not retained); the
repo detector crashed on every call until this fix. Post-fix
wrapper-vs-direct parity on 486 sampled bars: 0 diffs.
Housekeeping: owner_close tagging (676231827/676256123/
676256505, owner-confirmed terminal closes 02:24:22Z; deal
nets -14.01/-5.13/-4.59) excluded from lane stats, kept in
trade review + account P&L; owner_close first-class bucket in
checkpoint; averaging-down flag (alert/banner only, combined
risk + emergency-stop state, weekly-review file); coverage
dedupe opened-wins + superseded (2026-12-16 04:00 bar);
planned-pause epochs corrected to 04:10/10:00Z. Hourly lane
code paths untouched (golden fixture + suites). Tests:
test_v2_detector_fix 19/19, risk_guard 15/15, practice_v2
14/14, v2_gate 5/5, v2_statistics 7/7, practice 61/61,
shared_caps 5/5; autopilot 267/268 + execution 203/204
(pre-existing failures only, verified at HEAD).

## 2026-12-16 — risk guard phase 1 (practice-7-riskguard)

Owner instruction after the 02:24:22 incident. Stop protection
and risk visibility ONLY - no strategy, signal or exit-rule
changes. New execution/risk_guard.py:
(1) emergency stop sweep over ALL account positions (any magic,
manual 0 included): a position with no broker SL gets one at
1.5xATR14(H1) from current price via backend modify_stop
(profit-direction only, never widened/removed, demo-proved,
read-back verified); positioned-with-stop untouched; every
action audit-logged (risk_guard_emergency_stop) + Telegram
alert attempted + dashboard banner (sync-status
risk_guard_banner, 1h) + pill. Scanner sweep runs each armed
pass before the exit managers; ATR from analysis H1 block,
history fallback per symbol.
(2) post-fill verification in MT5Backend (_post_fill_guard,
both confirmed and reconciled fills): broker SL+TP read back;
one SLTP retry preserving held legs; unverifiable -> position
closed immediately (post_fill_closed audit + alert), fill not
reported kept.
(3) per-order risk card (route.open): stop distance $, risk $
and % of $2,000 virtual, combined open risk incl. proposed,
shared-cap room; audit-logged (risk_card) with every order,
attached to route_filled + return, last card in sync-status.
(4) hard per-trade max loss: stop risk > 1.5% of $2,000 virtual
($30.00) refused MAX_STOP_RISK_VIRTUAL (gate_policy SAFETY)
with exact reason; binds counted persistently
(data/risk_guard_state.json) + audited (risk_guard_refused).
Today's 5 MiG orders ($23.70-$25.69) all pass; none refused.
Tests: test_risk_guard 15/15 (fake broker: magic-0 covered,
stopped positions untouched, cap boundary $30.00/$30.01,
post-fill repair/keep/close). Neighbours: mt5_modify 4/4,
practice 61/61, autopilot 267/268 (1 pre-existing scanner
source-scan failure at HEAD: mt5_account string from the
Dec-15 watchdog import), execution 203/204 (1 pre-existing
paper/mt5 position-shape key failure; neither shape touched).
Phase 2 items explicitly NOT built (weekly equity caps, loss
streak pause, news/weekend carry rules).

## 2026-12-16 — amendment (3) safety floor + extended replay (exploratory)

Dated amendment in PRACTICE_V2.md BEFORE live shadow
results (0 logged): ACTIVE also requires selected
variant shadow net avgR after costs >= 0 with day-cluster
CI reported; motivated by the used 60d replay (both
variants negative). Gate wired in scanner (floor blocks
flip; daily report states floor status + X/20 + Y/20).
Extended replay (used period, no parameter changes):
632 signals / 494 eligible over 45 days, 277 hour-clusters;
costs applied ($0.11 commission + 20pt spread):
plain M15 avgR -0.200 CI[-0.379,0.005], H1 -0.130
CI[-0.365,0.150]; machinery M15 -0.186, H1 -0.128 -
backet machinery does not rescue expectancy here.
Splits: BUY -0.372 CI[-0.659,-0.005], SELL +0.235
CI[-0.183,0.689]; ATR40-80 +0.177 (CI spans 0); every
trigger/variant CI includes 0 except pullback-M15.
Live shadow rate check pending first full London+NY
session (replay: 8.2 eligible/day).

## 2026-12-16 — planned internet pause accounting (2026-12-16 04:10–10:00 UTC)

Owner data bundle off 04:10–10:00 UTC today (Africa/Accra
= UTC); PC stays on, MT5 will disconnect. Recorded in
data/reliability/outages.jsonl as kind
planned_internet_pause (start/end rows) and in coverage:
planned closes excluded from expected/missed, missed-
decision rows inside the window labelled planned_pause
with alerts suppressed (staged scanner change - deploys
only after owner resume confirmation, flat only). Shadow
sample excludes the window. 04:06 read-only position
check scheduled (aut_27cade089001rWplMQkaca63nR) so the
owner can close by hand before cutting data. Nothing
deployed in the 03:30→resume window; route state left
exactly as found (ARMED, flat at staging time).

## 2026-12-16 — safety-floor gate + detector heartbeat deployed flat

Scanner gate now computes shadow_resolved/shadow_net_avg_r
from logged shadow outcomes (costs incl.) instead of
never-set fields; flip requires >=20 unique + >=20
resolved + net avgR>=0 (day-cluster CI reported) +
invariants + zero errors. Fixture proof test_v2_gate
5/5 BEFORE deploy (negative floor blocks, short counts
block, zero never flips, all-pass opens, errors block).
Hourly detector heartbeat aggregates (M5 evaluated,
triggers, removals, eligible, last bar) to the decision
log - hourly roll-ups only. Deployed flat 02:24Z (waited
for positions to close; never restarted with open
positions), preflight + re-arm, sync green, flat.
Hypothesis H-2026-12-16-SELL registered untested.
Coverage to deploy: overnight only, 0 London/NY bars;
live-vs-replay diagnosis pending first full session.

## 2026-12-16 — cost reconciliation + stricter auto-enable + exploratory replay

Raw deal fields (675588711/669316629/675426744) confirm:
entry commission -$0.11, exit $0, swap/fee $0; signed sums
+$1.03/+$1.44/+$7.92 vs stored exit-only nets $1.14/$1.55/
$8.03. Past checkpoint nets excluded commission
($0.11/trade). Checkpoint PRIMARY net is now deal-derived
signed sum (profit+commission+swap+fee over ALL deals);
gross = profit_sum + spread once; missing data flagged,
never zero-filled. Regression fixture from ticket
675588711 fails on sign flip/double-count. Auto-enable
amendment (dated, before results): >=20 UNIQUE eligible
IDs + >=20 resolved + invariants + zero errors; zero
signals never qualifies. Exploratory 60d M5 replay
(11,558 bars, past-only percentiles): 632 signals
(10.5/day; 494 eligible = 8.2/day >> assumed 2/day),
pullback 318 / sweep 270 / breakout 44; filters removed
minute0 28, spike 81, dead 16, break 13 (triggered bars).
Outcomes (24h M5 path): M15 variant avgR -0.189
(SL359/TP133), H1 variant -0.125 (SL318/TP131) - both
negative here; NO detector change made from this.
Replay period marked used/excluded from promotion.

## 2026-12-16 — addendum build: measured commission, cost stack, paired/Holm/bootstrap/power, shadow-every-eligible

Route untouched (ARMED, green throughout; deploy flat
00:32Z between H1 closes, re-armed). (1) Dated amendment
in docs/PRACTICE_V2.md BEFORE any shadow results (none
logged yet): primary = paired ΔR on identical signals;
family {2 variants x 3 triggers x grades B/A} Holm α=.05;
day-cluster bootstrap 5000 seed 20261216; promotion
ΔR=0.10R (~$2.60 at $26 stop), also report 0.05R; σ from
measured paired diffs only. (2) Commission CORRECTED
from MT5 deal history: XAUUSDz −$0.11 per 0.01 entry
(all 14 sampled deals), $0 exit, swap $0 = $11/lot
(config was $0 - past nets excluded $0.11/trade;
checkpoint now recomputes net-after-actual-commission
and gross with flagged missing inputs, never zero-fill,
spread added back exactly once). (3) Every eligible v2
signal now logged with live_blocked/blocking_cap +
stable signal_id + config_snapshot; duplicate detection
in decision log. (4) "v2 LIVE" relabelled "v2 ACTIVE
(demo account, not real money)" (banner + flip message).
Power at measured σ scenarios: hourly R sd (n=6, all
wins - understates) 0.098; planning σ 0.3/0.5/0.8 ->
n(0.10R)=71/196/502, n(0.05R)=283/784/2008; at 2 sig/day
= 7/20/50 wks (0.10R) - shadow σ replaces scenarios once
paired data exists. Shadow so far: 0 signals.

## 2026-12-16 — split slippage labels + shared lane caps + v2-live banner

Display/limits only, no strategy change; deployed flat
between H1 closes, re-armed, sync green.
(1) Closed summaries now split: "giveback from peak $X
(designed rule)" vs "execution slippage vs trigger $Y
(cost; negative = favourable)" - live verified on
675588711 (giveback $0.64, exec slip $0.36). Checkpoint
records both fields per trade.
(2) Shared caps across hourly+v2 (execution/
practice_shared.py): max 3 open combined, shared daily
10, open-risk cap 2.0% of $2,000 virtual ($40), shared
daily loss -$25 - enforced in BOTH lanes before their
own caps; combined count/risk on dashboard (banner +
reliability practice_combined). Test: both lanes blocked
together at the same envelope.
(3) v2 live flip now persists data/practice_v2_live.json,
alerts once (Telegram when configured; dashboard banner
"v2 LIVE since <time>" + reason), and the flip message
carries signals/invariants/errors. Shadow so far: 0 rows
(0 signals logged since deploy - detector rarely
triggers; 2-day/30-signal gate unchanged).

## 2026-12-16 — net-after-costs reporting audit (reporting only, no live change)

Owner directive: judge on realised net after spread,
commission, swap, slippage; never gross; tiny samples
prove nothing; no rule changes without consistent
out-of-sample net improvement within existing risk rules.
Findings: MiG chat had no frequency/risk-seeking logic
(read-only reporter + gated manual orders) but its
report/week lines said bare "net" without stating costs;
checkpoint bucket slippage used ABSOLUTE values, which
mislabelled favourable fills as costs. Fixes (reporting
text + checkpoint math only; no strategy, gate, lot, SL/TP
or risk change; no deploy needed for the tool):
slippage convention trigger_net - actual_net everywhere
(positive=cost, negative=favourable); bucket rows now
show n, signed total/avg, abs avg (separate field),
favourable/unfavourable/zero counts, avg delay, avg
realised win, signed+abs % of avg win. Live giveback
bucket: signed +$0.11 total (avg $0.037, 2.75% of avg
win) vs abs avg $0.103 (7.67%) - the old absolute-only
number overstated cost by hiding the favourable fill.
MiG report/week wording now states net-after-costs +
tiny-sample caution. Current sample: 4 software closes
(1 favourable, 1 zero, 2 costs) - explicitly too small
for any conclusion. Evidence needed before any behaviour
change: >=30 closed per lane, walk-forward/OOS net
expectancy with realistic costs, drawdown within rules.

## 2026-12-15 — slippage measurement (tool only, no live change, no deploy)

Checkpoint gains per-trade software-close measurements
(trigger->fill delay, price/$/R slippage from audit
close_attempt -> route_close_any), per-bucket average
slippage as % of bucket average win, net-at-trigger-price
vs actual line, and an M1 broker-ratchet replay proposal
(stop at peak minus 30% giveback, BE floor, hard $8).
Live (n=5 closed hourly): delays 1.0-2.8s; giveback
slippage avg $0.10 = 7.7% of bucket avg win; hard-$8
$0.15 = 1.9%; net at trigger $12.32 vs actual $12.06
(software closes). Ratchet replay avg $2.82 vs actual
$2.91 (diff -$0.09/trade) - proposal only, not applied.
Daily automation prompt updated to include all of it.

## 2026-12-15 — exit transparency (display only)

Open MT5 positions now carry an exit-plan line by lane
(hourly: single arms +$2 / 30% giveback / hard $8, broker
TP/SL backstop; v2: scale-out +1R, BE, chandelier 2xATR,
6h time stop, backstop) in Workspace + Positions; chart
SL/TP labels read "SL backstop"/"TP backstop". Closed
rows state plain-words exit summaries (who: MiG vs broker,
rule, peak/closed/slippage for givebacks) in chart
overlay (audit-enriched) and Positions. Ticket 675588711
sequence: peak +$2.14, trigger <=70% of peak (net $1.35
at trigger), fill +$1.14 at 3702.585, slippage $1.00 vs
peak ($0.21 vs trigger net). Checkpoint now prints
average $ per exit bucket (daily automation runs it).
Deployed flat between H1 closes; re-armed, sync green.

## 2026-12-15 — practice-6-v2shadow (Practice v2 shadow-first, hourly unchanged)

Built per docs/PRACTICE_V2.md owner-confirmed amendments:
both stop variants shadowed on identical signals (live
variant = better by avg R, then stop-out share, then net);
minute-0 skip + daily-break guard (last 30m / first 15m,
session from tick/bar reality + measured schedule:
break ≈21:00–22:00 UTC); +$30/−$25 daily bounds on $2,000
virtual basis (+1.50%/−1.25%); shadow-first ≤2 trading
days or 30 signals with auto-enable only if invariants
held and zero errors. Hourly lane unchanged; v2 shadow
rows in practice_decisions.jsonl. Break-carry proposal
documented, not applied. MARKET CLOSED / REOPENS IN mm:ss
added to the banner line. Deployed flat 23:06Z between
H1 closes (waited for flat; prior position exited 23:01Z
+$1.14, broker SL/TP intact throughout - verified).
23:00 close correctly skipped with explicit 300s-window
reason (no silent skip). Tests: v2 invariants 14/14.
(Followed by the safeguards round below, previously
headed practice-5-safeguards.)

14:00 Dec14: signals bias NEUTRAL, view neutral; fallback
unavailable (D1 UPTREND vs H4 DOWNTREND conflict, regime
below SMA200) - clean neutral skip, lane reason recorded.
NOT a bug. 16:00 Dec14: detector reconstruction = READY
SELL (overall BEARISH, ATR 19.05), yet no place_attempt
exists. Root cause is the silent-skip class: reconcile()
returns a truthy ERROR snapshot (_failed) and the scanner
treated any truthy snapshot as healthy for the lane;
combined with the bare except around lane execution, a
reconcile/may_open failure at that bar left the stale
signals WAIT on every surface with no lane reason. Fix:
error/halted snapshots now become explicit missed
infrastructure decisions (log + alert, reconnect retry);
eligible-but-route-blocked finalises as route_gate.
Regression tests pin both behaviours.
Keep-awake: ES_CONTINUOUS|ES_SYSTEM_REQUIRED held while
armed (verified live), released on disarm; lid/manual
sleep still override (documented in code + dashboard).
Power check reads powercfg: sleep-after-AC=0 (Never) OK;
lid-close=Sleep -> dashboard + startup WARNING with exact
Windows steps (this host's Dec14 sleep was button/lid).
Wake detection: loop gap >300s logs host_asleep_gap +
alerts once; missed closes marked host asleep; 300s
window rule unchanged so no stale entries after wake.
Coverage today on Monitor (covered/expected + missed
reasons; Dec15 reads 1/20 - the sleep day). Startup now
prints .env status plainly (MISSING: Telegram OFF,
Healthchecks OFF, MT5 credential fallback OFF) + Monitor
env_status. Tests: safeguards 5/5.

## 2026-12-15 — practice-4-availability (availability audit fixes, logging only)

Audit of last 36 H1 closes (2026-12-14 08:00 -> 2026-12-15
19:00): covered 13/36 (36%): 3 opened (11:00/12:00/13:00
Dec14), 8 scanner-evaluated skips, 1 partial (20:00), 23
no-record hours. Root causes: (a) Windows sleep
2026-12-14 20:05Z -> 2026-12-15 18:59Z (button/lid) -
app down, MT5 terminal process survived but stale;
(b) MT5/network disconnect 15:05-15:58 Dec14 (WLAN/DNS
events) with scanner stalls, and a second mt5_sync flag
17:08 Dec14 that stayed open across the sleep (ended
19:02 Dec15 on wake); (c) 08:00 Dec14 close before the
08:26 restart. Route stayed ARMED per audit throughout.
Fixes (no strategy/rule change; deployed flat 19:26Z
between H1 closes, preflight + re-arm, sync green):
persistent per-H1 decision log
(data/practice_decisions.jsonl) incl. missed-infra rows;
scanner watchdog retries MT5 initialise every 60s when
the reconcile snapshot is missing (idempotent; demo
proof still at every send) and alerts once per missed
bar (Telegram when credentials exist; dashboard/Monitor
now); reluctance split rule vs infrastructure (only
rule counts toward 5%); uptime per day by kind from
outages.jsonl (Monitor + weekly review); labels fixed:
versions.strategy_version="practice" while active
(frozen tag in frozen_strategy_tag), heartbeat carries
practice decision+deadline, trace deadline_check never
null (persisted fallback data/practice_deadline.json).
Tag test: practice signals can never carry C3 tag.
NOTE: Dec15 mig_scanner uptime 2.06% is dominated by the
sleep incident left open in the log; decisive fix is
keeping the host awake (power settings), not code.

## 2026-12-14 — practice diagnostics round (measurement only, no live change)

Root-caused ticket 669316629 "position_modify did not
verify": XAUUSDz stops_level=0 / freeze_level=0 (measured
live); candidate distance at send ~1-2 price units in a
fast first minute (M1 13:00 bar 3711.608 high -> 3707.222
low); broker never applied the SL within the 3s verify
poll and the order_send retcode/comment is not logged
(backend ignores `sent`) - timing race at the candidate
level + observability bug, NOT stops/freeze distance.
Same SLTP path verified same-second at 12:00 on
669055648. Retry: manager re-attempts BE each pass by
design, but here the giveback close landed 0.2s after the
refusal and the candidate was crossed - retry window gone.
Proposals (not built): log sent retcode/comment + distance
at modify; batch for a flat deploy.
Checkpoint tool gained: per-trade records (entry spread
from audit, stops_level measured at report time, held
seconds, exit bucket, first-60s M1 path), held-time
distribution + <=60s/<=5min shares, stop-out share,
avg-loss>5x-win flag, and the M1 delayed-entry (0/1/2/5m)
what-if study. Live preliminary: 2/30 closed, both <60s,
BE/trail 1 + single giveback 1, stop-out share 50%, no
losses yet (flag N/A, break-even win rate undefined).
Delay study: identical resolved outcome at all delays
(n=1 resolved). No live logic changed; no restart taken.

## 2026-12-14 — practice-3-neutral-fallback (deadline check + neutral fallback)

Deployed flat before the 13:00 H1 close (no decision lost).
(1) Deadline guarantee: after ARMED + first-order
confirmed, each H1 decision either opens or finalises a
blocked outcome with exact reason+fix shown on the trace/
decision row AND alerted via reliability observe_block
(Telegram delivery dormant without .env credentials -
alert attempted/recorded, dashboard shows the reason).
Scanner deadline tracker (closes/opened/alerted) exposed
at /api/entry-trace practice_deadline_check. Observed:
12:00 close opened 669055648 (deadline limb (a) met at
close #1; exited BE stop +$2.50); 13:00 close opened
669316629 standard SELL, exited single trailing giveback
+$1.55. Tracker counted from this deploy: 1 close,
opened=True, status "met (position opened)". (2)
PRACTICE_NEUTRAL_FALLBACK=True (owner default ON): overall
neutral -> D1+H4 structure AND 200-day regime agreement
decides direction (logged entry_kind=fallback in trade
review with readings; disagreement skips with readings +
fix). (3) Trade-review excursion window now includes the
containing bar (sub-bar trades get MAE/MFE). Checkpoint
classifier now reads audit practice_action reasons
(manager closes carry no deal comment). Live checkpoint:
PRELIMINARY 2/30 closed, both wins (+$2.50 BE/trail,
+$1.55 single giveback); plain-simulation verdict on
resolved entries only (1 resolved: HELPING, preliminary).

## 2026-12-14 — owner_close of first practice trade; restart rules recorded

Owner decision: practice ticket 668847754 closed by owner
instruction (market close, practice trade), tagged
"owner_close" in trade review (excluded from the 30-trade
checkpoint; review row retained, exit captured net -$6.44
R -0.249). Closed via the guarded backend (route
close-any refused while disarmed - MT5 routing off);
demo proof enforced at send, retcode 10009. Owner's
dashboard CONFIRM FIRST ORDER press had not reached the
ledger (no audit event; route OFF), completed via the
same API with the exact phrase per owner's instruction in
this round. Route then STARTed: preflight ready, ARMED,
sync green, 0 positions.
OPERATIONAL RULES recorded: (1) RESTARTS MUST NOT HAPPEN
WITH OPEN PRACTICE POSITIONS (flat-start gate disarms the
route until flat - observed live today). (2) Batch
changes; no mid-day restarts - deploy only in flat
moments outside H1 entry windows so no H1 decisions are
lost.
Restart-safe resume design proposed in
docs/RESTART_SAFETY.md - NOT built, awaiting owner
approval (guarded resume: ledger-matched practice
positions only, broker SL/TP verified, hold confirmed,
peaks seeded at resume; flat-start unchanged otherwise).

## 2026-12-14 — practice follow-ups: per-H1 reluctance counting + checkpoint tool

No strategy changes. (1) Practice reluctance counting is
now once per H1 decision opportunity (DecisionCounter in
execution/practice_lane.py: finalises at fill or window
expiry, last refusal stage recorded), replacing per-3s-pass
observe_block calls. Gates: PRACTICE_NEUTRAL_BIAS /
PRACTICE_HOUR_CAP / PRACTICE_DAILY_CAP / PRACTICE_SPREAD /
PRACTICE_WEEKEND / PRACTICE_POSITION_CAP (+ ATR/route/
confirmation/detector), shown with % of opportunities in
Monitor and the daily report. NOTE: 2026-12-14's earlier
bucket was counted per-pass before this deploy. (2) New
tools/practice_checkpoint.py: 30-closed-trades checkpoint
(win rate, avg win/loss $, PF, avg R, exit shares by
broker SL/TP, single giveback, hard $8, basket $1/
trailing, BE/trail, weekend; net after costs; MAE/MFE
distribution; break-even win rate) plus same-entries plain
1.5x/2.0x simulation verdict (helping/hurting). Live run at
deploy: PRELIMINARY 0/30 closed. (3) Daily automation
practice-daily-report (aut_274489400001YTG7KC7CCjyf54)
now includes open practice P/L, next H1 decision time,
last decision reason incl. skips, checkpoint summary and
reluctance breakdown; read-only. DEPLOY INCIDENT: the
restart to deploy this counting was REFUSED by the route
flat-start preflight (practice ticket 668847754 open +
first-order hold pending) - safety gate working as
designed, no gate weakened. Route is OFF until the
position exits via broker SL/TP, the owner confirms the
first order in the dashboard, and START is pressed flat.
The position remains protected by its broker SL/TP.

## 2026-12-14 — practice-2-fastbasket-weekend (owner confirmed Practice Mode)

Owner confirmed Practice Mode with three changes,
deployed as practice-2-fastbasket-weekend:
(1) bias source overall (unchanged default, now locked
by confirmation); (2) adopted $250/40% basket rules
REPLACED by the preregistered fast-basket exit rule
scoped to practice tickets only (ExitManager called by
PracticeManager with lane mode fast_basket; global XAUUSD
mode stays trend so non-practice behaviour is untouched -
test-proven): basket 3+ closes at net >= $1.00/0.01 lot,
accepting $0.70/0.01 on fallback from peak; single arms
$2.00/0.01, 30% giveback close, hard $8.00/0.01; exactly
2 hold to SL/TP; never at a net loss. Broker BE+buffer
and 1.5xATR trailing stops kept. (3) Weekend rule: no
new practice entries at/after Friday 20:00 UTC; manager
flattens all practice positions at/after then.
PRACTICE_PARAMS_CONFIRMED=True. First practice order:
ticket 668847754 SELL 0.01 @3680.736 (11:00:01Z H1 close,
overall BEARISH, ATR14H1 17.382), broker SL 3706.563 /
TP 3645.725 verified by MT5 read-back; fill became the
ledger first order (held for dashboard CONFIRM FIRST
ORDER - no second entry until confirmed). Daily report
automation replaced: practice-daily-report
(aut_274364d770012LeWlH1GxLi1xC).

## 2026-12-14 — practice-1-gold-h1bias (C3 stopped; Practice Mode replaces it live)

OWNER DECISION: the frozen C3 forward test
(c3_donchian_goldbtc_fwd1) is STOPPED at 0 trades on
2026-12-14. donchian_c3 is disabled as the live auto entry
source by config.DONCHIAN_C3_ENABLED=False. The detector
code, config selection map and tag are retained untouched
(reversible); any future re-enable requires a config flip +
restart + a NEW tag/clock amendment per FORWARD_TEST.md
change control - the stopped test never resumes mid-clock.
New LIVE_LOGIC_VERSION = practice-1-gold-h1bias.

Practice Mode (gold only) is now the live auto opener,
tagged "practice" (excluded from all evidence): at each
H1 close, if the analysis bias (PRACTICE_BIAS_SOURCE=
"overall": analysis overall vote; both readings recorded)
is bullish/bearish, one fixed 0.01-lot XAUUSDz order in
that direction, broker stop 1.5xATR14(H1), target 2.0x,
entry window 300s after the H1 close, neutral skips.
Limits: max 3 open, max 1 new per UTC clock hour, max 10
per UTC day, fixed lot (no sizing up after losses, no
averaging into losers). Separate lane
(execution/practice_lane.py) calling route.open() so the
signals pipeline, its parity fixtures and the C3 path are
untouched; the checklist reward:risk >=1.5 strategy gate
does not run on this lane (owner parameters give 1.33).
Hard gates still run in full at the route/backend:
demo proof, mandatory broker stop+target, ledger daily
loss cap (4%)/halt/kill, DD guard, MAX_STOP_RISK, spread
ceiling (metals 6.0 pips, backend re-checks at send).
Adopted-style management (execution/practice_manager.py):
BE+buffer $2.50 broker stop, 1.5xATR(H1) profit-direction
trailing, basket target $250 + 30% trailing, 40% floor.
Trade review captures entries (tag practice) and exits
via reliability on_closed. PRACTICE_PARAMS_CONFIRMED=
False holds every send until the owner confirms the
parameters (pre-first-order hold, item 7). Dashboard:
"Active entry source: Practice Mode (gold)" in the Why
panel + banner line; /api/entry-trace carries practice
gates in lane order and the disabled-C3 gate for BTC.

## 2026-12-14 — status clarity (deployed under forward-test-6-chat-shortforms)

Display/text only; no entry/exit logic, gate, tag or clock
changed, so LIVE_LOGIC_VERSION is unchanged. This restart is
the first time the -6 version string runs live (the short-form
build was proven under the -5 label before its bump).
(1) MiG snapshot gained an `mt5_route` block (armed, send-ready
+ reason, per-symbol strategy, last signals, MT5 open/bot
positions, strategy tag + logic version) and an explicit
`paper_engine` block; legacy paper fields kept for chat/tests.
Heartbeat now answers for the armed route: fresh scan +
send-ready is GREEN ("MiG - alive, last scan Ns ago; MT5 demo
route ARMED") even though paper entries are off; "paused" only
ever describes the paper engine with the route OFF.
(2) MiG strip redesigned into two labelled blocks, MT5 DEMO
ROUTE and PAPER ENGINE; the confusing Broker/Live-account
fields (live-account sense, always false on demo) removed.
(3) Stale chat copy removed everywhere in mig/ + frontend:
no "cannot open, close or force a trade" remains. Intro/help
list status, report, pause/resume, and short-form manual
orders with the confirm step.
(4) Pending-action buttons now carry server expiry
(expires_at/expires_in_seconds), show "(Ns left)", grey out
disabled at expiry ("Expired — ask MiG again"), and label
manual orders correctly. (5) One plain-English line under
the banner always answers "Is MiG trading? If not, why?"
from the live snapshot decisions + route send-readiness.
Also fixed test_mt5_modify mock scope (test-only; logic was
already correct, verified 4/4 inside the fake patch).

## 2026-12-14 — forward-test-5-entrytrace-chat

Reason (owner goal: prove every entry path): (1) chat manual
orders — `sell 0.01 XAUUSD stop <p> target <p>` parses in
mig/chat, offers a one-time confirmation token, and on
confirm executes through core.manual.place_order_mt5 (same
gates as dashboard panel). mig/actions gains a third action
`manual_order` via injected place callback; pause/resume
unchanged. Chat intro/help copy updated in backend + MiG
view. (2) `/api/entry-trace` + Workspace "Why no trade?"
panel: every auto-route gate in order per symbol with
pass/fail/reason/fix hint, plus manual/chat/lab readiness.
Read-only — derives from the scanner's latest decision,
nothing re-evaluates or sends. (3) Trend & Alignment panel
now shows structure and 200-day regime together (e.g.
"UPTREND structure, but price is below the 200-day average:
bear regime"). Frozen C3 detector/tag/clock unchanged;
zero forward trades existed at build time. Verified live:
manual-panel SELL and chat SELL demo orders filled with
broker stops and closed (plumbing-tagged, excluded from
forward evidence).

## 2026-12-14 — forward-test-6-chat-shortforms

Reason (owner follow-up): chat manual orders now accept
short forms ("sell gold", "buy btc 0.01", "sell xau";
lots default 0.01). Missing stop/target are proposed from
ATR14(H1) (1.5x stop / 3.0x target from the live quote),
shown with numbers and risk % of snapshot balance, and
confirmed by one-time code — or bare "yes"/"confirm" when
exactly one proposal is pending (code required when several
are pending). Refusals carry the exact reason plus the fix
(incomplete-order parse failures name the format; manual
gate refusals append the adjust-or-panel fix). Hard gates
unchanged (demo proof, mandatory stop via proposal/manual
gates, daily loss cap); execution still delegates to
core.manual.place_order_mt5. Snapshot gained atr_h1.
Frozen C3 tag/detector/clock untouched; zero forward
trades at build time. Live proof: "sell gold" -> ATR
proposal (stop 3721.556 / target 3641.039, risk $26.84) ->
"yes" -> ticket 668567846 placed/verified/closed
(plumbing-tagged, excluded from forward evidence).

## 2026-12-14 — forward-test-4-adopted-on

Owner confirmed placements; `ADOPTED_MANAGEMENT_ENABLED`
flipped True. Manager deployed via restart (dead-PID lock
move-aside, preflight, re-arm): first pass places
breakeven+buffer broker stops on the six open SELLs
(BUY ticket already client-closed by owner pre-enable).
Frozen C3 tag/detector/clock unchanged; adopted lane state
separate. Backend `modify_stop` also gained read-back-
authoritative success (verified sl at broker).

## 2026-12-14 — forward-test-4-adopted-off

Reason (owner amendment): adopted-positions manager built
but DEFAULT OFF and not yet deployed into the running
process. Separate lane for the 7 old manual XAUUSDz
tickets: broker-side BE+buffer ($2.50) stops, 1.5xATR(H1)
trailing (profit-direction only, never widened/removed,
`MT5Backend.modify_stop` with demo proof + read-back
verification), $250 basket target with 30% peak trailing,
40%-from-peak basket floor. Net = swap-inclusive MT5
profit minus measured commission. Frozen C3 detector/tag/
clock untouched; adopted state separate
(`data/adopted_positions.json`). Enable only on owner
confirmation of the exact first placements (restart +
re-arm then). Note: the underwater BUY ticket was
client-closed by the owner 2026-12-14 08:49 UTC (−$33.06)
before enablement, leaving six SELLs.

## 2026-12-14 — forward-test-3-sendfix

Reason (send-path diagnosis, owner-ordered proof): the MT5
backend refused every BTCUSDz order ("broker reports no
spread") because the trial feed permanently publishes
bid == ask, while all other cost models already price BTC
with the conservative configured floor. `_pre_send_report`
now applies `BTCUSD_ASSUMED_SPREAD_FLOOR` for BTCUSD only
(ceiling check still applies; non-BTC zero spreads still
refuse). Dashboard: new server `mt5_send` status (auto/
manual readiness + plain-English reason) shown in the mode
banner and header pill — the old `can_reach_broker` badge
always read disabled on demo by design (live-account
semantics) and is unchanged in payloads. Evidence tagging
hardened: adopted ledger openings without a recorded
version now tag `untagged_bot`, never the frozen tag, so
manual/plumbing fills cannot pollute forward-test counts
(two plumbing proof rows purged from reliability state;
zero forward trades existed at fix time). Safety-monitor/
display change only — no entry/exit logic, no C3 change.

## 2026-12-13 — forward-test-1-c3-news-shadow

Reason (Master Brief Item 5): LLM news-context layer added
in shadow mode — `news/context.py` summarises official-source
headlines for gold/BTC, logs summaries with prices for
forward scoring, alerts on HIGH escalation, and records
`would_veto` as data. Nothing is wired into decisions; the
Item-4 freeze (entries/exits/sizing) is unchanged. Dormant
until AI provider keys exist in `.env`. Additive only;
clock not yet started.

## 2026-12-13 — forward-test-1-c3

Reason (Master Brief Item 4, owner freeze choice): gold+BTC
C3 Donchian candidate frozen for a demo forward test under
`docs/FORWARD_TEST.md` (preregistered/committed before
enabling). Live logic changes: new `donchian_c3` entry
strategy (D1 Donchian-55 long-only + SMA200, ATR 1.5/3.0)
selected for XAUUSD+BTCUSD; both symbols flipped to
`trend` mode (Item 2 separation); strategy tag
`c3_donchian_goldbtc_fwd1`; backtest range registered for
the live-vs-backtest tracker. Route NOT armed by this
change — the test clock starts only when the owner arms
the demo route with this frozen config. No logic changes
during the test without bump + changelog + TRIAL_LOG
amendment (see protocol change control).

## 2026-12-13 — reliability-2.1-alert-gaps

Gap-closure pass on the reliability layer (Master Brief
Item 3 confirmation): scanner pre-check blocks now also
Telegram-alert, deduped once per (day, gate, reason) via
`ReliabilityService.observe_block` (route send refusals
still alert every time); slippage weekly summary now
reports avg modelled spread (the recorded per-order
assumption) alongside realised adverse slippage; the daily
summary no longer consumes its once-per-day claim while
Telegram is unconfigured. No trading logic changed.

## 2026-12-13 — reliability-2-mode-separation

Reason (Master Brief Item 2): the basket/single profit-exit
rule works against trend following, which earns from rare
large winners. Per-symbol `mode: fast_basket | trend`
(`config.SYMBOL_STRATEGY_MODE`, default `fast_basket` for
every symbol) now separates them: the exit manager applies
only to `fast_basket` symbols; `trend` positions exit via
broker stops/targets and trend exits only and are never
basket-closed. Mode is shown per symbol on the dashboard
(Workspace MT5 positions + Monitor reliability panel) and
in Telegram open/close alerts. Defaults preserve current
behaviour exactly; flipping symbols to `trend` happens
only when a candidate passes the amended gate (owner
decision, recorded here at that time). Tests:
`tests/test_exit_manager.py` section 5 (trend basket/single
never closed, mixed book, config-driven), reliability
alert-mode checks.

## 2026-12-13 — reliability-1

Reason: observability without reluctance. MiG should say more,
show more, and prove it is alive — while the only new thing
allowed to stop a trade is the preregistered tiered drawdown
pause.

- **Telegram alerts** (`core/alerts.py`): position opened,
  closed (net P/L + rule reason), every route refusal with its
  plain-English reason, RED sync episodes, tier changes, daily
  summary with the reluctance meter, and inbound `/status` +
  `/resume` commands. Credentials from env/.env only; dormant
  (reported, not faked) until `TELEGRAM_BOT_TOKEN` +
  `TELEGRAM_CHAT_ID` exist. Note: `.env` was absent on this
  machine at deploy time, so alerts are code-ready but silent.
- **External heartbeat** (`core/heartbeat.py` +
  `core/reliability.py` monitor thread): pings Healthchecks.io
  every minute while healthy; `/fail` on scanner stall, MT5
  drop, stale ticks in market hours or RED sync. Free tier
  verified 2026-12-13 (20 jobs, 100 log entries/job). Dormant
  until `HEALTHCHECKS_PING_URL` is set in `.env` — if the PC
  dies, pings stop and Healthchecks alerts the owner.
- **Startup self-test** (`core/selftest.py`, `GET /api/selftest`,
  runs in `server.serve()`): Telegram creds, heartbeat URL, MT5
  demo book, scanner, writable stores, route state (reported,
  never changed), guard, config sanity.
- **Observe-only monitors** (`core/monitors.py`): total exposure
  across ALL positions (stop-distance risk % of balance, per
  symbol; no-SL positions shown at notional), slippage tracker
  (expected vs actual fill, weekly summary vs the backtest cost
  model), live-vs-backtest tracker per strategy version.
- **Tiered drawdown guard** (`execution/drawdown_guard.py`):
  ENABLED per the GATES.md preregistration (commits f7c3a62,
  db5003c — MC p50/p80/p95 = 14.40/17.92/21.34% realised DD).
  Consulted only before NEW entries; no close/modify capability
  exists in the module. RED resume: dashboard button or
  Telegram `/resume`; auto-resume remains OFF.
- **Reluctance meter** (`core/reluctance.py`): signals seen,
  opened, blocked per gate with reasons, blocks as % of
  signals; dashboard panel + daily summary; >5% flagging via
  `tools/reluctance_check.py`.
- **Dashboard**: Reliability panel on Monitor (tier, exposure,
  reluctance, live-vs-backtest, slippage, heartbeat/self-test,
  versions) and an ORANGE/RED pill in the mode banner.
- Close attribution: ledger now captures broker deal
  comment/reason so close alerts can say stop-loss vs
  take-profit vs expert/manual (additive fields only).
- Route state untouched by this change (armed lock preserved;
  the app was down when the work started and was restarted to
  deploy, which restores the locked state).

Known issue found, deliberately NOT changed here: scanner
heartbeat locals never update (`last_tick_time`/`last_price`),
so a heavy pass runs every heartbeat (~3s) instead of the
intended ≥60s floor. Fixing it changes evaluation cadence,
i.e. live behaviour — owner decision, recorded in the
reliability report.

## 2026-12-12 — ema_cross_plumbing_test (pre-existing tag)

Strategy version tag for the owner-instructed demo plumbing
test run. Trades under this tag are plumbing validation only
and excluded from all research evidence (TRIAL_LOG). Revert to
`ema_cross` when the plumbing test ends.
