"""Executes MutantSpecs from AI/ML (BACKEND_AGENT_GUIDE §4). Stub until hour 6-9."""
from collections.abc import Callable

from greenline.models import Context, Finding, MutantResult, MutantSpec


def execute(specs: list[MutantSpec], ctx: Context,
            on_progress: Callable[[str, int, int], None] | None = None) -> list[MutantResult]:
    return []


def results_to_findings(results: list[MutantResult], ctx: Context) -> list[Finding]:
    return []
