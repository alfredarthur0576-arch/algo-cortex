"""
Provider - MetaTrader 5
=======================

Compatibility shim. The MetaTrader 5 layer now lives in
providers/platform_mt5.py, where it is described as what it is: the
trading platform, not a broker integration.

    ALgO-CORTEX
        |
        v
    MetaTrader 5   (platform: quotes, candles, symbols, specs)
        |
        v
    Broker account (whoever the terminal is logged in to)

What changed and why
--------------------

The MT5 provider used to carry the module docstring "Optional. Any
MT5 broker: Exness, IC Markets, Pepperstone, XM". It then described
the terminal in broker terms throughout, and the project's own
comments followed: "Exness quotes gold to three decimals", "the
trial server publishes bid == ask on all ten FX pairs".

Those are statements about one account on one server. They are true
today and they stop being true the moment the terminal is pointed at
a different account. Written as broker facts they read as properties
of the market, which is how an account type turns into a permanent
belief about gold.

As the platform layer the same observations are what they actually
are: values the terminal reported, from the account it is connected
to, with a source. The numbers did not change. What changed is
whether they are still true if the user logs in somewhere else.

No behaviour moved
------------------

This module re-exports rather than reimplements. Every name the rest
of the project imported from here still resolves, and it now resolves
to the platform layer rather than to a private copy of the same
logic. The suffix table, the symbol resolution order and the spread
cross-check are all unchanged in behaviour - they moved, they were
not rewritten.

If you are here looking for the MT5 adapter, it is MT5Provider at
the bottom of providers/platform_mt5.py. If you are here looking for
order submission, it is not here and never was: that lives in
execution/, behind the demo gate, so that the module every price read
passes through has no way to send an order.
"""

from providers.platform_mt5 import (
    # The platform layer itself.
    MT5Platform,
    get_platform,
    reset_platform,

    # Symbol resolution helpers, preserved because they are imported
    # directly by the audit tools.
    SUFFIX_VARIANTS,
    EXCLUDE_PATTERNS,
    redact_login,
    _normalise,
    _excluded,
    _candidates,

    # The data-provider adapter.
    MT5Provider,
)


__all__ = [
    "MT5Platform",
    "get_platform",
    "reset_platform",
    "MT5Provider",
    "SUFFIX_VARIANTS",
    "EXCLUDE_PATTERNS",
    "redact_login",
]
