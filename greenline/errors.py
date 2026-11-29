"""The one error type the frontend maps to messages.py texts and exit code 2."""
from typing import Any, Literal

ErrorCode = Literal["perun_config", "offline_cache_miss", "cache_error", "not_git", "bad_ref", "bad_request", "tests_fail_on_base", "no_coverage_data",
                    "no_api_key", "network", "empty_diff", "timeout", "bad_sarif", "cancelled", "bad_max_mutants"]


class GreenlineError(Exception):
    """`detail` must stay JSON-safe and never hold secrets or absolute internal paths."""

    def __init__(self, code: ErrorCode, detail: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail or {}
