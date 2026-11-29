"""no_coverage: in-scope statements that no test executes, one finding per function.

A function's untested lines are reported together (with the exact line numbers), so one function
never turns into a long list of tiny findings. Severity: medium when 3+ of its changed statements
are untested, low otherwise. Test files are skipped.
Only statements inside functions count: module-level lines run at import, outside any test context.
"""
import ast
import tokenize
from pathlib import Path

from greenline.models import Context, Finding
from greenline.mutator.arid import is_test_file  # noqa: F401  (also used by crap, empty_tests)
from greenline.report import finding_id

# nested def/class are NOT recursed into: function_statements() visits them as their own functions
_COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar,
             ast.Match)
_MEDIUM_MIN_STATEMENTS = 3


def parse(worktree: Path, file: str) -> tuple[str, ast.Module] | None:
    try:
        with tokenize.open(worktree / file) as stream:
            text = stream.read()
        return text, ast.parse(text)
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None  # unreadable or not valid Python: nothing we can say about its lines


def _is_docstring(stmt: ast.stmt, body: list[ast.stmt]) -> bool:
    return (stmt is body[0] and isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str))


def _statement_lines(body: list[ast.stmt], out: set[int]) -> None:
    for stmt in body:
        if _is_docstring(stmt, body):
            continue
        out.add(stmt.lineno)  # compound statements count by their header line
        if isinstance(stmt, _COMPOUND):
            for field in ("body", "orelse", "finalbody"):
                _statement_lines(getattr(stmt, field, []) or [], out)
            for handler in getattr(stmt, "handlers", []):
                _statement_lines(handler.body, out)
            for case in getattr(stmt, "cases", []):
                _statement_lines(case.body, out)


def function_statements(tree: ast.Module) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, set[int]]]:
    """Every function (also methods and nested ones) with the lines of the statements in its body."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            lines: set[int] = set()
            _statement_lines(node.body, lines)
            out.append((node, lines))
    return sorted(out, key=lambda item: item[0].lineno)


def _ranges(lines: set[int], covered: set[int], executable: list[int]) -> list[list[int]]:
    """Split uncovered lines wherever a covered statement sits between them."""
    groups: list[list[int]] = []
    for line in executable:
        if line in covered:
            if groups and groups[-1]:
                groups.append([])
        elif line in lines:
            if not groups:
                groups.append([])
            groups[-1].append(line)
    return [g for g in groups if g]


def detect(ctx: Context) -> list[Finding]:
    findings = []
    for patch in ctx.patches:
        cov = ctx.coverage.get(patch.name, {})
        for file, changed in sorted(patch.changed.items()):
            parsed = None if is_test_file(file) else parse(patch.worktree, file)
            if parsed is None:
                continue
            text, tree = parsed
            covered = set(cov.get(file, {}))
            src = text.splitlines()
            scope = set(changed)
            for func, stmts in function_statements(tree):
                groups = _ranges(scope, covered, sorted(stmts))
                if not groups:
                    continue
                count = sum(len(g) for g in groups)
                spans = ", ".join(str(g[0]) if g[0] == g[-1] else f"{g[0]}-{g[-1]}" for g in groups)
                start, end = groups[0][0], groups[-1][-1]
                # Only the untested lines, with "..." where tested code sits between them.
                snippet = "\n    ...\n".join("\n".join(src[g[0] - 1:g[-1]]) for g in groups)
                findings.append(Finding(
                    id=finding_id("no_coverage", patch.name, file, (start, end), snippet),
                    patch=patch.name, check="no_coverage", file=file, lines=(start, end),
                    severity="medium" if count >= _MEDIUM_MIN_STATEMENTS else "low",
                    why=f"{count} statement(s) in {func.name}() run in no test (lines {spans})",
                    snippet=snippet))
    return findings
