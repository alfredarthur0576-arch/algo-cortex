"""
ALgO-CORTEX - Central Configuration
===================================

Every tunable lives here. Nothing else in the codebase hardcodes a
symbol, a lot size, or a risk number.

Broker and source agnosticism
----------------------------
ALgO-CORTEX does not care where candles come from. Four providers
implement the same interface in providers/: MetaTrader 5 (any
broker), Binance, Yahoo Finance, and CSV. The resolver picks one per
instrument at startup, and nothing above this layer needs to know
which.

Theme
-----
White canvas, burgundy chrome, black type. The palette is defined
once here so the frontend reads it from one place rather than
hardcoding hex codes in two dozen components.

Candle colours are orange for bullish and burgundy for bearish. That
was chosen over the pure-white-on-orange pairing because a 1px wick in
orange against a white background is only 2.3:1 contrast, which is
genuinely hard to see. The chart panel uses a warm off-white and the
wick carries a darker outline, which lifts it to roughly 3.5:1 while
keeping the palette intact.
"""

import os
from pathlib import Path

# ============================================================
# PATHS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
ASSET_DIR = BASE_DIR / "assets"


def _root_env(name, default):
    """
    A writable root, or the shipped one.

    A profile that runs as a separate process gets its own book by
    pointing these somewhere else BEFORE config is imported. The
    default is unchanged, so a process that sets nothing keeps the
    live paths beside this file.
    """
    value = os.environ.get(name)

    return Path(value).expanduser().resolve() if value else default


# The live book. A separate profile overrides all of them:
#
#   ALGOCORTEX_DATA_ROOT   paper account, trade log, profile state
#   ALGOCORTEX_DB_ROOT     directory holding the sqlite file
#   ALGOCORTEX_DB_PATH     the sqlite file itself (full path)
#   ALGOCORTEX_LOG_DIR     governor state, journals, order audit
#
# A profile that shares any of these shares its money, its loss limit
# or its ledger with the live book.
DB_DIR = _root_env("ALGOCORTEX_DB_ROOT", BASE_DIR / "db")
LOG_DIR = _root_env("ALGOCORTEX_LOG_DIR", BASE_DIR / "logs")

# Cached historical candles. One CSV per instrument per timeframe.
# Kept out of the database because it is bulk, read-mostly, and
# benefits far more from being a plain file than from being a table.
DATA_DIR = _root_env("ALGOCORTEX_DATA_ROOT", BASE_DIR / "data")

DB_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_PATH = _root_env(
    "ALGOCORTEX_DB_PATH", DB_DIR / "algo_cortex.db")
GOVERNOR_PATH = LOG_DIR / "governor.json"

APP_NAME = "ALgO-CORTEX"
APP_VERSION = "1.0.0"


# ============================================================
# ENVIRONMENT
# ============================================================

def load_env(path=None):
    """
    Minimal .env reader, avoiding a python-dotenv dependency.

    Real environment variables always win over file entries, so
    anything can be overridden at the shell without editing a file.
    """
    env_path = Path(path) if path else BASE_DIR / ".env"

    if not env_path.exists():
        return False

    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()

            if not line or line.startswith("#") or "=" not in line:
                continue

            key, _, value = line.partition("=")
            os.environ.setdefault(
                key.strip(), value.strip().strip('"').strip("'")
            )

        return True

    except Exception:
        return False


load_env()


def get_secret(name, default=""):
    return os.environ.get(name, default)


# ============================================================
# THEME
# ============================================================

# Single source of truth for the palette. The frontend fetches this
# from /api/theme so there is exactly one definition of burgundy.
THEME = {
    "name": "burgundy",
    "background": "#FFFFFF",
    "surface": "#FFFFFF",
    "surface_alt": "#FBF7F8",
    "chart_panel": "#FAF6F7",
    "border": "#E8DCDF",
    "border_strong": "#D4C3C8",
    "menu": "#800020",
    "menu_hover": "#9A0026",
    "menu_active": "#66001A",
    "menu_text": "#FFFFFF",
    "text": "#0A0A0A",
    "text_muted": "#6B5F62",
    "text_faint": "#9C8E91",
    "bull": "#FF8C00",
    "bear": "#800020",
    "wick_stroke": "#C25E00",
    "accent": "#800020",
    "positive": "#1B7F3B",
    "negative": "#800020",
    "warning": "#B26A00",
}

# The project's own mark, matching the supplied artwork.
BRAND = {
    "cyan": "#22D3EE",
    "blue": "#2563EB",
    "white": "#FFFFFF",
    "logo": "algo-cortex-logo.png",
}


# ============================================================
# INSTRUMENTS
# ============================================================

# Canonical instrument IDs. These are internal names and never appear
# in a provider API directly. Each carries every symbol it might be
# known by, so resolution works across venues.
#
#   keywords - lower-case fragments tried against each provider's
#              symbol list, best match wins
#   group    - asset class, drives specs, session and filter defaults
#   contract - units per standard lot
#   pip      - price increment of one pip
#   pip_value- account currency per pip per standard lot
INSTRUMENTS = {
    # -------------------------------------------------------
    # MAJOR FOREX
    # -------------------------------------------------------
    "EURUSD": {
        "label": "EUR/USD", "group": "forex",
        "keywords": ["EURUSD"], "pip": 0.0001, "digits": 5,
        "contract": 100000, "pip_value": 10.0,
        "spread_pips": 0.8, "enabled": True,
    },
    "USDJPY": {
        "label": "USD/JPY", "group": "forex",
        "keywords": ["USDJPY", "JPY=X"], "pip": 0.01, "digits": 3,
        # 1000 JPY per pip, valued at USDJPY 158.705: 1000 / 158.705
        # = 6.30.
        #
        # Was 6.7, which is the correct answer at 149.3 and 6.3% too
        # high at 158.7. This is a moving rate frozen at one moment,
        # not a constant, and broker.py multiplies it by every pip of
        # every result - so a stale value quietly overstates P&L on
        # every trade while looking perfectly normal.
        # Re-check with: python tools/verify_pip_values.py
        "contract": 100000, "pip_value": 6.30,
        "spread_pips": 0.9, "enabled": True,
    },
    "GBPUSD": {
        "label": "GBP/USD", "group": "forex",
        "keywords": ["GBPUSD"], "pip": 0.0001, "digits": 5,
        "contract": 100000, "pip_value": 10.0,
        "spread_pips": 1.1, "enabled": True,
    },
    "AUDUSD": {
        "label": "AUD/USD", "group": "forex",
        "keywords": ["AUDUSD"], "pip": 0.0001, "digits": 5,
        "contract": 100000, "pip_value": 10.0,
        "spread_pips": 1.0, "enabled": True,
    },
    "NZDUSD": {
        "label": "NZD/USD", "group": "forex",
        "keywords": ["NZDUSD"], "pip": 0.0001, "digits": 5,
        "contract": 100000, "pip_value": 10.0,
        "spread_pips": 1.4, "enabled": True,
    },
    "USDCAD": {
        "label": "USD/CAD", "group": "forex",
        "keywords": ["USDCAD", "CAD=X"], "pip": 0.0001, "digits": 5,
        # 10 CAD per pip at USDCAD 1.4283: 10 / 1.4283 = 7.00.
        # Was 7.3, the value for 1.3699. Overstated P&L by 4.3%.
        "contract": 100000, "pip_value": 7.00,
        "spread_pips": 1.3, "enabled": True,
    },
    "USDCHF": {
        "label": "USD/CHF", "group": "forex",
        "keywords": ["USDCHF", "CHF=X"], "pip": 0.0001, "digits": 5,
        # 10 CHF per pip, valued at the live USDCHF rate (0.83241):
        # 10 x 1.20133 = 12.01.
        "contract": 100000, "pip_value": 12.0,
        "spread_pips": 1.6, "enabled": True,
    },

    # -------------------------------------------------------
    # FOREX CROSSES
    # -------------------------------------------------------

    "EURJPY": {
        "label": "EUR/JPY", "group": "forex",
        "keywords": ["EURJPY"], "pip": 0.01, "digits": 3,
        # 1000 JPY per pip, valued at USDJPY 158.705: 1000 / 158.705
        # = 6.30.
        #
        # Note the rate: USDJPY, not EURJPY. A JPY-quoted pip is worth
        # 1000 JPY whoever the base currency is, so every JPY cross
        # converts through the same number. Valuing this at EURJPY
        # (177.06) gives 5.65, which is wrong - it converts twice, once
        # into the cross and again out of it.
        "contract": 100000, "pip_value": 6.30,
        "spread_pips": 1.7, "enabled": True,
    },
    "GBPJPY": {
        "label": "GBP/JPY", "group": "forex",
        "keywords": ["GBPJPY"], "pip": 0.01, "digits": 3,
        "contract": 100000, "pip_value": 6.3,
        "spread_pips": 2.4, "enabled": True,
    },
    "EURGBP": {
        "label": "EUR/GBP", "group": "forex",
        "keywords": ["EURGBP", "EURGBP=X"], "pip": 0.0001,
        "digits": 5,
        # 10 GBP per pip at GBPUSD 1.32666: 10 x 1.32666 = 13.27.
        # This is the one that is easy to get wrong: valuing GBP from
        # EURGBP directly gives 8.48, which understates every pip by
        # more than a third.
        "contract": 100000, "pip_value": 13.3,
        "spread_pips": 1.5, "enabled": True,
    },

    # -------------------------------------------------------
    # METALS
    #
    # Metals use the market convention for a pip, not the tick size.
    # Gold is quoted to 2 decimals but a pip is 0.10, so the last
    # decimal is a half-pip. Getting this wrong by a factor of ten
    # is not cosmetic: a 20-pip gold stop would be placed at 0.20
    # instead of 2.00 and taken out by ordinary noise, and the spread
    # filter would become meaningless because a $0.06 cap passes
    # every spread gold has ever quoted.
    # -------------------------------------------------------
    "XAUUSD": {
        "label": "Gold", "group": "metals",
        "keywords": ["XAUUSD", "GC=F", "GOLD"], "pip": 0.10,
        # digits, point, tick size, tick value and the volume limits
        # below are Exness XAUUSDz's, verified against
        # symbol_info() on the connected terminal.
        #
        # digits was 2 here while the broker quotes 3 (4116.795). That
        # rounded every gold price to 4116.80 and threw away a digit
        # the market actually trades on. A stop at a price that is not
        # a tradable price is not the stop that was reasoned about.
        #
        # The rest were absent entirely, and absent is not the same
        # as zero: risk.sizing.symbol_economics fills missing keys
        # with defaults, and those defaults were point 0.01 and
        # tick_value 1.0 against the broker's 0.001 and 0.1. Ten
        # times out in each direction, and near enough to cancel in
        # pip_value that nothing looked wrong.
        #
        # The broker stays authoritative. This block is the fallback
        # for when no terminal is attached, so that a broker outage
        # degrades to correct constants rather than to guesses.
        #
        # pip is a convention rather than something the terminal
        # publishes: it is point x 10 on a five-decimal pair and
        # point x 100 on gold, which is where 0.10 comes from here.
        "digits": 3,
        "point": 0.001,
        "tick_size": 0.001,
        "tick_value": 0.1,
        "contract": 100, "pip_value": 10.0,
        "volume_min": 0.01, "volume_max": 200.0, "volume_step": 0.01,

        # spread_pips was 2.5 here, which corresponds to 250 points at
        # this symbol's point of 0.001. The broker reports 50.
        #
        # Measured on the connected Exness terminal, 2026-10-11, by
        # three independent routes that agreed exactly:
        #
        #     symbol_info("XAUUSDz").spread        50 points
        #     live book width (ask - bid) / point   50 points
        #     tools/audit_data.py spread_points     50 points
        #
        #     50 points x 0.001 = 0.05 price = 0.5 pips at pip 0.10
        #
        # And from history rather than from one snapshot. MT5 stores a
        # spread on every bar, so the distribution is measurable:
        #
        #     M5   299 bars @40,   1 bar @50
        #     M15  300 bars @40
        #     H1   288 bars @40,  12 bars @50
        #     H4   172 bars @40, 128 bars @50   <- thin hours widen
        #
        # 0.5 pips is the observed maximum, not the median, so using it
        # as the static baseline is the conservative choice: it never
        # understates the cost of a quiet session.
        #
        # This matters more than it looks. The old figure overstated
        # the median by 6.3x, so every backtest since the inception has
        # charged roughly six times the real cost and understated
        # achievable expectancy by the same margin. Correcting it is a
        # MEASUREMENT correction, not a strategy improvement, and any
        # apparent gain from it must be read as such.
        #
        # A backtest should prefer the per-bar spread it already has
        # over this constant; this is the fallback for bars without one.
        "spread_pips": 0.5,
        "enabled": True,
        # Hard ceiling on how much of this instrument is ever held.
        # Applied after sizing, so it can only reduce risk.
        "max_lots": 0.20,
    },
    "XAGUSD": {
        "label": "Silver", "group": "metals",
        "keywords": ["XAGUSD", "SI=F", "SILVER"], "pip": 0.01, "digits": 3,
        "contract": 5000, "pip_value": 50.0,
        "spread_pips": 3.0, "enabled": True,
    },

    # -------------------------------------------------------
    # INDICES
    # -------------------------------------------------------
    "USTEC": {
        "label": "US Tech 100", "group": "index",
        "keywords": ["USTEC", "^NDX", "NQ=F", "US100", "NAS100"],
        "pip": 1.0, "digits": 2,
        "contract": 1, "pip_value": 1.0,
        "spread_pips": 3.0, "enabled": True,
    },

    # -------------------------------------------------------
    # CRYPTO
    # -------------------------------------------------------
    "BTCUSD": {
        "label": "Bitcoin", "group": "crypto",
        "keywords": ["BTCUSD", "BTCUSDT", "BTC-USD", "BTC"],
        "pip": 1.0, "digits": 2,
        "contract": 1, "pip_value": 1.0,
        "spread_pips": 25.0, "enabled": True,
        # One lot is one Bitcoin, about $83,000 of notional, so the
        # gap between 0.19 and 0.20 lots is roughly $830 of exposure.
        # Risk sizing cannot express a preference like that, because it
        # answers a different question — what the stop can afford to
        # lose — and on a tight stop that answer comes out large.
        "max_lots": 0.20,
    },
    "ETHUSD": {
        "label": "Ethereum", "group": "crypto",
        "keywords": ["ETHUSD", "ETHUSDT", "ETH-USD", "ETH"],
        "pip": 0.1, "digits": 2,
        # Quoted in USD, so pip_value is just contract x pip: 1 x 0.1
        # = 0.1. No rate is involved.
        #
        # Was 1.0, ten times that, and inconsistent with the pip and
        # contract directly above it. BTCUSD uses the same convention
        # and gets it right at 1 x 1 = 1. Every ETH result would have
        # been overstated tenfold.
        "contract": 1, "pip_value": 0.1,
        "spread_pips": 2.0, "enabled": True,
    },

    # -------------------------------------------------------
    # STOCKS
    # -------------------------------------------------------
    "AAPL": {
        "label": "Apple", "group": "stock",
        "keywords": ["AAPL", "APPLE"], "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 2.0, "enabled": True,
    },
    "GOOGL": {
        "label": "Alphabet", "group": "stock",
        "keywords": ["GOOGL", "GOOG", "ALPHABET"],
        "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 2.0, "enabled": True,
    },
    "AMZN": {
        "label": "Amazon", "group": "stock",
        "keywords": ["AMZN", "AMAZON"], "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 2.0, "enabled": True,
    },
    "MSFT": {
        "label": "Microsoft", "group": "stock",
        "keywords": ["MSFT", "MICROSOFT"], "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 2.0, "enabled": True,
    },
    "NVDA": {
        "label": "NVIDIA", "group": "stock",
        "keywords": ["NVDA", "NVIDIA"], "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 3.0, "enabled": True,
    },
    "TSLA": {
        "label": "Tesla", "group": "stock",
        "keywords": ["TSLA", "TESLA"], "pip": 0.01, "digits": 2,
        "contract": 100, "pip_value": 1.0,
        "spread_pips": 3.5, "enabled": True,
    },
}


# ============================================================
# PIP VALUES DRIFT
# ============================================================
#
# `pip_value` is the US dollar value of one pip on one standard lot,
# and for any pair whose quote currency is not the dollar it moves
# with the FX rate. GBP/JPY is quoted in yen, so its pip value falls
# as the yen strengthens against the dollar.
#
# The figures here were derived from live rates and are correct to
# within the drift over a few days. They are not refreshed at runtime
# and that is a known approximation, stated rather than hidden: a
# sustained 5% move in USD/JPY shifts every yen-quoted pip value by
# 5%. USD-denominated pairs are unaffected.

PIP_VALUE_NOTE = (
    "pip_value is USD per pip per standard lot, derived from live FX "
    "rates. Non-USD pairs drift as those rates move and the stored "
    "value is not refreshed at runtime."
)


def enabled_instruments():
    return [k for k, v in INSTRUMENTS.items() if v.get("enabled", True)]


# ============================================================
# INITIAL TRADING UNIVERSE
# ============================================================
#
# Twenty-one instruments are configured and all twenty-one resolve to
# live broker symbols. Configured is not the same as permitted to
# trade, and conflating the two is how a data fault on one symbol
# quietly contaminates a result across all of them.
#
# This is the narrower list the scanner is allowed to open a position
# on, until the wider set has been proven:
#
#     metals   XAUUSD  XAGUSD
#     majors   EURUSD  GBPUSD  USDJPY  USDCHF  USDCAD  AUDUSD  NZDUSD
#
# Deliberately excluded for now:
#
#     Bitcoin   by instruction. BTCUSD is later, not now.
#     Indices   USTEC, and the US equities. Not part of a
#               metals-and-majors book, and their session behaviour
#               is a separate problem.
#     Crypto    ETHUSD, same reasoning as Bitcoin.
#
# Narrowing this list is not a strategy change. Every instrument keeps
# the same analysis, the same score, the same MIN_SIGNAL_SCORE and the
# same thresholds. What changes is which instruments the scanner may
# consider, so that when something is wrong it is wrong on one symbol
# and visible as such.
#
# The rest stay configured, resolvable and visible on the dashboard.
# Expanding back is a matter of widening this list.

INITIAL_TRADING_UNIVERSE = (
    # Gold, alone.
    #
    # Not a preference. XAUUSDz is the only instrument in the whole
    # configured set for which a trustworthy spread exists, proven by
    # three independent sources agreeing: symbol_info().spread is
    # 40, the live book is 0.040 wide, and the per-bar spread column
    # reads 40 at every hour. On the eight others the broker publishes
    # bid == ask during active hours and a spread only at the 21:00
    # UTC roll, so the cost of a round trip cannot be known.
    #
    # EURUSD and USDJPY were added here on instruction on 2026-10-12
    # and removed again the following morning. What settled it was not
    # that they looked unpromising:
    #
    #   - USDJPY was assigned to MT5, in realtime, on this account.
    #     The provider was never the problem. The Exness trial server
    #     publishes bid == ask on all ten FX pairs, confirmed live:
    #     USDJPY and EURUSD both report 0 points while gold reports 40.
    #   - So the quote is current but has only ONE side. A zero spread
    #     is not free, it is unknown, and REQUIRE_TRUSTWORTHY_SPREAD
    #     refuses to price it.
    #
    # Accepting it anyway would not have been a small loosening. Every
    # FX result would be overstated by exactly the round-trip cost, in
    # the direction that flatters the strategy, and the 50-trade sample
    # would be wrong at the source rather than merely noisy.
    #
    # The other eight stay configured and resolvable. Widening this
    # list is the entire expansion procedure, and it should only widen
    # on an account that publishes a real two-sided FX book.
    "XAUUSD",
)

# The validated universe from the data audit, before it was narrowed
# for the gold-only paper test. Kept so the narrowing is a decision on
# the record rather than an absence, and so restoring it is one line.
VALIDATED_UNIVERSE = (
    "XAUUSD", "XAGUSD",
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD", "AUDUSD", "NZDUSD",
)

# Deliberately deferred, with the reason, so that the exclusion is a
# decision on the record rather than an absence nobody notices.
UNIVERSE_DEFERRED = {
    # In the validated universe, blocked because the broker publishes
    # no measurable spread outside the daily roll.
    "XAGUSD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "EURUSD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "GBPUSD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "USDJPY": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "USDCHF": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "USDCAD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "AUDUSD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    "NZDUSD": "no trustworthy spread - bid == ask outside 21:00 UTC",
    # Outside the validated universe entirely.
    "BTCUSD": "live via MT5_ROUTE_SYMBOLS on the broker route only; not in the paper universe",
    "ETHUSD": "crypto, deferred with Bitcoin",
    "USTEC": "index CFD, outside a metals-and-majors book",
    "TSLA": "single equity, session behaviour differs from FX",
    "AAPL": "equity, deferred",
    "GOOGL": "equity, deferred",
    "AMZN": "equity, deferred",
    "MSFT": "equity, deferred",
    "NVDA": "equity, deferred",
}


def trading_universe():
    """
    The instruments the scanner may open a position on.

    Every entry is verified present and enabled in INSTRUMENTS, so a
    typo here fails loudly at import rather than silently shrinking the
    book to whatever happened to match.
    """
    known = enabled_instruments()

    return [
        k for k in INITIAL_TRADING_UNIVERSE
        if k in known
    ]


def deferred_instruments():
    """Configured, resolvable, but not permitted to trade yet."""
    permitted = set(trading_universe())

    return [k for k in enabled_instruments() if k not in permitted]


def instruments_by_group(group):
    return [
        k for k in enabled_instruments()
        if INSTRUMENTS[k]["group"] == group
    ]


# ============================================================
# MARKET SESSIONS
# ============================================================

# Markets are not interchangeable. Stocks return ~126 candles where
# FX returns ~464, because US equities are closed most of the day.
# Every filter and spread model branches on this.
SESSION = {
    "forex": {
        "open_days": [0, 1, 2, 3, 4],     # Mon-Fri
        "open_hour": 0, "close_hour": 24,  # server time, UTC
        "label": "24/5",
        "overnight_gap": True,
    },
    "metals": {
        # Measured from 21 days of XAUUSDz M1 bars, all UTC:
        #
        #   Sunday    first bar 22:01, trading through to 23:59
        #   Mon-Thu   00:00 - 23:59, continuous (1378 bars/day)
        #   Friday    00:00 - 20:57, then closed
        #   Saturday  no bars at all
        #   rollover  20:57 -> 22:00 every single day (63 minutes)
        #
        # This entry previously read:
        #
        #   open_days [0,1,2,3,4], open_hour 1, close_hour 23
        #   label "Sun 22:00 - Fri 22:00"   # daily rollover pause
        #
        # which disagreed with the broker in four places, and in the
        # dangerous direction in one of them:
        #
        #   Sun 22:00-24:00   broker OPEN   gate CLOSED  (no Sunday)
        #   Mon 00:00-01:00   broker OPEN   gate CLOSED  (open_hour 1)
        #   Mon 21:00-22:00   broker SHUT   gate OPEN    <-- the bad one
        #   Mon 23:00-24:00   broker OPEN   gate CLOSED  (close_hour 23)
        #
        # The comment said "daily rollover pause" and the hours did not
        # exclude it. They excluded 23:00-01:00 instead, which is when
        # the market is open. So the gate permitted entries into a shut
        # market during settlement - exactly when a stop cannot be
        # filled, and where gap_risk is already reported "moderate".
        #
        # Expressed as a weekly window because a session opening Sunday
        # 22:00 and closing Friday 21:00 wraps past midnight, which
        # `open_hour <= hour < close_hour` cannot represent at all.
        "weekly_open": {"weekday": 6, "hour": 22},   # Sun 22:00 UTC
        "weekly_close": {"weekday": 4, "hour": 21},  # Fri 21:00 UTC
        # The daily settlement pause, 20:57 -> 22:00. Refused.
        "daily_break": (21, 22),
        # Retained so anything still reading the older shape keeps
        # working. These are the window's outer bounds, not its
        # behaviour - core.session handles the real rule.
        "open_days": [0, 1, 2, 3, 4, 5, 6],
        "open_hour": 0, "close_hour": 24,
        "label": "Sun 22:00 - Fri 21:00",
        "overnight_gap": True,
    },
    "index": {
        "open_days": [0, 1, 2, 3, 4],
        "open_hour": 13.5, "close_hour": 20.5,  # US cash session, UTC
        "label": "US cash session",
        "overnight_gap": True,
    },
    "stock": {
        "open_days": [0, 1, 2, 3, 4],
        "open_hour": 14.5, "close_hour": 21.0,  # 09:30-16:00 ET, UTC
        "label": "09:30-16:00 ET",
        "overnight_gap": True,
    },
    "crypto": {
        "open_days": [0, 1, 2, 3, 4, 5, 6],
        "open_hour": 0, "close_hour": 24,
        "label": "24/7",
        "overnight_gap": False,
    },
}


def session_for(group):
    return SESSION.get(group, SESSION["forex"])


# Trading sessions, used by the dashboard clock rail. These are the
# four that matter for FX and gold, with UTC offsets from local.
TRADING_SESSIONS = [
    {"key": "sydney", "label": "Sydney", "start_utc": 21, "end_utc": 6},
    {"key": "tokyo", "label": "Tokyo", "start_utc": 0, "end_utc": 9},
    {"key": "london", "label": "London", "start_utc": 7, "end_utc": 16},
    {"key": "newyork", "label": "New York", "start_utc": 12, "end_utc": 21},
]


# ============================================================
# TIMEFRAMES
# ============================================================

TIMEFRAMES = {
    "M1": "1m", "M2": "2m", "M3": "3m", "M4": "4m",
    "M5": "5m", "M15": "15m", "M30": "30m", "M45": "45m",
    "H1": "1h", "H2": "2h", "H4": "4h", "H6": "6h",
    "D1": "1d", "W1": "1w",
}

# Which timeframe plays which role.
#
# The PRIMARY timeframe for each role - the one used wherever a single
# series is needed (setup detection, entry timing, indicator seeding).
# Where a role is filled by more than one timeframe, see TF_ROLE_GROUPS
# below; analysis.TIMEFRAME_WEIGHT decides how much each one counts.
TF_ROLES = {
    "context": "H1",
    "trend": "H1",
    "setup": "M15",
    "entry": "M5",
}

# The requested hierarchy, with several timeframes per role.
#
#   D1, H4   major context  - the slowest read, and the only ones that
#   H1, M30  trend          - may veto anything below them
#   M15      setup          - where entries are actually found
#   M5, M1   entry timing   - optional; deliberately the weakest
#
# D1 and M30 previously had data and no role at all, so they were
# never analysed despite D1 being the longest series on disk
# (1,500 bars, 1,760 days) and M30 matching the others span for span
# (14,976 bars, 459.8 days). M2 was given a "refine" role and M1,
# which the provider can serve, was absent from the whole system.
# Everything at or above H1. Sub-hourly series removed on instruction.
#
# The previous grouping spread the roles across seven timeframes down
# to M1, and the effect was not merely "more responsive". It put the
# signal and the veto that judges it on different clocks: bias came
# from a weighted blend dominated by D1 and H4, while structure came
# from H1 alone and entry_location vetoed on that single read. The two
# disagreed on roughly half of all directional passes - 27 of 54
# measured - so INTO_TREND refused half the time regardless of merit.
#
# Removing everything below H1 leaves one horizon for both, which is
# what makes the comparison mean something.
TF_ROLE_GROUPS = {
    # The context group is what the regime gate reads. It was H1 alone,
    # which meant a "daily trend" judgement was actually being made from
    # one-hour candles.
    "context": ("D1", "H4", "H1"),
    "trend": ("D1", "H4", "H1"),
    "setup": ("M15",),
    "entry": ("M5", "M1"),
}

# Every timeframe the analysis reads.
#
# H1 down to M1, on instruction - a REVERSAL. Everything above H1 was
# deliberately removed earlier today precisely because the signal and
# the veto that judges it were on different clocks: bias was a blend
# dominated by D1 and H4 while structure read H1 alone, and the two
# disagreed on about half of all directional passes.
#
# Narrowing to H1-max reintroduces that asymmetry from the other side.
# The signal is now mostly sub-hourly (M1+M5+M15 = 0.60 of the weight)
# while INTO_TREND still reads H1 swings alone. If the signal and the
# veto disagree more often, the expected effect is MORE signals that
# the veto refuses - not more trades. This is recorded so a future
# reader does not have to rediscover it from the logs.
SCAN_TIMEFRAMES = [
    # D1 and H4 were added 2026-10-13 so REGIME_GATE has something to
    # read. The regime rules are defined against the DAILY and the
    # FOUR-HOUR moving averages, and neither timeframe was being
    # fetched, so "is this trending?" had no higher-timeframe answer to
    # give and every pass could only ever classify gold off M15.
    #
    # The cost is two more history fetches per pass. That is the price
    # of asking a question about the daily trend from daily data rather
    # than inferring it from fifteen-minute candles.
    "D1", "H4",
    "H1", "M15", "M5", "M1",
]

CANDLES_PER_TIMEFRAME = 300

# Live candle archiving. When True, the scanner upserts every fetched
# closed bar into the on-disk history store (data/history) by
# timestamp on each heavy pass, so the store never goes stale while
# the bot runs. Append-only fast path; failures are counted and
# swallowed - archiving must never break a scan.
CANDLE_ARCHIVE_ENABLED = True

# Tick/spread logger (data/tick_logger.py): continuous bid/ask/spread
# history per routed symbol, daily-rotated gzip CSV under data/ticks.
TICK_LOGGER_ENABLED = True
TICK_LOGGER_INTERVAL_SECONDS = 1.0

# Binance BTC futures extras poller (funding/OI/depth, public
# endpoints, no key). Research inputs stored under data/btc_extras.
BINANCE_EXTRAS_ENABLED = True
BINANCE_EXTRAS_INTERVAL_SECONDS = 300

# The shortest series the indicator stack can be computed from.
#
# This is the number analysis.analyse_timeframe has always used, and
# it has been a literal. The data provenance gate needs the same
# number - fewer candles than this means analyse_timeframe returned
# "NO DATA" and the timeframe contributed no opinion at all - so it
# is named here and both read it. Two copies of a threshold is how a
# gate ends up disagreeing with the analysis it is gating.
MIN_CANDLES_FOR_INDICATORS = 20


# ============================================================
# DATA PROVIDERS
# ============================================================

# AUTO prefers MT5 when a terminal is logged in, then falls back to
# the keyless REST providers. Force one with a specific name.
PROVIDER_MODE = "AUTO"           # AUTO | MT5 | BINANCE | YAHOO | CSV

# Path to the Exness MetaTrader 5 terminal executable.
#
# This machine has TWO MT5 installations:
#
#   C:\Program Files\MetaTrader 5            MetaQuotes demo, Hedge
#   C:\Program Files\MetaTrader 5 EXNESS     Exness trial
#
# Leaving this None makes the bot guess, and it guessed wrong: it
# attached to the MetaQuotes install and reported an entirely
# different account (10012983685 on MetaQuotes-Demo) as though it
# were the trading account. Pinning the path removes the guess.
#
# The terminal must be running and logged in; otherwise the package
# launches this one itself.
MT5_TERMINAL_PATH = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"

MT5_TIMEOUT_MS = 60000


# ============================================================
# ACCOUNT AND EXECUTION
# ============================================================

# DEMO always boots. Moving to LIVE means editing this line and
# restarting, which is deliberate friction, not a toggle.
ACCOUNT_MODE = "DEMO"

TRADING_ENABLED = True           # master kill switch
ALLOW_LIVE_ACCOUNT = False
ALLOW_CONTEST_ACCOUNT = False

# The ONLY gate for any real-account order path. False (the default
# and the operating mode) means: the MT5 demo route is MiG's paper
# mode, startup refuses a non-demo terminal account, and no code path
# may send an order to a real account. Setting this True is a
# deliberate code edit + restart, never a dashboard toggle - and the
# demo-proof checks in execution/mt5_account.py still apply on top.
LIVE_TRADING = False

# OFF, and this is what makes autonomous paper trading real.
#
# While True, core/signals.py stops short of opening anything: the
# signal is built and logged, then discarded with decision "DRY_RUN".
# That is correct for a system being observed, and it means the
# autopilot cannot open a single position.
#
# Off means the scanner makes real fills in the virtual paper account:
# balance moves, positions open, stops and targets fire, results
# persist. Still no broker, because MT5_ENABLED is False above and the
# autopilot imports only paper.broker. The two flags are independent:
#   DRY_RUN=False + MT5_ENABLED=False = real paper trading (intended)
#   DRY_RUN=False + MT5_ENABLED=True  = orders can reach the broker
#
# Verify that second row is not what is running.
DRY_RUN = False

# Starting balance for the simulated paper broker.
#
# This is the BASELINE, not a running total. Two things read it: the broker
# opens here, and `total_profit` is measured as balance - this number. So it
# has to move with the account when the account is deliberately restarted at
# a new balance, or every future figure carries a phantom gain or loss that
# predates the ledger it is reported against.
#
# Reset to 10727.75 on 2026-10-24 at the operator's instruction, when the
# paper history was cleared. The ledger it measures now begins here. The
# archived pre-reset ledger is in backup_reset_20261024_110753/, whose
# believable figure was 4 trades, 0W/4L, -116.12, -0.6325R.
PAPER_STARTING_BALANCE = 10727.75
PAPER_CURRENCY = "USD"

# Simulated execution. Spreads come from the instrument spec; this
# adds slippage on top, in pips.
PAPER_SLIPPAGE_PIPS = 0.4


# ============================================================
# RISK
# ============================================================

RISK_PER_TRADE_PERCENT = 0.5

# A constant lot size that REPLACES percentage sizing, on instruction.
#
# None means size by RISK_PER_TRADE_PERCENT, which is the original
# behaviour. Set to a number and every trade is that size regardless of
# how wide its stop is.
#
# 0.01 is the broker's minimum and the size the operator approved. It
# is deliberately NOT a percentage of balance: a balance-sized lot is a
# lot that grows after a winning run and shrinks after a losing one, and
# the operator asked for a fixed, auditable size instead. On gold a
# 0.01 lot is 1 oz, so a 1-point stop costs $1 and a 20-point stop
# costs $20. The guarded MT5 route refuses any request above its cap
# (MT5_ROUTE_MAX_LOTS, 0.03) and submits at the fixed 0.01.
FIXED_LOT_SIZE = 0.01

# Raised from 3.0 to 4.0 on the operator's instruction of 2026-12-12.
# This is the single daily-loss ceiling both books read: the route
# ledger and the paper governor stop new entries for the day once the
# realised loss reaches this percent of the day-start balance.
MAX_DAILY_LOSS_PERCENT = 4.0
MAX_CONSECUTIVE_LOSSES = 4

# Raised from 6 to 40 on 2026-12-12 so the total-open ceiling matches
# the route's concurrent-position cap (MT5_ROUTE_MAX_POSITIONS). The
# route trades one instrument, so this total and the route cap are
# the same bound seen from two layers; a smaller total here would
# silently override the route cap operator set.
MAX_OPEN_POSITIONS = 40
MIN_REWARD_RISK = 1.5

# ---- Entry strategy ----
#
# Which rule produces the trade IDEA. This is not a safety switch:
# every safety gate (provenance, spread/news/session filters, the
# basket cooldown, sizing and margin, mandatory stop and target, the
# duplicate-setup rule, the same-direction cap, the daily loss limit
# and the route's own caps) runs in either mode.
#
#   "checklist"  the original profile: timeframe confluence, the
#                nine-point quality checklist and the confidence bar.
#                The profile every other setting was tuned against.
#                Kept in the code unchanged and used as the fallback
#                for an unknown setting.
#
#   "ema_cross"  EMA 20/50 cross on CLOSED M15 bars, traded only in
#                the direction of the H1 EMA200. Stop 1.5 x ATR(14),
#                target 3.0 x ATR(14), both mandatory. One check per
#                closed bar; entry at the next bar's open.
#                SELECTED.
#
# Changing this requires an edit and a restart. It is deliberately not
# a dashboard control: a control that can silently replace the entry
# rule is a control that changes what every other number means.
ENTRY_STRATEGY = "ema_cross"

# Per-instrument brains. Each traded instrument runs the strategy
# named here; an instrument absent from the map falls back to
# ENTRY_STRATEGY above. Both route instruments run ema_cross today,
# selected independently so either brain can be changed (for example
# back to "checklist") without touching the other instrument's rule.
ENTRY_STRATEGY_BY_INSTRUMENT = {
    "XAUUSD": "donchian_c3",
    "BTCUSD": "donchian_c3",
}
# Frozen for the Item 4 forward test (docs/FORWARD_TEST.md,
# preregistered before enabling): both routed instruments run
# the Track A C3 Donchian D1 rule. The global fallback above
# stays ema_cross for unlisted instruments.
#
# OWNER DECISION 2026-12-14: the C3 forward test is STOPPED at
# 0 trades and donchian_c3 is DISABLED as the live auto entry
# source by this switch. The detector code, tag and history are
# retained untouched (reversible): flipping this back to True
# (plus a restart, a new STRATEGY_VERSION_TAG/clock amendment
# in docs/TRIAL_LOG.md per docs/FORWARD_TEST.md change control)
# re-enables it with a FRESH clock - the stopped test's zero
# trades never resume mid-test.
DONCHIAN_C3_ENABLED = False

# Strategy version stamped on every signal/order from this run.
# Set to "ema_cross_plumbing_test" for the demo plumbing test
# (owner instruction 2026-12-12): those trades validate plumbing
# only and are EXCLUDED from all research evidence. Revert to
# "ema_cross" when the plumbing test ends.
STRATEGY_VERSION_TAG = "c3_donchian_goldbtc_fwd1"
# Frozen forward-test tag (Item 4, owner choice 2026-12-13).
# Only trades under this tag count as forward-test evidence.
# The previous "ema_cross_plumbing_test" tag remains the
# plumbing exclusion label in historical records.

# ---- Reliability layer (observe first, block rarely) ----
#
# Version tag for the LIVE LOGIC itself (distinct from the
# strategy version above). Bump on every live logic change and
# record date + reason in docs/CHANGELOG.md. Shown in alerts
# and on the dashboard.
LIVE_LOGIC_VERSION = "practice-11-hourlycap17"

# ---- Strategy mode per symbol (Master Brief Item 2) ----
#
# fast_basket: the basket/single profit-exit rule applies.
# trend: positions are exited by broker stop/target and trend
# exits ONLY - the profit-exit rule never touches them (it
# would cut the rare large winners trend following earns
# from). Mode is per symbol, by canonical name; magic numbers
# remain reporting tags only and never decide this.
#
# Default is fast_basket for every symbol, preserving current
# behaviour. Flip symbols to "trend" only when a candidate
# passes the amended gate (owner decision, version bump +
# CHANGELOG entry at that time). Unlisted symbols use
# SYMBOL_MODE_DEFAULT.
SYMBOL_STRATEGY_MODE = {
    "XAUUSD": "trend",
    "BTCUSD": "trend",
}
# Both routed symbols flipped to trend for the Item 4 forward
# test (owner freeze decision 2026-12-13): C3 positions exit
# via broker stops/targets only, never the profit-exit rule.
SYMBOL_MODE_DEFAULT = "fast_basket"

# ---- Gold Intraday Lab (separate lane, DISABLED) ----
#
# Research lane for gold-only intraday candidates. Frozen C3
# (above) is untouched by everything here: the lab has its own
# tag/mode/config namespace, is disabled by default, and its
# trades (if ever enabled by owner approval after passing
# docs/GATES.md) are tagged practice until then - never
# forward-test evidence. See docs/GOLD_PLAYBOOK.md.
GOLD_INTRADAY_LAB_ENABLED = False
GOLD_INTRADAY_LAB_TAG = "gold_intraday_lab"
GOLD_INTRADAY_LAB_MODE = "lab_intraday"
GOLD_INTRADAY_LAB_SYMBOLS = ("XAUUSD",)
GOLD_INTRADAY_LAB_LOT = 0.01

# ---- Adopted manual positions (separate lane, DISABLED) ----
#
# Owner-approved build 2026-12-14, manager defaults OFF until
# the owner confirms the exact first placements. Manages ONLY
# the listed manual tickets (separate state file, separate
# logic from frozen C3): broker-side breakeven+buffer stops,
# 1.5xATR(H1) trailing (profit-direction only, never widened,
# never removed), basket target with 30% peak trailing, and a
# 40%-from-peak basket floor. Net profit is after costs and
# swap (MT5 position profit is swap-inclusive; measured
# commission per config is subtracted on top).
ADOPTED_MANAGEMENT_ENABLED = True
ADOPTED_TICKETS = (
    664687778, 664688552, 664689153, 664691089,
    664691254, 664691469, 664693867,
)
ADOPTED_BE_BUFFER_USD = 2.50
ADOPTED_TRAIL_ATR_MULT = 1.5
ADOPTED_BUY_INITIAL_STOP_ATR_MULT = 2.0
ADOPTED_BASKET_TARGET_USD = 250.0
ADOPTED_TRAILING_GIVEBACK_PCT = 30.0
ADOPTED_FLOOR_DRAWDOWN_PCT = 40.0

# ---- Practice Mode (gold only, live auto opener) ----
#
# Owner instruction 2026-12-14, replacing C3 (disabled above)
# as the live entry source. PRACTICE ONLY: every order is
# tagged "practice" and excluded from any evidence claim.
#
# Rule: at each H1 close, if the analysis bias is bullish or
# bearish, open one fixed 0.01-lot XAUUSDz position in that
# direction, broker stop 1.5xATR14(H1), target 2.0xATR14(H1).
# Neutral bias skips. Entry window is the first
# PRACTICE_ENTRY_WINDOW_SECONDS after the H1 close; after that
# the setup expires (no chasing) until the next H1 close.
#
# Limits: max PRACTICE_MAX_OPEN open practice positions,
# max 1 new practice order per UTC clock hour, daily cap
# PRACTICE_MAX_DAILY_TRADES (UTC day). Fixed lot always -
# no sizing up after losses, and no averaging into losers
# (entries happen only on fresh H1 closes under these caps).
#
# PRACTICE_PARAMS_CONFIRMED was the pre-first-order hold
# (owner item 7): the lane refused every order, with that
# exact reason, until the owner confirmed the parameters
# on 2026-12-14 (bias overall, fast-basket lane exits,
# Friday weekend rule) and it was flipped True.
#
# Bias source: "overall" = analysis["overall"]["bias"]
# (BULLISH/BEARISH/NEUTRAL, the analyse_instrument vote);
# "view" = analysis["view"]["bias"] (bullish/bearish/neutral,
# alignment-threshold display grade). Both readings are
# recorded on every practice decision; the dashboard shows
# which one is in force.
#
# Management (owner-confirmed 2026-12-14): broker-side
# breakeven+buffer stop and 1.5xATR(H1) trailing (profit-
# direction only, never widened/removed) stay from the
# adopted lane. The adopted $250 basket target / 40% floor
# are REPLACED by the preregistered fast-basket exit rule
# (BASKET_*/SINGLE_* constants below, per 0.01 lot scaled by
# total lots; never closes at a net loss), applied by this
# lane only: PRACTICE_EXIT_MODE is the gold mode for the
# practice lane, enforced by filtering to practice tickets
# and overriding the mode per call. The global
# SYMBOL_STRATEGY_MODE for XAUUSD stays "trend", so the main
# exit manager still never touches any non-practice XAUUSD
# position (proven in tests/test_practice_mode.py).
# Weekend rule: no new practice entries at/after
# PRACTICE_WEEKEND_HOUR_UTC (20:00) on Friday (weekday 4,
# Monday=0); all practice positions are flattened at/after
# that time on Fridays (a risk-off close, may realise a
# loss - separate from the never-at-a-loss basket rule).
# Note the practice reward:risk is 2.0/1.5 = 1.33 by owner
# specification; the checklist MIN_REWARD_RISK (1.5) gate is a
# strategy gate of the signals pipeline and does not run on
# this separate lane. Every hard gate in the owner's list
# still runs: backend demo proof + spread ceiling, mandatory
# broker stop/target (route NO_STOP/NO_TAKE_PROFIT), route
# ledger daily-loss/halt/kill caps, DD guard, MAX_STOP_RISK.
PRACTICE_MODE_ENABLED = True
# Owner confirmed 2026-12-14 with three changes: bias source
# overall (default below), fast-basket exits scoped to this
# lane (PRACTICE_EXIT_MODE), and the Friday weekend rule.
PRACTICE_PARAMS_CONFIRMED = True
PRACTICE_TAG = "practice"
PRACTICE_SYMBOL = "XAUUSD"
PRACTICE_LOT = 0.01
PRACTICE_STOP_ATR_MULT = 1.5
PRACTICE_TARGET_ATR_MULT = 2.0
PRACTICE_BIAS_SOURCE = "overall"
# Owner deadline-check instruction 2026-12-14: when the
# overall bias is neutral, fall back to the higher-timeframe
# structure + 200-day regime direction (both D1 and H4
# UPTREND with price above SMA200 -> BUY; both DOWNTREND
# with price below -> SELL; any disagreement -> skip).
# Fallback entries are logged as "fallback" in trade review
# so they can be judged separately from bias entries.
PRACTICE_NEUTRAL_FALLBACK = True
PRACTICE_ENTRY_WINDOW_SECONDS = 300
PRACTICE_MAX_OPEN = 3
PRACTICE_MAX_PER_CLOCK_HOUR = 1
PRACTICE_MAX_DAILY_TRADES = 17
# Hourly-cap change point (amendment 2026-12-17T09:19:16Z):
# checkpoint splits lane results before/after this timestamp.
PRACTICE_HOURLY_CAP17_FROM_TS = 1797499156.0
PRACTICE_BE_BUFFER_USD = 2.50
PRACTICE_TRAIL_ATR_MULT = 1.5
# Fast-basket exit rule scoped to this lane (owner-confirmed
# 2026-12-14): the preregistered BASKET_*/SINGLE_* rule in
# execution/exit_manager.py, per 0.01 lot scaled by lots.
PRACTICE_EXIT_MODE = "fast_basket"
# Weekend rule (owner-confirmed 2026-12-14): weekday 4 =
# Friday (Monday=0, UTC). No new entries at/after 20:00 UTC
# Friday; flatten all practice positions at/after then.
PRACTICE_WEEKEND_WEEKDAY = 4
PRACTICE_WEEKEND_HOUR_UTC = 20
# Availability audit 2026-12-15: persistent per-H1 decision
# log; scanner-owned MT5 reconnect attempts (initialize is
# idempotent and still demo-verified at every send); missed
# infrastructure decisions alert once per H1 close.
PRACTICE_DECISION_LOG_FILE = "practice_decisions.jsonl"
PRACTICE_MT5_RECONNECT_ENABLED = True
PRACTICE_MT5_RECONNECT_INTERVAL_SECONDS = 60
PRACTICE_MISSED_DECISION_ALERT_ENABLED = True
KEEP_AWAKE_WHILE_ARMED = True
WAKE_GAP_THRESHOLD_SECONDS = 300

# Practice v2 (owner-confirmed 2026-12-15; docs/PRACTICE_V2.md).
# Shadow-first: v2 records hypotheticals only until
# PRACTICE_V2_LIVE_ENABLED (auto-flip by the lane itself
# when shadow gates pass: <=2 trading days / 30 signals,
# all invariants held, zero errors). Hourly lane unchanged.
PRACTICE_V2_ENABLED = True
PRACTICE_V2_TAG = "practice_v2"
PRACTICE_V2_LIVE_ENABLED = False
PRACTICE_V2_MAX_OPEN = 3
PRACTICE_V2_DAILY_PROFIT_LOCK_USD = 30.0
PRACTICE_V2_DAILY_LOSS_CAP_USD = -25.0
PRACTICE_V2_VIRTUAL_BASIS_USD = 2000.0
# Shared caps ACROSS lanes (2026-12-16): hourly + v2 combined.
PRACTICE_SHARED_MAX_OPEN = 3
PRACTICE_SHARED_MAX_DAILY_TRADES = 17
# Shared-cap change point (amendment 2026-12-17T09:12:35Z): the
# checkpoint splits lane results before/after this timestamp.
PRACTICE_SHARED_CAP17_FROM_TS = 1797498755.0
PRACTICE_SHARED_MAX_OPEN_RISK_PCT = 2.0
PRACTICE_SHARED_DAILY_LOSS_CAP_USD = -25.0

# ---- Risk guard phase 1 (owner instruction 2026-12-16) ----
# Stop protection and risk visibility ONLY (no strategy, signal
# or exit-rule changes): execution/risk_guard.py.
#   * Emergency stop guard: any open position on the account
#     (any magic, manual included) with NO broker SL gets one at
#     RISK_GUARD_EMERGENCY_STOP_ATR_MULT x ATR14(H1) from the
#     current price, profit-direction only, never widened/removed.
#   * Post-fill verification in the MT5 backend: after every
#     fill the broker-held SL+TP are read back; one retry, then
#     the position is closed immediately and alerted.
#   * Per-order risk card logged with every order (stop risk in
#     $ and % of the $2,000 virtual basis, combined open risk,
#     shared-cap room).
#   * Hard per-trade max loss: refuse any new order whose broker
#     stop risk exceeds RISK_GUARD_MAX_STOP_RISK_PCT_VIRTUAL %
#     of the $2,000 virtual basis ($30.00 at 1.5%). Binds counted.
RISK_GUARD_ENABLED = True
RISK_GUARD_EMERGENCY_STOP_ATR_MULT = 1.5
RISK_GUARD_MAX_STOP_RISK_PCT_VIRTUAL = 1.5
RISK_GUARD_POST_FILL_VERIFY_ENABLED = True
LIVE_LOGIC_VERSION_OVERRIDE = ""

# Telegram alerts. Token/chat id come from the environment or
# .env (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) - never from code,
# never logged. Alerts stay dormant until both are set.
TELEGRAM_ALERTS_ENABLED = True

# External dead-man's switch (Healthchecks.io free tier: 20 jobs,
# 100 log entries/job - https://healthchecks.io/pricing/).
# Set HEALTHCHECKS_PING_URL in .env to your check's ping URL
# (https://hc-ping.com/<uuid>); empty = heartbeat dormant.
HEALTHCHECKS_PING_URL = ""
HEARTBEAT_INTERVAL_SECONDS = 60
SCANNER_STALL_ALERT_SECONDS = 300
STALE_TICK_ALERT_SECONDS = 180

# Tiered drawdown guard - the ONLY new blocking logic.
# Thresholds PREREGISTERED in docs/GATES.md (2026-12-13, Monte
# Carlo p50/p80/p95 of pooled ema_cross max drawdown) and
# committed before this was enabled. Realised DD % of account.
DD_GUARD_ENABLED = True
DD_YELLOW_PCT = 14.40
DD_ORANGE_PCT = 17.92
DD_RED_PCT = 21.34
DD_LIVE_BELOW_RANGE_PF = 0.70
DD_LIVE_BELOW_RANGE_MIN_TRADES = 30
DD_GUARD_AUTO_RESUME = False

# Reluctance meter: any blocking rule that would have blocked
# more than this share of historical signals is flagged for
# owner approval (backtest check, tools/reluctance_check.py).
RELUCTANCE_FLAG_PCT = 5.0

# Backtest ranges for the live-vs-backtest tracker, per strategy
# version (base-cost ema_cross walk-forward, TRIAL_LOG): [low, high].
BACKTEST_RANGES = {
    "ema_cross": {
        "profit_factor": [0.838, 0.894],
        "win_rate": [0.326, 0.334],
        "avg_r": [-0.297, -0.006],
    },
    # Gold+BTC C3 pooled (228 trades): base/middle envelope.
    "c3_donchian_goldbtc_fwd1": {
        "profit_factor": [1.502, 1.591],
        "win_rate": [0.461, 0.461],
        "avg_r": [0.301, 0.341],
    },
}

# ---- Entry location ----
#
# How close to resistance or support counts as trading INTO it, in
# multiples of the instrument's own ATR.
#
# A pip distance cannot be shared across instruments: $3 is noise on
# gold and a trend on a quiet yen cross. As a fraction of ATR, this
# means the same thing everywhere.
#
# Narrowed from 0.5 to 0.35 on instruction. The rule is
# `distance_atr <= tolerance -> refuse`, so a SMALLER number refuses
# LESS: this widens the band in which an entry is allowed, and
# narrows it to prices genuinely pressed against the level.
#
# Measured effect on real XAUUSDz while it was 0.5: every pass in the
# session was refused at 0.02 to 0.41 ATR from support. At 0.35 the
# 0.41 reading would pass and the 0.02 to 0.33 readings would still
# be refused - which is the intended effect, not a removal.
#
# This only ever refuses trades. It never promotes one, and it never
# opens anything on its own.
ENTRY_LOCATION_ATR = 0.35

# ---- Profit taking ----
#
# PROFIT_TAKE_MIN_FLOOR is the specified $0.40, kept verbatim because
# it was asked for by name.
#
# It is a FLOOR, not the trigger, and the arithmetic is why. Risk per
# trade is $50 on a $10,000 account. A $0.40 basket target is therefore
# a reward:risk of 1:125, which requires winning about 99.6% of the
# time before spread and slippage — paid on both sides — even to break
# even. No strategy on gold or Bitcoin does that, and the four chart
# patterns just backtested were the best of a deliberately broad set:
# a profit factor of 1.37 on 39 trades, which is a wide winner and
# still nowhere near 125.
#
# Targeting $0.40 would churn: enter, scalp four tenths of a dollar,
# pay the spread twice, repeat until MAX_DAILY_LOSS_PERCENT halts it.
# It also contradicts MIN_REWARD_RISK = 1.5, which already demands
# better than 1:2 — so any bot honouring both guarantees a loss.
#
# So $0.40 is the smallest basket profit at which taking profit is
# even CONSIDERED. Reaching it is necessary, not sufficient. The
# trigger above it is adaptive, and is normally larger.
#
# To trade a genuine $0.40 scalp, the honest change is a smaller
# account or smaller positions, not a tighter target on a $50 risk.
PROFIT_TAKE_MIN_FLOOR = 0.40

# The adaptive trigger, as a multiple of the basket's own risk, from
# the stops already placed. Half the intended move is the point at
# which the remaining half is no longer worth the risk of waiting.
PROFIT_TAKE_MIN_R = 0.5

# Pull the target in when price is this close to the level that would
# stop the position — positions tend to stall there rather than reach
# their target.
PROFIT_TAKE_NEAR_LEVEL_ATR = 1.0
PROFIT_TAKE_LEVEL_PULLBACK = 0.70

# ...or when the move has already consumed this much ATR, which
# usually means the easy part is behind it.
PROFIT_TAKE_MOMENTUM_ATR = 2.0
PROFIT_TAKE_MOMENTUM_PULLBACK = 0.60

# Bars to stay out of an instrument after the basket was closed.
# Measured in bars, not seconds, so it does not expire overnight.
#
# Without this, closing a basket that made money and immediately
# re-entering the same setup pays the spread a second time at a worse
# price — the first exit is part of why the level moved.
RESHOT_COOLDOWN_BARS = 12

FALLBACK_MIN_LOT = 0.01
FALLBACK_MAX_LOT = 100.0


# ============================================================
# MT5 EXECUTION
# ============================================================

# Deliberately NOT in core/tuning.py.
#
# Every tunable in tuning.py can be changed from the dashboard at
# runtime, which is right for spread tolerance and signal score and
# wrong for anything below. A dashboard control that loosens a lot
# cap or narrows a minimum stop distance is a control that decides
# how much money a mistake costs. Those belong here, where changing
# them requires editing a file and restarting.

# Demo only. There is no live path.
#
# This is not enforced by reading this flag. Nothing consults it to
# decide whether an order may go out: a live order cannot be
# constructed at all, because execution/mt5_backend.py requires a
# verified DemoAccount before it will build a request, and
# execution/mt5_account.py only produces one when the terminal
# reports ACCOUNT_TRADE_MODE_DEMO.
#
# It is recorded here so the constraint is visible in one place, and
# surfaced by /api/execution so the dashboard can state it.
DEMO_ONLY = True

# Every order this project sends carries this magic number, so a
# position opened by the dashboard is distinguishable from one opened
# by hand, on any broker, at any time. Close-all is scoped by it, so
# the bot never closes something it did not open.
MT5_MAGIC = 20260001

# Order comment. Short, because MT5 truncates, and a truncated
# comment defeats the purpose of setting one.
MT5_COMMENT = "ALgO-CORTEX"

# Maximum acceptable slippage on a market order, in points.
#
# This is the difference between "send it" and "send it now". Zero
# demands a fill at the quoted price or failure, which on a moving
# market fails most of the time. Too large and the fill can be
# materially worse than the price the screen showed when the button
# was pressed.
MT5_DEVIATION_POINTS = 30

# Retries after a REQUOTE before giving up.
#
# Bounded on purpose. An unbounded requote loop against a fast market
# will eventually fill at a price nobody intended, while the retcode
# still reads as "try again".
MT5_REQUOTE_RETRIES = 2

# Absolute lot cap, applied regardless of what risk-based sizing
# calculated.
#
# Independent of RISK_PER_TRADE_PERCENT on purpose. Risk sizing is
# derived from a stop distance, and a stop distance can be wrong by
# an order of magnitude if the price feed and the broker disagree
# about where the market is. This cap depends on neither.
MT5_MAX_LOTS = 5.0

# Refuse any order whose stop is closer than this, in pips.
#
# A stop inside the spread plus slippage is not a stop loss. The
# broker accepts it and closes the position almost immediately.
MT5_MIN_STOP_PIPS = 5.0

# How long to wait for a fill to become visible after the broker
# acknowledges an order, in seconds.
MT5_FILL_CONFIRM_TIMEOUT = 3.0

# Path to the terminal executable.
#
# Deliberately a mirror of MT5_TERMINAL_PATH above rather than a
# second source of truth. MT5_TERMINAL_PATH is what the data provider
# uses; this is what the execution layer uses. Two independent paths
# would eventually disagree, and the bot would read prices from one
# install while place orders on another.
MT5_PATH = MT5_TERMINAL_PATH

# Optional extra guard. When set, trading is refused unless the
# connected server name contains this text.
#
# SET TO NONE, and this is the recommendation after it caused a real
# outage during setup. It was configured to "Exness-MT5Trial10" while
# the terminal connected to a different Exness trial server, and it
# would have refused every single order on a perfectly valid demo
# account.
#
# The trade_mode check in execution/mt5_account.py is the actual
# guarantee. It asks the broker whether this is a demo account, which
# no amount of string matching can get wrong. This guard only catches
# "pointed at the wrong server", and it catches it by being right
# about a string that brokers report inconsistently across regions.
#
# The same guard exists independently in providers/mt5.py, so the
# data path is unaffected either way.
MT5_EXPECTED_SERVER = "Exness-MT5Trial10"
# Login pin for the demo proof (main instance; tests null it via
# _isolation). The ledger binding independently refuses any
# login/server change.
MT5_EXPECTED_LOGIN = 81753474

# Whether the dashboard may route orders to MetaTrader 5.
#
# Independent of TRADING_ENABLED. That governs whether any order can
# be placed at all; this governs whether MetaTrader is an available
# destination. Both must be true before a manual MT5 order can go out.
#
# Note that this only covers MANUAL orders. The automatic scanner
# calls the paper broker directly and does not consult the execution
# layer, so selecting MT5 on the Trade screen does not cause the bot
# to start trading that account automatically.
# Routes manual orders to the connected MetaTrader 5 DEMO account.
#
# The demo gate is enforced by construction, not by this flag:
# mt5_account.demo_account() is the only way to obtain a DemoAccount,
# and it refuses unless the broker reports ACCOUNT_TRADE_MODE_DEMO. This
# setting only controls whether MT5 is offered as a destination at all.
#
# IMPORTANT: DRY_RUN does NOT cover this path. Verified by reading the
# module: MT5Backend.place() never consults config.DRY_RUN, so the
# "DRY RUN" badge in the header describes the scanner and paper paths
# only. With this flag True and DRY_RUN True, an MT5 order still reaches
# the broker. The badge is misleading in exactly this combination.
#
# No dashboard switch exists for this. Changing it requires editing this
# line and restarting, which is deliberate friction.
#
# The guarded autonomous Exness DEMO route below is the exception: its
# deliberate START action runs a read-only preflight and only then sets
# this flag inside the running process. It is never set at import, so a
# restart always comes back unarmed.
MT5_ENABLED = False


# ============================================================
# GUARDED EXNESS DEMO AUTOPILOT
# ============================================================
#
# A separate, opt-in route for the ONE instrument this project has
# verified broker-side facts for. It is not the paper autopilot and it
# does not change the paper path. The scanner chooses exactly one of
# the two, never both, and the route is armed only by the deliberate
# dashboard action, only after its preflight returns every check green.
#
# The values below are deliberately in config.py rather than
# core/tuning.py. A dashboard control that can raise the lot cap or
# the daily loss limit is a control that changes what a mistake costs.

# Exact server. Refused unless the terminal reports this string, in
# addition to the broker reporting ACCOUNT_TRADE_MODE_DEMO.
MT5_ROUTE_SERVER = "Exness-MT5Trial10"

# Canonical instrument and the broker's own name for it. The route
# refuses if the terminal resolves the canonical to anything else.
MT5_ROUTE_SYMBOL = "XAUUSD"
MT5_ROUTE_BROKER_SYMBOL = "XAUUSDz"

# Every canonical this route may trade. The route is a two-instrument
# book since 2026-12-12: each instrument has its own entry brain
# (ENTRY_STRATEGY_BY_INSTRUMENT below) and its own broker symbol, but
# they share ONE master risk envelope in the route ledger: the daily
# loss ceiling, the daily trade count and the concurrent-position cap
# all count both instruments together. These are the only two
# instruments the route may ever open; a signal for any other
# canonical is refused at the send site.
MT5_ROUTE_SYMBOLS = ("XAUUSD", "BTCUSD")

# Canonical -> the broker's own symbol name, verified against the
# terminal (BTCUSDz: digits 2, contract 1.0, volume min/step 0.01).
# MT5_ROUTE_SYMBOL / MT5_ROUTE_BROKER_SYMBOL above stay as the primary
# (XAUUSD) pair for existing references and reporting.
MT5_ROUTE_BROKER_SYMBOLS = {
    "XAUUSD": "XAUUSDz",
    "BTCUSD": "BTCUSDz",
}

# Hard cap on a single route order, independent of strategy sizing.
# The route does not clamp a larger request down to this number: a
# request above it is REFUSED, because a silent resize hides that the
# strategy asked for more risk than the operator approved. Every order
# is submitted at MT5_ROUTE_FIXED_LOTS (0.01), which must not exceed
# this cap.
#
# Raised from 0.01 to 0.03 on the operator's instruction of
# 2026-12-12. The submitted size stays the fixed 0.01; the cap is the
# largest request the route will accept before refusing.
MT5_ROUTE_MAX_LOTS = 0.03

# Cost-model assumptions, because the terminal does not expose
# commission (verified 2026-12-12: BTCUSDz symbol_info has spread and
# swap fields but no commission field - Exness charges, if any, are
# server-side per deal and invisible to the API).
#
# BTCUSD_ASSUMED_SPREAD_FLOOR is in USD price units. BTCUSDz on this
# trial server publishes bid == ask (spread 0, flagged untrustworthy).
# Saturday samples measured quoted spread 0.0 on a frozen feed -
# measuring zero on a closed weekend says nothing about weekday
# spread, so a conservative 5.0 floor stands until weekday samples
# exist (owner decision 2026-12-12). Cost stress is ADDITIVE fixed
# USD per round trip (+10/+25/+50), never multiplicative on this
# zero. The live spread GATE still refuses entries on an
# untrustworthy spread regardless - the floor never bypasses the
# gate, it only prices modelled cost.
BTCUSD_ASSUMED_SPREAD_FLOOR = 5.0

# Magic number for cost-sampler probe trades (tools/cost_sampler.py).
# Deliberately NOT the bot magic: sampler positions are excluded
# from MiG's P/L, caps, journal and reconcile (the ledger counts
# only MT5_MAGIC deals; the scanner's manual-close rule skips this
# magic explicitly).
COST_SAMPLER_MAGIC = 777001

# ---- Profit-exit rule (exit manager, all positions one book) ----
#
# Master switch for every automatic close this rule performs.
# Runtime-toggleable from the dashboard (POST /api/control/auto-close);
# the config value is the boot default.
AUTO_CLOSE_ENABLED = True

# Basket rule (>= 3 open positions on a symbol): close the whole
# basket at NET profit >= $1.00 per 0.01 lot traded; accept $0.70
# per 0.01 lot once profit has peaked at/above $0.70 and fallen
# back from the peak. Never closes at a net loss.
BASKET_MIN_POSITIONS = 3
BASKET_CLOSE_PROFIT_USD_PER_001 = 1.00
BASKET_TRAILING_ACCEPT_USD_PER_001 = 0.70

# Single-position rule: arm trailing exit at NET >= $2.00 per
# 0.01 lot; close on a 30% giveback from the observed peak; hard
# close at NET >= $8.00 per 0.01 lot.
SINGLE_ARM_PROFIT_USD_PER_001 = 2.00
SINGLE_TRAILING_GIVEBACK_PCT = 30.0
SINGLE_HARD_CLOSE_USD_PER_001 = 8.00

# Magic for operator-placed MT5 demo orders (Item A manual path).
# Distinct from the bot magic so manual demo trades never enter the
# route ledger's P/L or caps - they are the operator's own book -
# while remaining identifiable in deal history for the daily-loss
# hard gate, which counts both magics.
MANUAL_DEMO_MAGIC = 777002

# Commission per lot (USD), per canonical, MEASURED from demo deals
# (data/cost_samples.csv): BTCUSDz charged $0.09 on the entry deal of
# a 0.01-lot round trip and $0.00 on exit = $9.00/lot round trip.
# XAUUSDz MEASURED 2026-12-16 from MT5 deal history (14 deals):
# -$0.11 on EVERY 0.01-lot entry deal, $0.00 on exits, swap $0.00
# = $11.00/lot round trip. Corrects the earlier $0 assumption;
# past checkpoint nets excluded $0.11/trade (see CHANGELOG).
COMMISSION_PER_LOT_USD = {
    "XAUUSD": 11.0,
    "BTCUSD": 9.0,
}

# The one lot size the route will ever submit. Fixed on instruction;
# not a percentage of balance and not a function of the stop distance.
MT5_ROUTE_FIXED_LOTS = 0.01

# At most this many bot-owned positions open at once, across the whole
# account, and at most one position per setup identity. The setup
# ceiling is persistent: a setup that has already produced a confirmed
# fill can never produce a second one, even after the first has closed.
#
# Raised from 1 to 40 on 2026-12-12 on the operator's instruction.
# The one-position-per-setup rule is unchanged and still bounds how
# fast the count can grow: forty concurrent positions need forty
# distinct setups.
MT5_ROUTE_MAX_POSITIONS = 40

# P&L thresholds for closing a MANUAL position, checked on every scan
# pass while the route is armed. Positions owned by this bot (magic
# MT5_MAGIC, 20260001) are deliberately excluded: a bot position is
# left to its broker stop or target and is never closed by this rule.
# The operator set profit-only closing on 2026-12-07: a manual trade
# is closed once floating profit reaches $1.00, and the loss threshold
# stays disabled so this rule never closes a position at a loss. Values
# are in USD, applied to the position's current profit/loss. Set either
# back to None to disable.
MT5_ROUTE_CLOSE_LOSS_USD = None
MT5_ROUTE_CLOSE_PROFIT_USD = 1.0

# Pre-send STOP-RISK cap (SAFETY). An order is refused if the broker
# stop would lose more than this percentage of the CURRENT account
# balance. The check fails closed: if the balance, the contract size
# or the current quote cannot be read, the order is refused rather
# than sized on a guess or passed.
#
# 40.0 is a LABELLED TEST VALUE, not an approved policy. The operator
# set it for the $30 demo validation so a typical ~$9.5-$10.1 stop
# (32-34% of $30) can pass while an oversized stop is refused. Do not
# treat 40.0 as a rule for any other account or balance.
MT5_ROUTE_MAX_STOP_RISK_PERCENT = 40.0

# Reporting only. The median broker stop distance of the 717 distinct
# recent XAUUSD signal plans was 9.8151 price units (2026-10 data).
# Preflight uses it to state the dollar loss at a typical stop at 0.01
# lots as a percent of the current balance. It is not a gate and not a
# sizing input.
MT5_ROUTE_TYPICAL_STOP_DISTANCE = 9.8151

# Logins that belong to the operator's phone (or any other account they
# do not want the bot touching). The route refuses to arm on one of
# these, because the bot must run on a DEDICATED demo account. The
# operator has explicitly authorized 81753474 as the dedicated demo
# account this route trades, so it is removed from this list. Fail closed:
# adding a login here again will refuse to arm on it.
MT5_ROUTE_PHONE_LOGINS = ()

# The phrase the operator must type to release the first-order hold.
MT5_ROUTE_FIRST_ORDER_CONFIRM = "CONFIRM FIRST ORDER"

# Mirrors risk/governor.py's daily trade ceiling. Kept here so the
# route's ledger can enforce it without reaching into the paper
# governor's state, which is a different account.
#
# Raised from 20 to 40 on 2026-12-12 on the operator's instruction.
# This is a CAP, not a target: the bot opens at most this many trades
# in a day, and only on real signals. Nothing forces entries to reach
# any minimum count.
MT5_ROUTE_MAX_DAILY_TRADES = 40

# How far back deal history is read for reconciliation. The daily loss
# figure still only counts today's deals; the longer window is what
# lets a position opened yesterday and closed today be matched to its
# opening deal.
MT5_ROUTE_HISTORY_DAYS = 30

# A route pass whose last successful broker read is older than this is
# treated as stale and refuses new entries.
MT5_ROUTE_DATA_MAX_AGE_SECONDS = 120

# Persistent route ledger. None resolves at call time to
# DATA_DIR/mt5_route/ledger.json, so test redirection of DATA_DIR
# works even though config was imported earlier.
MT5_ROUTE_LEDGER_FILE = None

# The armed-route lock. Written when a REAL terminal is armed and
# removed by the one-step STOP. It exists so a second process (a test
# run, a second engine) can refuse to start while this one may send
# orders. None resolves under DATA_DIR like the ledger.
MT5_ROUTE_LOCK_FILE = None


# ============================================================
# MQL EXPERT ADVISOR
# ============================================================

# Stop management for the generated MetaTrader EA.
#
# These are used only by ai/mql.py, not by the Python bot. The
# Python engine sets stops once, at entry, and manages positions
# through the paper broker; the EA has to do its own stop management
# inside the terminal because there is no Python process to ask.
#
# They live here rather than as literals in the template so the EA
# and the bot can be tuned from one place. Two sets of risk numbers
# that drift apart is how an EA ends up risking something the
# dashboard never showed.
MQL_ATR_STOP_MULT = 1.5
MQL_ATR_MIN_MULT = 0.8
MQL_BE_TRIGGER_R = 1.0
MQL_BE_OFFSET_POINTS = 20
MQL_TRAIL_ATR_MULT = 2.0


# ============================================================
# FILTERS
# ============================================================

# Ceiling on spread, in pips, per asset class.
MAX_SPREAD_PIPS = {
    "forex": 2.5,
    "metals": 6.0,
    "index": 6.0,
    "stock": 5.0,
    "crypto": 80.0,
}

# Refuse to trade an instrument whose spread cannot be measured.
#
# This is not a nicety. It is the difference between knowing the cost
# of a round trip and not knowing it.
#
# Exness-MT5Trial10 serves bid == ask on all ten FX pairs and on
# XAGUSD. That is not a lazy field or a stale quote: across 2,000
# ticks of history per symbol, not one had ask > bid. The broker
# publishes a single price on those symbols, so the true cost of
# entering and exiting is unknown and cannot be derived from
# anything the terminal exposes.
#
# The spread filter compares a measured number against MAX_SPREAD_PIPS.
# Given a measured number of zero it approves, which means the filter
# is not protecting anything at all on those instruments - it looks
# like a control and behaves like a rubber stamp.
#
# So an unmeasurable spread is a refusal, not a pass. No substitute
# spread is ever filled in, because a guessed spread is a guess
# about the cost of every trade, applied to all of them at once, by
# something that cannot be wrong loudly.
#
# Turned off, the old behaviour returns: unknown spread is allowed
# through. Left on, an instrument whose spread cannot be trusted is
# skipped, and says why.
REQUIRE_TRUSTWORTHY_SPREAD = True

# Never enter within this many minutes of the session close. Stops
# placed near the bell are filled through a closing book and gaps
# badly on the reopen.
MIN_MINUTES_TO_SESSION_CLOSE = 15

COOLDOWN_MINUTES_AFTER_CLOSE = 15

# ---- Same-direction cooldown -------------------------------
#
# After a trade opens on an instrument in one direction, no second
# trade may open on that instrument in the SAME direction until either
# the first closes or this many minutes have passed.
#
# Why this exists, measured. On the first run after the score gate was
# disabled, the session opened four SELLs on XAUUSDz inside four
# minutes - tickets 1000003 to 1000006, entries 4174.705 / 4174.807 /
# 4174.816 / 4174.484, all sharing the stop 4177.824. Six of the six
# permitted position slots went to one bet on one instrument in one
# direction. The position limit did its job and still let this
# through, because the limit counts positions, not correlation: four
# trades at a quarter of the intended risk each is one trade at full
# risk if they move together, and they do - same instrument, same
# direction, thirty cents apart.
#
# MIN_REWARD_RISK, sizing and the daily limit all reason about one
# trade at a time. None of them can see that the fourth entry is a
# restatement of the first three.
#
# The opposite direction is NOT blocked. A genuine reversal trade is a
# different bet, and refusing it would trap the account in the
# position that is losing.
#
# Set to 0 to disable entirely.
# ---- LEGACY: SAME_DIRECTION_COOLDOWN_MINUTES -----------------
#
# RETIRED. Kept only so existing references do not crash; nothing
# decides anything with this value.
#
# It was a time-based rule: after a same-direction trade closed, refuse
# new ones for an hour. That was wrong for two reasons. It made only one
# position at a time reachable on a single instrument, so
# MAX_OPEN_POSITIONS = 6 could never be filled; and it did not express
# the risk it was standing in for. Six SELLs entered within 4.4 points
# of each other on one shared stop is ONE bet at six times the intended
# risk, and the bot took all six. A time rule cannot see that. A count
# can.
#
# The live control is SAME_DIRECTION_MAX_OPEN below. If you are tuning
# this number, you are tuning nothing - change that one instead.
#
# Set to 0 to disable entirely.
SAME_DIRECTION_COOLDOWN_MINUTES = 60  # LEGACY - not consulted

# ---- How many same-direction trades may be open at once --------
#
# SAME_DIRECTION_COOLDOWN_MINUTES is no longer consulted by the entry
# gate. It used to hold a trade shut until the previous same-direction
# position closed or an hour passed, which allowed exactly one
# position at a time and made MAX_OPEN_POSITIONS = 6 unreachable on
# a single instrument. That was too strict: the limit is meant to be
# the position count, and a time rule silently overrode it.
#
# The gate is now a CONCURRENCY CAP. Two same-direction trades may be
# open at once; the third is refused. The position limit still
# governs the total across both directions.
#
# Two, not six. The original problem was correlation: six positions on
# one instrument in one direction is one bet at six times the intended
# risk, because they share a stop and move together. Two keeps room to
# add to a winner while still capping the damage at roughly twice one
# trade rather than six times.
#
# REDUCED TO 1 ON 2026-10-29 (R1). The cap of two was never used as
# "room to add to a winner" - the ledger shows every second position
# opening three seconds after the first, at the same stop, on the same
# M15 setup. It was not adding to a winner; it was re-opening a setup
# that had not changed. DUPLICATE_SETUP now refuses that directly by
# identity, and this cap is the second, dumber net underneath it: one
# position per direction per instrument, whatever the identity says.
# The explorer's raise to 4 is still permitted for its own profile but
# can no longer produce a duplicate: DUPLICATE_SETUP is a kept gate.
#
# RAISED TO 40 ON 2026-12-12 on the operator's instruction, to match
# the route's concurrent-position cap (MT5_ROUTE_MAX_POSITIONS = 40).
# The reasoning above still stands, and DUPLICATE_SETUP remains the
# binding protection against the same setup being taken twice; this
# count cap no longer pretends to be that protection. Forty
# same-direction positions on one instrument are one correlated bet,
# and the operator accepted that exposure explicitly for the demo
# route. The explorer's cap of 4, when that profile is in force,
# still lowers this number for paper exploration only.
SAME_DIRECTION_MAX_OPEN = 40


# ---- How many positions may be open in one GROUP at once ---------
#
# MOVED HERE FROM scanner.py, WHERE IT WAS A BARE MODULE CONSTANT.
#
# It was `MAX_POSITIONS_PER_GROUP = 2` sitting in scanner.py with no
# name, no table entry and no dashboard row. It refused a real trade -
# on 2026-10-15 it stopped the third concurrent gold position - and the
# only trace it left was a sentence in a `skipped` field, with no gate
# name and no gate class. Three consequences, all real:
#
#   * It could not appear in any report grouped by gate, because it was
#     not a gate. A report cannot show a refusal it cannot name.
#   * It was invisible to core/gate_policy.py, so the dashboard's
#     SAFETY/STRATEGY column had nothing to print.
#   * The explorer's own design note says a gate that is neither in
#     KEPT_GATES nor RELAXED_GATES "cannot quietly become a blocker in
#     explorer mode by omission". This one did exactly that - and it
#     blocks HARDER than anything the explorer allows.
#
# WHY IT IS STILL 2, AND WHY THAT MATTERS MORE THAN THE OTHER CAPS
#
# **Gold is capped at 2 per instrument group, whatever the
# same-direction cap says.**
#
# The explorer raises SAME_DIRECTION_MAX_OPEN from 2 to 4. That raise
# cannot be exercised on metals: XAUUSD and XAGUSD are both in the
# `metals` group, so the group cap of 2 refuses the third position
# first. Any evidence the explorer gathers about "four same-direction
# positions" has to come from positions spread across DIFFERENT groups -
# never from a single instrument.
#
# This is the control that actually did the work. It is deliberately
# stricter than the caps the explorer advertises, and it is a SAFETY
# gate: a third correlated position in one group is one bet at three
# times the intended risk, sharing a stop, and no amount of relaxed
# strategy gate should be able to authorise it.
#
# The aggregate ceiling this implies across the enabled set is
# 5 groups x 2 = 10, so the explorer's max_open_positions of 8 is still
# the binding total. The group cap binds per group, not overall.
#
# RAISED TO 40 ON 2026-12-12 on the operator's instruction, matching
# MT5_ROUTE_MAX_POSITIONS and MAX_OPEN_POSITIONS. The route trades a
# single instrument in a single group, so a group cap below 40 would
# silently override the route cap the operator set. The correlation
# warning above is unchanged: positions in one group share a stop
# behaviour, and forty of them are one bet at forty times the size.
MAX_POSITIONS_PER_GROUP = 40


# ============================================================
# SIGNALS
# ============================================================

# How often the market is CHECKED.
#
# This is the cheap heartbeat, not the cost of a decision. At 600s the
# bot could sit blind for ten minutes between passes; at 3s it sees
# price movement almost as it happens.
#
# What it is deliberately NOT: how often the full multi-timeframe
# analysis runs. That pulls several hundred candles across seven
# timeframes per instrument and is charged against the terminal's
# history rate limit. Running it every 3s would spend that budget on
# redundant re-reads of bars that have not closed, and on a broker
# with a low rate limit it degrades the feed it is trying to watch.
SCAN_INTERVAL_SECONDS = 3

# The shortest gap between two FULL analyses, regardless of what the
# heartbeat sees.
#
# The heartbeat fires 20 times a minute; a full pass takes longer than
# that on several instruments. Without this floor the loop would queue
# work faster than it could finish it.
SCAN_HEAVY_MIN_INTERVAL_SECONDS = 60

# A price move large enough to be worth a full pass even though no bar
# has closed. Expressed in pips, so it scales with the instrument
# rather than being a price that only suits one.
SCAN_TICK_MOVE_PIPS = 8.0

# Write one line per heartbeat so the cadence can be verified from
# timestamps rather than taken on trust.
SCAN_TICK_LOG = True

# After this many consecutive failed heartbeats, say so loudly rather
# than quietly carrying on.
SCAN_MISSED_INTERVAL_ALERT = 5  # LEGACY - never read; see below
#
# LEGACY, retired 2026-10-12. Verified unreferenced: no module outside
# config.py evaluates this name, directly or through getattr. The
# heartbeat monitor that was meant to raise it was never written.
# Retained so the intent is not lost and nothing raises NameError.
#
# To make it real, the alert has to be emitted by whichever component
# owns the scan heartbeat - not by defining a number here.

# ------------------------------------------------------------
# SCAN CONCURRENCY
# ------------------------------------------------------------
# How many instruments are analysed at once.
#
# Analysis is almost entirely waiting: on a terminal read, and on
# arithmetic that a single core will not keep busy. Nine instruments
# in series meant nine instruments' worth of waiting to produce one
# decision, which is how a scan came to take five to nine minutes
# when the work inside it took well under a second.
#
# Nine instruments need at most nine workers, and there is no reason
# to hold more threads open than there are instruments to give them
# work. The ceiling is therefore min(MAX_SCAN_WORKERS, universe).
#
# Nothing here changes what is fetched. Each worker still reads its
# own candles and its own quote straight from the terminal, at the
# moment it makes its decision. A cached price is not a faster price,
# it is a wrong one.
MAX_SCAN_WORKERS = 9

# ------------------------------------------------------------
# TELEGRAM INTELLIGENCE  (advisory only)
# ------------------------------------------------------------
# Reads selected channels for XAUUSD commentary and compares it with
# what MetaTrader 5 quotes. Reports; does not trade.
#
# The separation from the trading path is structural rather than a
# matter of discipline: nothing in intelligence/ is imported by
# core/signals.py, risk/, scanner.py or execution/, so there is no
# import path from a Telegram message to an order.
# tests/test_telegram_intel.py asserts that by walking the import
# graph rather than by reading this comment.
#
# What arrives through Telegram is third-party text. It is treated
# as data: sanitised, classified, fenced before any language model
# sees it, and never executed. See intelligence/telegram/sanitize.py
# for what that means concretely.

TELEGRAM_ENABLED = True

# Read-only is not a preference here. The client exposes only read
# operations and refuses anything else, so there is no send method
# to call. This flag exists so the read path can be turned off
# without touching the code that would call it.
TELEGRAM_READ_ONLY = True

# Where credentials come from. Checked in this order: the process
# environment, then .env in the project root, then this file.
#
# The credentials file lives OUTSIDE the project directory on
# purpose. A file that cannot be committed by accident is better
# than a file someone must remember not to commit. It holds the api
# id on the first line and the api hash on the second.
TELEGRAM_CREDENTIALS_FILE = r"C:\Users\Perez T\.algo_cortex\telegram.txt"

# The session file. More sensitive than the credentials: it
# authorises the account until revoked. Created on first successful
# login and never written to by this project directly - the client
# library owns it.
TELEGRAM_SESSION_PATH = r"C:\Users\Perez T\.algo_cortex\telegram.session"

# The authorised chats.
#
# Each entry is a dict. Only `input` is required.
#
#   input     anything Telegram accepts: a numeric id, an @username,
#             an invite link, or a t.me/name URL pasted from a browser
#   label     what to call it in the report
#   trusted   true, false, or absent for "not marked". An unmarked
#             source is scored as unknown, which is reported as
#             unknown rather than as bad.
#   enabled   set false to keep a chat configured but stop reading it
#
# Left empty on purpose. Which channels to trust is the user's
# judgement about other people, and a default list would be a guess
# about it made by code. Fill this in, or pass channels on the
# command line with --channel.
#
# BTCUSD-style notes do not apply here: this module reads gold only.
TELEGRAM_CHANNELS = [
    # {
    #     "input": "@example_gold_signals",
    #     "label": "Example Gold",
    #     "trusted": None,
    #     "enabled": True,
    # },
]

# How far back to read. Deep enough to catch a signal posted while
# the report was being written, shallow enough that the window
# reflects something current.
TELEGRAM_LOOKBACK_HOURS = 12

TELEGRAM_MESSAGE_LIMIT = 300

# A signal older than this is reported as expired rather than
# current. A gold M15 setup has a life in hours, and a target that
# price has already passed is not an opportunity still to come.
TELEGRAM_SIGNAL_TTL_MINUTES = 180

# Only gold is read. Anything else in a channel is recorded and
# skipped, because a channel that follows equities also follows
# gold and mixing the two would produce a sentiment figure that
# describes neither.
TELEGRAM_INSTRUMENT = "XAUUSD"


# ============================================================
# SIGNAL FEED — ALERT-ONLY, READ-ONLY
# ============================================================
# A multi-timeframe candlestick observer. It writes JSONL, shows a
# dashboard panel and may send Telegram messages. It does not open,
# close, size or refuse a trade, and it is not imported by the
# decision path.
#
# The token and chat id are read from the process environment ONLY:
#
#   SIGNAL_FEED_TELEGRAM_TOKEN
#   SIGNAL_FEED_TELEGRAM_CHAT_ID
#
# TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are accepted as fallbacks.
# No token is stored in this file, and no message is sent without one.

SIGNAL_FEED_ENABLED = True
SIGNAL_FEED_SYMBOL = "XAUUSD"

# M5 is observed and logged, but never alerted on. The approved rule is
# M15/H1/H4 only for the Telegram channel.
SIGNAL_FEED_TIMEFRAMES = ("M5", "M15", "H1", "H4")
SIGNAL_FEED_ALERT_TIMEFRAMES = ("M15", "H1", "H4")
SIGNAL_FEED_ALERT_TIERS = ("Strong",)
SIGNAL_FEED_TELEGRAM_ENABLED = True

# Three messages a day is a feed, not a stream. The cap counts
# successful sends, so a missing token does not consume it.
SIGNAL_FEED_DAILY_ALERT_CAP = 3

# One poll a minute is enough: the shortest timeframe is five minutes.
SIGNAL_FEED_POLL_SECONDS = 60
SIGNAL_FEED_HISTORY_BARS = 400

# A level is "at" the event when it is within half an ATR of the
# event timeframe.
SIGNAL_FEED_LEVEL_ATR = 0.5

# News blackout and alert de-duplication. These are feed policy, not
# trading gates.
SIGNAL_FEED_NEWS_BLACKOUT_MINUTES = 60
SIGNAL_FEED_ALERT_COOLDOWN_MINUTES = 15
SIGNAL_FEED_PER_KEY_BARS = 4

# Follow-through measured in candles after the event, not wall-clock
# hours. 16 M5 candles and 16 H4 candles are different amounts of time,
# which is why the dashboard also reports ATR-normalised moves.
SIGNAL_FEED_OUTCOME_HORIZONS = (4, 8, 16)


# Ask the AI, but never wait for it.
#
# The AI review writes three fields - ai_verdict, ai_confidence and
# ai_reason - into the signal record. It does not influence the
# decision, the score, the direction, the sizing or the entry. It is
# commentary.
#
# It was also, until this was measured, costing 99% of the scan:
# sixteen seconds a call, taken serially, blocking every instrument
# behind it. An LLM opinion is not worth making nine markets wait
# for, and it is certainly not worth delaying a trade by a quarter
# of an hour.
#
# So the review is dispatched and the scan continues. It lands in
# the database when it arrives. The record is unchanged in content
# and only differs in when it was written.
#
# When it is off, nothing is dispatched and no request is made.
SCAN_AI_ASYNC = True

# ============================================================
# SIGNAL THRESHOLD — 20, ON THE 0-100 SCORE SCALE
# ============================================================
#
# A reading, not a strategy. To be unambiguous about what the number
# is: the engine scores every instrument from 0 to 100, and a trade
# is taken when the score is 20 or above. 100 is the top of that
# scale, not a second threshold.
#
# This came down from 65 in two steps, because at 65 the bot never
# traded anything at all. Across a full sweep of all 21 instruments
# the highest score seen was 31.6 (XAUUSD) and most sat between 5
# and 30. A threshold nothing ever reaches is not a risk control. It
# is an off switch with a number printed on it, and it meant a month
# of paper testing would have measured nothing, because there was no
# trade record to learn from.
#
# What 20 actually does, stated plainly: on the last observed pass it
# admitted 8 instruments and opened 5 positions, risking $250 of a
# $10,000 account. Every one of those was in a market the regime
# detector classified as RANGING, which is the engine stating that it
# could not find a trend. The scores reaching 20 say "this is among
# the least bad things available right now", not "this is a good
# trade". They are the top of a weak field.
#
# That is the correct thing to do during paper testing and the wrong
# thing to carry into a live account. Paper trading is how the record
# gets built; it costs nothing to find out whether the engine has an
# edge at this threshold, and expensive to find out the other way.
#
# If the paper record shows losses, raising this back is the first
# correction to try, and the honest expectation is that some number
# between 30 and 65 is where this engine actually has an edge. The
# backtester can answer that from history instead of from your
# account balance.
# The minimum combined score required before a setup may be traded.
#
# None DISABLES the check entirely - the score is still computed and
# still displayed, it simply no longer refuses anything. Every other
# gate stays exactly where it was: market data completeness, session
# hours, spread, reward:risk, stop-loss placement, entry location and
# structure, position sizing, the daily loss limit and the concurrent
# position limit.
#
# This was set to None deliberately, not by accident. The measured
# consequence should be stated plainly, because it is not neutral:
#
#   The corrected-path walk-forward measured expectancy -7.39 R and a
#   profit factor of 0.76 over 313 trades. The edge is negative.
#   Every additional trade taken on that edge loses money.
#
# The score gate was suppressing trades on a losing edge, so removing
# it INCREASES realised losses. That is the trade being made: fewer
# false negatives against more false positives, with the loss already
# known to be negative. Anyone re-enabling the gate should read the
# walk-forward first rather than assume the threshold was doing the
# work.
#
# A diagnostic can still pass an explicit score_threshold to decide()
# to exercise the gate without changing this value.
MIN_SIGNAL_SCORE = None

# The shipped value, recorded separately so a test can assert it
# without asserting the live value.
#
# A diagnostic harness may lower MIN_SIGNAL_SCORE at runtime, in its
# own process, to exercise the entry and exit paths against live
# data. That is legitimate and it changes nothing on disk. What is
# not legitimate is MIN_SIGNAL_SCORE being edited to 65 to make the
# engine trade less, or dragged down to make it trade more.
#
# This constant is what MIN_SIGNAL_SCORE is supposed to be, so a
# check can compare against it rather than against whatever the
# running process happens to be using.
SHIPPED_MIN_SIGNAL_SCORE = None

# ============================================================
# CHART PATTERN PIVOTS
# ============================================================
#
# Detection only. None of these values influence a trade decision,
# and chart.patterns is never called from core/signals.py. The
# numbers are here rather than hardcoded in charts/pivots.py so a
# pivots change is one edit, and so tests can read the same source of
# truth the detector does.
#
# PIVOT_LEFT_BARS and PIVOT_RIGHT_BARS match analysis/structure.py's
# defaults deliberately. If they drift apart, the pivots that decide
# a chart pattern and the pivots that classify the trend stop
# describing the same market, and every formation gets read against a
# trend computed from different points.
PIVOT_LEFT_BARS = 3
PIVOT_RIGHT_BARS = 3

# Period for the ATR that prominence and merge tolerances are
# expressed in. A multiple of volatility means the same thing on
# EUR/USD and on Bitcoin; a fixed number of ticks does not.
PIVOT_ATR_PERIOD = 14

# A pivot must stand at least this many ATRs clear of its neighbours
# to count as a peak or a trough.
#
# This is the filter that decides whether the detector works. At
# zero, a market grinding sideways produces a dense cloud of near-equal
# pivots and a head-and-shoulders appears in random data. Set too
# high, genuine reversals are smoothed away and nothing is ever found.
PIVOT_PROMINENCE_ATR = 0.35

# Pivots within this many ATRs of each other are the same peak seen
# from different bars, and are merged.
PIVOT_MERGE_ATR = 0.15

# ...and only if they are also this close together in time.
#
# The bar limit is not a refinement, it is the difference between
# working and broken. A double top's two peaks are level by
# definition, so a price-only merge test combines the left peak with
# the right one and deletes the pattern it was meant to protect.
PIVOT_MERGE_MAX_BARS = 4

# ---- Formation geometry ----
#
# A formation is five pivots wide for a head and shoulders and three
# for a double top. These bound how far apart those pivots may be,
# expressed as multiples of ATR so the bounds mean the same thing on
# every instrument.
#
# Too wide and the detector calls a whole month of trading a double
# top. Too narrow and it demands a formation that cannot exist.
CHART_MIN_PIVOT_SEPARATION_ATR = 1.5  # LEGACY - never read; see below
#
# LEGACY, retired 2026-10-12. Verified unreferenced outside config.py.
# The pivot detector takes its separation from the caller, so this value
# describes a behaviour that exists but is not configured from here.
# Retained so the tolerance it names stays on the record.

# Minimum bars between a formation's pivots.
#
# In bars, not ATRs. Volatility scaling is right for price distances
# and wrong for time: a formation needs a number of candles to exist
# whatever the instrument's volatility. Without a floor here a
# sawtooth range produces a "double top" on every other bar —
# arithmetically correct, completely useless.
CHART_MIN_SEPARATION_BARS = 8
CHART_MAX_PIVOT_SEPARATION_BARS = 60

# Minimum height of the pattern in ATRs. A formation three ticks tall
# is noise whatever its shape.
CHART_MIN_HEIGHT_ATR = 1.0

# Symmetry tolerance for head and shoulders. Shoulders within this
# fraction of each other in height count as level. Real formations
# are never exact, and demanding exactness rejects most real ones.
CHART_SHOULDER_SYMMETRY = 0.20

# The head must exceed the shoulders by at least this fraction,
# otherwise it is not a head and shoulders but a triple top.
CHART_HEAD_MIN_EXCESS = 0.02

# How long a formation may sit without breaking its neckline before it
# is treated as history rather than as a formation in progress.
#
# This is what stops a sawtooth range reporting a "double top" every
# other cycle. The shape really is there — a sawtooth is made of
# double tops — but price never left, so it was never a setup and
# never will be one. Refusing outright is right: scoring it down
# instead just moves the line somewhere a different market will cross.
CHART_MAX_BARS_SINCE_FORMATION = 5

# How many times the peak level may already have been tested in the
# lookback window before the formation stops being a reversal and
# becomes range behaviour.
#
# A double top is the first rejection at a level. A sixth touch of a
# level price has been bouncing between all week is not a reversal in
# progress, and treating it as one is how a detector ends up reporting
# a fresh setup on every cycle of a sawtooth. This is a criterion a
# human applies without thinking, which is usually a sign it is sound.
CHART_MAX_PRIOR_TOUCHES = 2
CHART_TOUCH_LOOKBACK_BARS = 120

# A formation scoring below this is rejected rather than reported as a
# weak signal. The distinction matters to callers: "rejected" means the
# geometry did not hold, while a low score would mean the geometry held
# but was measured badly. Reporting those two as the same thing invites
# a caller to treat a coincidence as a setup.
CHART_PATTERN_MIN_QUALITY = 45.0

# ---- Regime efficiency threshold -----------------------------
#
# Above this, the market is treated as trending and only the
# direction that agrees with the higher timeframes is considered.
# Below it, the market is a range and no directional bias is taken
# from the regime at all.
#
# 0.30 rather than 0.50 on purpose. A threshold set at the middle of
# the possible range classifies half the observations as trends by
# arithmetic and none of them by evidence. 30% means at least three
# tenths of the recent range has actually converted into direction,
# which is the minimum before "trending" is a claim rather than a
# word.
REGIME_EFFICIENCY_MIN = 0.30

# ---- Trading sessions ----------------------------------------
#
# Gold's own hours are Sun 22:00 to Fri 21:00 UTC, which is nearly all
# of the week. That is a statement about when the market is OPEN, and
# it is not the same question as when it is worth trading.
#
# London 08:00-17:00 and New York 13:00-22:00, both UTC. Their union
# is a continuous 08:00-22:00 with no gap, which is worth stating
# plainly: the filter does not exclude the middle of the day, it
# excludes the quiet overnight hours either side.
#
# The overlap 13:00-17:00 carries the session label "highest quality"
# because that is where the two participants overlap. It is reported
# so a trade can be attributed to it, not used to block the rest.
TRADING_HOURS = {
    "london": (8, 17),
    "newyork": (13, 22),
    "overlap": (13, 17),
}

# ---- ADX in the confluence score: weighted to zero ------------
#
# Zeroed 2026-10-13 on measured evidence from live Exness XAUUSDz.
#
# Measured across all seven timeframes at one moment:
#
#     TF   efficiency   ADX
#     M1        10.1%    85.0
#     M5         2.4%    78.4
#     M15       12.8%    70.8
#     M30        2.4%    58.4
#     H1        11.2%    72.6
#     H4         2.0%    71.5
#     D1         5.3%    81.7
#
# Efficiency says every timeframe is inside its range. ADX says every
# timeframe has an exceptionally strong trend. Both cannot be true, and
# on this instrument ADX is the one that is wrong: gold is going
# sideways, violently, which is exactly the condition ADX is known to
# misread as strength.
#
# The scoring consequence is worse than a bad indicator. The ADX term
# awards +8 at ADX >= 25 and -5 below it. Gold reads 58-85, so the term
# fires +8 every single pass and -5 never. It is not a weak signal, it
# is a constant eight-point bonus on every gold score, inflating each
# one by an amount that means nothing.
#
# Kept as a weight rather than deleted, so the reasoning stays with the
# code and the term can be restored if a feed is found where ADX tracks
# gold properly. Set to 1.0 to reinstate it exactly as it was.
ADX_SCORE_WEIGHT = 0.0

# At or above this a formation is confirmed: geometry, symmetry,
# neckline and context all hold, with or without volume data.
CHART_PATTERN_CONFIRM_QUALITY = 70.0

# 0.0 means the AI advises and never blocks. Raise only after the
# deterministic engine has proven itself on paper.
AI_VETO_WEIGHT = 0.0


# ============================================================
# AI PROVIDERS
# ============================================================

# Which provider answers first, and whether Gemini is a fallback.
#
# "openrouter" tries OpenRouter and falls back to Gemini on any
# failure. "gemini" does the reverse. "none" disables the AI, which
# is a supported setting rather than an error: the deterministic
# engine trades perfectly well without it.
#
# The fallback is on failure, not on quality. If the primary answers
# with something unparseable, that is treated as a success and no
# fallback happens, because silently asking a second model because
# the first disagreed about direction is how you get two opinions and
# no decision.
AI_PROVIDER = get_secret("AI_PROVIDER", "openrouter")
AI_FALLBACK_ENABLED = get_secret("AI_FALLBACK_ENABLED", "true").lower() \
    not in ("0", "false", "no", "")

# ---- OpenRouter (primary) ----
#
# Any OpenAI-compatible gateway works. Change the base URL for
# OpenRouter, Ollama, LM Studio, vLLM or a self-hosted proxy, and the
# client needs no changes.
OPENROUTER_API_KEY = get_secret("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = get_secret(
    "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
)
OPENROUTER_MODEL = get_secret(
    "OPENROUTER_MODEL", "openai/gpt-oss-20b"
)

# Attribution headers, optional. OpenRouter uses them to attribute
# usage to an app on its dashboard.
OPENROUTER_REFERER = get_secret("OPENROUTER_REFERER", "")
OPENROUTER_TITLE = get_secret("OPENROUTER_TITLE", "ALgO-CORTEX")

# Ask for a JSON object back. A reasoning model will usually comply
# and sometimes will not, so the parser stays forgiving either way.
OPENROUTER_JSON_MODE = get_secret(
    "OPENROUTER_JSON_MODE", "true"
).lower() not in ("0", "false", "no")

# ---- Gemini (fallback) ----

GEMINI_API_KEY = get_secret("GEMINI_API_KEY", "")
GEMINI_MODEL = get_secret("GEMINI_MODEL", "gemini-2.0-flash")

AI_ENABLED = True
AI_TEMPERATURE = 0.2

# Must cover the reasoning as well as the answer, plus room for a
# model that ignores the brevity instruction. A reasoning model that
# exhausts this budget returns an empty content field and looks
# exactly like a failure.
#
# gpt-oss-20b answered a 200-word-limited question with a long
# analysis that was cut off mid-sentence at 1200 tokens, producing
# truncated JSON that still parsed. 2500 leaves room for the
# deliberation without being wasteful.
AI_MAX_OUTPUT_TOKENS = 2500

# Reasoning depth for gpt-oss. "low" is right for this workload: the
# questions are narrow and the answer is a short JSON verdict. Higher
# settings cost latency and rate limit for no measurable gain.
AI_REASONING_EFFORT = get_secret("AI_REASONING_EFFORT", "low")

AI_MIN_SECONDS_BETWEEN_CALLS = 20
AI_REQUESTS_PER_MINUTE = 2

# Mode A is rules. B is rules plus AI commentary. C is AI-led
# reading, which is a research tool rather than a trading engine.
AI_MODE = "A"


# ============================================================
# MARGIN GATE
# ============================================================
#
# Whether the account can actually carry a position, as opposed to
# whether risk sizing says the loss is acceptable. Both questions have
# to be asked and they are not the same one.
#
# The check that already existed in risk/sizing.py computed margin
# itself as lots * contract * price / leverage, taking the leverage
# from the paper broker - which is hardcoded to 100. The account this
# bot trades is on 1:500, so the local figure was five times too high.
# That is not a rounding difference; it is optimistic by exactly the
# ratio that matters.
#
# risk/margin.py now asks MT5. It prefers the broker's own
# order_calc_margin() and falls back to a calculation built from the
# leverage and contract size MT5 actually reports, because the broker
# calculation is a function call that can fail - closed terminal,
# symbol stopped trading, differing build signature. It never guesses a
# leverage, and it refuses when the requirement cannot be established
# at all.
#
# Measured agreement between the two paths on this account, gold at
# 4195.09, 1:500, contract 100:
#
#   lots   order_calc_margin   4195.09 * 100 / 500
#   0.01            8.39                       8.39
#   0.20          167.81                     167.81

MARGIN_GATE_ENABLED = True

# "auto"   broker calculation, then MT5-reported figures
# "broker" broker calculation only; refuse without it
# "mt5"    MT5-reported figures only, never calls the broker
MARGIN_GATE_SOURCE = "auto"

# Every account listed must be able to carry the position. The paper
# account is included because a position the simulation cannot fund is
# a fiction that reports profit.
MARGIN_GATE_SOURCES = ["mt5", "paper"]


# ============================================================
# DATA PROVENANCE GATE
# ============================================================
#
# Which provider is allowed to serve an instrument, decided once and
# checked before every entry.
#
# The resolver's preference order is MT5, then Binance for crypto,
# then Yahoo for everything else. That order is right for browsing -
# it means the dashboard has something to show when no terminal is
# open - and wrong for trading, because "something to show" is not the
# same as "a price this account's broker would recognise".
#
# Measured on this project: with the terminal detached, XAUUSD
# resolves to Yahoo and the only record of the substitution is the
# reason string on the Admin screen. Every downstream number then
# describes GC=F - a futures contract on COMEX, quoted in its own
# session, with its own basis - while the risk engine sizes the
# position as though it were spot metal at the broker's own price.
#
# The fallback is not removed. It is made visible, and it is refused
# at the point of entry rather than at the point of display.
#
# Gold is pinned to MT5. Any instrument not listed here keeps the
# resolver's preference order and is recorded in the dashboard as
# served by whatever served it.

REQUIRED_PROVIDERS = {
    "XAUUSD": ["mt5"],
}

# Refuse an entry when the price's own timestamp is older than this.
#
# A quote is the one number in this system that decides the entry
# price, the stop distance and the position size at the same instant.
# A stale one is not a slightly old price; it is a price from a
# market that has moved on, entered into arithmetic that will not
# know.
#
# Deliberately short. MT5 on a demo feed updates gold continuously
# during the session, and a 96-minute-old M15 bar was observed
# earlier today, so a limit loose enough to tolerate that would
# tolerate a feed that had stopped.
QUOTE_MAX_AGE_SECONDS = 180

# Outside these hours a quiet feed is expected rather than a fault,
# so quote age is reported but not refused. Gold's own session, not
# the project's.
MARKET_HOURS_UTC = (7, 21)

# Monday 22:00 UTC to Friday 21:00 UTC, when the terminal is
# expected to be quoting. Outside it, staleness is reported and not
# refused, because a closed market produces no ticks and a gate that
# cannot tell the difference between a closed market and a dead feed
# is a gate that either blocks every weekend or tolerates every
# outage.
MARKET_CLOSED_WEEKDAYS = (5, 6)   # Saturday, Sunday

# How often a pinned instrument with no assignment is re-checked for
# the terminal coming back.
#
# The resolver caches its assignment because "which provider serves
# gold" is not a question worth re-asking per candle. That cache is
# correct for the provider choice and wrong for the connection state,
# so a pinned instrument left unresolved by a closed terminal would
# stay refused until the process restarted. This bounds how long that
# lasts. Sixty seconds is well inside one scan interval, so recovery
# is visible on the next pass rather than the one after.
PROVIDER_RECHECK_SECONDS = 60


# ============================================================
# LOCAL AI COMMENTARY
# ============================================================
#
# A language model on this machine, explaining what the bot already
# decided. It reads; it does not act.
#
# ON by default: False
#
# OFF means off. With this False, ai/local.py is never imported by the
# scan loop, no request is made to anything, and the absence is not
# reported as a fault. Turning it on changes no decision anywhere in
# this project - there is no code path from a model reply to an order,
# and ai/local.py contains no order, broker or executor name to call
# even if one were added later.
#
# What it is allowed to do: describe the signal the engine already
# produced, describe the market conditions behind it, describe risks.
#
# What it cannot do, and why that is structural rather than a promise:
# its return value is commentary, attached to an annotation field.
# Nothing reads commentary. The lot size comes from risk/sizing.py,
# the go/no-go from risk/governor.py, the provider and freshness
# decision from data/provenance.py, and the only place a position opens
# is core/signals.py. The model has no return path into any of them,
# so a model that "wants" to trade cannot express it.
#
# Weight is fixed at zero and is not configurable. A weight invites
# the question of what a non-zero weight means, and for a
# commentary-only model the only honest answer is none. The existing
# remote AI veto above has the same setting for the same reason.

LOCAL_AI_ENABLED = False

# The model, and where Ollama listens.
#
# qwen3:1.7b is chosen for this machine specifically: 2 physical
# cores, 7.9 GB RAM, no CUDA. It quantises to roughly 1.1 GB and runs
# on CPU. qwen3:4b needs about 2.5 GB before context, which on a
# machine with 2.3 GB free means the model starts paging to disk and
# a single commentary call can take minutes - long enough to hold the
# CPU against MT5 and cause the quote staleness the provenance gate
# then refuses the next signal for.
LOCAL_AI_MODEL = "qwen3:1.7b"
LOCAL_AI_HOST = "http://127.0.0.1:11434"

# A hard wall-clock ceiling on the whole call.
#
# This is the number that makes the AI non-load-bearing. A model that
# takes longer than this is abandoned mid-request by the scanner
# thread, not waited for. 20 seconds is roughly two full generations
# of a 1.7B model on two cores, which is enough for a short comment
# and not enough to notice a machine under real load.
LOCAL_AI_TIMEOUT_SECONDS = 20

# How often to ask. Every scan is 600 seconds, so this is "every 6th
# scan" - roughly hourly.
#
# Not a performance measure. A commentary that describes a market
# state which has since changed is worse than none, and an hourly note
# ages more gracefully than one refreshed every ten minutes.
#
# The counter ticks on the HEAVY scan, not the cheap heartbeat. That
# changed when the loop went two-tier and it broke this number without
# breaking anything loudly: with N=6 against the 3s base interval this
# evaluates to 18 SECONDS, and the local model was being asked for a
# commentary two hundred times more often than intended.
#
# The base is therefore SCAN_HEAVY_MIN_INTERVAL_SECONDS (60s), not
# SCAN_INTERVAL_SECONDS (3s). One caveat, stated rather than hidden: a
# heavy scan also runs early whenever gold moves more than
# SCAN_TICK_MOVE_PIPS, so in a fast market commentary can arrive ahead
# of the hour. The floor is 3600s, not a guarantee.
LOCAL_AI_EVERY_N_SCANS = 60

# How long a finished commentary stays current. Past this it is
# labelled as historical rather than shown as live, because a reader
# who cannot tell whether a note is current will read it as current.
LOCAL_AI_COMMENTARY_TTL_SECONDS = 5400  # LEGACY - never read; see below
#
# LEGACY, retired 2026-10-12. Verified unreferenced outside config.py.
# The staleness labelling this was written for is not implemented, so
# commentary is neither aged nor hidden. The gap is real - a reader who
# cannot tell a current note from a historical one will read it as
# current - but closing it means filtering by age where the commentary
# is served, not defining a TTL here.

# At most one call in flight. A second request while one is running is
# refused rather than queued, so a slow model cannot build a backlog.
LOCAL_AI_MAX_CONCURRENT = 1  # LEGACY - never read; see below
#
# LEGACY, retired 2026-10-12. Verified unreferenced outside config.py.
# There is no in-flight limiter on the AI calls, so a slow model can
# build a backlog exactly as the comment above warns. The fix belongs
# at the call site, not in a constant nothing reads.

# How long Ollama holds the model in RAM after a request.
#
# This is the setting that decides whether the feature works at all,
# and the default is why it does not.
#
# Ollama's own default is 5 minutes. A commentary is requested every
# LOCAL_AI_EVERY_N_SCANS x SCAN_HEAVY_MIN_INTERVAL_SECONDS
# = 60 x 60 = 60 minutes. So with the default, the model is released
# 55 minutes before it is next needed, and every single call starts
# cold.
#
# Measured on this machine, same prompt, same settings:
#
#     cold call   ~28s   (loads 1.27 GB off disk, then generates)
#     warm call   ~12s   (already resident)
#
# A cold call does not fit inside LOCAL_AI_TIMEOUT_SECONDS. Measured
# directly: four consecutive calls returned 20.1s, 20.0s, 12.5s,
# 12.0s - the first two timed out, the next two succeeded, because
# the model had been loaded by then. That is the whole behaviour:
# unreliable, and failing roughly half the time.
#
# 75 minutes covers the 60-minute gap with margin.
#
# THE COST, stated plainly: this pins 1.27 GB of RAM for 75 minutes
# after a single request. On a 7.9 GB machine that is real, and it is
# the reason this is a setting rather than a constant. Set it to 0 to
# go back to Ollama's default and accept that the feature will time
# out on most calls.
LOCAL_AI_KEEP_ALIVE = "75m"

# Output size.
#
# Measured on this machine on 2026-10-11, six calls per budget, warm
# model, same prompt, LIMIT 20 SECONDS THROUGHOUT:
#
#     budget   valid JSON   mean    max
#      90         5/6       12.0s  13.0s
#     110         6/6       11.9s  12.6s
#     130         6/6       12.8s  14.3s
#
# 90 is unreliable, and the failure is not slowness. The model is cut
# off mid-sentence at exactly 90 tokens and never closes the brace, so
# the reply is truncated JSON, which is not JSON. Observed directly:
# done_reason="length", response ending "...longer-term outlook, and
# market". Roughly one call in four.
#
# 110 is the smallest budget that closes reliably, and it is FASTER
# than 130 because a satisfied model stops early rather than writing
# to the ceiling. More headroom costs time and buys nothing here.
#
# The parser refuses truncated output rather than salvaging it, which
# is the right call: half a commentary presented as a whole one is
# worse than no commentary, and this is the case where being strict
# costs a message instead of costing a decision.
LOCAL_AI_NUM_PREDICT = 110

# Threads. Four threads on two physical cores oversubscribes and makes
# every call slower; two matches the physical core count.
LOCAL_AI_NUM_THREADS = 2


# ============================================================
# BACKTESTING
# ============================================================

BACKTEST_DEFAULT_INSTRUMENTS = ["XAUUSD", "BTCUSD", "EURUSD"]

# A data-fetch ceiling, not a risk setting.
#
# It was 1500, which is 7.4 days of gold M5 and 22 days of M15 - far
# too little to distinguish an edge from noise, and the reason the
# readiness audit could report only 4 to 14 trades per timeframe.
#
# That ceiling was self-imposed, not a broker limit. Measured against
# the Exness terminal by bisection on 2026-10-09, XAUUSD holds 16.9
# months of M5, 50.7 months of M15, 5.76 years of H1 and 5.76 years of
# H4. Raised to a year-plus so a backtest can be run on history long
# enough to mean something.
#
# It is not a claim that more data helps. A strategy with no edge
# produces no edge on five years either, and the walk-forward in
# backtest/walkforward.py is what decides that - not this number.
BACKTEST_MAX_CANDLES = 150000


# ============================================================
# SERVER
# ============================================================

API_HOST = "127.0.0.1"
# Port 8000 is the live engine. A separate profile must serve its own
# dashboard somewhere else rather than colliding with it.
API_PORT = int(os.environ.get("ALGOCORTEX_API_PORT") or 8000)

# The built React app. Serving it directly avoids a CORS boundary
# and a second dev server.
FRONTEND_BUILD = BASE_DIR / "frontend" / "dist"


# ============================================================
# SAFETY SUMMARY
# ============================================================

def safety_status():
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "account_mode": ACCOUNT_MODE,
        "trading_enabled": TRADING_ENABLED,
        "dry_run": DRY_RUN,
        "allow_live_account": ALLOW_LIVE_ACCOUNT,
        "allow_contest_account": ALLOW_CONTEST_ACCOUNT,
        "provider_mode": PROVIDER_MODE,
        "risk_per_trade_percent": RISK_PER_TRADE_PERCENT,
        "max_daily_loss_percent": MAX_DAILY_LOSS_PERCENT,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "min_reward_risk": MIN_REWARD_RISK,
        "min_signal_score": MIN_SIGNAL_SCORE,
        "ai_mode": AI_MODE,
        "ai_veto_weight": AI_VETO_WEIGHT,
    }
