"""SARIF 2.1.0 import, source="external", not scored (BACKEND_AGENT_GUIDE §6.1). Stub until later."""
from pathlib import Path

from greenline.models import Context, Finding


def import_sarif(paths: list[Path], ctx: Context) -> tuple[list[Finding], list[str], dict[str, int]]:
    """Returns (findings, tool names, counters for meta such as skipped results)."""
    return [], [], {}
