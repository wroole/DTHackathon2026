"""Findings carry the code around the flagged lines, and cards show it with only the flagged lines highlighted."""
import re
from io import StringIO
from pathlib import Path

from rich.console import Console

from greenline import api
from greenline.context import MAX_FLAGGED, add_context
from greenline.models import AnalysisRequest, CodeContext, Context, Finding, PatchCtx, RelatedEv
from greenline.render.evidence import code_block

SOURCE = "".join(f"line {n}\n" for n in range(1, 101))  # a 100-line file: "line 1" ... "line 100"
_COLOR_CODES = re.compile(r"\x1b\[[0-9;]*m")


def finding(file: str, lines: tuple[int, int], related: list[RelatedEv] | None = None) -> Finding:
    return Finding(id="x", patch="B", check="crap", severity="low", file=file, lines=lines, why="w",
                   evidence=related or [])


def run(tmp_path: Path, findings: list[Finding]) -> list[Finding]:
    (tmp_path / "a.py").write_text(SOURCE)
    ctx = Context(repo_root=tmp_path, base_ref="b", checks=[], seed=0, cache_dir=tmp_path, coverage={},
                  patches=[PatchCtx(name="B", ref="r", worktree=tmp_path, changed={})])
    return add_context(findings, ctx)


def test_three_lines_before_and_after_a_finding_one_around_related_places(tmp_path):
    f, = run(tmp_path, [finding("a.py", (10, 11), [RelatedEv(file="a.py", lines=(50, 50))])])
    assert f.context == CodeContext(start=7, lines=[f"line {n}" for n in range(7, 15)])
    assert f.evidence[0].context == CodeContext(start=49, lines=["line 49", "line 50", "line 51"])


def test_edges_long_findings_and_missing_files(tmp_path):
    top, bottom, long, missing, outside = run(tmp_path, [
        finding("a.py", (1, 1)), finding("a.py", (100, 100)), finding("a.py", (5, 90)),
        finding("gone.py", (1, 1)), finding("../a.py", (1, 1))])
    assert top.context.start == 1 and top.context.lines[0] == "line 1"
    assert bottom.context.lines[-1] == "line 100" and len(bottom.context.lines) == 4
    assert len(long.context.lines) == 3 + MAX_FLAGGED + 3  # a long finding keeps only its first lines
    assert missing.context is None and outside.context is None  # no crash, just no context


def test_a_real_analysis_saves_the_code_around_each_finding(tiny_repo, tmp_path):
    rep = api.analyze(AnalysisRequest(repo=tiny_repo, refs=["patch"], checks=["no_coverage"],
                                      cache_dir=tmp_path / "cache"))
    f, = rep.findings  # ship() in calc.py is not tested
    first, last = f.lines
    assert f.context.start <= first and last < f.context.start + len(f.context.lines)
    assert "def ship(total):" in f.context.lines  # a line before the flagged ones


def test_only_the_flagged_lines_are_highlighted_without_any_arrow():
    context = CodeContext(start=8, lines=["a = 1", "if a:", "    b = 2", "c = 3"])
    console = Console(file=StringIO(), force_terminal=True, color_system="256", width=60, legacy_windows=False, no_color=False)
    console.print(code_block(context, (9, 10)))
    rows = console.file.getvalue().splitlines()
    assert ["48;5;" in row for row in rows] == [False, True, True, False]  # background on 9 and 10 only
    plain = [_COLOR_CODES.sub("", row) for row in rows]
    assert plain == [" 8 a = 1", " 9 if a:", "10     b = 2", "11 c = 3"]  # numbers and code, no arrow
