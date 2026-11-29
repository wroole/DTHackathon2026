"""pytest plugin loaded with `-p greenline._pytest_ctx` under `coverage run`.

Labels every executed line with the pytest node id of the running test (setup, call and teardown),
so coverage_map gets `tests/test_x.py::test_y` instead of coverage's dotted test_function names.
"""
import json
import os
import time
from pathlib import Path

import coverage

_executed = 0
_finished = 0
_total = 0
_last_write = 0.0
PROGRESS_EVERY_S = 0.1  # greenline reads the file a few times per second; more writes are wasted


def _report_progress(force: bool = False) -> None:
    """Write "finished total" for greenline's progress bar (atomically, so it never reads half a line)."""
    global _last_write
    path = os.environ.get("GREENLINE_PYTEST_PROGRESS")
    if not path or (not force and time.monotonic() - _last_write < PROGRESS_EVERY_S):
        return
    _last_write = time.monotonic()
    try:
        Path(path + ".tmp").write_text(f"{_finished} {_total}", encoding="ascii")
        os.replace(path + ".tmp", path)
    except OSError:
        pass  # progress is cosmetic; never fail the user's test run over it


def pytest_collection_finish(session):
    global _total
    _total = len(session.items)
    _report_progress(force=True)


def pytest_runtest_logreport(report):
    global _executed
    if report.when == "call" and not report.skipped:
        _executed += 1


def pytest_sessionfinish(session, exitstatus):
    if path := os.environ.get("GREENLINE_PYTEST_SUMMARY"):
        Path(path).write_text(json.dumps({"collected": session.testscollected, "executed": _executed}),
                              encoding="ascii")


def _switch(label: str) -> None:
    cov = coverage.Coverage.current()
    if cov is not None:
        cov.switch_context(label)


def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    _switch(nodeid)


def pytest_runtest_logfinish(nodeid: str, location: object) -> None:
    global _finished
    _switch("")
    _finished += 1
    _report_progress()
