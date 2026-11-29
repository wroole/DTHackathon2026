"""Ref validation, worktrees, changed lines (BACKEND_AGENT_GUIDE §3.2).

Refs and paths come from the user: always an argument list, `--end-of-options` before user values,
and hooks / external diff drivers switched off so git itself never runs repo-controlled code.
"""
import os
import re
import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from greenline.errors import GreenlineError

GIT_TIMEOUT_S = 120
_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git_bytes(repo: Path, *args: str, input_data: bytes | None = None, stdout=subprocess.PIPE):
    argv = ["git", "--no-optional-locks", "--literal-pathspecs", "-C", str(repo),
            "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "core.quotePath=false", *args]
    # A missing object in a partial clone is not permission to contact its remote.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        return subprocess.run(argv, input=input_data, stdout=stdout, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL if input_data is None else None,
                              timeout=GIT_TIMEOUT_S, env=env, check=False)
    except subprocess.TimeoutExpired as e:
        raise GreenlineError("timeout", {"stage": "git", "command": args[0]}) from e


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    res = git_bytes(repo, *args)
    return subprocess.CompletedProcess(res.args, res.returncode, res.stdout.decode("utf-8", "replace"),
                                       res.stderr.decode("utf-8", "replace"))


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
    if not ref or ref.startswith("-") or "\0" in ref:
        raise GreenlineError("bad_ref", {"ref": ref})
    res = _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    sha = res.stdout.strip()
    if res.returncode != 0 or not _SHA.fullmatch(sha):
        raise GreenlineError("bad_ref", {"ref": ref})
    return sha


@dataclass(frozen=True)
class Revision:
    requested: str
    effective: str
    sha: str
    available_steps: int | None = None


def resolve_revision(repo: Path, requested: str) -> Revision:
    """Only clamp an excessive trailing ~N on a valid commit; walk first parents, even in a shallow clone."""
    match = re.fullmatch(r"(.+)~([0-9]+)", requested)
    if not match:
        return Revision(requested, requested, resolve_ref(repo, requested))
    prefix, count = match.groups()
    tip = resolve_ref(repo, prefix)
    # Pin the prefix before walking. Do not feed huge decimal strings into Git's integer parser.
    digits = count.lstrip("0") or "0"
    if len(digits) < 10:
        try:
            return Revision(requested, requested, resolve_ref(repo, f"{tip}~{digits}"))
        except GreenlineError as exc:
            if exc.code != "bad_ref":
                raise
    history = _git(repo, "rev-list", "--first-parent", "--count", tip)
    if history.returncode or not history.stdout.strip().isdigit():
        raise GreenlineError("bad_ref", {"ref": requested})
    depth = int(history.stdout) - 1
    if (len(digits), digits) <= (len(str(depth)), str(depth)):
        return Revision(requested, requested, resolve_ref(repo, f"{tip}~{digits}"))
    return Revision(requested, f"{prefix}~{depth}", resolve_ref(repo, f"{tip}~{depth}"), depth)


@contextmanager
def worktree(repo: Path, sha: str) -> Generator[Path]:
    """Compatibility helper for callers that need only the files of one commit."""
    from greenline.snapshots import snapshot
    with snapshot(repo, sha) as source:
        yield source.root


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
               "--diff-filter=AMR", f"{base}...{ref}", "--")
    if res.returncode != 0:
        raise GreenlineError("bad_ref", {"ref": ref})
    return parse_diff(res.stdout)
