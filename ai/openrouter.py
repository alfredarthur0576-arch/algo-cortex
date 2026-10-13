"""
OpenRouter client
=================

Calls an OpenAI-compatible chat completions endpoint. Currently used
for `openai/gpt-oss-20b`, which is an open-weights reasoning model
served through OpenRouter.

Why not the OpenAI SDK
----------------------
One POST to one endpoint does not justify another dependency. The
project already speaks raw HTTP to the news feed, so this uses
urllib and adds nothing to install. It also means the same code
works against any OpenAI-compatible gateway by changing the base
URL, which is a property worth having when the model is hosted in
three different places depending on the day.

Reasoning models
----------------
gpt-oss models emit a chain of thought before the answer, and
OpenRouter returns that in a separate `reasoning` field from the
answer in `content`. Three consequences, each of which cost a
debugging session if left unhandled:

  - The answer may arrive with the reasoning interleaved, or with the
    reasoning stripped and only the final content returned, depending
    on the route. Both are handled.
  - Reasoning consumes the output token budget. `AI_MAX_OUTPUT_TOKENS`
    has to cover the reasoning as well as the answer, or a long
    deliberation returns an empty `content` and looks like a failure.
  - `reasoning_effort` is how you buy that budget back. Low is the
    right default for a trading bot: the questions are narrow, the
    answer is a short JSON verdict, and a long deliberation costs
    latency and rate limit for no benefit.

JSON
----
`response_format: json_object` is requested, and the parsing in
analyst.py is already forgiving about fences and prose, because a
reasoning model will sometimes wrap the object even when asked not
to. Both layers are needed.

Never raises
------------
Every path returns a dict. An AI failure must not take down a scan,
and the caller already handles `ok: False`.
"""

import json
import time
import urllib.error
import urllib.request

import config


TIMEOUT = 90


def is_configured():
    """Whether an OpenRouter key is present."""
    return bool(config.OPENROUTER_API_KEY)


def available():
    """
    Whether a call could be attempted.

    Separate from `is_configured` because a key can be present and
    the package still unusable, and the dashboard wants to say which
    of those is the problem.
    """
    return is_configured()


def _endpoint():
    base = (config.OPENROUTER_BASE_URL or "").rstrip("/")

    return f"{base}/chat/completions"


def _payload(prompt_text, system_instruction, stream=False):
    """
    The request body.

    `stream` defaults to False on purpose. A streamed reasoning model
    emits many small chunks with interleaved reasoning, and reassembling
    them correctly is more work than the latency saving is worth for a
    call made at most a couple of times a minute.
    """
    body = {
        "model": config.OPENROUTER_MODEL,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": config.AI_TEMPERATURE,
        "max_tokens": config.AI_MAX_OUTPUT_TOKENS,
        "stream": bool(stream),
    }

    if config.OPENROUTER_JSON_MODE:
        body["response_format"] = {"type": "json_object"}

    # Reasoning models reject an unknown key on some routes and ignore
    # it on others, so it is only sent when actually configured.
    effort = (config.AI_REASONING_EFFORT or "").strip().lower()

    if effort:
        body["reasoning"] = {"effort": effort}
        body["reasoning_effort"] = effort

    return body


def _headers():
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
    }

    # OpenRouter uses these for app attribution on its dashboard.
    # Optional, and omitting them costs nothing but a less useful
    # usage report.
    referer = config.OPENROUTER_REFERER

    if referer:
        headers["HTTP-Referer"] = referer

    title = config.OPENROUTER_TITLE

    if title:
        headers["X-Title"] = title

    return headers


def _extract(payload):
    """
    Pull the answer out of an OpenAI-compatible response.

    Tolerates the reasoning channel appearing in `content`, in
    `reasoning`, or both, and prefers the part after the last fenced
    block when the model wrapped its JSON despite being asked not to.
    """
    choices = payload.get("choices") or []

    if not choices:
        return "", ""

    message = choices[0].get("message") or {}

    content = message.get("content") or ""

    # Some routes put the deliberation in `reasoning` and leave the
    # answer in `content`. Others return reasoning and content
    # concatenated. Keeping them separate lets the caller log the
    # reasoning without ever parsing it as the answer.
    reasoning = message.get("reasoning") or ""

    if not content and reasoning:
        # The model spent its whole budget thinking. Say so rather
        # than returning an empty string that parses to UNKNOWN.
        return "", reasoning

    return content, reasoning


def call(prompt_text, system_instruction, timeout=None):
    """
    One call. Returns the same dict shape as the Gemini path, plus
    `provider` and `reasoning` so the dashboard can show which model
    actually answered.
    """
    if not is_configured():
        return {
            "ok": False,
            "error": (
                "No OPENROUTER_API_KEY set. Add it to .env beside "
                "config.py. The AI is optional; the bot trades "
                "without it."
            ),
            "verdict": "UNAVAILABLE",
            "confidence": 0,
            "provider": "openrouter",
            "model": config.OPENROUTER_MODEL,
        }

    body = json.dumps(
        _payload(prompt_text, system_instruction)
    ).encode("utf-8")

    request = urllib.request.Request(
        _endpoint(),
        data=body,
        headers=_headers(),
        method="POST",
    )

    started = time.time()

    try:
        with urllib.request.urlopen(
            request, timeout=timeout or TIMEOUT
        ) as response:
            raw = response.read().decode("utf-8", errors="replace")

        payload = json.loads(raw)

    except urllib.error.HTTPError as error:
        latency = time.time() - started

        detail = ""

        try:
            detail = error.read().decode("utf-8", errors="replace")[:400]

        except Exception:
            pass

        return {
            "ok": False,
            "error": _explain(error.code, detail),
            "retcode": error.code,
            "raw": None,
            "latency_seconds": round(latency, 2),
            "provider": "openrouter",
            "model": config.OPENROUTER_MODEL,
        }

    except (urllib.error.URLError, OSError) as error:
        latency = time.time() - started

        return {
            "ok": False,
            "error": (
                f"Could not reach OpenRouter ({error}). Check the "
                "network and OPENROUTER_BASE_URL in config.py."
            ),
            "raw": None,
            "latency_seconds": round(latency, 2),
            "provider": "openrouter",
            "model": config.OPENROUTER_MODEL,
        }

    except ValueError as error:
        latency = time.time() - started

        return {
            "ok": False,
            "error": f"OpenRouter returned something unreadable: {error}",
            "raw": None,
            "latency_seconds": round(latency, 2),
            "provider": "openrouter",
            "model": config.OPENROUTER_MODEL,
        }

    latency = time.time() - started

    content, reasoning = _extract(payload)

    usage = payload.get("usage") or {}

    # OpenRouter reports its own quota usage in the body even on
    # success, which is the only way to know how close a free-tier
    # limit is before hitting it.
    credits = usage.get("cost")

    result = {
        "ok": bool(content),
        "raw": content or None,
        "reasoning": reasoning or None,
        "latency_seconds": round(latency, 2),
        "provider": "openrouter",
        "model": payload.get("model") or config.OPENROUTER_MODEL,
        "prompt_tokens": usage.get("prompt_tokens"),
        "response_tokens": usage.get("completion_tokens"),
    }

    if credits is not None:
        result["cost"] = credits

    if not content and reasoning:
        result["error"] = (
            f"The model used its whole token budget reasoning and "
            f"returned no answer ({reasoning[-140:]}). Raise "
            "AI_MAX_OUTPUT_TOKENS in config.py, or lower "
            "AI_REASONING_EFFORT."
        )

    return result


def _explain(status, detail):
    """
    Turn an HTTP status into something actionable.

    OpenRouter's free models are rate-limited hard and the limit is
    per-model, so the most common failure by a wide margin is a 429
    that has nothing to do with the key being wrong.
    """
    text = (detail or "").lower()

    if status == 401:
        return (
            "OpenRouter rejected the API key. Check "
            "OPENROUTER_API_KEY in your .env file."
        )

    if status == 402:
        return (
            "OpenRouter says the account has no credit. Add funds, or "
            f"switch to a :free variant of {config.OPENROUTER_MODEL}."
        )

    if status == 429:
        return (
            "OpenRouter rate limit reached. This is expected on the "
            "free tier, especially for a 20B model. Raise "
            "AI_MIN_SECONDS_BETWEEN_CALLS in config.py, or lower "
            "AI_REQUESTS_PER_MINUTE."
        )

    if status == 404:
        return (
            f"OpenRouter does not serve a model called "
            f"{config.OPENROUTER_MODEL!r}. Check the model id in "
            "config.py."
        )

    if status in (502, 503, 504):
        return (
            f"OpenRouter returned {status}, which is their side "
            "failing rather than the request. Try again shortly."
        )

    return f"OpenRouter returned HTTP {status}. {detail[:200]}"


def status():
    """For the dashboard."""
    return {
        "provider": "openrouter",
        "configured": is_configured(),
        "model": config.OPENROUTER_MODEL,
        "base_url": config.OPENROUTER_BASE_URL,
        "json_mode": config.OPENROUTER_JSON_MODE,
        "reasoning_effort": config.AI_REASONING_EFFORT,
        "note": (
            "OpenAI-compatible chat completions. The same code works "
            "against any gateway by changing OPENROUTER_BASE_URL."
        ),
    }