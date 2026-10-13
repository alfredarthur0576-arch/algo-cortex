"""
Does the MT5 feed actually move?

An audit found bid exactly equal to ask on every symbol and `last`
reported as 0.0. Both are impossible in a live book: a real bid/ask
pair always has a spread, and `last` is the most recent deal.

Those two together are the signature of a frozen or indicative quote,
which would explain a user's report that the signals do not match the
market on screen. The account is an Exness MT5Trial10 trial server,
and trial feeds are commonly frozen or heavily delayed.

This samples the same symbols repeatedly and reports whether anything
moves. A frozen feed is conclusive; a moving one is not.

Run: python tools/audit_feed_liveness.py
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

SYMBOLS = ["EURUSDz", "GBPUSDz", "XAUUSDz", "BTCUSDz", "USDJPYz"]
SAMPLES = 6
INTERVAL = 5.0


def main():
    say = print

    from providers import mt5

    provider = mt5.MT5Provider()

    if not provider.is_available():
        say("MT5 not available. Cannot audit the feed.")
        return 1

    binding = provider._binding()

    say("=" * 76)
    say("MT5 FEED LIVENESS")
    say("=" * 76)
    say()
    say("  Sampling %d symbols, %d times, %.0fs apart."
        % (len(SYMBOLS), SAMPLES, INTERVAL))
    say()
    say("  A feed that never changes is frozen, not live.")
    say()

    frozen = []
    moving = []

    for symbol in SYMBOLS:
        try:
            binding.symbol_select(symbol, True)
        except Exception:
            pass

        say("-" * 76)
        say(f"  {symbol}")
        say("-" * 76)

        history = []

        for sample in range(SAMPLES):
            info = binding.symbol_info_tick(symbol)

            if info is None:
                say(f"    sample {sample}: no tick")
                continue

            row = {
                "bid": info.bid,
                "ask": info.ask,
                "last": info.last,
                "time": info.time,
                "volume": info.volume,
            }

            history.append(row)

            spread = (
                row["ask"] - row["bid"]
                if row["ask"] and row["bid"] else 0
            )

            say("    %-6s bid %-12.5f ask %-12.5f last %-12.5f "
                "spread %-10.6f tick_time %s"
                % (sample, row["bid"] or 0, row["ask"] or 0,
                   row["last"] or 0, spread, row["time"]))

            if sample < SAMPLES - 1:
                time.sleep(INTERVAL)

        if not history:
            say("    no data at all")
            frozen.append(symbol)
            continue

        bids = {h["bid"] for h in history}
        asks = {h["ask"] for h in history}
        times = {h["time"] for h in history}
        lasts = {h["last"] for h in history}

        say()
        say("    distinct bid values   %d  %s"
            % (len(bids), sorted(bids)[:4]))
        say("    distinct ask values   %d  %s"
            % (len(asks), sorted(asks)[:4]))
        say("    distinct tick times   %d  %s"
            % (len(times), sorted(times)[:4]))
        say("    distinct last values  %d  %s"
            % (len(lasts), sorted(lasts)[:4]))

        zero_spread = all(
            h["ask"] == h["bid"] for h in history
        )

        if zero_spread:
            say("    SPREAD IS ZERO on every sample")

        no_last = all(not h["last"] for h in history)

        if no_last:
            say("    NO LAST TRADE PRICE on any sample")

        moved = len(bids) > 1 or len(asks) > 1 or len(times) > 1

        if moved:
            moving.append(symbol)
            say("    VERDICT  the feed is MOVING")

        else:
            frozen.append(symbol)
            say("    VERDICT  *** FROZEN - not one value changed ***")

    say()
    say("=" * 76)
    say("SUMMARY")
    say("=" * 76)
    say()
    say("  moving : %s" % (", ".join(moving) or "none"))
    say("  frozen : %s" % (", ".join(frozen) or "none"))

    if frozen:
        say()
        say("  *** %d of %d symbols did not move in %.0f seconds."
            % (len(frozen), len(SYMBOLS), INTERVAL * (SAMPLES - 1)))
        say()
        say("  A frozen quote produces perfectly well-formed candles")
        say("  and perfectly well-formed signals. That is why nothing")
        say("  errored and the data still looked plausible. It is also")
        say("  why the signals would not correspond to the market the")
        say("  user is watching on a second screen.")
        say()
        say("  Causes to check, in order of likelihood:")
        say("    1. Trial/cent account with indicative pricing. The")
        say("       account is Exness-MT5Trial10, and trial feeds are")
        say("       routinely frozen outside peak hours.")
        say("    2. Market closed for that instrument class.")
        say("    3. Terminal disconnected but the binding still answers")
        say("       with a cached book.")
        say()
        say("  Until the feed moves, any signal is derived from stale")
        say("  prices and should not be traded.")

    return 1 if frozen else 0


if __name__ == "__main__":
    sys.exit(main())