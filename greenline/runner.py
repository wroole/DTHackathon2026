"""The only place untrusted code from the analyzed repo runs (BACKEND_AGENT_GUIDE §3.3).

No shell, a timeout that kills the whole process group, an allowlisted env (no secrets), stdin closed,
output kept on disk and only its tail read back, CPU/memory rlimits on Linux.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

OUTPUT_TAIL_BYTES = 64 * 1024
MEMORY_LIMIT_BYTES = 4 * 1024**3
FILE_SIZE_LIMIT_BYTES = 256 * 1024**2   # per file the child writes, incl. its stdout/stderr files
_PR_SET_DUMPABLE = 4
# shortcut: a test that calls setsid() escapes the group kill; Docker mode is the real boundary,
# upgrade to a cgroup / PID namespace per job if we ever run outside Docker by default
_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "SYSTEMROOT")


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout_tail: str
    stderr_tail: str
    timed_out: bool
    duration: float


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Allowlist, so ANTHROPIC_API_KEY and any other secret never reach the child."""
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.update({"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"})
    env.update(extra or {})
    return env


def _limits(cpu_s: int) -> None:  # runs in the child between fork and exec
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_BYTES))


def _protect_parent() -> None:
    """Make this process non-dumpable: same-uid children can no longer read our
    /proc/<pid>/environ (which still holds ANTHROPIC_API_KEY) or /proc/<pid>/mem."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE, 0) failed")


def _tail(f) -> str:
    f.seek(0, os.SEEK_END)
    f.seek(max(0, f.tell() - OUTPUT_TAIL_BYTES))
    return f.read().decode("utf-8", errors="replace")


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # the group is already gone


def run(argv: list[str], cwd: Path, timeout_s: float,
        env_extra: dict[str, str] | None = None) -> RunResult:
    """Run argv (never a shell string) in cwd. A timeout is a result, not an exception."""
    cpu_s = int(timeout_s) + 5
    preexec = None
    if sys.platform == "linux":
        _protect_parent()
        preexec = lambda: _limits(cpu_s)
    start = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(argv, cwd=cwd, env=clean_env(env_extra), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, start_new_session=True,
                                preexec_fn=preexec)  # noqa: PLW1509 - the engine uses processes, not threads
        timed_out = False
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _kill_group(proc.pid)  # also reaps grandchildren a finished test left behind
            proc.wait()
        return RunResult(returncode=proc.returncode, stdout_tail=_tail(out), stderr_tail=_tail(err),
                         timed_out=timed_out, duration=time.monotonic() - start)


def run_python(worktree: Path, code: str, timeout_s: float) -> RunResult:
    """`python -c code` with the worktree as cwd, so its modules import (used by AI/ML change_sim)."""
    return run([sys.executable, "-c", code], worktree, timeout_s)


def run_tests(worktree: Path, test_ids: list[str], timeout_s: float,
              extra_args: list[str] | None = None) -> RunResult:
    """Run pytest on the given node ids. An empty list runs the whole suite."""
    bad = [t for t in test_ids if t.startswith("-")]
    if bad:  # a node id must never be read as a pytest option
        raise ValueError(f"invalid test id: {bad[0]!r}")
    argv = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
            *(extra_args or []), *test_ids]
    return run(argv, worktree, timeout_s)
