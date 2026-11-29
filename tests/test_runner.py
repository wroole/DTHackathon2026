import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from greenline import runner


def test_argv_is_not_a_shell(tmp_path: Path):
    res = runner.run([sys.executable, "-c", "import sys; print(sys.argv[1])", "a; touch pwned"], tmp_path, 5)
    assert res.returncode == 0 and "a; touch pwned" in res.stdout_tail
    assert not (tmp_path / "pwned").exists()


def test_secrets_do_not_reach_child(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PERUN_API_KEY", "sk-test-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    res = runner.run_python(tmp_path, "import os; print(sorted(os.environ))", 10)
    assert "PERUN_API_KEY" not in res.stdout_tail
    assert "AWS_SECRET_ACCESS_KEY" not in res.stdout_tail


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object startup gate")
def test_target_cannot_start_when_job_assignment_fails(tmp_path, monkeypatch):
    from greenline.platforms import windows

    def unavailable(*args):
        raise OSError("job assignment unavailable")

    monkeypatch.setattr(windows, "_assign", unavailable)
    with pytest.raises(OSError, match="job assignment unavailable"):
        runner.run_python(tmp_path, "from pathlib import Path; Path('started').touch()", 5)
    assert not (tmp_path / "started").exists()


@pytest.mark.skipif(not os.path.exists("/proc/self/environ"), reason="Linux /proc only")
def test_child_cannot_read_parent_environ_or_mem(tmp_path: Path):
    code = ("import os\n"
            "for f in ('environ', 'mem'):\n"
            "    try:\n"
            "        open(f'/proc/{os.getppid()}/' + f, 'rb').read(1); print(f, 'READ')\n"
            "    except OSError:\n"
            "        print(f, 'denied')\n")
    res = runner.run_python(tmp_path, code, 10)
    assert "READ" not in res.stdout_tail and res.stdout_tail.count("denied") == 2


@pytest.mark.skipif(os.name != "posix", reason="per-file size limits are POSIX-only")
def test_file_size_is_capped(tmp_path: Path):
    code = ("import signal; signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
            f"open('big', 'wb').write(b'0' * ({runner.FILE_SIZE_LIMIT_BYTES} + 1))\n")
    runner.run_python(tmp_path, code, 30)  # the kernel stops the write at the cap
    assert (tmp_path / "big").stat().st_size <= runner.FILE_SIZE_LIMIT_BYTES


@pytest.mark.parametrize("end", ["success", "failure", "timeout", "interrupt"])
def test_termination_releases_grandchild_resources(tmp_path: Path, monkeypatch, end):
    # Binding the same port again checks resource release on Windows and POSIX, including when
    # an orphaned process has exited but its PID has not yet been reaped by init.
    child = ("import socket,time; from pathlib import Path; s=socket.socket(); "
             "s.bind(('127.0.0.1',0)); s.listen(); "
             "Path('port').write_text(str(s.getsockname()[1])); time.sleep(60)")
    code = ("import subprocess,sys,time\nfrom pathlib import Path\n"
            f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
            "while not Path('port').exists(): time.sleep(0.01)\n")
    if end in ("timeout", "interrupt"):
        code += "time.sleep(60)"
    elif end == "failure":
        code += "sys.exit(3)"
    if end == "interrupt":
        wait = subprocess.Popen.wait

        def interrupt(proc, timeout=None):
            if timeout is not None:
                deadline = time.monotonic() + 5
                while not (tmp_path / "port").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                raise KeyboardInterrupt
            return wait(proc)

        monkeypatch.setattr(subprocess.Popen, "wait", interrupt)
        with pytest.raises(KeyboardInterrupt):
            runner.run_python(tmp_path, code, 10)
    else:
        res = runner.run_python(tmp_path, code, 2 if end == "timeout" else 10)
        assert res.timed_out == (end == "timeout")
        if not res.timed_out:
            assert res.returncode == (3 if end == "failure" else 0)
    port = int((tmp_path / "port").read_text())
    deadline = time.monotonic() + 2
    with socket.socket() as probe:
        while True:
            try:
                probe.bind(("127.0.0.1", port))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)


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
