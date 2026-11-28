import importlib.util
from pathlib import Path

import pytest

from greenline import api
from greenline.errors import GreenlineError
from greenline.models import AnalysisRequest, Report
from greenline.report import compute_hash

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ALL_JSON = sorted(FIXTURES.rglob("*.json"))


def _builder():
    spec = importlib.util.spec_from_file_location("build_fixtures", FIXTURES / "build_fixtures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fixture_set_is_complete():
    names = {p.relative_to(FIXTURES).as_posix() for p in ALL_JSON}
    assert {"mock_report.json", "mock_report_noexplain.json", "edge/empty.json",
            "edge/many_findings.json", "edge/long_path.json", "edge/non_ascii.json",
            "edge/markup.json", "edge/big_diff.json"} <= names


@pytest.mark.parametrize("path", ALL_JSON, ids=lambda p: p.name)
def test_fixture_validates_and_hash_matches(path: Path):
    report = Report.model_validate_json(path.read_text(encoding="utf-8"))
    assert report.hash == compute_hash(report)


def test_committed_fixtures_equal_generator_output():
    for path, text in _builder().build().items():
        assert path.read_text(encoding="utf-8") == text, f"regenerate {path.name}"


def test_mock_covers_contract():
    mock = Report.model_validate_json((FIXTURES / "mock_report.json").read_text(encoding="utf-8"))
    assert {e.kind for f in mock.findings for e in f.evidence} == {"related", "mutant",
                                                                  "counterexample"}
    assert any(f.source == "llm" for f in mock.findings)
    assert any(f.source == "external" for f in mock.findings)
    assert all(f.explanation for f in mock.findings)
    assert "scattering" not in mock.checks_run  # partial on purpose
    plain = Report.model_validate_json(
        (FIXTURES / "mock_report_noexplain.json").read_text(encoding="utf-8"))
    assert all(f.explanation is None for f in plain.findings)
    assert plain.hash == mock.hash  # explanations are not hashed


def test_analyze_stub_explain_does_not_change_hash_or_scores():
    req = AnalysisRequest(repo=Path("."), refs=["A", "B"])
    plain = api.analyze(req)
    explained = api.analyze(req.model_copy(update={"explain": True}))
    assert all(f.explanation is None for f in plain.findings)
    assert all(f.explanation for f in explained.findings)
    assert plain.hash == explained.hash and plain.scores == explained.scores


def test_analyze_stub_honors_checks():
    progress = []
    rep = api.analyze(AnalysisRequest(repo=Path("."), refs=["A", "B"], checks=["duplication"]),
                      on_progress=lambda *a: progress.append(a))
    assert rep.checks_run == ["duplication"]
    assert {f.check for f in rep.findings} == {"duplication", "external"}
    assert all(p.check == "duplication" for s in rep.scores.values() for p in s.parts)
    assert progress


def test_analyze_rejects_bad_ref_count():
    with pytest.raises(GreenlineError) as e:
        api.analyze(AnalysisRequest(repo=Path("."), refs=[]))
    assert e.value.code == "bad_request"
