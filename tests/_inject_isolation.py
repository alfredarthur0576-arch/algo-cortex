"""
Insert TEST ISOLATION into test suites that touch real state.

Uses tokenize to find the first top-level IMPORT, so the block cannot
land inside a docstring, a multi-line string or a bare expression. The
first attempt used a regex and broke 20 suites by inserting into the
middle of string literals; this finds the real boundary.

Idempotent: a file already carrying the marker is skipped.

Run with:  python tests/_inject_isolation.py [file ...]
"""
import io
import os
import sys
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")

MARKER = "_isolation.isolate()"

BLOCK = '''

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
'''


def insertion_line(source):
    """1-based line to insert before, or None if there is nothing to do."""
    if MARKER in source:
        return None

    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None

    for token in tokens:
        # The first top-level import, ignoring anything inside the
        # module docstring or a header comment.
        if token.type == tokenize.NAME and token.string == "import":
            if token.start[1] == 1:
                return token.start[0]
            return token.start[0]
        if token.type == tokenize.NAME and token.string == "from":
            return token.start[0]

    return None


def inject(path):
    with open(path, encoding="utf-8-sig") as handle:
        source = handle.read()

    line = insertion_line(source)
    if line is None:
        return "skip"

    lines = source.splitlines()
    block = BLOCK.strip("\n").split("\n")
    lines[line - 1:line - 1] = block
    updated = "\n".join(lines) + "\n"

    # Never leave a file we have just broken.
    import ast
    try:
        ast.parse(updated)
    except SyntaxError as error:
        return "REFUSED (%s)" % error

    with open(path, "w", encoding="utf-8") as handle:
        handle.write(updated)
    return "injected"


def main():
    targets = sys.argv[1:]
    if not targets:
        targets = sorted(
            name for name in os.listdir(TESTS)
            if name.startswith("test_") and name.endswith(".py")
        )

    counts = {}
    for name in targets:
        path = os.path.join(TESTS, name)
        if not os.path.exists(path):
            continue
        result = inject(path)
        counts[result] = counts.get(result, 0) + 1
        if result.startswith("REFUSED"):
            print("  %-40s %s" % (name, result))

    print()
    for result, count in sorted(counts.items()):
        print("  %-12s %d" % (result, count))
    return 0


if __name__ == "__main__":
    sys.exit(main())