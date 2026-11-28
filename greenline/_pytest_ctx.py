"""pytest plugin loaded with `-p greenline._pytest_ctx` under `coverage run`.

Labels every executed line with the pytest node id of the running test (setup, call and teardown),
so coverage_map gets `tests/test_x.py::test_y` instead of coverage's dotted test_function names.
"""
import coverage


def _switch(label: str) -> None:
    cov = coverage.Coverage.current()
    if cov is not None:
        cov.switch_context(label)


def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    _switch(nodeid)


def pytest_runtest_logfinish(nodeid: str, location: object) -> None:
    _switch("")
