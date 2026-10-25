"""
The front door's entire vocabulary of effects.

Two actions exist. Not "two for now" - two, by design. This module is the
only place a chat decision becomes something that happens, so the list of
things the chat can do is one short tuple that a test can read and a
reviewer can check at a glance.

Everything else a person might type - open a trade, close one, force an
entry, change risk, turn MT5 on, edit a threshold, run a backtest - is
answered with words and changes nothing. There is no branch here that
reaches a broker, a config value, or a file.
"""
ALLOWED_ACTIONS = ("pause_entries", "resume_entries")


def perform(action, pause, resume):
    """
    Turn one allowed action into one effect.

    `pause` and `resume` are injected rather than imported, so this module
    has no knowledge of the engine at all. A caller that passes callbacks
    which do something else has changed the front door deliberately; the
    chat cannot.

    An unknown action is refused BEFORE either callback is touched. That
    ordering is the guarantee: a typo, a hostile message, or a future
    caller asking for "open_trade" cannot accidentally execute something
    on its way to being rejected.
    """
    if action == "pause_entries":
        return {"ok": True, "action": action, "result": pause()}

    if action == "resume_entries":
        return {"ok": True, "action": action, "result": resume()}

    return {
        "ok": False,
        "action": None,
        "result": None,
        "reason": (
            "Refused: %r is not one of the two actions this front door "
            "has (%s). Nothing was called."
            % (action, ", ".join(ALLOWED_ACTIONS))
        ),
    }
