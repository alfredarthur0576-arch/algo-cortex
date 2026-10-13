"""
Providers - Resolver
====================

Chooses which provider serves each instrument.

Selection logic
---------------
In AUTO mode the preference is, in order:

1. MT5, when a terminal is logged in. Real-time, and the only
   source with a real bid/ask book and real pip values.
2. Binance, for crypto. Real-time, deep history, no key.
3. Yahoo, for everything else.

An instrument listed in config.REQUIRED_PROVIDERS skips that order
entirely. Gold is pinned to MT5, because the substitution this order
permits is not a like-for-like: Yahoo serves gold as GC=F, a COMEX
futures contract with its own session and its own basis, and a
position sized against one specification on a price from the other is
not a trade on the instrument that was asked for. A pinned instrument
with no acceptable provider resolves to nothing, with a reason.

The assignment is made once per instrument and cached, because
"which provider serves gold" is not a question worth re-asking on
every candle fetch. The cache holds the provider choice, not the
connection state: when a terminal reattaches, connect() invalidates
the symbol list and resolve(force=True) re-chooses. This was verified
rather than assumed, after a first attempt suggested otherwise.

Every provider is asked what it can actually serve rather than
assuming. If a symbol is delisted or an API changes, resolution
reports it honestly instead of returning empty lists forever.
"""

import time

import config
from providers.base import DataProvider
from providers.binance import BinanceProvider
from providers.yahoo import YahooProvider


# ============================================================
# REGISTRY
# ============================================================

_providers = {}
_assignment = {}
_reasons = {}
_mt5 = None
_last_recheck = None


def _mt5_provider():
    """
    The MT5 provider, created lazily.

    Lazy because importing the MetaTrader5 binding and initialising a
    terminal has side effects, and most runs never need it when the
    keyless providers are working fine.
    """
    global _mt5

    if _mt5 is None:
        try:
            from providers.mt5 import MT5Provider

            _mt5 = MT5Provider()

        except Exception:
            _mt5 = False   # Explicitly unavailable, do not retry.

    return _mt5 or None


def registry():
    """
    Every provider, keyed by name.

    Built on first call so a broken optional provider cannot stop
    the others from loading.
    """
    global _providers

    if _providers:
        return _providers

    found = {}

    try:
        found["binance"] = BinanceProvider()
    except Exception:
        pass

    try:
        found["yahoo"] = YahooProvider()
    except Exception:
        pass

    mt5 = _mt5_provider()

    if mt5:
        found["mt5"] = mt5

    _providers = found

    return found


def get_provider(name):
    return registry().get(name)


# ============================================================
# AVAILABILITY
# ============================================================

def _mt5_connected():
    provider = _mt5_provider()

    if not provider:
        return False

    try:
        return provider.is_available()
    except Exception:
        return False


# ============================================================
# ASSIGNMENT
# ============================================================

def _choose(canonical):
    """
    Which provider serves this instrument.

    Preference depends on the instrument. Asking Binance for gold is
    pointless, and asking MT5 for an instrument the broker does not
    list wastes a round trip.
    """
    mode = (config.PROVIDER_MODE or "AUTO").upper()
    registry_ = registry()

    # Explicit override.
    if mode in registry_:
        provider = registry_[mode]

        if canonical in provider.instruments():
            return provider, "forced by config"

        # Fall through if the forced provider cannot serve it.
        return None, f"{mode} does not serve {canonical}"

    # AUTO, with MT5 preferred when a terminal is live.
    #
    # An instrument pinned in config.REQUIRED_PROVIDERS is never
    # handed to a different provider, even though a substitute is
    # exactly what this function has always returned and exactly what
    # makes the dashboard usable with no terminal open.
    #
    # The substitution is still reported - as a refusal, with both
    # names in it - so the Admin screen says why gold has no data
    # instead of quietly showing a different instrument's numbers.
    required = config.REQUIRED_PROVIDERS.get(canonical)

    if required:
        allowed = (
            [required.lower()] if isinstance(required, str)
            else [str(name).lower() for name in required]
        )

        for name in allowed:
            provider = registry_.get(name)

            if provider is None:
                continue

            if name == "mt5" and not _mt5_connected():
                continue

            if canonical in provider.instruments():
                return provider, (
                    f"{name} serves {canonical} and is the required "
                    f"source"
                )

        wanted = " or ".join(allowed)

        if not _mt5_connected() and "mt5" in allowed:
            return None, (
                f"{canonical} is pinned to {wanted} and the terminal is "
                f"not available. Refusing to substitute another "
                f"provider rather than reporting numbers that "
                f"describe a different instrument."
            )

        return None, (
            f"{canonical} is pinned to {wanted}, which does not serve "
            f"it. Refusing to substitute another provider."
        )

    if _mt5_connected():
        provider = registry_.get("mt5")

        if provider and canonical in provider.instruments():
            return provider, "MT5 is connected and lists this instrument"

    # Crypto goes to Binance, which is real-time.
    for name in ("binance", "yahoo"):
        provider = registry_.get(name)

        if provider and canonical in provider.instruments():
            return provider, f"{name} serves {canonical}"

    return None, f"no provider offers {canonical}"


def resolve(force=False):
    """
    Build the canonical-to-provider mapping.

    force rebuilds it, otherwise the cached map is returned. Called
    once at startup and again whenever the user changes settings.
    """
    global _assignment, _reasons

    if _assignment and not force:
        return _assignment

    assignment = {}
    reasons = {}

    for canonical in config.enabled_instruments():
        provider, reason = _choose(canonical)

        if provider:
            assignment[canonical] = provider
            reasons[canonical] = reason

    _assignment = assignment
    _reasons = reasons

    return assignment


def get_resolution():
    """
    The current mapping, as a plain dict of provider objects.

    Alias for resolve() kept because several callers expect this
    name from the previous project layout.
    """
    return resolve()


def get_provider_for(canonical):
    """The provider serving one instrument, or None."""
    if not _assignment:
        resolve()

    return _assignment.get(canonical)


def reason_for(canonical):
    if not _assignment:
        resolve()

    reason = _reasons.get(canonical)

    if reason and reason != "not resolved":
        return reason

    # _choose() states why a pinned instrument was refused, but only
    # when it is actually called. After a resolve() in which the
    # instrument was skipped, the reason is the honest one and the
    # default would have hidden it behind "not resolved".
    required = config.REQUIRED_PROVIDERS.get(canonical)

    if required:
        wanted = (
            required if isinstance(required, str)
            else " or ".join(str(name) for name in required)
        )

        return (
            f"{canonical} is pinned to {wanted} and no acceptable "
            f"provider is currently available. Refusing to substitute "
            f"another provider rather than reporting numbers that "
            f"describe a different instrument."
        )

    return reason or "not resolved"


def _pinned_but_unassigned():
    """
    Pinned instruments the cache has nothing for.

    This is the recovery path, and it exists because of what the cache
    otherwise does.

    The assignment is made once and cached, which is right for the
    common case and wrong for a terminal that was closed when the
    process started. Gold resolves to nothing while no terminal is
    open; the terminal is then opened, and the cached map still says
    nothing - so the instrument stays refused until something calls
    resolve(force=True), which nothing does on a timer. A gate that
    cannot recover is a gate that has to be restarted, and "restart
    the bot after opening the terminal" is exactly the manual step a
    safety gate exists to remove.

    So a pinned instrument with no assignment is re-checked for
    liveness, at most once per interval. Cheap when nothing has
    changed, because the check is refused early once a re-resolve has
    already failed.
    """
    pinned = [
        canonical
        for canonical in config.REQUIRED_PROVIDERS
        if canonical not in _assignment
    ]

    if not pinned:
        return False

    global _last_recheck

    now = time.monotonic()

    if _last_recheck is not None and (now - _last_recheck) < (
        config.PROVIDER_RECHECK_SECONDS
    ):
        return False

    _last_recheck = now

    resolve(force=True)

    return True


def get_provider_for_live(canonical):
    """
    The provider serving one instrument, re-checking if it is pinned
    and currently unresolved.

    Every read path should use this rather than get_provider_for. The
    difference is invisible while a terminal is up and decisive when
    one is not.
    """
    provider = get_provider_for(canonical)

    if provider is None and canonical in config.REQUIRED_PROVIDERS:
        _pinned_but_unassigned()

        provider = get_provider_for(canonical)

    return provider


def unresolved():
    """Instruments nothing can serve, with the reason why."""
    resolve()

    return [
        {
            "canonical": canonical,
            "label": config.INSTRUMENTS[canonical]["label"],
            "reason": _reasons.get(canonical, "not resolved"),
        }
        for canonical in config.enabled_instruments()
        if canonical not in _assignment
    ]


# ============================================================
# UNIFIED ACCESS
# ============================================================

def candles(canonical, timeframe, count=None):
    """Candles for one instrument, from whichever provider owns it."""
    if count is None:
        count = config.CANDLES_PER_TIMEFRAME

    provider = get_provider_for_live(canonical)

    if not provider:
        return []

    return provider.candles(canonical, timeframe, count)


def quote(canonical):
    provider = get_provider_for_live(canonical)

    if not provider:
        return None

    return provider.quote(canonical)


def available_timeframes(canonical):
    """Timeframes the owning provider actually supports."""
    provider = get_provider_for_live(canonical)

    if not provider:
        return []

    return provider.available_timeframes()


# ============================================================
# DIAGNOSTICS
# ============================================================

def provider_status():
    """Everything the Admin screen shows about data sources."""
    resolve()

    per_instrument = {
        canonical: {
            "provider": provider.name,
            "label": provider.label,
            "reason": reason_for(canonical),
            "realtime": provider.realtime,
            "timeframes": provider.available_timeframes(),
        }
        for canonical, provider in _assignment.items()
    }

    providers = {}

    for name, provider in registry().items():
        try:
            available = provider.is_available()
        except Exception:
            available = False

        entry = {
            "name": name,
            "label": provider.label,
            "available": available,
            "realtime": provider.realtime,
            "requires_auth": provider.requires_auth,
            "timeframes": provider.available_timeframes(),
            "instruments": provider.instruments(),
            "last_error": provider.last_error,
        }

        if name == "mt5":
            entry["available"] = _mt5_connected()

        providers[name] = entry

    return {
        "mode": config.PROVIDER_MODE,
        "providers": providers,
        "assignment": per_instrument,
        "unresolved": unresolved(),
        "resolved_count": len(_assignment),
        "total": len(config.enabled_instruments()),
    }


def reset():
    """Drop caches and re-resolve. Used by Admin after a settings change."""
    global _assignment, _reasons, _last_recheck

    _assignment = {}
    _reasons = {}
    _last_recheck = None

    for provider in registry().values():
        provider.clear_cache()

    mt5 = _mt5_provider()

    if mt5:
        mt5.clear_cache()

    return resolve(force=True)
