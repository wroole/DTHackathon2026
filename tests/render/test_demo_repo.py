"""Verify demo-repo branches materialize and both patch-a and patch-b pass pytest."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEMO_INIT = ROOT / "demo-repo" / "init_demo_repo.py"


def test_demo_repo_branches_both_pass_pytest(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("init_demo_repo", DEMO_INIT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    repo = mod.create_demo_git_repo(tmp_path / "demo")

    for branch in ("main", "patch-a", "patch-b"):
        subprocess.run(["git", "checkout", branch], cwd=repo, check=True, capture_output=True)
        res = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"{branch} pytest failed:\n{res.stdout}\n{res.stderr}"
