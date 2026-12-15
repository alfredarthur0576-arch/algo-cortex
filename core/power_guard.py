"""Windows keep-awake + power-plan visibility (safeguards only).

While the route is armed the scanner thread holds
ES_CONTINUOUS | ES_SYSTEM_REQUIRED so idle sleep is deferred.
Lid close and manual sleep still override this by design.
This module never changes power settings; it only reads
them (powercfg) and reports risk plainly.
"""

import ctypes
import re
import subprocess
import threading

try:
    import win32api  # noqa: F401
except Exception:
    win32api = None

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_lock = threading.Lock()
_held = False
_kernel32 = None


def _k32():
    global _kernel32
    if _kernel32 is None:
        _kernel32 = ctypes.windll.kernel32
    return _kernel32


def set_thread_execution_state(flags):
    try:
        return int(_k32().SetThreadExecutionState(int(flags)))
    except Exception:
        return 0


def acquire():
    global _held
    if win32api is None and _kernel32 is None:
        try:
            _k32()
        except Exception:
            return False
    with _lock:
        if _held:
            return True
        result = set_thread_execution_state(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        _held = bool(result)
        return _held


def release():
    global _held
    with _lock:
        if not _held:
            return True
        result = set_thread_execution_state(ES_CONTINUOUS)
        _held = False
        return bool(result)


def is_held():
    return bool(_held)


def _run_powercfg(args):
    try:
        proc = subprocess.run(
            ["powercfg"] + list(args), capture_output=True,
            text=True, timeout=15)
        return (proc.stdout or "") + (proc.stderr or "")
    except Exception as error:
        return "powercfg unavailable: %s" % error


def _index_after(text, markers):
    for marker in markers:
        m = re.search(marker + r"[^0-9]*0x([0-9a-fA-F]+)", text)
        if m:
            return int(m.group(1), 16)
    return None


def read_power_plan():
    scheme_text = _run_powercfg(["/getactivescheme"])
    scheme_match = re.search(
        r"([0-9a-fA-F-]{36})\s*\(([^)]*)\)", scheme_text)
    scheme = scheme_match.group(2) if scheme_match else "unknown"
    sleep_text = _run_powercfg(
        ["/query", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"])
    lid_text = _run_powercfg(
        ["/query", "SCHEME_CURRENT", "SUB_BUTTONS"])
    if "LIDACTION" not in lid_text:
        # This build hides the lid setting in the subgroup dump;
        # fall back to the dedicated query (may still be empty).
        _lid_direct = _run_powercfg(
            ["/query", "SCHEME_CURRENT", "SUB_BUTTONS", "LIDACTION"])
        if "Current AC" in _lid_direct:
            lid_text = _lid_direct
    ac_sleep = _index_after(
        sleep_text, ["Current AC Power Setting Index"])
    lid_action = _index_after(
        lid_text, ["Current AC Power Setting Index"])
    lid_names = {0: "Sleep", 1: "Hibernate", 2: "Shut down",
                 3: "Do nothing"}
    warnings = []
    if ac_sleep not in (None, 0):
        warnings.append(
            "Idle sleep on AC is %ss (not Never). Set Sleep after "
            "to Never while plugged in."
            % ac_sleep)
    if lid_action in (0, 1):
        warnings.append(
            "Lid close on AC is %s. Set “When I close the lid” "
            "to Do nothing while MiG is armed."
            % lid_names.get(lid_action, lid_action))
    elif lid_action is None:
        warnings.append(
            "Lid-close action could not be read from powercfg "
            "on this build (setting hidden). Verify manually: "
            "Control Panel → Power Options → “Choose what "
            "closing the lid does” must be Do nothing while "
            "armed.")
    steps = (
        "Windows → Settings → System → Power & battery: set "
        "“Turn screen off after” and “Put my device to sleep "
        "after” (plugged in) to Never; then Control Panel → "
        "Power Options → “Choose what closing the lid does” → "
        "set “When I close the lid” (On battery / Plugged in) "
        "to Do nothing. Keep MiG plugged in. Note: closing "
        "the lid or choosing Sleep/Hibernate manually can "
        "still sleep/shut down the host even while keep-awake "
        "is held."
    )
    return {
        "scheme": scheme,
        "ac_sleep_seconds": ac_sleep,
        "lid_action_ac": lid_names.get(lid_action, lid_action),
        "lid_action_index_ac": lid_action,
        "warnings": warnings,
        "ok": not warnings,
        "steps": steps,
        "keep_awake_held": bool(_held),
        "note": (
            "Keep-awake (ES_SYSTEM_REQUIRED) prevents idle "
            "sleep only. Lid close and manual Sleep/Hibernate "
            "still override it."),
    }
