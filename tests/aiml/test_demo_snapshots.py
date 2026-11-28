"""Frontend's demo snapshots. Only Backend's runner executes their tests."""

import os
import shutil
from difflib import unified_diff
from pathlib import Path

import pytest

from greenline.detectors import get_detector
from greenline.detectors.duplication import duplication_findings, patch_sources
from greenline.detectors.scattering import rule_groups
from greenline.git import parse_diff
from greenline.models import AnalysisRequest, Context, CounterexampleEv, PatchCtx
from greenline.mutator.operators import generate, patch_specs
from greenline.mutator.spans import SourceSpans, Span, read_source
from greenline.scoring import score


@pytest.fixture
def demo():
    root = Path(os.environ.get("GREENLINE_DEMO_SNAPSHOTS", "demo-repo"))
    if not (root / "patch_b").is_dir():
        pytest.skip("Frontend demo snapshots not in checkout; set GREENLINE_DEMO_SNAPSHOTS")
    return root


def test_demo_b_has_real_threshold_clones_scattering_and_mutable_tokens(demo):
    changed = {f"dispatch/{name}.py": [9] for name in ("invoice", "shipping", "pricing")}
    root = demo / "patch_b"
    sources = patch_sources(root, changed)
    groups = rule_groups(sources, changed)
    threshold = next(g for g in groups if (g.attribute, g.operator, g.value) == ("total", ">", 100))
    assert {(file, 9) for file in changed} <= {(p.file, p.span.line) for p in threshold.places}
    clones = duplication_findings("B", sources, changed)
    assert any("order.total > 100" in f["snippet"] for f in clones)
    specs = patch_specs("B", root, changed, seed=0)
    for file in changed:
        edits = [m for m in specs if m["file"] == file]
        assert len(edits) == 2
        assert all(m["line"] == 9 and m["original"] in (">", "100") for m in edits)


def test_demo_a_has_no_scattered_threshold_or_cloned_threshold_comparison(demo):
    changed = {f"dispatch/{name}.py": [8, 9, 10] for name in ("rules", "pricing", "invoice", "shipping")}
    sources = patch_sources(demo / "patch_a", changed)
    assert not rule_groups(sources, changed)
    clones = duplication_findings("A", sources, changed)
    assert all("order.total >" not in f["snippet"] for f in clones)


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="Backend runner needs POSIX process groups")
@pytest.mark.parametrize("name", ["A", "B"])
def test_demo_change_sim_uses_actual_path_outputs_and_boundary_controls(demo, tmp_path, name):
    tree = tmp_path / name
    overlay = demo / f"patch_{name.lower()}"
    shutil.copytree(demo / "base", tree)
    shutil.copytree(overlay, tree, dirs_exist_ok=True)
    diff = []
    for path in sorted(overlay.rglob("*.py")):
        file = path.relative_to(overlay).as_posix()
        original = demo / "base" / file
        before = original.read_text(encoding="utf-8").splitlines(True) if original.is_file() else []
        after = path.read_text(encoding="utf-8").splitlines(True)
        diff.extend(unified_diff(before, after, fromfile=f"a/{file}", tofile=f"b/{file}", n=0))
    patch = PatchCtx(name=name, ref=f"patch-{name.lower()}", worktree=tree, changed=parse_diff("".join(diff)))
    ctx = Context(
        repo_root=tree,
        base_ref="main",
        patches=[patch],
        checks=["change_sim"],
        coverage={},
        seed=0,
        cache_dir=tmp_path / "cache",
    )
    findings = get_detector("change_sim")(ctx)
    if name == "A":
        assert findings == []
        assert score(findings, [], checks_run=ctx.checks).total == 0
        return
    finding, = findings
    witness = next(e for e in finding.evidence if isinstance(e, CounterexampleEv))
    assert witness.change == "100 -> 200 in dispatch/invoice.py:9 only"
    assert witness.input["order"]["total"] == {"$float": "150.0"}
    assert witness.input["order"]["urgent"] is False
    invoice = witness.outputs["dispatch/invoice.py:invoice_shipping_label"]
    assert invoice["before"] == "FREE" and invoice["after"] == "STANDARD"
    for side, total, label in [("low", 99, "STANDARD"), ("high", 201, "FREE")]:
        order = dict(witness.input["order"], total={"$float": str(float(total))})
        assert invoice["controls"][side] == {"input": {"order": order}, "output": label}
    shipping = witness.outputs["dispatch/shipping.py:select_tier"]
    assert shipping["before"] == shipping["after"] == shipping["controls"]["high"]["output"] == "free"
    fee = witness.outputs["dispatch/pricing.py:delivery_fee"]
    assert fee["before"] == fee["after"] == {"$float": "0.0"}
    assert fee["controls"]["low"]["output"] == {"$float": "5.0"}
    assert score(findings, [], checks_run=ctx.checks).total == 20
    repeated, = get_detector("change_sim")(ctx)
    assert repeated.model_dump_json() == finding.model_dump_json()
    assert (tree / "dispatch" / "invoice.py").read_bytes() == (overlay / "dispatch" / "invoice.py").read_bytes()


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="Backend runner needs POSIX process groups")
@pytest.mark.parametrize(("name", "file", "lines", "test_name", "outcomes"), [
    ("A", "dispatch/rules.py", [9], "test_free_delivery_boundary", [("ROR", ">=", 1)]),
    ("B", "dispatch/shipping.py", [9, 10], "test_free_delivery_large_order", [("ROR", ">=", 0), ("SDL", "None", 1)]),
], ids=["centralized-with-boundary", "copied-without-boundary"])
def test_demo_generated_mutants_against_their_covering_tests(demo, tmp_path, name, file, lines, test_name, outcomes):
    from greenline.coverage_map import build_coverage_map
    from greenline.runner import run_tests

    original = tmp_path / "original"
    shutil.copytree(demo / "base", original)
    shutil.copytree(demo / f"patch_{name.lower()}", original, dirs_exist_ok=True)
    coverage = build_coverage_map(original, [file], timeout_s=60)
    test_id = f"tests/test_dispatch.py::{test_name}"
    for line in lines:
        assert coverage[file][line] == [test_id]
    patch = PatchCtx(name=name, ref=f"patch-{name.lower()}", worktree=original, changed={file: lines})
    ctx = Context(
        repo_root=original,
        base_ref="main",
        patches=[patch],
        coverage={name: coverage},
        checks=["mutation"],
        seed=0,
        cache_dir=tmp_path / "cache",
    )
    specs = generate(ctx, ctx.seed)
    spans = SourceSpans(read_source(original, file))
    # A narrow generator/runner check, independent of the engine's scheduling and reporting.
    for operator, replacement, expected_exit in outcomes:
        spec = next(s for s in specs if s.operator == operator and s.replacement == replacement)
        span = Span(spec.line, spec.col, spec.end_line, spec.end_col)
        assert spans.text(span) == spec.original
        copy = tmp_path / operator
        shutil.copytree(original, copy)
        (copy / file).write_bytes(spans.replace(span, spec.replacement).encode("utf-8"))
        run = run_tests(copy, coverage[file][spec.line], timeout_s=30)
        assert not run.timed_out and run.returncode == expected_exit, (run.stdout_tail, run.stderr_tail)
        if expected_exit == 1:
            assert f"FAILED {test_id}" in run.stdout_tail
    assert read_source(original, file) == spans.source


def test_demo_mutation_survivor_via_backend(materialized_demo_repo):
    from greenline import api
    from greenline.git import resolve_ref

    repo = Path(os.environ.get("GREENLINE_DEMO_REPO", materialized_demo_repo))
    request = AnalysisRequest(repo=repo, refs=["patch-a", "patch-b"], checks=["mutation"], seed=0)
    report = api.analyze(request)
    if report.meta.get("stub"):
        pytest.skip("api.analyze returned its fixture; no end-to-end mutant was executed")
    assert report.refs["B"] == resolve_ref(repo, "patch-b")
    assert list(report.checks_run) == ["mutation"]
    assert any(
        f.patch == "B" and f.check == "mutation" and any(
            ev.kind == "mutant" and ev.status == "survived" and ev.tests for ev in f.evidence
        )
        for f in report.findings
    )
