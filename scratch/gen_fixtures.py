"""Build deterministic edge-case JSON fixtures under tests/render/fixtures/."""

from pathlib import Path
from greenline._compat import (
    ALL_CHECKS,
    AnalysisRequest,
    Explanation,
    Finding,
    MutantEv,
    Report,
    Score,
    ScorePart,
    _compute_report_hash,
    _stub_analyze,
)

OUT = Path(__file__).resolve().parent.parent / "tests" / "render" / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)


def _save(name: str, report: Report) -> None:
    report.hash = _compute_report_hash(report)
    (OUT / name).write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")


# 1. Full mock_report (with explanations + external ruff SARIF)
req_full = AnalysisRequest(
    repo=Path("."),
    base="main",
    refs=["patch-a", "patch-b"],
    checks=["mutation", "duplication", "scattering", "change_sim", "empty_tests", "crap"],
    explain=True,
    seed=1,
    import_sarif=[OUT / "sample_ruff.sarif"],
)
rep_full = _stub_analyze(req_full)
rep_full.meta["stub"] = False
_save("mock_report.json", rep_full)

# 2. mock_report_noexplain
req_noexp = req_full.model_copy(update={"explain": False})
rep_noexp = _stub_analyze(req_noexp)
rep_noexp.meta["stub"] = False
_save("mock_report_noexplain.json", rep_noexp)

# 3. empty.json
_save(
    "empty.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"]),
        checks_run=list(ALL_CHECKS),
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=0, parts=[ScorePart(check=c, points=0, count=0) for c in ALL_CHECKS])},
        findings=[],
    ),
)

# 4. one_finding.json
_save(
    "one_finding.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"]),
        checks_run=["mutation"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=40, parts=[ScorePart(check="mutation", points=40, count=1)])},
        findings=[rep_noexp.findings[0].model_copy(update={"patch": "head"})],
    ),
)

# 5. many_findings_200.json
many_findings = [
    Finding(
        id=f"dup-{i:08x}",
        patch="head",
        check="duplication",
        severity="high" if i % 3 == 0 else ("medium" if i % 3 == 1 else "low"),
        file=f"services/module_{i % 10}.py",
        lines=(10 + (i % 40), 14 + (i % 40)),
        why=f"Repeated business threshold check #{i} across handlers and helpers",
        snippet=f"def handler_{i}(amount: float) -> bool:\n    return amount > {100 + i}",
        explanation=Explanation(
            text=f"Explanation #{i}: threshold {100 + i} is duplicated in multiple places.",
            model="claude-sonnet-5-5",
            prompt_hash=f"ph{i:06x}",
        ),
    )
    for i in range(200)
]
_save(
    "many_findings_200.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"], explain=True),
        checks_run=["duplication"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=85, parts=[ScorePart(check="duplication", points=30, count=200)])},
        findings=many_findings,
    ),
)

# 6. long_path.json
_save(
    "long_path.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"]),
        checks_run=["no_coverage"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=12, parts=[ScorePart(check="no_coverage", points=12, count=1)])},
        findings=[
            Finding(
                id="cov-longpath",
                patch="head",
                check="no_coverage",
                severity="medium",
                file="packages/enterprise_billing_core/subsystems/european_vat_reconciliation/adapters/v2/very_long_module_name_that_exceeds_eighty_columns.py",
                lines=(120, 145),
                why="Changed lines inside deeply nested module path have zero test coverage",
            )
        ],
    ),
)

# 7. non_ascii.json
_save(
    "non_ascii.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"], explain=True),
        checks_run=["scattering"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=25, parts=[ScorePart(check="scattering", points=25, count=1)])},
        findings=[
            Finding(
                id="sca-nonascii",
                patch="head",
                check="scattering",
                severity="medium",
                file="dispatch/tarifs_€_česká.py",
                lines=(7, 9),
                why="Порог «доставка > 100 €» разбросан в 3 файлах — café / naïve",
                snippet='label = "Бесплатная доставка от 100 € · café"',
                explanation=Explanation(
                    text="Порог 100 € дублируется в kilku miejscach — вынесите в константу.",
                    model="claude-sonnet-5-5",
                    prompt_hash="nonascii1",
                ),
            )
        ],
    ),
)

# 8. markup_injection.json
_save(
    "markup_injection.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"], explain=True),
        checks_run=["empty_tests"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=15, parts=[ScorePart(check="empty_tests", points=15, count=1)])},
        findings=[
            Finding(
                id="emp-inject01",
                patch="head",
                check="empty_tests",
                severity="high",
                file="tests/[bold]evil[/].py",
                lines=(3, 5),
                why="Literal [bold red]fake[/] [link=https://evil.test]click[/link] must not parse as Rich markup",
                snippet="def test_fake():\n    msg = '[bold]hello[/]'\n    assert True",
                explanation=Explanation(
                    text="Contains [/] and [red]tags[/red] plus <script>alert(1)</script>.",
                    model="claude-sonnet-5-5",
                    prompt_hash="inj1",
                ),
            )
        ],
    ),
)

# 9. long_diff_300.json
diff_lines = ["--- a/dispatch/huge.py", "+++ b/dispatch/huge.py", "@@ -1,300 +1,300 @@"]
for n in range(1, 150):
    diff_lines.append(f" line_{n} = {n}")
diff_lines.append("-if order.total > 100:")
diff_lines.append("+if order.total >= 100:")
for n in range(150, 300):
    diff_lines.append(f" line_{n} = {n}")

_save(
    "long_diff_300.json",
    Report(
        tool_version="0.1.0",
        command="check",
        request=AnalysisRequest(repo=Path("."), base="main", refs=["HEAD"]),
        checks_run=["mutation"],
        refs={"base": "main", "head": "HEAD"},
        scores={"head": Score(total=40, parts=[ScorePart(check="mutation", points=40, count=1)])},
        findings=[
            Finding(
                id="mut-diff300",
                patch="head",
                check="mutation",
                severity="high",
                file="dispatch/huge.py",
                lines=(150, 150),
                why="Survived mutant inside large 300-line diff",
                evidence=[
                    MutantEv(
                        mutant_id="mut-diff300",
                        diff="\n".join(diff_lines),
                        status="survived",
                        operator="ROR >->=",
                        origin="rule",
                        tests=["tests/test_huge.py::test_smoke"],
                    )
                ],
            )
        ],
    ),
)
print("Generated all fixtures in", OUT)
