"""CLI unit and integration tests for greenline."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from greenline.api import GreenlineError
from greenline.models import AnalysisRequest, Report
from greenline.cli import app

runner = CliRunner()
FIXTURES = Path(__file__).resolve().parent.parent / "render" / "fixtures"


def test_check_builds_expected_analysis_request(tmp_path: Path) -> None:
    sarif_file = FIXTURES / "sample_ruff.sarif"
    captured: list[AnalysisRequest] = []
    mock_report = Report.model_validate_json((FIXTURES / "mock_report_noexplain.json").read_text())

    def fake_analyze(req: AnalysisRequest, on_progress=None) -> Report:
        captured.append(req)
        return mock_report

    with patch("greenline.cli.analyze", side_effect=fake_analyze):
        res = runner.invoke(
            app,
            [
                "check",
                "feature-x",
                "--repo",
                str(tmp_path),
                "--checks",
                "mutation,duplication",
                "--explain",
                "--seed",
                "42",
                "--max-mutants",
                "25",
                "--offline",
                "--cache-dir",
                str(tmp_path / "cache"),
                "--import-sarif",
                str(sarif_file),
            ],
        )

    assert res.exit_code == 0, res.output
    assert len(captured) == 1
    req = captured[0]
    assert req.repo == tmp_path
    assert req.base == ""
    assert req.refs == ["feature-x"]
    assert req.checks == ["mutation", "duplication"]
    assert req.explain is True
    assert req.seed == 42
    assert req.max_mutants == 25
    assert req.offline is True
    assert req.cache_dir == tmp_path / "cache"
    assert req.import_sarif == [sarif_file]


@pytest.mark.parametrize(("args", "refs", "budget"), [
    (["check"], [], 0), (["check", "HEAD"], ["HEAD"], 0),
    (["compare", "topic~123", "main", "--max-mutants", "60"], ["topic~123", "main"], 60),
])
def test_sources_and_auto_vs_manual(args, refs, budget):
    report = Report.model_validate_json((FIXTURES / "mock_report.json").read_bytes())
    with patch("greenline.cli.analyze", return_value=report) as analyze:
        result = runner.invoke(app, [*args, "--quiet"])
    assert result.exit_code == 0, result.output
    analyze.assert_called_once()
    req = analyze.call_args.args[0]
    assert (req.refs, req.base, req.max_mutants) == (refs, "", budget)


@pytest.mark.parametrize("args", [["check"], ["compare", "a", "b"]])
def test_removed_base_and_invalid_manual_limit_fail_before_analysis(args):
    with patch("greenline.cli.analyze") as analyze:
        for flag, value, message in [("--base", "main", "greenline compare A B"),
                                     ("--max-mutants", "0", "between 1 and 1000")]:
            result = runner.invoke(app, [*args, flag, value])
            assert result.exit_code == 2 and message in result.stderr
        analyze.assert_not_called()


def test_unknown_check_exits_2() -> None:
    res = runner.invoke(app, ["check", "--checks", "mutation,not_a_real_check"])
    assert res.exit_code == 2
    assert "Unknown check" in res.output


def test_missing_import_sarif_exits_2() -> None:
    res = runner.invoke(app, ["check", "--import-sarif", "/nonexistent/missing.sarif"])
    assert res.exit_code == 2
    assert "does not exist" in res.output


def test_compare_with_import_sarif_stub_groups_external_findings() -> None:
    """SARIF files passed via --import-sarif should appear in the rendered output.

    We mock analyze to return a report that includes both Ruff and Semgrep
    external findings, verifying that the renderer groups and labels them
    correctly regardless of how the backend processes SARIF files.
    """
    sarif_ruff = FIXTURES / "sample_ruff.sarif"
    sarif_semgrep = FIXTURES / "sample_semgrep.sarif"

    # Build a report with both Ruff and Semgrep external findings
    base_report = Report.model_validate_json((FIXTURES / "mock_report.json").read_text())
    from greenline.models import Finding
    extra_semgrep = Finding(
        id="ext-semgrep001",
        patch="B",
        check="external",
        severity="medium",
        file="dispatch/pricing.py",
        lines=(10, 10),
        why="Use of assert in production code",
        source="external",
        tool="Semgrep",
        rule_id="python.lang.correctness.use-of-assert",
    )
    combined_report = base_report.model_copy(update={
        "findings": list(base_report.findings) + [extra_semgrep],
        "external_tools": list(base_report.external_tools) + ["Semgrep"],
    })

    captured_requests: list[AnalysisRequest] = []

    def fake_analyze(req: AnalysisRequest, on_progress=None) -> Report:
        captured_requests.append(req)
        return combined_report

    with patch("greenline.cli.analyze", side_effect=fake_analyze):
        res = runner.invoke(
            app,
            [
                "compare",
                "patch-a",
                "patch-b",
                "--no-color",
                "--import-sarif",
                str(sarif_ruff),
                "--import-sarif",
                str(sarif_semgrep),
            ],
        )
    assert res.exit_code == 0, res.output
    assert "From Ruff (imported)" in res.output
    assert "From Semgrep (imported)" in res.output
    # Verify the import_sarif paths were passed to the backend
    assert len(captured_requests) == 1
    assert sarif_ruff in captured_requests[0].import_sarif
    assert sarif_semgrep in captured_requests[0].import_sarif


def test_fail_above_exit_1_and_filters_do_not_bypass_gate() -> None:
    report_path = FIXTURES / "mock_report.json"
    # Even if --severity low or --top 0 hides findings, score > fail-above still exits 1!
    res = runner.invoke(
        app,
        ["show", str(report_path), "--fail-above", "50", "--top", "0", "--no-color"],
    )
    assert res.exit_code == 1

    res_ok = runner.invoke(
        app,
        ["show", str(report_path), "--fail-above", "95", "--no-color"],
    )
    assert res_ok.exit_code == 0


def test_greenline_error_maps_to_exit_2_without_traceback() -> None:
    with patch("greenline.cli.analyze", side_effect=GreenlineError("no_api_key", {})):
        res = runner.invoke(app, ["check", "--explain"])
    assert res.exit_code == 2
    assert "PERUN_API_KEY" in res.output
    assert "Traceback" not in res.output


def test_show_in_all_three_modes_and_formats() -> None:
    report_path = FIXTURES / "mock_report.json"
    for flag in ("--quiet", "--verbose"):
        res = runner.invoke(app, ["show", str(report_path), flag, "--no-color"])
        assert res.exit_code == 0, res.output

    res_json = runner.invoke(app, ["show", str(report_path), "--format", "json"])
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.output)
    assert parsed["hash"]

    res_md = runner.invoke(app, ["show", str(report_path), "--format", "md"])
    assert res_md.exit_code == 0
    assert "## greenline Maintainability Risk Report" in res_md.output

    res_sarif = runner.invoke(app, ["show", str(report_path), "--format", "sarif"])
    assert res_sarif.exit_code == 0
    sarif_parsed = json.loads(res_sarif.output)
    assert sarif_parsed["version"] == "2.1.0"


def test_interactive_disabled_when_piped() -> None:
    report_path = FIXTURES / "mock_report.json"
    res = runner.invoke(app, ["show", str(report_path), "-i", "--no-color"])
    assert res.exit_code == 0
    assert "Patch B carries higher risk" in res.output


def test_llm_variance_and_bench_commands(tmp_path: Path) -> None:
    from greenline.models import VarianceReport  # the real api now validates --repo, so fake it here
    fake = VarianceReport(runs=5, model="m", verdicts={"approve": 3, "reject": 2}, our_hashes=["h"] * 5)
    with patch("greenline.cli.api_llm_variance", return_value=fake):
        res_var = runner.invoke(app, ["llm-variance", "patch-b", "--repo", str(tmp_path), "--runs", "5",
                                      "--no-color"])
    assert res_var.exit_code == 0
    assert "LLM Reviewer Variance" in res_var.output

    res_bench = runner.invoke(app, ["bench", str(tmp_path), "--no-color"])
    assert res_bench.exit_code == 0
    assert "greenline bench summary" in res_bench.output
