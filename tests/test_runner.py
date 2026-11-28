import os
import time
from pathlib import Path

import pytest

from greenline import runner


def test_argv_is_not_a_shell(tmp_path: Path):
    res = runner.run(["echo", "a; touch pwned"], tmp_path, 5)
    assert res.returncode == 0 and "a; touch pwned" in res.stdout_tail
    assert not (tmp_path / "pwned").exists()


def test_secrets_do_not_reach_child(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    res = runner.run_python(tmp_path, "import os; print(sorted(os.environ))", 10)
    assert "ANTHROPIC_API_KEY" not in res.stdout_tail
    assert "AWS_SECRET_ACCESS_KEY" not in res.stdout_tail


def test_timeout_kills_whole_process_group(tmp_path: Path):
    pidfile = tmp_path / "child.pid"
    code = ("import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
            "time.sleep(60)\n")
    start = time.monotonic()
    res = runner.run_python(tmp_path, code, timeout_s=2)
    assert res.timed_out and time.monotonic() - start < 10
    grandchild = int(pidfile.read_text())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild, 0)


def test_output_is_truncated_to_tail(tmp_path: Path):
    res = runner.run_python(tmp_path, "print('x' * 2_000_000); print('END')", 10)
    assert len(res.stdout_tail) <= runner.OUTPUT_TAIL_BYTES
    assert res.stdout_tail.rstrip().endswith("END")


def test_stdin_is_closed(tmp_path: Path):
    res = runner.run_python(tmp_path, "import sys; print(repr(sys.stdin.read()))", 5)
    assert res.stdout_tail.strip() == "''"


def test_run_tests_pass_fail_and_bad_id(tmp_path: Path):
    (tmp_path / "test_x.py").write_text("def test_ok():\n    pass\n\ndef test_bad():\n    assert 0\n")
    assert runner.run_tests(tmp_path, ["test_x.py::test_ok"], 30).returncode == 0
    assert runner.run_tests(tmp_path, ["test_x.py::test_bad"], 30).returncode == 1
    with pytest.raises(ValueError):
        runner.run_tests(tmp_path, ["--rootdir=/"], 30)
