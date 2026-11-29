"""pytest plugin loaded with `-p greenline._pytest_ctx` under `coverage run`.

Labels every executed line with the pytest node id of the running test (setup, call and teardown),
so coverage_map gets `tests/test_x.py::test_y` instead of coverage's dotted test_function names.
"""
import json
import os
from pathlib import Path

import coverage

_executed = 0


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
    _switch("")
