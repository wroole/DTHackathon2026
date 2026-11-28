"""Detector registry: check name -> detect(ctx) -> list[Finding]. `mutation` is not here (engine.py)."""
import importlib
from collections.abc import Callable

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


def _stub(ctx: Context) -> list[Finding]:
    return []


def get_detector(check: CheckName) -> Detector:
    """The module's detect(), or a stub returning [] while the owner has not written it yet."""
    name = _MODULES[check]
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name != name:  # the module exists but one of its own imports is broken: surface it
            raise
        return _stub
    return module.detect
