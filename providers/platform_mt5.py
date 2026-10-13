"""
MetaTrader 5 — the trading platform interface
=============================================

MT5 is the platform. The broker is whoever the terminal is logged
in to. Keeping those two apart matters, because the code reads very
differently depending on which one you think you are writing.

When the terminal was treated as a broker integration, every fact it
supplied was described by the broker that happened to be logged in:
"Exness reports three digits for gold", "this account has no
measurable spread", "the trial server publishes bid == ask". Those
statements are all true and all of them are about one account on one
server, and they change the moment the terminal is pointed somewhere
else. Describing them as properties of the market is how a broker's
account type quietly becomes a permanent belief about gold.

As the platform layer, they are what they are: facts the terminal
reports right now, from the account it is connected to, with a
timestamp and a source.

    ALgO-CORTEX
        |
        v
    MetaTrader 5  (platform: quotes, candles, symbols, specs)
        |
        v
    Broker account (whoever the terminal is logged in to)

This module is the only place that talks to the MetaTrader5 package.
Everything above it asks for a price, a candle or a symbol
specification and gets one, without knowing or caring which broker
is on the other end.

The specification boundary
--------------------------

Every number that decides a position size comes from here, from the
connected terminal, at the moment it is needed:

    bid, ask, spread        the live quote
    digits, point,          the price grid, so that a stop lands on a
    trade_tick_size         price the market actually trades at
    trade_tick_value,       what one tick is worth, which is what
    trade_contract_size     turns a stop distance into money
    volume_min/max/step     what the platform will accept
    trade_stops_level       the nearest stop it will honour

None of these is assumed, configured, or hard-coded. config.INSTRUMENTS
holds a pip convention and a fallback for when no terminal is
attached; the broker specification overrides it whenever a terminal
is present, because the platform is authoritative about its own grid
and a config file cannot know what a given account supports.

Credential safety
-----------------

Nothing here reads a password, and nothing here writes one. The
account is identified by what the terminal already holds: a login
number, a server name, a currency, a trade mode. The password is
never requested, never logged, never persisted, and never needed -
the terminal owns authentication and ALgO borrows the session it
finds. Account labelling goes through redact_login, so a login
number can be shown without becoming a credential in a screenshot.

What this module does not do
----------------------------

It does not place orders. There is no order path here at all, by
construction rather than by a flag: order submission lives in
execution/, behind the demo gate, and this module has no reference
to it. Market data and order routing are separated because they have
opposite risk profiles - reading a price cannot cost money, sending
an order can.
"""

import config

from providers.base import (
    DataProvider, MT5_TIMEFRAMES, make_candle, attach_geometry,
)


# ============================================================
# TERMINAL CONNECTION
# ============================================================

# Suffix conventions seen across brokers and account types.
#
# These are not assumptions about any broker. They are candidates to
# be tested against the symbol list the terminal actually reports, in
# order of likelihood, so that a broker naming an instrument unusually
# is discovered rather than assumed. Exact matches win, so a terminal
# offering both EURUSD and EURUSDm resolves to the plain one.
SUFFIX_VARIANTS = [
    "", "m", "raw", "r", "z", "c", "#", "_SB", ".a", ".i", ".s",
]

# Never resolve to these. They are index and volatility derivatives
# that are not in the configured instrument set, and several of them
# collide with the keywords used for matching.
EXCLUDE_PATTERNS = [
    "index", "idx", "vix", "volatility",
    "us30", "de50", "uk100", "jp225", "spx",
]


def _normalise(name):
    return str(name).strip().lower().replace(" ", "")


def _excluded(name):
    lowered = _normalise(name)

    return any(bad in lowered for bad in EXCLUDE_PATTERNS)


def _candidates(canonical):
    return [f"{canonical}{suffix}" for suffix in SUFFIX_VARIANTS]


def redact_login(login):
    """
    A login number that can be shown without being a credential.

    The login is an identifier, not a secret, and the account has to
    be identifiable when someone is looking at a screenshot of the
    Trade screen asking which account is connected. Showing the last
    four digits answers that question; showing the whole number
    republishes it into whatever the screenshot ends up in.

    A login short enough to be guessable from its own tail is left
    alone, because masking four of six digits hides the answer rather
    than protecting anything.
    """
    try:
        text = str(login)
    except Exception:
        return "?"

    if len(text) <= 4:
        return text

    return f"****{text[-4:]}"


class MT5Platform:
    """
    The MetaTrader 5 platform layer.

    Thin, stateless where it can be, and the only thing in the
    project that imports the MetaTrader5 package.

    Read-only by construction: there is no order method here, and
    adding one would put a trading capability in the module every
    price read goes through.
    """

    name = "mt5"

    def __init__(self):
        self._binding = None
        self._symbols = None
        self.last_error = None

    # -------------------------------------------------------
    # BINDING
    # -------------------------------------------------------

    def binding(self):
        """
        The MetaTrader5 module, imported lazily.

        Lazy because importing it has side effects, and most of the
        project runs against other data sources where a terminal is
        irrelevant.
        """
        if self._binding is None:
            try:
                import MetaTrader5 as mt5

                self._binding = mt5

            except ImportError:
                self.last_error = (
                    "The MetaTrader5 Python package is not installed. "
                    "It is the platform interface and is required for "
                    "MT5 data and for order routing. "
                    "pip install MetaTrader5"
                )

                return None

        return self._binding

    def connect(self):
        """
        Attach to the running terminal.

        Returns (ok, reason). The reason is a string rather than an
        exception because "no terminal is open" is an ordinary
        condition to report, not a fault to propagate.

        The terminal path is read from config because two installs on
        one machine would otherwise be guessed at, and a guess that
        lands on the wrong install attaches to a different account
        than the one the user is looking at.
        """
        mt5 = self.binding()

        if mt5 is None:
            return False, self.last_error

        try:
            started = mt5.initialize(
                path=config.MT5_TERMINAL_PATH,
                timeout=config.MT5_TIMEOUT_MS,
            )

        except Exception as error:
            self.last_error = str(error)
            return False, self.last_error

        if not started:
            code, message = self.error()

            if code == -6:
                self.last_error = (
                    "MetaTrader 5 is running but no account is "
                    "logged in. Open the terminal, log in, then "
                    "restart."
                )
            else:
                self.last_error = (
                    f"The terminal did not attach: error {code}, "
                    f"{message}."
                )

            return False, self.last_error

        if mt5.account_info() is None:
            self.last_error = (
                "MetaTrader 5 is running but no account is logged in."
            )

            return False, self.last_error

        self.last_error = None

        # The symbol list belongs to the session that just attached,
        # so a reattach invalidates it.
        self._symbols = None

        return True, "Attached to MetaTrader 5."

    def is_available(self):
        """
        Is a terminal attached and an account logged in?

        Named to match the DataProvider interface, because the risk
        engine calls this on whatever get_client() returned. Without
        it, the AttributeError is swallowed and the whole live
        override silently falls back to config - which is exactly the
        failure this layer was rebuilt to eliminate.
        """
        return self.connect()[0]

    def error(self):
        mt5 = self.binding()

        if mt5 is None:
            return 0, "The MetaTrader5 package is unavailable."

        try:
            code, message = mt5.last_error()

        except Exception as error:
            return 0, str(error)

        return int(code or 0), str(message or "")

    # -------------------------------------------------------
    # TERMINAL AND ACCOUNT IDENTITY
    # -------------------------------------------------------

    def terminal(self):
        """
        What the platform reports about itself.

        The terminal path and build are the platform's identity. The
        account's server is the broker's identity. Keeping them in
        separate keys makes it obvious which is which on a dashboard.
        """
        mt5 = self.binding()

        if mt5 is None:
            return {}

        try:
            info = mt5.terminal_info()

        except Exception:
            info = None

        if info is None:
            return {}

        return {
            "platform": "MetaTrader 5",
            "terminal_name": getattr(info, "name", None),
            "terminal_path": getattr(info, "path", None),
            "terminal_build": getattr(info, "build", None),
            "terminal_company": getattr(info, "company", None),
            "terminal_data_path": getattr(info, "data_path", None),
            "connected": bool(
                getattr(info, "connected", False)
            ),
        }

    def account(self):
        """
        Who the platform is logged in to, without any credential.

        The broker account is identified by its login, server,
        currency and trade mode. No password is read, requested, or
        stored anywhere in this project: the terminal owns
        authentication, and this reads the session the terminal has
        already established.

        trade_mode is the field that matters for safety. The
        platform reports whether the account is DEMO, CONTEST or
        REAL, and that answer is what the execution layer checks
        before it will route an order.
        """
        mt5 = self.binding()

        if mt5 is None:
            return None

        try:
            info = mt5.account_info()

        except Exception as error:
            self.last_error = str(error)
            return None

        if info is None:
            return None

        # Zero means DEMO, and `0 or -1` is -1. A falsy-zero test on
        # the one field that decides whether an order may be sent
        # turns every demo account into UNKNOWN, which reads as
        # "do not know" and so blocks - safe, but wrong, and it
        # would have made the demo gate refuse a valid account.
        raw_mode = getattr(info, "trade_mode", None)

        mode_code = -1 if raw_mode is None else int(raw_mode)

        mode = {
            0: "DEMO", 1: "CONTEST", 2: "REAL",
        }.get(mode_code, "UNKNOWN")

        return {
            # broker identity
            "broker_server": getattr(info, "server", None),
            "login": getattr(info, "login", None),
            "login_masked": redact_login(getattr(info, "login", None)),
            "account_name": getattr(info, "name", None),
            "currency": getattr(info, "currency", None),
            "leverage": getattr(info, "leverage", None),

            # account mode, reported by the platform
            "trade_mode": mode,
            "trade_mode_code": mode_code,
            "is_demo": mode_code == 0,
            "is_real": mode_code == 2,
            "trade_allowed": bool(getattr(info, "trade_allowed", 0)),
            "trade_expert": bool(getattr(info, "trade_expert", 0)),

            # balances, informational
            "balance": getattr(info, "balance", None),
            "equity": getattr(info, "equity", None),
            "margin": getattr(info, "margin", None),
            "margin_free": getattr(info, "margin_free", None),
            "profit": getattr(info, "profit", None),

            # no password is read or held at any point
            "credentials_stored": False,
        }

    # -------------------------------------------------------
    # SYMBOLS
    # -------------------------------------------------------

    def symbols(self):
        """
        Every symbol this terminal offers, keyed by lower-case name.

        Downloaded from the platform once per session. This is the
        discovery mechanism that keeps the project broker-agnostic:
        nothing is assumed, everything is matched against what the
        terminal reports.
        """
        if self._symbols is not None:
            return self._symbols

        mt5 = self.binding()

        if mt5 is None:
            return {}

        try:
            found = mt5.symbols_get() or []

            self._symbols = {
                _normalise(s.name): s.name
                for s in found
                if not _excluded(s.name)
            }

        except Exception as error:
            self.last_error = str(error)
            self._symbols = {}

        return self._symbols

    def resolve(self, canonical):
        """
        What the platform calls this instrument.

        Tried in order of confidence: an exact match on the canonical
        name, then the known suffix conventions, then a keyword
        substring match against the live list. The result comes from
        the terminal either way, so XAUUSD becomes whatever the
        terminal actually calls gold.
        """
        available = self.symbols()

        if not available:
            return None

        for candidate in _candidates(canonical):
            match = available.get(_normalise(candidate))

            if match:
                return match

        spec = config.INSTRUMENTS.get(canonical, {})

        for keyword in spec.get("keywords", []):
            needle = _normalise(keyword)

            if len(needle) < 4:
                continue

            matches = [
                name for key, name in available.items()
                if needle in key
            ]

            if matches:
                # Shortest first: the plain instrument before a
                # suffixed or variant one.
                return sorted(matches, key=len)[0]

        return None

    def broker_symbol(self, canonical):
        """
        Alias for resolve, matching the DataProvider name.

        Both names exist because both are load-bearing. resolve is
        the platform layer's vocabulary; broker_symbol is the data
        provider's. Code that holds a platform and asks it for a
        broker symbol should not have to know which layer it has, and
        code that holds a provider should not have to know that the
        provider is a wrapper.

        The asymmetry was live for a moment: the risk engine calls
        broker_symbol on whatever get_client() returns, MT5Platform
        only had resolve, the AttributeError was swallowed, and every
        instrument quietly fell back to config values that happened
        to be right. The same class of silent failure as before,
        wearing a different hat.
        """
        return self.resolve(canonical)

    def select(self, symbol):
        """
        Subscribe to a symbol's stream.

        Without this a symbol the user has never opened does not
        stream candles, and the fetch silently returns nothing.
        """
        mt5 = self.binding()

        if mt5 is None:
            return False

        try:
            return bool(mt5.symbol_select(symbol, True))

        except Exception as error:
            self.last_error = str(error)
            return False

    def available_instruments(self):
        """Configured instruments this terminal actually lists."""
        found = []

        for canonical in config.enabled_instruments():
            if self.resolve(canonical):
                found.append(canonical)

        return found

    # -------------------------------------------------------
    # LIVE QUOTE
    # -------------------------------------------------------

    def quote(self, symbol):
        """
        The live two-sided price, exactly as the platform reports it.

        Returns bid, ask, mid, spread in points, the millisecond tick
        time, and the platform's own spread field when it has one.

        The two spread figures are kept separately and cross-checked
        rather than one being preferred. A live book always has two
        sides, so a reported spread of zero alongside a non-zero book
        width means one of the two is not reporting the market, and
        which one cannot be determined from here. The disagreement is
        passed on as a fault instead of being resolved by picking a
        value, because a spread that is guessed is a guess about the
        cost of every trade on that instrument.
        """
        mt5 = self.binding()

        if mt5 is None:
            return None

        try:
            tick = mt5.symbol_info_tick(symbol)

        except Exception as error:
            self.last_error = str(error)
            return None

        if tick is None:
            return None

        info = self.symbol_info(symbol)

        point = float(getattr(info, "point", 0) or 0) if info else 0.0

        bid = float(getattr(tick, "bid", 0) or 0)
        ask = float(getattr(tick, "ask", 0) or 0)

        # The tick object carries no spread attribute on most feeds,
        # so reading it from there yields zero silently and forever.
        # symbol_info().spread is the platform's documented field.
        quoted = getattr(info, "spread", None) if info else None
        quoted = int(quoted) if quoted is not None else None

        book_points = (
            int(round((ask - bid) / point)) if point > 0 else None
        )

        source = "symbol_info.spread" if quoted is not None else (
            "unavailable"
        )

        width = ask - bid

        fault = None

        if quoted is None:
            fault = (
                "The platform reported no spread field for this "
                "symbol, so the cost of a round trip cannot be read."
            )

        elif quoted == 0 and width > 0:
            fault = (
                f"Spread reported as {quoted} points while the book is "
                f"{width:.6f} wide. One of them is not reporting the "
                f"market and the spread cannot be relied on."
            )

        elif quoted == 0 and width == 0:
            fault = (
                "Zero spread with an identical bid and ask. A live book "
                "always has two sides, so this is not the market "
                "reporting itself; treat the spread as unknown rather "
                "than as free."
            )

        return {
            "symbol": symbol,
            "platform": "MetaTrader 5",

            # live prices
            "bid": bid,
            "ask": ask,
            "mid": (bid + ask) / 2.0,

            # spread, from the platform, cross-checked against the book
            "spread_points": quoted,
            "spread_source": source,
            "spread_from_book_points": book_points,
            "spread_fault": fault,
            "spread_trustworthy": fault is None,

            # price grid
            "point": point,
            "digits": int(getattr(info, "digits", 0) or 0) if info else 0,

            # tick identity, for freshness rather than for the grid
            "time": int(getattr(tick, "time", 0) or 0),
            "time_msc": int(getattr(tick, "time_msc", 0) or 0),
            "volume": int(getattr(tick, "volume", 0) or 0),
            "flags": int(getattr(tick, "flags", 0) or 0),
            "delayed": False,
        }

    # -------------------------------------------------------
    # SYMBOL SPECIFICATION
    # -------------------------------------------------------

    def symbol_info(self, symbol):
        """The platform's own specification for one symbol."""
        mt5 = self.binding()

        if mt5 is None:
            return None

        try:
            return mt5.symbol_info(symbol)

        except Exception:
            return None

    def specification(self, symbol):
        """
        Every broker-reported number a position size depends on.

        Read from the platform on demand rather than cached, because
        these change: an account upgrade moves the leverage, and a
        symbol moving to a new contract specification moves the tick
        value. A cached copy would size a trade against terms the
        platform no longer holds.

        Returns None only when the platform says nothing at all about
        the symbol, which is a genuine unknown rather than a value to
        substitute.
        """
        info = self.symbol_info(symbol)

        if info is None:
            return None

        def number(field, default=0.0):
            value = getattr(info, field, None)

            try:
                return float(value) if value else default

            except (TypeError, ValueError):
                return default

        point = number("point")

        pip_in_ticks = 0

        if point > 0:
            canonical = self._canonical_for(symbol)
            spec = config.INSTRUMENTS.get(canonical or "", {})

            pip = float(spec.get("pip") or 0)

            if pip > 0:
                ratio = pip / point
                pip_in_ticks = (
                    int(round(ratio))
                    if abs(ratio - round(ratio)) < 1e-6 else 0
                )

        return {
            "symbol": symbol,
            "platform": "MetaTrader 5",

            # the price grid
            "digits": int(number("digits")),
            "point": point,
            "tick_size": number("trade_tick_size"),

            # what a tick is worth, which is what turns a price
            # distance into money
            "tick_value": number("trade_tick_value"),
            "tick_value_profit": number("trade_tick_value_profit"),
            "tick_value_loss": number("trade_tick_value_loss"),
            "contract_size": number("trade_contract_size"),

            # what the platform will accept
            "volume_min": number("volume_min"),
            "volume_max": number("volume_max"),
            "volume_step": number("volume_step"),
            "stops_level_points": int(number("trade_stops_level")),
            "freeze_level_points": int(number("trade_freeze_level")),
            "filling_mode": int(number("filling_mode")),
            "trade_mode": int(number("trade_mode")),

            # derived
            "ticks_per_pip": pip_in_ticks,
            "pip_is_whole_ticks": pip_in_ticks > 0,

            # session reference, informational
            "swap_long": number("swap_long"),
            "swap_short": number("swap_short"),
            "session_volume": number("session_volume"),
            "visible": bool(getattr(info, "visible", False)),

            "source": "MetaTrader 5 terminal",
        }

    def _canonical_for(self, symbol):
        """
        The canonical instrument behind a platform symbol name.

        Used only to read the pip convention out of config, since pip
        is a convention rather than something a terminal publishes.
        """
        if symbol in config.INSTRUMENTS:
            return symbol

        lowered = _normalise(symbol)

        for canonical in config.INSTRUMENTS:
            if _normalise(canonical) == lowered:
                return canonical

        for canonical in config.INSTRUMENTS:
            if lowered.startswith(_normalise(canonical)):
                return canonical

        return None

    # -------------------------------------------------------
    # CANDLES
    # -------------------------------------------------------

    def candles(self, symbol, timeframe, count=300):
        """
        Bars from the platform.

        Starts at position 1, which skips the bar currently forming.
        Every indicator would therefore be computed on a bar that is
        still moving, and a signal could fire on a close that never
        happens. The newest bar returned is the last closed one.
        """
        mt5 = self.binding()

        if mt5 is None:
            return []

        try:
            self.select(symbol)

            rates = mt5.copy_rates_from_pos(symbol, timeframe, 1, count)

        except Exception as error:
            self.last_error = str(error)
            return []

        if rates is None or len(rates) == 0:
            return []

        candles = [
            make_candle(
                row["time"], row["open"], row["high"],
                row["low"], row["close"],
                row["tick_volume"], row["spread"],
            )
            for row in rates
        ]

        return attach_geometry(candles)

    # -------------------------------------------------------
    # TIMEFRAMES
    # -------------------------------------------------------

    def timeframe(self, name):
        return MT5_TIMEFRAMES.get(name)

    def timeframes(self):
        return dict(MT5_TIMEFRAMES)

    # -------------------------------------------------------
    # DIAGNOSTICS
    # -------------------------------------------------------

    def status(self):
        connected, reason = self.connect()

        return {
            "platform": "MetaTrader 5",
            "connected": connected,
            "reason": reason,
            "terminal": self.terminal() if connected else {},
            "account": self.account() if connected else None,
            "symbols_offered": len(self.symbols()),
            "last_error": self.last_error,
            "note": (
                "Read-only. Order routing is a separate layer behind "
                "the demo gate."
            ),
        }


# ============================================================
# SINGLETON
# ============================================================

_PLATFORM = None


def get_platform():
    """
    The one platform connection.

    Singleton because the symbol list is worth keeping: it is a few
    thousand entries downloaded from the terminal, and re-fetching it
    per instrument would dominate the cost of resolving a symbol.
    """
    global _PLATFORM

    if _PLATFORM is None:
        _PLATFORM = MT5Platform()

    return _PLATFORM


def reset_platform():
    """Drop the connection. Used by tests and after a settings change."""
    global _PLATFORM

    _PLATFORM = None

    return _PLATFORM


# ============================================================
# DATA PROVIDER ADAPTER
# ============================================================

class MT5Provider(DataProvider):
    """
    The data-provider interface over the platform layer.

    Everything the rest of the project sees when it wants MT5 data.
    It is an adapter, not a second implementation: every read below
    delegates to the platform, so there is one place that talks to
    the terminal and one place that knows what the terminal said.
    """

    name = "mt5"
    label = "MetaTrader 5 platform"
    requires_auth = True
    realtime = True
    supports_timeframes = tuple(MT5_TIMEFRAMES.keys())

    def __init__(self):
        super().__init__()

        self._symbols = {}

    # -------------------------------------------------------

    @property
    def platform(self):
        return get_platform()

    def _binding(self):
        """
        The MetaTrader5 module, for callers that need the raw API.

        Used by the audit tools to read the terminal independently of
        this project's own reading of it, which is the only way a
        comparison between the two can mean anything.
        """
        return self.platform.binding()

    # -------------------------------------------------------
    # CONNECTION
    # -------------------------------------------------------

    def is_available(self):
        connected, reason = self.platform.connect()

        if not connected:
            self.last_error = reason

        return connected

    def account(self):
        details = self.platform.account()

        if details is None:
            return None

        # Shape expected by the existing dashboard, with the broker
        # named as the broker rather than as the platform.
        return {
            "login": details.get("login"),
            "login_masked": details.get("login_masked"),
            "server": details.get("broker_server"),
            "name": details.get("account_name"),
            "currency": details.get("currency"),
            "trade_mode": details.get("trade_mode"),
            "trade_mode_code": details.get("trade_mode_code"),
            "balance": details.get("balance"),
            "equity": details.get("equity"),
            "margin": details.get("margin"),
            "margin_free": details.get("margin_free"),
            "leverage": details.get("leverage"),
            "profit": details.get("profit"),
            "is_demo": details.get("is_demo"),
            "is_real": details.get("is_real"),
            "is_paper": False,
            "platform": "MetaTrader 5",
            "broker": details.get("broker_server"),
        }

    def symbol_info(self, symbol):
        return self.platform.symbol_info(symbol)

    def specification(self, symbol):
        return self.platform.specification(symbol)

    def positions(self):
        """
        Positions the platform holds for this account.

        Read-only. The values are reported for display and
        reconciliation; nothing here can change them.
        """
        mt5 = self._binding()

        if mt5 is None:
            return []

        try:
            return mt5.positions_get() or []

        except Exception:
            return []

    # -------------------------------------------------------
    # SYMBOLS
    # -------------------------------------------------------

    def broker_symbol(self, canonical):
        """
        What the platform calls this instrument.

        Preserves the canonical to platform-symbol mapping, for
        example XAUUSD to XAUUSDz, by asking the terminal what it
        offers rather than by assuming a suffix.
        """
        symbol = self.platform.resolve(canonical)

        self._symbols[canonical] = symbol

        return symbol

    def platform_symbol(self, canonical):
        """Named explicitly, for code that cares about the layer."""
        return self.broker_symbol(canonical)

    def instruments(self):
        return self.platform.available_instruments()

    # -------------------------------------------------------
    # TIMEFRAMES
    # -------------------------------------------------------

    def translate(self, timeframe):
        return self.platform.timeframe(timeframe)

    # -------------------------------------------------------
    # QUOTE
    # -------------------------------------------------------

    def quote(self, canonical):
        symbol = self.broker_symbol(canonical)

        if not symbol:
            return None

        return self.platform.quote(symbol)

    # -------------------------------------------------------
    # CANDLES
    # -------------------------------------------------------

    def candles(self, canonical, timeframe, count=300):
        symbol = self.broker_symbol(canonical)

        if not symbol:
            return []

        native = self.platform.timeframe(timeframe)

        if native is None:
            return []

        return self.platform.candles(symbol, native, count)

    # -------------------------------------------------------
    # DIAGNOSTICS
    # -------------------------------------------------------

    def status(self):
        base = super().status()

        available = self.is_available()

        base.update(self.platform.status())
        base["available"] = available
        base["instruments"] = (
            self.platform.available_instruments() if available else []
        )
        base["note"] = (
            "MT5 is the trading platform. Market data and order "
            "routing are separate layers, and order routing requires "
            "a demo account."
        )

        return base
