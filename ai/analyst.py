"""
AI - Google Gemini Analyst
==========================

A second opinion on what the pattern engine found.

What the AI does
----------------
  - Reads the pattern engine's conclusions and the underlying data
  - Cross-checks the reasoning and flags anything that looks wrong
  - Explains the market in plain language
  - Optionally vetoes a trade, weighted by config.AI_VETO_WEIGHT

What the AI does NOT do
-----------------------
  - It never places, modifies, or closes a trade. There is no code
    path from this module to an order.
  - It never sees an API credential, a password, or an account number.
  - It never decides a price, a stop, or a lot size. Those come from
    arithmetic in risk.sizing.

Why it is not the decision-maker
--------------------------------
A language model is non-deterministic and slow. Ask it the same
question about the same hammer candle twice and you can get two
different answers, which makes backtesting meaningless and makes
the dashboard contradict itself. The pattern engine is deterministic
by design: same candles in, same answer out, every time.

The useful division of labour is the model handles what arithmetic
is bad at, interpreting and explaining, while arithmetic handles
what the model is bad at, being precise and repeatable.
"""

import json
import re
import time

import config


# ============================================================
# STATE
# ============================================================

# Free-tier quota protection. Gemini's free tier allows a modest
# number of requests per minute; exceeding it returns a 429 and
# wastes a call. Tracking the last call time locally avoids most of
# those.
_last_call_time = 0.0
_call_count = 0
_call_window_start = 0.0


def _respect_rate_limit():
    """
    Sleep just enough to stay inside the free-tier limits.
    """
    global _last_call_time, _call_count, _call_window_start

    now = time.time()

    # Requests per minute.
    if (now - _call_window_start) > 60:
        _call_window_start = now
        _call_count = 0

    if _call_count >= config.AI_REQUESTS_PER_MINUTE:
        wait = 60 - (now - _call_window_start) + 1
        wait = max(0, min(wait, 60))

        if wait > 0:
            time.sleep(wait)

        _call_window_start = time.time()
        _call_count = 0

    # Minimum gap between calls.
    elapsed = time.time() - _last_call_time

    if elapsed < config.AI_MIN_SECONDS_BETWEEN_CALLS:
        time.sleep(config.AI_MIN_SECONDS_BETWEEN_CALLS - elapsed)

    _last_call_time = time.time()
    _call_count += 1


# ============================================================
# PROMPT BUILDING
# ============================================================

# The reply contract, stated explicitly.
#
# This was missing entirely and that turned out to matter. The
# original prompt ended with the engine's conclusion and expected the
# model to infer the answer format from prose. Gemini inferred it.
# gpt-oss-20b did not: it replied with {"issue": "..."} which is
# valid JSON, parsed without complaint, and produced a verdict of
# UNKNOWN with an empty summary. A schema mismatch that produces
# valid JSON is worse than one that produces none, because nothing
# looks broken.
OUTPUT_CONTRACT = """
REPLY FORMAT — this is mandatory.

Reply with ONE JSON object and nothing else. No prose before it, no
prose after it, no markdown fence.

{
  "verdict": "BULLISH" | "BEARISH" | "NEUTRAL",
  "confidence": <integer 0-100>,
  "summary": "<one sentence, under 120 characters>",
  "concerns": ["<specific concern>", "<specific concern>"],
  "watch_for": ["<what to watch next>"]
}

Rules for this reply:
  - "verdict" is your read of the engine's conclusion, not a trade
    instruction. You never place trades.
  - "confidence" is how well supported your verdict is by the data
    shown, not how strongly you feel.
  - Keep every string short. The whole object must fit in about 150
    tokens. Brevity is not shallowness here; a long reply gets cut
    off before it finishes and becomes unreadable JSON.
  - If the data does not support a confident verdict, say NEUTRAL
    with a low confidence. That is a legitimate and useful answer.
"""


SYSTEM_INSTRUCTION = """
You are the risk-and-reasoning reviewer for ALgO-CORTEX, a
candlestick analysis bot.

Your job is to review what the deterministic pattern engine found
and give an honest second opinion. You are NOT the decision maker
and you do not place trades.

If reference text from trading books is provided, treat it as the
authority on what each pattern means and when it is valid. Where it
disagrees with the data you are shown, say so explicitly and
explain which you think is right.

What you must do:
  - Check whether the pattern engine's reading is well supported
    by the indicator data it gives you.
  - Point out contradictions. Overbought RSI on a long, a
    conflicting higher timeframe, weak volume on a reversal.
  - Say when a pattern is being read in a context where it is not
    valid. A hammer mid-range is not a hammer.
  - Explain what a trader should watch for next.
  - Be specific and concrete. No vague hedging.

What you must not do:
  - Do not invent prices, levels, or indicator values. Use only
    the numbers given to you. If a number is missing, say so.
  - Do not give financial advice or tell anyone to buy or sell.
  - Do not say "guaranteed", "sure thing", or similar.
  - Do not exceed about 200 words.

You are reviewing an automated system, so be direct about defects.
A signal that should be rejected is more useful to report than one
that should be accepted.
""".strip() + "\n\n" + OUTPUT_CONTRACT


def build_prompt(analysis, quote=None):
    """
    Turn an analysis into a compact, factual brief.

    Everything the model sees is included here. It is deliberately
    plain data rather than prose, because prose invites the model
    to follow the narrative instead of the numbers.

    When book knowledge has been extracted, the relevant excerpts
    are prepended so the model reasons against what the author
    actually wrote rather than its own recollection.
    """
    from ai.books import build_reference_block

    canonical = analysis.get("canonical", "unknown")
    label = analysis.get("label", canonical)
    overall = analysis.get("overall") or {}
    key_levels = analysis.get("key_levels") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf, {})

    lines = []

    # Book excerpts for the patterns actually present on this chart.
    present = [
        p.get("name")
        for p in (setup.get("patterns") or [])
        if isinstance(p, dict) and p.get("name")
    ]

    if present:
        reference = build_reference_block(present)

        if reference:
            lines.append(reference)
            lines.append("")

    lines.append(f"INSTRUMENT: {label} ({canonical})")
    lines.append(f"BROKER SYMBOL: {analysis.get('broker_symbol', '?')}")
    lines.append("")

    # Price and pip economics.
    if quote:
        lines.append("LIVE QUOTE")
        lines.append(
            f"  bid={quote.get('bid')} ask={quote.get('ask')} "
            f"spread={quote.get('spread_points')} points "
            f"({quote.get('spread_pips')} pips)"
        )
        if quote.get("pip_value_per_lot"):
            lines.append(
                f"  pip value per standard lot="
                f"{quote.get('pip_value_per_lot'):.5f} account currency"
            )
        lines.append("")

    # Timeframe views.
    lines.append("TIMEFRAME ANALYSIS")

    for name, data in (analysis.get("timeframes") or {}).items():
        lines.append(
            f"  {name}: bias={data.get('bias')} "
            f"score={data.get('score')}"
        )

        indicators = data.get("indicators") or {}

        if indicators:
            rsi = (indicators.get("rsi") or {}).get("value")
            if rsi is not None:
                lines.append(f"    RSI({indicators['rsi']['period']})={rsi:.1f} ({indicators['rsi']['zone']})")

            macd = indicators.get("macd") or {}
            if macd.get("macd") is not None:
                lines.append(
                    f"    MACD={macd['macd']:.6f} "
                    f"signal={macd.get('signal'):.6f} "
                    f"hist={macd.get('histogram'):.6f} "
                    f"cross={macd.get('cross') or 'none'}"
                )

            sma = indicators.get("sma") or {}
            if sma.get("trend"):
                lines.append(
                    f"    MA trend={sma['trend']} "
                    f"fast={sma.get('fast')} slow={sma.get('slow')}"
                )

            adx = indicators.get("adx") or {}
            if adx.get("adx") is not None:
                lines.append(
                    f"    ADX={adx['adx']:.1f} "
                    f"regime={adx.get('regime')} "
                    f"+DI={adx.get('plus_di'):.1f} "
                    f"-DI={adx.get('minus_di'):.1f}"
                )

            atr = indicators.get("atr") or {}
            if atr.get("value") is not None:
                lines.append(
                    f"    ATR={atr['value']:.6f} "
                    f"({atr.get('percent', 0):.3f}% of price)"
                )

            volume = indicators.get("volume") or {}
            if volume.get("assessment"):
                lines.append(
                    f"    Volume={volume['assessment']} "
                    f"(relative {volume.get('relative')})"
                )

        patterns = data.get("pattern_summary") or {}

        if patterns.get("bullish") or patterns.get("bearish") or patterns.get("neutral"):
            lines.append(
                f"    Patterns: bullish={patterns.get('bullish')} "
                f"bearish={patterns.get('bearish')} "
                f"neutral={patterns.get('neutral')}"
            )

        confluence = data.get("confluence") or {}

        for agreement in confluence.get("agreements", [])[:4]:
            lines.append(f"    + {agreement}")

        for disagreement in confluence.get("disagreements", [])[:4]:
            lines.append(f"    - {disagreement}")

        lines.append("")

    # Overall read.
    lines.append("ENGINE CONCLUSION")
    lines.append(f"  overall bias = {overall.get('bias')}")
    lines.append(f"  score = {overall.get('score')}")
    lines.append(f"  agreement = {overall.get('agreement')}")
    lines.append(f"  conflicting timeframes = {overall.get('conflicting')}")
    lines.append("")

    # Structure.
    structure = analysis.get("structure") or {}

    if structure.get("available"):
        lines.append("MARKET STRUCTURE")
        lines.append(f"  {structure.get('trend')}: {structure.get('description')}")

        if structure.get("bos"):
            lines.append(f"  BOS: {structure['bos']['description']}")

        if structure.get("choch"):
            lines.append(f"  CHoCH: {structure['choch']['description']}")

        lines.append("")

    # Levels.
    if key_levels.get("available"):
        lines.append("KEY LEVELS")

        if key_levels.get("support"):
            lines.append(f"  {key_levels['support']['description']}")

        if key_levels.get("resistance"):
            lines.append(f"  {key_levels['resistance']['description']}")

        lines.append("")

    lines.append(
        f"Bot threshold for a trade is {config.MIN_SIGNAL_SCORE}. "
        f"Engine score is {overall.get('score')}."
    )

    # The output contract, repeated at the very end.
    #
    # Repeating it is not redundancy. The prompt above is over two
    # thousand tokens of market data, and a format instruction at the
    # top is the first thing a long context loses. Gemini inferred the
    # shape from the surrounding prose; gpt-oss-20b did not, and
    # invented its own schema with an "issue" key instead of a
    # verdict, which parsed as valid JSON and then as UNKNOWN.
    #
    # Putting it last is what makes it stick.
    lines.append("")
    lines.append(OUTPUT_CONTRACT)

    return "\n".join(lines)


# ============================================================
# CALLING THE MODEL
# ============================================================

# ============================================================
# PROVIDER DISPATCH
# ============================================================

def _attempt_openrouter(prompt_text, system_instruction):
    """One attempt at the primary provider."""
    from ai import openrouter

    return openrouter.call(prompt_text, system_instruction)


def _attempt_gemini(prompt_text, system_instruction):
    """One attempt at the fallback provider."""
    result = call_gemini(prompt_text, system_instruction)

    result.setdefault("provider", "gemini")

    return result


def _providers():
    """
    The ordered attempt list for this configuration.

    Order comes from AI_PROVIDER, and the fallback is appended only
    when it is actually configured. Appending an unconfigured
    provider would produce a second identical failure and a
    confusing message about a missing key.
    """
    order = []

    primary = (config.AI_PROVIDER or "").strip().lower()

    attempts = {
        "openrouter": _attempt_openrouter,
        "gemini": _attempt_gemini,
    }

    if primary in ("none", "off", "disabled"):
        return []

    if primary in attempts:
        order.append(primary)

    if config.AI_FALLBACK_ENABLED:
        for name, attempt in attempts.items():
            if name not in order:
                order.append(name)

    # A provider with no key is skipped rather than attempted, so the
    # reported error names the one that was really tried.
    ready = []

    for name in order:
        if name == "openrouter":
            from ai import openrouter

            if not openrouter.is_configured():
                continue

        elif name == "gemini" and not config.GEMINI_API_KEY:
            continue

        ready.append(attempts[name])

    return ready


def call_ai(prompt_text, system_instruction=SYSTEM_INSTRUCTION):
    """
    Call the configured provider, falling back on failure.

    The fallback triggers on a transport or provider failure only:
    no key, a rate limit, a timeout, an HTTP error. It does NOT
    trigger on an unparseable answer or an unwelcome verdict. Silently
    asking a second model because the first disagreed about direction
    would produce two opinions and no decision, and would hide the
    disagreement rather than surface it.

    Returns the same shape both ways, with `provider` and
    `attempts` added so the dashboard can say which model answered
    and what happened to the other.
    """
    if not config.AI_ENABLED:
        return {
            "ok": False,
            "error": "AI_ENABLED is False in config.py.",
            "verdict": "UNAVAILABLE",
            "confidence": 0,
            "summary": "AI disabled by configuration.",
            "attempts": [],
        }

    attempts = _providers()

    if not attempts:
        return {
            "ok": False,
            "error": (
                "No AI provider is configured. Set OPENROUTER_API_KEY "
                "or GEMINI_API_KEY in .env. The AI is optional; the "
                "deterministic engine trades without it."
            ),
            "verdict": "UNAVAILABLE",
            "confidence": 0,
            "summary": "No AI provider configured.",
            "attempts": [],
        }

    _respect_rate_limit()

    tried = []
    last = None

    for attempt in attempts:
        result = attempt(prompt_text, system_instruction)

        name = result.get("provider", "unknown")
        tried.append({
            "provider": name,
            "ok": bool(result.get("ok")),
            "error": result.get("error"),
            "latency_seconds": result.get("latency_seconds"),
        })

        if result.get("ok"):
            result["attempts"] = tried
            result["fell_back"] = len(tried) > 1

            return result

        last = result

    if last is None:
        last = {
            "ok": False,
            "error": "No provider was attempted.",
        }

    last["attempts"] = tried

    return last


def provider_status():
    """
    What each provider looks like right now, for the dashboard.

    Reports configuration rather than health: a key being present
    says nothing about whether the provider is reachable, and probing
    that on every poll would spend the rate limit the throttling
    exists to protect.
    """
    from ai import openrouter

    return {
        "primary": config.AI_PROVIDER,
        "fallback_enabled": config.AI_FALLBACK_ENABLED,
        "enabled": config.AI_ENABLED,
        "openrouter": {
            "configured": openrouter.is_configured(),
            "model": config.OPENROUTER_MODEL,
            "base_url": config.OPENROUTER_BASE_URL,
            "json_mode": config.OPENROUTER_JSON_MODE,
            "reasoning_effort": config.AI_REASONING_EFFORT,
            "max_tokens": config.AI_MAX_OUTPUT_TOKENS,
        },
        "gemini": {
            "configured": bool(config.GEMINI_API_KEY),
            "model": config.GEMINI_MODEL,
        },
        "max_output_tokens": config.AI_MAX_OUTPUT_TOKENS,
        "min_seconds_between_calls": config.AI_MIN_SECONDS_BETWEEN_CALLS,
        "note": (
            "AI_MAX_OUTPUT_TOKENS must cover the reasoning as well as "
            "the answer. A reasoning model that exhausts its budget "
            "returns an empty reply, which looks exactly like a "
            "failure."
        ),
    }

def _get_model():
    """
    Build the Gemini client. Returns None when no API key is
    configured, which is a normal state, not an error. The bot
    runs fine without the AI.
    """
    if not config.GEMINI_API_KEY:
        return None, "No GEMINI_API_KEY set. The AI is optional."

    try:
        from google import genai
    except ImportError:
        return None, (
            "The google-genai package is not installed. "
            "Run: pip install google-genai"
        )

    try:
        client = genai.Client(api_key=config.GEMINI_API_KEY)
    except Exception as error:
        return None, f"Could not create the Gemini client: {error}"

    return client, None


def call_gemini(prompt_text, system_instruction=SYSTEM_INSTRUCTION):
    """
    One call to Gemini. Returns a dict with the parsed verdict and
    the raw response.

    Never raises. An AI failure must not take down a scan.
    """
    client, error = _get_model()

    if client is None:
        return {
            "ok": False,
            "error": error,
            "verdict": "UNAVAILABLE",
            "confidence": 0,
            "summary": error or "AI unavailable.",
        }

    _respect_rate_limit()

    started = time.time()

    try:
        response = client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=prompt_text,
            config={
                "system_instruction": system_instruction,
                "temperature": config.AI_TEMPERATURE,
                "max_output_tokens": config.AI_MAX_OUTPUT_TOKENS,
                "response_mime_type": "application/json",
            },
        )

        latency = time.time() - started

        raw = getattr(response, "text", "") or ""

        usage = getattr(response, "usage_metadata", None)

        return {
            "ok": True,
            "raw": raw,
            "latency_seconds": round(latency, 2),
            "model": config.GEMINI_MODEL,
            "prompt_tokens": getattr(usage, "prompt_token_count", None),
            "response_tokens": getattr(usage, "candidates_token_count", None),
        }

    except Exception as error:
        latency = time.time() - started

        text = str(error).lower()

        # The free tier rate-limits aggressively. Say so plainly
        # rather than showing a stack trace to someone who just
        # wants to know why the AI panel is blank.
        if "429" in text or "rate" in text or "quota" in text:
            friendly = (
                "Gemini free-tier rate limit reached. This is "
                "expected if you scan many instruments quickly. "
                "Raise AI_MIN_SECONDS_BETWEEN_CALLS in config.py."
            )
        elif "api key" in text or "unauthenticated" in text:
            friendly = (
                "Gemini rejected the API key. Check GEMINI_API_KEY "
                "in your .env file."
            )
        else:
            friendly = f"Gemini call failed: {error}"

        return {
            "ok": False,
            "error": friendly,
            "raw": None,
            "latency_seconds": round(latency, 2),
            "model": config.GEMINI_MODEL,
        }


# ============================================================
# RESPONSE PARSING
# ============================================================

def parse_response(raw):
    """
    Pull the verdict out of the model's reply.

    Requests JSON, but models sometimes wrap it in prose or a
    markdown fence anyway, so this is forgiving and falls back to
    a plain reading.
    """
    if not raw:
        return {
            "verdict": "UNKNOWN",
            "confidence": 0,
            "summary": "No response from the model.",
            "concerns": [],
            "watch_for": [],
            "parsed": False,
        }

    text = raw.strip()

    # Strip a markdown fence if present.
    fence = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.DOTALL)

    if fence:
        text = fence.group(1)

    # Try the whole thing, then progressively looser attempts.
    for candidate in (text, text[:2000], text.split("\n\n")[0]):
        try:
            data = json.loads(candidate)

            if isinstance(data, dict):
                return _shape(data)

        except Exception:
            continue

    # Fall back to a keyword read.
    lowered = text.lower()

    if "bullish" in lowered and "bearish" in lowered:
        verdict = "MIXED"
    elif "bullish" in lowered:
        verdict = "BULLISH"
    elif "bearish" in lowered:
        verdict = "BEARISH"
    else:
        verdict = "NEUTRAL"

    return {
        "verdict": verdict,
        "confidence": 0.5,
        "summary": text[:600],
        "concerns": [],
        "watch_for": [],
        "parsed": False,
    }


# Keys a model might plausibly use instead of the ones asked for.
# gpt-oss-20b answered with "issue" and a long string where the
# verdict belonged, which parsed cleanly and yielded UNKNOWN with an
# empty summary. Anything a model produces is valid JSON and
# therefore invisible to a shape check, so the content has to be
# rescued explicitly rather than trusted to arrive correctly.
_ALT_VERDICT = ("verdict", "direction", "bias", "call", "stance")
_ALT_SUMMARY = ("summary", "issue", "analysis", "reasoning",
                "explanation", "note", "comment")
_ALT_CONCERNS = ("concerns", "issues", "risks", "problems",
                 "objections", "flags")
_ALT_WATCH = ("watch_for", "watch", "next", "watch_next", "monitor")


def _shape(data):
    """
    Normalise a parsed reply into the shape the dashboard reads.

    `parsed` distinguishes a real schema match from a rescued one, so
    the UI can say "the model did not follow the format" rather than
    presenting a guess as if it were the model's stated opinion.
    """
    def first(keys):
        for key in keys:
            if key in data and data[key] not in (None, "", []):
                return data[key]

        return None

    verdict = first(_ALT_VERDICT)
    summary = first(_ALT_SUMMARY)
    concerns = first(_ALT_CONCERNS)
    watch = first(_ALT_WATCH)

    exact = "verdict" in data

    result = {
        "verdict": str(verdict or "UNKNOWN").upper()[:12],
        "confidence": _as_float(first(("confidence", "certainty",
                                       "conviction"))),
        "summary": str(summary or "")[:600],
        "concerns": _as_list(concerns),
        "watch_for": _as_list(watch),
        "raw_findings": data,
        "parsed": True,
    }

    # A confidence given as a percentage is common enough to be worth
    # catching, since 85 and 0.85 mean the same thing and one of them
    # would otherwise read as near-zero certainty.
    raw_confidence = first(("confidence", "certainty", "conviction"))

    if isinstance(raw_confidence, (int, float)) and raw_confidence > 1:
        result["confidence"] = min(100.0, float(raw_confidence)) / 100.0

    if not exact:
        result["schema_mismatch"] = True
        result["schema_note"] = (
            "The model did not use the requested keys. Its answer was "
            "mapped onto the expected shape by name, which is a guess "
            "about intent, not something it stated."
        )

        # A rescued verdict with no explicit direction is not a
        # verdict. Saying UNKNOWN is honest; inferring one from the
        # prose would not be.
        if verdict is None:
            result["verdict"] = "UNKNOWN"
            result["confidence"] = 0.0

    return result


def _as_float(value):
    try:
        return max(0.0, min(float(value), 1.0))
    except Exception:
        return 0.0


def _as_list(value):
    if isinstance(value, list):
        return [str(v) for v in value][:6]

    if isinstance(value, str) and value.strip():
        return [value.strip()]

    return []


# ============================================================
# PUBLIC ENTRY POINT
# ============================================================

def review(analysis, quote=None, store=True):
    """
    Ask Gemini to review one instrument's analysis.

    Returns the parsed verdict. Never raises, and never blocks the
    caller for more than a few seconds.
    """
    if not config.AI_ENABLED:
        return {
            "ok": False,
            "verdict": "DISABLED",
            "confidence": 0,
            "summary": "The AI analyst is switched off in config.",
            "concerns": [],
            "watch_for": [],
        }

    # Provider availability is decided inside call_ai, which knows
    # about both providers and the fallback order. Checking for a
    # single provider's key here would report "unavailable" on a
    # fully working setup that had simply switched providers.
    if not _providers():
        return {
            "ok": False,
            "verdict": "UNAVAILABLE",
            "confidence": 0,
            "summary": (
                "No AI provider is configured. Add OPENROUTER_API_KEY "
                "or GEMINI_API_KEY to .env. The bot works without it."
            ),
            "concerns": [],
            "watch_for": [],
        }

    prompt_text = build_prompt(analysis, quote)
    response = call_ai(prompt_text)

    if not response.get("ok"):
        result = {
            "ok": False,
            "verdict": "ERROR",
            "confidence": 0,
            "summary": response.get("error", "AI call failed."),
            "concerns": [],
            "watch_for": [],
            "latency_seconds": response.get("latency_seconds"),
            "attempts": response.get("attempts"),
        }
    else:
        parsed = parse_response(response.get("raw"))

        result = {
            "ok": True,
            **parsed,
            "latency_seconds": response.get("latency_seconds"),
            "model": response.get("model"),
            "provider": response.get("provider"),
            "prompt_tokens": response.get("prompt_tokens"),
            "response_tokens": response.get("response_tokens"),
        }

    if store:
        _store(analysis, result, response)

    return result


def _store(analysis, result, response):
    """Persist the AI's opinion so you can review it later."""
    try:
        from storage.db import get_db

        # Which model answered is stored as "<provider>:<model>" so a
        # stored report cannot be read years later as Gemini's opinion
        # when it came from another provider entirely. The bare name is
        # kept for single-provider setups so existing rows stay
        # readable.
        provider = result.get("provider") or ""
        model = result.get("model") or ""

        if model and provider and provider not in model:
            model = f"{provider}:{model}"
        elif not model:
            model = provider or "unknown"

        get_db().log_ai_report({
            "canonical": analysis.get("canonical"),
            "model": model,
            "prompt_tokens": response.get("prompt_tokens"),
            "response_tokens": response.get("response_tokens"),
            "verdict": result.get("verdict"),
            "confidence": result.get("confidence"),
            "summary": result.get("summary"),
            "full_response": response.get("raw"),
            "latency_seconds": result.get("latency_seconds"),
            "error": result.get("error"),
        })

    except Exception:
        # Storage failures must not break analysis.
        pass


# ============================================================
# VETO LOGIC
# ============================================================

def vetoes(result, bias, engine_score):
    """
    Whether the AI disagrees strongly enough to block a trade.

    The weight in config is deliberately 0.0 by default, meaning
    the AI is commentary and cannot stop a trade. Raise it once you
    trust the model, and even then only a confident, opposing
    verdict counts as a veto.

    This is the one place the AI influences execution, and it can
    only ever subtract.
    """
    weight = config.AI_VETO_WEIGHT

    if weight <= 0:
        return False, "The AI cannot veto trades (AI_VETO_WEIGHT is 0)."

    if not result.get("ok"):
        return False, "No AI verdict available."

    verdict = result.get("verdict")
    confidence = result.get("confidence", 0)

    if bias == "BULLISH" and verdict == "BEARISH":
        strength = confidence * weight
    elif bias == "BEARISH" and verdict == "BULLISH":
        strength = confidence * weight
    else:
        return False, "The AI agrees or is neutral."

    # Only a confident opposition counts.
    if strength < 0.5:
        return False, (
            f"The AI is {verdict} but only {confidence:.0%} confident, "
            "which is below the veto threshold."
        )

    return True, (
        f"The AI vetoed this signal. It reads {verdict} at "
        f"{confidence:.0%} confidence, opposing the engine's {bias}."
    )
