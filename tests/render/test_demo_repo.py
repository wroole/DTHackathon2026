"""Verify each demo ref passes its unmutated test suite through the project runner."""

from __future__ import annotations

from pathlib import Path

from greenline.git import resolve_ref, worktree
from greenline.runner import run_tests


def test_demo_repo_branches_both_pass_pytest(materialized_demo_repo: Path) -> None:
    for branch in ("main", "patch-a", "patch-b"):
        sha = resolve_ref(materialized_demo_repo, branch)
        with worktree(materialized_demo_repo, sha) as tree:
            result = run_tests(tree, [], timeout_s=60)
        assert not result.timed_out and result.returncode == 0, (branch, result.stdout_tail, result.stderr_tail)
