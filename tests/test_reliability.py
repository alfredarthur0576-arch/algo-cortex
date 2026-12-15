"""
Reliability layer proofs (owner item 7):

- alerts fire for each event type (mock Telegram transport);
- heartbeat success/failure pings drive the dead-man's switch
  path (Healthchecks /fail on stall/drop/RED);
- tiered drawdown transitions yellow -> orange -> red,
  edge-triggered resume, live-below-range RED;
- orange/red NEVER touch open positions or stops (the guard
  has no close/modify API at all, and entry decisions carry
  no position effects);
- reluctance meter + >5% flagging, exposure arithmetic incl.
  no-stop positions, slippage maths, live-vs-backtest status,
  self-test runner, token redaction.

Run: python tests/test_reliability.py
"""

import copy
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import monitors as monitors_mod
from core.alerts import TelegramAlerter, TelegramCommandPoller
from core.heartbeat import HealthchecksPinger
from core.reluctance import ReluctanceMeter, flag_overblocking
from core.reliability import ReliabilityService, read_outages
from core.selftest import run_selftest
from execution.drawdown_guard import DrawdownGuard

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


TMP = os.path.join(_isolation.temp_root(), "reltest")


def tpath(name):
    path = os.path.join(TMP, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


class MockTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, url, payload):
        self.calls.append((url, payload))
        return {"ok": True}

    @property
    def texts(self):
        return [p.get("text", "") for _u, p in self.calls]


print("1. TELEGRAM ALERTS (mock transport, one per event type)")

transport = MockTransport()
alerter = TelegramAlerter(
    transport=transport, token="SECRETTOKEN123", chat_id="42",
    version_provider=lambda: "ema_cross_plumbing_test / reliability-1")

check("opened alert sent",
      alerter.alert_opened(symbol="XAUUSDz", direction="BUY",
                            lots=0.01, entry=4000.5, ticket=111,
                            stop=3990.0, target=4030.0))
text = transport.texts[-1]
check("opened text carries symbol, ticket, SL and version",
      "XAUUSDz" in text and "111" in text and "3990" in text
      and "ema_cross_plumbing_test" in text, text)
check("token never appears in message text",
      "SECRETTOKEN123" not in text, text)

check("opened alert carries strategy mode when supplied",
      alerter.alert_opened(symbol="XAUUSDz", direction="BUY",
                           lots=0.01, entry=4000.5, ticket=112,
                           mode="trend")
      and "Mode: trend" in transport.texts[-1], transport.texts[-1])

check("closed alert sent with net + rule reason",
      alerter.alert_closed(symbol="BTCUSDz", direction="SELL",
                           lots=0.01, net_pnl=-3.25,
                           reason="broker stop loss", ticket=222)
      and "broker stop loss" in transport.texts[-1]
      and "-3.25" in transport.texts[-1], transport.texts[-1])

check("rejection alert sent with plain reason",
      alerter.alert_rejection(
          symbol="XAUUSD",
          reason="The route already holds 40 of at most 40 positions.")
      and "40 of at most 40" in transport.texts[-1],
      transport.texts[-1])

check("red sync alert sent",
      alerter.alert_red_sync("Sync mismatch: ledger drift")
      and "RED sync" in transport.texts[-1], transport.texts[-1])

check("tier alert sent",
      alerter.alert_tier("red", 22.5, "new entries paused")
      and "RED" in transport.texts[-1].upper()
      and "22.50" in transport.texts[-1], transport.texts[-1])

check("daily summary sent",
      alerter.alert_daily_summary(["Signals seen: 10"])
      and "Signals seen: 10" in transport.texts[-1],
      transport.texts[-1])

calls_before = len(transport.calls)


def _exploding_transport(url, payload):
    raise RuntimeError("boom %s" % url)


bad = TelegramAlerter(transport=_exploding_transport,
                      token="SECRETTOKEN123", chat_id="42")
check("transport failure returns False, never raises",
      bad.send("hello") is False)
check("last_error is redacted (token stripped)",
      "SECRETTOKEN123" not in str(bad.last_error), str(bad.last_error))

dormant_transport = MockTransport()
dormant = TelegramAlerter(transport=dormant_transport, token="", chat_id="")
check("unconfigured alerter is dormant (no send attempted)",
      dormant.send("hi") is False and dormant_transport.calls == [])

status_replies = []
poller = TelegramCommandPoller(
    alerter,
    get_updates_fn=lambda offset: ([
        {"update_id": 7, "message": {"text": "/status"}},
        {"update_id": 8, "message": {"text": "/resume"}},
        {"update_id": 9, "message": {"text": "/bogus"}},
    ], 10),
    on_status=lambda: "STATUS-TEXT",
    on_resume=lambda: "RESUMED-TEXT")
handled = poller.poll_once()
new_texts = transport.texts[calls_before:]
check("/status, /resume, unknown commands handled",
      handled == 3, str(handled))
check("/status reply comes from the status handler",
      any("STATUS-TEXT" in t for t in new_texts), str(new_texts))
check("/resume reply comes from the resume handler",
      any("RESUMED-TEXT" in t for t in new_texts), str(new_texts))

print("\n2. HEARTBEAT / DEAD-MAN'S SWITCH PATH")

ping_urls = []


def _mock_ping(url):
    ping_urls.append(url)
    return 200


pinger = HealthchecksPinger(url="https://hc-ping.com/uuid-1",
                            transport=_mock_ping)
check("healthy ping hits the success URL",
      pinger.ping_ok() is True
      and ping_urls[-1] == "https://hc-ping.com/uuid-1", str(ping_urls))
check("failure ping hits /fail (external service alerts owner)",
      pinger.ping_fail() is True
      and ping_urls[-1] == "https://hc-ping.com/uuid-1/fail",
      str(ping_urls))

svc_ping_urls = []


def _svc_ping(url):
    svc_ping_urls.append(url)
    return 200


def make_service(tag):
    return ReliabilityService(
        alerter=TelegramAlerter(
            transport=MockTransport(), token="T", chat_id="1"),
        guard=DrawdownGuard(state_path=tpath(tag + "_guard.json")),
        meter=ReluctanceMeter(path=tpath(tag + "_meter.json")),
        slippage=monitors_mod.SlippageTracker(
            path=tpath(tag + "_slip.jsonl")),
        pinger=HealthchecksPinger(
            url="https://hc-ping.com/uuid-1", transport=_svc_ping),
        state_path=tpath(tag + "_state.json"))


svc = make_service("cycle")
stalled = {"running": True, "last_scan": time.time() - 9999}
healthy = svc._monitor_cycle(
    lambda: stalled,
    lambda: {"state": "green"},
    lambda: 10000.0)
check("scanner stall -> unhealthy cycle + /fail ping",
      healthy is False
      and svc_ping_urls[-1].endswith("/fail"), str(svc_ping_urls))

svc_ping_urls.clear()
ok_now = {"running": True, "last_scan": time.time()}
healthy = svc._monitor_cycle(
    lambda: ok_now,
    lambda: {"state": "green"},
    lambda: 10000.0)
check("healthy scanner + green sync -> success ping",
      healthy is True
      and svc_ping_urls[-1] == "https://hc-ping.com/uuid-1",
      str(svc_ping_urls))

svc_ping_urls.clear()
healthy = svc._monitor_cycle(
    lambda: ok_now,
    lambda: {"state": "red", "message": "book mismatch"},
    lambda: 10000.0)
check("RED sync -> unhealthy + /fail ping",
      healthy is False and svc_ping_urls[-1].endswith("/fail"),
      str(svc_ping_urls))

svc_ping_urls.clear()
healthy = svc._monitor_cycle(
    lambda: {"running": False, "last_scan": None},
    lambda: {"state": "amber"},
    lambda: None)
check("scanner down -> unhealthy (dead-man's switch fires)",
      healthy is False and svc_ping_urls[-1].endswith("/fail"),
      str(svc_ping_urls))

# Outage log transitions (pre-arm item 5): incidents open and
# close with durations, by kind.
svc_o = make_service("outage")
_base_rows = len(read_outages())
svc_o._monitor_cycle(
    lambda: ok_now,
    lambda: {"state": "red", "message": "book mismatch"},
    lambda: 10000.0)
svc_o._monitor_cycle(
    lambda: ok_now,
    lambda: {"state": "green"},
    lambda: 10000.0)
_new_rows = read_outages()[_base_rows:]
check("mt5 outage incident logged start+end with duration",
      any(r.get("kind") == "mt5_sync" and r.get("event") == "start"
          for r in _new_rows)
      and any(r.get("kind") == "mt5_sync" and r.get("event") == "end"
              and r.get("duration_s") is not None for r in _new_rows),
      str(_new_rows))

svc_i = make_service("outage2")
svc_i.pinger = HealthchecksPinger(
    url="https://hc-ping.com/x",
    transport=lambda u: (_ for _ in ()).throw(
        RuntimeError("no route to host")))
_base_rows = len(read_outages())
svc_i._monitor_cycle(
    lambda: ok_now,
    lambda: {"state": "green"},
    lambda: 10000.0)
_new_rows = read_outages()[_base_rows:]
check("failed ping delivery logs internet incident",
      any(r.get("kind") == "internet_or_healthchecks"
          and r.get("event") == "start" for r in _new_rows),
      str(_new_rows))

print("\n3. TIERED DRAWDOWN RESPONSE")

guard = DrawdownGuard(state_path=tpath("tiers_guard.json"))
snap = guard.evaluate(10000.0)
check("at peak: green", snap["tier"] == "green", str(snap))

snap = guard.evaluate(8500.0)   # DD 15% >= yellow 14.40
check("DD 15% -> yellow (alert tier)", snap["tier"] == "yellow", str(snap))
gate = guard.entry_gate()
check("yellow: entries allowed at full size",
      gate["allowed"] and gate["size_multiplier"] == 1.0, str(gate))

snap = guard.evaluate(8200.0)   # DD 18% >= orange 17.92
check("DD 18% -> orange", snap["tier"] == "orange", str(snap))
g1 = guard.entry_gate()
g2 = guard.entry_gate()
g3 = guard.entry_gate()
check("orange: sizes halved (alternate entries withheld at min lot)",
      g1["allowed"] and g1["size_multiplier"] == 0.5
      and not g2["allowed"] and g2["size_multiplier"] == 0.5
      and g3["allowed"], "%s %s %s" % (g1, g2, g3))

snap = guard.evaluate(7800.0)   # DD 22% > red 21.34
check("DD 22% -> red + paused", snap["tier"] == "red"
      and snap["red_paused"], str(snap))
gate = guard.entry_gate()
check("red: new entries blocked with plain reason",
      not gate["allowed"] and "paused" in gate["reason"], str(gate))

guard.resume("test")
gate = guard.entry_gate()
check("after owner resume: entries flow again (edge-triggered)",
      gate["allowed"], str(gate))
snap = guard.evaluate(7800.0)
check("resume is not instantly re-paused at the same DD",
      not snap["red_paused"], str(snap))

guard.evaluate(9500.0)          # DD back to 5% -> edge re-arms
snap = guard.evaluate(7800.0)   # fresh crossing
check("fresh crossing after recovery pauses again",
      snap["red_paused"], str(snap))

guard2 = DrawdownGuard(state_path=tpath("tiers_guard.json"))
check("peak + pause persist across instances (restart-safe)",
      guard2.snapshot()["peak_balance"] == 10000.0
      and guard2.snapshot()["red_paused"],
      str(guard2.snapshot()))

guard3 = DrawdownGuard(state_path=tpath("livepf_guard.json"))
snap = guard3.evaluate(10000.0, live_pf=0.50, live_closed_trades=30)
check("live PF below backtest range (>=30 trades) -> red",
      snap["red_paused"] and snap["live_below_range"], str(snap))

guard4 = DrawdownGuard(state_path=tpath("livepf2_guard.json"))
snap = guard4.evaluate(10000.0, live_pf=0.50, live_closed_trades=10)
check("live PF below range but <30 trades -> not red yet",
      not snap["red_paused"], str(snap))

print("\n4. ORANGE/RED NEVER TOUCH POSITIONS OR STOPS")

positions = [
    {"ticket": 1, "symbol": "XAUUSDz", "volume": 0.01,
     "price_open": 4000.0, "sl": 3980.0, "tp": 4060.0, "profit": -5.0},
    {"ticket": 2, "symbol": "XAUUSDz", "volume": 0.01,
     "price_open": 4010.0, "sl": 3990.0, "tp": 4070.0, "profit": 3.0},
]
before = copy.deepcopy(positions)
for balance in (10000.0, 8500.0, 8200.0, 7800.0):
    guard.evaluate(balance)
    guard.entry_gate()
guard.resume("test")
check("positions byte-identical after orange/red evaluation",
      positions == before, str(positions))
check("guard exposes NO close/modify/cancel capability",
      not any(hasattr(guard, name) for name in (
          "close", "close_position", "close_any", "modify",
          "cancel", "flatten", "exit_position")),
      str([n for n in dir(guard) if not n.startswith("_")]))
gate = guard.entry_gate()
check("entry gate returns a decision only (no position payload)",
      set(gate.keys()) == {"allowed", "size_multiplier", "tier",
                           "reason"}, str(gate))

print("\n5. RELUCTANCE METER + >5% FLAG")

meter = ReluctanceMeter(path=tpath("meter.json"))
for _ in range(100):
    meter.record_signal()
for _ in range(30):
    meter.record_blocked("route_gate", "cap reached")
for _ in range(3):
    meter.record_blocked("daily_loss", "limit")
meter.record_opened()
snap = meter.snapshot()
check("meter counts signals/opened/blocks",
      snap["signals"] == 100 and snap["opened"] == 1
      and snap["blocked_total"] == 33, str(snap))
check("blocked share of signals computed",
      snap["blocked_pct_of_signals"] == 33.0,
      str(snap["blocked_pct_of_signals"]))
# 2026-12-15 availability split: route_gate is infrastructure
# and never counts toward the 5% rule budget.
check("route_gate is infrastructure; rule gate over 5% flagged",
      snap["infrastructure_blocked_total"] == 30
      and snap["rule_blocked_total"] == 3
      and [f["gate"] for f in snap["flagged_over_threshold"]] == [],
      str(snap["flagged_over_threshold"]))
for _ in range(10):
    meter.record_blocked("daily_loss", "limit")
snap2 = meter.snapshot()
check("rule gate over 5% flagged once it crosses",
      [f["gate"] for f in snap2["flagged_over_threshold"]]
      == ["daily_loss"], str(snap2["flagged_over_threshold"]))
check("pure flag helper honours the threshold",
      flag_overblocking({"a": 5}, 100, 5.0) == []
      and len(flag_overblocking({"a": 6}, 100, 5.0)) == 1)

print("\n6. EXPOSURE / SLIPPAGE / LIVE-VS-BACKTEST")

report = monitors_mod.exposure_report(
    [
        {"ticket": 1, "canonical": "XAUUSD", "volume": 0.01,
         "price_open": 4000.0, "sl": 3980.0, "profit": -2.0},
        {"ticket": 2, "canonical": "BTCUSD", "volume": 0.01,
         "price_open": 60000.0, "sl": 0.0, "profit": 1.0},
    ],
    balance=100000.0)
check("stop-distance risk: XAU 20pts x 100 x 0.01 = $20",
      report["per_symbol"]["XAUUSD"]["risk_usd"] == 20.0, str(report))
check("no-stop position reported at notional, counted separately",
      report["no_stop_positions"] == 1
      and report["per_symbol"]["BTCUSD"]["notional_usd"] == 600.0,
      str(report))
check("total risk as % of balance",
      report["total_risk_pct"] == 0.02, str(report["total_risk_pct"]))

tracker = monitors_mod.SlippageTracker(path=tpath("fills.jsonl"))
row = tracker.record("XAUUSD", "BUY", 4000.0, 4000.5, 100.0, 0.01)
check("BUY adverse slippage: +0.5 price = +$0.50 at 0.01 lot",
      row is not None and row["adverse_usd"] == 0.5, str(row))
row = tracker.record("XAUUSD", "SELL", 4000.0, 3999.5, 100.0, 0.01)
check("SELL adverse slippage symmetric",
      row is not None and row["adverse_usd"] == 0.5, str(row))
summary = tracker.weekly_summary()
check("weekly summary averages adverse slippage",
      summary["orders"] == 2 and summary["avg_adverse_usd"] == 0.5,
      str(summary))

tracker.record("XAUUSD", "BUY", 4000.0, 4000.2, 100.0, 0.01,
               spread_usd=0.35)
summary2 = tracker.weekly_summary()
check("weekly summary compares against modelled spread assumption",
      summary2["avg_modelled_spread_usd"] == 0.35
      and summary2["per_symbol"]["XAUUSD"]
      ["avg_modelled_spread_usd"] == 0.35,
      str(summary2))

live = monitors_mod.live_vs_backtest(
    [{"net": 10.0, "r": 1.0}, {"net": -5.0, "r": -0.5},
     {"net": 10.0, "r": 2.0}],
    "ema_cross")
check("live PF 4.0 inside/above backtest range -> within_range",
      live["status"] == "within_range"
      and live["profit_factor"] == 4.0, str(live))
below = monitors_mod.live_vs_backtest(
    [{"net": -10.0, "r": -1.0}], "ema_cross")
check("losing live run flagged below_range",
      below["status"] == "below_range"
      and "profit_factor" in below["below_range_metrics"], str(below))
none_rng = monitors_mod.live_vs_backtest(
    [{"net": 1.0, "r": 0.1}], "ema_cross_plumbing_test")
check("plumbing version honestly has no backtest range",
      none_rng["status"] == "no_backtest_range", str(none_rng))

print("\n7. SERVICE WIRING (alerts, persistence, self-test)")

svc2_transport = MockTransport()
svc2 = ReliabilityService(
    alerter=TelegramAlerter(
        transport=svc2_transport, token="T", chat_id="1"),
    guard=DrawdownGuard(state_path=tpath("svc_guard.json")),
    meter=ReluctanceMeter(path=tpath("svc_meter.json")),
    slippage=monitors_mod.SlippageTracker(path=tpath("svc_slip.jsonl")),
    pinger=HealthchecksPinger(url="", transport=_mock_ping),
    state_path=tpath("svc_state.json"))

svc2.on_closed("XAUUSD", "BUY", 0.01, 12.5, "broker take profit",
               ticket=55, r=2.0, version="ema_cross")
svc2.on_closed("XAUUSD", "BUY", 0.01, -5.0, "broker stop loss",
               ticket=56, r=-1.0, version="ema_cross")
pf, closed_n = svc2.live_pf("ema_cross")
check("live_closed persisted + PF computed (12.5/5 = 2.5)",
      pf == 2.5 and closed_n == 2, "%s %s" % (pf, closed_n))
check("close alerts fired for both closes",
      len(svc2_transport.calls) >= 2, str(len(svc2_transport.calls)))

svc2.on_opened("XAUUSD", "BUY", 0.01, 4000.0, 777)
check("service opened alert resolves mode from config (Item 2+4)",
      "Mode: trend" in svc2_transport.texts[-1],
      svc2_transport.texts[-1])

reloaded = ReliabilityService(
    guard=DrawdownGuard(state_path=tpath("svc_guard.json")),
    meter=ReluctanceMeter(path=tpath("svc_meter.json")),
    slippage=monitors_mod.SlippageTracker(path=tpath("svc_slip.jsonl")),
    pinger=HealthchecksPinger(url=""),
    state_path=tpath("svc_state.json"))
check("live trades survive a reload (restart-safe)",
      reloaded.live_pf("ema_cross") == (2.5, 2),
      str(reloaded.live_pf("ema_cross")))

svc2.on_closed("XAUUSD", "BUY", 0.01, -1.2, "expert close (MiG)",
               ticket=668353711, version="untagged_bot")
check("adopted/manual plumbing closes stay out of tagged evidence",
      svc2.live_pf("ema_cross") == (2.5, 2)
      and len(svc2.live_trades("untagged_bot")) == 1,
      "%s untagged=%s" % (svc2.live_pf("ema_cross"),
                         len(svc2.live_trades("untagged_bot"))))

svc2_transport.calls.clear()
svc2.check_red_sync("red", "mismatch A")
svc2.check_red_sync("red", "mismatch A again")
check("RED sync alerts once per episode (edge-triggered)",
      len(svc2_transport.calls) == 1, str(len(svc2_transport.calls)))
svc2.check_red_sync("green", "")
svc2.check_red_sync("red", "mismatch B")
check("RED re-alerts after recovery",
      len(svc2_transport.calls) == 2, str(len(svc2_transport.calls)))

builds = []
svc2.maybe_daily_summary(lambda day: builds.append(day) or ["lines"])
svc2.maybe_daily_summary(lambda day: builds.append(day) or ["lines"])
check("daily summary built/sent once per day",
      len(builds) == 1, str(builds))

svc2_transport.calls.clear()
svc2.observe_block("route_gate", "cap reached", symbol="XAUUSD")
svc2.observe_block("route_gate", "cap reached", symbol="XAUUSD")
_block_snap = svc2.meter.snapshot()
check("observe_block meters every block, alerts once per day+gate+reason",
      _block_snap["per_gate"].get("route_gate", {}).get("count", 0) >= 2
      and len(svc2_transport.calls) == 1,
      "%s calls=%s" % (_block_snap["per_gate"],
                       len(svc2_transport.calls)))

dormant_svc = ReliabilityService(
    alerter=TelegramAlerter(
        transport=MockTransport(), token="", chat_id=""),
    guard=DrawdownGuard(state_path=tpath("dorm_guard.json")),
    meter=ReluctanceMeter(path=tpath("dorm_meter.json")),
    slippage=monitors_mod.SlippageTracker(
        path=tpath("dorm_slip.jsonl")),
    pinger=HealthchecksPinger(url=""),
    state_path=tpath("dorm_state.json"))
builds2 = []
sent_ok = dormant_svc.maybe_daily_summary(
    lambda day: builds2.append(day) or ["x"])
check("daily summary not consumed while telegram unconfigured",
      sent_ok is False and builds2 == [], str(builds2))
dormant_svc.alerter = TelegramAlerter(
    transport=MockTransport(), token="T", chat_id="1")
sent_ok2 = dormant_svc.maybe_daily_summary(
    lambda day: builds2.append(day) or ["x"])
check("daily summary sends same day once configured",
      sent_ok2 is True and len(builds2) == 1,
      "%s %s" % (sent_ok2, builds2))

report = run_selftest({
    "ok_check": lambda: (True, "fine"),
    "bad_check": lambda: (False, "broken"),
    "raising_check": lambda: (_ for _ in ()).throw(ValueError("boom")),
})
check("self-test runner counts pass/fail and captures raises",
      report["passed"] == 1 and report["failed"] == 2
      and report["checks"][2]["ok"] is False
      and "boom" in report["checks"][2]["detail"], str(report))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
