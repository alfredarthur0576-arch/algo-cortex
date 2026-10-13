"""
Audit config.py for values that active code no longer reads.

The question is not "is this name mentioned anywhere" but "does any
module that runs in production evaluate it". A name appearing only in
config.py, only in a comment, or only in tests is dead weight: it
reads like a live control, so somebody tunes it and nothing happens.

Tests are reported separately, not counted as usage - a test asserting a
dead value is pinning it, not using it.
"""
import ast
import os
import re
import sys
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)

CONFIG = Path("config.py")

source = CONFIG.read_text(encoding="utf-8-sig")
tree = ast.parse(source)

# Every module-level UPPER_CASE assignment is a config value.
names = []
for node in tree.body:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id.isupper():
                names.append(target.id)
    elif isinstance(node, ast.AnnAssign):
        if isinstance(node.target, ast.Name) and node.target.id.isupper():
            names.append(node.target.id)

# Where is each name mentioned, outside config.py?
app_files, test_files = [], []
for path in sorted(Path(".").rglob("*.py")):
    parts = set(path.parts)
    if any(p in {".git", "node_modules", "__pycache__", ".opencode",
                 "frontend", "venv", ".venv"} for p in parts):
        continue
    if path.name == "config.py":
        continue
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    is_test = "tests" in parts or path.name.startswith("test_")
    (test_files if is_test else app_files).append((path, text))

print("  config.py values: %d" % len(names))
print()

unused_app, unused_any = [], []

for name in names:
    pattern = re.compile(r"\b%s\b" % re.escape(name))
    in_app = [p for p, t in app_files if pattern.search(t)]
    in_test = [p for p, t in test_files if pattern.search(t)]

    if not in_app:
        unused_any.append((name, in_test))
        if not in_test:
            unused_app.append((name, []))

print("  === DEAD: referenced by no app code and no test ===")
for name, _ in unused_app:
    print("    %s" % name)
if not unused_app:
    print("    (none)")

print()
print("  === referenced by tests ONLY (tests are pinning, not using) ===")
for name, tests in unused_any:
    if not any(name == n for n, _ in unused_app):
        mods = ", ".join(sorted({p.stem for p in tests}))
        print("    %-38s %s" % (name, mods))
if not unused_any:
    print("    (none)")

print()
print("  === app-code references, for context ===")
for name, _ in unused_any:
    if any(name == n for n, _ in unused_app):
        continue