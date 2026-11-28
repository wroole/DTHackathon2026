"""Exercise saved v1 reports, real checks, and the public CLI/API boundary."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from greenline import api
from greenline.cli import app
from greenline.models import AnalysisRequest, Report
from greenline.report import compute_hash


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
runner = CliRunner()


def test_json_export_is_a_reusable_full_report_even_with_display_filters(tmp_path):
    path = FIXTURES / "mock_report.json"
    original = Report.model_validate_json(path.read_bytes())
    with patch("greenline.cli.analyze", side_effect=AssertionError("show ran analysis")):
        result = runner.invoke(app, ["show", str(path), "--format", "json", "--top", "0", "--only", "related"])
        assert result.exit_code == 0, result.output
        saved = Report.model_validate_json(result.stdout)
        assert saved == original
        assert compute_hash(saved) == saved.hash
        again = tmp_path / "saved.json"
        again.write_text(result.stdout, encoding="utf-8")
        result = runner.invoke(app, ["show", str(again), "--format", "md", "--fail-above", "0"])
        assert result.exit_code == 1 and original.hash in result.stdout


def test_public_check_uses_one_patch_and_gates_on_only_selected_parts(tiny_repo, tmp_path):
    request = AnalysisRequest(repo=tiny_repo, refs=["patch"], checks=["empty_tests"], offline=True, cache_dir=tmp_path / "cache")
    report = api.analyze(request)
    assert report.command == "check" and set(report.scores) == {"head"}
    assert set(report.refs) == {"base", "head"}
    assert all(f.patch == "head" for f in report.findings)
    assert report.checks_run == ["empty_tests"]
    check_score = report.scores["head"]
    assert [part.check for part in check_score.parts] == ["empty_tests"]
    assert check_score.total == min(100, sum(part.points for part in check_score.parts))
    args = ["check", "patch", "--repo", str(tiny_repo), "--checks", "empty_tests", "--offline", "--format", "json",
            "--cache-dir", str(request.cache_dir)]
    result = runner.invoke(app, [*args, "--fail-above", str(check_score.total)])
    assert result.exit_code == 0
    assert Report.model_validate_json(result.stdout).hash == report.hash


@pytest.mark.parametrize("selection", [[], ["empty_tests"], ["empty_tests", "duplication"]])
def test_compare_totals_match_only_the_selected_parts(tiny_repo, tmp_path, selection):
    report = api.analyze(AnalysisRequest(
        repo=tiny_repo, cache_dir=tmp_path / "cache",
        refs=["main", "patch"],
        checks=selection,
        offline=True,
    ))
    assert set(report.checks_run) == set(selection)
    assert set(report.scores) == {"A", "B"}
    for score in report.scores.values():
        assert {part.check for part in score.parts} == set(selection)
        assert score.total == min(100, sum(part.points for part in score.parts))


@pytest.mark.parametrize("fmt", ["text", "md", "sarif"])
def test_unavailable_checks_are_not_reported_as_a_clean_or_synthetic_run(tiny_repo, tmp_path, fmt, monkeypatch):
    # Pretend the AI/ML part is not installed, so "duplication" has no implementation and scoring
    # falls back to the placeholder. Such a run must never be shown as clean.
    def absent(module_name, attr, fallback):
        return fallback
    monkeypatch.setattr("greenline.detectors.load_optional", absent)
    monkeypatch.setattr("greenline.api.load_optional", absent)
    result = runner.invoke(app, ["check", "patch", "--repo", str(tiny_repo), "--checks", "duplication",
                                 "--cache-dir", str(tmp_path / "cache"), "--quiet", "--format", fmt])
    assert result.exit_code == 0, result.output
    assert "Unavailable checks: duplication" in result.stdout and "Placeholder score" in result.stdout
    assert "Clean:" not in result.stdout and "Fixture preview" not in result.stdout
    if fmt == "sarif":
        assert "greenlinePreview" not in json.loads(result.stdout)["runs"][0]["properties"]


@pytest.mark.parametrize(("args", "wrapper"), [
    (["llm-variance", "HEAD", "--format", "yaml"], "api_llm_variance"),
    (["bench", ".", "--format", "yaml"], "api_bench"),
])
def test_auxiliary_format_errors_do_not_start_backend_work(args, wrapper):
    with patch(f"greenline.cli.{wrapper}", side_effect=AssertionError("unexpected backend call")) as backend:
        result = runner.invoke(app, args)
    assert result.exit_code == 2 and "--format" in result.output
    backend.assert_not_called()


@pytest.mark.parametrize("fmt", ["text", "md", "sarif"])
def test_filtered_fixture_preview_keeps_gate_and_provenance(tmp_path, fmt):
    original = Report.model_validate_json((FIXTURES / "mock_report.json").read_bytes())
    preview = original.model_copy(update={"meta": {**original.meta, "stub": True}})
    path = tmp_path / "preview.json"
    path.write_text(preview.model_dump_json(), encoding="utf-8")
    result = runner.invoke(app, ["show", str(path), "--format", fmt, "--top", "0", "--fail-above", "0"])
    assert result.exit_code == 1, result.output
    if fmt == "sarif":
        run, = json.loads(result.stdout)["runs"]
        assert run["properties"]["greenlinePreview"] and run["results"] == []
    else:
        assert "Fixture preview" in result.stdout
        assert "No findings match" in result.stdout and "passed cleanly" not in result.stdout
