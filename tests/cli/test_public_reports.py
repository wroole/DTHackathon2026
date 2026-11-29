"""Exercise saved v1 reports, real checks, and the public CLI/API boundary."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import git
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
    request = AnalysisRequest(repo=tiny_repo, base="", refs=["patch"], max_mutants=0, checks=["empty_tests"], offline=True, cache_dir=tmp_path / "cache")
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
    assert result.exit_code == 2, result.output
    assert "Unavailable checks: duplication" in result.stdout and "Placeholder score" in result.stdout
    assert "Clean:" not in result.stdout and "Fixture preview" not in result.stdout
    if fmt == "sarif":
        assert "greenlinePreview" not in json.loads(result.stdout)["runs"][0]["properties"]


def test_dirty_check_and_candidate_only_compare_gate(tiny_repo, tmp_path):
    weak = tiny_repo / "tests/test_working.py"
    weak.write_text("def test_working():\n    assert True\n", encoding="utf-8")
    options = ["--repo", str(tiny_repo), "--checks", "empty_tests", "--offline", "--cache-dir", str(tmp_path / "cache"),
               "--fail-above", "0", "--format", "json", "--top", "0"]
    dirty = runner.invoke(app, ["check", *options])
    head = runner.invoke(app, ["check", "HEAD", *options])
    assert (dirty.exit_code, head.exit_code) == (1, 0)
    saved = Report.model_validate_json(dirty.stdout)
    assert saved.refs["head"].startswith("worktree:") and [f.file for f in saved.findings] == ["tests/test_working.py"]
    assert Report.model_validate_json(head.stdout).findings == []
    git(tiny_repo, "add", "tests/test_working.py")
    git(tiny_repo, "commit", "-qm", "test debt")
    for a, b, expected in [("HEAD", "HEAD~1", 0), ("HEAD~1", "HEAD", 1)]:
        compared = runner.invoke(app, ["compare", a, b, *options])
        assert compared.exit_code == expected
        path = tmp_path / "report.json"
        path.write_text(compared.stdout, encoding="utf-8")
        shown = runner.invoke(app, ["show", str(path), "--quiet", "--top", "0", "--fail-above", "0"])
        assert shown.exit_code == expected and f"exit={expected}" in shown.stdout


@pytest.mark.parametrize("fmt", ["text", "md", "sarif", "json"])
def test_partial_saved_comparison_takes_precedence_over_the_gate(fmt):
    result = runner.invoke(app, ["show", str(FIXTURES / "full_project/compare_partial.json"),
                                 "--fail-above", "0", "--format", fmt, "--top", "0"])
    assert result.exit_code == 2
    if fmt == "json":
        assert len(Report.model_validate_json(result.stdout).findings) == 1
    elif fmt == "sarif":
        run, = json.loads(result.stdout)["runs"]
        assert run["properties"]["greenlineComplete"] is False and run["results"] == []
    else:
        assert "Comparison incomplete" in result.stdout and "Not available" in result.stdout
        assert "Project folder missing" in result.stdout and "passed cleanly" not in result.stdout


def test_saved_warning_shows_requested_and_effective_revision(tiny_repo, tmp_path):
    result = runner.invoke(app, ["compare", "main~999", "main", "--repo", str(tiny_repo), "--checks", "empty_tests",
                                 "--cache-dir", str(tmp_path / "cache"), "--format", "json"])
    assert result.exit_code == 0, result.output
    path = tmp_path / "clamped.json"
    path.write_text(result.stdout, encoding="utf-8")
    display = runner.invoke(app, ["show", str(path), "--quiet", "--no-color"])
    output = " ".join(display.stdout.split())
    assert "requested main~999" in output and "Using main~0" in output and "locally" in output
    assert "Both references resolve to the same revision" in output


def test_compare_overview_uses_both_actual_mutation_samples(tiny_repo, tmp_path):
    measured = runner.invoke(app, ["compare", "main", "patch", "--repo", str(tiny_repo), "--checks", "mutation",
                                   "--max-mutants", "1", "--cache-dir", str(tmp_path / "cache"), "--format", "json"])
    assert measured.exit_code == 0, measured.output
    path = tmp_path / "samples.json"
    path.write_text(measured.stdout, encoding="utf-8")
    report = Report.model_validate_json(measured.stdout)
    with patch("greenline.cli.analyze", side_effect=AssertionError("show reran the analysis")):
        md = runner.invoke(app, ["show", str(path), "--format", "md"]).stdout
    assert "| Mutation budget | Manual: 1 | Manual: 1 |" in md
    assert "| Mutations run | 1 | 1 | +0 |" in md and "| Tests | Tests passed | Tests passed |" in md
    assert "small mutation sample" in md
    a, b = (report.meta["analysis"]["patches"][name]["mutation"]["killed"] for name in ("A", "B"))
    assert f"| Killed | {a} | {b} | {b - a:+d} |" in md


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
