import os
import subprocess
from pathlib import Path

import pytest
from conftest import git

from greenline import git as g
from greenline.errors import GreenlineError
from greenline.snapshots import snapshot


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
    hook.write_bytes(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n".encode())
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


def test_working_snapshot_uses_actual_files_without_touching_git(tiny_repo, tmp_path):
    root = tiny_repo
    (root / "calc.py").write_bytes(b"staged\n")
    git(root, "add", "calc.py")
    (root / "calc.py").write_bytes(b"working\n")
    (root / "tests/test_calc.py").unlink()
    (root / ".gitignore").write_bytes(b"ignored*\n")
    for name in ["ignored.py", ".env.local", "fixture data.bin", "новий.py"]:
        (root / name).write_bytes(b"123\n")
    before = (root / ".git/index").read_bytes()
    with snapshot(root, None) as copy:
        assert copy.lines == {"calc.py": [1], "новий.py": [1]}
        assert (copy.root / "calc.py").read_bytes() == b"working\n"
        assert not any((copy.root / n).exists() for n in (".git", ".env.local", "tests/test_calc.py", "ignored.py"))
        assert (copy.root / "fixture data.bin").read_bytes() == b"123\n"
        assert not (root / ".git/worktrees").exists()
    assert not copy.root.exists() and (root / ".git/index").read_bytes() == before
    with snapshot(root, None) as repeat:
        assert repeat.identity == copy.identity
    (root / "fixture data.bin").write_bytes(b"changed test input\n")
    with snapshot(root, None) as other:
        assert other.identity != copy.identity


def test_commit_snapshot_uses_exact_blobs_including_export_ignored_tests(tiny_repo):
    (tiny_repo / ".gitattributes").write_bytes(b"tests/** export-ignore\n")
    (tiny_repo / ".env").write_bytes(b"synthetic test credential\n")
    git(tiny_repo, "add", "-f", ".env", ".gitattributes")
    git(tiny_repo, "commit", "-qm", "archive settings")
    with snapshot(tiny_repo, g.resolve_ref(tiny_repo, "HEAD")) as copy:
        assert "tests/test_calc.py" in copy.lines and not (copy.root / ".env").exists()
        assert not (tiny_repo / ".git/worktrees").exists() and not (copy.root / ".git").exists()


def test_file_replaced_by_link_or_directory_junction_is_not_copied(tiny_repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "test_calc.py").write_text("raise AssertionError()")
    (tiny_repo / "tests/test_calc.py").unlink()
    (tiny_repo / "tests").rmdir()
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(tiny_repo / "tests"))
    else:
        (tiny_repo / "tests").symlink_to(outside, target_is_directory=True)
    with snapshot(tiny_repo, None) as copy:
        assert not (copy.root / "tests").exists() and "tests/test_calc.py" not in copy.lines


def test_clamped_first_parent_history_and_unknown_prefix(tiny_repo, tmp_path):
    git(tiny_repo, "checkout", "-qb", "side", "main")
    (tiny_repo / "side").write_text("side")
    git(tiny_repo, "add", "side")
    git(tiny_repo, "commit", "-qm", "side")
    git(tiny_repo, "checkout", "-q", "patch")
    git(tiny_repo, "merge", "--no-ff", "-qm", "merge side", "side")
    ref = g.resolve_revision(tiny_repo, "patch~9999")
    assert (ref.effective, ref.available_steps, ref.sha) == ("patch~2", 2, g.resolve_ref(tiny_repo, "main"))
    assert g.resolve_revision(tiny_repo, "patch^2").sha == g.resolve_ref(tiny_repo, "side")
    local = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth=1", "--branch=patch", tiny_repo.as_uri(), str(local))
    assert g.resolve_revision(local, "patch~10").available_steps == 0
    with pytest.raises(GreenlineError, match="bad_ref"):
        g.resolve_revision(tiny_repo, "absent~9999")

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
