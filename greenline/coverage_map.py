"""Line -> covering pytest node ids, plus the "tests fail on base" sanity check (BACKEND_AGENT_GUIDE §3.4).

One `coverage run -m pytest` per patch worktree. Our own rcfile is used, so the repo's .coveragerc
can't interfere, and the data file lives in a temp dir, never in the worktree.
"""
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from coverage import CoverageData

from greenline import runner
from greenline.errors import GreenlineError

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
    return text.replace(str(worktree), ".")[-_DETAIL_TAIL_CHARS:]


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


def build_coverage_map(worktree: Path, files: list[str], timeout_s: float,
                       label: str = "head",
                       project_dir: Path | None = None) -> dict[str, dict[int, list[str]]]:
    """file (repo-relative, only from `files`) -> line -> sorted test node ids that executed it.

    Raises GreenlineError('tests_fail_on_base') if the unmutated suite fails, 'timeout' if it hangs.
    A repo with no tests gives an empty map (no_coverage will then flag every changed line).
    """
    with tempfile.TemporaryDirectory(prefix="greenline-cov-") as tmp:
        rc, data_file = Path(tmp) / "coveragerc", Path(tmp) / "coverage.data"
        rc.write_text("[run]\nbranch = True\n")
        argv = [sys.executable, "-m", "coverage", "run", f"--rcfile={rc}", f"--data-file={data_file}",
                "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "greenline._pytest_ctx"]
        # Tests run inside the chosen project folder, so its own pytest settings and imports work.
        # File paths in the result still start at the repo root.
        res = runner.run(argv, worktree / project_dir if project_dir else worktree, timeout_s)
        if res.timed_out:
            raise GreenlineError("timeout", {"stage": "coverage", "timeout_s": timeout_s})
        if res.returncode == _PYTEST_NO_TESTS:
            return {}
        if res.returncode != 0:
            raise GreenlineError("tests_fail_on_base", failure_detail(res, worktree, label))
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
