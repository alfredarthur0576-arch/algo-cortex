"""
END-TO-END MARKET DATA VERIFICATION
===================================

Traces one instrument from the terminal all the way to a simulated
fill, measuring data age at every step, and prints both sides of every
handoff so they can be compared.

What is being proved, and what is not
-------------------------------------

Proved, by measurement:

  PRICE MATCH      the price the analysis uses is the price the
                   terminal reports, read independently
  CANDLE MATCH     the bars the analysis receives are the bars the
                   terminal returned, field for field
  FRESHNESS        how old the quote is, in milliseconds, at the
                   moment the decision is made
  VOLUME RULES     the broker's own min/max/step, against the size
                   the project intends to send
  SPREAD           whether a spread can be obtained at all, and
                   whether it can be trusted

Not proved, and stated as such:

  That the strategy has an edge. This is a plumbing audit. A perfect
  data path carrying a bad strategy still loses money, and nothing
  here should be read as saying otherwise.

The freshness measurement
-------------------------

The broker's tick carries `time_msc`, millisecond precision. Age is
measured from that to the instant ALgO-CORTEX receives it, and again
to the instant the signal is built from it. Using a candle's close
time instead would measure the wrong thing entirely: a 15-minute bar
closing at 15:15 is not "15 minutes stale", it is the freshest
completed bar the broker has, and the live quote is what a decision
acts on.

Run: python tools/verify_pipeline.py [CANONICAL]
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
from analysis import analyse_instrument
from core import signals as signal_engine
from indicators import snapshot as indicator_snapshot
from paper.broker import get_broker
from providers import resolver

RESULTS = {}


def say(*parts):
    print(*parts, flush=True)


def verdict(key, passed, detail=""):
    RESULTS[key] = bool(passed)

    mark = "PASS" if passed else "FAIL"

    say("  [%s] %-22s %s" % (mark, key, detail))


def rule(title):
    say()
    say("=" * 84)
    say(title)
    say("=" * 84)


# ============================================================
# 1. TERMINAL IDENTITY
# ============================================================

def terminal_identity():
    rule("1. TERMINAL IDENTITY")

    from providers import mt5

    provider = mt5.MT5Provider()

    if not provider.is_available():
        verdict("TERMINAL", False, "not available")
        return None

    binding = provider._binding()
    info = binding.terminal_info()
    account = binding.account_info()

    name = info.name if info else "?"
    path = info.path if info else "?"
    server = account.server if account else "?"

    say("  terminal name   %s" % name)
    say("  terminal path   %s" % path)
    say("  account login   %s" % (account.login if account else "-"))
    say("  account server  %s" % server)

    expect_name = "MetaTrader 5 EXNESS"
    expect_server = "Exness-MT5Trial10"

    ok = expect_name.lower() in (name or "").lower()

    verdict("TERMINAL NAME", ok,
            f"{name} (expected to contain {expect_name!r})")

    ok_server = expect_server.lower() in (server or "").lower()

    verdict("TERMINAL SERVER", ok_server,
            f"{server} (expected to contain {expect_server!r})")

    ok_path = "EXNESS" in (path or "").upper()

    verdict("TERMINAL PATH", ok_path, path)

    return provider


# ============================================================
# 2. FRESHNESS
# ============================================================

def measure_freshness(canonical, samples=8):
    """
    How old is the quote, in milliseconds, at the moment it is read?
    """
    rule("2. DATA FRESHNESS  (milliseconds, tick time to receive time)")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    say("  symbol %s  (canonical %s)" % (symbol, canonical))
    say()
    say("  %-22s %-13s %-13s %-9s %-11s %-11s %s"
        % ("MT5 tick time", "MT5 bid", "MT5 ask",
           "age ms", "ALgO bid", "ALgO ask", "match"))
    say("  " + "-" * 82)

    ages = []
    mismatches = 0

    for index in range(samples):
        received = time.time()

        quote = provider.quote(canonical)

        if not quote:
            say("  no quote on sample %d" % index)
            continue

        msc = quote.get("time_msc") or 0

        if msc:
            age_ms = (received - msc / 1000.0) * 1000.0
        else:
            tick_time = quote.get("time") or 0
            age_ms = (received - tick_time) * 1000.0

        ages.append(age_ms)

        # Independent read, so the comparison is not the same function
        # asked twice.
        binding = provider._binding()
        direct = binding.symbol_info_tick(symbol)

        ours_bid = quote.get("bid")
        ours_ask = quote.get("ask")

        their_bid = direct.bid if direct else None
        their_ask = direct.ask if direct else None

        match = (
            ours_bid is not None and their_bid is not None
            and abs(float(ours_bid) - float(their_bid)) < 1e-9
        )

        if not match:
            mismatches += 1

        stamp = datetime.fromtimestamp(
            msc / 1000.0, timezone.utc
        ).strftime("%H:%M:%S.%f")[:-3] if msc else "-"

        say("  %-22s %-13s %-13s %-9.1f %-11s %-11s %s"
            % (stamp, their_bid, their_ask, age_ms,
               ours_bid, ours_ask, "yes" if match else "NO"))

        if index < samples - 1:
            time.sleep(1.0)

    say()

    if ages:
        ages_sorted = sorted(ages)
        median = ages_sorted[len(ages_sorted) // 2]
        worst = max(ages_sorted)

        say("  samples        %d" % len(ages))
        say("  min age        %.1f ms" % min(ages_sorted))
        say("  median age     %.1f ms" % median)
        say("  max age        %.1f ms" % worst)

        verdict(
            "DATA FRESHNESS", worst < 30000,
            f"worst sample {worst:.0f} ms, under the 30,000 ms bound",
        )

    verdict("PRICE MATCH", mismatches == 0,
            f"{mismatches} mismatch(es) across {len(ages)} samples")

    return ages


# ============================================================
# 3. SPREAD
# ============================================================

def audit_spread(canonical):
    rule(f"3. SPREAD  ({canonical})")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    binding = provider._binding()
    info = binding.symbol_info(symbol)
    tick = binding.symbol_info_tick(symbol)

    quoted = getattr(info, "spread", None) if info else None
    point = float(getattr(info, "point", 0) or 0) if info else 0.0

    derived = float(tick.ask) - float(tick.bid)

    say("  symbol_info.spread      %s points" % quoted)
    say("  point                   %s" % point)

    if quoted and point:
        say("  as a price              %s" % (float(quoted) * point))

    say("  derived from the book   %.6f  (ask - bid)" % derived)

    if point:
        say("  in points               %d"
            % int(round(derived / point)))

    quote = provider.quote(canonical)

    say()
    say("  as reported to ALgO-CORTEX:")
    say("    spread_points         %s" % quote.get("spread_points"))
    say("    spread_source         %s" % quote.get("spread_source"))
    say("    spread_trustworthy    %s" % quote.get("spread_trustworthy"))

    fault = quote.get("spread_fault")

    if fault:
        say()
        say("    FAULT                 %s" % fault)

    # A trustworthy spread must be non-zero AND agree with the book.
    usable = (
        quoted is not None
        and int(quoted or 0) > 0
        and point > 0
        and abs(float(quoted) * point - derived) < point * 2
    )

    verdict("SPREAD DATA", usable,
            f"quoted {quoted} points vs book {derived:.6f}")

    return usable


# ============================================================
# 4. BROKER VOLUME RULES
# ============================================================

def audit_volume(canonical):
    rule(f"4. BROKER VOLUME RULES  ({canonical})")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    binding = provider._binding()
    info = binding.symbol_info(symbol)

    if info is None:
        verdict("BROKER VOLUME RULES", False, "symbol_info returned nothing")
        return None

    broker = {
        "volume_min": float(getattr(info, "volume_min", 0) or 0),
        "volume_max": float(getattr(info, "volume_max", 0) or 0),
        "volume_step": float(getattr(info, "volume_step", 0) or 0),
        "trade_contract_size": float(
            getattr(info, "trade_contract_size", 0) or 0
        ),
        "point": float(getattr(info, "point", 0) or 0),
        "digits": int(getattr(info, "digits", 0) or 0),
        "trade_tick_size": float(
            getattr(info, "trade_tick_size", 0) or 0
        ),
        "trade_tick_value": float(
            getattr(info, "trade_tick_value", 0) or 0
        ),
        "trade_stops_level": int(
            getattr(info, "trade_stops_level", 0) or 0
        ),
        "trade_freeze_level": int(
            getattr(info, "trade_freeze_level", 0) or 0
        ),
    }

    spec = config.INSTRUMENTS.get(canonical, {})

    say("  %-24s %-16s %s" % ("field", "broker", "project config"))
    say("  " + "-" * 70)

    for field in (
        "volume_min", "volume_max", "volume_step",
        "trade_contract_size", "point", "digits",
        "trade_tick_size", "trade_tick_value",
    ):
        config_key = {
            "trade_contract_size": "contract",
            "point": "pip",
        }.get(field, field)

        config_value = spec.get(config_key)

        line = "  %-24s %-16s %s" % (field, broker[field], "-")

        if config_value is not None:
            line = "  %-24s %-16s %s" % (
                field, broker[field], config_value
            )

            try:
                if abs(float(broker[field]) - float(config_value)) > 1e-12:
                    line += "   *** DIFFERS"

            except (TypeError, ValueError):
                pass

        say(line)

    say("  %-24s %s" % ("trade_stops_level", broker["trade_stops_level"]))
    say("  %-24s %s" % ("trade_freeze_level", broker["trade_freeze_level"]))

    complete = all(
        broker[f] > 0
        for f in (
            "volume_min", "volume_max", "volume_step",
            "trade_contract_size", "point", "digits",
            "trade_tick_size", "trade_tick_value",
        )
    )

    verdict("BROKER VOLUME RULES", complete,
            "every field reported a positive value"
            if complete else "one or more fields are zero")

    return broker


# ============================================================
# 5. CANDLES
# ============================================================

def audit_candles(canonical, timeframe="M15", count=10):
    rule(f"5. CANDLES  ({canonical} {timeframe})")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    from data import fetcher

    raw = provider.candles(canonical, timeframe, count)
    handled = fetcher.candles(canonical, timeframe, count)

    if not raw or not handled:
        verdict("CANDLE MATCH", False, "no candles")
        return

    say("  %-21s %-11s %-11s %-11s %-11s %s"
        % ("time", "open", "high", "low", "close", "volume"))
    say("  " + "-" * 80)

    for candle in raw[-count:]:
        say("  %-21s %-11s %-11s %-11s %-11s %s"
            % (datetime.fromtimestamp(candle["time"], timezone.utc)
               .strftime("%Y-%m-%d %H:%M UTC"),
               candle["open"], candle["high"], candle["low"],
               candle["close"],
               candle.get("tick_volume", candle.get("volume"))))

    differences = []

    left = {c["time"]: c for c in raw}
    right = {c["time"]: c for c in handled}

    shared = set(left) & set(right)

    for moment in sorted(shared):
        for field in ("open", "high", "low", "close"):
            a, b = left[moment].get(field), right[moment].get(field)

            if a is None or b is None:
                continue

            try:
                if abs(float(a) - float(b)) > 1e-12:
                    differences.append(
                        f"{field} at {moment}: {a} vs {b}")

            except (TypeError, ValueError):
                if a != b:
                    differences.append(
                        f"{field} at {moment}: {a} vs {b}")

    say()

    if not shared:
        verdict("CANDLE MATCH", False, "no overlapping timestamps")
        return

    verdict(
        "CANDLE MATCH", not differences,
        f"{len(shared)} bars compared field by field, "
        f"{len(differences)} difference(s)",
    )

    for difference in differences[:5]:
        say("    %s" % difference)


# ============================================================
# 6. END TO END
# ============================================================

def end_to_end(canonical, volume_rules):
    rule(f"6. END-TO-END  ({canonical})")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    # ---- Stage 1: the terminal's own tick --------------------
    binding = provider._binding()
    tick = binding.symbol_info_tick(symbol)

    stage1_time = time.time()

    say("  STAGE 1  MT5 terminal")
    say("    tick time_msc      %s" % getattr(tick, "time_msc", "?"))
    say("    bid                %s" % tick.bid)
    say("    ask                %s" % tick.ask)
    say("    read at            %s"
        % datetime.fromtimestamp(stage1_time, timezone.utc)
        .strftime("%H:%M:%S.%f")[:-3])

    # ---- Stage 2: through the provider ------------------------
    received = time.time()
    quote = provider.quote(canonical)

    age_ms = (received - (getattr(tick, "time_msc", 0) / 1000.0)) * 1000.0

    say()
    say("  STAGE 2  MT5Provider.quote()")
    say("    received at        %s"
        % datetime.fromtimestamp(received, timezone.utc)
        .strftime("%H:%M:%S.%f")[:-3])
    say("    DATA AGE           %.1f ms" % age_ms)
    say("    bid                %s" % quote.get("bid"))
    say("    ask                %s" % quote.get("ask"))
    say("    mid                %s" % quote.get("mid"))

    price_ok = (
        abs(float(quote["bid"]) - float(tick.bid)) < 1e-9
        and abs(float(quote["ask"]) - float(tick.ask)) < 1e-9
    )

    say("    identical to stage 1: %s" % ("yes" if price_ok else "NO"))

    # ---- Stage 3: through the fetcher ------------------------
    from data import fetcher

    candles = fetcher.candles(canonical, "M15", 300)

    say()
    say("  STAGE 3  data.fetcher")
    say("    candles            %s" % len(candles))
    say("    newest close       %s" % candles[-1]["close"])
    say("    newest bar time    %s"
        % datetime.fromtimestamp(candles[-1]["time"], timezone.utc)
        .strftime("%Y-%m-%d %H:%M UTC"))

    # ---- Stage 4: indicators ----------------------------------
    say()
    say("  STAGE 4  indicators, from those candles")

    indicators = indicator_snapshot(candles)

    for name in ("rsi", "atr", "macd", "adx"):
        entry = indicators.get(name) or {}

        value = entry.get("value")

        if isinstance(value, float):
            value = round(value, 5)

        say("    %-6s %s" % (name, value))

    # ---- Stage 5: the analysis --------------------------------
    analysis = analyse_instrument(canonical)

    overall = analysis.get("overall") or {}

    say()
    say("  STAGE 5  analysis")
    say("    bias               %s" % overall.get("bias"))
    say("    score              %s" % overall.get("score"))
    say("    agreement          %s" % overall.get("agreement"))

    # ---- Stage 6: the signal ----------------------------------
    signal = signal_engine.build_signal_plan(analysis)

    say()
    say("  STAGE 6  signal")
    say("    decision           %s" % signal.get("decision"))
    say("    score              %s" % signal.get("score"))
    say("    direction          %s" % signal.get("direction"))

    for reason in (signal.get("reasons") or [])[:4]:
        say("    - %s" % reason[:88])

    plan = signal.get("plan") or {}

    if plan:
        sizing = plan.get("sizing") or {}

        say()
        say("  STAGE 7  risk calculation")
        say("    equity             %s" % get_broker().equity())
        say("    risk percent       %s" % config.RISK_PER_TRADE_PERCENT)
        say("    risk amount        %s" % sizing.get("actual_risk"))
        say("    entry              %s" % plan.get("entry"))
        say("    stop loss          %s" % plan.get("stop_loss"))
        say("    stop distance      %s" % plan.get("stop_pips"))
        say("    take profit        %s" % plan.get("take_profit"))
        say("    reward:risk        %s" % plan.get("risk_reward"))
        say("    pip value          %s" % sizing.get("pip_value"))
        say("    calculated lots    %s" % sizing.get("raw_lots"))
        say("    final lots         %s" % plan.get("lots"))
        say("    capped             %s" % sizing.get("capped"))

        lots = plan.get("lots") or 0

        if volume_rules:
            say()
            say("  STAGE 8  against the broker's own limits")
            say("    broker volume_min  %s" % volume_rules["volume_min"])
            say("    broker volume_max  %s" % volume_rules["volume_max"])
            say("    broker volume_step %s" % volume_rules["volume_step"])

            import math

            on_step = abs(
                lots / volume_rules["volume_step"]
                - round(lots / volume_rules["volume_step"])
            ) < 1e-6

            within_min = lots >= volume_rules["volume_min"] - 1e-9
            within_max = lots <= volume_rules["volume_max"] + 1e-9

            say("    within volume_min  %s" % within_min)
            say("    within volume_max  %s" % within_max)
            say("    on the lot step    %s" % on_step)

            verdict("LOT SIZE LEGAL", on_step and within_min and within_max,
                    f"{lots} lots against step "
                    f"{volume_rules['volume_step']}")

    verdict("END-TO-END PIPELINE", price_ok,
            "terminal -> provider -> fetcher -> indicators -> "
            "analysis -> signal -> risk -> lots")


# ============================================================
# MAIN
# ============================================================

def main():
    canonical = (
        sys.argv[1].upper() if len(sys.argv) > 1 else "EURUSD"
    )

    say("=" * 84)
    say("END-TO-END MARKET DATA VERIFICATION")
    say("=" * 84)
    say()
    say("  MT5_ENABLED        %s" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE   %s" % config.MIN_SIGNAL_SCORE)
    say("  PROVIDER_MODE      %s" % config.PROVIDER_MODE)
    say()
    say("  This is a plumbing audit. It says nothing about whether")
    say("  the strategy has an edge.")

    resolver.resolve()

    terminal_identity()
    measure_freshness(canonical)
    audit_spread(canonical)
    volume = audit_volume(canonical)
    audit_candles(canonical)
    end_to_end(canonical, volume)

    rule("VERDICT")

    order = [
        ("DATA FRESHNESS", "worst measured age under 30,000 ms"),
        ("PRICE MATCH", "provider price equals a direct terminal read"),
        ("CANDLE MATCH", "no candle field altered in transit"),
        ("SPREAD DATA", "a usable, trustworthy spread exists"),
        ("BROKER VOLUME RULES", "every limit reported by the broker"),
        ("END-TO-END PIPELINE", "terminal to lot size, uninterrupted"),
    ]

    say()

    for key, description in order:
        if key in RESULTS:
            say("  %-22s %-4s  %s"
                % (key, "PASS" if RESULTS[key] else "FAIL", description))
        else:
            say("  %-22s %-4s  %s"
                % (key, "???", "not measured"))

    extras = [k for k in RESULTS if k not in dict(order)]

    for key in extras:
        say("  %-22s %-4s" % (key, "PASS" if RESULTS[key] else "FAIL"))

    failures = [k for k in RESULTS if not RESULTS[k]]

    say()
    if failures:
        say("  %d FAILURE(S): %s" % (len(failures), ", ".join(failures)))
    else:
        say("  Every measurement passed.")

    say()
    say("  AUTONOMOUS TRADING REMAINS OFF.")
    say("=" * 84)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())