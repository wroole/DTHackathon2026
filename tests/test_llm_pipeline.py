"""The selected generator, mechanical execution and explanations share the production API."""
import json

import pytest

from greenline import api
from greenline.models import AnalysisRequest


def transport(calls):
    def answer(self, model, prompt):
        data = json.loads(prompt.splitlines()[-2])
        calls.append(data)
        if data.get("request_type") == "mutation_proposals":
            proposals = []
            for target in data["targets"]:
                original = target["original"]
                if target["kind"] == "expression" and original in ("a + b", "total"):
                    proposals.append(dict(target_id=target["target_id"],
                        replacement="b + a" if original == "a + b" else "total + 0",
                        bug_description="Changes the calculation"))
            return json.dumps({"proposals": proposals})
        return json.dumps({"text": f"Check {data['file']}:{data['lines'][0]}"})
    return answer


@pytest.mark.parametrize("generator", ["rule", "llm"])
@pytest.mark.parametrize("explain", [False, True])
def test_generator_and_explanations_are_independent(tiny_repo, tmp_path, monkeypatch, generator, explain):
    calls = []
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", transport(calls))
    (tiny_repo / "tests/test_empty.py").write_text("def test_empty():\n    pass\n")
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["mutation", "empty_tests"],
        mutation_generator=generator, explain=explain, max_mutants=1, cache_dir=tmp_path / "cache")
    report = api.analyze(request)
    assert report.request.mutation_generator == generator
    assert report.findings and all((f.explanation is not None) == explain for f in report.findings)
    proposals = [c for c in calls if c.get("request_type") == "mutation_proposals"]
    assert bool(proposals) == (generator == "llm")
    if generator == "rule" and not explain:
        assert not calls
    if generator == "llm":
        mutant = next(f for f in report.findings if f.check == "mutation")
        assert mutant.source == "mechanical" and mutant.evidence[0].origin == "llm"
        assert mutant.evidence[0].tests and "b + a" in mutant.evidence[0].diff
        # A repeated run reuses exactly the same saved proposal and explanation: no new AI calls.
        before = len(calls)
        warm = api.analyze(request)
        assert len(calls) == before and warm.hash == report.hash and warm.scores == report.scores


def test_compare_uses_one_execution_queue_and_equal_shas_reuse_llm(tiny_repo, tmp_path, monkeypatch):
    calls, queues = [], []
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", transport(calls))
    real = api.engine.execute
    def execute(specs, ctx, on_progress):
        queues.append({s.patch for s in specs})
        return real(specs, ctx, on_progress)
    monkeypatch.setattr(api.engine, "execute", execute)
    request = AnalysisRequest(repo=tiny_repo, base="", refs=["main", "patch"], checks=["mutation"],
        mutation_generator="llm", max_mutants=1, cache_dir=tmp_path / "cache")
    report = api.analyze(request)
    assert queues == [{"A", "B"}]
    assert {f.patch for f in report.findings} == {"A", "B"}
    assert report.meta["analysis"]["patches"]["A"]["mutation"]["budget"] == 1
    assert report.meta["analysis"]["patches"]["B"]["mutation"]["budget"] == 1
    calls.clear()
    queues.clear()
    same = api.analyze(request.model_copy(update={"refs": ["main", "main"]}))
    assert same.meta["analysis"]["same_revision"] and queues == [{"A"}]
    assert not calls  # A/main proposals are warm; B is the same physical experiment
