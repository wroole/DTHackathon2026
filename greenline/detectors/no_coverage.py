"""no_coverage: changed lines that no test executes, grouped into ranges (BACKEND_AGENT_GUIDE §6).

Severity: medium for a range of 3+ statements, low otherwise. Test files are skipped.
Only statements inside functions count: module-level lines run at import, outside any test context.
"""
import ast
from pathlib import Path, PurePosixPath

from greenline.models import Context, Finding
from greenline.report import finding_id

# nested def/class are NOT recursed into: function_statements() visits them as their own functions
_COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar,
             ast.Match)
_MEDIUM_MIN_STATEMENTS = 3


def is_test_file(path: str) -> bool:
    p = PurePosixPath(path)
    return (p.name.startswith("test_") or p.name.endswith("_test.py") or p.name == "conftest.py"
            or "tests" in p.parts[:-1] or "test" in p.parts[:-1])


def parse(worktree: Path, file: str) -> tuple[str, ast.Module] | None:
    try:
        text = (worktree / file).read_text(encoding="utf-8")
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
            for func, stmts in function_statements(tree):
                for group in _ranges(set(changed), covered, sorted(stmts)):
                    start, end = group[0], group[-1]
                    snippet = "\n".join(src[start - 1:end])
                    findings.append(Finding(
                        id=finding_id("no_coverage", patch.name, file, (start, end), snippet),
                        patch=patch.name, check="no_coverage", file=file, lines=(start, end),
                        severity="medium" if len(group) >= _MEDIUM_MIN_STATEMENTS else "low",
                        why=f"{len(group)} changed statement(s) in {func.name}() run in no test",
                        snippet=snippet))
    return findings
