"""
MiG - the dashboard's heartbeat and front door.

Three pieces, each with one job:

    mig.status   derive the heartbeat and read the latest verdict from a
                 snapshot the server already has in memory
    mig.chat     turn one message into one reply, with no I/O at all
    mig.actions  the only three effects the front door can have
                 (pause entries, resume entries, manual_order)

`mig.audit` writes the action log. Nothing here reads `data/` or `storage/`.
"""

from mig.actions import ALLOWED_ACTIONS
from mig.chat import Pending, respond
from mig.status import blocking_of, heartbeat, latest_verdict

__all__ = [
    "ALLOWED_ACTIONS",
    "Pending",
    "respond",
    "blocking_of",
    "heartbeat",
    "latest_verdict",
]
