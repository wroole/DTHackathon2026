"""Opt-in clean-install smoke test: python -m pytest tests/packaging/install.py"""

import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_tool_install_outlives_source(tmp_path, tiny_repo, monkeypatch):
    tools, bin_dir = tmp_path / "tools", tmp_path / "bin"
    monkeypatch.setenv("UV_TOOL_DIR", str(tools))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(bin_dir))
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)

    # Use the actual source distribution so the test cannot pick up files that
    # only exist in the developer's checkout. Never move or delete that checkout.
    subprocess.run(["uv", "build", "--sdist", "--out-dir", str(tmp_path), str(ROOT)],
                   cwd=tmp_path, check=True, timeout=180)
    archive, = tmp_path.glob("greenline-*.tar.gz")
    with tarfile.open(archive) as sdist:
        sdist.extractall(tmp_path / "src", filter="data")
    source, = (tmp_path / "src").iterdir()
    subprocess.run(["uv", "tool", "install", "--python", "3.12", "."],
                   cwd=source, check=True, timeout=180)
    shutil.rmtree(source)

    executable = shutil.which("greenline")
    assert executable and Path(executable).parent == bin_dir
    python = tools / "greenline" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run(["uv", "pip", "check", "--python", str(python)], cwd=tmp_path, check=True)
    samples = subprocess.check_output([
        str(python), "-I", "-c", "import pytest; from importlib.resources import files; "
        "print(files('greenline').joinpath('_preview'))"], cwd=tmp_path, text=True).strip()

    args = ["greenline", "check", "patch", "--repo", str(tiny_repo),
            "--checks", "empty_tests", "--offline", "--cache-dir", str(tmp_path / "cache"), "--format", "json"]
    report = json.loads(subprocess.check_output(args, cwd=tmp_path, timeout=30))
    head = subprocess.check_output(["git", "-C", str(tiny_repo), "rev-parse", "patch"], text=True).strip()
    assert report["command"] == "check" and report["checks_run"] == ["empty_tests"]
    assert report["refs"]["head"] == head and not report["meta"].get("stub")
    assert report["request"]["repo"] == "." and report["meta"]["stubbed"] == []
    for explain in (False, True):
        sample = Path(samples) / ("mock_report.json" if explain else "mock_report_noexplain.json")
        report = json.loads(subprocess.check_output(["greenline", "show", str(sample), "--format", "json"],
                                                   cwd=tmp_path, timeout=30))
        assert report["meta"]["stub"] is True and report["findings"]
        assert all((f["explanation"] is not None) == explain for f in report["findings"])
