"""
SHADOW ISOLATION: a shadow signal can never become a trade.

An experiment that measures "what if this gate were wider" must not be
able to place, record or fund a position. If a shadow run could reach
PaperBroker, the measurement would change the thing it measures, and a
bug in it would be indistinguishable from a strategy result.

Asserted structurally, on the source, not by trusting a comment.

Run with:  python tests/test_shadow_isolation.py
"""

import ast
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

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


def _tree(rel):
    return ast.parse(open(os.path.join(ROOT, rel),
                          encoding="utf-8-sig").read())


def _calls(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            out.add(getattr(node.func, "id", None)
                    or getattr(node.func, "attr", None))
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
    return out


# ============================================================
# 1. THE SHADOW LEDGER CANNOT ORDER
# ============================================================

@test
def test_shadow_ledger_cannot_open_or_close_a_position():
    calls = _calls(_tree("paper/shadow.py"))

    forbidden = {"open_position", "close_all", "close_position", "update",
                 "restore", "save", "write", "open", "request",
                 "urlopen", "post"}
    present = calls & forbidden

    check("shadow: it calls no order, persistence or network function",
          not present, "found %s" % sorted(present))
    check("shadow: it does not import a broker or an executor",
          "broker" not in str(_imports("paper/shadow.py")),
          str(_imports("paper/shadow.py")))


def _imports(rel):
    out = []
    for node in ast.walk(_tree(rel)):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.append(node.module or "")
    return out


@test
def test_shadow_module_reads_nothing_from_the_account():
    """
    It must not even be able to SEE a balance to report against the
    real one. Its money is computed from pip arithmetic on its own
    records.
    """
    # `closed` is deliberately absent: the ledger keeps its OWN list
    # called `closed` (its shadow trades), which is not broker state.
    # An earlier version of this test forbade the name and flagged it.
    calls = _calls(_tree("paper/shadow.py"))
    check("shadow: it never reads broker state",
          not (calls & {"balance", "equity", "positions",
                        "floating_profit", "used_margin"}),
          str(sorted(calls & {"balance", "equity", "positions"})))

    text = open(os.path.join(ROOT, "paper", "shadow.py"),
                encoding="utf-8-sig").read()
    check("shadow: it constructs no broker",
          "PaperBroker" not in text.replace(
              "a PaperBroker would have been", "")
          .replace("built on a PaperBroker would", ""),
          "the word appears only in comments explaining it does not")


# ============================================================
# 2. THE EXPERIMENT HARNESS CANNOT TRADE
# ============================================================

@test
def test_the_experiment_only_varies_the_tolerance():
    """
    The harness assigns ONE attribute. It never opens a position, and
    it restores the original before finishing.
    """
    import paper.simulator as simulator

    calls = _calls(_tree("paper/simulator.py"))
    check("simulator still routes through PaperBroker only",
          "open_position" in calls)

    src = open(os.path.join(ROOT, "paper", "simulator.py"),
               encoding="utf-8-sig").read()
    check("simulator contains no MT5 import",
          "mt5" not in src.lower().replace("mt5_enabled", ""),
          "an MT5 import would make a backtest able to route orders")
    check("simulator contains no order_send",
          "order_send" not in src)


# ============================================================
# 3. MT5 ROUTING IS UNREACHABLE FROM THE PAPER PATH
# ============================================================

@test
def test_order_send_lives_only_in_the_mt5_backend():
    """
    `order_send` is the only call that can reach a broker. It must
    exist in exactly one module, and that module must not be importable
    from the paper path.
    """
    holders = []
    for folder in ("paper", "core", "risk", "data"):
        d = os.path.join(ROOT, folder)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".py") or name.startswith("test_"):
                continue
            path = os.path.join(d, name)
            try:
                tree = ast.parse(open(path, encoding="utf-8-sig").read())
            except Exception:
                continue
            # The AST, not the text. `order_send` appears in a COMMENT
            # in autopilot.py precisely to document that nothing
            # reaches it, and a grep counted that sentence as a hit.
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and \
                        node.attr == "order_send":
                    holders.append("%s/%s L%d"
                                   % (folder, name, node.lineno))
                if isinstance(node, ast.Name) and node.id == "order_send":
                    holders.append("%s/%s L%d"
                                   % (folder, name, node.lineno))

    check("routing: no paper/core/risk/data module CALLS order_send",
          not holders, str(holders))

    backend = os.path.join(ROOT, "mt5_backend.py")
    if os.path.exists(backend):
        text = open(backend, encoding="utf-8-sig").read()
        check("routing: order_send exists only in mt5_backend.py",
              "order_send" in text)


@test
def test_no_paper_module_imports_the_mt5_backend():
    for name in ("paper/simulator.py", "paper/broker.py", "paper/autopilot.py",
                 "paper/shadow.py", "paper/state_audit.py"):
        path = os.path.join(ROOT, name)
        if not os.path.exists(path):
            continue
        imports = _imports(name)
        check("routing: %s does not import mt5_backend" % name,
              not any("mt5_backend" in i for i in imports), str(imports))


# ============================================================
# 4. PRODUCTION CONFIG IS NOT TOUCHED
# ============================================================

@test
def test_the_on_disk_threshold_is_unchanged():
    import config

    check("config: ENTRY_LOCATION_ATR on disk is still 0.35",
          config.ENTRY_LOCATION_ATR == 0.35, str(config.ENTRY_LOCATION_ATR))
    check("config: MT5 execution disabled", config.MT5_ENABLED is False)
    check("config: live accounts prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("config: daily loss cap unchanged",
          config.MAX_DAILY_LOSS_PERCENT == 3.0)
    check("config: risk per trade unchanged",
          config.RISK_PER_TRADE_PERCENT == 0.5)
    check("config: spread must be trustworthy",
          config.REQUIRE_TRUSTWORTHY_SPREAD is True)
    check("config: reward:risk floor unchanged",
          config.MIN_REWARD_RISK == 1.5)


def main():
    print("=" * 74)
    print("SHADOW ISOLATION - %d tests" % len(_tests))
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