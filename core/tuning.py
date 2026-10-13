"""
Runtime Tuning
==============

Settings the dashboard can change without editing config.py and
restarting.

Why these exist
---------------
Some numbers genuinely need to be adjustable while watching a market:
spread tolerance especially, because it depends on conditions you can
only judge in the moment. Others genuinely must not be: the risk
percentage and the circuit breakers stay in config.py, where changing
them requires a deliberate edit and a restart.

The split is deliberate. Anything that changes how much money can be
lost belongs behind friction. Anything that changes whether a trade
is *taken* can be live.

Spread tolerance specifically
-----------------------------
Set as a pip ceiling, not a raw point value, because a pip is the
unit that means the same thing across instruments. 0.5 pips is a
tight tolerance on EUR/USD and an absurdly loose one on gold, which
is exactly why it is exposed per asset class rather than globally.

The 0.1 to 0.7 range in 0.1 steps is offered as the quick-pick set
because it covers the useful band for most FX, but the control
accepts a wider range. Restricting it to 0.7 would make the control
useless on anything except the tightest pairs, and a control that
cannot express the value you need is worse than no control.
"""

import json
import threading
import time
from pathlib import Path

import config


STORE = Path(__file__).resolve().parent.parent / "storage" / "tuning.json"

# Quick-pick steps, exactly as requested: 0.1 through 0.7 inclusive.
PRESETS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]

# Absolute bounds. Below 0.1 the value is smaller than most spreads
# and every trade is rejected.
#
# The upper bound is per asset class rather than global, because the
# sensible range differs enormously. An FX spread of 3 pips is a
# crisis and a crypto spread of 3 pips is a quiet afternoon. A
# single ceiling large enough for crypto would let a EUR/USD
# tolerance be set to a number nobody would choose.
MIN_SPREAD = 0.1
MAX_SPREAD_FX = 5.0
MAX_SPREAD_CROSS = 50.0

# Crypto's shipped default is 80 pips, because a crypto spread is not
# comparable to an FX one: the same absolute cost is a vastly larger
# number of pips on an instrument quoted in whole dollars. So crypto
# gets its own ceiling, and it has to be at least the shipped default
# or the control would boot in a state it is then unable to represent
# and unable to return to.
MAX_SPREAD_CRYPTO = 500.0

_lock = threading.Lock()
_cache = None

# Snapshot of the values this bot shipped with, taken before any
# tuning is applied.
#
# This must be a snapshot rather than reading config on demand.
# apply_to_config() writes tuned values into config, so a defaults()
# that read config at call time would return the current tuned value
# as the "default", and Reset would restore the tuning instead of
# undoing it. That failure is silent and would leave someone unable
# to get back to the values they started with.
PRISTINE = {
    "spread": {g: v for g, v in config.MAX_SPREAD_PIPS.items()},
    "min_score": config.MIN_SIGNAL_SCORE,
    "news_window": 30.0,
}


# ============================================================
# DEFAULTS
# ============================================================

def defaults():
    """
    Every tunable, with its value and its bounds.

    Bounds are carried alongside the value rather than checked in one
    place, because a control with no declared limits is a control
    that eventually gets set to zero.
    """
    return {
        # ---- Spread tolerance, per asset class ----
        "spread_forex": {
            "value": PRISTINE["spread"]["forex"],
            "label": "FX spread tolerance",
            "unit": "pips",
            "min": MIN_SPREAD,
            "max": MAX_SPREAD_FX,
            "step": 0.1,
            "presets": PRESETS,
            "help": (
                "Refuse to trade when the spread is wider than this. "
                "Tight values avoid the cost of entering during a "
                "volatile moment; loose values let trades through "
                "that are immediately underwater by the spread."
            ),
        },
        "spread_metals": {
            "value": PRISTINE["spread"]["metals"],
            "label": "Metals spread tolerance",
            "unit": "pips",
            "min": MIN_SPREAD,
            "max": MAX_SPREAD_CROSS,
            "step": 0.1,
            "presets": PRESETS,
            "help": (
                "Gold and silver quotes are wider in absolute terms "
                "but still tight in pips."
            ),
        },
        "spread_index": {
            "value": PRISTINE["spread"]["index"],
            "label": "Index spread tolerance",
            "unit": "pips",
            "min": MIN_SPREAD,
            "max": MAX_SPREAD_CROSS,
            "step": 0.1,
            "presets": PRESETS,
            "help": "Index CFDs widen sharply outside cash hours.",
        },
        "spread_stock": {
            "value": PRISTINE["spread"]["stock"],
            "label": "Stock spread tolerance",
            "unit": "pips",
            "min": MIN_SPREAD,
            "max": MAX_SPREAD_CROSS,
            "step": 0.1,
            "presets": PRESETS,
            "help": (
                "Stocks are only tradeable during cash hours. Outside "
                "them the spread is wide and this is the main defence."
            ),
        },
        "spread_crypto": {
            "value": PRISTINE["spread"]["crypto"],
            "label": "Crypto spread tolerance",
            "unit": "pips",
            "min": MIN_SPREAD,
            "max": MAX_SPREAD_CRYPTO,
            "step": 0.1,
            "presets": PRESETS,
            "help": (
                "Crypto never closes, so gaps are rare but the spread "
                "still widens during liquidation cascades. The range "
                "is much wider here because a crypto spread in pips "
                "is not comparable to an FX one."
            ),
        },

        # ---- Signal sensitivity ----
        #
        # Presets span the range the engine has actually been observed
        # to produce, not a comfortable-looking 40-80. The engine has
        # scored between 0 and 31 across a full sweep of 21
        # instruments in a ranging market, so presets starting at 40
        # were all values the bot could never reach. Offering 65, 70,
        # 75 and 80 here was offering settings that guarantee silence,
        # which reads as prudence and is actually a dead switch.
        "min_score": {
            # PRISTINE["min_score"] is config.MIN_SIGNAL_SCORE, which is
            # None - the gate is disabled. float(None) raised
            # TypeError at import and took the whole dashboard down.
            #
            # The control is not removed, because a None here is now a
            # real, reachable setting rather than a broken one. It shows
            # as "off", and the user can type a number to switch the
            # gate back on.
            "value": (
                float(PRISTINE["min_score"])
                if PRISTINE.get("min_score") is not None
                else None
            ),
            "label": "Minimum signal score",
            "unit": "0-100",
            "min": 10.0,
            "max": 95.0,
            "step": 5.0,
            "nullable": True,
            "presets": [15, 20, 25, 30, 40, 50, 65],
            "help": (
                "The engine scores 0-100 and trades at or above this "
                "number. The observed range in a ranging market is "
                "0-31, so anything above about 35 leaves the bot with "
                "nothing to do. Lower trades more and in weaker "
                "conditions; higher is quieter and needs a real trend."
            ),
        },

        "news_window": {
            "value": PRISTINE["news_window"],
            "label": "News avoidance window",
            "unit": "minutes",
            "min": 0.0,
            "max": 120.0,
            "step": 5.0,
            "presets": [0, 15, 30, 60],
            "help": (
                "Stop trading this many minutes before a high-impact "
                "release affecting the instrument's currency. Zero "
                "disables news gating entirely."
            ),
        },
    }


# ============================================================
# PERSISTENCE
# ============================================================

def load():
    """
    Current values, merged over the defaults.

    Merging rather than replacing means a tunable added in a later
    version appears with its default rather than being missing from a
    file written by an earlier one.
    """
    global _cache

    if _cache is not None:
        return _cache

    table = defaults()

    try:
        if STORE.exists():
            saved = json.loads(STORE.read_text(encoding="utf-8"))

            for name, entry in table.items():
                if name in saved and isinstance(saved[name], dict):
                    if "value" in saved[name]:
                        entry["value"] = saved[name]["value"]

    except (OSError, ValueError):
        # A corrupt settings file must not stop the bot booting. It
        # falls back to config defaults, which is the safe side.
        pass

    _cache = table

    return table


def save():
    """Write current values, keeping only values rather than the
    whole table, so bounds and labels are always read from code."""
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            name: {"value": entry["value"]}
            for name, entry in load().items()
        }

        payload["_saved_at"] = time.time()

        STORE.write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

        return True

    except OSError:
        return False


def get(name):
    return load().get(name, {}).get("value")


def value_for(group):
    """The spread ceiling for an asset class, tuned or defaulted."""
    name = f"spread_{group}"

    table = load()

    if name in table:
        return float(table[name]["value"])

    return PRISTINE["spread"].get(
        group, PRISTINE["spread"]["forex"]
    )


def min_score():
    """
    The minimum signal score, or None when the gate is disabled.

    None has to survive this round trip. The persisted table is
    re-applied to config on every start, so a stored 20 silently
    resurrected a threshold that config.py had disabled - the setting
    appeared off in the file and on in the running process, and the
    paper session reported "below the 20.0 threshold" while the
    dashboard said the gate was off.

    Accepts null, "none" and "off" so a UI can turn the gate off
    without the store refusing to hold the value.
    """
    raw = get("min_score")

    if raw is None:
        return None

    if isinstance(raw, str):
        if raw.strip().lower() in ("", "none", "off", "null", "disabled"):
            return None
        raw = float(raw)

    return float(raw)


def news_window():
    return float(get("news_window"))


def set_value(name, value):
    """
    Change one tunable.

    Refuses values outside the declared bounds and says what the
    bounds are, rather than clamping. Silently clamping a 12 to 5
    leaves you thinking you set 12.
    """
    table = load()

    if name not in table:
        return {
            "ok": False,
            "reason": (
                f"{name} is not a tunable. Available: "
                f"{', '.join(sorted(table))}."
            ),
        }

    entry = table[name]

    try:
        value = float(value)

    except (TypeError, ValueError):
        return {
            "ok": False,
            "reason": f"{entry['label']} must be a number.",
        }

    low = entry["min"]
    high = entry["max"]

    if value < low or value > high:
        return {
            "ok": False,
            "reason": (
                f"{entry['label']} must be between {low} and {high} "
                f"{entry['unit']}. You entered {value}."
            ),
        }

    step = entry["step"]

    # Snap to the nearest step rather than rejecting. A slider at
    # 0.1 steps should not fail because of floating point, and the
    # user is told what it snapped to.
    snapped = round(round(value / step) * step, 4)
    was_snapped = abs(snapped - value) > 1e-9

    entry["value"] = snapped

    with _lock:
        saved = save()

    result = {
        "ok": True,
        "name": name,
        "value": snapped,
        "label": entry["label"],
        "unit": entry["unit"],
        "persisted": saved,
    }

    # Reported because entering 0.37 on a 0.1 step control and
    # silently receiving 0.4 is worse than being told.
    if was_snapped:
        result["snapped_from"] = value
        result["snapped_to"] = snapped

    return result


def reset():
    """Back to the values in config.py."""
    global _cache

    _cache = defaults()

    with _lock:
        save()

    return {"ok": True, "reason": "Tunables reset to config values."}


# ============================================================
# APPLYING TO THE LIVE FILTERS
# ============================================================

def apply_to_config():
    """
    Push tuned values into config so the existing filter code sees
    them.

    The alternative is threading an override argument through every
    filter call, which touches the code paths that decide whether
    real trades happen. Writing to config keeps a single source of
    truth at the moment of use, at the cost of mutating a module, so
    it is done in one place and only from here.
    """
    for group in ("forex", "metals", "index", "stock", "crypto"):
        config.MAX_SPREAD_PIPS[group] = value_for(group)

    config.MIN_SIGNAL_SCORE = min_score()

    return {
        "MAX_SPREAD_PIPS": dict(config.MAX_SPREAD_PIPS),
        "MIN_SIGNAL_SCORE": config.MIN_SIGNAL_SCORE,
    }


def report():
    """Everything, for the Settings and Navigator panels."""
    table = load()

    entries = []

    for name in sorted(table):
        entry = table[name]
        entries.append({
            "name": name,
            "label": entry["label"],
            "unit": entry["unit"],
            "value": entry["value"],
            "min": entry["min"],
            "max": entry["max"],
            "step": entry["step"],
            "presets": entry["presets"],
            "help": entry["help"],
            "default": defaults()[name]["value"],
            "changed": entry["value"] != defaults()[name]["value"],
        })

    return {
        "tunables": entries,
        "persisted": STORE.exists(),
        "note": (
            "Spread tolerances are in pips, which is why the same "
            "number means different things on gold and on EUR/USD. "
            "Risk per trade and the circuit breakers are not here: "
            "those live in config.py so that changing how much money "
            "can be lost requires editing a file and restarting."
        ),
    }


# Applied on import so tuned values take effect for the process that
# loads this module, not only after someone visits the Settings page.
apply_to_config()