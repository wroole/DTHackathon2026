"""The only place untrusted code from the analyzed repo runs (BACKEND_AGENT_GUIDE §3.3). Stub, step 2."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout_tail: str
    stderr_tail: str
    timed_out: bool
    duration: float


def run(argv: list[str], cwd: Path, timeout_s: float) -> RunResult:
    raise NotImplementedError


def run_python(worktree: Path, code: str, timeout_s: float) -> RunResult:
    raise NotImplementedError


def run_tests(worktree: Path, test_ids: list[str], timeout_s: float) -> RunResult:
    raise NotImplementedError
