"""
AI - Local Commentary
=====================

A language model running on this machine, asked what it thinks of a
signal the engine has already produced. It is a second opinion for a
human to read.

What this module can do
-----------------------

Return a short piece of text describing the market, the patterns in
play, and the risks a reader should know about, plus a mood reading of
the signal.

What this module cannot do
--------------------------

Everything else. Not because it is careful, but because it has no way
to. Read that list as structural facts about the code, not as
promises:

    - It imports no broker, no executor, no signals module.
    - It calls no order function. There is nothing to call.
    - Its return value is a dict under an "ai" key on an annotation.
      No decision anywhere reads that key.
    - It holds no lot size and no direction to hand back.

The chain that would have to exist for a model to place an order is:

    this module -> a lot size -> a broker -> an open

and none of those three connections exists. The first is absent by
construction, the second because sizing lives in risk/sizing.py and
reads the broker's own contract specification, and the third because
the only call site is core/signals.open_position, which takes its
arguments from a plan built before any AI exists in the process.

A model asked "should I buy gold here?" will often answer yes. This
module is built so that the answer has nowhere to go.

Failure is a feature
--------------------

Every failure mode - Ollama not installed, not running, model not
pulled, hanging, slow, returning prose instead of JSON, returning
garbage, returning something enormous - produces a stated absence. No
exception escapes. None. The caller cannot tell the difference between
"the model had nothing to say" and "the model was not there", and that
is deliberate: a caller that had to handle both would eventually
handle only one.

Latency is bounded by LOCAL_AI_TIMEOUT_SECONDS as a hard wall, not a
retry count, because a retry multiplies the wait and the wait is the
thing that hurts.

No secrets leave this machine
----------------------------

The prompt is built from market structure and indicator values only.
Account login, server name, balance, equity, free margin, position
details and every API key in this project are never passed to the
model, and redact() is the function that enforces it. A local model
sending nothing over a network is not a sufficient guarantee, because
Ollama's log and any future proxy would see the same text, and because
the habit of not sending credentials is worth keeping when the code is
later pointed at a remote model by accident.

For the record: a small model on a machine like this has no use for a
broker login number, so sending one could only ever be a mistake.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.request

import config


# ============================================================
# THE CONTRACT
# ============================================================

# What a commentary must contain. Anything else is malformed.
#
# Deliberately narrow. A small model asked for a rich schema will
# invent fields, and every field it invents is a field this code has
# to defend. Three strings and a mood, and anything unrecognised is
# discarded rather than interpreted.

_MOODS = ("CONFIDENT", "CAUTIOUS", "UNSURE", "NEUTRAL")


def absent(reason, **extra):
    """
    The one shape every failure returns.

    Same keys as a real commentary, so no caller has to branch on
    whether the model answered. `available` is the only difference
    that matters and it is always present.
    """
    result = {
        "available": False,
        "source": "local",
        "model": config.LOCAL_AI_MODEL,
        "reason": reason,
        "mood": "NEUTRAL",
        "market_read": "",
        "patterns": "",
        "risks": "",
        "latency_ms": None,
        "asked_at": time.time(),
        "model_exists": None,
    }

    result.update(extra)

    return result


# ============================================================
# SECRETS
# ============================================================

# Anything matching these is removed from the prompt before it is
# sent, in addition to never being added in the first place.
#
# Two layers deliberately. The allowlist in _build_payload is what
# decides what goes out; this is what catches a future edit that adds
# a field without thinking about it. Neither layer is trusted to be
# the only one.

_SECRET_PATTERNS = [
    # Credential assignments. The value class deliberately includes
    # '=' so a second field on the same line is taken with the first:
    # the pattern originally stopped at the first space and left
    # "key=sk-abc123def456ghi789" intact, because the secret ran on
    # into the next token.
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?key|token|secret|password|passwd|"
        r"authorization|bearer|session|credential)s?\b\s*[:=]\s*"
        r"[^\s,;\"'}\]]+"
    ),
    # Common key prefixes, wherever they appear.
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    # MT5 logins and server names.
    re.compile(r"(?i)\b(exness|mt5trial|icmarkets|pepperstone)"
               r"[A-Za-z0-9_.-]*"),
    # Bare 6-12 digit runs: logins, but also account numbers.
    re.compile(r"\b\d{6,12}\b"),
    # IPv4, with an optional port.
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"),
    # Long opaque strings, which is what a key looks like alone.
    re.compile(r"\b[A-Za-z0-9_-]{32,}\b"),
]


def redact(text):
    """
    Remove anything that looks like a credential.

    Applied to the final prompt string as a last pass. A false
    positive here costs a slightly vaguer comment; a false negative
    sends a broker login to a model. The asymmetry decides it.
    """
    if not isinstance(text, str):
        return ""

    cleaned = text

    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)

    return cleaned


def _safe(value, digits=3):
    """A number, rounded, or a short string. Never a dict or list."""
    if isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        try:
            return round(float(value), digits)
        except (TypeError, ValueError, OverflowError):
            return None

    if isinstance(value, str):
        return value.strip()[:80]

    return None


# ============================================================
# THE PROMPT
# ============================================================

_SYSTEM = """You are a cautious market commentator. You describe markets.
You do not give financial advice and you do not tell anyone to trade.

Reply with JSON only, no other text, in exactly this form:
{"mood": "CONFIDENT|CAUTIOUS|UNSURE|NEUTRAL",
 "market_read": "one or two sentences on the current structure",
 "patterns": "one or two sentences on the patterns present",
 "risks": "one or two sentences on what could go wrong"}

Be brief and specific to the numbers you are given. If the data is
thin, say so rather than inventing detail."""


def _build_payload(analysis):
    """
    Build the prompt from market structure alone.

    Allowlist, not denylist. A field is here because someone decided
    the model should see it, and every field absent from this dict
    cannot be sent by accident - which is the property that matters
    when the same code might later be pointed at a remote endpoint.

    Deliberately absent: account login, server, balance, equity, free
    margin, open positions, any API key, and the broker's name.
    """
    overall = (analysis or {}).get("overall") or {}

    quote = (analysis or {}).get("quote") or {}

    timeframes = (analysis or {}).get("timeframes") or {}

    setup_tf = config.TF_ROLES.get("setup", "M15")

    payload = {
        "instrument": (analysis or {}).get("label")
        or (analysis or {}).get("canonical"),
        "engine_score": _safe(overall.get("score"), 1),
        "engine_bias": _safe(overall.get("bias")),
        "timeframe_agreement": _safe(overall.get("agreement")),
        "price": _safe(quote.get("mid")),
        "spread_points": _safe(quote.get("spread_points"), 0),
        "timeframes": {},
    }

    for name, report in timeframes.items():
        if not isinstance(report, dict):
            continue

        indicators = report.get("indicators") or {}

        atr = indicators.get("atr") or {}

        payload["timeframes"][name] = {
            "bias": _safe(report.get("bias")),
            "score": _safe(report.get("score"), 1),
            "atr": _safe(atr.get("value")),
        }

    regime = (analysis or {}).get("regime") or {}

    if regime:
        payload["regime"] = _safe(regime.get("regime"))

    patterns = setup_tf and (timeframes.get(setup_tf) or {}).get(
        "pattern_summary"
    )

    if patterns:
        payload["patterns_present"] = {
            key: _safe(value)
            for key, value in patterns.items() if isinstance(value, list)
        }

    return payload


# ============================================================
# THE CALL
# ============================================================

def _post(path, body, timeout):
    """
    One request to Ollama. Returns (ok, payload_or_text).

    Uses urllib because that is what the rest of this project uses for
    network calls (data/news.py) and adding a dependency for one
    localhost request would be a poor trade on a machine with 7.9 GB
    of RAM.

    Every failure becomes a stated absence. Nothing raises out of here.
    """
    url = config.LOCAL_AI_HOST.rstrip("/") + path

    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            raw = reply.read().decode("utf-8", errors="replace")

    except urllib.error.HTTPError as error:
        return False, f"HTTP {error.code} from Ollama"

    except urllib.error.URLError as error:
        return False, f"cannot reach Ollama at {url}: {error.reason}"

    except TimeoutError:
        return False, f"Ollama did not answer within {timeout}s"

    except Exception as error:
        return False, f"{type(error).__name__}: {error}"

    try:
        return True, json.loads(raw)

    except Exception:
        return False, "Ollama returned something that is not JSON"


def status():
    """
    Is a local model reachable, and is the configured one present?

    Separate from commentary on purpose: the dashboard should be able
    to say "Ollama is running but qwen3:1.7b is not pulled" rather
    than the single undifferentiated "AI unavailable".
    """
    if not config.LOCAL_AI_ENABLED:
        return {
            "enabled": False,
            "available": False,
            "model": config.LOCAL_AI_MODEL,
            "reason": "LOCAL_AI_ENABLED is False. Local commentary is off.",
            "model_exists": None,
        }

    url = config.LOCAL_AI_HOST.rstrip("/") + "/api/tags"

    try:
        with urllib.request.urlopen(url, timeout=4) as reply:
            data = json.loads(reply.read().decode("utf-8", "replace"))

    except urllib.error.HTTPError as error:
        return {
            "enabled": True, "available": False,
            "model": config.LOCAL_AI_MODEL,
            "reason": f"Ollama answered HTTP {error.code} on /api/tags.",
            "model_exists": None,
        }

    except Exception as error:
        return {
            "enabled": True, "available": False,
            "model": config.LOCAL_AI_MODEL,
            "reason": (
                f"Cannot reach Ollama at {config.LOCAL_AI_HOST}. It may "
                f"not be installed or not running. ({error})"
            ),
            "model_exists": None,
        }

    names = []

    for entry in (data.get("models") or []):
        name = entry.get("name") or entry.get("model") or ""

        if name:
            names.append(name)

    wanted = config.LOCAL_AI_MODEL

    present = wanted in names or any(
        name.split(":")[0] == wanted.split(":")[0] for name in names
    )

    return {
        "enabled": True,
        "available": present,
        "model": wanted,
        "reason": (
            "" if present
            else f"Ollama is running but {wanted} is not pulled. "
                 f"Run: ollama pull {wanted}"
        ),
        "model_exists": present,
        "models_installed": names,
        "timeout_seconds": config.LOCAL_AI_TIMEOUT_SECONDS,
    }


# One call at a time. A second request while one is running is
# refused, not queued: a queue on a slow model is a backlog, and a
# backlog is how a commentary feature becomes the reason a scan is
# late.
_inflight = threading.Lock()


def commentary(analysis, timeout=None):
    """
    Ask the local model about one analysis.

    Returns the same dict shape whether or not the model answered.
    Never raises.
    """
    if not config.LOCAL_AI_ENABLED:
        return absent("LOCAL_AI_ENABLED is False. Local commentary is off.")

    if not analysis:
        return absent("No analysis to comment on.")

    timeout = timeout or config.LOCAL_AI_TIMEOUT_SECONDS

    if not _inflight.acquire(blocking=False):
        return absent(
            "A local model call is already running. Refused rather than "
            "queued, so a slow model cannot build a backlog."
        )

    started = time.time()

    try:
        return _ask(analysis, timeout, started)

    except Exception as error:
        # Belt and braces. The functions below are each written not to
        # raise, so reaching this means something unforeseen. It still
        # must not escape: an exception here would propagate into the
        # scan loop and stop a scan.
        return absent(
            f"{type(error).__name__} while asking the local model: {error}",
            latency_ms=int((time.time() - started) * 1000),
        )

    finally:
        _inflight.release()


def _ask(analysis, timeout, started):
    def elapsed():
        return int((time.time() - started) * 1000)

    ready = status()

    if not ready["available"]:
        return absent(
            ready["reason"],
            latency_ms=elapsed(),
            model_exists=ready.get("model_exists"),
        )

    payload = _build_payload(analysis)

    # The final redaction pass. The allowlist already excluded
    # credentials; this catches a field added later by an edit that did
    # not think about it.
    prompt = redact(json.dumps(payload, indent=1))

    body = {
        "model": config.LOCAL_AI_MODEL,
        "prompt": _SYSTEM + "\n\nMarket data:\n" + prompt,
        "stream": False,
        "format": "json",

        # Qwen3 reasons before it answers, and on a 90-token budget
        # it spends all of it reasoning and emits nothing at all.
        #
        # Measured on this machine, same prompt, same budget:
        #
        #     think unset, 200 tokens -> 27.9s, response length 0
        #     think=False,  90 tokens -> 10.5s, valid JSON, 341 chars
        #
        # The failure is silent and expensive: `done` comes back true,
        # `done_reason` is "length", and `response` is the empty
        # string. Nothing looks broken. The call simply costs the full
        # timeout and returns nothing, which is exactly the shape of
        # "the model is too slow on this hardware" and would send
        # someone looking at thread counts and token budgets instead.
        #
        # It was not a hardware problem. It was a missing flag.
        "think": False,

        # Hold the model resident after this request.
        #
        # Without this the feature is unreliable in a way that looks
        # like "the model is slow on this hardware" rather than "the
        # model was not there". Measured: cold ~28s (loads 1.27 GB
        # off disk), warm ~12s, timeout 20s. With Ollama's default
        # 5-minute keep-alive and an hourly commentary cadence, every
        # call is cold and roughly half of them time out.
        "keep_alive": config.LOCAL_AI_KEEP_ALIVE,

        "options": {
            "temperature": 0.3,
            "num_predict": config.LOCAL_AI_NUM_PREDICT,
            "num_thread": config.LOCAL_AI_NUM_THREADS,
        },
    }

    ok, response = _post("/api/generate", body, timeout)

    if not ok:
        return absent(
            f"{response}. Commentary skipped; the scan continues without it.",
            latency_ms=elapsed(),
        )

    text = (response or {}).get("response")

    if not isinstance(text, str) or not text.strip():
        return absent(
            "Ollama answered with no text. Commentary skipped.",
            latency_ms=elapsed(),
        )

    parsed = parse_commentary(text)

    if not parsed["parsed"]:
        return absent(
            f"The model's reply did not match the expected format "
            f"({parsed['reason']}). Commentary skipped rather than "
            f"guessed at.",
            latency_ms=elapsed(),
        )

    parsed["available"] = True
    parsed["latency_ms"] = elapsed()
    parsed["asked_at"] = started
    parsed["model_exists"] = True

    return parsed


# ============================================================
# PARSING
# ============================================================

_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL)


def parse_commentary(raw):
    """
    Turn a model reply into a commentary dict.

    Forgiving about form, strict about content. A model that wrapped
    its JSON in a fence, or wrote a sentence around it, still gets
    read. A model that produced something else does not get
    interpreted - `parsed` stays False and the caller is told the
    format was not followed, because presenting a guess as the
    model's stated opinion is how a commentary starts being believed.
    """
    def failed(reason):
        return {
            "available": False,
            "source": "local",
            "model": config.LOCAL_AI_MODEL,
            "reason": reason,
            "mood": "NEUTRAL",
            "market_read": "",
            "patterns": "",
            "risks": "",
            "parsed": False,
            "latency_ms": None,
            "asked_at": time.time(),
            "model_exists": None,
        }

    if not isinstance(raw, str) or not raw.strip():
        return failed("the model returned nothing")

    text = raw.strip()

    fence = _FENCE.search(text)

    if fence:
        text = fence.group(1)

    data = None

    for candidate in (text, text[:2000], text.split("\n\n")[0]):
        try:
            found = json.loads(candidate)

        except Exception:
            continue

        if isinstance(found, dict):
            data = found
            break

    if data is None:
        return failed("the reply was not JSON")

    def text_field(keys):
        """
        One field as text, whichever plausible name and shape it
        arrived under.

        A list is joined rather than discarded. The remote AI in this
        project learned the same lesson: gpt-oss-20b answered with an
        "issue" field and a long string where the verdict belonged, and
        the first parser here refused `concerns` outright because it
        was a list of strings rather than a string of concerns. The
        information was present and well formed. A small model asked
        for concerns will send a list roughly every time, so refusing
        one is refusing the usual case.
        """
        for key in keys:
            value = data.get(key)

            if isinstance(value, str) and value.strip():
                return value.strip()[:400]

            if isinstance(value, (list, tuple)):
                parts = [
                    item.strip()[:160] for item in value
                    if isinstance(item, str) and item.strip()
                ]

                if parts:
                    return "; ".join(parts)[:400]

                # A list of non-strings still carries something.
                if value:
                    return "; ".join(str(item)[:60] for item in value)[:400]

        return ""

    mood = str(data.get("mood", "")).upper().strip()

    if mood not in _MOODS:
        mood = "NEUTRAL"

    market_read = text_field(("market_read", "market", "market_conditions"))
    patterns = text_field(("patterns", "patterns_present", "setup"))
    risks = text_field(("risks", "risk", "concerns", "watch_for"))

    if not any((market_read, patterns, risks)):
        return failed(
            "the reply was JSON but carried none of the three fields"
        )

    return {
        "available": True,
        "source": "local",
        "model": config.LOCAL_AI_MODEL,
        "reason": "",
        "mood": mood,
        "market_read": market_read,
        "patterns": patterns,
        "risks": risks,
        "parsed": True,
        "raw_findings": data,
    }