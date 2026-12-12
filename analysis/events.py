"""
Analysis events - what changed in the read, in plain events.

Pure detector: given one symbol's current analysis + view and the
previous snapshot's state for that symbol, return the events that
changed (grade change, structure break, pattern at a level) and
the new state. The server owns the ring buffer and the poll loop;
this module owns only the comparison, so it is testable without
the app running and adds no strategy logic of its own - every
event is derived from fields the analysis already produced.
"""


def _break_key(reading):
    if not isinstance(reading, dict):
        return None
    bos = reading.get("bos") or {}
    choch = reading.get("choch") or {}
    parts = []
    for label, event in (("BOS", bos), ("CHoCH", choch)):
        if event:
            parts.append((label, event.get("direction"),
                          event.get("level")))
    return tuple(parts) if parts else None


def _trigger_names(analysis):
    setup = ((analysis.get("timeframes") or {}).get("M15") or {})
    names = []
    for pattern in setup.get("trigger_patterns") or []:
        if isinstance(pattern, dict) and pattern.get("name"):
            names.append(str(pattern["name"]))
    return tuple(names)


def detect_events(canonical, analysis, view, previous):
    """
    Compare this snapshot against `previous` state for the symbol.

    Returns (events, new_state). Events are dicts with kind/detail
    (no timestamp - the server stamps receipt time, the bar time
    is carried in detail where the analysis provides it).
    """
    analysis = analysis or {}
    view = view or {}
    previous = previous or {}
    events = []

    grade = view.get("grade")
    bias = view.get("bias")
    if previous.get("grade") is not None and grade != previous.get("grade"):
        events.append({
            "canonical": canonical, "kind": "grade_change",
            "detail": f"grade {previous.get('grade')} -> {grade}",
        })

    if previous.get("bias") is not None and bias != previous.get("bias"):
        events.append({
            "canonical": canonical, "kind": "bias_change",
            "detail": f"bias {previous.get('bias')} -> {bias}",
        })

    structure = analysis.get("structure") or {}
    break_key = _break_key(structure)
    if break_key and break_key != previous.get("break_key"):
        for label, direction, level in break_key:
            events.append({
                "canonical": canonical, "kind": "structure_break",
                "detail": f"{label} {direction} at {level}",
            })

    components = ((view.get("confluence") or {}).get("components") or {})
    pattern_points = (components.get("pattern") or {}).get("points") or 0
    trigger_names = _trigger_names(analysis)
    if pattern_points >= 2 and trigger_names \
            and trigger_names != previous.get("trigger_names"):
        events.append({
            "canonical": canonical, "kind": "pattern_at_level",
            "detail": ", ".join(trigger_names),
        })

    new_state = {
        "grade": grade,
        "bias": bias,
        "break_key": break_key,
        "trigger_names": trigger_names,
    }
    return events, new_state
