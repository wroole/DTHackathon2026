"""Line -> covering pytest node ids, plus the "tests fail on base" sanity check (BACKEND_AGENT_GUIDE §3.4).

One `coverage run -m pytest` per patch worktree. Our own rcfile is used, so the repo's .coveragerc
can't interfere, and the data file lives in a temp dir, never in the worktree.
"""
import json
import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from typing import Any

from coverage import CoverageData
from coverage.exceptions import CoverageException

from greenline import runner
from greenline.errors import GreenlineError
from greenline.detectors.no_coverage import function_statements, is_test_file, parse

_PYTEST_NO_TESTS = 5
_DETAIL_TAIL_CHARS = 4000
_PYTEST_EXIT = {
    1: "some tests failed",
    2: ("the test run was stopped early: a test file could not be imported, or the project's "
        "test setup stopped it on purpose"),
    3: "pytest hit an internal error",
    4: "pytest was called with arguments it doesn't accept (check the repo's pytest config)",
}
_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)
# The message a project's test setup gives when it stops the run itself with pytest.exit(...)
_STOPPED = re.compile(r"_pytest\.outcomes\.Exit: (.+?)(?: !+)?$", re.MULTILINE)
_SUMMARY = re.compile(r"\d+ (?:failed|passed|errors?)\b.* in [\d.]+s")
# The two causes that look like failing tests but are really greenline's sandbox.
_HINTS = [
    (r"ModuleNotFoundError|ImportError",
     ("A module could not be imported. greenline runs your tests with its own Python, so install your "
      "project and its dependencies into the same environment as greenline (e.g. `pip install -e .` "
      "or `pip install -r requirements.txt` there).")),
    (r"not reachable|Connection refused|ConnectionError|could not connect|Cannot connect",
     ("A service the tests need is not running (for example a database or Redis). Start it on the "
      "address the tests expect before running greenline.")),
    (r"KeyError: '[A-Z0-9_]+'|environ",
     ("A test reads an environment variable. greenline runs tests with a clean environment (only "
      "PATH, HOME, LANG and similar) so secrets never reach repo code; give such tests a default.")),
]


def _scrub(text: str, worktree: Path) -> str:
    """Last part of the test output, without the absolute temp paths."""
    return text.replace("\r\n", "\n").replace(str(worktree), ".")[-_DETAIL_TAIL_CHARS:]


def _reason(returncode: int, output: str) -> str:
    stopped = _STOPPED.search(output)
    if stopped:
        return f"the project's test setup stopped the run: {stopped.group(1).strip()}"
    return _PYTEST_EXIT.get(returncode, f"pytest exited with code {returncode}")


def failure_detail(res: runner.RunResult, worktree: Path, label: str) -> dict[str, Any]:
    """Why the unmutated suite failed: patch, pytest's meaning, failing ids, summary, a hint, output."""
    out, err = _scrub(res.stdout_tail, worktree), _scrub(res.stderr_tail, worktree)
    summary = next((line.strip("= ") for line in reversed(out.splitlines())
                    if _SUMMARY.search(line)), "")
    hint = next((text for pattern, text in _HINTS if re.search(pattern, out + err)), "")
    return {
        "patch": label, "returncode": res.returncode,
        "reason": _reason(res.returncode, out),
        "failed": sorted(set(_FAILED.findall(out))), "summary": summary, "hint": hint,
        "output_tail": out, "stderr_tail": err,
    }


LineMap = dict[str, dict[int, list[str]]]


@dataclass
class CoverageRun:
    lines: LineMap
    tests: dict
    error: GreenlineError | None = None  # diagnostics for strict callers, never serialized as test output


PROGRESS_POLL_S = 0.25
_PROGRESS_MAX_BYTES = 64


def _read_progress(path: Path) -> str:
    """The tests' process can replace this file: never follow a link, never wait on a pipe, accept only
    a regular file and read a few bytes, so it can't hang or flood greenline."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        return os.read(fd, _PROGRESS_MAX_BYTES).decode("ascii")
    finally:
        os.close(fd)


def _watch_progress(path: Path, on_tests: Callable[[int, int], None], stop: Event) -> None:
    """Pass the plugin's "finished total" on while the tests run (the file comes from the tests'
    process, so it is checked before use)."""
    seen = None
    while not stop.wait(PROGRESS_POLL_S):
        try:
            done, total = (int(x) for x in _read_progress(path).split())
        except (OSError, UnicodeError, ValueError):
            continue
        if 0 <= done <= total and (done, total) != seen:
            seen = (done, total)
            try:
                on_tests(done, total)
            except Exception:
                return  # e.g. the analysis was cancelled; the test process is stopped elsewhere


def measure(worktree: Path, files: list[str], timeout_s: float, label: str = "head",
            project_dir: Path | None = None,
            on_tests: Callable[[int, int], None] | None = None) -> CoverageRun:
    """One pytest invocation; no-tests, measurement failure and genuinely uncovered lines are distinct.
    `on_tests(finished, total)` reports the tests as they run, for a progress bar."""
    with tempfile.TemporaryDirectory(prefix="greenline-cov-") as tmp:
        rc, data_file = Path(tmp) / "coveragerc", Path(tmp) / "coverage.data"
        summary, progress_file = Path(tmp) / "tests.json", Path(tmp) / "progress"
        rc.write_text("[run]\nbranch = True\n")
        argv = [sys.executable, "-m", "coverage", "run", f"--rcfile={rc}", f"--data-file={data_file}",
                "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "greenline._pytest_ctx"]
        # Tests run inside the chosen project folder, so its own pytest settings and imports work.
        # File paths in the result still start at the repo root.
        cwd = worktree / project_dir if project_dir else worktree
        counts = {"collected": None, "executed": None}
        env = {**runner.project_env(cwd), "GREENLINE_PYTEST_SUMMARY": str(summary),
               "GREENLINE_PYTEST_PROGRESS": str(progress_file)}
        stop = Event()
        watcher = Thread(target=_watch_progress, args=(progress_file, on_tests, stop), daemon=True) if on_tests else None
        try:
            if watcher:
                watcher.start()
            res = runner.run(argv, cwd, timeout_s, env)
        except OSError:
            reason = "The test process could not be started or supervised"
            return CoverageRun({}, {"status": "environment_error", "reason": reason, **counts},
                               GreenlineError("tests_fail_on_base", {"patch": label, "reason": reason}))
        finally:
            stop.set()
            if watcher:
                watcher.join(timeout=2)  # a daemon thread: never let it hold up the analysis
        if summary.is_file() and summary.stat().st_size < 1024:
            try:
                values = json.loads(summary.read_bytes())
                if isinstance(values, dict) and all(type(values.get(k)) is int and values[k] >= 0 for k in counts):
                    counts = {k: values[k] for k in counts}
            except (ValueError, OSError):
                pass
        if res.timed_out:
            return CoverageRun({}, {"status": "timed_out", **counts}, GreenlineError("timeout", {"stage": "coverage", "timeout_s": timeout_s}))
        if res.returncode == _PYTEST_NO_TESTS:
            return CoverageRun({}, {"status": "no_tests_collected", **counts})
        if res.returncode != 0:
            detail = failure_detail(res, worktree, label)
            status = "failed" if res.returncode == 1 and counts["executed"] and not detail["hint"] else "environment_error"
            return CoverageRun({}, {"status": status, **counts, "returncode": res.returncode,
                                    "hint": detail["hint"] or None},
                               GreenlineError("tests_fail_on_base", detail))
        if counts["executed"] == 0:
            return CoverageRun({}, {"status": "no_tests_executed", **counts})
        if counts["executed"] is None:
            return CoverageRun({}, {"status": "environment_error", **counts}, GreenlineError("no_coverage_data", {}))
        tests = {"status": "passed", **counts}
        # Written by the tests' process: a link (e.g. to a named pipe) could hang the read below.
        if data_file.is_symlink() or not data_file.is_file():
            return CoverageRun({}, tests, GreenlineError("no_coverage_data", {}))
        try:
            return CoverageRun(_read(data_file, worktree, set(files)), tests)
        except (CoverageException, OSError):
            return CoverageRun({}, tests, GreenlineError("no_coverage_data", {}))


def build_coverage_map(worktree: Path, files: list[str], timeout_s: float,
                       label: str = "head", project_dir: Path | None = None) -> LineMap:
    """Strict adapter for individual checks and the diff-based variance command."""
    measured = measure(worktree, files, timeout_s, label, project_dir)
    if measured.error:
        raise measured.error
    return measured.lines


def coverage_totals(worktree: Path, files, lines: LineMap) -> dict[str, int]:
    """Same denominator as CRAP: statements inside production functions, covered in test contexts."""
    covered = total = 0
    for name in files:
        parsed = None if is_test_file(name) else parse(worktree, name)
        if parsed:
            statements = {line for _, body in function_statements(parsed[1]) for line in body}
            total += len(statements)
            covered += len(statements.intersection(lines.get(name, {})))
    return {"covered_statements": covered, "total_statements": total}


def _read(data_file: Path, worktree: Path, wanted: set[str]) -> dict[str, dict[int, list[str]]]:
    data = CoverageData(basename=str(data_file))
    data.read()
    root = os.path.realpath(worktree)
    out: dict[str, dict[int, list[str]]] = {}
    for measured in data.measured_files():
        try:
            rel = Path(os.path.realpath(measured)).relative_to(root).as_posix()
        except ValueError:  # include neither site-packages nor files on another Windows drive
            continue
        if rel not in wanted:
            continue
        lines = {line: sorted(c for c in ctxs if c)
                 for line, ctxs in data.contexts_by_lineno(measured).items()}
        lines = {line: tests for line, tests in sorted(lines.items()) if tests}
        if lines:
            out[rel] = lines
    return dict(sorted(out.items()))
