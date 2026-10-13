"""
Setups ranked by evidence and expected value.

Why this ranks few things
-------------------------
The brief asks for setups ranked by evidence and expected value rather
than by signal quantity. On this account that instruction mostly
produces silence, and that is the correct output rather than a
failure of the module.

Measured on genuine Exness MT5 gold through the walk-forward harness,
the shipped configuration produced 34 development trades across four
folds and 10 in the final test. At that count, a per-setup breakdown
has no statistical power at all: a "best" setup with 4 trades is
indistinguishable from noise, and ranking on it would be fitting the
sample rather than measuring it.

So the design is deliberately asymmetric:

  - A fingerprint must be COARSE. Instrument, direction, regime and a
    reward:risk bucket. Finer than that and every setup is unique,
    nothing can accumulate evidence, and the ranking becomes a lookup
    of the past with a confident-looking column header.
  - Evidence comes only from the DEVELOPMENT folds. The final test
    slice is never read here, because a statistic that has seen the
    holdout is no longer a holdout.
  - MIN_TRADES is a floor, not a preference. Below it a setup is
    reported as unproven and is NOT ranked.
  - Expected value is in R, not currency, so a setup cannot look good
    merely because it was sized larger.

The output is a short ranked list with the trade count beside every
entry, and an explicit statement when nothing clears the floor. A
module that always returns a top-5 would be the bug.

Lookahead
---------
Setups are built from `paper.parity.align()`, which truncates every
series to bars that had CLOSED at the decision instant. The forming
bar is excluded, matching what providers.platform_mt5.candles()
actually returns live. Nothing here reads a future bar.
"""

import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

import config

from paper import parity


# ============================================================
# HOW MUCH EVIDENCE IS ENOUGH
# ============================================================

# A setup needs this many completed trades in the development folds
# before its expectancy is quoted at all.
#
# Thirty is a floor of convenience, not a power calculation. A mean
# from 30 observations still carries a wide interval, which is why
# every figure below is reported with its trade count and its
# dispersion rather than as a bare number. The point of the floor is
# to stop the commonest error here, which is ranking on a handful of
# trades that happened to go well.
MIN_TRADES = 30

# Reward:risk below this is refused outright. MIN_REWARD_RISK is
# 1.5 in config and is not changed here; this only refuses setups the
# production gates would already reject, so the ranking cannot
# promote something the engine would never trade.
DEFAULT_MIN_RR = config.MIN_REWARD_RISK

# Reward:risk buckets. Coarse on purpose - finer buckets divide the
# sample without adding information.
RR_BUCKETS = (
    (1.5, 2.0, "1.5-2.0R"),
    (2.0, 2.5, "2.0-2.5R"),
    (2.5, 3.0, "2.5-3.0R"),
    (3.0, 99.0, "3.0R+"),
)


# ============================================================
# THE SETUP
# ============================================================

@dataclass
class Setup:
    """One candidate trade, described rather than recommended."""

    canonical: str
    direction: str
    fingerprint: str

    score: float = 0.0
    bias: str = "NEUTRAL"
    regime: str = "UNKNOWN"
    agreement: str = "UNKNOWN"
    session: str = "?"

    patterns: list = field(default_factory=list)
    pattern_names: list = field(default_factory=list)

    entry: float = None
    stop_loss: float = None
    take_profit: float = None
    reward_risk: float = None

    momentum: float = None
    volatility: float = None          # ATR as a fraction of price
    spread_pips: float = None
    spread_cost_r: float = None       # round-trip cost in R

    structure: str = "UNKNOWN"
    support: float = None
    resistance: float = None

    at: int = None
    time: int = None

    # Evidence, filled in by rank().
    trades: int = 0
    expectancy_r: float = None
    win_rate: float = None
    dispersion_r: float = None
    ranked: bool = False
    reason: str = ""

    def as_dict(self):
        return {
            "canonical": self.canonical,
            "direction": self.direction,
            "fingerprint": self.fingerprint,
            "score": self.score,
            "bias": self.bias,
            "regime": self.regime,
            "agreement": self.agreement,
            "session": self.session,
            "patterns": self.patterns,
            "pattern_names": self.pattern_names,
            "entry": self.entry,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "reward_risk": self.reward_risk,
            "momentum": self.momentum,
            "volatility": self.volatility,
            "spread_pips": self.spread_pips,
            "spread_cost_r": self.spread_cost_r,
            "structure": self.structure,
            "support": self.support,
            "resistance": self.resistance,
            "at": self.at,
            "time": self.time,
            "trades": self.trades,
            "expectancy_r": self.expectancy_r,
            "win_rate": self.win_rate,
            "dispersion_r": self.dispersion_r,
            "ranked": self.ranked,
            "reason": self.reason,
        }


# ============================================================
# FINGERPRINT
# ============================================================

def rr_bucket(reward_risk):
    if reward_risk is None:
        return "unknown"
    for low, high, label in RR_BUCKETS:
        if low <= reward_risk < high:
            return label
    return "unknown"


def fingerprint(setup):
    """
    The identity used to accumulate evidence.

    Deliberately excludes the individual patterns. There are 37 of
    them; keying on them would leave every setup with one or two
    observations and nothing would ever clear MIN_TRADES.
    """
    return "|".join([
        str(setup.canonical or "?").upper(),
        str(setup.direction or "?").upper(),
        str(setup.regime or "?").upper(),
        rr_bucket(setup.reward_risk),
    ])


# ============================================================
# EXTRACTION
# ============================================================

def _as_float(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def build_setup(signal, canonical, at_time, analysis=None, rr_floor=None):
    """
    One candidate from a signal plan, or None if it fails a gate.

    `signal` is what core.signals.build_signal_plan returns, not a
    bare analysis. The analysis carries market state - bias, score,
    agreement - but the tradeable numbers (direction, entry, stop,
    target, reward:risk) only exist once the engine has decided it
    would actually trade this.

    Reading them off the analysis was the first version of this
    function. It refused every single candidate, because those keys
    are not on `overall` - they are on the plan, and only for signals
    the engine chose to trade.
    """
    rr_floor = DEFAULT_MIN_RR if rr_floor is None else rr_floor

    signal = signal or {}
    analysis = analysis or {}

    direction = signal.get("direction")

    # Only a plan the engine itself produced reaches here, so it has
    # already cleared MIN_SIGNAL_SCORE, the session filters, the
    # entry-location gate and the regime haircut.
    if direction not in ("BUY", "SELL"):
        return None

    entry = _as_float(signal.get("entry"))
    stop = _as_float(signal.get("stop_loss"))
    target = _as_float(signal.get("take_profit"))
    reward_risk = _as_float(signal.get("risk_reward"))

    if reward_risk is None and entry and stop and target:
        risk = abs(entry - stop)
        reward = abs(target - entry)
        if risk > 0:
            reward_risk = reward / risk

    # Inadequate reward relative to risk is refused here rather than
    # ranked and then filtered. MIN_REWARD_RISK is unchanged; this
    # only applies it.
    if reward_risk is None or reward_risk < rr_floor:
        return None

    overall = analysis.get("overall") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    timeframes = analysis.get("timeframes") or {}
    setup_frame = timeframes.get(setup_tf) or {}

    indicators = setup_frame.get("indicators") or {}
    atr_block = indicators.get("atr") or {}
    atr = _as_float(atr_block.get("value") if isinstance(atr_block, dict)
                    else atr_block)
    rsi_block = indicators.get("rsi") or {}
    rsi = _as_float(rsi_block.get("value") if isinstance(rsi_block, dict)
                    else rsi_block)

    patterns = setup_frame.get("patterns") or []
    names = []
    for p in patterns:
        if isinstance(p, dict) and p.get("name"):
            names.append(p["name"])
        elif isinstance(p, str):
            names.append(p)

    levels = analysis.get("key_levels") or {}
    support = _as_float((levels.get("support") or {}).get("price"))
    resistance = _as_float((levels.get("resistance") or {}).get("price"))

    spec = config.INSTRUMENTS.get(canonical) or {}
    spread_pips = _as_float((analysis.get("quote") or {}).get("spread_points"))
    if spread_pips is None:
        spread_pips = _as_float(spec.get("spread_pips"))
    pip = _as_float(spec.get("pip")) or 0.1

    # Round-trip cost in R: the honest measure of whether a target is
    # reachable after the broker takes its cut.
    #
    # The convention matches backtest.walkforward._cost_assumptions -
    # spread once plus slippage on each side - so this module and the
    # validation that judges it charge the same cost. It originally
    # doubled the spread as well, reporting 1.8 pips where the harness
    # charges 1.3: a 38% overstatement that would have made every
    # target look further away than the backtest actually finds it.
    spread_cost_r = None
    if entry and stop:
        risk = abs(entry - stop)
        if risk > 0:
            round_trip_pips = (spread_pips or 0.0) + 2 * 0.4  # +slippage
            spread_cost_r = (round_trip_pips * pip) / risk

    # detect_regime() returns a dict whose key is "regime", not
    # "name". Reading the wrong key silently yields UNKNOWN for every
    # setup, which would put them all in one fingerprint bucket and
    # quietly destroy the separation the ranking depends on.
    regime_block = analysis.get("regime")
    if isinstance(regime_block, dict):
        regime = regime_block.get("regime") or regime_block.get("name")
    else:
        regime = regime_block
    regime = str(regime or "UNKNOWN")

    structure_block = analysis.get("structure")
    structure = (structure_block.get("bias")
                 if isinstance(structure_block, dict)
                 else structure_block) or "UNKNOWN"

    setup = Setup(
        canonical=canonical,
        direction=direction,
        fingerprint="",
        score=(_as_float(signal.get("score"))
               or _as_float(overall.get("score")) or 0.0),
        bias=signal.get("bias") or overall.get("bias") or "NEUTRAL",
        regime=str(regime),
        agreement=(signal.get("agreement")
                   or overall.get("agreement") or "UNKNOWN"),
        session=str(signal.get("session") or "?"),
        patterns=patterns,
        pattern_names=names or list(signal.get("patterns") or []),
        entry=entry,
        stop_loss=stop,
        take_profit=target,
        reward_risk=reward_risk,
        momentum=rsi,
        volatility=(atr / entry) if (atr and entry) else None,
        spread_pips=spread_pips,
        spread_cost_r=spread_cost_r,
        structure=str(structure),
        support=support,
        resistance=resistance,
        time=at_time,
    )

    setup.fingerprint = fingerprint(setup)

    return setup


def quote_from_bar(candles_by_timeframe, canonical, at_time):
    """
    The quote implied by the bar the decision is made on.

    Spread comes from the stored candle, which is genuine MT5 data,
    not an assumption. Without it core.session.check_spread refuses
    everything under REQUIRE_TRUSTWORTHY_SPREAD - correctly, since a
    live book always has a spread and refusing is safer than guessing.
    That refusal is not a bug in the filter; it was this module
    failing to supply what the filter asks for.
    """
    setup_tf = config.TF_ROLES.get("setup", "M15")

    series = (candles_by_timeframe or {}).get(setup_tf) or []
    bar = None

    for candidate in series:
        if candidate["time"] == at_time:
            bar = candidate
            break
        if candidate["time"] > at_time:
            break

    if bar is None:
        return None

    spec = config.INSTRUMENTS.get(canonical) or {}

    return {
        "mid": bar["close"],
        "bid": bar["close"],
        "ask": bar["close"],
        "spread_points": bar.get("spread"),
        "spread_trustworthy": True,
        "spread_fault": None,
        "point": spec.get("point") or 0.001,
        "digits": spec.get("digits") or 3,
    }


def candidates(candles_by_timeframe, canonical, at_time, rr_floor=None,
               apply_learning=True):
    """
    Every setup visible at one instant.

    Uses parity.decide(), the same decision path the walk-forward
    harness validates. core.signals.build_signal_plan was the obvious
    alternative and is wrong here: it runs the live provenance gate,
    which refuses any instrument whose data is not coming from a live
    provider. Replaying stored candles is exactly that case, so it
    blocked 100% of candidates with "served by backtest, but pinned
    to mt5". That gate is correct for placing real orders and
    meaningless for measuring history - but it means the two paths are
    not interchangeable, and this module must measure the one the
    validation uses.

    Deduplication is by fingerprint: one row per (instrument, direction,
    regime, R:R bucket) at this instant. Without it a single moment
    emits the same setup once per pattern, and the candidate count
    would measure the pattern catalogue rather than the opportunities.
    """
    from datetime import datetime, timezone

    analysis = parity.build_analysis(candles_by_timeframe, at_time,
                                     canonical)

    verdict = parity.decide(
        analysis, canonical,
        quote=quote_from_bar(candles_by_timeframe, canonical, at_time),
        when=datetime.fromtimestamp(at_time, timezone.utc),
    )

    setup = build_setup(verdict, canonical, at_time, analysis=analysis,
                        rr_floor=rr_floor)

    if setup is None:
        return analysis, verdict, []

    return analysis, verdict, [setup]


# ============================================================
# EVIDENCE
# ============================================================

class Evidence:
    """
    Historical performance per fingerprint, in R.

    Built from completed trades only. Anything still open when its
    window ended had neither stop nor target reached, so its outcome
    is unknown; counting it would be counting a truncation artefact as
    a result.
    """

    def __init__(self, min_trades=MIN_TRADES):
        self.min_trades = min_trades
        self._rows = {}

    def add(self, key, r_multiple):
        if r_multiple is None:
            return
        self._rows.setdefault(key, []).append(float(r_multiple))

    def absorb(self, other):
        for key, values in (other._rows or {}).items():
            for value in values:
                self.add(key, value)

    def count(self, key):
        return len(self._rows.get(key) or [])

    def stats(self, key):
        values = self._rows.get(key) or []

        if not values:
            return {
                "trades": 0, "expectancy_r": None, "win_rate": None,
                "dispersion_r": None, "sufficient": False,
            }

        wins = [v for v in values if v > 0]

        return {
            "trades": len(values),
            "expectancy_r": round(statistics.fmean(values), 4),
            "win_rate": round(100.0 * len(wins) / len(values), 1),
            # Standard deviation, not confidence interval: with a few
            # dozen trades a real interval would be so wide as to be
            # useless, and reporting the spread honestly says more
            # than a falsely precise mean.
            "dispersion_r": (
                round(statistics.pstdev(values), 3)
                if len(values) > 1 else None
            ),
            "sufficient": len(values) >= self.min_trades,
        }

    def ranked_keys(self):
        """Fingerprints that clear the floor, best expectancy first."""
        scored = [
            (key, self.stats(key))
            for key in self._rows
            if self.stats(key)["sufficient"]
            and self.stats(key)["expectancy_r"] is not None
        ]

        scored.sort(key=lambda item: item[1]["expectancy_r"], reverse=True)

        return scored


def rank(setups, evidence, min_trades=MIN_TRADES):
    """
    Attach evidence to each setup and order by expected value.

    Setups whose fingerprint has too little history keep `ranked`
    False and carry the reason. They are still returned, because
    "here is a setup and here is why I will not vouch for it" is more
    useful than silence, and hiding it would make the absence of a
    ranking look like an absence of setups.
    """
    out = []

    for setup in setups:
        stats = evidence.stats(setup.fingerprint)

        setup.trades = stats["trades"]
        setup.expectancy_r = stats["expectancy_r"]
        setup.win_rate = stats["win_rate"]
        setup.dispersion_r = stats["dispersion_r"]

        if stats["trades"] == 0:
            setup.ranked = False
            setup.reason = "No completed trade has ever used this shape."
        elif not stats["sufficient"]:
            setup.ranked = False
            setup.reason = (
                f"{stats['trades']} completed trade(s); below the "
                f"{min_trades} needed before an expectancy means anything."
            )
        else:
            setup.ranked = True
            setup.reason = ""

        out.append(setup)

    out.sort(
        key=lambda s: (
            s.ranked,
            s.expectancy_r if s.expectancy_r is not None else -999,
            s.score,
        ),
        reverse=True,
    )

    return out


def report(setups, evidence, note="", min_trades=MIN_TRADES):
    """
    A readable summary that states the negative result plainly.

    Ranks first if it has not already been done, so the per-setup
    reason column is populated. Without that the "held back" table
    listed fingerprints against empty cells, which reads as a missing
    explanation rather than as one that was never computed.
    """
    if any(not s.reason for s in setups):
        setups = rank(setups, evidence, min_trades=min_trades)

    ranked = [s for s in setups if s.ranked]
    unproven = [s for s in setups if not s.ranked]

    lines = []
    lines.append(f"setups offered      : {len(setups)}")
    lines.append(f"ranked by evidence  : {len(ranked)}")
    lines.append(f"held back           : {len(unproven)}")
    lines.append(f"evidence floor      : {evidence.min_trades} completed trades")

    if ranked:
        lines.append("")
        lines.append("RANKED BY EXPECTED VALUE (R)")
        for s in ranked[:10]:
            lines.append(
                f"  {s.expectancy_r:+.3f}R  n={s.trades:<4} "
                f"win={s.win_rate}%  sd={s.dispersion_r}  "
                f"{s.fingerprint}"
            )
    else:
        lines.append("")
        lines.append("RANKED BY EXPECTED VALUE (R)")
        lines.append("  nothing cleared the evidence floor.")

    if unproven:
        lines.append("")
        lines.append("OFFERED BUT NOT RANKED")
        seen = set()
        for s in unproven:
            if s.fingerprint in seen:
                continue
            seen.add(s.fingerprint)
            lines.append(f"  {s.fingerprint:<44} {s.reason}")

    if note:
        lines.append("")
        lines.append(note)

    return "\n".join(lines)