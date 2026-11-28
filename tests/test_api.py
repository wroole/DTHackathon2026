"""The real analyze() pipeline on the tiny repo (main = base, patch = one commit on top)."""
import subprocess
from pathlib import Path

import pytest

from greenline import api
from greenline.errors import GreenlineError
from greenline.models import AnalysisRequest, Explanation, MutantSpec


def req(repo: Path, tmp_path: Path, **kw) -> AnalysisRequest:
    return AnalysisRequest(repo=repo, refs=kw.pop("refs", ["patch"]), cache_dir=tmp_path / "cache", **kw)


def _fake_generate(ctx, seed):  # one equivalent mutant on calc.py:2 "total = a + b": survives
    return [MutantSpec(id="m1", patch="head", file="calc.py", line=2, col=12, end_line=2, end_col=17,
                       original="a + b", replacement="b + a", operator="swap", origin="rule")]


def _fake_explain(findings, ctx):
    return [f.model_copy(update={"explanation": Explanation(text="t", model="m", prompt_hash="p")})
            for f in findings]


def test_check_runs_everything_and_cleans_up(tiny_repo: Path, tmp_path: Path):
    stages = []
    rep = api.analyze(req(tiny_repo, tmp_path), on_progress=lambda s, d, t: stages.append(s))
    assert rep.command == "check" and list(rep.scores) == ["head"]
    assert rep.checks_run == list(api.ALL_CHECKS)
    assert set(rep.refs) == {"base", "head"} and len(rep.refs["head"]) == 40
    assert {"worktree", "coverage", "checks"} <= set(stages)
    assert rep.request.repo == Path(".") and rep.request.cache_dir is None  # no absolute paths
    assert "mutation" in rep.meta["stubbed"]
    worktrees = subprocess.run(["git", "-C", str(tiny_repo), "worktree", "list"], check=True,
                               capture_output=True, text=True).stdout.splitlines()
    assert len(worktrees) == 1
    assert api.analyze(req(tiny_repo, tmp_path)).hash == rep.hash  # deterministic


def test_only_requested_checks_run(tiny_repo: Path, tmp_path: Path, monkeypatch):
    def no_coverage(*a, **k):
        raise AssertionError("coverage must not run for duplication only")
    monkeypatch.setattr(api, "build_coverage_map", no_coverage)
    rep = api.analyze(req(tiny_repo, tmp_path, checks=["duplication"]))
    assert rep.checks_run == ["duplication"]
    assert all(p.check == "duplication" for s in rep.scores.values() for p in s.parts)


def test_mutation_finds_survivor_and_caps(tiny_repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(api, "_stub_generate", _fake_generate)
    rep = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"]))
    assert [(f.check, f.file, f.lines) for f in rep.findings] == [("mutation", "calc.py", (2, 2))]
    assert rep.meta["mutants"] == {"generated": 1, "run_limit": 60, "capped": False, "executed": 1}


def test_compare_names_patches_a_and_b(tiny_repo: Path, tmp_path: Path):
    rep = api.analyze(req(tiny_repo, tmp_path, refs=["main", "patch"], checks=["no_coverage"]))
    assert rep.command == "compare" and set(rep.refs) == {"base", "A", "B"}


def test_explain_fills_every_finding_without_changing_hash(tiny_repo: Path, tmp_path: Path,
                                                          monkeypatch):
    monkeypatch.setattr(api, "_stub_generate", _fake_generate)
    monkeypatch.setattr(api, "_missing_explain", _fake_explain)
    plain = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"]))
    explained = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"], explain=True, offline=True))
    assert explained.findings and all(f.explanation for f in explained.findings)
    assert explained.hash == plain.hash and explained.scores == plain.scores


def test_explain_may_not_change_findings(tiny_repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(api, "_stub_generate", _fake_generate)
    monkeypatch.setattr(api, "_missing_explain", lambda fs, ctx: [
        f.model_copy(update={"severity": "low", "explanation": Explanation(
            text="t", model="m", prompt_hash="p")}) for f in fs])
    with pytest.raises(GreenlineError) as e:
        api.analyze(req(tiny_repo, tmp_path, checks=["mutation"], explain=True, offline=True))
    assert e.value.code == "explain_failed"


@pytest.mark.parametrize(("kw", "code"), [
    ({"refs": ["nope"]}, "bad_ref"),
    ({"base": "nope"}, "bad_ref"),
    ({"refs": []}, "bad_request"),
    ({"max_mutants": 0}, "bad_max_mutants"),
    ({"explain": True}, "no_api_key"),
])
def test_request_errors(tiny_repo: Path, tmp_path: Path, monkeypatch, kw, code):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(GreenlineError) as e:
        api.analyze(req(tiny_repo, tmp_path, **kw))
    assert e.value.code == code


def test_not_git_and_cache_inside_repo(tiny_repo: Path, tmp_path: Path):
    with pytest.raises(GreenlineError) as e:
        api.analyze(AnalysisRequest(repo=tmp_path, refs=["x"], cache_dir=tmp_path / "c"))
    assert e.value.code == "not_git"
    with pytest.raises(GreenlineError) as e:
        api.analyze(AnalysisRequest(repo=tiny_repo, refs=["patch"], cache_dir=tiny_repo / ".cache"))
    assert e.value.code == "bad_request"


def test_load_optional_missing_vs_broken(tmp_path: Path, monkeypatch):
    from greenline.detectors import load_optional
    assert load_optional("greenline.nope_pkg.mod", "f", "fb") == "fb"   # parent package missing
    assert load_optional("greenline.nope_mod", "f", "fb") == "fb"       # module missing
    (tmp_path / "gl_broken_mod.py").write_text("import not_a_real_dependency\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ModuleNotFoundError):                             # exists, but broken
        load_optional("gl_broken_mod", "f", "fb")
