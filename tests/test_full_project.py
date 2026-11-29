"""Integration at the schema-v2 boundary: real Git objects, pytest contexts and mutation outcomes."""
from pathlib import Path
from threading import Event, Timer

import pytest
from conftest import git, write_files

from greenline import api
from greenline.errors import GreenlineError
from greenline.models import AnalysisRequest, Report
from greenline.mutator import engine


def request(repo, refs, checks, **opts):
    return AnalysisRequest(repo=repo, base="", refs=refs, checks=checks,
                           cache_dir=repo.parent / "cache", max_mutants=opts.pop("max_mutants", 0), **opts)


def test_clean_commit_and_working_files_have_different_scope(tiny_repo, monkeypatch):
    def unexpected(*args, **kw):
        pytest.fail("a static check ran a test or generated explanations")

    monkeypatch.setattr(api, "measure", unexpected)
    monkeypatch.setattr(api, "_explain", unexpected)
    git(tiny_repo, "branch", "-m", "main", "trunk")
    write_files(tiny_repo, {"tests/test_old.py": "def test_old():\n    pass\n"})
    git(tiny_repo, "add", "tests/test_old.py")
    git(tiny_repo, "commit", "-qm", "existing test")
    committed = api.analyze(request(tiny_repo, ["trunk"], ["empty_tests"]))
    assert [f.file for f in committed.findings] == ["tests/test_old.py"]
    (tiny_repo / "tests/test_old.py").unlink()
    write_files(tiny_repo, {"test_new.py": "def test_new():\n    assert True\n"})
    req = request(tiny_repo, [], ["empty_tests"])
    working = api.analyze(req)
    assert [f.file for f in working.findings] == ["test_new.py"]
    assert working.meta["analysis"]["complete"] and working.refs["head"].startswith("worktree:")
    assert working.meta["analysis"]["patches"]["head"]["tests"]["status"] == "not_requested"
    assert api.analyze(req).hash == working.hash != committed.hash


@pytest.mark.parametrize(("test", "status"), [
    (None, "no_tests_collected"), ("def test_bad():\n    assert False", "failed"),
    ("import definitely_missing_requirement_84fd", "environment_error"),
    ("import pytest\n@pytest.mark.skip\ndef test_skip(): pass", "no_tests_executed"),
    ("import time\ndef test_wait(): time.sleep(60)", "timed_out"),
])
def test_missing_measurement_does_not_become_zero_or_run_mutants(tiny_repo, monkeypatch, test, status):
    path = tiny_repo / "tests/test_calc.py"
    if test is None:
        path.unlink()
    else:
        path.write_text(test)
    if status == "timed_out":
        monkeypatch.setattr(api, "COVERAGE_TIMEOUT_S", 1)
    monkeypatch.setattr(engine, "execute", lambda *a: pytest.fail("mutation ran on a broken baseline"))
    rep = api.analyze(request(tiny_repo, [], ["mutation", "no_coverage", "empty_tests"]))
    side = rep.meta["analysis"]["patches"]["head"]
    assert not rep.meta["analysis"]["complete"] and side["tests"]["status"] == status
    assert side["coverage"] is None and side["mutation"] is None
    assert rep.checks_run == ["empty_tests"] and [p.check for p in rep.scores["head"].parts] == rep.checks_run
    assert not any(f.check == "no_coverage" for f in rep.findings)


def test_working_files_in_unborn_repository_without_python(tmp_path):
    git(tmp_path, "init", "-q")
    write_files(tmp_path, {"data.txt": "valid non-Python project\n"})
    rep = api.analyze(request(tmp_path, [], ["mutation", "empty_tests"]))
    info = rep.meta["analysis"]["patches"]["head"]
    assert info["scope"] == "no_python_files" and info["tests"]["status"] == "not_run"
    assert not info["complete"] and rep.checks_run == [] and rep.scores == {}


def test_passing_unrelated_tests_are_not_coverage_or_a_mutation_sample(tiny_repo):
    (tiny_repo / "tests/test_calc.py").write_text("def test_constant():\n    assert True\n")
    rep = api.analyze(request(tiny_repo, [], ["mutation", "no_coverage"]))
    info = rep.meta["analysis"]["patches"]["head"]
    assert info["tests"]["executed"] == 1 and info["coverage"] == {"total_statements": 1, "covered_statements": 0}
    assert info["mutation"]["executed"] == info["mutation"]["budget"] == info["mutation"]["covering_tests"] == 0
    assert not info["complete"] and info["skipped_checks"] == {"mutation": "no_covered_candidates"}


def test_partial_compare_keeps_other_side_and_persists_warning(tiny_repo):
    write_files(tiny_repo, {"new/test_smoke.py": "def test_smoke(): pass"})
    git(tiny_repo, "add", "new")
    git(tiny_repo, "commit", "-qm", "new project")
    rep = api.analyze(request(tiny_repo, ["HEAD~300", "HEAD"], ["empty_tests"], project_dir=Path("new")))
    loaded = Report.model_validate_json(rep.model_dump_json())
    analysis = loaded.meta["analysis"]
    assert not analysis["complete"] and analysis["patches"]["A"]["scope"] == "project_missing"
    assert analysis["patches"]["B"]["complete"] and list(loaded.scores) == ["B"]
    assert [f.file for f in loaded.findings] == ["new/test_smoke.py"]
    assert analysis["warnings"] == [{"code": "ref_depth_clamped", "patch": "A", "requested_ref": "HEAD~300",
                                      "effective_ref": "HEAD~1", "sha": loaded.refs["A"], "available_first_parent_steps": 1}]


def test_ui_can_cancel_while_baseline_tests_are_running(tiny_repo, monkeypatch):
    write_files(tiny_repo, {"tests/test_calc.py": "import time\ndef test_long(): time.sleep(60)\n"})
    stop = Event()
    timer = Timer(0.5, stop.set)

    def progress(stage, done, total):
        if stage == "coverage" and done == 0:
            timer.start()

    progress.cancel_event = stop
    monkeypatch.setattr(api, "COVERAGE_TIMEOUT_S", 5)
    with pytest.raises(GreenlineError, match="cancelled"):
        api.analyze(request(tiny_repo, [], ["mutation"]), progress)
    timer.join()


def test_same_revision_runs_tests_and_mutation_only_once(tiny_repo, monkeypatch):
    stages = []
    original = api.measure
    calls = []

    def measured(*args, **kwargs):
        calls.append(args[3])
        return original(*args, **kwargs)

    monkeypatch.setattr(api, "measure", measured)
    rep = api.analyze(request(tiny_repo, ["patch", git(tiny_repo, "rev-parse", "patch")],
                              ["mutation", "no_coverage"], max_mutants=1), lambda *ev: stages.append(ev))
    info = rep.meta["analysis"]
    assert calls == ["A"] and info["same_revision"] and rep.scores["A"] == rep.scores["B"]
    assert info["patches"]["B"]["mutation"] == info["patches"]["A"]["mutation"]
    assert rep.meta["mutants"]["executed"] == 1 and info["patches"]["B"]["reused_from"] == "A"
    assert {f.patch for f in rep.findings if f.check == "no_coverage"} == {"A", "B"}
    assert (f"mutation:A:{rep.refs['A']}", 0, 1) in stages


def test_compare_uses_each_src_tree_and_both_sides_get_the_same_auto_budget(tmp_path):
    repo = tmp_path / "версії з пробілами"
    repo.mkdir()
    git(repo, "init", "-qb", "trunk")
    # Mimic a path-based editable install (.pth points at the developer's unrelated checkout).
    foreign = tmp_path / "other checkout"
    write_files(foreign, {"example_pkg/__init__.py": "def value(): return -1"})
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "example-editable.pth").write_text(str(foreign) + "\n", encoding="utf-8")
    for value, count in [(1, 1), (2, 9)]:
        write_files(repo, {"src/example_pkg/__init__.py": f"def value():\n    return {value}\n",
            "conftest.py": f"import site\nsite.addsitedir({str(site)!r})\n",
            "tests/test_pkg.py": "import pytest, example_pkg\nfrom pathlib import Path\n"
                f"@pytest.mark.parametrize('case', range({count}))\ndef test_value(case):\n"
                "    assert Path(example_pkg.__file__).resolve().is_relative_to(Path.cwd() / 'src')\n"
                f"    assert example_pkg.value() == {value}\n"
                "def test_unrelated():\n    assert 1\n"})
        git(repo, "add", ".")
        git(repo, "commit", "-qm", f"v{value}")
    rep = api.analyze(request(repo, ["trunk~1", "trunk"], ["mutation", "no_coverage"]))
    assert rep.meta["analysis"]["complete"]
    for name, count in [("A", 1), ("B", 9)]:
        info = rep.meta["analysis"]["patches"][name]
        assert info["tests"] == {"status": "passed", "collected": count + 1, "executed": count + 1}
        assert info["coverage"] == {"covered_statements": 1, "total_statements": 1}
        m = info["mutation"]
        assert m["mode"] == "auto" and m["budget"] == 30 and m["covering_tests"] == count
        assert m["killed"] == m["executed"] == min(m["budget"], m["eligible_candidates"]) > 0
