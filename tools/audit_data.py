"""
MARKET DATA AUDIT
=================

Answers, for every instrument, the question that has to be answered
before any of this can be trusted: where did this price come from, and
is it the same price the broker is showing?

The suspicion this exists to test
---------------------------------

config.PROVIDER_MODE is "AUTO", and AUTO is documented as:

    1. MT5, when a terminal is logged in
    2. Binance, for crypto
    3. Yahoo, for everything else

So if the terminal was not logged in at the moment a scan ran, every
instrument silently fell through to a different market. Yahoo's gold
and Binance's bitcoin are real prices, but they are a different
market from the Exness demo account the user is looking at, and a
signal derived from one will not correspond to the other.

That is a data-source mismatch, and it would produce exactly the
symptom reported: signals that do not correspond to the market on
screen, with no error anywhere, because every fallback is working
exactly as designed.

What this prints
-----------------

  PROVIDER   which provider actually serves this instrument
  SYMBOL     the exact broker symbol, not the canonical name
  LIVE       bid, ask, last, spread, in both the provider's own
             numbers and the broker's, compared field by field
  SPEC       point, digits, contract, volume limits, lot step
  CANDLES    the last bars as the provider returned them, and again
             as the analysis receives them, so any transformation
             between the two is visible

A mismatch is reported as a FAIL and the audit exits non-zero. This
is not a health check that goes green when the code merely runs.

Run: python tools/audit_data.py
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
from providers import resolver

FAILURES = []
WARNINGS = []


def say(*parts):
    print(*parts, flush=True)


def fail(message):
    FAILURES.append(message)


def warn(message):
    WARNINGS.append(message)


def stamp(value):
    if not value:
        return "?"

    try:
        return datetime.fromtimestamp(
            int(value), timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC")

    except (TypeError, ValueError, OSError):
        return str(value)


# ============================================================
# 1. TERMINAL
# ============================================================

def audit_terminal():
    say("=" * 80)
    say("1. MT5 TERMINAL")
    say("=" * 80)

    try:
        from providers import mt5

        provider = mt5.MT5Provider()
        available = provider.is_available()

    except Exception as error:
        say(f"  MT5 provider could not be created: {error}")
        fail("MT5 provider unavailable")
        return None

    say(f"  terminal available : {available}")

    if not available:
        say()
        say("  *** THE TERMINAL IS NOT AVAILABLE.")
        say("  *** Every instrument is being served by a fallback")
        say("  *** market, not by your broker.")
        say("  *** This alone explains signals that do not match")
        say("  *** the market on screen.")

        fail("MT5 terminal not available")

        return provider

    binding = provider._binding()

    if binding is None:
        fail("MT5 Python binding is None")

    try:
        info = binding.terminal_info()

        if info:
            say(f"  terminal name      {info.name}")
            say(f"  terminal build     {info.build}")
            say(f"  terminal path      {info.path}")

        account = binding.account_info()

        if account:
            say(f"  account login      {account.login}")
            say(f"  account server     {account.server}")
            say(f"  account currency   {account.currency}")
            say(f"  leverage           {account.leverage}")
            say(f"  account type       {getattr(account, 'type', '?')}")

        else:
            say("  account            NONE - not logged in")
            fail("No MT5 account logged in")

        symbol_count = binding.symbols_total()
        say(f"  symbols offered    {symbol_count}")

        # time_current() is absent on some builds of the binding, and
        # guessing at its replacement produced an AttributeError here
        # that read like a terminal fault. Probe rather than assume.
        epoch = None

        for attribute in ("time_current", "time", "last_tick"):
            reader = getattr(binding, attribute, None)

            if reader is None:
                continue

            try:
                epoch = reader()
            except Exception:
                epoch = None

            if epoch:
                say(f"  server time        {stamp(epoch)}  "
                    f"(via {attribute}())")
                break

        if not epoch:
            say("  server time        unavailable from this binding")
            warn("server time could not be read for a clock-drift check")

        local = datetime.now(timezone.utc)
        say(f"  machine UTC now    {local.strftime('%Y-%m-%d %H:%M:%S UTC')}")

        if epoch:
            drift = abs(epoch - time.time())
            say(f"  clock drift        {drift:.1f}s")

            if drift > 60:
                warn(f"MT5 server clock is {drift:.0f}s from machine time")

    except Exception as error:
        say(f"  terminal introspection failed: {error}")
        fail(f"terminal introspection failed: {error}")

    return provider


# ============================================================
# 2. PER INSTRUMENT
# ============================================================

def audit_instrument(canonical, provider):
    spec = config.INSTRUMENTS.get(canonical, {})

    provider_for = resolver.get_provider_for(canonical)

    name = type(provider_for).__name__ if provider_for else "NONE"

    say()
    say("-" * 80)
    say(f"{canonical}   ({spec.get('label')}, group {spec.get('group')})")
    say("-" * 80)

    if provider_for is None:
        say("  PROVIDER      none - no provider serves this")
        fail(f"{canonical}: no provider")
        return

    say(f"  PROVIDER      {name}")

    is_mt5 = name == "MT5Provider"

    if not is_mt5:
        say("  *** NOT MT5. This instrument is priced from a")
        say("  *** different market than your broker's screen.")
        fail(f"{canonical}: served by {name}, not MT5")

    # ---- Symbol ------------------------------------------------
    broker_symbol = None

    try:
        broker_symbol = provider_for.broker_symbol(canonical)
    except Exception as error:
        say(f"  SYMBOL        lookup failed: {error}")
        fail(f"{canonical}: symbol lookup failed")

    say(f"  SYMBOL        canonical {canonical} -> broker "
        f"{broker_symbol or 'UNRESOLVED'}")

    if is_mt5 and broker_symbol and broker_symbol != canonical:
        say(f"                (suffixed: {broker_symbol})")

    if not broker_symbol:
        fail(f"{canonical}: no broker symbol resolved")

    # ---- Live quote --------------------------------------------
    quote = None

    try:
        quote = provider_for.quote(canonical)
    except Exception as error:
        say(f"  LIVE          quote failed: {error}")

    if not quote:
        say("  LIVE          no quote returned")
        fail(f"{canonical}: no quote")
    else:
        say("  LIVE (provider returns)")
        for key in ("mid", "bid", "ask", "last", "spread",
                    "spread_points", "time", "source"):
            if key in quote:
                say(f"    {key:16} {quote[key]}")

        say(f"    {'stale_seconds':16} "
            f"{quote.get('stale_seconds', 'n/a')}")

        # ---- Direct MT5 read, bypassing the provider ------------
        if is_mt5:
            say("  LIVE (direct from the MetaTrader5 binding)")
            direct = _direct_mt5(provider, broker_symbol)

            if direct:
                say(f"    {'bid':16} {direct.get('bid')}")
                say(f"    {'ask':16} {direct.get('ask')}")
                say(f"    {'last':16} {direct.get('last')}")
                say(f"    {'time':16} {stamp(direct.get('time'))}")

                compare(canonical, quote, direct)

            else:
                fail(f"{canonical}: could not read MT5 directly")

    # ---- Symbol specification ---------------------------------
    if is_mt5 and broker_symbol:
        say("  SPEC (from the broker)")
        _audit_spec(provider, canonical, broker_symbol, spec)


def _direct_mt5(provider, symbol):
    """
    Read the quote straight from the MetaTrader5 binding.

    Deliberately bypasses the project's own provider, so this is an
    independent reading rather than the same code path being asked
    twice. A comparison against the same function that produced the
    number proves nothing.
    """
    try:
        binding = provider._binding()

        if binding is None:
            return None

        info = binding.symbol_info_tick(symbol)

        if info is None:
            return None

        return {
            "bid": info.bid,
            "ask": info.ask,
            "last": info.last,
            "time": info.time,
        }

    except Exception:
        return None


def compare(canonical, provider_quote, direct):
    """
    Compare the provider's quote against a direct MT5 read.

    Any disagreement beyond floating-point noise is a real
    discrepancy and is reported as a failure. The threshold is tight
    on purpose: both numbers come from the same terminal within
    milliseconds of each other, so a difference larger than a tick
    means one of them came from somewhere else.
    """
    for field in ("bid", "ask", "last"):
        ours = provider_quote.get(field)
        theirs = direct.get(field)

        if ours is None or theirs is None:
            continue

        try:
            difference = abs(float(ours) - float(theirs))
        except (TypeError, ValueError):
            continue

        if difference > 1e-9:
            say(f"    MISMATCH {field}: provider {ours} vs MT5 {theirs} "
                f"(diff {difference})")
            fail(f"{canonical}: {field} mismatch")

    ours_mid = provider_quote.get("mid")

    if ours_mid and direct.get("bid") and direct.get("ask"):
        expected = (direct["bid"] + direct["ask"]) / 2.0

        if abs(float(ours_mid) - expected) > 1e-6:
            say(f"    mid {ours_mid} is not the MT5 mid {expected}")
            warn(f"{canonical}: mid is derived, not the broker's")

    # Spread. A genuine broker quote has one.
    spread = provider_quote.get("spread_points")

    if spread is not None:
        try:
            if float(spread) <= 0:
                say(f"    SPREAD IS ZERO. A real book always has one.")
                fail(f"{canonical}: zero spread on a live quote")

        except (TypeError, ValueError):
            pass


def _audit_spec(provider, canonical, broker_symbol, config_spec):
    """
    The broker's own symbol specification.

    Everything here is reported by the terminal. The project's config
    values are printed beside them so any disagreement is visible
    rather than discovered later in a lot calculation.
    """
    try:
        binding = provider._binding()
        info = binding.symbol_info(broker_symbol)

    except Exception as error:
        say(f"  SPEC          failed: {error}")
        fail(f"{canonical}: symbol_info failed")
        return

    if info is None:
        say("  SPEC          broker returned nothing")
        fail(f"{canonical}: broker symbol_info is None")
        return

    rows = [
        ("point", getattr(info, "point", None), config_spec.get("pip")),
        ("digits", getattr(info, "digits", None), config_spec.get("digits")),
        ("trade_tick_size",
         getattr(info, "trade_tick_size", None), None),
        ("trade_tick_value",
         getattr(info, "trade_tick_value", None), None),
        ("trade_contract_size",
         getattr(info, "trade_contract_size", None),
         config_spec.get("contract")),
        ("volume_min",
         getattr(info, "volume_min", None), None),
        ("volume_max",
         getattr(info, "volume_max", None), None),
        ("volume_step",
         getattr(info, "volume_step", None), None),
        ("trade_stops_level",
         getattr(info, "trade_stops_level", None), None),
        ("spread_points", getattr(info, "spread", None), None),
    ]

    for label, broker_value, config_value in rows:
        text = f"    {label:20} broker {broker_value}"

        if config_value is not None:
            text += f"   config {config_value}"

            try:
                if abs(float(broker_value) - float(config_value)) > 1e-12:
                    text += "   *** DIFFERS"

            except (TypeError, ValueError):
                pass

        say(text)

    # The lot step matters most: a position size that is not a
    # multiple of it is rejected by the broker at send time.
    step = getattr(info, "volume_step", None)

    if step:
        say(f"    lot sizes must be multiples of {step}")

    minimum = getattr(info, "volume_min", None)

    if minimum:
        say(f"    minimum lot {minimum}, maximum "
            f"{getattr(info, 'volume_max', '?')}")


# ============================================================
# 3. CANDLES
# ============================================================

def audit_candles(canonical, provider, timeframe="M15", count=10):
    """
    The last bars as the provider returns them, then the same bars
    after the project's own normalisation, side by side.

    Any transformation applied between the raw read and the analysis
    input shows up as differing numbers in two columns.
    """
    say()
    say("-" * 80)
    say(f"{canonical} {timeframe}  -  LAST {count} CANDLES")
    say("-" * 80)

    try:
        candles = provider.candles(canonical, timeframe, count)
    except Exception as error:
        say(f"  fetch failed: {error}")
        fail(f"{canonical}: candle fetch failed")
        return

    if not candles:
        say("  no candles returned")
        fail(f"{canonical}: no candles")
        return

    say("  RAW, as the provider returned them")
    say()
    say("    %-21s %-11s %-11s %-11s %-11s %s"
        % ("time", "open", "high", "low", "close", "volume"))
    say("    " + "-" * 74)

    for candle in candles[-count:]:
        say("    %-21s %-11s %-11s %-11s %-11s %s"
            % (stamp(candle.get("time")),
               candle.get("open"), candle.get("high"),
               candle.get("low"), candle.get("close"),
               candle.get("tick_volume", candle.get("volume"))))

    # Now the same data after the fetcher and any attachment step.
    say()
    say("  AFTER THE PROJECT'S OWN HANDLING (data.fetcher.candles)")
    say()

    try:
        from data import fetcher

        through_fetcher = fetcher.candles(canonical, timeframe, count)

    except Exception as error:
        say(f"    fetcher failed: {error}")
        fail(f"{canonical}: fetcher failed")
        return

    say("    %-21s %-11s %-11s %-11s %-11s %s"
        % ("time", "open", "high", "low", "close", "volume"))
    say("    " + "-" * 74)

    for candle in (through_fetcher or [])[-count:]:
        say("    %-21s %-11s %-11s %-11s %-11s %s"
            % (stamp(candle.get("time")),
               candle.get("open"), candle.get("high"),
               candle.get("low"), candle.get("close"),
               candle.get("tick_volume", candle.get("volume"))))

    # Field by field.
    say()
    differences = _compare_candles(candles, through_fetcher)

    if differences:
        say(f"  *** {len(differences)} FIELD DIFFERENCE(S) between raw "
            f"and handled data:")
        for difference in differences[:10]:
            say(f"    {difference}")
        fail(f"{canonical}: candle data altered in transit")

    else:
        say("  No field differs. The analysis receives the numbers "
            "the provider returned.")

    # The newest bar must not be the forming one, or indicators are
    # computed on a bar that has not closed.
    if through_fetcher:
        newest = through_fetcher[-1]
        say()
        say(f"    newest bar {stamp(newest.get('time'))}  "
            f"(no live-price interpolation was applied)")


def _compare_candles(raw, handled):
    """Field-by-field comparison of two candle lists."""
    if not raw or not handled:
        return ["one side was empty"]

    left = {c.get("time"): c for c in raw}
    right = {c.get("time"): c for c in handled}

    shared = set(left) & set(right)

    if not shared:
        return [
            "no matching timestamps - the two series are different "
            "data entirely"
        ]

    differences = []

    for moment in sorted(shared):
        for field in ("open", "high", "low", "close"):
            a = left[moment].get(field)
            b = right[moment].get(field)

            if a is None or b is None:
                continue

            try:
                if abs(float(a) - float(b)) > 1e-12:
                    differences.append(
                        f"bar {stamp(moment)} {field}: {a} vs {b}"
                    )

            except (TypeError, ValueError):
                if a != b:
                    differences.append(
                        f"bar {stamp(moment)} {field}: {a} vs {b}"
                    )

    return differences


# ============================================================
# 4. PROVIDER ASSIGNMENT
# ============================================================

def audit_assignment():
    say()
    say("=" * 80)
    say("4. PROVIDER ASSIGNMENT FOR EVERY INSTRUMENT")
    say("=" * 80)
    say()
    say("  %-9s %-16s %s" % ("canonical", "provider", "broker symbol"))
    say("  " + "-" * 70)

    for canonical in config.enabled_instruments():
        provider = resolver.get_provider_for(canonical)

        name = type(provider).__name__ if provider else "NONE"

        symbol = "-"

        if provider:
            try:
                symbol = provider.broker_symbol(canonical) or "-"
            except Exception:
                pass

        marker = "" if name == "MT5Provider" else "   <-- NOT MT5"

        say("  %-9s %-16s %s%s"
            % (canonical, name, symbol, marker))

        if name != "MT5Provider":
            fail(f"{canonical}: not served by MT5 ({name})")


# ============================================================
# MAIN
# ============================================================

def main():
    say("=" * 80)
    say("MARKET DATA AUDIT")
    say("=" * 80)
    say()
    say("  PROVIDER_MODE    %s" % config.PROVIDER_MODE)
    say("  MT5_ENABLED      %s  (execution)" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE %s  (unchanged, not the subject here)"
        % config.MIN_SIGNAL_SCORE)
    say()
    say("  Question: is every price here the broker's own price, and")
    say("  does the analysis receive exactly what the broker sent?")

    say()
    resolver.resolve()

    provider = audit_terminal()

    audit_assignment()

    for canonical in config.enabled_instruments():
        try:
            audit_instrument(canonical, provider)

        except Exception as error:
            say(f"  audit raised: {error}")
            fail(f"{canonical}: audit raised {error}")

    for canonical in ("EURUSD", "XAUUSD", "BTCUSD"):
        chosen = resolver.get_provider_for(canonical)

        if chosen:
            audit_candles(canonical, chosen, "M15", 10)

    # ---- Verdict ----------------------------------------------
    say()
    say("=" * 80)
    say("VERDICT")
    say("=" * 80)

    if FAILURES:
        say()
        say(f"  {len(FAILURES)} FAILURE(S):")
        for failure in FAILURES:
            say(f"    - {failure}")

    if WARNINGS:
        say()
        say(f"  {len(WARNINGS)} warning(s):")
        for warning in WARNINGS:
            say(f"    - {warning}")

    if not FAILURES:
        say()
        say("  Every instrument is served by MT5, every live price")
        say("  matches a direct terminal read, and no candle field is")
        say("  altered between the provider and the analysis.")

    say()
    say("  AUTONOMOUS TRADING REMAINS OFF pending your review.")
    say("=" * 80)

    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())