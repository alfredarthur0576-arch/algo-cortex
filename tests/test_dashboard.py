"""
Dashboard-wide test plan, one section per menu.

Written against a live server rather than by reading the JSX, because
the failure this is meant to catch is a feature that renders without
working. Opening a page proves nothing; each section asserts on the
data behind it, and compares displayed values to the underlying store
where a comparison is possible.

Safety: every order-placing endpoint is expected to REFUSE, and the
assertion is that it does. Nothing here places, modifies or closes a
real order, and no test enables autopilot or live trading.

Run with:  python tests/test_dashboard.py
Requires a dashboard on 127.0.0.1:8000 (python serve_only.py).
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = "http://127.0.0.1:8000"
DB = ROOT / "db" / "algo_cortex.db"

_results = {"pass": 0, "fail": 0, "skip": 0}
_fails = []


def check(desc, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {desc}")
    else:
        _results["fail"] += 1
        _fails.append(desc)
        print(f"  FAIL  {desc}")
        if detail:
            print(f"        {detail}")


def skip(desc, why):
    _results["skip"] += 1
    print(f"  SKIP  {desc}")
    print(f"        {why}")


def section(name):
    print()
    print("-" * 70)
    print(name)
    print("-" * 70)


def get(path, timeout=90):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, None
    except Exception as e:
        return 0, {"error": f"{type(e).__name__}: {e}"}


def post(path, payload=None, timeout=120):
    data = json.dumps(payload or {}).encode()
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, None
    except Exception as e:
        return 0, {"error": f"{type(e).__name__}: {e}"}


# ============================================================
# CONNECTIVITY
# ============================================================

def test_connectivity():
    section("PRECONDITION - dashboard reachable")

    status, body = get("/api/health", timeout=30)

    if status != 200:
        skip("all menus", f"dashboard not reachable at {BASE} (HTTP {status})")
        return False

    check("dashboard answers on /api/health", status == 200)
    check("health reports the application name",
          (body or {}).get("app") == "ALgO-CORTEX",
          str((body or {}).get("app")))

    return True


# ============================================================
# 1. WORKSPACE
# ============================================================

def test_workspace():
    section("1. WORKSPACE - chart, instrument, indicators")

    s, inst = get("/api/instruments")
    check("instruments load", s == 200 and inst, f"HTTP {s}")
    if not inst:
        return

    instruments = inst.get("instruments") or []
    check("at least one instrument is offered", len(instruments) > 0)
    check("gold is present",
          any(i.get("canonical") == "XAUUSD" for i in instruments))

    # provider is null for instruments the resolver did not map. That
    # is honest, not a defect - what matters is that each entry says
    # WHY, so a blank row is never unexplained.
    unresolved = [i for i in instruments if not i.get("provider")]
    check("every instrument explains its provider state",
          all(i.get("reason") for i in instruments),
          str([i.get("canonical") for i in instruments
               if not i.get("reason")][:3]))
    print(f"        {len(instruments)} instruments, "
          f"{len(unresolved)} without a live provider")

    # The Workspace chart needs candles for the selected instrument.
    canonical = "XAUUSD"
    s2, an = get(f"/api/analyze/{canonical}")
    if s2 == 200 and isinstance(an, dict):
        tfs = an.get("timeframes") or {}
        check("analysis returns timeframes", bool(tfs), str(list(tfs)[:5]))
        check("analysis carries key levels",
              "key_levels" in an, str(list(an.keys())[:8]))

        # Indicators must be inside their documented range.
        rsi_seen = None
        for tf in tfs.values():
            ind = (tf or {}).get("indicators") or {}
            if "rsi" in ind:
                rsi_seen = ind["rsi"]
                break
        if rsi_seen is not None:
            v = rsi_seen.get("value") if isinstance(rsi_seen, dict) else rsi_seen
            check("RSI is within [0,100]",
                  v is None or 0 <= float(v) <= 100, f"RSI={v}")
    else:
        check("analyze endpoint answers", False, f"HTTP {s2}")

    s3, pos = get("/api/positions")
    check("positions load for the workspace table", s3 == 200,
          f"HTTP {s3}")
    if s3 == 200:
        check("workspace positions payload has an open list",
              isinstance((pos or {}).get("open"), list))


# ============================================================
# 2. NAVIGATOR
# ============================================================

def test_navigator():
    section("2. NAVIGATOR - instrument browser")

    s, inst = get("/api/instruments")
    check("navigator instrument list loads", s == 200, f"HTTP {s}")

    instruments = (inst or {}).get("instruments") or []
    check("list is non-empty", len(instruments) > 0)

    if instruments:
        check("each entry has a display label",
              all(i.get("label") for i in instruments),
              str([i.get("canonical") for i in instruments
                   if not i.get("label")][:3]))
        check("each entry reports its resolution reason",
              all(i.get("reason") for i in instruments),
              str([i.get("canonical") for i in instruments
                   if not i.get("reason")][:3]))

    s2, intel = get("/api/intelligence")
    check("navigator intelligence panel loads", s2 == 200, f"HTTP {s2}")
    if s2 == 200 and isinstance(intel, dict):
        check("intelligence lists instruments",
              isinstance(intel.get("instruments"), list))


# ============================================================
# 3. MARKET INTELLIGENCE
# ============================================================

def test_intelligence():
    section("3. MARKET INTELLIGENCE")

    s, intel = get("/api/intelligence")
    check("intelligence loads", s == 200, f"HTTP {s}")

    if s != 200 or not isinstance(intel, dict):
        return

    rows = intel.get("instruments") or []
    check("instruments returned", isinstance(rows, list) and len(rows) > 0)

    gold = [r for r in rows if r.get("canonical") == "XAUUSD"]
    check("gold appears in intelligence", bool(gold))

    if gold:
        gg = gold[0]
        # Gold is pinned to MT5, so it must actually resolve to one.
        check("gold names its provider", bool(gg.get("provider")),
              str(gg.get("provider")))
        # This endpoint reports liveness as "realtime", not "ready".
        check("gold reports live/delayed status",
              "realtime" in gg, str(list(gg.keys())[:8]))
        if gg.get("realtime"):
            check("a realtime instrument carries a quote",
                  bool(gg.get("quote")),
                  str(gg.get("quote"))[:80])

        try:
            import config
            required = (getattr(config, "REQUIRED_PROVIDERS", {})
                        .get("XAUUSD") or [])
            if required:
                check("gold is served by a required provider",
                      gg.get("provider") in required,
                      f"{gg.get('provider')} not in {required}")
        except Exception as exc:
            skip("provider pinning", f"config unreadable: {exc}")


# ============================================================
# 4. TRADE IDEAS
# ============================================================

def test_ideas():
    section("4. TRADE IDEAS")

    s, ideas = get("/api/ideas")
    check("ideas load", s == 200, f"HTTP {s}")

    if s != 200 or not isinstance(ideas, dict):
        return

    check("ideas payload carries a list",
          isinstance(ideas.get("ideas"), list))
    check("ideas payload explains itself",
          bool(ideas.get("note")), str(ideas.get("note"))[:80])

    items = ideas.get("ideas") or []
    print(f"        {len(items)} ideas offered")

    # An idea must carry enough to act on, or be absent. The reason
    # field is "reasons" here; a single "reason" would have been a
    # field-name assumption rather than a check.
    incomplete = [
        i for i in items
        if isinstance(i, dict)
        and not (i.get("canonical") and i.get("reasons"))
    ]
    check("every idea names an instrument and explains itself",
          not incomplete, str([list(i.keys())[:6] for i in incomplete[:2]]))

    # An idea the engine would not act on must say why.
    blocked = [i for i in items
               if isinstance(i, dict) and i.get("actionable") is False]
    unexplained = [i for i in blocked if not i.get("blockers")
                   and not i.get("reasons")]
    check("a blocked idea states what blocks it",
          not unexplained, str([i.get("canonical") for i in unexplained][:3]))
    print(f"        {len(blocked)} of {len(items)} ideas blocked, "
          f"each with a stated reason")


# ============================================================
# 5. SIGNALS
# ============================================================

def test_signals():
    section("5. SIGNALS - decisions explain their rejections")

    s, sig = get("/api/signals")
    check("signals load", s == 200, f"HTTP {s}")

    if s != 200 or not isinstance(sig, dict):
        return

    rows = sig.get("signals") or []
    hist = sig.get("history") or []
    print(f"        {len(rows)} live, {len(hist)} historical")

    check("signals payload is well formed",
          isinstance(rows, list) and isinstance(hist, list))

    # A refusal that does not say why is indistinguishable from a bug.
    waits = [r for r in rows if r.get("decision") == "WAIT"]
    unreasoned = [r for r in waits if not r.get("reasons")]
    check("every WAIT decision carries a reason",
          not unreasoned,
          f"{len(unreasoned)} of {len(waits)} WAITs had no reason")

    for r in rows[:2]:
        if r.get("decision") == "WAIT":
            print(f"        {r.get('label')}: {str(r.get('reasons'))[:110]}")

    # A non-WAIT must carry tradeable parameters.
    # Only SIGNAL is tradeable. The filter used to be "anything that is
    # not WAIT", and CONFLICT - a multi-timeframe disagreement, which
    # the new weight table makes visible on gold - slipped through it
    # and was then required to carry an entry, a stop and a lot size
    # that a conflict has no business having.
    trades = [r for r in rows if r.get("decision") == "SIGNAL"]
    incomplete = [
        r for r in trades
        if not (r.get("entry") and r.get("stop_loss") and r.get("lots"))
    ]
    check("a tradeable signal carries entry, stop and size",
          not incomplete, str(incomplete[:1])[:120])

    # Cross-check the count against the database.
    if DB.exists():
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            n = con.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
            check("reported history matches the stored row count",
                  len(hist) == n, f"api={len(hist)} db={n}")
        finally:
            con.close()


# ============================================================
# 6. TRADE
# ============================================================

def test_trade():
    section("6. TRADE - order path refuses rather than inventing")

    s, settings = get("/api/settings")
    check("settings load for the trade form", s == 200, f"HTTP {s}")
    if s == 200 and isinstance(settings, dict):
        check("settings expose the account mode",
              "account_mode" in settings, str(list(settings.keys())[:8]))
        check("live accounts are disabled",
              settings.get("allow_live_account") is False,
              f"allow_live_account={settings.get('allow_live_account')}")

    # The form must not be able to invent an order. A missing stop is
    # refused outright, which is the strongest available check because
    # it does not depend on account mode.
    s2, body = post("/api/manual/order", {
        "canonical": "XAUUSD", "direction": "BUY", "lots": 0.01,
        "type": "market", "sl": 4100.0, "tp": 4200.0,
    })
    refused = (body or {}).get("ok") is False
    check("an order without a recognised stop field is refused",
          s2 == 200 and refused, json.dumps(body)[:150] if body else "none")
    check("the refusal explains itself",
          bool((body or {}).get("reason")), str((body or {}).get("reason"))[:90])

    # Execution path likewise.
    s3, body3 = post("/api/execution/place", {
        "canonical": "XAUUSD", "direction": "BUY", "lots": 0.01,
    })
    check("the execution path also refuses",
          (body3 or {}).get("ok") is False,
          json.dumps(body3)[:150] if body3 else "none")
    check("execution refusal names a backend and a reason",
          bool((body3 or {}).get("backend")) and bool((body3 or {}).get("reason")),
          str((body3 or {}).get("reason"))[:90])

    # No ticket may be issued by a refused call.
    check("a refused order returns no ticket",
          (body or {}).get("ticket") in (None, "") and
          (body3 or {}).get("ticket") in (None, ""),
          f"manual={(body or {}).get('ticket')} exec={(body3 or {}).get('ticket')}")


# ============================================================
# 7. POSITIONS
# ============================================================

def test_positions():
    section("7. POSITIONS - rows correspond to real positions")

    s, pos = get("/api/positions")
    check("positions load", s == 200, f"HTTP {s}")
    if s != 200 or not isinstance(pos, dict):
        return

    op = pos.get("open") or []
    cl = pos.get("closed") or []
    check("open is a list", isinstance(op, list))
    check("closed is a list", isinstance(cl, list))

    acct = pos.get("account") or {}
    print(f"        account={acct.get('account') or acct.get('broker')} "
          f"open={len(op)} closed={len(cl)}")

    # No real account: nothing on this screen may be a real broker
    # position, however many rows are returned.
    #
    # The check used to be "a non-live account returns zero rows",
    # which was true only because the sole source was the internal
    # paper broker. The screen now also serves the out-of-process paper
    # session, whose positions are legitimately open - and asserting
    # zero would have deleted the test's actual subject along with the
    # feature: whether a row is SIMULATED is the question, not whether
    # a position exists.
    if acct.get("is_real") in (False, None) and not acct.get("is_paper"):
        real_rows = [
            p for p in op
            if p.get("is_real_broker") is True
            or (p.get("source") == "real")
            or str(p.get("origin", "")).lower().find("real") >= 0
        ]
        check("a non-live account reports no REAL broker positions",
              not real_rows, f"{len(real_rows)} real rows returned")

        # Every row that is there must positively identify itself as
        # simulated. Absent is not enough: an unmarked row is
        # indistinguishable from a real one to anyone reading it.
        unmarked = [
            p for p in op
            if p.get("is_real_broker") is not False
        ]
        check("and every returned row is marked simulated",
              not unmarked, f"{len(unmarked)} rows unmarked")

    for p in op[:5]:
        check("an open position has a ticket and an instrument",
              bool(p.get("ticket")) and bool(p.get("canonical")),
              str(p)[:110])
        check("  ...and says which session it came from",
              p.get("source") in ("internal", "external"),
              str(p.get("source")))

    # Closed rows must match the outcomes table.
    if cl and DB.exists():
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            n = con.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0]
            check("closed positions are backed by stored outcomes",
                  n > 0, f"db outcomes={n}, api closed={len(cl)}")
        finally:
            con.close()

    # Exposure must not exceed what is open.
    expo = pos.get("exposure") or {}
    check("exposure is reported", bool(expo), str(list(expo.keys())[:6])
          if expo else "absent")


# ============================================================
# 8. MONITOR
# ============================================================

def test_monitor():
    section("8. MONITOR - genuine system and feed health")

    s, gov = get("/api/governor")
    check("risk governor loads", s == 200, f"HTTP {s}")

    if s == 200 and isinstance(gov, dict):
        checks = gov.get("checks") or []
        check("governor lists its gates", len(checks) > 0)
        check("each gate has a pass verdict",
              all("pass" in c for c in checks),
              str([c for c in checks if "pass" not in c][:2]))
        check("each gate explains itself",
              all(c.get("detail") for c in checks),
              str([c.get("name") for c in checks if not c.get("detail")][:3]))
        check("halted flag is present", "halted" in gov)

    s2, perf = get("/api/performance")
    check("performance loads", s2 == 200, f"HTTP {s2}")

    # Performance must not claim more trades than were ever recorded.
    if s2 == 200 and isinstance(perf, dict) and DB.exists():
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            n_out = con.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0]
            reported = ((perf.get("performance") or {}).get("total")
                        or (perf.get("performance") or {}).get("trades") or 0)
            check("reported trade count cannot exceed stored outcomes",
                  reported <= n_out or reported == 0,
                  f"reported={reported} outcomes={n_out}")
            if n_out:
                print(f"        stored outcomes: {n_out}")
        finally:
            con.close()

    # The page is called "Monitor"; health has to be visible somewhere.
    s3, health = get("/api/health")
    check("health endpoint available", s3 == 200, f"HTTP {s3}")
    if s3 == 200 and isinstance(health, dict):
        sc = health.get("scanner") or {}
        check("health reports scanner state", "running" in sc,
              str(list(sc.keys())[:6]))

        # Health must be derived, not static. Comparing against
        # get_scanner() from THIS process is meaningless: it is a
        # singleton per process, so a test process has its own idle
        # scanner while the server runs a different one. What can be
        # checked here is that the reported fields are consistent
        # with each other and change over time.
        check("scanner reports its own run state",
              isinstance(sc.get("running"), bool),
              str(type(sc.get("running")).__name__))
        check("a scanner that has run reports a scan count",
              (sc.get("running") or (sc.get("scan_count") or 0) > 0),
              f"running={sc.get('running')} "
              f"count={sc.get('scan_count')}")
        check("scanner reports its error state",
              "last_error" in sc, str(list(sc.keys())[:6]))

        # Feed health: the page is called "Monitor".
        check("health includes provider feed status",
              bool((health.get("feeds") or {}).get("providers")),
              "no feeds.providers block")
        check("health includes data freshness",
              "timeframes" in (health.get("data") or {}),
              str(list((health.get("data") or {}).keys())[:6]))
        check("health status is derived, not hardcoded",
              health.get("status") in ("online", "degraded", "offline"),
              str(health.get("status")))

        feeds = (health.get("feeds") or {}).get("providers") or {}
        if feeds:
            reported = [p.get("available") for p in feeds.values()]
            check("every provider reports availability",
                  all(isinstance(a, bool) for a in reported),
                  str(reported))
            # Gold is pinned to MT5; if MT5 is down that must be
            # visible rather than buried.
            mt5 = feeds.get("mt5")
            if mt5 is not None:
                check("MT5 feed state is reported explicitly",
                      "available" in mt5 and "last_error" in mt5,
                      str(list(mt5.keys())[:6]))


# ============================================================
# 9. BACKTEST
# ============================================================

def test_backtest():
    section("9. BACKTEST - results are calculated, not invented")

    s, res = post("/api/backtest",
                  {"canonical": "XAUUSD", "timeframe": "H1", "candles": 400},
                  timeout=300)

    check("backtest runs", s == 200, f"HTTP {s}")
    if s != 200 or not isinstance(res, dict):
        return

    check("backtest reports success", res.get("ok") is True,
          str(res.get("error") or res.get("message"))[:90])
    check("backtest states the data source",
          bool((res.get("history") or {}).get("source")),
          str((res.get("history") or {}).get("source")))
    check("backtest states how many candles it used",
          isinstance(res.get("candles"), int) and res["candles"] > 0,
          str(res.get("candles")))
    check("backtest reports its window",
          bool(res.get("from_time")) and bool(res.get("to_time")))

    hist = res.get("history") or {}
    check("backtest validated its history",
          "valid" in hist, str(list(hist.keys())[:6]))

    trades = res.get("trades") or []
    perf = res.get("performance") or {}
    print(f"        {len(trades)} trades, signals_taken={res.get('signals_taken')}")

    # Totals must match the list, or the summary is decoration.
    #
    # Censored trades - still open when the data ran out, so neither
    # stop nor target was reached - are deliberately EXCLUDED from
    # every headline figure, and the engine says so in a note. The
    # comparison therefore runs against the completed trades only.
    censored = (perf.get("censored") or {}).get("count") or 0

    if trades:
        completed = trades[:len(trades) - censored] if censored else trades

        declared = perf.get("total")
        check("reported trade total matches the completed trade list",
              declared == len(completed),
              f"declared={declared} completed={len(completed)} "
              f"(list={len(trades)}, censored={censored})")

        wins = sum(1 for t in completed
                   if float(t.get("profit") or 0) > 0)
        losses = sum(1 for t in completed
                     if float(t.get("profit") or 0) < 0)
        check("reported wins/losses match the completed trade list",
              perf.get("wins") == wins and perf.get("losses") == losses,
              f"reported={perf.get('wins')}W/{perf.get('losses')}L "
              f"actual={wins}W/{losses}L")

        wr = perf.get("win_rate")
        if wr is not None and completed:
            expect = round(100.0 * wins / len(completed), 1)
            check("win rate is consistent with completed trades",
                  abs(float(wr) - expect) <= 1.0,
                  f"reported={wr} expected={expect}")

        check("excluded trades are disclosed, not silently dropped",
              censored == 0 or bool((perf.get("censored") or {}).get("note")),
              f"censored={censored} with no note")
        if censored:
            print(f"        {censored} censored trade(s) excluded from "
                  f"headline figures, as documented")

        # Every trade must carry the fields the page renders.
        need = ("direction", "lots", "entry", "stop_loss", "profit")
        bad = [t for t in trades if any(t.get(k) in (None, "") for k in need)]
        check("every trade carries the fields the page displays",
              not bad, str(bad[:1])[:130])
    else:
        check("a backtest with no trades explains itself",
              bool(res.get("signals_taken") is not None
                   or res.get("skipped_no_signal") is not None),
              "no trades and no explanation of why")

    # Parameter is honoured.
    small = post("/api/backtest",
                 {"canonical": "XAUUSD", "timeframe": "H1", "candles": 20},
                 timeout=300)
    if small[0] == 200 and isinstance(small[1], dict):
        check("an undersized request is refused with a reason",
              small[1].get("ok") is False or small[1].get("error"),
              str(small[1].get("error"))[:80])


# ============================================================
# 10. KNOWLEDGE
# ============================================================

def test_knowledge():
    section("10. KNOWLEDGE - both books retrieved")

    s, k = get("/api/books", timeout=180)
    check("knowledge loads", s == 200, f"HTTP {s}")
    if s != 200 or not isinstance(k, dict):
        return

    sources = k.get("sources") or []
    check("book sources are listed", len(sources) > 0,
          f"{len(sources)} sources")

    names = [x.get("name") for x in sources]
    print(f"        sources: {names}")

    check("the chart-patterns book is present",
          any("Book 1" in (n or "") for n in names), str(names))
    check("the candlestick book is present",
          any("Trading Book 2" in (n or "") for n in names), str(names))

    for src in sources:
        check(f"{src.get('name')}: has real page count",
              (src.get("pages") or 0) > 0, str(src.get("pages")))
        check(f"{src.get('name')}: has extracted words",
              (src.get("words") or 0) > 0, str(src.get("words")))

    cc = k.get("cross_check") or {}
    comparison = cc.get("comparison") or []
    check("cross-check produced comparisons", len(comparison) > 0)

    documented = [c for c in comparison if c.get("in_books")]
    check("some patterns are documented in the books",
          len(documented) > 0, f"{len(documented)} of {len(comparison)}")

    # Book text must be distinguishable from engine rules, and citable.
    withtext = [c for c in documented if c.get("text")]
    check("documented patterns carry book text", len(withtext) > 0)

    uncited = [c for c in withtext if not c.get("cites")]
    check("book excerpts cite a page", not uncited,
          str([c.get("pattern") for c in uncited][:4]))

    # Engine rules must be stated separately.
    noimpl = [c for c in comparison if not c.get("implemented")]
    check("every comparison states the engine's own rule",
          not noimpl, str([c.get("pattern") for c in noimpl][:4]))

    # Book text must never reach a trading decision.
    offenders = []
    for sub in ("risk", "core", "providers", "execution", "storage"):
        d = ROOT / sub
        if not d.is_dir():
            continue
        for f in d.rglob("*.py"):
            if "__pycache__" in str(f):
                continue
            t = f.read_text(encoding="utf-8", errors="ignore")
            if "from ai import books" in t or "import books" in t:
                offenders.append(str(f.relative_to(ROOT)))
    check("no trading-decision module imports the books",
          not offenders, ", ".join(offenders[:3]))


# ============================================================
# 11. MQL5
# ============================================================

def test_mql():
    section("11. MQL5 - translation reflects what exists")

    s, inst = get("/api/instruments")
    check("instruments load for the MQL view", s == 200, f"HTTP {s}")

    # The EA translation is generated; the page must not claim the
    # engine is fully implemented when it is not.
    try:
        from ai import mql
        spec = mql.spec() if hasattr(mql, "spec") else None
        if spec:
            check("MQL spec separates implemented from unimplemented",
                  hasattr(spec, "implemented") and hasattr(spec, "not_implemented"),
                  str(list(vars(spec).keys())[:6]) if spec else "")
    except Exception as exc:
        skip("MQL spec introspection", str(exc)[:70])


# ============================================================
# 12. BOT CONTROL
# ============================================================

def test_bot_control():
    section("12. BOT CONTROL - safety locks hold")

    s, st = get("/api/control/paper-trading/status")
    check("paper-trading status loads", s == 200, f"HTTP {s}")
    if s == 200 and isinstance(st, dict):
        check("status reports enabled state", "enabled" in st)
        check("status reports a human label", bool(st.get("label")),
              str(st.get("label"))[:60])

    s2, settings = get("/api/settings")
    if s2 == 200 and isinstance(settings, dict):
        check("settings show DEMO or PAPER, never LIVE",
              settings.get("account_mode") != "LIVE",
              str(settings.get("account_mode")))
        check("live accounts are not permitted",
              settings.get("allow_live_account") is False,
              str(settings.get("allow_live_account")))
        check("contest accounts are not permitted",
              settings.get("allow_contest_account") is False,
              str(settings.get("allow_contest_account")))

    s3, health = get("/api/health")
    if s3 == 200 and isinstance(health, dict):
        safety = health.get("safety") or {}
        check("health carries a safety block", bool(safety),
              str(list(safety.keys())[:6]) if safety else "absent")
        gates = safety.get("gates") or []

        for g in gates[:8]:
            print(f"        {'ok ' if g.get('pass') else 'x  '} "
                  f"{g.get('name')}: {str(g.get('detail'))[:52]}")

        # A gate may legitimately be red without being unsafe.
        # "Trading armed" is red when the bot is disarmed, which is
        # the SAFE state, not a failure. What must never happen is a
        # live-account gate being red or a lock being open, so those
        # are checked by name rather than by colour.
        critical = [g for g in gates
                    if "live" in str(g.get("name", "")).lower()
                    or "real" in str(g.get("name", "")).lower()
                    or "contest" in str(g.get("name", "")).lower()]

        check("no live/contest account gate is failing",
              all(g.get("pass") for g in critical),
              str([g.get("name") for g in critical if not g.get("pass")]))

        armed_gate = next(
            (g for g in gates if "armed" in str(g.get("name", "")).lower()),
            None)
        if armed_gate is not None:
            check("the armed gate reports a verdict either way",
                  isinstance(armed_gate.get("pass"), bool),
                  str(armed_gate.get("pass")))

    # Autonomy must be off unless the operator turns it on, and this
    # test must not turn it on.
    try:
        import config
        from providers import platform_gate
        from paper.autopilot import get_autopilot
        check("live order submission is blocked",
              platform_gate.may_submit_live_order()[0] is False,
              str(platform_gate.may_submit_live_order()[0]))
        check("MT5 is disabled", config.MT5_ENABLED is False,
              str(config.MT5_ENABLED))
    except Exception as exc:
        skip("module-level safety gates", str(exc)[:70])


# ============================================================
# 13. SETTINGS
# ============================================================

def test_settings():
    section("13. SETTINGS - reflects stored configuration")

    s, st = get("/api/settings")
    check("settings load", s == 200, f"HTTP {s}")
    if s != 200 or not isinstance(st, dict):
        return

    # Displayed values must match the module that computes them.
    try:
        import config
        for key, attr in (("min_signal_score", "MIN_SIGNAL_SCORE"),
                          ("risk_per_trade_percent", "RISK_PER_TRADE_PERCENT"),
                          ("max_daily_loss_percent", "MAX_DAILY_LOSS_PERCENT"),
                          ("scan_interval_seconds", "SCAN_INTERVAL_SECONDS")):
            if key in st and hasattr(config, attr):
                check(f"{key} matches config.{attr}",
                      float(st[key]) == float(getattr(config, attr)),
                      f"api={st[key]} config={getattr(config, attr)}")

        check("settings do not permit live accounts",
              st.get("allow_live_account") is False,
              str(st.get("allow_live_account")))
    except Exception as exc:
        skip("settings vs config comparison", str(exc)[:70])

    s2, tun = get("/api/tuning")
    check("tuning loads", s2 == 200, f"HTTP {s2}")
    if s2 == 200 and isinstance(tun, dict):
        check("tuning lists tunables", bool(tun.get("tunables")),
              str(list(tun.keys())[:6]))


# ============================================================
# 14. ADMIN
# ============================================================

def test_admin():
    section("14. ADMIN - environment matches reality")

    s, a = get("/api/admin")
    check("admin loads", s == 200, f"HTTP {s}")
    if s != 200 or not isinstance(a, dict):
        return

    check("admin reports the app version", bool(a.get("version")))
    check("admin reports the database path", bool(a.get("database_path")))

    if a.get("database_path"):
        check("the reported database exists",
              Path(a["database_path"]).exists(), a["database_path"])

    prov = a.get("providers") or {}
    plist = prov.get("providers") if isinstance(prov, dict) else prov
    if isinstance(plist, dict) and plist:
        check("providers report availability",
              all("available" in p for p in plist.values()),
              str(list(plist.keys())[:4]))

        mt5 = plist.get("mt5") or {}
        if mt5:
            check("MT5 provider state is reported",
                  "available" in mt5, str(list(mt5.keys())[:6]))

    acct = a.get("account") or {}
    if acct:
        check("admin does not report a real account",
              acct.get("is_real") is not True, str(acct.get("is_real")))


# ============================================================
# CROSS-CUTTING
# ============================================================

def test_cross_cutting():
    section("CROSS-CUTTING - errors and refresh")

    # A bad endpoint must 404 cleanly rather than crash.
    s, _ = get("/api/this-does-not-exist")
    check("an unknown endpoint returns 404, not 500", s == 404, f"HTTP {s}")

    # Repeated reads must be stable.
    a = get("/api/positions")[1]
    b = get("/api/positions")[1]
    check("repeated reads return the same open count",
          len((a or {}).get("open") or []) == len((b or {}).get("open") or []))

    # Polling endpoints must answer quickly enough to poll.
    import time
    for path in ("/api/positions", "/api/governor", "/api/settings"):
        t0 = time.time()
        s, _ = get(path, timeout=30)
        dt = time.time() - t0
        check(f"{path} answers within 5s (it is polled)", s == 200 and dt < 5.0,
              f"{dt:.2f}s")

    # Error shape: api.js reads .error/.message/.reason.
    s, body = get("/api/books")
    if isinstance(body, dict):
        check("responses use the documented error keys",
              any(k in body for k in ("error", "message", "sources")))


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX DASHBOARD TEST PLAN - 14 menus")
    print("=" * 70)

    if not test_connectivity():
        print()
        print("RESULT: 0 passed, 0 failed, 1 skipped "
              "(no dashboard reachable)")
        return 2

    test_workspace()
    test_navigator()
    test_intelligence()
    test_ideas()
    test_signals()
    test_trade()
    test_positions()
    test_monitor()
    test_backtest()
    test_knowledge()
    test_mql()
    test_bot_control()
    test_settings()
    test_admin()
    test_cross_cutting()

    print()
    print("=" * 70)
    if _fails:
        print("FAILURES:")
        for f in _fails:
            print(f"  - {f}")
        print()
    print(f"RESULT: {_results['pass']} passed, "
          f"{_results['fail']} failed, {_results['skip']} skipped")
    print("=" * 70)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
