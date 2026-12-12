"""
Symbol profiles - config/symbols.yaml, validated strictly.

The YAML file is the per-symbol PROFILE layer: sessions, spread
limits, ATR multiples, risk %, weekend rule, blackout windows.
Contract facts (tick size/value, lot min/max/step, contract size)
deliberately do NOT live here - they are read from MT5
symbol_info() at runtime, because a broker can change them and a
YAML file cannot notice.

Validation is strict on purpose: an unknown key, a bad timezone, a
malformed time or an out-of-range number raises ProfileError naming
the exact path (`symbols.XAUUSD.sessions[1].timezone`), so a typo
fails startup loudly instead of silently trading with a default
nobody chose.

Merged config: load() returns each profile with defaults filled
(optional fields), and merged_summary() renders the effective
profile per symbol for the startup print. Defaults exist only for
fields whose absence has one obvious meaning (label <- canonical,
group <- "", weekend_rule <- "closed", blackout_windows <- []).
Everything risk-bearing is REQUIRED in the file.
"""

import re
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROOT = Path(__file__).resolve().parent
DEFAULT_PATH = ROOT / "config" / "symbols.yaml"

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_SYMBOL_KEYS = {
    "label", "group", "sessions", "max_spread_atr_share",
    "atr_stop_multiple", "atr_target_multiple",
    "risk_per_trade_percent", "weekend_rule", "blackout_windows",
}
_REQUIRED_SYMBOL_KEYS = {
    "sessions", "max_spread_atr_share", "atr_stop_multiple",
    "atr_target_multiple", "risk_per_trade_percent",
}
_SESSION_KEYS = {"name", "timezone", "start", "end", "days"}
_BLACKOUT_KEYS = {"name", "before_minutes", "after_minutes"}
_WEEKEND_RULES = {"closed", "spread_gate_only", "trade_normally"}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ProfileError(ValueError):
    """symbols.yaml is invalid. The message names the exact path."""


def _fail(path, message):
    raise ProfileError(f"{path}: {message}")


def _check_keys(path, mapping, allowed, required=()):
    if not isinstance(mapping, dict):
        _fail(path, f"expected a mapping, got {type(mapping).__name__}")

    unknown = sorted(set(mapping) - allowed)
    if unknown:
        _fail(path, f"unknown key(s) {unknown}; allowed: "
                    f"{sorted(allowed)}")

    for key in required:
        if key not in mapping:
            _fail(f"{path}.{key}", "required key is missing")


def _number(path, value, lo=None, hi=None, exclusive_lo=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(path, f"expected a number, got {value!r}")

    value = float(value)

    if lo is not None:
        if exclusive_lo and not value > lo:
            _fail(path, f"must be > {lo}, got {value}")
        if not exclusive_lo and value < lo:
            _fail(path, f"must be >= {lo}, got {value}")

    if hi is not None and value > hi:
        _fail(path, f"must be <= {hi}, got {value}")

    return value


def _parse_hhmm(path, value):
    if not isinstance(value, str):
        _fail(path, f"expected \"HH:MM\" string, got {value!r}")

    m = _TIME_RE.match(value)
    if not m:
        _fail(path, f"expected \"HH:MM\" (00:00-23:59), got {value!r}")

    return time(int(m.group(1)), int(m.group(2)))


def _load_timezone(path, name):
    if not isinstance(name, str) or not name:
        _fail(path, f"expected an IANA timezone name, got {name!r}")

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        _fail(path, f"unknown IANA timezone {name!r}")


def _validate_session(path, raw):
    _check_keys(path, raw, _SESSION_KEYS, required=_SESSION_KEYS)

    name = raw["name"]
    if not isinstance(name, str) or not name:
        _fail(f"{path}.name", f"expected a non-empty string, got {name!r}")

    tz = _load_timezone(f"{path}.timezone", raw["timezone"])
    start = _parse_hhmm(f"{path}.start", raw["start"])
    end = _parse_hhmm(f"{path}.end", raw["end"])

    days = raw["days"]
    if not isinstance(days, list) or not days:
        _fail(f"{path}.days", "expected a non-empty list of day names")

    for day in days:
        if day not in DAYS:
            _fail(f"{path}.days", f"unknown day {day!r}; "
                                  f"allowed: {list(DAYS)}")

    return {
        "name": name,
        "timezone": raw["timezone"],
        "tz": tz,
        "start": start.strftime("%H:%M"),
        "end": end.strftime("%H:%M"),
        "start_time": start,
        "end_time": end,
        "days": list(days),
    }


def _validate_blackout(path, raw):
    _check_keys(path, raw, _BLACKOUT_KEYS, required=_BLACKOUT_KEYS)

    name = raw["name"]
    if not isinstance(name, str) or not name:
        _fail(f"{path}.name", f"expected a non-empty string, got {name!r}")

    return {
        "name": name,
        "before_minutes": _number(
            f"{path}.before_minutes", raw["before_minutes"], lo=0, hi=1440),
        "after_minutes": _number(
            f"{path}.after_minutes", raw["after_minutes"], lo=0, hi=1440),
    }


def _validate_symbol(canonical, raw):
    path = f"symbols.{canonical}"
    _check_keys(path, raw, _SYMBOL_KEYS, required=_REQUIRED_SYMBOL_KEYS)

    sessions_raw = raw["sessions"]
    if not isinstance(sessions_raw, list) or not sessions_raw:
        _fail(f"{path}.sessions", "expected a non-empty list")

    sessions = [
        _validate_session(f"{path}.sessions[{i}]", item)
        for i, item in enumerate(sessions_raw)
    ]

    blackouts_raw = raw.get("blackout_windows") or []
    if not isinstance(blackouts_raw, list):
        _fail(f"{path}.blackout_windows", "expected a list")

    blackouts = [
        _validate_blackout(f"{path}.blackout_windows[{i}]", item)
        for i, item in enumerate(blackouts_raw)
    ]

    weekend = raw.get("weekend_rule", "closed")
    if weekend not in _WEEKEND_RULES:
        _fail(f"{path}.weekend_rule",
              f"unknown rule {weekend!r}; allowed: {sorted(_WEEKEND_RULES)}")

    label = raw.get("label", canonical)
    if not isinstance(label, str) or not label:
        _fail(f"{path}.label", f"expected a non-empty string, got {label!r}")

    group = raw.get("group", "")
    if not isinstance(group, str):
        _fail(f"{path}.group", f"expected a string, got {group!r}")

    return {
        "canonical": canonical,
        "label": label,
        "group": group,
        "sessions": sessions,
        "max_spread_atr_share": _number(
            f"{path}.max_spread_atr_share", raw["max_spread_atr_share"],
            lo=0, exclusive_lo=True, hi=2.0),
        "atr_stop_multiple": _number(
            f"{path}.atr_stop_multiple", raw["atr_stop_multiple"],
            lo=0, exclusive_lo=True, hi=20.0),
        "atr_target_multiple": _number(
            f"{path}.atr_target_multiple", raw["atr_target_multiple"],
            lo=0, exclusive_lo=True, hi=50.0),
        "risk_per_trade_percent": _number(
            f"{path}.risk_per_trade_percent",
            raw["risk_per_trade_percent"], lo=0, exclusive_lo=True, hi=25.0),
        "weekend_rule": weekend,
        "blackout_windows": blackouts,
    }


def load(path=None):
    """
    Load and validate config/symbols.yaml.

    Returns {canonical: profile}. Raises ProfileError (naming the
    exact path) on any problem - callers at startup should let that
    fail loudly rather than fall back to defaults nobody chose.
    """
    path = Path(path) if path else DEFAULT_PATH

    if not path.exists():
        raise ProfileError(f"{path}: profile file does not exist")

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ProfileError(f"{path}: invalid YAML: {error}") from error

    _check_keys(str(path), raw, {"symbols"}, required=("symbols",))

    symbols = raw["symbols"]
    if not isinstance(symbols, dict) or not symbols:
        _fail("symbols", "expected a non-empty mapping of canonical "
                         "instrument -> profile")

    profiles = {}
    for canonical, profile in symbols.items():
        if not isinstance(canonical, str) or not canonical:
            _fail("symbols", f"instrument name must be a string, "
                             f"got {canonical!r}")
        profiles[canonical.upper()] = _validate_symbol(
            canonical.upper(), profile)

    return profiles


def session_windows_utc(profile, on_date):
    """
    One session's UTC windows for a local date, DST-correct.

    `on_date` is a date in the session's own timezone. Returns
    [(start_epoch, end_epoch), ...] in UTC epoch seconds, one per
    session whose `days` includes that date's weekday in its own
    timezone. Sessions are wall-clock windows in a named IANA zone
    (Europe/London, America/New_York, ...), never fixed UTC hours -
    so a window that is 08:00-16:30 in London stays 08:00-16:30
    London across the DST change, and its UTC hours move by one.
    """
    windows = []

    for session in profile["sessions"]:
        weekday = DAYS[on_date.weekday()]
        if weekday not in session["days"]:
            continue

        tz = session["tz"]
        start_local = datetime.combine(on_date, session["start_time"], tz)
        end_local = datetime.combine(on_date, session["end_time"], tz)

        if end_local <= start_local:
            end_local += timedelta(days=1)

        windows.append((
            _epoch(start_local), _epoch(end_local), session["name"]))

    return windows


def _epoch(aware):
    return int(aware.astimezone(timezone.utc).timestamp())


def merged_summary(profiles):
    """One printable line per symbol: the effective merged profile."""
    lines = []

    for canonical in sorted(profiles):
        p = profiles[canonical]
        sessions = ", ".join(
            f"{s['name']} {s['start']}-{s['end']} "
            f"{s['timezone']} ({'/'.join(s['days'])})"
            for s in p["sessions"]
        )
        lines.append(
            f"{canonical} [{p['label']}/{p['group'] or '?'}] "
            f"sessions: {sessions} | "
            f"spread<={p['max_spread_atr_share']:g} ATR | "
            f"SL {p['atr_stop_multiple']:g}xATR "
            f"TP {p['atr_target_multiple']:g}xATR | "
            f"risk {p['risk_per_trade_percent']:g}% | "
            f"weekend: {p['weekend_rule']} | "
            f"blackouts: "
            f"{', '.join(b['name'] for b in p['blackout_windows']) or 'none'}"
        )

    return lines
