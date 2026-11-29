import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from bench.cases import INTERFACES, cases, oracle_source
from bench.eval import grade_variant, run_oracle, summarize
from bench.generate import Task, generate_dataset, read_tasks, valid_variant
from greenline.llm.client import JsonClient


TASK = "## 3. Login attempt lockout\n- **Spec:** Lock after five attempts.\n- **Future change request:** Tighten to three.\n"
FILES = {"solution.py": "from policy_auth import locked\n", "policy_auth.py": "def locked(n): return n >= 5\n",
         "test_auth.py": "def test_known_case(): assert True\n"}


def test_every_task_has_independent_changed_examples_and_unchanged_controls():
    for task, (names, _) in INTERFACES.items():
        old = {(name, args): answer for name, args, answer in cases(task, changed=False)}
        new = {(name, args): answer for name, args, answer in cases(task, changed=True)}
        assert old.keys() == new.keys()
        for name in names:
            keys = [key for key in old if key[0] == name]
            assert any(old[key] != new[key] for key in keys)
            assert any(old[key] == new[key] for key in keys)
        ast.parse(oracle_source(task, changed=True))


def test_frontend_tasks_are_supported():
    path = Path(os.environ.get("GREENLINE_BENCH_TASKS", "bench/tasks.md"))
    if not path.is_file():
        pytest.skip("Frontend bench/tasks.md not in checkout; set GREENLINE_BENCH_TASKS")
    tasks = read_tasks(path)
    assert [task.number for task in tasks] == list(INTERFACES)
    assert "1.4x" in tasks[3].change and " or " not in tasks[3].change


def test_five_generation_styles_withhold_change_request_and_replay_from_cache(tmp_path):
    tasks = tmp_path / "tasks.md"
    tasks.write_text(TASK, encoding="utf-8")
    prompts = []

    def transport(model, prompt):
        prompts.append(prompt)
        return json.dumps({"files": FILES})

    cache = tmp_path / "cache"
    client = JsonClient(cache, transport=transport)
    output = tmp_path / "data"
    paths = generate_dataset(tasks, output, client)
    assert len(paths) == len(set(prompts)) == 5
    assert all("Tighten to three" not in prompt for prompt in prompts)
    assert paths == generate_dataset(tasks, output, JsonClient(cache, transport=lambda *a: pytest.fail("network")))
    assert not valid_variant({"files": {**FILES, "../outside.py": "pass"}})
    assert not valid_variant({"files": {**FILES, "solution.py": "a = ("}})
    (paths[0] / "solution.py").write_text("# user edit", encoding="utf-8")
    with pytest.raises(FileExistsError):
        generate_dataset(tasks, output, JsonClient(cache, transport=lambda *a: pytest.fail("network")))


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="Backend runner needs POSIX process groups")
def test_passing_hidden_cases_do_not_make_an_empty_visible_suite_green(tmp_path):
    from greenline.runner import run_tests

    variant = tmp_path / "variant"
    variant.mkdir()
    source = "def quote_surcharge(fragile): return 450 if fragile else 0\nslip_surcharge = quote_surcharge\n"
    (variant / "solution.py").write_text(source, encoding="utf-8")
    (variant / "test_fees.py").write_text("# No collected tests.\n", encoding="utf-8")
    task = Task(9, "Packaging fee", "Charge 450 cents", "Charge 600 cents")
    result = grade_variant(
        task,
        variant,
        0,
        JsonClient(tmp_path / "cache", transport=lambda *a: pytest.fail("network")),
        lambda *args: pytest.fail("a variant with no original tests reached scoring"),
        run_tests,
    )
    assert result == {"status": "invalid_baseline"}


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="Backend runner needs POSIX process groups")
def test_changed_fee_oracle_catches_one_forgotten_entry_point(tmp_path):
    from greenline.runner import run_tests

    original = (
        "def quote_surcharge(fragile): return 450 if fragile else 0\n"
        "def slip_surcharge(fragile): return 450 if fragile else 0\n"
    )
    before = run_oracle(tmp_path / "before", {"solution.py": original}, 9, False, run_tests)
    assert not before.timed_out and before.returncode == 0, before.stdout_tail
    edited = {"solution.py": original.replace("450", "600", 1)}
    after = run_oracle(tmp_path / "edited", edited, 9, True, run_tests)
    assert not after.timed_out and after.returncode == 1, after.stdout_tail
    assert "slip_surcharge" in after.stdout_tail


@pytest.mark.parametrize(("exit_code", "timed_out", "status", "broken"), [
    (0, False, "measured", False), (1, False, "measured", True), (2, False, "inconclusive", None),
    (1, True, "inconclusive", None),
])
def test_grading_isolated_changes_uses_runner_and_never_counts_tool_failure_as_break(tmp_path, exit_code, timed_out, status, broken):
    variant = tmp_path / "variant"
    variant.mkdir()
    for name, source in FILES.items():
        (variant / name).write_text(source, encoding="utf-8")
    prompts = []

    def transport(model, prompt):
        prompts.append(prompt)
        assert "_greenline_oracle_test" not in prompt and "test_known_case" not in prompt
        return json.dumps({"source": "def locked(n): return n >= 3"})

    def runner(root, ids, timeout_s):
        assert root != variant and timeout_s > 0
        oracle = root / "_greenline_oracle_test.py"
        if root.name == "base":
            assert ids == ["test_auth.py"] and not oracle.exists()
            return SimpleNamespace(returncode=0, timed_out=False)
        hidden = oracle.read_text(encoding="utf-8")
        assert ids == [oracle.name] and not (root / "test_auth.py").exists()
        if root.name == "before":
            assert hidden == oracle_source(3, changed=False)
            return SimpleNamespace(returncode=0, timed_out=False)
        assert hidden == oracle_source(3, changed=True)
        return SimpleNamespace(returncode=exit_code, timed_out=timed_out)

    task = Task(3, "Lockout", "Five attempts", "Tighten to three")
    client = JsonClient(tmp_path / "cache", transport=transport)
    result = grade_variant(task, variant, 0, client, lambda path, seed: 42, runner)
    assert len(prompts) == 2 and result["status"] == status and result.get("broken") is broken
    assert (variant / "policy_auth.py").read_text(encoding="utf-8") == FILES["policy_auth.py"]
    assert not (variant / "_greenline_oracle_test.py").exists()


def test_statistics_handle_tied_scores_missing_data_and_undefined_correlation():
    rows = [{"status": "measured", "score": score, "broken": score > 2} for score in (1, 2, 3, 4)]
    summary = summarize([*rows, {"status": "missing"}])
    assert summary["measured"] == 4 and summary["excluded"] == 1
    assert summary["top_half_break_rate"] == 1 and summary["bottom_half_break_rate"] == 0
    assert summary["spearman"] == pytest.approx(0.894427)
    tied = summarize([dict(row, score=5) for row in rows])
    assert tied["top_half_break_rate"] == tied["bottom_half_break_rate"] == 0.5
    assert tied["spearman"] is None
