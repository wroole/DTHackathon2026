"""Throwaway output mockup script (FRONTEND_AGENT_GUIDE §1.1) with fake data."""

from pathlib import Path

from greenline._compat import AnalysisRequest, _stub_analyze
from greenline.render import RenderOptions, render_text
from greenline.render.style import make_console


def main() -> None:
    req = AnalysisRequest(repo=Path("."), base="main", refs=["patch-a", "patch-b"], explain=True)
    report = _stub_analyze(req)
    console = make_console(width=100)
    render_text(report, console, RenderOptions(mode="normal"))


if __name__ == "__main__":
    main()
