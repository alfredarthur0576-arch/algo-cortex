"""
The front door's entire vocabulary of effects.

Three actions exist. Pause/resume were the original two; manual_order
was added by owner instruction (2026-12-14) so a chat command can place
a demo order through the SAME manual gates as the dashboard panel —
the place callback is injected by the server and delegates to
core.manual.place_order_mt5. There is still no branch here that
reaches a broker, a config value, or a file directly: effects happen
only inside the injected callbacks, after a valid confirmation.

Everything else a person might type - close a trade by chat, force an
entry without parameters, change risk, turn MT5 on, edit a threshold,
run a backtest - is answered with words and changes nothing.
"""
ALLOWED_ACTIONS = ("pause_entries", "resume_entries", "manual_order")


def perform(action, pause, resume, place=None, params=None):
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

    if action == "manual_order":
        if place is None:
            return {
                "ok": False,
                "action": None,
                "result": None,
                "reason": (
                    "Refused: manual_order needs a place callback, "
                    "and none was wired by the caller. Nothing was "
                    "called."
                ),
            }
        try:
            result = place(params or {})
        except Exception as error:
            return {
                "ok": False,
                "action": action,
                "result": None,
                "reason": "Manual order placement failed: %s" % error,
            }
        return {"ok": True, "action": action, "result": result}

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
