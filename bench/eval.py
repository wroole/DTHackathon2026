"""Evaluate held-out change requests. Backend supplies real variant scores and its test runner."""

import math
import tempfile
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from greenline.llm.client import JsonClient
from greenline.llm.prompts import data_prompt
from .cases import oracle_source
from .generate import STYLES, Task, read_tasks, read_variant, valid_source


class ChangedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str


def midranks(values: list) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(order)
    first = 0
    while first < len(order):
        end = first + 1
        while end < len(order) and values[order[end]] == values[order[first]]:
            end += 1
        for index in order[first:end]:
            ranks[index] = (first + 1 + end) / 2
        first = end
    return ranks


def spearman(scores: list[int], breaks: list[bool]) -> float | None:
    if len(scores) < 2:
        return None
    center = (len(scores) + 1) / 2
    x = [rank - center for rank in midranks(scores)]
    y = [rank - center for rank in midranks(breaks)]
    scale = math.sqrt(sum(v * v for v in x) * sum(v * v for v in y))
    if not scale:
        return None
    return sum(a * b for a, b in zip(x, y)) / scale


def half_rate(groups: dict, size: int, high: bool) -> float | None:
    if size == 0:
        return None
    remaining = size
    broken = 0.0
    for score in sorted(groups, reverse=high):
        outcomes = groups[score]
        take = min(len(outcomes), remaining)
        # Split a tie proportionally; filename order must never change the conclusion.
        broken += take * sum(outcomes) / len(outcomes)
        remaining -= take
        if not remaining:
            break
    return broken / size


def summarize(rows: list[dict]) -> dict:
    measured = [row for row in rows if row["status"] == "measured"]
    groups = defaultdict(list)
    for row in measured:
        groups[row["score"]].append(row["broken"])
    n = len(measured)
    return {
        "measured": n,
        "excluded": len(rows) - n,
        "top_half_break_rate": half_rate(groups, n // 2, high=True),
        "bottom_half_break_rate": half_rate(groups, n // 2, high=False),
        "spearman": spearman([r["score"] for r in measured], [r["broken"] for r in measured]),
    }


def run_oracle(worktree: Path, production: dict[str, str], task: int, changed: bool, run_tests):
    worktree.mkdir()
    for file, source in production.items():
        (worktree / file).write_text(source, encoding="utf-8")
    oracle = "_greenline_oracle_test.py"
    (worktree / oracle).write_text(oracle_source(task, changed=changed), encoding="utf-8")
    return run_tests(worktree, [oracle], 30)


def grade_variant(task: Task, directory: Path, seed: int, client: JsonClient, score_variant, run_tests) -> dict:
    files = read_variant(directory)
    if Path(tempfile.gettempdir()).resolve().is_relative_to(directory.resolve()):
        raise ValueError("benchmark scratch directory must be outside the variant")
    with tempfile.TemporaryDirectory(prefix="greenline-bench-") as temp:
        base = Path(temp, "base")
        base.mkdir()
        for file, source in files.items():
            (base / file).write_text(source, encoding="utf-8")
        tests = sorted(file for file in files if file.startswith("test_"))
        # Hidden tests must not turn pytest's "no tests collected" into a green baseline.
        baseline = run_tests(base, tests, 30)
        if baseline.timed_out or baseline.returncode != 0:
            return {"status": "invalid_baseline"}
        production = {file: source for file, source in files.items() if file not in tests}
        before = run_oracle(Path(temp, "before"), production, task.number, False, run_tests)
        if before.timed_out or before.returncode != 0:
            return {"status": "invalid_baseline"}
        score = score_variant(directory, seed)
        if type(score) is not int or not 0 <= score <= 100:
            raise ValueError("expected a real per-variant greenline score in 0..100")

        edits = {}
        for file, source in production.items():
            prompt = data_prompt(
                "Apply the future change to this file if needed. Return the complete source of this file only.",
                {"spec": task.spec, "change": task.change, "file": file, "source": source},
            )
            answer = client.complete_json(prompt, ChangedFile, accept=lambda data: valid_source(data["source"]))
            edits[file] = answer["source"]
        result = run_oracle(Path(temp, "edited"), edits, task.number, True, run_tests)
        if result.timed_out or result.returncode not in (0, 1):
            return {"score": score, "status": "inconclusive"}
        return {"score": score, "status": "measured", "broken": result.returncode == 1}


def evaluate_dataset(dataset_dir: Path, tasks_path: Path, seed: int, client: JsonClient, score_variant, run_tests) -> dict:
    rows = []
    for task in read_tasks(tasks_path):
        for index in range(1, len(STYLES) + 1):
            name = f"task-{task.number:02}/v{index}"
            directory = dataset_dir / name
            if not directory.resolve().is_relative_to(dataset_dir.resolve()):
                raise ValueError("benchmark variant outside dataset")
            row = {"status": "missing"}
            if directory.is_dir():
                row = grade_variant(task, directory, seed, client, score_variant, run_tests)
            rows.append(dict(row, variant=name))
    return {"variants": rows, **summarize(rows)}
