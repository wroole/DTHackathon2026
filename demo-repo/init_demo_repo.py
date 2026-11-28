"""Materialize demo-repo/ into a standalone git repo with main, patch-a, patch-b."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _copy_tree(src: Path, dst: Path) -> None:
    for item in src.rglob("*"):
        if item.is_file():
            rel = item.relative_to(src)
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def create_demo_git_repo(dest: Path) -> Path:
    root = Path(__file__).resolve().parent
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    _git(dest, "init", "-b", "main")
    _git(dest, "config", "user.email", "demo@greenline.local")
    _git(dest, "config", "user.name", "greenline-demo")

    _copy_tree(root / "base", dest)
    _git(dest, "add", ".")
    _git(dest, "commit", "-m", "feat: base orders & delivery module")

    # Branch patch-a
    _git(dest, "checkout", "-b", "patch-a", "main")
    _copy_tree(root / "patch_a", dest)
    _git(dest, "add", ".")
    _git(dest, "commit", "-m", "feat: centralize free delivery rule (>100 EUR)")

    # Branch patch-b
    _git(dest, "checkout", "-b", "patch-b", "main")
    _copy_tree(root / "patch_b", dest)
    _git(dest, "add", ".")
    _git(dest, "commit", "-m", "feat: add free delivery over 100 EUR")

    _git(dest, "checkout", "main")
    return dest


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/greenline-demo")
    out = create_demo_git_repo(target)
    print(f"Created demo git repo at {out} (branches: main, patch-a, patch-b)")
