"""
Execution layer
===============

The one interface a trade goes through, regardless of where it
lands.

Why an abstraction at all
-------------------------
The alternative is a `if live: ... else: ...` in the middle of the
order path, and branches like that are where trading systems lose
money quietly. A protocol instead means the paper broker and the MT5
broker are interchangeable, which buys one specific thing that
matters more than tidiness:

demo validation is only worth anything if it exercises the same code
real money will use. If demo runs down a different path, passing
weeks of demo tells you nothing about the real path. Here the
dashboard, the risk checks, the validation and the position table are
identical either way. Only the final few lines differ.

Two implementations:

  paper_backend.py   simulated, virtual money, always available
  mt5_backend.py     real orders to a MetaTrader 5 demo account

Nothing in this package can reach a live account. That is enforced
structurally in mt5_account rather than by convention; see there for
why it is built that way.
"""

from execution.contract import (
    OrderRequest,
    OrderResult,
    ExecutionBackend,
    ExecutionError,
)

__all__ = [
    "OrderRequest",
    "OrderResult",
    "ExecutionBackend",
    "ExecutionError",
]