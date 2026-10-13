"""
Measure raw Ollama throughput, with no project code in the path.

Answers one question: is a 1.7B model on two CPU cores able to answer
inside the timeout this project set, and if not, how long does it
actually need? The answer decides whether the timeout is wrong or the
model is too big for this machine.

Read-only. Nothing here trades, and nothing here is imported by the
bot.
"""

import json
import sys
import time
import urllib.request

sys.path.insert(0, ".")

HOST = "http://127.0.0.1:11434"


def call(prompt, num_predict, num_thread=2, timeout=600):
    body = {
        "model": "qwen3:1.7b",
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.3,
            "num_predict": num_predict,
            "num_thread": num_thread,
        },
    }

    request = urllib.request.Request(
        HOST + "/api/generate",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    started = time.time()

    with urllib.request.urlopen(request, timeout=timeout) as reply:
        data = json.loads(reply.read().decode())

    elapsed = time.time() - started

    return elapsed, data


print("=" * 70)
print("RAW OLLAMA THROUGHPUT  (qwen3:1.7b, CPU only)")
print("=" * 70)

print()
print("1. SHORT ANSWER (40 tokens) - the floor for any prompt")
print("-" * 70)

elapsed, data = call(
    'Reply with JSON only: {"mood":"NEUTRAL","market_read":"x",'
    '"patterns":"y","risks":"z"}',
    40,
)

rate = data.get("eval_count", 0) / max(data.get("eval_duration", 1) / 1e9, 0.001)

print(f"   elapsed      : {elapsed:.1f}s")
print(f"   tokens       : {data.get('eval_count')}")
print(f"   tokens/sec   : {rate:.1f}")
print(f"   load_duration: {data.get('load_duration', 0)/1e9:.1f}s")
print(f"   prompt tokens: {data.get('prompt_eval_count')}")
print(f"   response     : {str(data.get('response'))[:90]}")

print()
print("2. FULL COMMENTARY (220 tokens) - the project's real setting")
print("-" * 70)

PROMPT = (
    "You are a cautious market commentator. Reply with JSON only, no "
    "other text, in exactly this form:\n"
    '{"mood": "CONFIDENT|CAUTIOUS|UNSURE|NEUTRAL", "market_read": "one '
    'or two sentences", "patterns": "one or two sentences", "risks": '
    '"one or two sentences"}\n\nMarket data:\n' + json.dumps({
        "instrument": "Gold",
        "engine_score": 3.3,
        "engine_bias": "BEARISH",
        "price": 4195.093,
        "spread_points": 50,
        "timeframes": {
            "M5": {"bias": "BEARISH", "score": 52.3, "atr": 2.01},
            "M15": {"bias": "NEUTRAL", "score": 50, "atr": 4.75},
            "H1": {"bias": "NEUTRAL", "score": 50, "atr": 12.73},
            "H4": {"bias": "NEUTRAL", "score": 50, "atr": 28.91},
        },
    })
)

for attempt in (1, 2):
    elapsed, data = call(PROMPT, 220)

    rate = data.get("eval_count", 0) / max(
        data.get("eval_duration", 1) / 1e9, 0.001)

    print(f"   attempt {attempt}: {elapsed:.1f}s  "
          f"{data.get('eval_count')} tokens  {rate:.1f} tok/s")

print()
print("3. DOES THE PROJECT'S 20s TIMEOUT FIT?")
print("-" * 70)

elapsed, data = call(PROMPT, 220)

verdict = "FITS" if elapsed <= 20 else "DOES NOT FIT"

print(f"   measured : {elapsed:.1f}s")
print(f"   limit    : 20s")
print(f"   verdict  : {verdict}")

if elapsed > 20:
    print()
    print("   The timeout is doing its job: it abandons the call and the")
    print("   scan continues. Raising it is a decision with a cost, and")
    print("   the cost is CPU time taken from MT5 on a 2-core machine.")

print()
print("4. HOW LONG WOULD IT TAKE TO ACTUALLY FINISH?")
print("-" * 70)

elapsed, data = call(PROMPT, 400)

print(f"   400 tokens: {elapsed:.1f}s "
      f"({data.get('eval_count')} tokens)")

print()
print("=" * 70)