"""Display filters that help to find one exact finding or one kind of finding."""
from pathlib import Path

from typer.testing import CliRunner

from greenline.cli import app
from greenline.models import Report
from greenline.render.filters import RenderOptions, apply_filters, check_summary

MOCK = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"
REPORT = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))


def test_search_needs_every_word_in_any_field():
    found = apply_filters(REPORT, RenderOptions(search="ROUTES.py survived")).findings
    assert [(f.file, f.check) for f in found] == [("dispatch/routes.py", "mutation")]
    assert apply_filters(REPORT, RenderOptions(search="dispatch/api.py:")).findings  # file:line form
    assert not apply_filters(REPORT, RenderOptions(search="no such words")).findings


def test_finding_accepts_a_unique_start_of_the_id():
    wanted = REPORT.findings[3]
    assert apply_filters(REPORT, RenderOptions(finding_id=wanted.id[:6])).findings == [wanted]
    assert apply_filters(REPORT, RenderOptions(finding_id=wanted.id)).findings == [wanted]


def test_check_summary_counts_by_severity_most_first():
    summary = check_summary(REPORT.findings)
    assert sum(count for _, count, _ in summary) == len(REPORT.findings)
    counts = [count for _, count, _ in summary]
    assert counts == sorted(counts, reverse=True)
    assert dict((c, per) for c, _, per in summary)["duplication"] == {"high": 1, "medium": 1}


def test_text_output_has_a_by_check_line_and_search_flag():
    result = CliRunner().invoke(app, ["show", str(MOCK), "--search", "routes mutation", "--no-color"])
    assert result.exit_code == 0
    assert "By check: Duplication 2 (1 high, 1 medium)" in result.stdout
    assert "Survived mutant" in result.stdout and "CRAP 52" not in result.stdout


def test_source_and_patch_flags_filter_the_text_output():
    result = CliRunner().invoke(app, ["show", str(MOCK), "--source", "LLM", "--patch", "b", "-q"])
    assert result.exit_code == 0 and "findings=1" in result.stdout
    assert [f.source for f in apply_filters(REPORT, RenderOptions(source="external")).findings] == ["external"]
    assert {f.patch for f in apply_filters(REPORT, RenderOptions(patch="A")).findings} == {"A"}
    bad = CliRunner().invoke(app, ["show", str(MOCK), "--source", "nope"])
    assert bad.exit_code == 2 and "mechanical, llm, external" in bad.stderr
