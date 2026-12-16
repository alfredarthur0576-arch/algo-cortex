"""
Which refusals are safety, and which are strategy
================================================

Twelve gates used to be one undifferentiated list. A refusal from
`ENTRY_LOCATION` and a refusal from `REQUIRE_TRUSTWORTHY_SPREAD`
arrived through the same `blocking_rule` field, in the same shape,
and read identically in a log. That is a reporting defect and it is
also a design one: some of these gates exist because a trade taken
through them costs money, and some exist because a trade taken
through them is a worse bet than not taking it. Only the first kind
is a safety rule, and only the first kind may never be relaxed.

SAFETY
    Refused because proceeding risks capital or integrity outright.
    A stop that cannot be placed, a position sized beyond the
    account, a session's loss cap, a spread the broker's own book
    cannot vouch for, a replay that cannot be identified as a
    replay. These are not opinions about the market. They stay.

STRATEGY
    Refused because the setup is judged lower quality. Being at the
    wrong location, against the trend, in the wrong regime, or short
    of a checklist bar is a judgement, and a judgement is allowed to
    be revisited with evidence. These are the only gates a policy may
    ever relax, and relaxing one is recorded on the verdict.

The table is data, not behaviour. Nothing here gates anything; the
gates themselves are untouched. This exists so a reader of any
verdict can tell which kind of refusal they are looking at, and so
that any future relaxation can be proven not to have touched a safety
gate.
"""

# Gate order as evaluated in core/decision.py. Order is load-bearing:
# it is the order the reasons were produced in, and the order an
# operator reads them in.
#
# Sixteen names, not the thirteen the decision module's own docstring
# lists. The docstring numbers thirteen gates; the code refuses with
# sixteen distinct names, because gate 0 and gate 3 each split into
# more than one refusal. A table that listed only the docstring's
# thirteen would have left QUOTE_MISMATCH, NO_QUOTE and SESSION_FILTER
# unclassified, and all three are safety. The list below is taken from
# the call sites, not from the prose.
GATE_ORDER = (
    "STATE_CONSISTENCY",
    "QUOTE_MISMATCH",
    "PROVENANCE",
    "NO_BIAS",
    "SCORE_GATE",
    "CONFLICT",
    "SESSION_FILTER",
    "BASKET_COOLDOWN",
    "NO_QUOTE",
    "PLAN_OR_SIZING",
    "MIN_LOT_RISK",
    "REWARD_RISK",
    "ENTRY_LOCATION",
    "INTO_TREND",
    "REGIME_GATE",
    "QUALITY_CHECKLIST",
    "DUPLICATE_SETUP",
    "SAME_DIRECTION_MAX_OPEN",
    "SESSION_TIME",
)

# Two session-shaped gates carry the spread, market-open and calendar
# refusals, and are classed as safety because of it. Their other
# sub-checks - trading hours, time to close - are strategy, but the
# verdict only ever sees the top-level name and splitting them would
# mean inventing names the gates do not produce. Recorded here so the
# imprecision is written down rather than hidden.
SAFETY_SUBCHECKS = ("Spread", "Market open", "Economic calendar")

SAFETY = "SAFETY"
STRATEGY = "STRATEGY"

# Display aliases, and ONLY these.
#
# The live API was observed returning blocking_rule "QUALITY_SCORE",
# a name that appears nowhere in the source and in no commit. The
# decision layer refuses with QUALITY_CHECKLIST. Whatever produced it,
# the name was a UI label rather than a gate, which is how a strategy
# gate ended up rendered as an unknown - and unknown fails closed to
# SAFETY, so a quality refusal was being shown as a money-protection
# refusal.
#
# Rather than add a fiction to the table, the alias is declared here as
# an alias: it resolves to the same gate, carries the same class, and
# can never be a gate of its own. If a name is not in this map it is
# not a gate and is treated as unknown.
GATE_ALIASES = {
    "QUALITY_SCORE": "QUALITY_CHECKLIST",
}


def canonical(rule):
    """Resolve a display alias to the gate it stands for. None if none."""
    if not rule:
        return None
    name = str(rule).upper()
    return GATE_ALIASES.get(name, name)


GATE_CLASSES = {
    # ---- SAFETY -------------------------------------------------
    # Can the paper records be reconciled? If an ENTRY has no EXIT and
    # no owning process, or two books hold the same ticket, or a
    # record will not read, then the daily-loss ceiling, the position
    # count and the lot cap are all computed from state that may be
    # wrong. Every one of them is unsound at that moment, so this is a
    # money control and not a strategy preference. It blocks rather
    # than warns: a bot that notices an unreconciled position and
    # trades anyway is worse than one that stops.
    "STATE_CONSISTENCY": SAFETY,
    # The two quotes do not describe the same moment. Trading one of
    # them is trading a price nobody saw.
    "QUOTE_MISMATCH": SAFETY,
    "STATE_CONSISTENCY": SAFETY,
    # Gate 0. An unidentified or stale quote is not a trade, it is a
    # guess about a price nobody measured.
    "PROVENANCE": SAFETY,
    # No price at all.
    "NO_QUOTE": SAFETY,
    # The stop, the target and the lot size are computed in one place
    # and refused together. No stop, no trade.
    "PLAN_OR_SIZING": SAFETY,
    # MICRO_20's ceiling on a single plan's stop-loss risk, against 25%
    # of equity. Declared SAFETY on its merits: it is a money control,
    # and it refuses rather than shrinking the position. It is SCOPED
    # to that profile in core/decision.py, so the shipped chain does
    # not consult it.
    "MIN_LOT_RISK": SAFETY,
    # The two legs are enforced again at the broker, which is the last
    # point before a position exists. A plan can be complete in the
    # caller and still reach the broker without one of them, so the
    # broker refuses by name rather than trusting every caller.
    "MANDATORY_STOP_LOSS": SAFETY,
    "MANDATORY_TAKE_PROFIT": SAFETY,
    # Carries the spread, market-open and economic-calendar
    # refusals. A spread the broker's own book cannot vouch for is a
    # round trip of unknown cost.
    "SESSION_FILTER": SAFETY,
    # The session gate that runs after the plan exists.
    "SESSION_TIME": SAFETY,
    # A third position in one instrument group. Gold and silver are both
    # `metals`, so this refuses the third concurrent precious-metal
    # position at 2, BEFORE the same-direction cap the explorer raises to
    # 4 is ever reached.
    #
    # SAFETY because it is the one cap that must not be relaxed by a
    # strategy opinion: correlated positions sharing a stop are one bet at
    # N times the intended risk, and no argument about the market makes
    # the third one a separate bet.
    #
    # It was enforced for a long time as an unnamed constant in
    # scanner.py, so this entry gives a name to something that was
    # already refusing. See config.MAX_POSITIONS_PER_GROUP.
    "GROUP_CAP": SAFETY,
    # Combined stop-loss risk across every open position, plus the one
    # proposed, against 2.0% of balance. Declared rather than left to the
    # fail-closed default.
    #
    # It was UNCLASSIFIED: absent from this table, so `classify()` fell
    # through to DEFAULT_CLASS = SAFETY. The behaviour was right and the
    # omission was invisible - which is exactly what the fail-closed
    # default is designed to cover, and exactly what it cannot report.
    # `tests/test_rule_name_agreement.py` cross-checks every name
    # decision.py refuses with against this table, and was failing on
    # this one: a gate nobody had classified, behaving correctly only by
    # accident. Declaring it makes the table complete and the behaviour
    # intentional.
    #
    # SAFETY on its merits: it is a ceiling on total money at risk, and
    # refusing is deliberate rather than a shrink. A position is refused
    # outright rather than resized, because silently reducing a stop to
    # fit a cap would create a size nobody approved - and a position
    # with NO stop counts at the full per-trade size, so removing a stop
    # can never make the cap easier to pass.
    "OPEN_RISK_CAP": SAFETY,
    # Pre-send stop-risk ceiling. An order whose broker-held stop would
    # lose more than the configured percent of the current balance is
    # refused outright, not resized. SAFETY on its merits: it caps the
    # money a single order can lose if the stop is hit. It fails closed
    # when the balance, contract size or quote is unreadable.
    "MAX_STOP_RISK": SAFETY,
    # Risk-guard phase 1 per-trade cap on the $2,000 VIRTUAL basis
    # (1.5% = $30): an order whose broker stop risks more is refused
    # outright with the exact dollars/percent named. SAFETY on its
    # merits (a money ceiling, not a market opinion); it sits beside
    # MAX_STOP_RISK, which caps against the real balance, and the
    # virtual cap is the tighter of the two at any plausible balance.
    "MAX_STOP_RISK_VIRTUAL": SAFETY,
    # One setup, one position. Not an opinion about the market: a
    # duplicate is a second copy of a position that already exists, so
    # the account's risk is doubled without its consent and the second
    # entry is counted as evidence it does not provide.
    "DUPLICATE_SETUP": SAFETY,
    # ---- STRATEGY -----------------------------------------------
    "NO_BIAS": STRATEGY,
    "SCORE_GATE": STRATEGY,
    "CONFLICT": STRATEGY,
    "BASKET_COOLDOWN": STRATEGY,
    "REWARD_RISK": STRATEGY,
    "ENTRY_LOCATION": STRATEGY,
    "INTO_TREND": STRATEGY,
    "REGIME_GATE": STRATEGY,
    "QUALITY_CHECKLIST": STRATEGY,
    "SAME_DIRECTION_MAX_OPEN": STRATEGY,
    # Scales a score by what these patterns have historically done. It
    # moves a preference and touches no capital control: no stop, no
    # sizing, no price, no account. It is STRATEGY on its merits.
    #
    # It was misfiled by OMISSION, not by choice. It was added to the
    # explorer's RELAXED_GATES before it was added here, so classify()
    # fell through to DEFAULT_CLASS = SAFETY and a third safety-classified
    # gate entered the relaxed set - which is the one thing the explorer
    # guard in tests/test_explorer_wall.py exists to catch. The gate only
    # adjusts a score that MIN_SIGNAL_SCORE=None means nothing gates on,
    # so it cannot have blocked anything even while misfiled; the
    # fail-closed default is there to catch an oversight, and this was
    # one. Classifying it is the fix, not loosening the guard.
    "LEARNING_ADJUSTMENT": STRATEGY,
}

# Fail closed on an unlisted gate. A gate added to decision.py without
# being added here is treated as SAFETY, so an oversight cannot quietly
# create a relaxable gate.
DEFAULT_CLASS = SAFETY


def classify(rule):
    """SAFETY or STRATEGY for a gate name. Never raises, never guesses low."""
    if not rule:
        return None
    name = canonical(rule)
    return GATE_CLASSES.get(name, DEFAULT_CLASS)


def is_safety(rule):
    return classify(rule) == SAFETY


def unclassified():
    """Gate names evaluated in decision.py that this table has not been told about."""
    return sorted(set(GATE_ORDER) - set(GATE_CLASSES))


def summary():
    return {
        "order": list(GATE_ORDER),
        "classes": dict(GATE_CLASSES),
        "safety": sorted(k for k, v in GATE_CLASSES.items() if v == SAFETY),
        "strategy": sorted(k for k, v in GATE_CLASSES.items() if v == STRATEGY),
        "unclassified": unclassified(),
    }