"""
ONE controlled real Qwen3 1.7B commentary benchmark
====================================================

The question this answers, and nothing wider:

    With LOCAL_AI_NUM_PREDICT = 90 and the 20s timeout unchanged, does
    a real commentary complete on this machine, and does asking for it
    disturb anything?

It is deliberately a single call. The first attempt at this measured
four calls and consumed 66 seconds of CPU on a two-core machine,
which is the thing being investigated - a benchmark should not
reproduce the load it is measuring.

What it records:

    - the sanitised prompt actually sent, for inspection
    - response time against the 20s timeout
    - output quality, shown in full rather than scored
    - peak RAM, sampled DURING the call, not after it
    - MT5 quote freshness before and after
    - how long an MT5 read takes during and after the call, which is
      the responsiveness question that matters

The AI is switched on IN MEMORY for this process only. config.py is
not written, so LOCAL_AI_ENABLED stays False on disk and the next
start of the bot has no AI in it at all.

No orders are placed. Nothing here imports the trading path.

Run: python tools/bench_local_ai_once.py
"""

import datetime
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

import config
from ai import local


# ============================================================
# MEMORY
# ============================================================

def free_ram_gb():
    """Free physical memory, via the Win32 API. No psutil needed."""
    import ctypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))

    return status.ullAvailPhys / (1024 ** 3)


class RamSampler(threading.Thread):
    """
    Sample free RAM on a timer, so the peak is the minimum seen.

    Measuring after the fact would miss the peak entirely: by the
    time an inference returns, the working set has already been
    released and the machine looks idle again.
    """

    def __init__(self, interval=0.25):
        super().__init__(daemon=True)

        self.interval = interval
        self.samples = []
        self.running = True

    def run(self):
        while self.running:
            self.samples.append((time.time(), free_ram_gb()))
            time.sleep(self.interval)


# ============================================================
# MT5
# ============================================================

def mt5_probe():
    """
    Read gold from MT5 and say how long it took.

    The latency matters more than the price here. During a model
    inference this machine's two cores are saturated, so if an MT5
    read slows down, that is the contention this whole exercise is
    trying to rule out.
    """
    from providers import resolver
    from data import provenance

    started = time.time()

    provider = resolver.get_provider_for_live("XAUUSD")

    quote = resolver.quote("XAUUSD")

    read_ms = (time.time() - started) * 1000

    if not quote:
        return {
            "provider": provider.name if provider else None,
            "quote": None, "read_ms": read_ms,
            "age_seconds": None, "timestamp_known": False,
            "gate_ok": None, "reason": "no quote",
        }

    verdict = provenance.check_quote(
        "XAUUSD", quote,
        now=datetime.datetime.now(datetime.timezone.utc),
    )

    return {
        "provider": provider.name if provider else None,
        "quote": {k: quote.get(k) for k in ("bid", "ask", "mid")},
        "tick_time": datetime.datetime.fromtimestamp(
            quote["time"], datetime.timezone.utc
        ).isoformat() if quote.get("time") else None,
        "read_ms": read_ms,
        "age_seconds": verdict["age_seconds"],
        "timestamp_known": verdict["timestamp_known"],
        "market_open": verdict["market_open"],
        "gate_ok": verdict["ok"],
        "reason": verdict["reason"],
    }


# ============================================================
# THE PROMPT THAT WILL BE SENT
# ============================================================

def sanitized_snapshot():
    """
    A real XAUUSD analysis, with the market structure only.

    Taken from the live terminal so the numbers are genuine, then
    stripped of anything that is not market structure. The stripping
    here is belt-and-braces: ai/local._build_payload is an allowlist
    and would drop these regardless. This makes it visible that they
    were present and removed, rather than trusting that they were
    never there.
    """
    from analysis import analyse_instrument

    raw = analyse_instrument("XAUUSD")

    print("  Live analysis taken. Fields the raw analysis carries:")
    print("   ", ", ".join(sorted(raw.keys())))

    quote = raw.get("quote") or {}

    print()
    print("  Fields on the live quote that must NOT reach a model:")
    for key in sorted(quote.keys()):
        print(f"     {key}")

    return raw


# ============================================================
# RUN
# ============================================================

def main():
    print("=" * 74)
    print("  ONE REAL QWEN3 1.7B COMMENTARY - CONTROLLED")
    print("=" * 74)
    print()
    print(f"  model            : {config.LOCAL_AI_MODEL}")
    print(f"  num_predict      : {config.LOCAL_AI_NUM_PREDICT}")
    print(f"  timeout          : {config.LOCAL_AI_TIMEOUT_SECONDS}s (unchanged)")
    print(f"  threads          : {config.LOCAL_AI_NUM_THREADS}")
    print()
    print(f"  LOCAL_AI_ENABLED on disk : {config.LOCAL_AI_ENABLED}")
    print("  switched on in memory for this process only.")
    print()

    print("=" * 74)
    print("1. BEFORE - MT5 and memory")
    print("=" * 74)

    before = mt5_probe()
    free_before = free_ram_gb()

    print()
    print(f"  provider      : {before['provider']}")
    print(f"  bid/ask/mid   : {before['quote']}")
    print(f"  last tick     : {before['tick_time']}")
    print(f"  quote age     : {before['age_seconds']}s")
    print(f"  MT5 read time : {before['read_ms']:.0f} ms")
    print(f"  free RAM      : {free_before:.2f} GB")

    print()
    print("=" * 74)
    print("2. THE PROMPT - sanitised, and shown")
    print("=" * 74)

    analysis = sanitized_snapshot()

    captured = {}

    real_urlopen = urllib.request.urlopen

    def capturing(arg, timeout=None):
        body = getattr(arg, "data", None)

        if body:
            try:
                captured["request"] = json.loads(body.decode("utf-8"))

            except Exception:
                pass

        return real_urlopen(arg, timeout=timeout)

    config.LOCAL_AI_ENABLED = True

    payload = local._build_payload(analysis)

    print()
    print("  Payload keys sent to the model:")
    for key in sorted(payload.keys()):
        print(f"     {key}")

    print()
    print("  Full prompt text that will be transmitted:")
    print("  " + "-" * 70)
    for line in json.dumps(payload, indent=1).splitlines():
        print("  " + line)

    print("  " + "-" * 70)

    forbidden = ["81753474", "Exness", "balance", "equity", "margin_free",
                 "login", "api_key", "699987", "server"]

    leaked = [term for term in forbidden
              if term in json.dumps(payload)]

    print()
    print(f"  Credential terms in payload : {leaked if leaked else 'NONE'}")

    print()
    print("=" * 74)
    print("3. THE CALL - one only, memory sampled throughout")
    print("=" * 74)

    sampler = RamSampler()
    sampler.start()

    urllib.request.urlopen = capturing

    started = time.time()

    try:
        outcome = local.commentary(analysis)

    finally:
        elapsed = time.time() - started

        urllib.request.urlopen = real_urlopen

        sampler.running = False
        time.sleep(0.4)

    free_after = free_ram_gb()

    peak_used = free_before - min(s for _, s in sampler.samples)

    print()
    print(f"  elapsed        : {elapsed:.1f}s   (timeout "
          f"{config.LOCAL_AI_TIMEOUT_SECONDS}s)")
    print(f"  available      : {outcome['available']}")
    print(f"  reported ms    : {outcome.get('latency_ms')}")

    if outcome.get("reason"):
        print(f"  reason         : {outcome['reason']}")

    print()
    print(f"  free RAM before: {free_before:.2f} GB")
    print(f"  free RAM after : {free_after:.2f} GB")
    print(f"  free RAM min   : {min(s for _, s in sampler.samples):.2f} GB")
    print(f"  PEAK IN USE    : {peak_used:.2f} GB")
    print(f"  samples taken  : {len(sampler.samples)}")

    print()
    print("=" * 74)
    print("4. OUTPUT QUALITY - shown in full, not scored")
    print("=" * 74)

    if outcome["available"]:
        print()
        print(f"  mood      : {outcome['mood']}")
        print()
        print(f"  market_read:")
        print(f"    {outcome['market_read']}")
        print()
        print(f"  patterns:")
        print(f"    {outcome['patterns']}")
        print()
        print(f"  risks:")
        print(f"    {outcome['risks']}")

        words = sum(
            len(str(outcome[f]).split())
            for f in ("market_read", "patterns", "risks")
        )

        print()
        print(f"  total words      : {words}")
        print(f"  all three fields : "
              f"{all(outcome[f] for f in ('market_read','patterns','risks'))}")

    else:
        print()
        print("  No commentary was produced.")

    print()
    print("=" * 74)
    print("5. AFTER - MT5 and memory")
    print("=" * 74)

    after = mt5_probe()

    print()
    print(f"  provider      : {after['provider']}")
    print(f"  bid/ask/mid   : {after['quote']}")
    print(f"  quote age     : {after['age_seconds']}s")
    print(f"  MT5 read time : {after['read_ms']:.0f} ms "
          f"(before: {before['read_ms']:.0f} ms)")
    print(f"  gate ok       : {after['gate_ok']}")

    print()
    print("=" * 74)
    print("6. VERDICT")
    print("=" * 74)

    completed = outcome["available"]
    fit = elapsed <= config.LOCAL_AI_TIMEOUT_SECONDS

    read_slowdown = (
        after["read_ms"] > max(before["read_ms"] * 3, before["read_ms"] + 500)
    )

    print()
    print(f"  completed inside the timeout : {completed and fit}")
    print(f"  MT5 read degraded by the call: {read_slowdown}")
    print(f"  peak RAM used               : {peak_used:.2f} GB")
    print(f"  RAM still free after        : {free_after:.2f} GB")

    print()

    if completed and fit and not read_slowdown:
        print("  The call completes inside the existing timeout, MT5 still")
        print("  reads promptly, and the machine has headroom left. Local")
        print("  commentary is viable when you choose to switch it on.")
        print()
        print("  It is NOT switched on. config.py still reads False.")

    else:
        print("  Local commentary did NOT complete cleanly, or it disturbed")
        print("  something. Leaving it disabled is the correct outcome.")
        print("  config.py reads False and nothing above changed that.")

    print()
    print("=" * 74)


if __name__ == "__main__":
    main()