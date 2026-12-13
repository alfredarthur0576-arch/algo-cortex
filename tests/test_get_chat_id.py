"""
get_chat_id tool proofs: prints chat ids only, token never
appears in output (including on transport failure).

Run: python tests/test_get_chat_id.py
"""

import io
import os
import sys
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import get_chat_id

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


payload = {"ok": True, "result": [
    {"update_id": 1, "message": {"chat": {"id": 357800001}}},
    {"update_id": 2, "message": {"chat": {"id": 357800001}}},
    {"update_id": 3, "channel_post": {"chat": {"id": -100123}}},
    {"update_id": 4, "edited_message": {"chat": {"id": 999}}},
]}
ids = get_chat_id.chat_ids_from_payload(payload)
check("ids extracted, deduped, sorted (message+channel_post)",
      ids == [-100123, 357800001], str(ids))

seen_urls = []


def fake_opener(url):
    seen_urls.append(url)
    return payload


ids2 = get_chat_id.fetch_chat_ids("SECRETTOKEN", opener=fake_opener)
check("fetch uses bot URL internally",
      seen_urls and "SECRETTOKEN" in seen_urls[0] and ids2 == ids)

# main() with a token present but transport failing: output must
# be generic and must never contain the token.
import core.alerts as alerts_mod

original_creds = alerts_mod.telegram_credentials


def boom_opener(url):
    raise RuntimeError("failed for %s" % url)


# Monkeypatch fetch to boom through the real main() path.
real_fetch = get_chat_id.fetch_chat_ids
get_chat_id.fetch_chat_ids = lambda token, opener=None: (
    _ for _ in ()).throw(RuntimeError("url had SECRETTOKEN"))
alerts_mod.telegram_credentials = lambda: ("SECRETTOKEN", "")
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        rc = get_chat_id.main([])
finally:
    get_chat_id.fetch_chat_ids = real_fetch
    alerts_mod.telegram_credentials = original_creds
out = buf.getvalue()
check("main failure output is generic, token never printed",
      rc == 1 and "SECRETTOKEN" not in out and "getUpdates failed" in out,
      out)

# main() with fake transport succeeding: only ids printed.
get_chat_id.fetch_chat_ids = lambda token, opener=None: (
    _ for _ in ()).throw(RuntimeError("unused"))
alerts_mod.telegram_credentials = lambda: ("SECRETTOKEN", "")
get_chat_id.fetch_chat_ids = (
    lambda token, opener=None: fetch_ids_for_main())
buf = io.StringIO()


def fetch_ids_for_main():
    return [-100123, 357800001]


try:
    with redirect_stdout(buf):
        rc = get_chat_id.main([])
finally:
    get_chat_id.fetch_chat_ids = real_fetch
    alerts_mod.telegram_credentials = original_creds
out = buf.getvalue()
check("main success prints ids only",
      rc == 0 and "357800001" in out and "-100123" in out
      and "SECRETTOKEN" not in out, out)

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
