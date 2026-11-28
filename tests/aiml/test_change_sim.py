import ast
import json
import os
from types import SimpleNamespace

import pytest

from greenline.detectors import get_detector
from greenline.detectors.change_sim import simulate_patch
from greenline.models import Context, CounterexampleEv, PatchCtx


needs_runner = pytest.mark.skipif(not hasattr(os, "killpg"), reason="Backend runner needs POSIX process groups")


SOURCE = (
    "def create(total: int):\r\n    return total > 100\r\n"
    "def update(total: int):\r\n    return total > 100\r\n"
)


def observation(total, a, b, returncode=0, timed_out=False):
    row = {"input": {"total": total}, "outputs": {"r.py:create": a, "r.py:update": b}}
    return SimpleNamespace(
        returncode=returncode,
        timed_out=timed_out,
        stdout_tail="unrelated output\nGREENLINE_SIM " + json.dumps(row),
    )


def test_only_changed_occurrence_is_edited_in_a_clean_copy(tmp_path):
    root = tmp_path / "worktree"
    root.mkdir()
    original = SOURCE.encode("utf-8")
    (root / "r.py").write_bytes(original)
    scripts = []

    def runner(worktree, code, timeout_s):
        assert worktree != root and timeout_s > 0
        assert not (worktree / "side_effect").exists()
        scripts.append(code)
        ast.parse(code)
        data = (worktree / "r.py").read_bytes()
        if len(scripts) == 1:
            assert data == original
            (worktree / "side_effect").touch()
            return observation(150, True, True)
        assert data == original[:original.rindex(b"100")] + b"200\r\n"
        return observation(150, True, False)

    findings = simulate_patch("B", root, {"r.py": [4]}, 12, runner)
    assert len(scripts) == 2 and scripts[0] == scripts[1]
    assert (root / "r.py").read_bytes() == original
    assert findings[0]["check"] == "change_sim"
    assert findings[0]["evidence"][-1] == {
        "kind": "counterexample", "change": "100 -> 200 in r.py:4 only",
        "input": {"total": 150}, "outputs": {"r.py:create": True, "r.py:update": False},
    }


def test_existing_disagreement_is_not_attributed_to_the_edit(tmp_path):
    (tmp_path / "r.py").write_bytes(SOURCE.encode())
    calls = []

    def runner(worktree, code, timeout_s):
        calls.append(worktree)
        return observation(110, True, False)

    findings = simulate_patch("B", tmp_path, {"r.py": [2]}, 0, runner)
    assert len(calls) == 1
    assert findings[0]["evidence"][-1]["change"] == "No edit: original paths already disagree"


@pytest.mark.parametrize("edited", [
    observation(151, False, True),  # Not an input on which the originals agreed.
    observation(150, True, False),  # Only the untouched path changed its answer.
    observation(150, True, True),
    observation(150, True, False, returncode=1),
    observation(150, True, False, timed_out=True),
    SimpleNamespace(timed_out=False, returncode=0, stdout_tail="GREENLINE_SIM {truncated"),
])
def test_no_counterexample_without_two_comparable_completed_observations(tmp_path, edited):
    (tmp_path / "r.py").write_bytes(SOURCE.encode())
    runs = iter([observation(150, True, True), edited])
    assert simulate_patch("B", tmp_path, {"r.py": [2]}, 0, lambda *args: next(runs)) == []


def test_centralized_patch_needs_no_runner_call(tmp_path):
    (tmp_path / "r.py").write_text("def dispatch(total): return total > 100\n", encoding="utf-8")
    assert simulate_patch("A", tmp_path, {"r.py": [1]}, 0, None) == []


@pytest.mark.parametrize("defect", [
    "missing_control", "different_background", "control_drift", "steady_peer", "peer_drift",
    "new_output_outside_controls", "unverified_boundary_value", "wrong_baseline_side",
])
def test_mixed_returns_need_stable_distinguishing_controls_and_the_same_other_inputs(tmp_path, defect):
    (tmp_path / "r.py").write_bytes(SOURCE.encode())

    def transcript(edited):
        lines = []
        for total in (99, 150, 201):
            if defect == "missing_control" and edited and total == 201:
                continue
            urgent = defect == "different_background" and total == 99
            label = "high" if total > (200 if edited else 100) else "low"
            fee = 0 if total > 100 else 5
            if defect == "steady_peer":
                fee = 5
            if defect == "peer_drift" and edited and total == 150:
                fee = 5
            if defect == "control_drift" and edited and total == 99:
                label = "drift"
            if defect == "new_output_outside_controls" and edited and total == 150:
                label = "other"
            if defect == "wrong_baseline_side" and not edited and total == 150:
                label = "low"
            n = 98 if defect == "unverified_boundary_value" and total == 99 else total
            row = {
                "input": {"total": n, "urgent": urgent},
                "boundary": {"field": ["total"], "value": total},
                "mixed_returns": True,
                "outputs": {"r.py:create": label, "r.py:update": fee},
            }
            lines.append("GREENLINE_SIM " + json.dumps(row))
        return SimpleNamespace(returncode=0, timed_out=False, stdout_tail="\n".join(lines))

    runs = iter([transcript(False), transcript(True)])
    assert simulate_patch("B", tmp_path, {"r.py": [2]}, 0, lambda *args: next(runs)) == []


@needs_runner
def test_unannotated_factory_and_decreasing_threshold_compare_the_measured_sides(tmp_path):
    from greenline.runner import run_python

    (tmp_path / "factories.py").write_text(
        "from types import SimpleNamespace\ndef make_order(total=0): return SimpleNamespace(total=total)\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text('[tool.greenline.sim]\nfactory="factories:make_order"\n', encoding="utf-8")
    (tmp_path / "r.py").write_text(
        'def create(order): return "low" if order.total <= -10 else "high"\n'
        'def fee(request): return 3 if -10 >= request.total else 8\n',
        encoding="utf-8",
    )
    finding, = simulate_patch("B", tmp_path, {"r.py": [1]}, 0, run_python)
    witness = finding["evidence"][-1]
    assert witness["input"] == {"order": {"total": -15}}
    assert witness["change"] == "-10 -> -20 in r.py:1 only"
    assert witness["outputs"]["r.py:create"]["before"] == "low"
    assert witness["outputs"]["r.py:create"]["after"] == "high"
    fee = witness["outputs"]["r.py:fee"]
    assert fee["before"] == fee["after"] == fee["controls"]["low"]["output"] == 3


@needs_runner
def test_numeric_boundary_with_backend_runner(tmp_path):
    from greenline.runner import run_python

    pytest.importorskip("hypothesis")
    (tmp_path / "r.py").write_bytes(SOURCE.encode())
    findings = simulate_patch("B", tmp_path, {"r.py": [2]}, 0, run_python)
    witness = findings[0]["evidence"][-1]
    assert 100 < witness["input"]["total"] <= 200
    assert witness["outputs"] == {"r.py:create": False, "r.py:update": True}


@needs_runner
def test_reordered_parameters_do_not_invent_a_baseline_disagreement(tmp_path):
    from greenline.runner import run_python

    pytest.importorskip("hypothesis")
    source = (
        "def create(total: int, count: int): return total > 100\n"
        "def update(count: int, total: int): return total > 100\n"
    )
    (tmp_path / "r.py").write_text(source, encoding="utf-8")
    findings = simulate_patch("B", tmp_path, {"r.py": [1]}, 0, run_python)
    witness = findings[0]["evidence"][-1]
    assert witness["change"] == "100 -> 200 in r.py:1 only"
    assert 100 < witness["input"]["total"] <= 200
    assert witness["outputs"] == {"r.py:create": False, "r.py:update": True}


@needs_runner
def test_change_sim_alone_compares_frozen_objects_and_keyword_only_arguments(tmp_path):
    pytest.importorskip("hypothesis")
    source = (
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\nclass Order:\n    total: float\n"
        "def create(order: Order, n: int) -> bool: return order.total > 100\n"
        "def update(n: int, *, request: Order) -> bool: return request.total > 100\n"
    )
    (tmp_path / "orders.py").write_text(source, encoding="utf-8")
    patch = PatchCtx(name="head", ref="head", worktree=tmp_path, changed={"orders.py": [5]})
    ctx = Context(
        repo_root=tmp_path,
        base_ref="main",
        patches=[patch],
        coverage={},
        checks=["change_sim"],
        seed=0,
        cache_dir=tmp_path.parent / "cache",
    )
    findings = get_detector("change_sim")(ctx)
    assert len(findings) == 1 and findings[0].check == "change_sim"
    witness = next(ev for ev in findings[0].evidence if isinstance(ev, CounterexampleEv))
    assert witness.change == "100 -> 200 in orders.py:5 only"
    assert 100 < float(witness.input["order"]["total"]["$float"]) <= 200
    assert witness.outputs == {"orders.py:create": False, "orders.py:update": True}


@needs_runner
def test_project_folder_code_is_run_from_inside_that_folder(tmp_path):
    # A repo that holds several projects: svc/ imports its sibling module as `helpers`, which only
    # works when the code runs from inside svc/, as it does with --project-dir svc.
    from pathlib import Path

    from greenline.runner import run_python

    pytest.importorskip("hypothesis")
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "helpers.py").write_text("LIMIT = 100\n")
    (tmp_path / "svc" / "r.py").write_bytes(("import helpers\r\n" + SOURCE).encode())
    findings = simulate_patch("B", tmp_path, {"svc/r.py": [3]}, 0, run_python, project_dir=Path("svc"))
    witness = findings[0]["evidence"][-1]
    assert 100 < witness["input"]["total"] <= 200
    assert witness["outputs"] == {"svc/r.py:create": False, "svc/r.py:update": True}
