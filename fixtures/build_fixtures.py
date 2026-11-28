"""Generates every fixture JSON from the models. Run: python fixtures/build_fixtures.py

tests/test_fixtures.py checks that the committed files equal this output, so edit here, not the JSON.
"""
import hashlib
from pathlib import Path

from greenline.models import (
    ALL_CHECKS,
    AnalysisRequest,
    CodeContext,
    CounterexampleEv,
    Explanation,
    Finding,
    MutantEv,
    RelatedEv,
    Report,
)
from greenline.report import TOOL_VERSION, finalize, finding_id, placeholder_score

HERE = Path(__file__).resolve().parent
REFS = {"base": "1" * 40, "A": "a" * 40, "B": "b" * 40}
MODEL = "deepseek-v4.1-flash"


def _f(patch: str, check: str, severity: str, file: str, lines: tuple[int, int], why: str,
       snippet: str | None = None, **kw) -> Finding:
    fid = finding_id(check, patch, file, lines, snippet, tool=kw.get("tool") or "",
                     rule_id=kw.get("rule_id") or "")
    return Finding(id=fid, patch=patch, check=check, severity=severity, file=file, lines=lines,
                   why=why, snippet=snippet, **kw)


def _explained(f: Finding) -> Finding:
    text = f"AI, not verified: {f.why}. Check {f.file}:{f.lines[0]} against its other copies."
    ph = hashlib.sha256(f"explain|{f.id}".encode()).hexdigest()[:16]
    return f.model_copy(update={"explanation": Explanation(text=text, model=MODEL, prompt_hash=ph)})


def _report(findings: list[Finding], *, command: str = "compare", checks: list[str] | None = None,
            meta: dict | None = None, external_tools: list[str] | None = None) -> Report:
    checks_run = [c for c in ALL_CHECKS if checks is None or c in checks]
    patches = ["A", "B"] if command == "compare" else ["head"]
    refs = REFS if command == "compare" else {"base": REFS["base"], "head": REFS["B"]}
    own = [f for f in findings if f.source != "external"]
    scores = {p: placeholder_score([f for f in own if f.patch == p], checks_run) for p in patches}
    request = AnalysisRequest(repo=Path("."), refs=[refs[p] for p in patches], checks=checks,
                              explain=any(f.explanation for f in findings))
    return finalize(Report(
        tool_version=TOOL_VERSION, command=command, request=request, checks_run=checks_run,
        external_tools=external_tools or [], refs=refs, scores=scores, findings=findings,
        meta=meta or {"duration_s": {"worktree": 0.4, "coverage": 3.1, "mutation": 41.0}},
    ))


def mock_findings() -> list[Finding]:
    rule = "if order.total >= 100:\n    return \"courier\""
    return [
        _f("B", "duplication", "high", "dispatch/routes.py", (14, 22),
           "Rule 'total >= 100 -> courier' is repeated in 3 places", rule,
           evidence=[RelatedEv(file="dispatch/api.py", lines=(40, 48), snippet=rule),
                     RelatedEv(file="dispatch/jobs.py", lines=(7, 12))]),
        _f("B", "duplication", "medium", "dispatch/jobs.py", (7, 12),
           "Looks like the same delivery rule, written differently", source="llm",
           evidence=[RelatedEv(file="dispatch/routes.py", lines=(14, 22))]),
        _f("B", "change_sim", "high", "dispatch/routes.py", (15, 15),
           "Changing the threshold in one copy makes the paths disagree",
           evidence=[CounterexampleEv(
               input={"total": 150},
               outputs={"routes.py:create": "post", "api.py:handle": "courier"},
               change="100 -> 200 in routes.py:15 only")]),
        _f("B", "mutation", "high", "dispatch/routes.py", (15, 15),
           "Survived mutant: '>=' -> '>' and every test still passes", "if order.total >= 100:",
           context=CodeContext(start=12, lines=[  # the flagged line 15 with 3 lines before and after
               "def create(order):", '    """Pick the delivery for a new order."""',
               "    log.info(\"routing %s\", order.id)", "    if order.total >= 100:",
               '        return "courier"', '    return "post"', ""]),
           evidence=[MutantEv(
               mutant_id="m-0007",
               diff="--- a/dispatch/routes.py\n+++ b/dispatch/routes.py\n@@ -15 +15 @@\n"
                    "-    if order.total >= 100:\n+    if order.total > 100:\n",
               status="survived", operator="ROR >=->>", origin="rule",
               tests=["tests/test_routes.py::test_big_order",
                      "tests/test_routes.py::test_small_order"])]),
        _f("B", "mutation", "medium", "dispatch/api.py", (41, 41),
           "Survived LLM mutant: courier/post swapped on the fallback path",
           evidence=[MutantEv(
               mutant_id="m-0012",
               diff="@@ -41 +41 @@\n-        return \"courier\"\n+        return \"post\"\n",
               status="survived", operator="llm", origin="llm",
               tests=["tests/test_api.py::test_handle"], maybe_equivalent=True)]),
        _f("B", "empty_tests", "medium", "tests/test_api.py", (3, 6),
           "Test has no real assertion: only 'assert result is not None'",
           "def test_handle():\n    result = handle(order)\n    assert result is not None"),
        _f("B", "crap", "medium", "dispatch/api.py", (30, 55),
           "CRAP 52 (CC 7, coverage 20%), was 9 on base", "def handle(order):"),
        _f("B", "no_coverage", "medium", "dispatch/api.py", (44, 48),
           "No test executes these changed lines"),
        _f("B", "external", "low", "dispatch/api.py", (30, 30),
           "Do not use mutable data structures for argument defaults", "def handle(order, opts={}):",
           source="external", tool="ruff", rule_id="B006"),
        _f("A", "no_coverage", "low", "dispatch/rules.py", (9, 10),
           "No test executes these changed lines"),
    ]


def edge_reports() -> dict[str, Report]:
    many = [_f("B", ALL_CHECKS[i % len(ALL_CHECKS)], ("low", "medium", "high")[i % 3],
               f"pkg/mod_{i % 17}.py", (i + 1, i + 3), f"Finding number {i}") for i in range(200)]
    long_file = "/".join(["very_long_directory_name"] * 12) + "/module.py"
    big_diff = "\n".join(f"-old line {i}\n+new line {i}" for i in range(150)) + "\n"
    return {
        "empty": _report([], command="check", meta={"note": "no .py changes in the diff"}),
        "many_findings": _report(many),
        "long_path": _report([_f("B", "no_coverage", "low", long_file, (1, 2), "Long path")]),
        "non_ascii": _report([_explained(_f(
            "B", "duplication", "high", "заказы/доставка.py", (3, 5),
            "Правило «≥ 100 €» повторено 🚚 / 配送ルール", "if сумма >= 100:  # € ✓"))]),
        "markup": _report([_f(
            "B", "empty_tests", "medium", "tests/test_[bold].py", (1, 2),
            "Text with [bold]markup[/] and [red]color[/red] must render literally",
            "assert '[/]' != '[bold]'")]),
        "big_diff": _report([_f(
            "B", "mutation", "high", "pkg/big.py", (1, 300), "Survived mutant with a 300-line diff",
            evidence=[MutantEv(mutant_id="m-big", diff=big_diff, status="survived",
                               operator="llm", origin="llm", tests=["tests/test_big.py::t"])])]),
    }


def build() -> dict[Path, str]:
    """Every fixture path -> its JSON text."""
    checks = [c for c in ALL_CHECKS if c != "scattering"]  # partial checks_run on purpose
    plain = mock_findings()
    out = {
        HERE / "mock_report.json": _report([_explained(f) for f in plain], checks=checks,
                                           external_tools=["ruff"]),
        HERE / "mock_report_noexplain.json": _report(plain, checks=checks, external_tools=["ruff"]),
    }
    for preview in out.values():  # also label the samples opened directly with `greenline show`
        preview.meta["stub"] = True
    out.update({HERE / "edge" / f"{k}.json": v for k, v in edge_reports().items()})
    return {p: r.model_dump_json(indent=2) + "\n" for p, r in out.items()}


if __name__ == "__main__":
    for path, text in build().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
