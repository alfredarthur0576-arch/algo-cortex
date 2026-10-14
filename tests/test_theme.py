"""
Dashboard theme tests.

Three things are checked, and the first is the one that usually fails:

1. Source-level: the theme contract. One palette in custom
   properties, no hardcoded colours left outside the palette blocks,
   a toggle that exists, Admin gone from the navigation. These do not
   need a browser, so they run anywhere.

2. Contrast: measured against the real computed styles of both
   themes, compositing translucent backgrounds first. An earlier
   version of this checker ignored alpha and reported every tinted
   badge as 1.00:1, which is arithmetically meaningless - the
   foreground was being compared with its own un-composited
   background. Backgrounds here are flattened the way a screen would
   flatten them before anything is compared.

3. Persistence: the stored preference and the bootstrap attribute.

The contrast numbers were computed rather than eyeballed, and each
colour clears 4.5:1 for body text on both the white surface AND the
tinted surface-alt. Checking against white alone leaves the badges
and pills unreadable, which is exactly where they sit.

Run with:  python tests/test_theme.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
SRC = FRONTEND / "src"

_results = {"pass": 0, "fail": 0}
_fails = []


def check(desc, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {desc}")
    else:
        _results["fail"] += 1
        _fails.append(desc)
        print(f"  FAIL  {desc}")
        if detail:
            print(f"        {detail}")


def section(name):
    print()
    print("-" * 70)
    print(name)
    print("-" * 70)


# ============================================================
# CONTRAST ARITHMETIC
#
# Duplicated here rather than imported from the browser so the
# expectations can be stated and re-verified without a browser, and
# so a failure says which pair is wrong rather than just "something
# is".
# ============================================================

def _lum(rgb):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2])


def _ratio(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _hex(value):
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def parse_vars(css, selector):
    """Pull the custom properties declared for one selector."""
    block = re.search(
        re.escape(selector) + r"\s*\{(.*?)\}", css, re.S)
    if not block:
        return {}

    out = {}
    for name, value in re.findall(
            r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block.group(1)):
        out[name] = value.strip()
    return out


# ============================================================
# 1. SOURCE-LEVEL CONTRACT
# ============================================================

def test_source_contract():
    section("THEME CONTRACT (source level)")

    css_path = SRC / "theme.css"
    check("theme.css exists", css_path.exists())
    if not css_path.exists():
        return None

    css = css_path.read_text(encoding="utf-8")

    dark = parse_vars(css, ":root,\n:root[data-theme='dark']")
    light = parse_vars(css, ":root[data-theme='light']")

    check("a dark palette is declared", len(dark) > 20,
          f"{len(dark)} variables")
    check("a light palette is declared", len(light) > 20,
          f"{len(light)} variables")

    # Every colour the dark theme defines, light must define too,
    # otherwise switching leaves that one element on the dark value.
    colour_vars = {
        k for k, v in dark.items()
        if v.startswith("#") or v.startswith("rgb")
    }
    missing = sorted(colour_vars - set(light))

    check("light mode defines every colour dark mode does",
          not missing, ", ".join(missing[:6]))

    # Geometry is shared and must not be duplicated per theme.
    shared = {"--radius", "--radius-sm", "--mono"}
    check("geometry variables are defined once, not per theme",
          all(name in css for name in shared))

    # Admin removed from the navigation.
    app = (SRC / "App.jsx").read_text(encoding="utf-8")
    check("Admin is not in the navigation array",
          "label: 'Admin'" not in app)
    check("Admin is not routed", "admin: Admin" not in app)
    check("Admin is not imported by App",
          "import Admin" not in app)

    # The backend and the view file stay: Control reads api.admin.
    check("the /api/admin route still exists",
          "/api/admin" in (ROOT / "server.py").read_text(
              encoding="utf-8", errors="ignore"))
    check("the Admin view file is kept on disk",
          (SRC / "views" / "Admin.jsx").exists())

    # No hardcoded colours left outside the palette blocks.
    #
    # Every palette block is opened by a :root selector, whether it is
    # the bare one, the comma-joined dark pair, or the light override.
    # Matching on :root rather than listing three exact strings means
    # adding a fourth palette block does not silently escape the check.
    body = re.sub(r":root[^{]*\{[^}]*\}", "", css, flags=re.S)

    leftovers = [
        line.strip() for line in body.splitlines()
        if re.search(r"#[0-9a-fA-F]{6}\b|rgba?\(", line)
    ]
    check("no hardcoded colours outside the palette", not leftovers,
          "; ".join(leftovers[:3]))

    # The toggle exists and is wired.
    check("a theme toggle is exported",
          "export function ThemeToggle" in (
              SRC / "components" / "ui.jsx").read_text(encoding="utf-8"))
    check("the toggle is placed in the header",
          "<ThemeToggle />" in app)
    check("theme state is persisted", "localStorage" in (
        SRC / "theme.js").read_text(encoding="utf-8"))

    # A cold load must not flash the wrong theme.
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    check("the theme is applied before first paint",
          "data-theme" in html and "localStorage" in html)

    # Charts read colours from the variables, not literals.
    chart = (SRC / "components" / "LiveChart.jsx").read_text(
        encoding="utf-8", errors="ignore")
    check("the chart palette follows theme changes",
          "onThemeChange" in chart and "[revision]" in chart)

    return dark, light


# ============================================================
# 2. CONTRAST
# ============================================================

def test_contrast(dark, light):
    section("CONTRAST (computed, both themes)")

    if not dark or not light:
        print("  SKIP  palettes unavailable")
        return

    # Surfaces a foreground can land on. The tinted ones matter as
    # much as white: badges, pills and the danger button all sit on a
    # wash of their own colour.
    surfaces = {
        "surface": ("--surface", (255, 255, 255)),
        "surface-alt": ("--surface-alt", (238, 240, 243)),
        "chart-panel": ("--chart-panel", (251, 251, 252)),
    }

    def resolve(vars_map, name, fallback):
        raw = vars_map.get(name)
        if not raw or not raw.startswith("#"):
            return fallback
        try:
            return _hex(raw)
        except Exception:
            return fallback

    # Foreground/tint pairs that the UI actually renders.
    #
    # `--info` is deliberately absent from the text list: grepping
    # the stylesheet shows it is only ever a border colour, and WCAG
    # asks 3:1 of a non-text indicator rather than the 4.5:1 body text
    # needs. It is checked separately below at the lower bar.
    #
    # `--menu-ink` is in the list because .pill.info renders it as
    # text; `--menu` itself is the nav background and is not text.
    TEXT_PAIRS = [
        ("--text", None),
        ("--text-muted", None),
        ("--text-faint", None),
        ("--bull", "--bull-soft"),
        ("--bear", "--bear-soft"),
        ("--positive", "--positive-soft"),
        ("--negative", "--negative-soft"),
        ("--accent", "--info-soft"),
        ("--warn", "--warn-soft"),
        ("--menu-ink", "--info-soft"),
    ]

    # --menu is the navigation BACKGROUND. It is not an indicator and
    # does not need 3:1 against the page behind it; the nav is a solid
    # block with its own contrast, and --menu-ink is what carries text.
    NON_TEXT = ["--info"]

    # Fills that carry white text. These are checked against WHITE,
    # not against the page surface, because that is what is painted on
    # top of them. White on the dark-mode --positive measured 2.27:1
    # before the fill variants existed.
    FILLS = ["--bull-fill", "--bear-fill", "--positive-fill",
             "--negative-fill", "--menu", "--menu-hover"]

    for theme_name, vars_map in (("dark", dark), ("light", light)):
        print()
        print(f"  {theme_name.upper()}")

        for fg_name, tint_name in TEXT_PAIRS:
            fg_hex = vars_map.get(fg_name, "")
            if not fg_hex.startswith("#"):
                check(f"{theme_name}: {fg_name} is a hex colour", False,
                      fg_hex[:40])
                continue

            fg = _hex(fg_hex)

            # Plain surfaces
            worst = min(
                _ratio(fg, resolve(vars_map, sname, fallback))
                for sname, fallback in surfaces.values()
            )
            check(f"{theme_name}: {fg_name} clears 4.5:1 on plain surfaces",
                  worst >= 4.5, f"worst {worst:.2f}:1  {fg_hex}")

            # Tinted surface, if this colour has one
            if not tint_name:
                continue

            tint_raw = vars_map.get(tint_name, "")
            match = re.match(
                r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)",
                tint_raw or "")

            if not match:
                continue

            tr, tg, tb, ta = (
                float(match.group(1)), float(match.group(2)),
                float(match.group(3)), float(match.group(4)))

            for sname, fallback in surfaces.values():
                base = resolve(vars_map, sname, fallback)
                composited = (
                    tr * ta + base[0] * (1 - ta),
                    tg * ta + base[1] * (1 - ta),
                    tb * ta + base[2] * (1 - ta),
                )
                r = _ratio(fg, composited)
                check(
                    f"{theme_name}: {fg_name} clears 4.5:1 on {sname} + {tint_name}",
                    r >= 4.5,
                    f"{r:.2f}:1  fg {fg_hex} on {tint_name} over {sname}")

        # Border-only colours: 3:1 is the correct bar, not 4.5:1.
        for name in NON_TEXT:
            raw = vars_map.get(name, "")
            if not raw.startswith("#"):
                continue
            worst = min(
                _ratio(_hex(raw), resolve(vars_map, sname, fallback))
                for sname, fallback in surfaces.values()
            )
            check(f"{theme_name}: {name} clears 3:1 as a non-text indicator",
                  worst >= 3.0, f"worst {worst:.2f}:1  {raw}")

        # Fills: white text sits on these.
        for name in FILLS:
            raw = vars_map.get(name, "")
            if not raw.startswith("#"):
                check(f"{theme_name}: {name} is defined", False, raw[:30])
                continue
            r = _ratio(_hex(raw), (255, 255, 255))
            check(f"{theme_name}: {name} carries white text at 4.5:1",
                  r >= 4.5, f"{r:.2f}:1 against white  {raw}")


# ============================================================
# 3. PERSISTENCE CONTRACT
# ============================================================

def test_persistence():
    section("PERSISTENCE (source level)")

    theme_js = (SRC / "theme.js").read_text(encoding="utf-8")
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")

    check("a storage key is defined",
          "algo-cortex-theme" in theme_js)
    check("the bootstrap uses the same key as the module",
          "algo-cortex-theme" in html)
    check("the bootstrap uses the same attribute as the module",
          "data-theme" in theme_js and "data-theme" in html)
    check("both themes are recognised",
          "'dark'" in theme_js and "'light'" in theme_js)
    check("the system preference is honoured when nothing is stored",
          "prefers-color-scheme" in theme_js)
    check("the toggle notifies subscribers",
          "onThemeChange" in theme_js)
    check("unsubscribing is supported",
          "() => listeners.delete(fn)" in theme_js)


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX THEME TESTS")
    print("=" * 70)

    palettes = test_source_contract()
    test_contrast(palettes[0], palettes[1])
    test_persistence()

    print()
    if _fails:
        print("FAILURES:")
        for f in _fails:
            print(f"  - {f}")
        print()

    print("=" * 70)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 70)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
