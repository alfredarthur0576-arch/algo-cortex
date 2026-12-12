"""
ALgO-CORTEX - Entry Point
==========================

    python run.py

Connects to the data providers and starts the dashboard.

The bot does not open itself. It boots disarmed with dry run on,
and TRADING_ENABLED is False in config.py. Arming is a deliberate
action from the Bot Control screen, and only after the safety gates
pass.

With no broker connected it runs against the free keyless providers
and the simulated paper account, so there is nothing to log into
before first use.
"""

import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import config

# The reversible paper-learning experiment, if it is switched on.
#
# Imported for its side effect: with ALGOCORTEX_EXPERIMENT set it
# applies the profile at import time, so a freshly started engine picks
# it up. `on()` alone could not do that - it changed only the process
# that ran it, and the restart that was meant to activate the profile
# was the very thing that discarded it.
#
# With the flag absent this is a no-op and the shipped strategy stands.
try:
    import experiment  # noqa: F401
except Exception:
    pass

# The explorer profile, same arrangement: imported for its import-time
# reconciliation, so a fresh engine agrees with the disk record before
# it decides anything. Also where the "two profiles are active" halt is
# raised.
try:
    import explorer  # noqa: F401
except Exception:
    pass

from core import guard
from core import session as session_filters
from paper.broker import get_broker
from providers import resolver
from storage.db import get_db


# ============================================================
# STARTUP
# ============================================================

def discover():
    """
    Match every instrument against a provider and report honestly.
    """
    print("Resolving data sources...")

    status = resolver.provider_status()

    for name, provider in sorted(status["providers"].items()):
        mark = "ok" if provider["available"] else "unavailable"
        # note is provider-specific, so not every provider has one.
        note = provider.get("note", "")
        print(f"  {name:<9} {mark:<13} {note}")

    print()
    print(f"  Mode {status['mode']}, "
          f"{status['resolved_count']}/{status['total']} instruments matched")
    print()

    if status["assignment"]:
        print("  MATCHED")
        print("  " + "-" * 52)

        for canonical, info in sorted(status["assignment"].items()):
            label = config.INSTRUMENTS[canonical]["label"]
            real = "real-time" if info["realtime"] else "delayed"
            print(f"  {label:<18} {canonical:<9} {info['provider']:<9} {real}")

        print()

    if status["unresolved"]:
        print("  NOT MATCHED")
        print("  " + "-" * 52)

        for item in status["unresolved"]:
            print(f"  {item['label']:<18} {item['canonical']}")
            print(f"    {item['reason']}")

        print()

    return status


def show_account():
    """
    The account and every safety gate.
    """
    summary = get_broker().summary()

    print("  ACCOUNT")
    print("  " + "-" * 52)
    print(f"  Type          {summary['account']} ({summary['broker']})")
    print(f"  Currency      {summary['currency']}")
    print(f"  Balance       {summary['balance']:.2f}")
    print(f"  Equity        {summary['equity']:.2f}")
    print(f"  Free margin   {summary['free_margin']:.2f}")
    print(f"  Leverage      1:{summary['leverage']}")
    print()

    print("  SAFETY GATES")
    print("  " + "-" * 52)

    for gate in guard.full_report()["gates"]:
        mark = "PASS" if gate["pass"] else "BLOCK"
        print(f"  [{mark:>5}]  {gate['name']}")
        print(f"           {gate['detail']}")

    print()


def show_instruments():
    """
    What will be traded, grouped by asset class.
    """
    labels = {
        "forex": "Major currency pairs",
        "metals": "Metals",
        "index": "Indices",
        "crypto": "Crypto",
        "stock": "Stocks",
    }

    groups = {}

    for canonical in config.enabled_instruments():
        spec = config.INSTRUMENTS[canonical]
        groups.setdefault(spec["group"], []).append(spec["label"])

    print("  INSTRUMENTS")
    print("  " + "-" * 52)

    for group, items in groups.items():
        session = config.session_for(group)
        print(f"  {labels.get(group, group.title())} ({session['label']})")
        print(f"    {', '.join(items)}")

    print()


def show_risk():
    print("  RISK")
    print("  " + "-" * 52)
    print(f"  Risk per trade      {config.RISK_PER_TRADE_PERCENT}%")
    print(f"  Daily loss limit    {config.MAX_DAILY_LOSS_PERCENT}%")
    print(f"  Consecutive limit   {config.MAX_CONSECUTIVE_LOSSES}")
    print(f"  Max positions       {config.MAX_OPEN_POSITIONS}")
    print(f"  Min reward:risk     {config.MIN_REWARD_RISK}")
    print(f"  Min signal score    {config.MIN_SIGNAL_SCORE}")
    print(f"  Min minutes to shut {config.MIN_MINUTES_TO_SESSION_CLOSE}")
    print()

    print("  SPREAD LIMITS (pips)")
    for group, limit in config.MAX_SPREAD_PIPS.items():
        print(f"    {group:<12} {limit}")

    print()


def _masked(key):
    """
    Show that a key exists without printing it.

    The last four characters are enough to tell two keys apart when
    you are checking you edited the right line, and useless to anyone
    who reads the log.
    """
    if not key:
        return "not set"

    return "*" * 8 + key[-4:]


def show_ai():
    from ai import analyst as ai_analyst
    from ai import openrouter

    print("  AI ANALYST")
    print("  " + "-" * 52)

    has_or = openrouter.is_configured()
    has_gemini = bool(config.GEMINI_API_KEY)

    if not has_or and not has_gemini:
        print("  No API key set. The bot works fully without it.")
        print("  To enable, create a .env file next to config.py:")
        print()
        print("      OPENROUTER_API_KEY=your_key_here")
        print()
        print("  Key: https://openrouter.ai/keys")
        print()
        return

    print(f"  Primary     {config.AI_PROVIDER}")
    print(f"  Fallback    {'on' if config.AI_FALLBACK_ENABLED else 'off'}"
          "  (used only when the primary fails)")

    print()
    print("  OpenRouter")
    print(f"    Model     {config.OPENROUTER_MODEL}")
    print(f"    Key       {_masked(config.OPENROUTER_API_KEY)}")
    print(f"    JSON mode {'on' if config.OPENROUTER_JSON_MODE else 'off'}"
          f"   Reasoning {config.AI_REASONING_EFFORT}")

    print()
    print("  Gemini  (fallback)")
    print(f"    Model     {config.GEMINI_MODEL}")
    print(f"    Key       {_masked(config.GEMINI_API_KEY)}")

    print()
    print(f"  Enabled     {config.AI_ENABLED}")
    print(f"  Veto power  {config.AI_VETO_WEIGHT} (0 = commentary only)")

    ready = [n for n in ("openrouter", "gemini")
             if (n == "openrouter" and has_or)
             or (n == "gemini" and has_gemini)]

    print(f"  Will answer {', '.join(ready)}")

    if config.AI_PROVIDER not in ready:
        print()
        print(f"  Note: AI_PROVIDER is '{config.AI_PROVIDER}' but that"
              " provider has no key, so it is skipped.")
        print("  Fix AI_PROVIDER in .env, or add the missing key.")

    print()


def show_sessions():
    print("  SESSIONS")
    print("  " + "-" * 52)

    for entry in session_filters.session_clocks():
        state = "OPEN" if entry["open"] else "shut"
        print(f"    {entry['label']:<10} {state}")

    print()


def show_state():
    """
    Restore the paper account before anything else looks at it.

    Printed because the outcome matters more than it looks: a position
    stopped out while the server was down is closed at its stop here,
    and if that happened it should be said plainly rather than
    discovered later as an unexplained gap in the trade record.
    """
    from paper import autopilot

    summary = autopilot.restore()

    if summary.get("restored"):
        print(f"  Paper account restored from {summary['path']}")
        print(f"    balance       {summary.get('balance')}")
        print(f"    open positions {summary['open_positions']}")

        for position in summary.get("positions") or []:
            marker = {
                "reopened": "re-marked",
                "stopped": "STOPPED while offline",
                "unpriced": "no quote available",
            }.get(position.get("action"), position.get("action"))

            print(f"      {position.get('canonical')} "
                  f"{marker}")

        for warning in summary.get("warnings") or []:
            print(f"    ! {warning}")

    else:
        for warning in summary.get("warnings") or []:
            print(f"  {warning}")

    print()


def show_state_legacy():
    """
    The starting state, stated plainly.

    ARMED used to mean only "the in-process switch is on", and the
    banner then said "Positions will be opened on the next scan". That
    reads as permission to reach a broker. It is not: MT5_ENABLED and
    ALLOW_LIVE_ACCOUNT are separate gates, and with both False the only
    positions opened are paper positions on a simulated account.

    That gap mattered. A banner that shouts ARMED next to a warning
    exclamation mark trains the reader to skim past it, and the one
    time it is genuinely telling the truth is the time they have
    already learned not to read it.

    So ARMED is now only ever printed when a broker order really is
    possible. Everything else says SAFE and says why.
    """
    can_reach_broker = bool(
        config.MT5_ENABLED and config.ALLOW_LIVE_ACCOUNT
    )

    print("  STARTING STATE")
    print("  " + "-" * 52)

    if can_reach_broker:
        print("  Trading      ARMED")
    elif not config.MT5_ENABLED:
        print("  Trading      SAFE - MT5 DISABLED")
    else:
        print("  Trading      DISARMED - live accounts not permitted")

    print(f"  Dry run      {'ON' if config.DRY_RUN else 'OFF'}")
    print(f"  MT5 routing  {'ENABLED' if config.MT5_ENABLED else 'DISABLED'}")
    print(f"  Live account {'PERMITTED' if config.ALLOW_LIVE_ACCOUNT else 'NOT PERMITTED'}")
    print()

    if not config.MT5_ENABLED:
        print("  PAPER MODE - MT5 DISABLED - No real orders possible.")
        print("    Every position this process opens is simulated on the")
        print("    internal paper account. No order can reach a broker.")
        print()

    elif config.MT5_ENABLED and not config.ALLOW_LIVE_ACCOUNT:
        print("  MT5 routing is on but live accounts are not permitted,")
        print("  so no real order can be placed.")
        print()

    if can_reach_broker and not config.DRY_RUN:
        print("  ! TRADING IS ARMED AND DRY RUN IS OFF.")
        print("    Positions will be opened on the next scan.")
        print()

    if not config.DRY_RUN and not config.TRADING_ENABLED:
        print("  Dry run is off but the bot is disarmed, so nothing will")
        print("  open. Arm it from Bot Control when you are ready.")
        print()

    if config.TRADING_ENABLED:
        print("  TRADING IS ENABLED IN config.py.")
        print("    Set TRADING_ENABLED = False to start disarmed.")
        print()


def verify_startup_demo_account():
    """
    Refuse to run against a non-demo MT5 account.

    The MT5 demo route is MiG's paper mode. With LIVE_TRADING off
    (the only gate for the real-account path), a reachable terminal
    must prove DEMO at startup - a live/contest login stops the boot
    here, in plain language. An unreachable terminal only warns: the
    dashboard and the internal paper broker run without MT5 by
    design, and the route preflight re-proves demo mode before it
    can arm.
    """
    from execution.mt5_account import LiveTradingBlocked, demo_account

    try:
        proof = demo_account()

    except LiveTradingBlocked as error:
        code = getattr(error, "code", "")

        if code in ("NOT_DEMO", "UNEXPECTED_SERVER"):
            print(f"  REFUSING TO START: {error}")
            print("  MiG trades only on a DEMO account while "
                  "LIVE_TRADING is False.")
            print()
            return False

        print(f"  MT5 demo check skipped ({code or 'unavailable'}): "
              f"{error}")
        print("  Continuing in paper/dashboard mode without a "
              "terminal; the route cannot arm until MT5 proves DEMO.")
        print()
        return True

    except Exception as error:
        print(f"  MT5 demo check skipped (error: {error}). Continuing "
              "in paper/dashboard mode without a terminal.")
        print()
        return True

    if not getattr(config, "LIVE_TRADING", False):
        print(f"  MT5 account verified DEMO: login "
              f"{getattr(proof, 'login', '?')} on "
              f"{getattr(proof, 'server', '?')} "
              "(LIVE_TRADING=False).")
        print()

    return True


def show_symbol_profiles():
    """
    Load config/symbols.yaml strictly and print the merged profile.

    A validation error is fatal: a typo'd profile must stop the boot
    here, loudly, instead of trading on defaults nobody chose.
    """
    import symbol_profiles

    try:
        profiles = symbol_profiles.load()
    except symbol_profiles.ProfileError as error:
        print(f"  REFUSING TO START: config/symbols.yaml is invalid.")
        print(f"  {error}")
        print()
        return False

    print("  Symbol profiles (config/symbols.yaml, merged):")
    for line in symbol_profiles.merged_summary(profiles):
        print(f"    {line}")
    print()

    return True


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 64)
    print(f"              {config.APP_NAME}  v{config.APP_VERSION}")
    print("           Candlestick analysis and trading")
    print("=" * 64)
    print()

    status = discover()

    if not status["resolved_count"]:
        print("  No instruments could be resolved against any provider.")
        print("  There is nothing to analyse. Check the messages above.")
        print()
        return 1

    show_account()
    show_instruments()
    show_sessions()
    show_risk()
    show_ai()
    show_state()
    show_state_legacy()

    if not show_symbol_profiles():
        return 1

    if not verify_startup_demo_account():
        return 1

    try:
        get_db().connect()
    except Exception as error:
        print(f"  Database could not be opened: {error}")
        return 1

    from server import serve
    from scanner import get_scanner

    if not (config.FRONTEND_BUILD / "index.html").exists():
        print("  Frontend is not built. Run:")
        print("    cd frontend")
        print("    npm install")
        print("    npm run build")
        print()

    get_scanner().start()

    serve()

    return 0


if __name__ == "__main__":
    sys.exit(main())