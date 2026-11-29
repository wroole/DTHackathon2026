"""Importing other tools' findings (SARIF) into the report: shown, never scored, only on changed lines."""
import json
from pathlib import Path

import pytest

from greenline import api
from greenline.importers.sarif import MAX_FILE_BYTES, import_sarif
from greenline.models import AnalysisRequest, Context, PatchCtx

RUFF = Path(__file__).resolve().parent.parent / "fixtures" / "sarif" / "ruff_demo_patch_b.sarif"


def ruff_report(repo: Path, tmp_path: Path) -> Path:
    """The real Ruff report of the demo's patch B, pointed at this test's copy of the demo repo."""
    out = tmp_path / "ruff.sarif"
    out.write_text(RUFF.read_text().replace("file://__REPO__", repo.resolve().as_uri()))
    return out


def sarif(tmp_path: Path, results: list, name: str = "tool.sarif") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({"version": "2.1.0", "runs": [
        {"tool": {"driver": {"name": "semgrep"}}, "results": results}]}))
    return path


def result(uri: str, line, level: str = "error", text: str = "msg") -> dict:
    return {"ruleId": "R1", "level": level, "message": {"text": text}, "locations": [
        {"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": line}}}]}


def ctx_for(tmp_path: Path, changed: dict[str, list[int]]) -> Context:
    return Context(repo_root=tmp_path, base_ref="b", checks=[], seed=0, cache_dir=tmp_path, coverage={},
                   patches=[PatchCtx(name="B", ref="r", worktree=tmp_path, changed=changed)])


def test_real_ruff_report_on_the_demo_is_imported_but_not_scored(materialized_demo_repo, tmp_path):
    common = dict(repo=materialized_demo_repo, refs=["patch-b"], cache_dir=tmp_path / "cache",
                  checks=["empty_tests"])
    plain = api.analyze(AnalysisRequest(**common))
    rep = api.analyze(AnalysisRequest(**common, import_sarif=[ruff_report(materialized_demo_repo, tmp_path)]))
    external = [f for f in rep.findings if f.source == "external"]
    assert rep.external_tools == ["ruff"]
    # Ruff's "magic value" rule flags the hard-coded 100 in all three copies of the delivery rule.
    assert {"dispatch/invoice.py", "dispatch/pricing.py", "dispatch/shipping.py"} <= {f.file for f in external}
    assert all(f.check == "external" and f.rule_id == "PLR2004" and f.severity == "high" for f in external)
    assert rep.scores == plain.scores  # imported findings never change the score
    assert rep.meta["sarif"]["results_imported"] == len(external)


def test_paths_severity_and_untrusted_content(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n" * 10)
    path = sarif(tmp_path, [
        result("a.py", 2, "warning", "kept"),                     # changed line: kept
        result((tmp_path / "a.py").as_uri(), 3, "note", "absolute"),  # absolute file:// path: kept
        result("a.py", 9),                                        # not a changed line: dropped
        result("../outside.py", 2),                               # outside the repo: dropped
        result("https://example.com/a.py", 2),                    # not a file: dropped
        {"ruleId": "R2", "message": {"text": "no location"}},     # no location: dropped
        "not even an object",                                     # garbage: skipped, no crash
    ])
    findings, tools, counts = import_sarif([path], ctx_for(tmp_path, {"a.py": [2, 3]}))
    assert sorted((f.file, f.lines, f.severity, f.why) for f in findings) == [
        ("a.py", (2, 2), "medium", "kept"), ("a.py", (3, 3), "low", "absolute")]
    assert tools == ["semgrep"]
    assert counts == {"results_imported": 2, "results_invalid": 1, "results_outside_changes": 1,
                      "results_outside_repo": 3}


def test_broken_and_oversized_files_are_counted_not_fatal(tmp_path):
    broken = tmp_path / "broken.sarif"
    broken.write_text("{ not json")
    huge = tmp_path / "huge.sarif"
    with huge.open("wb") as f:
        f.truncate(MAX_FILE_BYTES + 1)
    findings, tools, counts = import_sarif([broken, huge], ctx_for(tmp_path, {}))
    assert (findings, tools) == ([], [])
    assert counts == {"files_invalid": 1, "files_too_large": 1, "results_imported": 0}


def test_compare_keeps_the_same_result_for_each_patch_with_its_own_id(tmp_path):
    path = sarif(tmp_path, [result("a.py", 2)])
    ctx = ctx_for(tmp_path, {"a.py": [2]})
    ctx.patches.append(PatchCtx(name="A", ref="r", worktree=tmp_path, changed={"a.py": [2]}))
    findings, _, _ = import_sarif([path], ctx)
    assert sorted(f.patch for f in findings) == ["A", "B"] and len({f.id for f in findings}) == 2


@pytest.mark.parametrize("line", [0, -1, "3", True])
def test_bad_line_numbers_are_skipped(tmp_path, line):
    path = sarif(tmp_path, [result("a.py", line)])
    findings, _, counts = import_sarif([path], ctx_for(tmp_path, {"a.py": [1, 2, 3]}))
    assert findings == [] and counts["results_outside_repo"] == 1


def test_terminal_escape_codes_from_a_report_are_neutralized(tmp_path):
    # A crafted report could try to clear the screen or fake output when greenline prints it.
    path = tmp_path / "evil.sarif"
    path.write_text(json.dumps({"runs": [{"tool": {"driver": {"name": "ev\x1b[31mil"}}, "results": [
        {"ruleId": "R\x07", "message": {"text": "line one\n\x1b[2Jline two" + "x" * 5000},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 1}}}]}]}]}))
    (f,), tools, _ = import_sarif([path], ctx_for(tmp_path, {"a.py": [1]}))
    assert "\x1b" not in f.why + f.tool + f.rule_id and "\x07" not in f.rule_id
    assert f.why.startswith("line one\n [2Jline two") and len(f.why) <= 2000
    assert tools == ["ev [31mil"]
