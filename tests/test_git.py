import subprocess
from pathlib import Path

import pytest
from conftest import git

from greenline import git as g
from greenline.errors import GreenlineError


def test_not_a_git_repo(tmp_path: Path):
    with pytest.raises(GreenlineError) as e:
        g.repo_root(tmp_path)
    assert e.value.code == "not_git"


def test_resolve_ref(tiny_repo: Path):
    assert g.resolve_ref(tiny_repo, "patch") == git(tiny_repo, "rev-parse", "patch")
    for bad in ["nope", "", "--output=/tmp/x", "main; rm -rf /", "HEAD~99"]:
        with pytest.raises(GreenlineError) as e:
            g.resolve_ref(tiny_repo, bad)
        assert e.value.code == "bad_ref"


def test_changed_lines_only_python_new_side(tiny_repo: Path):
    base, ref = g.resolve_ref(tiny_repo, "main"), g.resolve_ref(tiny_repo, "patch")
    assert g.changed_lines(tiny_repo, base, ref) == {"calc.py": [2, 3, 4, 5, 6, 7, 8, 9]}


def test_parse_diff_rename_delete_and_unsafe_paths():
    diff = "\n".join([
        "diff --git a/old.py b/new.py", "--- a/old.py", "+++ b/new.py", "@@ -3 +3,2 @@",
        "--- a/gone.py", "+++ /dev/null", "@@ -1,2 +0,0 @@",
        "--- a/x.py", "+++ b/x.py", "@@ -5,2 +4,0 @@",            # pure deletion: no new lines
        "+++ b/../evil.py", "@@ -1 +1 @@",
        "+++ b/README.md", "@@ -1 +1 @@",
        "+++ b/new.py", "@@ -10 +11 @@",
    ])
    assert g.parse_diff(diff) == {"new.py": [3, 4, 11]}


def test_worktree_is_cleaned_up_even_on_error(tiny_repo: Path):
    sha = g.resolve_ref(tiny_repo, "patch")
    with pytest.raises(RuntimeError), g.worktree(tiny_repo, sha) as wt:
        assert "ship" in (wt / "calc.py").read_text()
        raise RuntimeError("boom")
    assert not wt.exists()
    listed = subprocess.run(["git", "-C", str(tiny_repo), "worktree", "list"],
                            capture_output=True, text=True).stdout
    assert str(wt) not in listed and len(listed.splitlines()) == 1
    assert git(tiny_repo, "status", "--porcelain") == ""  # nothing written into the repo


def test_worktree_does_not_run_repo_hooks(tiny_repo: Path, tmp_path: Path):
    marker = tmp_path / "hook_ran"
    hook = tiny_repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    git(tiny_repo, "worktree", "add", "-q", "--detach", str(tmp_path / "control"), "patch")
    assert marker.exists()  # control: plain git does run the hook
    marker.unlink()
    with g.worktree(tiny_repo, g.resolve_ref(tiny_repo, "patch")):
        pass
    assert not marker.exists()


def test_worktree_rejects_unresolved_ref(tiny_repo: Path):
    with pytest.raises(ValueError), g.worktree(tiny_repo, "main"):
        pass


def test_copy_works_on_a_read_only_repo_and_writes_nothing(tiny_repo: Path):
    # greenline must never write into the analyzed repo, so it even works when the repo is read-only.
    import hashlib
    import stat

    def fingerprint() -> str:
        files = sorted(p for p in tiny_repo.rglob("*") if p.is_file())
        return hashlib.sha256(b"".join(p.as_posix().encode() + p.read_bytes() for p in files)).hexdigest()

    before = fingerprint()
    every = [tiny_repo, *tiny_repo.rglob("*")]
    for p in every:
        p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    try:
        with g.worktree(tiny_repo, g.resolve_ref(tiny_repo, "patch")) as copy:
            assert "def ship" in (copy / "calc.py").read_text()
            assert (copy / "tests" / "test_calc.py").is_file() and not (copy / ".git").exists()
    finally:
        for p in every:
            p.chmod(p.stat().st_mode | stat.S_IWUSR)
    assert fingerprint() == before
