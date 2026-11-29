from pathlib import Path
from threading import Event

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


def test_execute_statuses_and_isolation(ctx: Context):
    specs = [
        spec("m-kill", 2, 14, 15, "+", "-"),                      # add(1, 2) == 3 catches it
        spec("m-surv", 2, 12, 17, "a + b", "b + a", origin="llm"),  # equivalent: survives
        spec("m-stale", 2, 12, 13, "z", "y"),                     # span doesn't hold "z"
        spec("m-uncov", 7, 13, 15, ">=", ">"),                    # no covering test: not executed
    ]
    progress = []
    results = engine.execute(specs, ctx, on_progress=lambda *a: progress.append(a), max_workers=2)
    assert [(r.spec.id, r.status) for r in results] == [
        ("m-kill", "killed"), ("m-stale", "error"), ("m-surv", "survived")]
    assert progress[-1] == ("mutation", 3, 3)
    assert "a + b" in (ctx.patches[0].worktree / "calc.py").read_text()  # shared worktree untouched

    findings = engine.results_to_findings(results, ctx)
    assert len(findings) == 1
    f = findings[0]
    assert (f.check, f.lines, f.source, f.severity) == ("mutation", (2, 2), "mechanical", "medium")
    assert f.evidence[0].tests == ["tests/test_calc.py::test_add"]
    assert "-    total = a + b" in f.evidence[0].diff and "+    total = b + a" in f.evidence[0].diff


def test_hanging_mutant_times_out(ctx: Context, monkeypatch):
    # Restrict the short deadline to this case: normal pytest startup can itself take several seconds.
    monkeypatch.setattr(engine, "MUTANT_TIMEOUT_S", 1.0)  # it sleeps 60 s, so it always ends by timeout
    hang = spec("m-hang", 2, 12, 17, "a + b", "__import__('time').sleep(60)")
    result, = engine.execute([hang], ctx)
    assert result.spec == hang and result.status == "timeout"
    assert engine.results_to_findings([result], ctx) == []


def test_auto_budget_and_sampling_cover_files_and_functions(tmp_path):
    assert [engine.auto_budget(t) for t in (0, 4, 5, 25, 36, 100, 400)] == [0, 20, 23, 50, 60, 100, 200]
    specs = []
    for file in ("a.py", "b.py", "c.py"):
        (tmp_path / file).write_text("def a():\n    return 1\n\ndef b():\n    return 2\n")
        for line in (2, 5):
            for n in range(30):
                s = spec(f"{file}-{line}-{n}", line, 11, 12, "1", str(n + 3))
                specs.append(s.model_copy(update={"file": file}))
    picked = engine.select(specs, 6, 17, tmp_path)
    assert len({(s.file, s.line) for s in picked}) == 6
    assert picked == engine.select(list(reversed(specs)), 6, 17, tmp_path)
    other = [s.model_copy(update={"patch": "A", "id": "A-" + s.id}) for s in specs]
    assert [(s.file, s.line, s.replacement) for s in picked] == [
        (s.file, s.line, s.replacement) for s in engine.select(other, 6, 17, tmp_path)]


def test_interrupted_batch_does_not_process_the_queue(tmp_path, monkeypatch):
    from greenline.models import MutantResult
    ctx = Context(repo_root=tmp_path, base_ref="b", cache_dir=tmp_path, checks=["mutation"], seed=0,
                  coverage={"B": {"calc.py": {2: ["test_id"]}}},
                  patches=[PatchCtx(name="B", ref="b", worktree=tmp_path, changed={"calc.py": [2]})])
    second_started = Event()
    started = []

    def work(s, wt, tests, proj, cancel, copies):  # copies: the shared pool of reusable project copies
        started.append(s.id)
        if s.id == "0":
            assert second_started.wait(5)
        else:
            second_started.set()
            assert cancel.wait(5)  # already-running jobs receive cancellation before executor shutdown
        return MutantResult(spec=s, status="killed", tests=tests)

    def interrupt(stage, done, total):
        if done:
            raise KeyboardInterrupt

    monkeypatch.setattr(engine, "_run_one", work)
    with pytest.raises(KeyboardInterrupt):
        engine.execute([spec(str(i), 2, 0, 1, "a", "b") for i in range(100)], ctx, interrupt, max_workers=2)
    assert sorted(started) == ["0", "1"]


def _project(tmp_path: Path, test_body: str) -> tuple[Context, list[MutantSpec]]:
    """A one-file project with one test, and three mutants of `a + b` that no test can notice."""
    (tmp_path / "calc.py").write_text("def add(a, b):\n    total = a + b\n    return total\n")
    (tmp_path / "test_calc.py").write_text("import os\nfrom calc import add\n\n\ndef test_add():\n" + test_body)
    ctx = Context(repo_root=tmp_path, base_ref="b", cache_dir=tmp_path, checks=["mutation"], seed=0,
                  coverage={"B": {"calc.py": {2: ["test_calc.py::test_add"]}}},
                  patches=[PatchCtx(name="B", ref="b", worktree=tmp_path, changed={"calc.py": [2]})])
    specs = [spec(f"m{i}", 2, 12, 17, "a + b", replacement) for i, replacement in
             enumerate(["b + a", "(a + b)", "a + (b)"])]
    return ctx, specs


def test_a_copy_is_reused_only_while_the_tests_leave_it_unchanged(tmp_path, monkeypatch):
    copies = []
    real_copytree = engine.shutil.copytree
    monkeypatch.setattr(engine.shutil, "copytree", lambda *a, **k: copies.append(1) or real_copytree(*a, **k))
    ctx, specs = _project(tmp_path, "    assert add(1, 2) == 3\n")
    results = engine.execute(specs, ctx, max_workers=1)
    assert [r.status for r in results] == ["survived"] * 3
    assert len(copies) == 1  # one copy for all three mutants: the tests changed nothing


def test_a_test_that_leaves_a_file_behind_never_affects_the_next_mutant(tmp_path):
    # This test fails if the marker exists and then creates it. Reusing a dirty copy would make
    # the second mutant "killed" for the wrong reason; every mutant must start from a clean copy.
    ctx, specs = _project(tmp_path, "    assert not os.path.exists('marker')\n"
                                    "    open('marker', 'w').close()\n    assert add(1, 2) == 3\n")
    results = engine.execute(specs, ctx, max_workers=1)
    assert [r.status for r in results] == ["survived"] * 3
    assert not (tmp_path / "marker").exists()  # nothing ever reaches the snapshot itself


def test_default_workers_is_between_one_and_the_core_count():
    import os
    assert 1 <= engine.default_workers() <= (os.cpu_count() or 1)


def test_worker_count_follows_the_limits_of_a_container_or_ci_job(tmp_path, monkeypatch):
    import os
    v2 = tmp_path / "v2"
    v2.mkdir()
    (v2 / "cpu.max").write_text("200000 100000\n")             # a CI job limited to 2 CPUs
    (v2 / "memory.max").write_text(str(3 * 1024 ** 3) + "\n")  # and 3 GB of memory
    assert engine._cgroup_cpus(v2) == 2 and engine._cgroup_memory(v2) == 3 * 1024 ** 3
    v1 = tmp_path / "v1"
    (v1 / "cpu").mkdir(parents=True)
    (v1 / "cpu" / "cpu.cfs_quota_us").write_text("150000")    # older cgroup v1: 1.5 CPUs -> 2
    (v1 / "cpu" / "cpu.cfs_period_us").write_text("100000")
    assert engine._cgroup_cpus(v1) == 2
    free = tmp_path / "free"
    free.mkdir()
    (free / "cpu.max").write_text("max 100000")                # no CPU quota
    (free / "memory.max").write_text("max")
    assert engine._cgroup_cpus(free) is None and engine._cgroup_memory(free) is None

    monkeypatch.setattr(engine, "CGROUP", v2)
    monkeypatch.setattr(engine._cgroup_cpus, "__defaults__", (v2,))
    monkeypatch.setattr(engine._cgroup_memory, "__defaults__", (v2,))
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(64)), raising=False)  # a 64-core host
    monkeypatch.setattr(os, "sysconf", lambda name: 4096 if name == "SC_PAGE_SIZE" else 64 * 1024 ** 3 // 4096)
    assert engine.usable_cores() == 2       # the quota, not the host's 64 cores
    assert engine.default_workers() == 2    # 2 cores, 3 GB: the CPU quota decides
    (v2 / "cpu.max").write_text("max 100000")
    assert engine.default_workers() == 3    # 64 cores, but the container's 3 GB (not the host's 64 GB)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
    (v2 / "memory.max").write_text("max")
    assert engine.usable_cores() == 4 and engine.default_workers() == 4  # pinned to 4 cores
