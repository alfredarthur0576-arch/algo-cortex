"""
Symbol spec cache (robustness fix, 2026-12-17): contract size,
tick size/value, volume limits, stops/freeze levels, point and
digits for every routed symbol are read from the terminal's
symbol_info() at startup/preflight into ONE cache, and every
contract/tick/volume figure in the codebase sources from here.
Config INSTRUMENTS values are fallback only, with a loud
warning (once per symbol per process) when the fallback fires.

Tick derivation for builds whose SymbolInfo lacks tick_size /
tick_value (measured on this build 2026-12-17): tick_size falls
back to point; tick_value = contract x tick_size (quote currency
is USD for both routed symbols and the account currency is USD;
if that ever changes, the derived value must be reworked).
"""

import sys

import config

_CACHE = {}
_WARNED = set()


def _warn(canonical, why):
    if canonical in _WARNED:
        return
    _WARNED.add(canonical)
    msg = ("SPEC CACHE FALLBACK for %s (%s): using config values. "
           "Terminal symbol_info is the source of truth; check the "
           "terminal connection and symbol facts." % (canonical, why))
    print("  WARNING: " + msg, file=sys.stderr, flush=True)
    try:
        from execution import audit

        audit.record("spec_cache_fallback",
                     extra={"canonical": canonical, "detail": why})
    except Exception:
        pass


def _config_spec(canonical):
    spec = (getattr(config, "INSTRUMENTS", {}) or {}).get(canonical) or {}
    contract = float(spec.get("contract") or 0) or 0.0
    point = float(spec.get("point") or 0) or 0.0
    tick_size = float(spec.get("tick_size") or point or 0) or 0.0
    tick_value = float(spec.get("tick_value") or 0) or (
        contract * tick_size if contract and tick_size else 0.0)
    return {
        "contract": contract,
        "tick_size": tick_size,
        "tick_value": tick_value,
        "point": point,
        "digits": spec.get("digits"),
        "volume_min": float(spec.get("volume_min") or 0.01),
        "volume_step": float(spec.get("volume_step") or 0.01),
        "volume_max": float(spec.get("volume_max") or 0.0),
        "stops_level": 0,
        "freeze_level": 0,
        "source": "config_fallback",
    }


def refresh_specs(mt5, symbol_map):
    """Populate the cache from terminal symbol_info.
    symbol_map: {canonical: broker_symbol}. Returns the refreshed
    canonicals. Failures leave the fallback in place (warned)."""
    refreshed = []
    for canonical, broker_symbol in (symbol_map or {}).items():
        try:
            info = mt5.symbol_info(broker_symbol)
        except Exception:
            info = None
        if info is None:
            _warn(canonical, "symbol_info unavailable for %s"
                  % broker_symbol)
            continue
        g = lambda name: getattr(info, name, None)
        point = float(g("point") or 0) or 0.0
        contract = float(g("trade_contract_size") or 0) or 0.0
        tick_size = float(g("tick_size") or 0) or point
        tick_value = float(g("tick_value") or 0)
        if not tick_value and contract and tick_size:
            tick_value = contract * tick_size
        _CACHE[str(canonical).upper()] = {
            "contract": contract,
            "tick_size": tick_size,
            "tick_value": tick_value,
            "point": point,
            "digits": g("digits"),
            "volume_min": float(g("volume_min") or 0.01),
            "volume_step": float(g("volume_step") or 0.01),
            "volume_max": float(g("volume_max") or 0.0),
            "stops_level": int(g("trade_stops_level") or 0),
            "freeze_level": int(g("trade_freeze_level") or 0),
            "source": "terminal",
            "broker_symbol": broker_symbol,
        }
        refreshed.append(str(canonical).upper())
    return refreshed


def get_spec(canonical):
    key = str(canonical or "").upper()
    hit = _CACHE.get(key)
    if hit is not None:
        return dict(hit)
    spec = _config_spec(key)
    _warn(key, "no terminal spec cached")
    return spec


def contract_for(canonical):
    return float(get_spec(canonical).get("contract") or 0) or 0.0


def tick_value_for(canonical):
    return float(get_spec(canonical).get("tick_value") or 0) or 0.0


def clear_cache():
    _CACHE.clear()
    _WARNED.clear()
