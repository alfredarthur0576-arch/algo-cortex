"""
CORE UNIVERSE SYNCHRONISATION TEST
==================================

Proves, for each instrument in the initial trading universe, that the
price and candles ALgO-CORTEX acts on are the ones the Exness MT5
terminal reports, and that the data is fresh at the moment the
decision is made.

The universe
------------

    metals   XAUUSD  XAGUSD
    majors   EURUSD  GBPUSD  USDJPY  USDCHF  USDCAD  AUDUSD  NZDUSD

Nine instruments, narrowed deliberately and with Bitcoin excluded
entirely. Narrowing the universe is not a strategy change: every
instrument keeps the same analysis, the same score and the same
threshold. What changes is which instruments the scanner is permitted
to consider, so that a data fault on one symbol cannot contaminate a
result across twenty-one.

What is measured, per instrument
--------------------------------

  direct MT5 price        read straight from the MetaTrader5 binding
  ALgO provider price     read through providers.mt5
  difference              between the two, exactly
  MT5 tick time_msc       millisecond precision, the broker's own clock
  ALgO receive time       the instant ALgO holds the value
  data age                the difference, in milliseconds
  price changes           how many times the quote moved during the run
  mismatches              how many reads disagreed with the terminal
  spread availability     whether one can be obtained at all
  spread trust            whether it can be believed
  broker specification    digits, point, tick size, tick value,
                          contract size, volume min/max/step

Every check must be proven by measurement. A check that passes
because the code did not raise is not a pass, and this script exits
non-zero when any instrument fails.

Run:
    python tools/sync_test.py              30s per instrument
    python tools/sync_test.py --seconds 120
    python tools/sync_test.py XAUUSD EURUSD
"""

import io
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

# ============================================================
# THE UNIVERSE
# ============================================================
#
# Read from config rather than restated here, so the list this
# script proves is the list the scanner trades. A test that keeps
# its own copy of the universe eventually tests a universe nobody
# trades, and passes while saying nothing.

UNIVERSE = list(config.trading_universe())

REQUIRED_BROKER_SYMBOLS = {
    "XAUUSD": "XAUUSDz", "XAGUSD": "XAGUSDz", "EURUSD": "EURUSDz",
    "GBPUSD": "GBPUSDz", "USDJPY": "USDJPYz", "USDCHF": "USDCHFz",
    "USDCAD": "USDCADz", "AUDUSD": "AUDUSDz", "NZDUSD": "NZDUSDz",
}

INTERVAL = 1.0


def say(*parts):
    print(*parts, flush=True)


def now_ms():
    return datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3]


def clock(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime(
        "%H:%M:%S.%f"
    )[:-3]


# ============================================================
# PER INSTRUMENT
# ============================================================

def test_instrument(canonical, seconds):
    from providers import resolver

    provider = resolver.get_provider_for(canonical)

    if provider is None:
        return {
            "canonical": canonical,
            "pass": False,
            "reasons": ["no provider serves this instrument"],
        }

    from providers.mt5 import MT5Provider

    if not isinstance(provider, MT5Provider):
        return {
            "canonical": canonical,
            "pass": False,
            "reasons": [
                f"served by {type(provider).__name__}, not MT5"
            ],
        }

    symbol = provider.broker_symbol(canonical)
    binding = provider._binding()

    reasons = []

    # ---- Symbol ------------------------------------------------
    expected = REQUIRED_BROKER_SYMBOLS.get(canonical)

    symbol_ok = symbol == expected

    if not symbol_ok:
        reasons.append(
            f"broker symbol {symbol!r}, expected {expected!r}"
        )

    # ---- Specification ----------------------------------------
    info = binding.symbol_info(symbol)

    if info is None:
        return {
            "canonical": canonical,
            "broker_symbol": symbol,
            "pass": False,
            "reasons": reasons + ["symbol_info returned nothing"],
        }

    spec = {
        "digits": int(getattr(info, "digits", 0) or 0),
        "point": float(getattr(info, "point", 0) or 0),
        "tick_size": float(getattr(info, "trade_tick_size", 0) or 0),
        "tick_value": float(getattr(info, "trade_tick_value", 0) or 0),
        "contract": float(getattr(info, "trade_contract_size", 0) or 0),
        "volume_min": float(getattr(info, "volume_min", 0) or 0),
        "volume_max": float(getattr(info, "volume_max", 0) or 0),
        "volume_step": float(getattr(info, "volume_step", 0) or 0),
    }

    config_digits = int(config.INSTRUMENTS[canonical].get("digits", 0))

    spec_ok = True

    for field, value in spec.items():
        if value <= 0:
            spec_ok = False
            reasons.append(f"{field} is {value}, must be positive")

    if spec["digits"] != config_digits:
        spec_ok = False
        reasons.append(
            f"digits: broker {spec['digits']}, config {config_digits}"
        )

    # pip must be a whole multiple of point. Not required to equal
    # it: pip is point x 10 on a five-decimal pair and point x 100 on
    # gold, and the terminal does not publish pip at all.
    pip = float(config.INSTRUMENTS[canonical].get("pip") or 0)

    if spec["point"] > 0 and pip > 0:
        ratio = pip / spec["point"]

        if abs(ratio - round(ratio)) > 1e-6:
            spec_ok = False
            reasons.append(
                f"pip {pip} is not a whole multiple of point "
                f"{spec['point']}"
            )

    # ---- Live sampling ----------------------------------------
    samples = []
    mismatches = []
    prices_seen = set()
    msc_seen = set()
    ages = []
    spread_quotes = []
    spread_faults = []

    deadline = time.time() + seconds
    index = 0

    while time.time() < deadline:
        received = time.time()

        direct = binding.symbol_info_tick(symbol)
        quote = provider.quote(canonical)

        index += 1

        if direct is None or quote is None:
            time.sleep(INTERVAL)
            continue

        msc = int(getattr(direct, "time_msc", 0) or 0)

        age_ms = (received - msc / 1000.0) * 1000.0 if msc else None

        if age_ms is not None:
            ages.append(age_ms)

        prices_seen.add((direct.bid, direct.ask))
        msc_seen.add(msc)

        bid_difference = abs(float(quote["bid"]) - float(direct.bid))
        ask_difference = abs(float(quote["ask"]) - float(direct.ask))

        if bid_difference > 1e-9 or ask_difference > 1e-9:
            mismatches.append({
                "at": clock(received),
                "direct": (direct.bid, direct.ask),
                "algoto": (quote.get("bid"), quote.get("ask")),
            })

        spread_quotes.append(quote.get("spread_points"))

        if quote.get("spread_fault"):
            spread_faults.append(quote["spread_fault"])

        if len(samples) < 6 or index % 15 == 0:
            samples.append({
                "at": clock(received),
                "tick_msc": clock(msc / 1000.0) if msc else "-",
                "direct_bid": direct.bid,
                "direct_ask": direct.ask,
                "algo_bid": quote.get("bid"),
                "algo_ask": quote.get("ask"),
                "age_ms": age_ms,
                "diff": bid_difference,
            })

        time.sleep(INTERVAL)

    price_ok = not mismatches

    if mismatches:
        reasons.append(
            f"{len(mismatches)} price mismatch(es) against the terminal"
        )

    if not ages:
        reasons.append("no millisecond timestamps available")

    worst_age = max(ages) if ages else None

    age_ok = worst_age is not None and worst_age < 30000

    if not age_ok:
        reasons.append(
            f"worst data age {worst_age}ms exceeds 30,000ms"
            if worst_age else "no age could be measured"
        )

    movements = len(prices_seen)
    moved = movements > 1

    # Spread.
    spread_values = [s for s in spread_quotes if s is not None]
    spread_ok = bool(spread_values) and all(s > 0 for s in spread_values)
    spread_unique = sorted(set(spread_values))

    # Candles are compared once, here, so that the report and the
    # verdict cannot disagree with each other by reading the feed a
    # second time.
    try:
        candles_ok, candles_detail = test_candles(canonical)
    except Exception as error:
        candles_ok, candles_detail = False, f"raised: {error}"

    if not candles_ok:
        reasons.append(f"candles altered in transit: {candles_detail}")

    return {
        "canonical": canonical,
        "broker_symbol": symbol,
        "symbol_ok": symbol_ok,
        "spec": spec,
        "spec_ok": spec_ok,
        "candles_ok": candles_ok,
        "candles_detail": candles_detail,
        "samples": samples,
        "sample_count": index,
        "seconds": seconds,
        "price_ok": price_ok,
        "mismatches": mismatches,
        "age_ok": age_ok,
        "ages": ages,
        "worst_age": worst_age,
        "median_age": (
            sorted(ages)[len(ages) // 2] if ages else None
        ),
        "movements": movements,
        "moved": moved,
        "spread_values": spread_unique,
        "spread_ok": spread_ok,
        "spread_fault": spread_faults[0] if spread_faults else None,
        "pass": (
            symbol_ok and spec_ok and price_ok and age_ok
            and candles_ok and bool(ages)
        ),
        "tradeable": (
            symbol_ok and spec_ok and price_ok and age_ok
            and candles_ok and spread_ok
        ),
        "reasons": reasons,
    }


# ============================================================
# CANDLES
# ============================================================

def test_candles(canonical, timeframe="M15", count=10):
    from data import fetcher
    from providers import resolver

    provider = resolver.get_provider_for(canonical)

    raw = provider.candles(canonical, timeframe, count)
    handled = fetcher.candles(canonical, timeframe, count)

    if not raw or not handled:
        return False, "no candles"

    left = {c["time"]: c for c in raw}
    right = {c["time"]: c for c in handled}

    shared = set(left) & set(right)

    if not shared:
        return False, "no overlapping timestamps"

    differences = 0

    for moment in shared:
        for field in ("open", "high", "low", "close"):
            a, b = left[moment].get(field), right[moment].get(field)

            if a is None or b is None:
                continue

            try:
                if abs(float(a) - float(b)) > 1e-12:
                    differences += 1

            except (TypeError, ValueError):
                if a != b:
                    differences += 1

    if differences:
        return False, f"{differences} field difference(s)"

    return True, f"{len(shared)} bars identical"


# ============================================================
# REPORT
# ============================================================

def report(result):
    say()
    say("=" * 92)
    say(f"{result['canonical']}   ->   {result['broker_symbol']}")
    say("=" * 92)

    if not result.get("spec"):
        for reason in result["reasons"]:
            say(f"  FAIL  {reason}")
        return

    say("  %-30s %s" % ("symbol resolved correctly",
                        "yes" if result["symbol_ok"] else "NO"))

    say()
    say("  BROKER SPECIFICATION")
    say("    digits             %s" % result["spec"]["digits"])
    say("    point              %s" % result["spec"]["point"])
    say("    trade_tick_size    %s" % result["spec"]["tick_size"])
    say("    trade_tick_value   %s" % result["spec"]["tick_value"])
    say("    contract_size      %s" % result["spec"]["contract"])
    say("    volume_min         %s" % result["spec"]["volume_min"])
    say("    volume_max         %s" % result["spec"]["volume_max"])
    say("    volume_step        %s" % result["spec"]["volume_step"])

    say()
    say("  CANDLES  %s  (%s)"
        % ("identical" if result["candles_ok"] else "ALTERED",
           result["candles_detail"]))

    say()
    say("  LIVE SYNCHRONISATION   %d samples over %.0fs"
        % (result["sample_count"], result["seconds"]))
    say()
    say("    %-14s %-14s %-10s %-11s %-11s %-9s %s"
        % ("ALgO received", "MT5 tick time", "age ms", "MT5 bid",
           "ALgO bid", "diff", "MT5 ask"))
    say("    " + "-" * 86)

    for sample in result["samples"]:
        age = sample["age_ms"]
        say("    %-14s %-14s %-10s %-11s %-11s %-9s %s"
            % (sample["at"], sample["tick_msc"],
               "%.0f" % age if age is not None else "-",
               sample["direct_bid"], sample["algo_bid"],
               "%.0e" % sample["diff"], sample["direct_ask"]))

    say()
    say("    price mismatches   %d" % len(result["mismatches"]))
    say("    price changes      %d distinct quotes seen"
        % result["movements"])
    say("    market moved       %s"
        % ("yes" if result["moved"] else "NO - flat throughout"))
    say("    data age min       %.0f ms" % min(result["ages"]))
    say("    data age median    %.0f ms" % result["median_age"])
    say("    data age max       %.0f ms" % result["worst_age"])

    say()
    say("  SPREAD")
    say("    reported values    %s" % (result["spread_values"] or "none"))
    say("    available          %s"
        % ("yes" if result["spread_ok"] else "NO"))

    if result["spread_fault"]:
        say("    FAULT              %s" % result["spread_fault"])

    say()
    say("  VERDICT  %s" % ("PASS" if result["pass"] else "FAIL"))

    if result["pass"] and not result["spread_ok"]:
        say()
        say("  Data is trustworthy, but the spread is not.")
        say("  Autonomous trading would be BLOCKED for this")
        say("  instrument rather than guessing a spread.")

    for reason in result["reasons"]:
        say("  reason: %s" % reason)


# ============================================================
# MAIN
# ============================================================

def main():
    seconds = 30.0
    targets = []

    argv = sys.argv[1:]

    if "--seconds" in argv:
        position = argv.index("--seconds")
        seconds = float(argv[position + 1])
        argv = argv[:position] + argv[position + 2:]

    targets = [a.upper() for a in argv] or list(UNIVERSE)

    from providers import resolver

    say("=" * 92)
    say("CORE UNIVERSE SYNCHRONISATION TEST")
    say("=" * 92)
    say()
    say("  MT5_ENABLED        %s" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE   %s   (unchanged)" % config.MIN_SIGNAL_SCORE)
    say("  PROVIDER_MODE      %s" % config.PROVIDER_MODE)
    say()
    say("  universe           %d instruments" % len(targets))
    say("  seconds each       %.0f" % seconds)
    say()
    say("  Every price below is read twice: once straight from the")
    say("  terminal, once through ALgO-CORTEX. A PASS means the two")
    say("  agreed on every single sample.")

    resolver.resolve()

    # Terminal identity once, up front.
    from providers import mt5

    provider = mt5.MT5Provider()

    if provider.is_available():
        binding = provider._binding()
        info = binding.terminal_info()
        account = binding.account_info()

        say()
        say("  terminal           %s" % (info.name if info else "?"))
        say("  server             %s" % (account.server if account else "?"))
        say("  login              %s" % (account.login if account else "-"))

    results = []

    for canonical in targets:
        say()
        say("  sampling %s for %.0fs..." % (canonical, seconds))

        try:
            result = test_instrument(canonical, seconds)
        except Exception as error:
            result = {
                "canonical": canonical,
                "pass": False,
                "reasons": [f"raised: {error}"],
            }

        results.append(result)
        report(result)

    # ---- Per-instrument verdict --------------------------------
    say()
    say("=" * 92)
    say("PER-INSTRUMENT VERDICT")
    say("=" * 92)
    say()
    say("  %-9s %-11s %-8s %-9s %-8s %-9s %-8s %s"
        % ("instr", "symbol", "data", "price", "candles", "spread",
           "trade", "verdict"))
    say("  " + "-" * 88)

    overall_pass = True
    overall_tradeable = True

    for result in results:
        candles_ok = result.get("candles_ok", False)

        passed = result["pass"] and candles_ok
        tradeable = result.get("tradeable", False) and candles_ok

        overall_pass = overall_pass and passed
        overall_tradeable = overall_tradeable and tradeable

        say("  %-9s %-11s %-8s %-9s %-8s %-9s %-8s %s"
            % (result["canonical"],
               result.get("broker_symbol", "-")[:11],
               "PASS" if passed else "FAIL",
               "PASS" if result.get("price_ok") else "FAIL",
               "PASS" if candles_ok else "FAIL",
               "PASS" if result.get("spread_ok") else "FAIL",
               "yes" if tradeable else "NO",
               "PASS" if passed else "FAIL"))

    # ---- Overall ------------------------------------------------
    say()
    say("=" * 92)
    say("OVERALL VERDICT")
    say("=" * 92)
    say()
    say("  DATA INTEGRITY      %s   prices match the terminal, "
        "candles unaltered"
        % ("PASS" if overall_pass else "FAIL"))
    say("  SPREAD USABILITY    %s   %d of %d instruments"
        % ("PASS" if all(r.get("spread_ok") for r in results) else "FAIL",
           sum(1 for r in results if r.get("spread_ok")),
           len(results)))
    say("  TRADABLE UNIVERSE   %d of %d"
        % (sum(1 for r in results if r.get("tradeable")),
           len(results)))

    blocked = [r["canonical"] for r in results if not r.get("spread_ok")]

    if blocked:
        say()
        say("  Instruments with no trustworthy spread:")
        for name in blocked:
            say("    - %s" % name)
        say()
        say("  These would be BLOCKED for autonomous trading rather")
        say("  than given an invented spread.")

    say()
    say("  AUTONOMOUS TRADING REMAINS OFF.")
    say("  MT5_ENABLED = %s, MIN_SIGNAL_SCORE = %s, unchanged."
        % (config.MT5_ENABLED, config.MIN_SIGNAL_SCORE))
    say("=" * 92)

    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())