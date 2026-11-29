from pathlib import Path

import pytest
from conftest import write_files

from greenline import git as g
from greenline.coverage_map import build_coverage_map
from greenline.errors import GreenlineError


def test_map_uses_node_ids_and_only_requested_files(tiny_repo: Path):
    with g.worktree(tiny_repo, g.resolve_ref(tiny_repo, "patch")) as wt:
        cov = build_coverage_map(wt, ["calc.py"], timeout_s=60)
        assert not (wt / ".coverage").exists()  # data stays outside the worktree
    assert list(cov) == ["calc.py"]
    assert cov["calc.py"][2] == ["tests/test_calc.py::test_add"]  # add() body is tested
    assert 7 not in cov["calc.py"]                                 # ship() body is not


def test_failing_base_tests_stop_the_run(tmp_path: Path):
    write_files(tmp_path, {"test_x.py": "def test_bad():\n    assert 1 == 2\n"})
    with pytest.raises(GreenlineError) as e:
        build_coverage_map(tmp_path, ["test_x.py"], timeout_s=60)
    assert e.value.code == "tests_fail_on_base"
    assert str(tmp_path) not in e.value.detail["output_tail"]


def test_hanging_suite_is_a_timeout(tmp_path: Path):
    write_files(tmp_path, {"test_x.py": "import time\n\ndef test_hang():\n    time.sleep(60)\n"})
    with pytest.raises(GreenlineError) as e:
        build_coverage_map(tmp_path, ["test_x.py"], timeout_s=1)  # it sleeps 60 s: always a timeout
    assert e.value.code == "timeout"


def test_no_tests_gives_empty_map(tmp_path: Path):
    write_files(tmp_path, {"mod.py": "x = 1\n"})
    assert build_coverage_map(tmp_path, ["mod.py"], timeout_s=60) == {}


def test_repo_coveragerc_is_ignored(tmp_path: Path):
    write_files(tmp_path, {
        ".coveragerc": "[run]\ndynamic_context = test_function\nsource = nowhere\n",
        "mod.py": "def f():\n    return 1\n",
        "test_mod.py": "from mod import f\n\ndef test_f():\n    assert f() == 1\n",
    })
    assert build_coverage_map(tmp_path, ["mod.py"], 60)["mod.py"][2] == ["test_mod.py::test_f"]


def test_failure_detail_names_failing_tests(tmp_path: Path):
    from greenline import messages
    write_files(tmp_path, {"test_x.py": "def test_ok():\n    pass\n\ndef test_bad():\n    assert 1 == 2\n"})
    with pytest.raises(GreenlineError) as e:
        build_coverage_map(tmp_path, ["test_x.py"], 60, label="B")
    d = e.value.detail
    assert (d["patch"], d["reason"], d["failed"]) == ("B", "some tests failed", ["test_x.py::test_bad"])
    assert d["summary"].startswith("1 failed, 1 passed") and d["hint"] == ""
    text = "\n".join(messages.format_error_details("tests_fail_on_base", d))
    assert "Failing tests (1):" in text and "test_x.py::test_bad" in text and "assert 1 == 2" in text
    assert "patch B: some tests failed" in messages.format_error("tests_fail_on_base", d)


def test_failure_detail_hints_at_missing_dependency(tmp_path: Path):
    write_files(tmp_path, {"test_x.py": "import not_installed_pkg\n\ndef test_a():\n    pass\n"})
    with pytest.raises(GreenlineError) as e:
        build_coverage_map(tmp_path, ["test_x.py"], 60)
    d = e.value.detail
    assert d["returncode"] == 2 and "could not be imported" in d["reason"]
    assert d["failed"] == ["test_x.py"] and "pip install" in d["hint"]
    assert "not_installed_pkg" in d["output_tail"]


def test_failure_detail_when_test_setup_stops_the_run(tmp_path: Path):
    # A project's test setup can stop everything itself, e.g. when a service it needs is not running.
    write_files(tmp_path, {
        "conftest.py": "import pytest\n\ndef pytest_sessionstart(session):\n"
                       "    pytest.exit('Redis is not reachable at redis://127.0.0.1:56381/15')\n",
        "test_x.py": "def test_a():\n    pass\n",
    })
    with pytest.raises(GreenlineError) as e:
        build_coverage_map(tmp_path, ["test_x.py"], 60)
    d = e.value.detail
    assert d["reason"] == ("the project's test setup stopped the run: "
                           "Redis is not reachable at redis://127.0.0.1:56381/15")
    assert "service the tests need is not running" in d["hint"]


def test_tests_are_counted_while_they_run(tmp_path: Path):
    from greenline.coverage_map import measure

    tests = "".join(f"def test_{i}():\n    __import__('time').sleep(0.15)\n\n" for i in range(6))
    write_files(tmp_path, {"calc.py": "def f():\n    return 1\n", "test_calc.py": tests})
    seen = []
    run = measure(tmp_path, ["calc.py"], 60, on_tests=lambda done, total: seen.append((done, total)))
    assert run.tests["status"] == "passed" and run.tests["collected"] == 6
    assert all(total == 6 for _, total in seen)                 # the real total, known before the tests run
    assert len(seen) >= 3 and seen == sorted(seen)               # it moved while they ran, never backwards


@pytest.mark.skipif(not hasattr(__import__("os"), "mkfifo"), reason="named pipes are POSIX-only")
def test_a_replaced_progress_file_cannot_hang_or_flood_greenline(tmp_path: Path):
    import os
    import time

    from greenline.coverage_map import _read_progress

    pipe, link = tmp_path / "pipe", tmp_path / "link"
    os.mkfifo(pipe)
    link.symlink_to("/dev/zero")
    for path in (pipe, link):
        started = time.monotonic()
        with pytest.raises(OSError):
            _read_progress(path)
        assert time.monotonic() - started < 1
    (tmp_path / "big").write_text("1 " + "9" * 10_000)
    assert len(_read_progress(tmp_path / "big")) == 64  # reads a few bytes, never the whole file
