from pathlib import Path

from conftest import write_files

from greenline.detectors import crap, empty_tests, no_coverage
from greenline.models import Context, PatchCtx

SRC = '''"""module docstring"""
import os


def tested(x):
    """doc"""
    y = x + 1
    return y


def surcharge(w, u, v, t):
    s = 0
    if w > 20 and u:
        s += 12
    elif w > 10:
        s += 4
    if v and t > 100:
        s -= 2
    elif t < 20:
        s += 3
    if s < 0:
        return 0
    return s
'''
TESTS = '''import pytest


def test_ok():
    assert tested(1) == 2


def test_nothing():
    tested(1)


def test_trivial():
    r = tested(1)
    assert r is not None
    assert True


def test_swallow():
    try:
        assert tested(1) == 3
    except Exception:
        pass


def test_raises():
    with pytest.raises(ValueError):
        tested("x")


def test_self_compare():
    m = object()
    assert m == m
'''


def make_ctx(tmp_path: Path, covered: dict[int, list[str]]) -> Context:
    write_files(tmp_path, {"pkg/mod.py": SRC, "tests/test_mod.py": TESTS})
    changed = {"pkg/mod.py": list(range(1, 25)), "tests/test_mod.py": list(range(1, 40))}
    return Context(repo_root=tmp_path, base_ref="b", checks=["crap"], seed=0, cache_dir=tmp_path,
                   coverage={"B": {"pkg/mod.py": covered}},
                   patches=[PatchCtx(name="B", ref="r", worktree=tmp_path, changed=changed)])


def test_no_coverage_groups_untested_statements(tmp_path: Path):
    ctx = make_ctx(tmp_path, {7: ["t"], 8: ["t"]})  # tested() body covered, surcharge() not
    findings = no_coverage.detect(ctx)
    assert [(f.file, f.lines, f.severity) for f in findings] == [("pkg/mod.py", (12, 23), "medium")]
    assert "surcharge()" in findings[0].why  # docstrings, imports and def lines never count


def test_no_coverage_reports_one_finding_per_function(tmp_path: Path):
    # Lines 12, 13 and 17 of surcharge() are tested, the rest is not: still one finding, which names
    # exactly the untested lines instead of splitting the function into several small findings.
    ctx = make_ctx(tmp_path, {7: ["t"], 8: ["t"], 12: ["t"], 13: ["t"], 17: ["t"]})
    finding, = no_coverage.detect(ctx)
    assert finding.lines == (14, 23) and finding.severity == "medium"
    assert finding.why == "9 changed statement(s) in surcharge() run in no test (lines 14-16, 18-23)"
    assert "    ..." in finding.snippet  # the tested line 17 is left out of the snippet


def test_crap_flags_untested_complex_function_only(tmp_path: Path):
    untested = crap.detect(make_ctx(tmp_path, {7: ["t"], 8: ["t"]}))
    assert [(f.lines, f.severity) for f in untested] == [((11, 23), "high")]
    assert untested[0].why.startswith("CRAP 72 (CC 8, coverage 0%)")
    all_lines = {line: ["t"] for line in range(1, 25)}
    assert crap.detect(make_ctx(tmp_path, all_lines)) == []  # same code, tested: fine
    assert crap.crap_score(7, 0.0) == 56 and crap.crap_score(7, 1.0) == 7


def test_empty_tests_kinds(tmp_path: Path):
    found = {f.why.split("()")[0]: f.severity for f in empty_tests.detect(make_ctx(tmp_path, {}))}
    assert found == {"test_nothing": "medium", "test_trivial": "medium", "test_swallow": "high",
                     "test_self_compare": "medium"}


def test_unchanged_test_is_not_checked(tmp_path: Path):
    ctx = make_ctx(tmp_path, {})
    ctx.patches[0].changed["tests/test_mod.py"] = [5]  # only test_ok's assert changed
    assert empty_tests.detect(ctx) == []
