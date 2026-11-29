"""crap: CRAP = CC^2 * (1 - cov)^3 + CC per changed function (Savoia & Evans 2007; BACKEND_AGENT_GUIDE §6).

CC = cyclomatic complexity (radon), cov = share of the function's statements that some test ran.
Severity: CRAP > 60 high, > 30 medium, otherwise no finding. Complex code that IS tested is fine.
Test files are skipped.
"""
from radon.complexity import cc_visit
from bisect import bisect_left

from greenline.detectors.no_coverage import function_statements, is_test_file, parse
from greenline.models import Context, Finding
from greenline.report import finding_id

HIGH_ABOVE = 60
MEDIUM_ABOVE = 30
# shortcut: no "was N on base" delta yet; needs a base worktree in Context, add when it's worth it


def crap_score(cc: int, coverage: float) -> float:
    return cc * cc * (1 - coverage) ** 3 + cc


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
            stmts = {(f.lineno, f.name): lines for f, lines in function_statements(tree)}
            scope = sorted(changed)
            for block in cc_visit(text):
                if type(block).__name__ == "Class":  # methods are listed as their own blocks
                    continue
                lines = stmts.get((block.lineno, block.name), set())
                i = bisect_left(scope, block.lineno)
                if not lines or i == len(scope) or scope[i] > block.endline:
                    continue
                share = len(lines & covered) / len(lines)
                score = crap_score(block.complexity, share)
                if score <= MEDIUM_ABOVE:
                    continue
                snippet = text.splitlines()[block.lineno - 1].strip()
                findings.append(Finding(
                    id=finding_id("crap", patch.name, file, (block.lineno, block.endline), snippet),
                    patch=patch.name, check="crap", file=file, lines=(block.lineno, block.endline),
                    severity="high" if score > HIGH_ABOVE else "medium",
                    why=(f"CRAP {round(score)} (CC {block.complexity}, coverage {round(share * 100)}%) "
                         f"in {block.name}(): complex and barely tested"),
                    snippet=snippet))
    return findings
