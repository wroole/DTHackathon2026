from pathlib import Path

import pytest

from greenline import git as g
from greenline.coverage_map import build_coverage_map
from greenline.models import Context, MutantSpec, PatchCtx
from greenline.mutator import engine

# tiny_repo patch calc.py:  2 "    total = a + b"   7 "    if total >= 100:" (untested)


def spec(sid: str, line: int, col: int, end_col: int, original: str, replacement: str,
         origin: str = "rule") -> MutantSpec:
    return MutantSpec(id=sid, patch="B", file="calc.py", line=line, col=col, end_line=line,
                      end_col=end_col, original=original, replacement=replacement,
                      operator=f"{original}->{replacement}", origin=origin)


@pytest.fixture
def ctx(tiny_repo: Path, tmp_path: Path):
    with g.worktree(tiny_repo, g.resolve_ref(tiny_repo, "patch")) as wt:
        cov = build_coverage_map(wt, ["calc.py"], 60)
        yield Context(repo_root=tiny_repo, base_ref="main", checks=["mutation"], seed=0,
                      cache_dir=tmp_path / "cache", coverage={"B": cov},
                      patches=[PatchCtx(name="B", ref="patch", worktree=wt,
                                        changed={"calc.py": [2, 3, 6, 7, 8, 9]})])


def test_apply_spec_char_and_byte_columns():
    text = "x = 'é'; y = a + b\n"
    char_col = text.index("+")
    byte_col = len(text[:char_col].encode())
    for col in (char_col, byte_col):
        assert engine.apply_spec(text, spec("s", 1, col, col + 1, "+", "-")) == "x = 'é'; y = a - b\n"
    assert engine.apply_spec(text, spec("s", 1, 0, 1, "+", "-")) is None  # stale span


def test_execute_statuses_and_isolation(ctx: Context, monkeypatch):
    monkeypatch.setattr(engine, "MUTANT_TIMEOUT_S", 3.0)
    specs = [
        spec("m-kill", 2, 14, 15, "+", "-"),                      # add(1, 2) == 3 catches it
        spec("m-surv", 2, 12, 17, "a + b", "b + a", origin="llm"),  # equivalent: survives
        spec("m-stale", 2, 12, 13, "z", "y"),                     # span doesn't hold "z"
        spec("m-hang", 2, 12, 17, "a + b", "__import__('time').sleep(60)"),
        spec("m-uncov", 7, 13, 15, ">=", ">"),                    # no covering test: not executed
    ]
    progress = []
    results = engine.execute(specs, ctx, on_progress=lambda *a: progress.append(a), max_workers=2)
    assert [(r.spec.id, r.status) for r in results] == [
        ("m-hang", "timeout"), ("m-kill", "killed"), ("m-stale", "error"), ("m-surv", "survived")]
    assert progress[-1] == ("mutation", 4, 4)
    assert "a + b" in (ctx.patches[0].worktree / "calc.py").read_text()  # shared worktree untouched

    findings = engine.results_to_findings(results, ctx)
    assert len(findings) == 1
    f = findings[0]
    assert (f.check, f.lines, f.source, f.severity) == ("mutation", (2, 2), "mechanical", "medium")
    assert f.evidence[0].tests == ["tests/test_calc.py::test_add"]
    assert "-    total = a + b" in f.evidence[0].diff and "+    total = b + a" in f.evidence[0].diff
