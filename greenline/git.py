"""Ref validation, worktrees, changed lines (BACKEND_AGENT_GUIDE §3.2).

Refs and paths come from the user: always an argument list, `--end-of-options` before user values,
and hooks / external diff drivers switched off so git itself never runs repo-controlled code.
"""
import re
import shutil
import subprocess
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from greenline.errors import GreenlineError

GIT_TIMEOUT_S = 120
_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    argv = ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false",
            *args]
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                              stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired as e:
        raise GreenlineError("timeout", {"stage": "git", "command": args[0]}) from e


def repo_root(repo: Path) -> Path:
    res = _git(repo, "rev-parse", "--show-toplevel")
    if res.returncode != 0:
        raise GreenlineError("not_git", {"repo": repo.name})
    return Path(res.stdout.strip())


def remote_url(repo: Path) -> str | None:
    res = _git(repo, "config", "--get", "remote.origin.url")
    url = res.stdout.strip()
    return url if res.returncode == 0 and url else None


def resolve_ref(repo: Path, ref: str) -> str:
    """Full commit sha for ref, or GreenlineError('bad_ref')."""
    if not ref or ref.startswith("-"):
        raise GreenlineError("bad_ref", {"ref": ref})
    res = _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    sha = res.stdout.strip()
    if res.returncode != 0 or not _SHA.fullmatch(sha):
        raise GreenlineError("bad_ref", {"ref": ref})
    return sha


@contextmanager
def worktree(repo: Path, sha: str) -> Generator[Path]:
    """A detached worktree of sha in a temp dir, removed afterwards, also on Ctrl+C."""
    if not _SHA.fullmatch(sha):
        raise ValueError("worktree() takes a resolved sha, call resolve_ref first")
    path = Path(tempfile.mkdtemp(prefix="greenline-wt-"))
    try:
        res = _git(repo, "worktree", "add", "--detach", "--end-of-options", str(path), sha)
        if res.returncode != 0:
            raise GreenlineError("bad_ref", {"ref": sha})
        yield path
    finally:
        _git(repo, "worktree", "remove", "--force", str(path))
        shutil.rmtree(path, ignore_errors=True)
        _git(repo, "worktree", "prune")


def _safe_path(raw: str) -> str | None:
    """Repo-relative posix path, or None for anything we refuse (quoted, absolute, '..')."""
    if raw.startswith('"'):
        return None  # shortcut: git quotes paths with control chars/quotes; skipped, unquote if needed
    p = PurePosixPath(raw)
    if p.is_absolute() or ".." in p.parts:
        return None
    return p.as_posix()


def parse_diff(diff: str) -> dict[str, list[int]]:
    """`git diff -U0` text -> new-side changed line numbers per .py file. Deleted files are skipped."""
    changed: dict[str, list[int]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = _safe_path(target[2:]) if target.startswith("b/") else None
            if current is not None and not current.endswith(".py"):
                current = None
        elif current is not None and (m := _HUNK.match(line)):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            changed.setdefault(current, []).extend(range(start, start + count))
    return {f: sorted(set(lines)) for f, lines in sorted(changed.items()) if lines}


def changed_lines(repo: Path, base: str, ref: str) -> dict[str, list[int]]:
    """Changed .py lines of ref against its merge base with base. Both must be resolved shas."""
    if not (_SHA.fullmatch(base) and _SHA.fullmatch(ref)):
        raise ValueError("changed_lines() takes resolved shas")
    res = _git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "-M",
               "--diff-filter=AMR", f"{base}...{ref}", "--", "*.py")
    if res.returncode != 0:
        raise GreenlineError("bad_ref", {"ref": ref})
    return parse_diff(res.stdout)
