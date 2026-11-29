"""The only place untrusted code from the analyzed repo runs (BACKEND_AGENT_GUIDE §3.3).

No shell, a timeout for the process tree, an allowlisted env, closed stdin and bounded output tails.
"""
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import CancelledError
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from threading import Event

OUTPUT_TAIL_BYTES = 64 * 1024
MEMORY_LIMIT_BYTES = 4 * 1024**3
FILE_SIZE_LIMIT_BYTES = 256 * 1024**2   # per file the child writes, incl. its stdout/stderr files
_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT")
analysis_cancel: ContextVar[Event | None] = ContextVar("greenline_cancel", default=None)

if os.name == "nt":
    from greenline.platforms.windows import managed
else:
    from greenline.platforms.posix import managed


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout_tail: str
    stderr_tail: str
    timed_out: bool
    duration: float


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Allowlist, so PERUN_API_KEY and any other secret never reach the child."""
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.update({"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0"})
    env.update(extra or {})
    return env


def _tail(f) -> str:
    f.seek(0, os.SEEK_END)
    f.seek(max(0, f.tell() - OUTPUT_TAIL_BYTES))
    return f.read().decode("utf-8", errors="replace")


def run(argv: list[str], cwd: Path, timeout_s: float,
        env_extra: dict[str, str] | None = None, *, cancel: Event | None = None) -> RunResult:
    """Run argv (never a shell string) in cwd. A timeout is a result, not an exception."""
    cancel = cancel if cancel is not None else analysis_cancel.get()
    if cancel is not None and cancel.is_set():
        raise CancelledError
    start = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        timed_out = False
        with managed(argv, cwd, clean_env(env_extra), out, err, cpu_s=int(timeout_s) + 5,
                     memory_bytes=MEMORY_LIMIT_BYTES, file_bytes=FILE_SIZE_LIMIT_BYTES) as proc:
            while True:
                if cancel is not None and cancel.is_set():
                    raise CancelledError
                left = max(0, timeout_s - (time.monotonic() - start))
                try:
                    proc.wait(timeout=min(left, 0.1) if cancel is not None else left)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() - start >= timeout_s:
                        timed_out = True
                        break
        return RunResult(returncode=proc.returncode, stdout_tail=_tail(out), stderr_tail=_tail(err),
                         timed_out=timed_out, duration=time.monotonic() - start)


def project_env(worktree: Path) -> dict[str, str]:
    """Prefer the selected src-layout project over an editable install of a different revision."""
    src = worktree / "src"
    return {"PYTHONPATH": str(src.resolve())} if src.is_dir() else {}


def run_python(worktree: Path, code: str, timeout_s: float) -> RunResult:
    """`python -c code` with the worktree as cwd, so its modules import (used by AI/ML change_sim)."""
    return run([sys.executable, "-c", code], worktree, timeout_s, project_env(worktree))


def run_tests(worktree: Path, test_ids: list[str], timeout_s: float,
              extra_args: list[str] | None = None, *, cancel: Event | None = None) -> RunResult:
    """Run pytest on the given node ids. An empty list runs the whole suite."""
    bad = [t for t in test_ids if t.startswith("-")]
    if bad:  # a node id must never be read as a pytest option
        raise ValueError(f"invalid test id: {bad[0]!r}")
    argv = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
            *(extra_args or []), *test_ids]
    return run(argv, worktree, timeout_s, project_env(worktree), cancel=cancel)
