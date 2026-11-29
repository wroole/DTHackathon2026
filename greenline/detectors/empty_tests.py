"""empty_tests: tests that cannot fail (BACKEND_AGENT_GUIDE §6). Only changed test functions are checked.

Flags, with severity:
- high:   `except: pass` / `except Exception: pass` inside the test (it swallows the failure)
- medium: no assertion at all (no assert, pytest.raises/fail, self.assert*, mock.assert_*)
- medium: only trivial assertions: `assert True`, a constant, `assert x is not None`, `assert a == a`
"""
import ast
from bisect import bisect_left

from greenline.detectors.no_coverage import is_test_file, parse
from greenline.models import Context, Finding
from greenline.report import finding_id


def _is_trivial(node: ast.Assert) -> bool:
    test = node.test
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        right = test.comparators[0]
        if isinstance(test.ops[0], ast.IsNot) and isinstance(right, ast.Constant) and right.value is None:
            return True
        return ast.dump(test.left) == ast.dump(right)  # comparing a thing (e.g. a mock) to itself
    return False


def _is_assert_call(node: ast.Call) -> bool:
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
    return name.startswith("assert") or name in {"raises", "fail", "warns"}


def _swallows(handler: ast.ExceptHandler) -> bool:
    broad = handler.type is None or (isinstance(handler.type, ast.Name)
                                      and handler.type.id in {"Exception", "BaseException"})
    return broad and all(isinstance(s, ast.Pass) for s in handler.body)


def _problem(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, str] | None:
    """(severity, why) or None if the test can fail."""
    nodes = list(ast.walk(func))
    if any(isinstance(n, ast.ExceptHandler) and _swallows(n) for n in nodes):
        return "high", f"{func.name}() swallows failures with a broad `except: pass`"
    asserts = [n for n in nodes if isinstance(n, ast.Assert)]
    calls = [n for n in nodes if isinstance(n, ast.Call) and _is_assert_call(n)]
    if not asserts and not calls:
        return "medium", f"{func.name}() has no assertion: it passes whatever the code does"
    if not calls and all(_is_trivial(a) for a in asserts):
        return "medium", f"{func.name}() only has trivial assertions (always true or `is not None`)"
    return None


def detect(ctx: Context) -> list[Finding]:
    findings = []
    for patch in ctx.patches:
        for file, changed in sorted(patch.changed.items()):
            parsed = parse(patch.worktree, file) if is_test_file(file) else None
            if parsed is None:
                continue
            text, tree = parsed
            src = text.splitlines()
            scope = sorted(changed)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                        and node.name.startswith("test")):
                    continue
                span = (node.lineno, node.end_lineno or node.lineno)
                i = bisect_left(scope, span[0])
                if i == len(scope) or scope[i] > span[1]:
                    continue
                problem = _problem(node)
                if problem is None:
                    continue
                snippet = "\n".join(src[span[0] - 1:span[1]])
                findings.append(Finding(
                    id=finding_id("empty_tests", patch.name, file, span, snippet),
                    patch=patch.name, check="empty_tests", severity=problem[0], file=file,
                    lines=span, why=problem[1], snippet=snippet))
    return findings
