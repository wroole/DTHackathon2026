"""Line -> covering pytest node ids, plus the "tests fail on base" sanity check (BACKEND_AGENT_GUIDE §3.4).

One `coverage run -m pytest` per patch worktree. Our own rcfile is used, so the repo's .coveragerc
can't interfere, and the data file lives in a temp dir, never in the worktree.
"""
import os
import sys
import tempfile
from pathlib import Path

from coverage import CoverageData

from greenline import runner
from greenline.errors import GreenlineError

_PYTEST_NO_TESTS = 5
_DETAIL_TAIL_CHARS = 2000


def _scrub(text: str, worktree: Path) -> str:
    """Last part of the test output, without the absolute temp paths."""
    return text.replace(str(worktree), ".")[-_DETAIL_TAIL_CHARS:]


def build_coverage_map(worktree: Path, files: list[str],
                       timeout_s: float) -> dict[str, dict[int, list[str]]]:
    """file (repo-relative, only from `files`) -> line -> sorted test node ids that executed it.

    Raises GreenlineError('tests_fail_on_base') if the unmutated suite fails, 'timeout' if it hangs.
    A repo with no tests gives an empty map (no_coverage will then flag every changed line).
    """
    with tempfile.TemporaryDirectory(prefix="greenline-cov-") as tmp:
        rc, data_file = Path(tmp) / "coveragerc", Path(tmp) / "coverage.data"
        rc.write_text("[run]\nbranch = True\n")
        argv = [sys.executable, "-m", "coverage", "run", f"--rcfile={rc}", f"--data-file={data_file}",
                "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "greenline._pytest_ctx"]
        res = runner.run(argv, worktree, timeout_s)
        if res.timed_out:
            raise GreenlineError("timeout", {"stage": "coverage", "timeout_s": timeout_s})
        if res.returncode == _PYTEST_NO_TESTS:
            return {}
        if res.returncode != 0:
            raise GreenlineError("tests_fail_on_base", {
                "returncode": res.returncode, "output_tail": _scrub(res.stdout_tail, worktree)})
        if not data_file.exists():
            raise GreenlineError("no_coverage_data", {})
        return _read(data_file, worktree, set(files))


def _read(data_file: Path, worktree: Path, wanted: set[str]) -> dict[str, dict[int, list[str]]]:
    data = CoverageData(basename=str(data_file))
    data.read()
    root = os.path.realpath(worktree)
    out: dict[str, dict[int, list[str]]] = {}
    for measured in data.measured_files():
        rel = Path(os.path.relpath(os.path.realpath(measured), root)).as_posix()
        if rel not in wanted:
            continue
        lines = {line: sorted(c for c in ctxs if c)
                 for line, ctxs in data.contexts_by_lineno(measured).items()}
        lines = {line: tests for line, tests in sorted(lines.items()) if tests}
        if lines:
            out[rel] = lines
    return dict(sorted(out.items()))
