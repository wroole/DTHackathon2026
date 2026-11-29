import subprocess
from pathlib import Path

import pytest

BASE_FILES = {
    "calc.py": "def add(a, b):\n    return a + b\n",
    "tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
}
# patch: changes add(), adds an untested function and a non-python file
PATCH_FILES = {
    "calc.py": "def add(a, b):\n    total = a + b\n    return total\n\n\n"
               "def ship(total):\n    if total >= 100:\n        return 'courier'\n    return 'post'\n",
    "notes.txt": "not python\n",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                           *args], check=True, capture_output=True, text=True).stdout.strip()


def write_files(repo: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)


@pytest.fixture
def tiny_repo(tmp_path: Path) -> Path:
    """main = base commit, branch `patch` = one commit on top."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write_files(repo, BASE_FILES)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "patch")
    write_files(repo, PATCH_FILES)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "patch")
    git(repo, "checkout", "-q", "main")
    return repo

