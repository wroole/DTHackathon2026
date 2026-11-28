"""The single entry point the frontend calls (AGENTS.md "one call in, full data out").

Stub stage: analyze() returns the mock report, filtered to the requested checks, so the frontend
can build the whole CLI against it. Real steps replace this one by one (BACKEND_AGENT_GUIDE §2.1).
"""
from collections.abc import Callable
from pathlib import Path
from typing import Any

from greenline import report as report_mod
from greenline.errors import GreenlineError
from greenline.models import (
    ALL_CHECKS,
    AnalysisRequest,
    Context,
    Report,
    VarianceReport,
)

__all__ = ["GreenlineError", "analyze", "bench", "build_context", "llm_variance"]

ProgressFn = Callable[[str, int, int], None]
# shortcut: reads the repo's fixtures/ dir, so it only works from a source checkout; gone once analyze is real
_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _mock(request: AnalysisRequest) -> Report:
    name = "mock_report.json" if request.explain else "mock_report_noexplain.json"
    mock = Report.model_validate_json((_FIXTURES / name).read_text(encoding="utf-8"))
    checks = list(request.checks or ALL_CHECKS)
    findings = [f for f in mock.findings if f.check in checks or f.check == "external"]
    scores = {p: s.model_copy(update={"parts": [x for x in s.parts if x.check in checks]})
              for p, s in mock.scores.items()}
    out = mock.model_copy(update={
        "request": request, "checks_run": [c for c in mock.checks_run if c in checks],
        "findings": findings, "scores": scores, "meta": {**mock.meta, "stub": True},
    })
    return report_mod.finalize(out)


def analyze(request: AnalysisRequest, on_progress: ProgressFn | None = None) -> Report:
    """Returns the complete Report. Raises GreenlineError on bad input."""
    if len(request.refs) not in (1, 2):
        raise GreenlineError("bad_request", {"field": "refs", "count": len(request.refs)})
    if on_progress:
        on_progress("checks", 1, 1)
    return _mock(request)


def build_context(request: AnalysisRequest) -> Context:
    raise NotImplementedError("step 2: git worktrees + coverage map")


def llm_variance(request: AnalysisRequest, runs: int) -> VarianceReport:
    # shortcut: stub until AI/ML greenline/llm/variance.py exists
    h = analyze(request).hash
    return VarianceReport(runs=runs, model="stub", verdicts={}, our_hashes=[h] * runs)


def bench(dataset_dir: Path, seed: int = 0) -> Any:
    # shortcut: stub until AI/ML bench/ exists
    return {}
