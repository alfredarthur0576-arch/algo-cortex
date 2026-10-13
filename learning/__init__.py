"""
Learning package.

Turns closed-trade outcomes into behaviour changes.

Two mechanisms, deliberately kept separate:

  patterns.py   which patterns are worth trading on this instrument,
                weighted by what actually happened rather than what
                a book says should happen
  regime.py     whether the market is trending or ranging, because one
                rule set applied to both suits neither

Neither retrains a model. Both change what the bot decides to do
next, which is the only kind of learning that survives contact with
a live market.
"""

from learning import patterns
from learning import regime

__all__ = ["patterns", "regime"]