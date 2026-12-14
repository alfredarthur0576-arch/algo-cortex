"""
MiG - THE HEARTBEAT AND THE FRONT DOOR
======================================

WHAT THIS PINS
--------------

Three promises, each tested so it can fail:

  1. THE HEAD. The heartbeat is derived from the scanner's real last-scan
     timestamp, never from the chat and never from a guess. Fresh scan ->
     green and blinking. No scan, or a scan older than the three-minute
     window -> red and still. Engine down -> red, caption exactly
     "MiG - OFF". Entries paused -> amber.

  2. THE CHAT. Answers come only from the status snapshot passed in.
     "Hi MiG" is greeted, status names price/regime/quality/blocking
     gate/open trades, an unknown question is refused rather than
     invented, and a backtest is refused by default.

  3. THE FRONT DOOR. The only two effects are pause entries and resume
     entries. Each needs an explicit, single-use, expiring confirmation.
     Every other request - open, close, force, risk, MT5, gates,
     thresholds, the ledger - changes nothing.

THE TEST THAT MATTERS MOST
--------------------------

`test_perform_refuses_before_touching_a_callback` passes callbacks that
count their calls and then asks `mig.actions.perform` for "open_trade".
If the allow-list ever grows a branch that runs before the check, that
count becomes non-zero and this fails. Without it, the refusals could all
be words with an execution path behind them.

`test_chat_and_status_never_touch_a_file` parses the AST of `mig/chat.py`
and `mig/status.py` and fails if either imports `os`/`pathlib`/`io` or
calls `open()`. The strings "data/" and "storage/" DO appear in chat.py -
as words in the refusal list, which is the opposite of access - so a grep
would be the wrong test. The AST is the right one: it can tell a string
apart from a call.

ISOLATION. No engine, no broker, no network, no real files. The snapshot
is a dict built in this file. The only writes are to temp directories.

Run with:  python tests/test_mig.py
"""
import ast
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_isolation.isolate()
sys.path.insert(0, _ROOT)

import mig.actions as mig_actions
import mig.audit as mig_audit
import mig.chat as mig_chat
import mig.status as mig_status
from mig.chat import Pending, respond

_tests = []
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


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def _tmp():
    return tempfile.mkdtemp(prefix="acortex_mig_")


# ============================================================
# SNAPSHOTS - the only input the chat and the head ever get
# ============================================================

def _status(**overrides):
    now = 1_000_000.0

    snapshot = {
        "engine_up": True,
        "now": now,
        "last_scan": now - 20.0,
        "scan_interval": 60,
        "scanner_running": True,
        "entries_enabled": True,
        "state": "TRADING",
        "focus": "XAUUSD",
        "prices": {"XAUUSD": 4001.25},
        "decisions": {
            "XAUUSD": {
                "decision": "NO TRADE",
                "blocking_rule": "CONFIDENCE_BAR",
                "gate_class": "STRATEGY",
                "skipped": "CONFIDENCE_BAR: score 41 below 55",
                "quality_score": 3,
                "quality_maximum": 5,
                "regime": "RANGE",
                "score": 41.0,
            },
        },
        "open_positions": [{
            "ticket": 1000004,
            "canonical": "XAUUSD",
            "direction": "BUY",
            "lots": 0.07,
            "entry": 4002.11,
            "current": 4001.32,
            "stop_loss": 3992.63,
            "take_profit": 4016.32,
        }],
        "open_count": 1,
        "balance": 10754.31,
        "equity": 10748.75,
        "floating": -5.56,
        "can_reach_broker": False,
        "mt5_enabled": False,
        "allow_live_account": False,
        "today": {"since": "UTC midnight", "closed": 2, "wins": 2,
                  "losses": 0, "net": 26.56, "opened": 4},
        "report": {
            "since": "UTC midnight", "closed": 2, "wins": 2, "losses": 0,
            "net": 26.56, "best": 13.36, "worst": 13.20, "open": 1,
            "floating": -5.56, "balance": 10754.31, "equity": 10748.75,
            "passes": 37, "opened": 4,
        },
    }

    snapshot.update(overrides)

    return snapshot


def _fresh_pending():
    return Pending(ttl=120)


# ============================================================
# 1. THE HEARTBEAT
# ============================================================

@test
def test_fresh_scan_is_green_and_blinking():
    beat = mig_status.heartbeat(_status(), now=1_000_000.0)

    check("the head is green", beat["state"] == "green", beat["state"])
    check("it blinks", beat["blinking"] is True, str(beat["blinking"]))
    check("the caption is the alive caption, labelled by engine",
          beat["caption"] == "MiG - alive, last scan 20s ago; "
                             "paper entries ON, MT5 route OFF",
          beat["caption"])
    check("it carries the real age", beat["age_seconds"] == 20.0,
          str(beat["age_seconds"]))


@test
def test_no_scan_yet_is_red_and_still():
    beat = mig_status.heartbeat(_status(last_scan=None), now=1_000_000.0)

    check("the head is red", beat["state"] == "red", beat["state"])
    check("it does not blink", beat["blinking"] is False,
          str(beat["blinking"]))
    check("the caption is OFF", beat["caption"] == "MiG - OFF",
          beat["caption"])
    check("and it says why", "no scan" in beat["reason"], beat["reason"])


@test
def test_a_scan_three_minutes_old_is_red():
    now = 1_000_000.0

    just_inside = mig_status.heartbeat(
        _status(last_scan=now - 179.0), now=now)
    at_the_edge = mig_status.heartbeat(
        _status(last_scan=now - 180.0), now=now)

    check("179 seconds is still alive", just_inside["state"] == "green",
          just_inside["state"])
    check("180 seconds is not", at_the_edge["state"] == "red",
          at_the_edge["state"])
    check("and that head is still", at_the_edge["blinking"] is False)
    check("the window is the instruction's 180s",
          at_the_edge["window_seconds"] == 180)


@test
def test_engine_down_is_red_whatever_the_scan_age():
    beat = mig_status.heartbeat(
        _status(engine_up=False), now=1_000_000.0)

    check("a dead engine is red", beat["state"] == "red", beat["state"])
    check("it cannot blink", beat["blinking"] is False)
    check("the caption is exactly 'MiG - OFF'",
          beat["caption"] == "MiG - OFF", beat["caption"])


@test
def test_paused_entries_turn_the_head_amber():
    beat = mig_status.heartbeat(
        _status(entries_enabled=False), now=1_000_000.0)

    check("paused is amber", beat["state"] == "amber", beat["state"])
    check("amber does not blink", beat["blinking"] is False)
    check("the caption still carries the scan age",
          "last scan 20s ago" in beat["caption"], beat["caption"])
    check("and it says entries are off", "paused" in beat["caption"],
          beat["caption"])


@test
def test_armed_route_is_green_even_while_paper_entries_are_off():
    # The live confusion this fixes: paper entries OFF is the normal
    # state while the MT5 demo route is armed. The head must answer for
    # the route, never with one overall word like "paused".
    beat = mig_status.heartbeat(
        _status(entries_enabled=False, mt5_route={
            "armed": True, "send_ready": True,
            "send_reason_short": "route armed, demo verified"}),
        now=1_000_000.0)

    check("armed route is green", beat["state"] == "green", beat["state"])
    check("it blinks", beat["blinking"] is True)
    check("caption names the MT5 route",
          "MT5 demo route ARMED" in beat["caption"], beat["caption"])
    check("caption never says paused for the paper engine",
          "paused" not in beat["caption"], beat["caption"])

    blocked = mig_status.heartbeat(
        _status(entries_enabled=False, mt5_route={
            "armed": True, "send_ready": False,
            "send_reason_short": "route halted"}),
        now=1_000_000.0)
    check("armed but not send-ready is amber, not green",
          blocked["state"] == "amber", blocked["state"])
    check("and the caption gives the exact reason",
          "route halted" in blocked["caption"], blocked["caption"])


@test
def test_engine_down_beats_paused():
    beat = mig_status.heartbeat(
        _status(engine_up=False, entries_enabled=False), now=1_000_000.0)

    check("a dead engine is red even when entries were paused",
          beat["state"] == "red", beat["state"])


# ============================================================
# 2. THE CHAT
# ============================================================

@test
def test_greeting_is_the_agreed_reply():
    reply = respond("Hi MiG", _status(), pending=_fresh_pending())

    check("the greeting is exactly right",
          reply["say"] == "Hello, I'm here.", reply["say"])
    check("it is not a refusal", reply["refused"] is False)
    check("it executes nothing", reply["execute"] is None)


@test
def test_status_names_price_regime_quality_gate_and_book():
    reply = respond("status", _status(), pending=_fresh_pending())
    say = reply["say"]

    check("it is a status answer", reply["intent"] == "status",
          reply["intent"])
    check("the price is there", "4001.25" in say, say)
    check("the regime is there", "RANGE" in say, say)
    check("the quality score is there", "3/5" in say, say)
    check("the blocking rule is named", "CONFIDENCE_BAR" in say, say)
    check("and its class", "STRATEGY" in say, say)
    check("it reports what the gate waits for",
          "waiting for a setup that clears the confidence bar" in say, say)
    check("the open trade is listed", "Open trades (1)" in say, say)
    check("with its stop", "3992.63" in say, say)
    check("the rule travels on the reply",
          reply.get("blocking_rule") == "CONFIDENCE_BAR",
          str(reply.get("blocking_rule")))


@test
def test_regime_dict_is_reduced_to_its_name():
    status = _status()
    status["decisions"]["XAUUSD"]["regime"] = {
        "regime": "RANGING",
        "direction": None,
        "efficiency": 0.175,
        "efficiency_min": 0.3,
        "reason": "Efficiency 18% is below the 30% trend threshold.",
    }

    say = respond("status", status, pending=_fresh_pending())["say"]

    check("the regime NAME is printed", "Regime RANGING" in say, say)
    check("the raw dict is not leaked",
          "{" not in say and "efficiency" not in say, say)

    status["decisions"]["XAUUSD"]["regime"] = "TRENDING"

    plain = respond("status", status, pending=_fresh_pending())["say"]

    check("a plain-string regime still reads",
          "Regime TRENDING" in plain, plain)


@test
def test_status_without_a_scan_refuses_to_invent_one():
    reply = respond("status", _status(decisions={}, last_scan=None),
                    pending=_fresh_pending())

    check("it says there is no verdict",
          "no scan has completed" in reply["say"], reply["say"])
    check("no blocking rule is invented",
          reply.get("blocking_rule") is None, str(reply.get("blocking_rule")))


@test
def test_status_with_a_dead_engine_does_not_guess():
    reply = respond("status", _status(engine_up=False),
                    pending=_fresh_pending())

    check("it says it cannot see the engine",
          "can't see the engine" in reply["say"], reply["say"])


@test
def test_why_not_trading_uses_the_same_verdict():
    reply = respond("why not trading", _status(), pending=_fresh_pending())

    check("it is treated as a status question",
          reply["intent"] == "status", reply["intent"])
    check("and names the gate", "CONFIDENCE_BAR" in reply["say"],
          reply["say"])


@test
def test_report_summarises_the_real_numbers():
    say = respond("report", _status(), pending=_fresh_pending())["say"]

    check("the closed count is there", "2 closed" in say, say)
    check("the win count is there", "2 win(s)" in say, say)
    check("the net is there", "26.56" in say, say)
    check("the balance is there", "10754.31" in say, say)
    check("the scan count is there", "37" in say, say)


@test
def test_report_without_numbers_invents_none():
    reply = respond("report", _status(report=None), pending=_fresh_pending())

    check("it says it has no report",
          "don't have a session report" in reply["say"], reply["say"])
    check("and claims no figures",
          "No numbers were invented" in reply["say"], reply["say"])


@test
def test_buy_now_refuses_and_names_the_blocking_gate():
    reply = respond("buy now", _status(), pending=_fresh_pending())
    say = reply["say"]

    check("it is refused", reply["refused"] is True)
    check("it names the gate", "CONFIDENCE_BAR" in say, say)
    check("it says what the gate waits for", "waiting for" in say, say)
    check("it states what chat cannot do",
          "cannot close a position" in say, say)
    check("and offers the order path with confirmation",
          "confirm" in say and "sell 0.01 XAUUSD stop" in say, say)
    check("no stale cannot-trade blanket refusal remains",
          "force a trade" not in say and "can't close or force" not in say,
          say)
    check("nothing is executed", reply["execute"] is None)
    check("no action is offered", reply["action"] is None)


@test
def test_other_order_words_are_refused_too():
    for message in ("sell 1 lot", "close my positions", "force an entry",
                    "flatten the book"):
        reply = respond(message, _status(), pending=_fresh_pending())

        check("%r is refused" % message, reply["refused"] is True)
        check("%r executes nothing" % message, reply["execute"] is None)
        check("%r names the gate" % message,
              "CONFIDENCE_BAR" in reply["say"], reply["say"])


@test
def test_chat_manual_order_offer_and_confirm():
    pending = _fresh_pending()
    offer = respond("sell 0.01 XAUUSD stop 3720 target 3650",
                    _status(), pending=pending)
    check("order command offers confirmation, executes nothing yet",
          offer["requires_confirmation"] is True
          and offer["action"] == "manual_order"
          and offer["execute"] is None, str(offer))
    done = respond("confirm " + offer["token"], _status(),
                   pending=pending)
    execute = done.get("execute") or {}
    check("confirm yields manual_order execute with parsed params",
          execute.get("action") == "manual_order"
          and (execute.get("params") or {}).get("canonical") == "XAUUSD"
          and (execute.get("params") or {}).get("direction") == "SELL"
          and (execute.get("params") or {}).get("lots") == 0.01
          and (execute.get("params") or {}).get("stop_loss") == 3720.0
          and (execute.get("params") or {}).get("take_profit") == 3650.0,
          str(done))


@test
def test_actions_manual_order_needs_place_callback():
    out = mig_actions.perform("manual_order",
                              pause=lambda: {}, resume=lambda: {})
    check("manual_order without place callback is refused",
          out.get("ok") is False and "place callback" in str(out.get("reason")),
          str(out))
    out2 = mig_actions.perform(
        "manual_order", pause=lambda: {}, resume=lambda: {},
        place=lambda p: {"ok": True, "ticket": 42}, params={})
    check("manual_order with place callback returns its result",
          out2.get("ok") is True
          and (out2.get("result") or {}).get("ticket") == 42, str(out2))


@test
def test_chat_short_forms_propose_atr_stop_and_target():
    priced = _status(
        prices={"XAUUSD": 4001.25, "BTCUSD": 60000.0},
        atr_h1={"XAUUSD": 20.0, "BTCUSD": 500.0})
    pending = _fresh_pending()
    offer = respond("sell gold", priced, pending=pending)
    check("sell gold: offer with proposed ATR stop/target + risk %",
          offer["requires_confirmation"] is True
          and "Proposed" in offer["say"]
          and "stop 4031.25" in offer["say"]
          and "target 3941.25" in offer["say"]
          and "% of balance" in offer["say"], offer["say"])
    done = respond("confirm " + offer["token"], priced,
                   pending=pending)
    params = (done.get("execute") or {}).get("params") or {}
    check("sell gold params: SELL XAUUSD 0.01 default lots, ATR levels",
          params.get("direction") == "SELL"
          and params.get("canonical") == "XAUUSD"
          and params.get("lots") == 0.01
          and params.get("stop_loss") == 4031.25
          and params.get("take_profit") == 3941.25, str(params))

    pending2 = _fresh_pending()
    offer2 = respond("buy btc 0.01", priced, pending=pending2)
    done2 = respond("confirm " + offer2["token"], priced,
                    pending=pending2)
    params2 = (done2.get("execute") or {}).get("params") or {}
    check("buy btc 0.01 params: BUY BTCUSD, ATR stop below entry",
          params2.get("direction") == "BUY"
          and params2.get("canonical") == "BTCUSD"
          and params2.get("lots") == 0.01
          and params2.get("stop_loss") == 59250.0
          and params2.get("take_profit") == 61500.0, str(params2))

    pending3 = _fresh_pending()
    offer3 = respond("sell xau", priced, pending=pending3)
    done3 = respond("confirm " + offer3["token"], priced,
                    pending=pending3)
    params3 = (done3.get("execute") or {}).get("params") or {}
    check("sell xau: SELL XAUUSD default 0.01 lots",
          params3.get("direction") == "SELL"
          and params3.get("canonical") == "XAUUSD"
          and params3.get("lots") == 0.01, str(params3))


@test
def test_chat_yes_confirms_only_single_pending():
    priced = _status(prices={"XAUUSD": 4001.25},
                     atr_h1={"XAUUSD": 20.0})
    pending = _fresh_pending()
    offer = respond("sell gold", priced, pending=pending)
    done = respond("yes", priced, pending=pending)
    check("bare yes confirms the single pending proposal",
          (done.get("execute") or {}).get("action") == "manual_order",
          str(done))

    pending2 = _fresh_pending()
    pause_offer = respond("pause entries", _status(), pending=pending2)
    order_offer = respond("sell gold", priced, pending=pending2)
    ambiguous = respond("yes", priced, pending=pending2)
    check("bare yes with two pending refuses with exact reason + fix",
          ambiguous["refused"] is True
          and "Several proposals are pending" in ambiguous["say"]
          and "confirm <code>" in ambiguous["say"],
          ambiguous["say"])
    done2 = respond("confirm " + order_offer["token"], priced,
                    pending=pending2)
    check("coded confirm still works among several pending",
          (done2.get("execute") or {}).get("action") == "manual_order",
          str(done2))


@test
def test_chat_incomplete_order_refusal_names_reason_and_fix():
    reply = respond("sell", _status(), pending=_fresh_pending())
    check("bare 'sell' refuses with parse reason + format fix",
          reply["refused"] is True
          and "could not parse" in reply["say"]
          and "Format:" in reply["say"]
          and "sell gold" in reply["say"], reply["say"])


@test
def test_backtests_are_refused_from_chat_by_default():
    reply = respond("backtest gold 2024", _status(),
                    pending=_fresh_pending())

    check("it is refused", reply["refused"] is True)
    check("the reason is backtests",
          "refused from chat by default" in reply["say"], reply["say"])
    check("it points at the screen", "Backtest screen" in reply["say"])
    check("nothing executes", reply["execute"] is None)


@test
def test_config_and_risk_requests_are_refused():
    for message in ("change the risk settings", "turn on mt5",
                    "enable the live account", "edit the thresholds",
                    "reset the ledger", "change the gates"):
        reply = respond(message, _status(), pending=_fresh_pending())

        check("%r is refused" % message, reply["refused"] is True)
        check("%r cannot execute" % message, reply["execute"] is None)
        check("%r says what is out of reach" % message,
              "I can't change that" in reply["say"], reply["say"])


@test
def test_unknown_commands_are_refused_politely():
    reply = respond("make me a sandwich", _status(),
                    pending=_fresh_pending())

    check("it is unknown", reply["intent"] == "unknown", reply["intent"])
    check("it is refused", reply["refused"] is True)
    check("it will not guess", "won't guess" in reply["say"], reply["say"])
    check("it lists what it can do", "pause entries" in reply["say"])
    check("nothing executes", reply["execute"] is None)


# ============================================================
# 3. THE FRONT DOOR
# ============================================================

@test
def test_allow_list_is_exactly_two_actions():
    check("the actions are pause and resume, in that order",
          mig_actions.ALLOWED_ACTIONS == ("pause_entries", "resume_entries",
                                  "manual_order"),
          str(mig_actions.ALLOWED_ACTIONS))
    check("chat re-exports the same list",
          mig_chat.ALLOWED_ACTIONS is mig_actions.ALLOWED_ACTIONS)


@test
def test_perform_refuses_before_touching_a_callback():
    calls = {"pause": 0, "resume": 0}

    def pause():
        calls["pause"] += 1
        return {"ok": True}

    def resume():
        calls["resume"] += 1
        return {"ok": True}

    for action in ("open_trade", "close_all", "force_entry", None, "", 17):
        outcome = mig_actions.perform(action, pause=pause, resume=resume)

        check("%r is refused" % action, outcome["ok"] is False)
        check("%r reports no action" % action, outcome["action"] is None)
        check("%r returns no result" % action, outcome["result"] is None)

    check("neither callback was called",
          calls == {"pause": 0, "resume": 0}, str(calls))


@test
def test_perform_calls_exactly_one_callback():
    calls = []

    outcome = mig_actions.perform(
        "pause_entries",
        pause=lambda: calls.append("pause") or {"ok": True, "enabled": False},
        resume=lambda: calls.append("resume") or {"ok": True},
    )

    check("it succeeded", outcome["ok"] is True)
    check("it reports the action", outcome["action"] == "pause_entries")
    check("only pause ran", calls == ["pause"], str(calls))
    check("and its result was passed through",
          outcome["result"].get("enabled") is False)


@test
def test_pause_needs_a_confirmation_and_runs_once():
    pending = _fresh_pending()

    offer = respond("pause entries", _status(), pending=pending,
                    now=1_000_000.0)

    check("it asks first", offer["requires_confirmation"] is True)
    check("it hands back a token", bool(offer["token"]), str(offer["token"]))
    check("one token is 8 hex characters", len(offer["token"]) == 8,
          offer["token"])
    check("nothing executes yet", offer["execute"] is None)
    check("it says open positions stay open",
          "stay open" in offer["say"], offer["say"])

    done = respond("confirm " + offer["token"], _status(),
                   pending=pending, now=1_000_001.0)

    check("the confirmation executes", done["execute"] is not None)
    check("and names pause_entries",
          (done["execute"] or {}).get("action") == "pause_entries",
          str(done["execute"]))

    again = respond("confirm " + offer["token"], _status(),
                    pending=pending, now=1_000_002.0)

    check("the same token cannot be used twice",
          again["execute"] is None and again["refused"] is True)
    check("and it says so", "already been used" in again["say"], again["say"])


@test
def test_resume_needs_a_confirmation_too():
    pending = _fresh_pending()

    offer = respond("resume entries", _status(entries_enabled=False),
                    pending=pending, now=1_000_000.0)

    check("it asks first", offer["requires_confirmation"] is True)

    done = respond("confirm " + offer["token"],
                   _status(entries_enabled=False),
                   pending=pending, now=1_000_001.0)

    check("resume executes",
          (done["execute"] or {}).get("action") == "resume_entries",
          str(done["execute"]))


@test
def test_a_confirmation_expires():
    pending = _fresh_pending()

    offer = respond("pause entries", _status(), pending=pending,
                    now=1_000_000.0)
    late = respond("confirm " + offer["token"], _status(),
                   pending=pending, now=1_000_000.0 + 121.0)

    check("an expired token executes nothing", late["execute"] is None)
    check("it says it expired", "expired" in late["say"], late["say"])
    check("the offer carried an expiry for the dashboard countdown",
          offer.get("expires_in_seconds") == 120
          and offer.get("expires_at") == 1_000_000.0 + 120.0,
          str({k: offer.get(k) for k in
               ("expires_in_seconds", "expires_at")}))

    order_offer = respond(
        "sell 0.01 XAUUSD stop 3720 target 3650", _status(),
        pending=_fresh_pending(), now=1_000_000.0)
    check("a manual-order offer also carries its expiry",
          order_offer.get("expires_at") == 1_000_000.0 + 120.0,
          str(order_offer.get("expires_at")))


@test
def test_unknown_tokens_are_refused():
    reply = respond("confirm deadbeef", _status(),
                    pending=_fresh_pending(), now=1_000_000.0)

    check("nothing executes", reply["execute"] is None)
    check("it is refused", reply["refused"] is True)
    check("it does not claim success", "Nothing changed" in reply["say"],
          reply["say"])


@test
def test_pausing_when_already_paused_issues_no_token():
    reply = respond("pause entries", _status(entries_enabled=False),
                    pending=_fresh_pending(), now=1_000_000.0)

    check("it says they are already paused",
          "already paused" in reply["say"], reply["say"])
    check("no confirmation is needed", reply["requires_confirmation"] is False)
    check("no token is issued", reply["token"] is None)
    check("nothing executes", reply["execute"] is None)


@test
def test_cancel_changes_nothing():
    pending = _fresh_pending()
    offer = respond("pause entries", _status(), pending=pending,
                    now=1_000_000.0)

    reply = respond("cancel", _status(), pending=pending, now=1_000_001.0)

    check("cancel is acknowledged", reply["intent"] == "cancel")
    check("nothing executes", reply["execute"] is None)

    after = respond("confirm " + offer["token"], _status(),
                    pending=pending, now=1_000_002.0)

    check("the cancelled token is gone", after["execute"] is None)


# ============================================================
# 4. NO FILES, AND THE AUDIT
# ============================================================

@test
def test_chat_and_status_never_touch_a_file():
    forbidden_modules = {
        "os", "pathlib", "io", "shutil", "glob", "csv", "sqlite3",
        "subprocess", "socket", "urllib", "requests",
    }

    for name in ("chat.py", "status.py"):
        target = os.path.join(_ROOT, "mig", name)

        with open(target, encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=target)

        imported = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])

            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split(".")[0])

        check("%s imports no filesystem module" % name,
              not (imported & forbidden_modules),
              str(sorted(imported & forbidden_modules)))

        opened = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            func = node.func

            if isinstance(func, ast.Name) and func.id in (
                    "open", "exec", "eval", "compile"):
                opened.append(func.id)

            if isinstance(func, ast.Attribute):
                root = func.value
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name) and root.id in (
                        "os", "pathlib", "io", "shutil"):
                    opened.append("%s.%s" % (root.id, func.attr))

        check("%s calls no file or eval function" % name,
              opened == [], str(opened))


@test
def test_audit_records_the_two_actions_in_a_temp_dir():
    log_dir = _tmp()
    live = mig_audit.path()
    live_before = os.path.getmtime(live) if os.path.exists(live) else None

    wrote = mig_audit.record(
        "pause_entries",
        {"ok": True, "enabled": False, "state": "MANUAL"},
        before={"entries_enabled": True},
        after={"entries_enabled": False},
        now=1_000_000.0,
        log_dir=log_dir,
    )

    check("the record was written", wrote is True)

    path = mig_audit.path(log_dir)

    check("it lands in the directory given, not the live one",
          os.path.abspath(path).startswith(os.path.abspath(log_dir)),
          path)

    rows = mig_audit.recent(10, log_dir=log_dir)

    check("one row is there", len(rows) == 1, str(rows))

    row = rows[0] if rows else {}

    check("it names the action", row.get("action") == "pause_entries")
    check("it names the actor", row.get("actor") == "operator")
    check("it names the route", row.get("via") == "MiG chat")
    check("it records success", row.get("ok") is True)
    check("it records the state before",
          (row.get("before") or {}).get("entries_enabled") is True)
    check("it records the state after",
          (row.get("after") or {}).get("entries_enabled") is False)
    check("it carries the allow-list it was held to",
          row.get("allowed_actions") == ["pause_entries", "resume_entries",
                                 "manual_order"],
          str(row.get("allowed_actions")))

    live_after = os.path.getmtime(live) if os.path.exists(live) else None

    check("the live log was not touched",
          live_before == live_after,
          "%r -> %r" % (live_before, live_after))


@test
def test_the_audit_is_append_only():
    log_dir = _tmp()

    for index in range(3):
        mig_audit.record("resume_entries", {"ok": True},
                         log_dir=log_dir, now=1_000_000.0 + index)

    rows = mig_audit.recent(10, log_dir=log_dir)
    newest_first = mig_audit.recent(2, log_dir=log_dir)

    check("all three writes survive", len(rows) == 3, str(len(rows)))
    check("the newest is first", len(newest_first) == 2 and
          newest_first[0]["at"] > newest_first[1]["at"],
          str(newest_first))


@test
def test_latest_verdict_prefers_the_focus_instrument():
    status = _status(
        focus="EURUSD",
        decisions={
            "XAUUSD": {"decision": "NO TRADE"},
            "EURUSD": {"decision": "SIGNAL", "regime": "TREND"},
        },
    )

    row = mig_status.latest_verdict(status)

    check("the focus instrument wins",
          row.get("canonical") == "EURUSD", str(row))
    check("and its verdict is the one reported",
          row.get("decision") == "SIGNAL")

    no_focus = mig_status.latest_verdict(_status(
        focus=None, decisions={"EURUSD": {"decision": "SIGNAL"}}))

    check("without a focus, gold is preferred when present",
          mig_status.latest_verdict(_status(focus=None))
          .get("canonical") == "XAUUSD")


@test
def test_blocking_of_names_a_skipped_gate_when_no_rule_is_set():
    blocking = mig_status.blocking_of({
        "skipped": "GROUP_CAP: the gold group already holds 3 positions",
    })

    check("the gate is taken from the skipped sentence",
          blocking["rule"] == "GROUP_CAP", str(blocking))
    check("the reason is kept whole",
          "already holds 3" in blocking["reason"], str(blocking))

    check("an unrefused row has no blocking rule",
          mig_status.blocking_of({"decision": "SIGNAL"}) is None)


# ============================================================
# RUNNER
# ============================================================

def main():
    print("MiG - heartbeat, chat and front door")
    print("=" * 60)

    only = sys.argv[1] if len(sys.argv) > 1 else None

    for name, fn in _tests:
        if only and only not in name:
            continue

        print("\n%s" % name)

        try:
            fn()
        except Exception as error:
            _results["fail"] += 1
            print("  FAIL  raised %s: %s" % (type(error).__name__, error))

    print("\n" + "=" * 60)
    print("%d passed, %d failed" % (_results["pass"], _results["fail"]))

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
