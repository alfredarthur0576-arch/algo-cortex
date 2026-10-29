"""
MICRO_20 - entry point for the separate 20.00 USD paper book
============================================================

    python run_micro20.py

WHY A SECOND ENTRY POINT
------------------------
MICRO_20 is a 20.00 paper account fixed at 0.01 lots with a 10-pip
stop and a 25% ceiling on the risk of any one plan. It must not share
the live book's balance, governor or ledger, so it runs as its own
process with its own data root:

    data/micro20/paper_account.json     the account
    data/micro20/micro20_state.json     the profile's intent record
    data/micro20/algo_cortex.db         the ledger
    data/micro20/logs/                  governor, journals, audit
    http://127.0.0.1:8010               the dashboard

Every path below is set BEFORE `config` is imported, because config
resolves its roots at import and the governor binds its state file
then. `micro20.configure()` refuses to start if any root still points
at the live book, or if MT5_ENABLED / ALLOW_LIVE_ACCOUNT is on.

WHAT IT DOES NOT DO
-------------------
    No live order, no manual trade, no CLOSE ALL.
    Does not touch the live process, its account, its database or its
    explorer/experiment records.
    It boots DISARMED, exactly like run.py: arming is a separate,
    deliberate API call to THIS process on port 8010.

FIRST BOOT
----------
If there is no profile record yet, one is written for this data root
and the startup reconciliation is re-run. That is the only automatic
write this entry point performs; after it, the disk record and the
environment flag must agree or trading halts.
"""
import os
import socket
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

PROFILE = "MICRO_20"
ROOT = BASE_DIR / "data" / "micro20"
PORT = 8010

# Set before the first project import. A path captured at import cannot
# be redirected afterwards, and the whole point of this process is that
# none of these are the live ones.
ENV = {
    "ALGOCORTEX_PROFILE": PROFILE,
    "ALGOCORTEX_DATA_ROOT": str(ROOT),
    "ALGOCORTEX_DB_ROOT": str(ROOT),
    "ALGOCORTEX_DB_PATH": str(ROOT / "algo_cortex.db"),
    "ALGOCORTEX_LOG_DIR": str(ROOT / "logs"),
    "ALGOCORTEX_AUDIT_DIR": str(ROOT / "logs" / "orders"),
    "ALGOCORTEX_JOURNAL_DIR": str(ROOT / "logs" / "journal"),
    "ALGOCORTEX_CONTROL_DIR": str(ROOT / "logs" / "control"),
    "ALGOCORTEX_API_PORT": str(PORT),
}


def _port_free():
    """
    Is 127.0.0.1:8010 free?

    A second MICRO_20 on the same data root would be two processes
    writing one account. The port is also what the operator's dashboard
    points at, so this is a cheap, honest refusal rather than a traceback
    from `serve()` after the account has already been opened.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    try:
        probe.bind(("127.0.0.1", PORT))

    except OSError:
        return False

    finally:
        probe.close()

    return True


def _boot_profile():
    """
    Import the profile, recording its intent on a truly first boot.

    The import itself reconciles: no record plus the env flag is a
    disagreement, which halts. That is correct for a process started
    against an established book, and it is why the record is created
    here and the reconciliation then re-run - once.
    """
    import micro20

    if not os.path.exists(micro20.record_path()):
        print("First boot: recording the MICRO_20 intent in %s"
              % micro20.record_path())
        micro20.on()
        micro20.startup_reconcile()

    return micro20


def main():
    for name, value in ENV.items():
        os.environ[name] = value

    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "logs").mkdir(parents=True, exist_ok=True)

    import config

    if not _port_free():
        print()
        print("REFUSED: 127.0.0.1:%d is already in use." % PORT)
        print("Another MICRO_20 process is probably running against")
        print("this data root. Two processes must not share one")
        print("account. Stop the other one first.")
        print()
        return 1

    micro20 = _boot_profile()

    if micro20.halt_reason() or not micro20.active():
        print()
        print("MICRO_20 WILL NOT TRADE:")
        print("  %s" % (micro20.halt_reason()
                         or "profile is not applied (%s)"
                         % micro20.STARTUP_OUTCOME))
        print()
        print("Nothing was started. Fix the message above and retry.")
        print()
        return 1

    print()
    print("=" * 64)
    print("           MICRO_20 - separate paper book")
    print("=" * 64)
    print("  data root    %s" % config.DATA_DIR)
    print("  database     %s" % config.DATABASE_PATH)
    print("  logs         %s" % config.LOG_DIR)
    print("  balance      %.2f USD" % config.PAPER_STARTING_BALANCE)
    print("  size         %.2f lots, fixed" % config.FIXED_LOT_SIZE)
    print("  stop         %.0f pips, fixed" % micro20.stop_pips())
    print("  risk cap     %.0f%% of equity" % micro20.risk_cap_percent())
    print("  run label    %s" % micro20.run_label())
    print("  dashboard    http://127.0.0.1:%d" % config.API_PORT)
    print()
    print("  PAPER ONLY. MT5_ENABLED=%s  ALLOW_LIVE_ACCOUNT=%s"
          % (config.MT5_ENABLED, config.ALLOW_LIVE_ACCOUNT))
    print("  Boots disarmed. Arm this process explicitly on port %d."
          % PORT)
    print()

    import run

    return run.main()


if __name__ == "__main__":
    sys.exit(main())
