"""Executes MutantSpecs from AI/ML (BACKEND_AGENT_GUIDE §4). Backend doesn't care if they come from rules or LLM.

- Applied by position: the span text must equal spec.original, else status "error" (stale spec).
  Columns are character offsets (tokenize); ast's UTF-8 byte offsets are accepted as a fallback.
- Isolation: every mutant starts from a copy identical to the snapshot. A worker reuses its copy (restoring
  the mutated file) only while a fingerprint check shows the tests changed nothing else; any leftover file,
  deletion or edit makes it throw the copy away and start from a fresh one.
- Only the tests covering spec.line run. Uncovered mutants are not executed (no_coverage reports them).
- Results are sorted by spec.id, so parallel order never reaches the report.
"""
import ast
import difflib
import hashlib
import math
import os
import shutil
import tempfile
import tokenize
from collections import defaultdict, deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, CancelledError, ThreadPoolExecutor, wait
from itertools import islice
from pathlib import Path
from threading import Event, Lock

from greenline import runner
from greenline.models import Context, Finding, MutantEv, MutantResult, MutantSpec
from greenline.report import finding_id
from greenline.mutator.arid import is_test_file
from greenline.llm.perun import LLMError, mutation_workers
from greenline.errors import GreenlineError

# shortcut: fixed per-mutant timeout; derive it from the measured suite duration if mutants time out wrongly
MUTANT_TIMEOUT_S = 30.0
_PYTEST_ERROR_CODES = {4, 5}  # usage error / no tests collected: our test ids are wrong, not a kill

FALLBACK_WORKERS = 4  # when the amount of memory cannot be read (e.g. on Windows)
_GIB = 1024 ** 3


CGROUP = Path("/sys/fs/cgroup")  # where Linux containers and CI runners publish their limits


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def _cgroup_cpus(root: Path = CGROUP) -> int | None:
    """The CPU quota of this container or CI job (e.g. 2 on a 64-core host), or None if unlimited."""
    quota, period = ((_read(root / "cpu.max") or "").split() + [None, None])[:2]  # cgroup v2: "200000 100000"
    if quota in (None, "max"):
        quota, period = _read(root / "cpu" / "cpu.cfs_quota_us"), _read(root / "cpu" / "cpu.cfs_period_us")  # v1
    try:
        q, p = int(quota), int(period)
    except (TypeError, ValueError):
        return None
    return max(1, -(-q // p)) if q > 0 and p > 0 else None


def _cgroup_memory(root: Path = CGROUP) -> int | None:
    """The memory limit of this container or CI job in bytes, or None if unlimited."""
    for raw in (_read(root / "memory.max"), _read(root / "memory" / "memory.limit_in_bytes")):  # v2, v1
        if raw and raw.isdigit() and int(raw) < 2 ** 60:  # v1 reports "unlimited" as a huge number
            return int(raw)
    return None


def usable_cores() -> int:
    """CPU cores this process may actually use: the ones it is allowed to run on (Linux), and no more
    than a container's CPU quota. os.cpu_count() alone counts every core of the machine."""
    try:
        cores = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):  # macOS and Windows
        cores = os.cpu_count() or 1
    quota = _cgroup_cpus()
    return max(1, min(cores, quota) if quota else cores)


def default_workers() -> int:
    """One worker per usable CPU core, but at most one per GB of memory (physical RAM or a container's
    limit, whichever is smaller), since every test run may use a lot."""
    cores = usable_cores()
    try:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return min(cores, FALLBACK_WORKERS)
    limit = _cgroup_memory()
    usable_memory = min(memory, limit) if limit else memory
    return max(1, min(cores, usable_memory // _GIB))


def _fingerprint(root: Path) -> dict[str, tuple[int, int, int]]:
    """Every file and folder under root with its type, size and modification time (nanoseconds).
    Much cheaper than copying, and enough to notice any file a test created, changed or deleted."""
    seen = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(folder, name)
            st = os.lstat(path)
            seen[os.path.relpath(path, root)] = (st.st_mode, st.st_size, st.st_mtime_ns)
    return seen


class _Copies:
    """Reusable copies of each patch's snapshot, one in use per worker at a time."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._free: dict[Path, list[tuple[Path, dict]]] = defaultdict(list)
        self._lock = Lock()
        self._count = 0

    def take(self, worktree: Path) -> tuple[Path, dict]:
        with self._lock:
            if self._free[worktree]:
                return self._free[worktree].pop()
            self._count += 1
            copy = self.root / f"copy-{self._count}"
        shutil.copytree(worktree, copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        return copy, _fingerprint(copy)

    def give_back(self, worktree: Path, copy: Path, fingerprint: dict) -> None:
        with self._lock:
            self._free[worktree].append((copy, fingerprint))


def auto_budget(test_count: int) -> int:
    return max(20, math.isqrt(100 * test_count - 1) + 1) if test_count else 0


def select(specs: list[MutantSpec], budget: int, seed: int, root: Path) -> list[MutantSpec]:
    """Round-robin across files and functions, with seed-ranked ties independent of the A/B label."""
    if len(specs) <= budget:
        return specs

    def rank(key):
        return hashlib.sha256(repr((seed, key)).encode()).digest(), key

    def interleave(groups):
        queues = deque(iter(groups[k]) for k in sorted(groups, key=rank))
        while queues:
            queue = queues.popleft()
            if (entry := next(queue, None)) is not None:
                yield entry
                queues.append(queue)

    by_file = defaultdict(list)
    for spec in specs:
        by_file[spec.file].append(spec)
    files = {}
    for file, candidates in by_file.items():
        with tokenize.open(root / file) as stream:
            tree = ast.parse(stream.read())
        # Only index the lines of candidates. Inner functions override their enclosing function.
        groups = defaultdict(list)
        funcs = sorted((n.lineno, n.end_lineno, n.name) for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        active, cursor = [], 0
        for spec in sorted(candidates, key=lambda s: s.line):
            while cursor < len(funcs) and funcs[cursor][0] <= spec.line:
                active.append(funcs[cursor])
                cursor += 1
            active = [f for f in active if f[1] >= spec.line]
            groups[active[-1][:1] if active else ()].append(spec)
        for group in groups.values():
            group.sort(key=lambda s: rank((file, s.line, s.col, s.operator, s.replacement)))
        files[file] = interleave(groups)
    return list(islice(interleave(files), budget))


def _span_offsets(text: str, spec: MutantSpec) -> tuple[int, int] | None:
    """Absolute (start, end) string offsets of the spec span, trying char then byte columns."""
    lines = text.splitlines(keepends=True)
    if not (1 <= spec.line <= spec.end_line <= len(lines)):
        return None
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))

    def char_col(line_no: int, col: int, as_bytes: bool) -> int:
        line = lines[line_no - 1]
        if as_bytes:
            col = len(line.encode("utf-8")[:col].decode("utf-8", errors="ignore"))
        return starts[line_no - 1] + col

    for as_bytes in (False, True):
        a, b = char_col(spec.line, spec.col, as_bytes), char_col(spec.end_line, spec.end_col, as_bytes)
        if text[a:b] == spec.original:
            return a, b
    return None


def apply_spec(text: str, spec: MutantSpec) -> str | None:
    """The mutated source, or None if the span doesn't hold spec.original."""
    span = _span_offsets(text, spec)
    if span is None:
        return None
    return text[:span[0]] + spec.replacement + text[span[1]:]


def _status(res: runner.RunResult) -> str:
    if res.timed_out:
        return "timeout"
    if res.returncode == 0:
        return "survived"
    # Only a pytest test failure is proof of a kill. Collection/internal errors, signals,
    # resource-limit exits and crashes under load remain unavailable measurements.
    return "killed" if res.returncode == 1 else "error"


def _run_one(spec, worktree, tests, project_dir, cancel, copies: _Copies) -> MutantResult:
    status = "error"
    if cancel.is_set():
        raise CancelledError
    copy, fingerprint = copies.take(worktree)
    reusable = False
    try:
        target = copy / spec.file
        source = worktree / spec.file
        # Both resolved: on macOS the temp folder itself is behind a link (/var -> /private/var).
        if not target.resolve().is_relative_to(copy.resolve()) or is_test_file(spec.file):
            reusable = True
            return MutantResult(spec=spec, status=status, tests=tests)
        with target.open("rb") as stream:
            encoding, _ = tokenize.detect_encoding(stream.readline)
        original = target.read_bytes().decode(encoding)
        mutated = apply_spec(original, spec)
        if cancel.is_set():
            raise CancelledError
        if mutated is not None:
            target.write_bytes(mutated.encode(encoding))
            cwd = copy / project_dir if project_dir else copy
            status = _status(runner.run_tests(cwd, tests, MUTANT_TIMEOUT_S, cancel=cancel))
            shutil.copy2(source, target)  # the original bytes and timestamp, as in the fresh copy
        reusable = _fingerprint(copy) == fingerprint  # the tests left nothing behind
        return MutantResult(spec=spec, status=status, tests=tests)
    finally:
        if reusable:
            copies.give_back(worktree, copy, fingerprint)
        else:  # a test changed something: never reuse this copy
            shutil.rmtree(copy, ignore_errors=True)


def execute(specs: list[MutantSpec], ctx: Context,
            on_progress: Callable[[str, int, int], None] | None = None,
            max_workers: int | None = None) -> list[MutantResult]:
    worktrees = {p.name: p.worktree for p in ctx.patches}
    jobs = []
    for spec in specs:
        tests = ctx.coverage.get(spec.patch, {}).get(spec.file, {}).get(spec.line, [])
        if tests and spec.patch in worktrees:
            jobs.append((spec, worktrees[spec.patch], tests))
    results: list[MutantResult] = []
    if not jobs:
        return results
    sides = {spec.patch for spec, _, _ in jobs}
    totals = {side: sum(spec.patch == side for spec, _, _ in jobs) for side in sides}
    completed = dict.fromkeys(sides, 0)
    refs = {p.name: p.ref for p in ctx.patches}

    def notify(side):
        if on_progress:
            stage = f"mutation:{side}:{refs[side]}" if len(ctx.patches) > 1 else "mutation"
            on_progress(stage, completed[side], totals[side])

    if on_progress:
        for side in sorted(sides):
            notify(side)
    try:
        # GREENLINE_MUTATION_WORKERS if set (e.g. 1 for tests that can't run in parallel), else
        # one per CPU core, at most one per GB of memory
        configured = mutation_workers(default_workers()) if max_workers is None else max_workers
        if configured < 1:
            raise LLMError("mutation_workers")
    except LLMError as error:
        raise GreenlineError(error.code) from None
    workers = min(configured, usable_cores(), len(jobs))
    parent_cancel = runner.analysis_cancel.get()
    cancel = Event()
    queued = iter(jobs)
    with tempfile.TemporaryDirectory(prefix="greenline-mut-") as tmp, \
            ThreadPoolExecutor(max_workers=workers) as pool:
        copies = _Copies(Path(tmp))
        active = set()
        try:
            while True:
                if parent_cancel is not None and parent_cancel.is_set():
                    raise CancelledError
                for spec, wt, tests in islice(queued, workers - len(active)):
                    active.add(pool.submit(_run_one, spec, wt, tests, ctx.project_dir, cancel, copies))
                if not active:
                    break
                done, active = wait(active, timeout=0.1, return_when=FIRST_COMPLETED)
                for fut in done:
                    result = fut.result()
                    results.append(result)
                    completed[result.spec.patch] += 1
                    notify(result.spec.patch)
        finally:
            cancel.set()  # active runner waits observe this and clean up before the executor joins
    return sorted(results, key=lambda r: r.spec.id)


def _line_diff(text: str, spec: MutantSpec) -> tuple[str, str]:
    """(unified diff of the changed lines, original first line) for evidence and the id."""
    mutated = apply_spec(text, spec) or text
    old, new = text.splitlines(keepends=True), mutated.splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(old, new, f"a/{spec.file}", f"b/{spec.file}", n=0))
    return diff, old[spec.line - 1].strip() if spec.line <= len(old) else spec.original


def results_to_findings(results: list[MutantResult], ctx: Context) -> list[Finding]:
    """One finding per survived mutant. Killed/timeout ones only show up in score parts."""
    worktrees = {p.name: p.worktree for p in ctx.patches}
    findings = []
    for r in results:
        if r.status != "survived":
            continue
        s = r.spec
        with tokenize.open(worktrees[s.patch] / s.file) as stream:
            text = stream.read()
        diff, line_text = _line_diff(text, s)
        key = f"{line_text}|{s.operator}|{s.replacement}"  # two mutants on one line get two ids
        findings.append(Finding(
            id=finding_id("mutation", s.patch, s.file, (s.line, s.end_line), key),
            patch=s.patch, check="mutation", severity="high" if s.origin == "rule" else "medium",
            file=s.file, lines=(s.line, s.end_line), snippet=line_text,
            why=f"Survived mutant: '{s.original}' -> '{s.replacement}' and every covering test passes",
            source="mechanical",  # it ran and survived: proven, even when an LLM proposed it
            evidence=[MutantEv(mutant_id=s.id, diff=diff, status="survived", operator=s.operator,
                               origin=s.origin, tests=r.tests)],
        ))
    return findings
