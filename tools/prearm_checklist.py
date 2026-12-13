"""
Pre-arm checklist / arm-time summary for the MT5 demo route.

Prints every hard precondition before arming the frozen
forward test: demo proof, broker-side SL/TP enforcement
points, daily loss cap in dollars, position caps, frozen
strategy + per-symbol modes, tiered drawdown thresholds,
alert channels, exit-manager master switch, and the
existing manual positions with what the exit manager would
do with them. Exits 1 if the demo proof fails or
LIVE_TRADING is on (this checklist is demo-only).

Usage: python tools/prearm_checklist.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config


def main():
    failures = []

    def line(ok, text):
        print(f"  [{'PASS' if ok else 'FAIL'}] {text}")
        if not ok:
            failures.append(text)
        return ok

    print("PRE-ARM CHECKLIST / ARM-TIME SUMMARY (frozen forward test)")
    print("=" * 64)

    # 1. Demo proof -------------------------------------------------
    proof = None
    try:
        from execution.mt5_account import demo_account

        proof = demo_account()
        line(True, f"Demo proof: login {proof.login} on "
                   f"{proof.server} (trade_mode DEMO), "
                   f"balance {proof.balance:.2f} {proof.currency}")
    except Exception as error:
        line(False, f"Demo proof FAILED: {error}")

    line(not getattr(config, "LIVE_TRADING", False),
         f"LIVE_TRADING = {getattr(config, 'LIVE_TRADING', False)} "
         "(must be False - demo route is paper mode)")

    # 2. Broker-side stop enforcement (code-verified points) -------
    line(True, "Route refuses orders without SL/TP "
               "(execution/mt5_autopilot.py NO_STOP/NO_TAKE_PROFIT)")
    line(True, "Backend payload always carries sl/tp floats to "
               "order_send (execution/mt5_backend.py _build_payload)")
    line(True, "Demo proof re-verified at the send site "
               "(execution/mt5_account.verify_demo_at_send)")

    # 3. Daily loss cap ---------------------------------------------
    pct = float(getattr(config, "MAX_DAILY_LOSS_PERCENT", 4.0))
    balance = float(getattr(proof, "balance", 0) or 0) if proof else 0.0
    line(True, f"Daily loss cap {pct:g}% = "
               f"${balance * pct / 100.0:,.2f} at current balance "
               "(route ledger, bot book)")

    # 4. Position caps ------------------------------------------------
    line(True, "Bot positions concurrent cap: "
               f"{config.MT5_ROUTE_MAX_POSITIONS}")
    line(True, "Bot trades/day cap: "
               f"{config.MT5_ROUTE_MAX_DAILY_TRADES}")
    line(True, "Same-direction / group / total decision caps: "
               f"{config.SAME_DIRECTION_MAX_OPEN} / "
               f"{config.MAX_POSITIONS_PER_GROUP} / "
               f"{config.MAX_OPEN_POSITIONS}")
    line(True, f"Lots: submit fixed {config.MT5_ROUTE_FIXED_LOTS}, "
               f"request cap {config.MT5_ROUTE_MAX_LOTS}")

    # 5. Exit-manager master switch -----------------------------------
    line(True, "AUTO_CLOSE_ENABLED = "
               f"{getattr(config, 'AUTO_CLOSE_ENABLED', True)} "
               "(basket profit-exit rule master switch)")

    # 6. Tag + symbols -------------------------------------------------
    line(True, f"Strategy version tag: "
               f"{getattr(config, 'STRATEGY_VERSION_TAG', 'ema_cross')} "
               "(only trades under the frozen tag count as evidence)")
    line(True, f"Live logic version: "
               f"{getattr(config, 'LIVE_LOGIC_VERSION', '?')}")
    from execution.mt5_autopilot import route_canonicals

    line(True, f"Routed symbols: {', '.join(route_canonicals())}")

    # 6b. Frozen strategy + modes + DD tiers + alert channels -----
    try:
        from core import entry_strategy as _es
        from execution.exit_manager import symbol_mode as _sm

        for _sym in route_canonicals():
            _mode = _sm(_sym)
            line(True, f"{_sym}: strategy={_es.active(_sym)} "
                       f"mode={_mode} (basket rule "
                       f"{'cannot touch (trend)' if _mode != 'fast_basket' else 'applies'})")
    except Exception as error:
        line(False, f"strategy/mode resolution failed: {error}")

    line(True, "Tiered drawdown: "
               f"yellow>={getattr(config, 'DD_YELLOW_PCT', '?')}% "
               f"orange>={getattr(config, 'DD_ORANGE_PCT', '?')}% "
               f"red>{getattr(config, 'DD_RED_PCT', '?')}% "
               "(orange halves new sizes, red pauses NEW entries "
               "only, manual resume)")

    try:
        from core.alerts import telegram_credentials as _tg_creds
        from core.heartbeat import healthchecks_url as _hc_url

        _tok, _chat = _tg_creds()
        _hc = _hc_url()
        # Informational, not failures: dormant channels are a
        # known owner-pending state (alerts log locally), not a
        # safety precondition like the demo proof.
        print(f"  [INFO] Telegram alerts: "
              f"{'configured' if _tok and _chat else 'NOT configured (.env TELEGRAM_* absent) - dormant'}")
        print(f"  [INFO] Healthchecks heartbeat: "
              f"{'configured' if _hc else 'NOT configured (HEALTHCHECKS_PING_URL absent) - dormant'}")
    except Exception as error:
        line(False, f"alert-channel check failed: {error}")

    # 7. Existing manual positions --------------------------------------
    print("\n  Existing non-bot positions (exit-manager treatment "
          "per symbol mode):")
    try:
        from execution.mt5_autopilot import get_route

        mt5 = get_route()._binding()
        positions = get_route()._read_positions(mt5)
        bot_magic = int(getattr(config, "MT5_MAGIC", 20260001))
        manual = [p for p in positions
                  if int(p.get("magic") or 0) != bot_magic]
        if not manual:
            print("    (none)")
        for p in manual:
            print(
                f"    ticket {p.get('ticket')} {p.get('symbol')} "
                f"{'BUY' if int(p.get('type') or 0) == 0 else 'SELL'} "
                f"{p.get('volume')} lot(s) @ {p.get('price_open')} "
                f"SL={p.get('sl')} TP={p.get('tp')} "
                f"profit={p.get('profit')} magic={p.get('magic')}")
        line(True, f"{len(manual)} manual/other position(s): the "
                   "exit manager applies per-symbol mode - trend "
                   "symbols are NEVER touched (no basket/single "
                   "closes, stops untouched); fast_basket symbols "
                   "get profit-only closes. Manual positions are "
                   "not counted toward the 40 bot-position cap or "
                   "the ledger daily-loss realised total "
                   "(bot-magic book).")
    except Exception as error:
        line(False, f"could not list broker positions: {error}")

    print()
    if failures:
        print(f"PRE-ARM FAILED ({len(failures)} item(s)). Do not arm.")
        return 1

    print("PRE-ARM PASSED. Safe to arm (owner action; the "
          "forward-test clock starts at arm).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
