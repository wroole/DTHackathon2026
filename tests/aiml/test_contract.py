"""Integration with the actual Backend v1 contract, report hash and detector registry."""

import json
from pathlib import Path

import pytest

from greenline.detectors import get_detector
from greenline.errors import GreenlineError
from greenline.llm.client import JsonClient
from greenline.llm.explain import explain_findings, explain_records
from greenline.llm.variance import llm_variance
from greenline.models import AnalysisRequest, Context, PatchCtx, RelatedEv, Report
from greenline.report import build_report, finalize
from greenline.scoring import score


def test_registered_detectors_score_and_round_trip_a_full_report(tmp_path):
    paths = []
    for patch in ("A", "B"):
        tree = tmp_path / patch
        tree.mkdir()
        source = "def create(order): return order.total > 100\n"
        if patch == "B":
            source += "def update(record): return record.total > 100\n"
        (tree / "rule.py").write_text(source, encoding="utf-8")
        paths.append(PatchCtx(name=patch, ref=patch, worktree=tree, changed={"rule.py": [1]}))
    ctx = Context(
        repo_root=tmp_path,
        base_ref="main",
        patches=paths,
        coverage={},
        checks=["duplication", "scattering"],
        seed=0,
        cache_dir=tmp_path / "cache",
    )
    request = AnalysisRequest(repo=tmp_path, refs=["A", "B"], checks=ctx.checks)
    findings = []
    for check in ctx.checks:
        findings.extend(get_detector(check)(ctx))
    assert [(f.patch, f.check) for f in findings] == [("B", "duplication"), ("B", "scattering")]
    for finding in findings:
        assert finding.file == "rule.py" and finding.lines == (1, 1)
        peer, = finding.evidence
        assert isinstance(peer, RelatedEv) and peer.lines == (2, 2)
    scores = {}
    for patch in paths:
        own = [f for f in findings if f.patch == patch.name]
        scores[patch.name] = score(own, [], checks_run=ctx.checks)
    report = build_report(
        ctx,
        findings,
        "compare",
        request=request,
        refs={"base": "0" * 40, "A": "1" * 40, "B": "2" * 40},
        scores=scores,
    )
    assert report.scores["A"].total == 0 and report.scores["B"].total == 16
    assert [p.check for p in report.scores["A"].parts] == ctx.checks
    reordered = report.model_copy(update={"findings": list(reversed(report.findings))})
    assert finalize(reordered).hash == report.hash
    assert Report.model_validate_json(report.model_dump_json()) == report


def test_every_cached_v1_explanation_preserves_the_hash_and_scores(tmp_path, monkeypatch):
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report_noexplain.json"
    plain = Report.model_validate_json(fixture.read_bytes())
    ctx = Context(
        repo_root=tmp_path,
        base_ref="main",
        patches=[],
        coverage={},
        checks=plain.checks_run,
        seed=0,
        cache_dir=tmp_path / "cache",
        offline=True,
    )
    monkeypatch.setenv("GREENLINE_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("PERUN_API_KEY", raising=False)
    with pytest.raises(GreenlineError) as cold:
        explain_findings(plain.findings, ctx)
    assert cold.value.code == "offline_cache_miss" and cold.value.detail == {}

    def answer(model, prompt):
        facts = json.loads(prompt.splitlines()[-2])
        return json.dumps({"text": f"See {facts['file']}:{facts['lines'][0]}"})

    warm = JsonClient(ctx.cache_dir, transport=answer)
    explain_records([f.model_dump(mode="json") for f in plain.findings], {}, warm)
    findings = explain_findings(plain.findings, ctx)
    for before, after in zip(plain.findings, findings, strict=True):
        assert before.explanation is None and after.explanation.model == "deepseek-v4.1-flash"
        assert before == after.model_copy(update={"explanation": None})
    assert any(f.source == "external" for f in findings)
    request = plain.request.model_copy(update={"explain": True})
    explained = finalize(plain.model_copy(update={"findings": findings, "request": request}))
    assert explained.hash == plain.hash and explained.scores == plain.scores


@pytest.mark.parametrize(("runs", "offline", "field"), [(0, False, "runs"), (1, True, "offline")])
def test_invalid_variance_request_fails_before_any_verdict_or_report(tmp_path, runs, offline, field):
    ctx = Context(
        repo_root=tmp_path,
        base_ref="main",
        patches=[],
        checks=[],
        coverage={},
        seed=0,
        cache_dir=tmp_path,
        offline=offline,
    )
    with pytest.raises(GreenlineError) as error:
        llm_variance(ctx, runs, diff="", report_hash=lambda: pytest.fail("unexpected report run"))
    assert error.value.code == "bad_request" and error.value.detail["field"] == field
