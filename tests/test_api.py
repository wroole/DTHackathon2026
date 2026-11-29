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


def _fake_explain(findings, ctx, on_done=None, **_):
    if on_done:
        for i in range(len(findings)):
            on_done(i + 1, len(findings))
    return [f.model_copy(update={"explanation": Explanation(text="t", model="m", prompt_hash="p")})
            for f in findings]


def test_check_runs_everything_and_cleans_up(tiny_repo: Path, tmp_path: Path):
    stages = []
    rep = api.analyze(req(tiny_repo, tmp_path), on_progress=lambda s, d, t: stages.append((s, d, t)))
    assert rep.command == "check" and list(rep.scores) == ["head"]
    assert rep.checks_run == list(api.ALL_CHECKS)
    assert set(rep.refs) == {"base", "head"} and len(rep.refs["head"]) == 40
    assert {"worktree", "coverage", "checks"} <= {s for s, _, _ in stages}
    # Each slow stage is announced before it finishes, so the progress timer keeps running.
    assert stages.index(("coverage", 0, 1)) < stages.index(("coverage", 1, 1))
    assert rep.request.repo == Path(".") and rep.request.cache_dir is None  # no absolute paths
    assert rep.meta["stubbed"] == []  # every check now has its real implementation
    worktrees = subprocess.run(["git", "-C", str(tiny_repo), "worktree", "list"], check=True,
                               capture_output=True, text=True).stdout.splitlines()
    assert len(worktrees) == 1
    assert api.analyze(req(tiny_repo, tmp_path)).hash == rep.hash  # deterministic


def test_only_requested_checks_run(tiny_repo: Path, tmp_path: Path, monkeypatch):
    def no_coverage(*a, **k):
        raise AssertionError("coverage must not run for duplication only")
    monkeypatch.setattr(api, "measure", no_coverage)
    rep = api.analyze(req(tiny_repo, tmp_path, checks=["duplication"]))
    assert rep.checks_run == ["duplication"]
    assert all(p.check == "duplication" for s in rep.scores.values() for p in s.parts)


def test_mutation_finds_survivor_and_caps(tiny_repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("greenline.mutator.operators.generate", _fake_generate)
    rep = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"]))
    assert [(f.check, f.file, f.lines) for f in rep.findings] == [("mutation", "calc.py", (2, 2))]
    assert rep.meta["mutants"] == {"generated": 1, "run_limit": 60, "capped": False, "executed": 1}


def test_compare_names_patches_a_and_b(tiny_repo: Path, tmp_path: Path):
    rep = api.analyze(req(tiny_repo, tmp_path, refs=["main", "patch"], checks=["no_coverage"]))
    assert rep.command == "compare" and set(rep.refs) == {"base", "A", "B"}


def test_explain_fills_every_finding_without_changing_hash(tiny_repo: Path, tmp_path: Path,
                                                          monkeypatch):
    monkeypatch.setattr("greenline.mutator.operators.generate", _fake_generate)
    monkeypatch.setattr("greenline.llm.explain.explain_findings", _fake_explain)
    plain = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"]))
    explained = api.analyze(req(tiny_repo, tmp_path, checks=["mutation"], explain=True))
    assert explained.findings and all(f.explanation for f in explained.findings)
    assert explained.hash == plain.hash and explained.scores == plain.scores


def test_explain_may_not_change_findings(tiny_repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("greenline.mutator.operators.generate", _fake_generate)
    monkeypatch.setattr("greenline.llm.explain.explain_findings", lambda fs, ctx, **kw: [
        f.model_copy(update={"severity": "low", "explanation": Explanation(
            text="t", model="m", prompt_hash="p")}) for f in fs])
    with pytest.raises(GreenlineError) as e:
        api.analyze(req(tiny_repo, tmp_path, checks=["mutation"], explain=True))
    assert e.value.code == "explain_failed"


@pytest.mark.parametrize(("kw", "code"), [
    ({"refs": ["nope"]}, "bad_ref"),
    ({"base": "obsolete"}, "bad_request"),
    ({"refs": ["main", "patch", "HEAD"]}, "bad_request"),
    ({"max_mutants": -1}, "bad_max_mutants"),
    ({"explain": True}, "no_api_key"),
])
def test_request_errors(tiny_repo: Path, tmp_path: Path, monkeypatch, kw, code):
    # No AI key anywhere: not in the environment and not in a settings file (an empty one is used).
    monkeypatch.delenv("PERUN_API_KEY", raising=False)
    (tmp_path / "empty.env").write_text("")
    monkeypatch.setenv("GREENLINE_ENV_FILE", str(tmp_path / "empty.env"))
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


@pytest.fixture
def monorepo(tmp_path: Path) -> Path:
    """A repo that holds several projects. The Python code and its tests live in svc/, which has
    its own pytest settings; other/ is an unrelated folder that also changes."""
    from conftest import git, write_files
    repo = tmp_path / "mono"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write_files(repo, {
        "svc/pytest.ini": "[pytest]\npythonpath = .\ntestpaths = tests\n",
        "svc/calc.py": "def add(a, b):\n    return a + b\n",
        "svc/tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        "other/tool.py": "x = 1\n",
    })
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "patch")
    write_files(repo, {"svc/calc.py": "def add(a, b):\n    total = a + b\n    return total\n",
                       "other/tool.py": "def g():\n    return 2\n"})
    git(repo, "commit", "-q", "-am", "patch")
    return repo


# Fake mutant generator: one small change (b + a instead of a + b) that the tests cannot notice,
# so greenline must report it as a weak spot.
def _svc_generate(ctx, seed):
    return [MutantSpec(id="m1", patch="head", file="svc/calc.py", line=2, col=12, end_line=2,
                       end_col=17, original="a + b", replacement="b + a", operator="swap",
                       origin="rule")]


def test_project_dir_runs_tests_in_the_subproject(monorepo: Path, tmp_path: Path, monkeypatch):
    # Without project_dir the tests run from the repo root, where `import calc` cannot be found.
    with pytest.raises(GreenlineError) as e:
        api.analyze(req(monorepo, tmp_path, checks=["no_coverage"]))
    assert e.value.code == "tests_fail_on_base" and "pip install" in e.value.detail["hint"]

    monkeypatch.setattr("greenline.mutator.operators.generate", _svc_generate)
    rep = api.analyze(req(monorepo, tmp_path, checks=["mutation", "no_coverage"],
                          project_dir=Path("svc")))
    assert rep.request.project_dir == Path("svc")
    # Only svc/ is analyzed: the change in other/ is outside the chosen folder, so no finding there.
    assert [(f.check, f.file) for f in rep.findings] == [("mutation", "svc/calc.py")]
    assert rep.findings[0].evidence[0].tests == ["tests/test_calc.py::test_add"]


@pytest.mark.parametrize("bad", ["../outside", "/abs/path", "nope"])
def test_bad_project_dir(monorepo: Path, tmp_path: Path, bad: str):
    with pytest.raises(GreenlineError) as e:
        api.analyze(req(monorepo, tmp_path, project_dir=Path(bad)))
    assert e.value.code == "bad_request" and e.value.detail["field"] == "project_dir"


def test_explain_progress_moves_after_every_finding(tiny_repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("greenline.mutator.operators.generate", _fake_generate)
    calls = []

    def explain_all(findings, ctx, on_done=None, **_):
        calls.append(len(findings))
        return _fake_explain(findings, ctx, on_done)

    monkeypatch.setattr("greenline.llm.explain.explain_findings", explain_all)
    events = []
    rep = api.analyze(req(tiny_repo, tmp_path, explain=True),
                      on_progress=lambda s, d, t: events.append((d, t)) if s == "explain" else None)
    n = len(rep.findings)
    assert n >= 2 and calls == [n]  # one batch; the explanation scheduler reports real completion
    assert events == [(i, n) for i in range(n + 1)]  # 0/n, 1/n, ... n/n


def test_a_full_path_to_the_project_folder_works_like_the_short_name(monorepo: Path, tmp_path: Path):
    # Shells often produce full paths (Tab completion, ~). Inside the repo they must work, and the
    # report must store the short form, so it never contains a home folder and the hash is the same.
    short = api.analyze(req(monorepo, tmp_path, checks=["empty_tests"], project_dir=Path("svc")))
    full = api.analyze(req(monorepo, tmp_path, checks=["empty_tests"], project_dir=monorepo / "svc"))
    assert full.request.project_dir == short.request.project_dir == Path("svc")
    assert full.hash == short.hash
    with pytest.raises(GreenlineError) as e:  # a full path outside the repo is still refused
        api.analyze(req(monorepo, tmp_path, project_dir=tmp_path))
    assert e.value.code == "bad_request" and e.value.detail["field"] == "project_dir"


def test_the_command_line_reads_a_relative_project_folder_from_the_current_folder(monorepo, monkeypatch):
    from greenline.cli import _project_dir_arg
    monkeypatch.chdir(monorepo / "other")  # a neighbouring folder, as when typing ../svc in a shell
    assert _project_dir_arg(Path("../svc")) == (monorepo / "svc").resolve()
    assert _project_dir_arg(Path("svc")) == Path("svc")  # not here: taken as relative to the repo
    assert _project_dir_arg(None) is None
