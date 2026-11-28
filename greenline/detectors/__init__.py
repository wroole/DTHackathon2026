"""Detector registry: check name -> detect(ctx) -> list[Finding]. `mutation` is not here (engine.py)."""
import importlib
from collections.abc import Callable
from typing import Any

from greenline.models import CheckName, Context, Finding

Detector = Callable[[Context], list[Finding]]

_MODULES: dict[CheckName, str] = {
    "duplication": "greenline.detectors.duplication",   # AI/ML
    "scattering": "greenline.detectors.scattering",     # AI/ML
    "change_sim": "greenline.detectors.change_sim",     # AI/ML
    "empty_tests": "greenline.detectors.empty_tests",
    "crap": "greenline.detectors.crap",
    "no_coverage": "greenline.detectors.no_coverage",
}


def stub(ctx: Context) -> list[Finding]:
    return []


def load_optional(module_name: str, attr: str, fallback: Any) -> Any:
    """module.attr, or fallback while the owner hasn't written the module yet."""
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        missing = e.name or ""
        # the module or its parent package (e.g. greenline.llm) isn't written yet -> fallback;
        # anything else means the module exists but one of its own imports is broken: surface it
        if not (module_name == missing or module_name.startswith(missing + ".")):
            raise
        return fallback
    return getattr(module, attr)


def get_detector(check: CheckName) -> Detector:
    """The module's detect(), or `stub` (returns []) while it doesn't exist."""
    return load_optional(_MODULES[check], "detect", stub)
