"""Concurrency limits and completion order are observable independently of wall-clock speed."""
import json
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event, Lock

import pytest

from greenline import runner
from greenline.llm.client import JsonClient, LLMError
from greenline.llm.explain import ExplanationAnswer, explain_records
from greenline.llm.scheduler import parallel_map
from greenline.models import Context, MutantResult, MutantSpec, PatchCtx
from greenline.mutator import engine


def test_api_limit_shared_by_independent_callers_and_cache_hits(tmp_path):
    lock = Lock()
    active = peak = calls = 0
    entered, release = Event(), Event()

    def transport(model, prompt):
        nonlocal active, peak, calls
        with lock:
            calls += 1
            active += 1
            peak = max(active, peak)
            if active == 2:
                entered.set()
        assert release.wait(5)
        with lock:
            active -= 1
        return '{"text":"ok"}'

    def request(index):
        return JsonClient(tmp_path, transport=transport).complete_json(str(index), ExplanationAnswer)

    with ThreadPoolExecutor(6) as pool:
        futures = [pool.submit(request, index) for index in range(6)]
        assert entered.wait(5)
        release.set()
        assert [f.result() for f in futures] == [{"text": "ok"}] * 6
    assert peak == 2 and calls == 6
    assert parallel_map(list(range(6)), request) == [{"text": "ok"}] * 6
    assert calls == 6


def test_parallel_explanations_bind_by_id_and_keep_progress_and_partial_cache(tmp_path):
    records = [dict(id=str(i), file=f"{i}.py", patch="A" if i % 2 else "B", lines=[1, 1],
                    check="no_coverage", source="mechanical", why="Untested", evidence=[]) for i in range(5)]
    finished = []
    def transport(model, prompt):
        data = json.loads(prompt.splitlines()[-2])
        time.sleep(0.03 if data["id"] == "0" else 0.005)
        finished.append(data["id"])
        return json.dumps({"text": f"See {data['file']}:1"})
    events = []
    client = JsonClient(tmp_path, transport=transport)
    explained = explain_records(records, {}, client, lambda d, t: events.append((d, t)))
    assert finished[0] != "0" and events == [(i, 5) for i in range(1, 6)]
    assert [item["id"] for item in explained] == [item["id"] for item in records]
    assert all(item["file"] + ":1" in item["explanation"]["text"] for item in explained)
    assert all("explanation" not in item for item in records)
    assert explain_records(records, {}, JsonClient(tmp_path, transport=lambda *a: pytest.fail("network"))) == explained  # from the cache


def test_cancel_does_not_start_remaining_api_tasks(tmp_path):
    event = Event()
    token = runner.analysis_cancel.set(event)
    calls = []
    def work(index):
        calls.append(index)
        event.set()
        return index
    try:
        with pytest.raises(CancelledError):
            parallel_map(list(range(100)), work)
    finally:
        runner.analysis_cancel.reset(token)
    assert len(calls) <= 2


def test_transient_transport_failures_have_a_finite_retry_budget(tmp_path):
    calls = []
    def fail(*args):
        calls.append(1)
        raise TimeoutError
    with pytest.raises(LLMError, match="network"):
        JsonClient(tmp_path, transport=fail).complete_json("x", ExplanationAnswer)
    assert len(calls) == 2


def test_one_env_limit_for_mixed_a_b_jobs_and_stable_results(tmp_path, monkeypatch):
    monkeypatch.setenv("GREENLINE_MUTATION_WORKERS", "2")
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 8)
    lock = Lock()
    active = peak = 0
    first_two, release = Event(), Event()
    seen = []
    ctx = Context(repo_root=tmp_path, base_ref="a", patches=[PatchCtx(name=p, ref=p, worktree=tmp_path,
                  changed={"calc.py": [2]}) for p in ("A", "B")],
                  coverage={p: {"calc.py": {2: ["test_id"]}} for p in ("A", "B")},
                  checks=["mutation"], seed=0, cache_dir=tmp_path / "cache")
    specs = [MutantSpec(id=str(i), patch="A" if i % 2 else "B", file="calc.py", line=2, col=0,
                       end_line=2, end_col=1, original="a", replacement="b", operator="test", origin="llm") for i in range(10)]

    def work(spec, wt, tests, project_dir, cancel, copies):  # copies: reusable project copies
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            seen.append(spec.patch)
            if active == 2:
                first_two.set()
        assert release.wait(5)
        time.sleep(0.005 if int(spec.id) % 2 else 0.01)
        with lock:
            active -= 1
        return MutantResult(spec=spec, status="timeout" if spec.id == "0" else "killed", tests=tests)

    monkeypatch.setattr(engine, "_run_one", work)
    events = []
    with ThreadPoolExecutor(1) as coordinator:
        future = coordinator.submit(engine.execute, specs, ctx, lambda *args: events.append(args))
        assert first_two.wait(5)
        release.set()
        results = future.result()
    assert peak == 2 and set(seen[:2]) == {"A", "B"}
    assert [r.spec.id for r in results] == sorted(s.id for s in specs)
    assert results[0].status == "timeout"  # pressure/timeouts are never counted as killed
    assert ("mutation:A:A", 5, 5) in events and ("mutation:B:B", 5, 5) in events


@pytest.mark.parametrize("value", ["0", "-2", "many", "1.5", ""])
def test_invalid_worker_setting_is_actionable(monkeypatch, value):
    from greenline.llm.perun import mutation_workers
    monkeypatch.setenv("GREENLINE_MUTATION_WORKERS", value)
    with pytest.raises(LLMError, match="mutation_workers"):
        mutation_workers()


@pytest.mark.parametrize(("code", "timed_out", "status"), [(0, False, "survived"), (1, False, "killed"),
    (2, False, "error"), (3, False, "error"), (137, False, "error"), (-9, False, "error"), (1, True, "timeout")])
def test_resource_or_collection_failures_are_not_proof_of_a_kill(code, timed_out, status):
    assert engine._status(runner.RunResult(code, "", "", timed_out, 0.0)) == status


def test_preferred_items_start_before_the_rest():
    from greenline.llm.scheduler import parallel_map
    started, lock = [], Lock()

    def work(item):
        with lock:
            started.append(item)
        return item * 10
    wanted = [7]
    results = parallel_map(list(range(10)), work, prefer=lambda: wanted)
    assert started[0] == 7 and sorted(started) == list(range(10))  # each item exactly once
    assert results == [i * 10 for i in range(10)]  # still returned in input order
