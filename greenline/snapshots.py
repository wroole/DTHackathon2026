"""Copy Git-listed regular files to a private directory. Never register a worktree or touch an index."""
import hashlib
import os
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import batched
from pathlib import Path, PurePosixPath, PureWindowsPath

from greenline import git
from greenline.errors import GreenlineError

_SKIP = {".git", ".hg", ".svn", ".venv", "venv", ".tox", ".nox", "__pycache__", ".pytest_cache",
         ".mypy_cache", ".ruff_cache", ".hypothesis", "node_modules", ".ssh", ".aws", ".gnupg",
         ".netrc", "_netrc", ".pypirc", ".npmrc", "id_rsa", "id_ed25519", "credentials.json"}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".pyc")


@dataclass
class Snapshot:
    root: Path
    identity: str
    project_exists: bool
    lines: dict[str, list[int]]  # full scope in PatchCtx.changed, including empty Python files


def _error(reason: str) -> GreenlineError:
    return GreenlineError("bad_request", {"field": "snapshot", "reason": reason})


def _name(raw: bytes) -> str | None:
    name = raw.decode("utf-8")
    parts = name.split("/")
    if any(p.casefold() in _SKIP or p.casefold() == ".coverage" or p.casefold().startswith((".env", ".coverage.")) for p in parts):
        return None
    if name.casefold().endswith(_SECRET_SUFFIXES):
        return None
    if any(p in ("", ".", "..") or "\\" in p or ":" in p or p.endswith((".", " "))
           or PureWindowsPath(p).is_reserved() for p in parts):
        raise _error("A Git path cannot be safely materialized on this filesystem")
    return name


def _linked(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _regular(repo: Path, name: str):
    path = repo / name
    try:
        for parent in path.relative_to(repo).parents:
            if _linked((repo / parent).lstat()):
                return None
        st = path.lstat()
        return st if stat.S_ISREG(st.st_mode) and not _linked(st) else None
    except (FileNotFoundError, NotADirectoryError):  # deleted in the working tree
        return None


def _entries(repo: Path, sha: str | None, project: Path | None):
    paths = ["--", project.as_posix()] if project else []
    cmd = ["ls-tree", "-rz", "--full-tree", sha] if sha else ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    res = git.git_bytes(repo, *cmd, *paths)
    if res.returncode:
        raise _error("Git could not enumerate the selected files")
    entries = {}
    environments = set()
    for entry in res.stdout.split(b"\0"):
        if not entry:
            continue
        if sha:
            header, raw = entry.split(b"\t", 1)
            mode, _, oid = header.split()
            if mode not in (b"100644", b"100755"):
                continue  # symlink or submodule, not a regular blob
        else:
            raw, mode, oid = entry, None, None
        name = _name(raw)
        if name is not None:
            entries[name] = (mode, oid)
            if PurePosixPath(name).name.casefold() == "pyvenv.cfg":
                environments.add(PurePosixPath(name).parent)
    return [(name, *entries[name]) for name in sorted(entries)
            if not environments.intersection(PurePosixPath(name).parents)]


def _write(dest, name, source, executable, size=None):
    target = dest / name
    target.parent.mkdir(exist_ok=True, parents=True)
    digest = hashlib.sha256()
    with target.open("xb") as out:  # fail on a case or Unicode normalization collision
        while size is None or size:
            chunk = source.read(65536 if size is None else min(65536, size))
            if not chunk:
                if size:
                    raise _error("Git returned an incomplete blob")
                break
            digest.update(chunk)
            out.write(chunk)
            if size is not None:
                size -= len(chunk)
    if executable and os.name == "posix":
        target.chmod(0o755)
    return digest.digest()


def _working_files(repo, dest, entries):
    identity = hashlib.sha256(b"greenline-working-files-v1\0")
    for name, _, _ in entries:
        st = _regular(repo, name)
        if st is None:
            continue
        path = repo / name
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as src:
            if not os.path.samestat(st, os.fstat(src.fileno())) or not path.resolve().is_relative_to(repo):
                raise _error("A working file changed while preparing its snapshot; retry the analysis")
            executable = bool(st.st_mode & stat.S_IXUSR)
            digest = _write(dest, name, src, executable)
        identity.update(name.encode("utf-8") + b"\0" + bytes([executable]) + digest)
    return "worktree:" + identity.hexdigest()


def _commit_files(repo, dest, entries):
    # cat-file returns the exact committed bytes: no hooks, checkout filters or export-ignore.
    # Batch reads; spool to disk so a large binary fixture never needs to fit into RAM.
    for group in batched(entries, 128):
        with tempfile.TemporaryFile(dir=dest.parent) as blobs:
            res = git.git_bytes(repo, "cat-file", "--batch", input_data=b"".join(oid + b"\n" for _, _, oid in group), stdout=blobs)
            if res.returncode:
                raise _error("Git could not read the selected revision")
            blobs.seek(0)
            for name, mode, oid in group:
                header = blobs.readline().split()
                if len(header) != 3 or header[:2] != [oid, b"blob"] or not header[2].isdigit():
                    raise _error("A file in the selected revision is not available locally")
                _write(dest, name, blobs, mode == b"100755", int(header[2]))
                if blobs.read(1) != b"\n":
                    raise _error("Git returned an invalid blob")


@contextmanager
def snapshot(repo: Path, sha: str | None, project: Path | None = None):
    if sha is not None and not git._SHA.fullmatch(sha):
        raise ValueError("snapshot() takes a resolved commit SHA")
    repo = repo.resolve()
    if Path(tempfile.gettempdir()).resolve().is_relative_to(repo):
        raise _error("Choose a temporary directory outside the analyzed repository")
    if project is not None and (project.anchor or ".." in project.parts or _name(project.as_posix().encode()) is None):
        raise _error("The project folder must be a non-excluded directory inside the repository")
    with tempfile.TemporaryDirectory(prefix="greenline-snapshot-") as tmp:
        dest = Path(tmp)
        try:
            entries = _entries(repo, sha, project)
            identity = sha
            if sha:
                _commit_files(repo, dest, entries)
            else:
                identity = _working_files(repo, dest, entries)
            exists = project is None or (dest / project).is_dir()
            if project and not exists:  # distinguish an empty project from a missing one
                if sha:
                    exists = git.git_bytes(repo, "cat-file", "-t", f"{sha}:{project.as_posix()}").stdout == b"tree\n"
                else:
                    folder = repo / project
                    exists = folder.is_dir() and folder.resolve() == folder
            if exists and project:
                (dest / project).mkdir(parents=True, exist_ok=True)
            lines = {name: list(range(1, len((dest / name).read_bytes().splitlines()) + 1))
                     for name, _, _ in entries if name.endswith(".py") and (dest / name).is_file()}
        except (OSError, UnicodeError) as exc:
            raise _error("A snapshot file could not be read or copied") from exc
        yield Snapshot(dest, identity, exists, lines)
