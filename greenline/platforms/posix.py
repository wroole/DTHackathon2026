"""Run the target in a new process group. Set limits in a fresh interpreter, not after fork."""
import ctypes
import os
import resource
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path


def _limit(kind: int, value: int) -> None:
    soft, hard = resource.getrlimit(kind)
    cap = min(n for n in (soft, hard, value) if n != resource.RLIM_INFINITY)
    resource.setrlimit(kind, (cap, cap))


@contextmanager
def managed(argv, cwd, env, out, err, *, cpu_s, memory_bytes, file_bytes):
    if sys.platform == "linux":
        # Do not expose the parent environment to a same-user child through /proc.
        if ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE) failed")
    command = [sys.executable, "-I", "-S", str(Path(__file__).resolve()),
               str(cpu_s), str(memory_bytes), str(file_bytes), *argv]
    proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                            stderr=err, start_new_session=True)
    try:
        yield proc
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # also stop descendants when the parent exited cleanly
        except ProcessLookupError:
            pass
        proc.wait()


if __name__ == "__main__":
    _limit(resource.RLIMIT_CPU, int(sys.argv[1]))
    if sys.platform == "linux":  # macOS does not reliably support an address-space cap
        _limit(resource.RLIMIT_AS, int(sys.argv[2]))
    _limit(resource.RLIMIT_FSIZE, int(sys.argv[3]))
    os.execvp(sys.argv[4], sys.argv[4:])
