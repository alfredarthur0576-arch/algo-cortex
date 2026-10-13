"""
Start the API/dashboard only, with the scanner NOT started.

Read-only observation aid. This exists because server.serve() is
perfectly happy on its own and still returns errors on the endpoints
that matter:

    /api/health and /api/overview read scanner._ranking, which is set
    by scan_once(). Nothing sets it unless the scanner has run, so a
    dashboard served on its own 500s on the two pages most worth
    looking at.

So there are two ways to bring the dashboard up, and they are not
equivalent:

    python run.py
        discover providers, open the database, start the scanner,
        then serve. This is the real application and the only way to
        get a populated dashboard. It also starts the scan loop,
        which is what makes _ranking exist.

    python serve_only.py   (this file)
        serve() with no scanner. Read-only. Correct for inspecting the
        API surface and for test_manual.py, which only exercises
        /api/manual/order and /api/manual and neither of which
        depends on the scan loop.

What this deliberately does NOT do:

    - start the scanner, so no scan loop and no _ranking
    - touch autopilot, which stays off
    - place, modify or close any order
    - enable live trading

test_manual.py posts to /api/manual/order expecting refusals, and
config.TRADING_ENABLED is what produces them. The assertions are that
the order is REFUSED. That is the intended outcome and starting this
does not weaken it.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

sys.path.insert(0, str(ROOT))

import config


def main():
    print()
    print("=" * 64)
    print("  Dashboard only - scanner NOT started, autopilot OFF")
    print("=" * 64)
    print()
    print(f"  Dashboard   http://{config.API_HOST}:{config.API_PORT}")
    print(f"  MT5_ENABLED       {config.MT5_ENABLED}")
    print(f"  DRY_RUN           {config.DRY_RUN}")
    print(f"  TRADING_ENABLED   {config.TRADING_ENABLED}")

    try:
        from providers.platform_gate import may_submit_live_order

        allowed, reason = may_submit_live_order()[0], ""

        print(f"  may_submit_live_order  {allowed}")
    except Exception as error:
        print(f"  may_submit_live_order  could not be read ({error})")

    print()
    print("  Note: /api/health and /api/overview read scanner._ranking,")
    print("  which only exists once a scan has run. Those two will report")
    print("  an error here. Use run.py for a populated dashboard.")
    print()

    from server import serve

    serve()


if __name__ == "__main__":
    main()