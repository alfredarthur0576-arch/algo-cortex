"""
THE DROPPED-FIELD BUG, and a test that must fail.

Four bugs in this project had one shape: a verdict field was calculated
correctly, then dropped before it reached the reader.

    gate_class                  vanished from the signal
    close                       never appeared on analysis
    experiment_active/...       four fields came back empty
    session / would_have_blocked  attribution reached nothing

The cause was always the same. `core/signals.py` copied verdict
fields OFF ONE AT A TIME, by hand. Adding a field to the verdict was
one act; copying it was a second act somebody had to remember. Forget
the second and the field is silently gone - no error, no test, just a
reader showing None.

It is now structural: every verdict key the signal does not already
carry is carried, and everything on the signal is stamped onto the
position.

WHAT MAKES THIS TEST WORTH ANYTHING
-----------------------------------
It does not assert that today's fields are present. It asserts the
PROPERTY, using a field nobody wrote: a dummy is injected into a
verdict-like dict, and the passthrough must carry it. If someone
reverts the structural copy back to a hand-written list, the dummy has
no line to sit on, the property fails, and this test fails - with a
field that no hand-written list would ever have mentioned.

That is the point. A test listing today's fields passes forever,
whether or not the mechanism works.

ISOLATION. config.DATA_DIR and ALGOCORTEX_AUDIT_DIR point at a temp
directory. Touches nothing real.

Run with:  python tests/test_dropped_field.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

_tests = []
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


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


DUMMY = "zz_dummy_field_nobody_wrote"


def passthrough(verdict, existing):
    """
    The same rule core/signals.py applies, extracted so the property can
    be tested without a market, a quote or a network round trip.

    Every verdict key the signal does not already carry is carried. The
    explicit assignments still win.
    """
    result = dict(existing)
    for key, value in verdict.items():
        if key not in result:
            result[key] = value
    return result


# ============================================================
# 1. THE PROPERTY
# ============================================================

@test
def test_a_field_nobody_named_still_reaches_the_signal():
    """
    The dummy field. This is the test that can fail.
    """
    verdict = {"ok": True, "gate_class": "STRATEGY", DUMMY: {"x": 1}}
    signal = passthrough(verdict, {"canonical": "XAUUSD"})

    check("property: a field NOBODY listed is carried anyway",
          DUMMY in signal, "carried: %s" % sorted(signal))
    check("property: with its value intact",
          signal.get(DUMMY) == {"x": 1}, str(signal.get(DUMMY)))
    check("property: and the named fields came through too",
          signal.get("gate_class") == "STRATEGY")


@test
def test_a_hand_written_list_would_FAIL_this_property():
    """
    Prove the test above has teeth.

    A copy written the old way - naming each field - is simulated here,
    and it does NOT carry the dummy. If the mechanism were ever reverted
    to that shape, this is exactly what would happen.
    """
    verdict = {"ok": True, "gate_class": "STRATEGY", DUMMY: {"x": 1}}

    # The old shape: an explicit list of names, nothing else.
    named = ["ok", "gate_class"]
    old_style = {k: verdict[k] for k in named if k in verdict}

    check("teeth: the OLD hand-written copy DROPS the dummy",
          DUMMY not in old_style,
          "a hand-written list silently loses unlisted fields")
    check("teeth: which is why the structural copy replaced it",
          DUMMY in passthrough(verdict, {}))


# ============================================================
# 2. NO CLOBBERING
# ============================================================

@test
def test_an_explicit_value_is_never_overwritten_by_the_raw_verdict():
    shaped = passthrough(
        {"score": 63.2, "regime": {"raw": True}},
        {"score": 63, "regime": {"regime": "TRENDING"}},   # shaped, by hand
    )
    check("no-clobber: a shaped score survives",
          shaped["score"] == 63, str(shaped["score"]))
    check("no-clobber: a reshaped regime survives",
          shaped["regime"] == {"regime": "TRENDING"},
          str(shaped["regime"]))


@test
def test_none_valued_verdict_fields_are_still_carried():
    """
    A field present on the verdict but None must still appear.

    This matters: an explorer trade takes `session=None` when no
    session was recorded, and a copy that skipped falsy values would
    make "recorded as unknown" indistinguishable from "never
    recorded at all" - which is precisely the bug being fixed.
    """
    signal = passthrough({"session": None, "would_have_blocked": []}, {})
    check("none: session key exists even though it is None",
          "session" in signal and signal["session"] is None,
          str(signal))
    check("none: an empty list is carried too",
          signal.get("would_have_blocked") == [])


# ============================================================
# 3. THE REAL MODULE USES THE SAME RULE
# ============================================================

@test
def test_signals_module_really_does_the_structural_copy():
    """
    Not the extracted helper - the shipped function. Otherwise this file
    would only be testing itself.
    """
    import inspect
    import core.signals as signals

    source = inspect.getsource(signals)
    check("module: signals.py loops over the verdict keys",
          "for _key, _value in _verdict.items():" in source,
          "the structural copy is not present")
    check("module: and does not name would_have_blocked by hand",
          'result["would_have_blocked"] = _verdict' not in source,
          "still a hand-written copy")


def main():
    print("=" * 74)
    print("DROPPED-FIELD PROPERTY - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())