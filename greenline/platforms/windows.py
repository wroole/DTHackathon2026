"""Own a kill-on-close Job Object for each target, including all its descendants."""
import ctypes as c
import subprocess
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path


class _BasicLimits(c.Structure):
    _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                ("min_ws", c.c_size_t), ("max_ws", c.c_size_t), ("active_limit", w.DWORD),
                ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]


class _ExtendedLimits(c.Structure):
    _fields_ = [("basic", _BasicLimits), ("io_counters", c.c_uint64 * 6),
                ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
                ("peak_process_memory", c.c_size_t), ("peak_job_memory", c.c_size_t)]


class _Accounting(c.Structure):
    _fields_ = [("times", c.c_int64 * 4), ("page_faults", w.DWORD), ("total", w.DWORD),
                ("active", w.DWORD), ("terminated", w.DWORD)]


_kernel = c.WinDLL("kernel32", use_last_error=True)


def _function(name, result, *args):
    func = getattr(_kernel, name)
    func.restype, func.argtypes = result, args

    def checked(*values):
        value = func(*values)
        if not value:
            raise c.WinError(c.get_last_error())
        return value

    return checked


_create = _function("CreateJobObjectW", w.HANDLE, c.c_void_p, w.LPCWSTR)
_set = _function("SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
_query = _function("QueryInformationJobObject", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p)
_open = _function("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_assign = _function("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
_terminate = _function("TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
_close = _function("CloseHandle", w.BOOL, w.HANDLE)


def _drain(job) -> None:
    _terminate(job, 1)
    accounting = _Accounting()
    deadline = time.monotonic() + 5
    while True:
        _query(job, 1, c.byref(accounting), c.sizeof(accounting), None)
        if accounting.active == 0:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("Windows did not finish terminating the process job")
        time.sleep(0.01)


@contextmanager
def managed(argv, cwd, env, out, err, *, cpu_s, memory_bytes, file_bytes):
    job = _create(None, None)  # not inheritable: the last handle belongs to this runner
    try:
        limits = _ExtendedLimits()
        # KILL_ON_JOB_CLOSE | PROCESS_TIME | PROCESS_MEMORY; no breakaway permission.
        limits.basic.flags = 0x2000 | 0x0002 | 0x0100
        limits.basic.process_time = cpu_s * 10_000_000  # Win32 uses 100 ns ticks
        limits.process_memory = min(memory_bytes, c.c_size_t(-1).value)
        _set(job, 9, c.byref(limits), c.sizeof(limits))
        # Only this trusted, isolated stdlib bootstrap can execute before assignment. It exits on
        # pipe EOF if its parent dies before releasing it. Target stdin is always closed.
        bootstrap = ("import subprocess,sys\nif sys.stdin.buffer.read(1) != b'G': sys.exit(1)\n"
                     "sys.exit(subprocess.call(sys.argv[2:], cwd=sys.argv[1], stdin=subprocess.DEVNULL))")
        proc = subprocess.Popen([sys.executable, "-I", "-S", "-c", bootstrap, str(cwd.resolve()), *argv],
                                cwd=Path(sys.executable).parent,
                                env=env, stdin=subprocess.PIPE, stdout=out, stderr=err)
        try:
            handle = _open(0x0100 | 0x0001, False, proc.pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            try:
                _assign(job, handle)
            finally:
                _close(handle)
            proc.stdin.write(b"G")
            proc.stdin.close()
            yield proc
        finally:
            try:
                _drain(job)
            finally:
                proc.kill()  # assignment failure: stop the still-blocked trusted bootstrap too
                proc.stdin.close()
                proc.wait()
    finally:
        _close(job)
