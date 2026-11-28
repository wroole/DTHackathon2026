"""Executes MutantSpecs from AI/ML (BACKEND_AGENT_GUIDE §4). Backend doesn't care if they come from rules or LLM.

- Applied by position: the span text must equal spec.original, else status "error" (stale spec).
  Columns are character offsets (tokenize); ast's UTF-8 byte offsets are accepted as a fallback.
- Isolation: each worker process copies a patch worktree once, then restores the one file after each mutant.
- Only the tests covering spec.line run. Uncovered mutants are not executed (no_coverage reports them).
- Results are sorted by spec.id, so parallel order never reaches the report.
"""
import difflib
import os
import shutil
import tempfile
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from greenline import runner
from greenline.models import Context, Finding, MutantEv, MutantResult, MutantSpec
from greenline.report import finding_id

# shortcut: fixed per-mutant timeout; derive it from the measured suite duration if mutants time out wrongly
MUTANT_TIMEOUT_S = 30.0
_PYTEST_ERROR_CODES = {4, 5}  # usage error / no tests collected: our test ids are wrong, not a kill

_worker_root: Path | None = None
_worker_copies: dict[str, Path] = {}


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


def _init_worker(root: str) -> None:
    global _worker_root
    _worker_root = Path(root)


def _copy_for(worktree: Path) -> Path:
    key = str(worktree)
    if key not in _worker_copies:
        dest = Path(tempfile.mkdtemp(dir=_worker_root)) / "wt"
        shutil.copytree(worktree, dest, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        _worker_copies[key] = dest
    return _worker_copies[key]


def _status(res: runner.RunResult) -> str:
    if res.timed_out:
        return "timeout"
    if res.returncode == 0:
        return "survived"
    if res.returncode in _PYTEST_ERROR_CODES:
        return "error"
    return "killed"  # failing tests, collection errors, crashes caused by the mutant


def _run_one(spec: MutantSpec, worktree: Path, tests: list[str], timeout_s: float,
             project_dir: Path | None = None) -> MutantResult:
    copy = _copy_for(worktree)
    target = copy / spec.file
    original = target.read_text(encoding="utf-8")
    mutated = apply_spec(original, spec)
    if mutated is None:
        return MutantResult(spec=spec, status="error", tests=tests)
    try:
        target.write_text(mutated, encoding="utf-8")
        # Test names were recorded from inside the project folder, so run them from there too.
        cwd = copy / project_dir if project_dir else copy
        status = _status(runner.run_tests(cwd, tests, timeout_s))
    finally:
        target.write_text(original, encoding="utf-8")
    return MutantResult(spec=spec, status=status, tests=tests)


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
    if on_progress:
        on_progress("mutation", 0, len(jobs))  # show the stage (and its timer) before the first mutant ends
    workers = min(max_workers or os.cpu_count() or 1, len(jobs))
    with tempfile.TemporaryDirectory(prefix="greenline-mut-") as root, \
            ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                initargs=(root,)) as pool:
        futures = [pool.submit(_run_one, spec, wt, tests, MUTANT_TIMEOUT_S, ctx.project_dir)
                   for spec, wt, tests in jobs]
        for done, fut in enumerate(as_completed(futures), start=1):
            results.append(fut.result())
            if on_progress:
                on_progress("mutation", done, len(futures))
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
        text = (worktrees[s.patch] / s.file).read_text(encoding="utf-8")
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
