"""Ref validation, worktrees, changed lines (BACKEND_AGENT_GUIDE §3.2). Stub, step 2."""
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def resolve_ref(repo: Path, ref: str) -> str:
    raise NotImplementedError


@contextmanager
def worktree(repo: Path, sha: str) -> Iterator[Path]:
    raise NotImplementedError
    yield Path()


def changed_lines(repo: Path, base: str, ref: str) -> dict[str, list[int]]:
    raise NotImplementedError
