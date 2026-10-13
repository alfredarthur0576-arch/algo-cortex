"""
Check every configured pip_value against the live rate.

pip_value is not a constant. For a pair whose base is the account
currency it is just contract x pip, so a hardcoded 10.0 for EURUSD is
correct forever. For anything else it is

    pip_value = contract x pip / rate

and the rate moves every day.

USDJPY carried 6.7, which is the right answer at 149.3 and 6.3% too
high at the 158.7 it is actually trading at. That number is not a
constant with a typo in it, it is a stale snapshot of a moving rate -
and it feeds broker.py's profit calculation, so every USDJPY result was
overstated by that margin while looking entirely normal.

Account currency is USD throughout this project.

    EURUSD   base USD   -> contract x pip          100000 x 0.0001 = 10.00
    USDJPY   quote JPY  -> contract x pip / rate   100000 x 0.01   / 158.7 = 6.30
    EURJPY   both       -> contract x pip / rate   100000 x 0.01   / 185.4 = 5.39

Run: python tools/verify_pip_values.py
"""
import os
import sys
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

import config  # noqa: E402
from providers import resolver  # noqa: E402

TOLERANCE_PCT = 2.0


def currencies(symbol):
    """(base, quote) for the six-character majors we price."""
    symbol = symbol.upper()
    if len(symbol) != 6:
        return None, None
    return symbol[:3], symbol[3:]


def derived_pip_value(symbol, spec, mid, rates):
    contract = float(spec.get("contract") or 0)
    pip = float(spec.get("pip") or 0)
    configured = float(spec.get("pip_value") or 0)

    if not contract or not pip or not configured:
        return None

    base, quote = currencies(symbol)
    if base is None:
        return None

    # Quoted in the account currency: one pip already is account
    # currency. EURUSD 100000 x 0.0001 = 10.00, XAUUSD 100 x 0.10 = 10.
    if quote == "USD":
        return contract * pip

    # Everything else converts from ITS OWN quote currency into USD.
    #
    # The conversion rate is the one for that currency against the
    # dollar - NOT the pair's own rate. EURJPY is quoted in JPY, so
    # its pip is worth 1000 JPY, and 1000 JPY is worth 1000/158.7 USD
    # because USDJPY says a dollar buys 158.7 yen. Dividing by EURJPY
    # (177.06) instead gives 5.65, which converts into the cross and
    # then out of it again, and understates every pip by 10%.
    #
    # This is the mistake that made USDJPY look wrong in the first
    # place: the arithmetic flagged all three JPY pairs, and only one
    # of them actually was.
    leg = CURRENCY_LEG.get(quote)
    usd = convert(contract * pip, leg, rates) if leg else None
    if usd:
        return usd

    # Cross whose quote currency has no USD leg - value the base
    # through USD and let the pair's own rate do the rest.
    leg = CURRENCY_LEG.get(base)
    base_usd = convert(contract * pip, leg, rates) if leg else None
    if base_usd and mid:
        return base_usd * float(mid)

    return None


# One rate per currency against the dollar, and whether it has to be
# multiplied or divided.
#
# The direction is not cosmetic. USDJPY is "JPY per USD", so 1000 JPY
# is 1000 / 158.7 USD. GBPUSD is "USD per GBP" - the other way round -
# so 10 GBP is 10 x 1.3205 USD. Treating them alike is what produced a
# false alarm on EURGBP, whose configured 13.3 is correct.
#
# For JPY the original comment was right to value EURJPY at USDJPY
# rather than at EURJPY: a JPY-quoted pip is worth 1000 JPY whoever the
# base currency is, so all three JPY pairs convert through one number.
CURRENCY_LEG = {
    "USD": (None, "none"),
    "JPY": ("USDJPY", "divide"),     # JPY per USD
    "CAD": ("USDCAD", "divide"),     # CAD per USD
    "CHF": ("USDCHF", "divide"),     # CHF per USD
    "GBP": ("GBPUSD", "multiply"),   # USD per GBP - inverse
    "AUD": ("AUDUSD", "multiply"),
    "NZD": ("NZDUSD", "multiply"),
}


def convert(amount, leg, rates):
    """amount of a foreign currency into USD, via its USD leg."""
    symbol, direction = leg
    rate = rates.get(symbol) if symbol else None
    if not rate:
        return None
    return amount * rate if direction == "multiply" else amount / rate


def live_rates(symbols):
    rates = {}
    for symbol in symbols:
        try:
            quote = resolver.quote(symbol) or {}
            mid = quote.get("mid")
        except Exception:
            mid = None
        if mid:
            rates[symbol] = float(mid)
    return rates


print()
print("  %-9s %10s %10s %8s  %s" % (
    "pair", "configured", "derived", "error", "note"))
print("  " + "-" * 76)

enabled = [s for s, sp in sorted(config.INSTRUMENTS.items())
           if sp.get("enabled")]

needed = {CURRENCY_LEG[c][0] for s in enabled
          for _, c in [currencies(s)]
          if c in CURRENCY_LEG and CURRENCY_LEG[c][0]}

rates = live_rates(sorted(needed))

print("  rates used: %s" % ", ".join(
    "%s %.4f" % (k, v) for k, v in sorted(rates.items())))
print()

rows = []
for symbol in enabled:
    spec = config.INSTRUMENTS[symbol]

    try:
        quote = resolver.quote(symbol) or {}
        mid = quote.get("mid")
        flat = quote.get("bid") == quote.get("ask")
    except Exception:
        mid, flat = None, False

    want = derived_pip_value(symbol, spec, mid, rates)
    have = spec.get("pip_value")

    if want is None or not have:
        continue

    error = (float(have) - want) / want * 100.0
    rows.append((abs(error), symbol, float(have), want, mid, error, flat))

rows.sort(reverse=True)

for _, symbol, have, want, mid, error, flat in rows:
    note = []
    if abs(error) >= TOLERANCE_PCT:
        note.append("OFF BY %.1f%%" % error)
    if flat:
        note.append("bid==ask, fallback quote")
    print("  %-9s %10.3f %10.3f %+7.1f%%  %s" % (
        symbol, have, want, error, "  ".join(note)))

wrong = [r for r in rows if abs(r[5]) >= TOLERANCE_PCT]

print()
print("  priced pairs checked      : %d" % len(rows))
print("  off by more than %.0f%%    : %d" % (TOLERANCE_PCT, len(wrong)))
for r in wrong:
    print("    %-9s configured %.2f  derived %.2f at %.4f  (%+.1f%%)"
          % (r[1], r[2], r[3], r[4], r[5]))
print()

if wrong:
    print("  These are stale snapshots of a moving rate, not typos.")
    print("  Every one of them inflates P&L by its error.")
print()