"""Pure display-filter functions for greenline reports.

Filters run AFTER hashing and NEVER modify report.hash, report.scores,
or CLI exit codes.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from typing import Any, Literal

from greenline._compat import Finding, Report, Severity

_SEVERITY_RANK: dict[str, int] = {"high": 0, "medium": 1, "low": 2}
VALID_EVIDENCE_KINDS = frozenset({"mutant", "related", "counterexample", "explanation"})


@dataclass(frozen=True)
class RenderOptions:
    mode: Literal["quiet", "normal", "verbose"] = "normal"
    only: list[str] | None = None
    show_checks: list[str] | None = None
    min_severity: Severity | None = None
    file_glob: str | None = None
    top: int | None = None
    finding_id: str | None = None
    no_color: bool = False


def finding_sort_key(finding: Finding) -> tuple[int, str, int, int, str, str]:
    """Deterministic sort key: severity, file, line, check, id."""
    return (
        _SEVERITY_RANK.get(finding.severity, 99),
        finding.file,
        finding.lines[0],
        finding.lines[1],
        finding.check,
        finding.id,
    )


def _evidence_kind(ev: Any) -> str:
    if isinstance(ev, dict):
        return str(ev.get("kind", "unknown"))
    return str(getattr(ev, "kind", "unknown"))


def _filter_finding_evidence(finding: Finding, only: set[str]) -> Finding | None:
    """Filter evidence & explanation inside a finding according to --only."""
    want_ev_kinds = only - {"explanation"}
    want_explanation = "explanation" in only

    kept_evidence = (
        [ev for ev in finding.evidence if _evidence_kind(ev) in want_ev_kinds]
        if want_ev_kinds
        else []
    )
    kept_explanation = finding.explanation if want_explanation else None

    if not kept_evidence and kept_explanation is None:
        return None

    return finding.model_copy(
        update={"evidence": kept_evidence, "explanation": kept_explanation}
    )


def apply_filters(report: Report, opts: RenderOptions) -> Report:
    """Return a copy of report with display filters applied to findings only."""
    findings = list(report.findings)

    if opts.finding_id:
        findings = [f for f in findings if f.id == opts.finding_id]

    if opts.show_checks is not None:  # an explicitly empty UI selection shows no findings
        allowed_checks = set(opts.show_checks)
        findings = [f for f in findings if f.check in allowed_checks]

    if opts.min_severity:
        max_rank = _SEVERITY_RANK[opts.min_severity]
        findings = [f for f in findings if _SEVERITY_RANK.get(f.severity, 99) <= max_rank]

    if opts.file_glob:
        findings = [f for f in findings if fnmatch.fnmatch(f.file, opts.file_glob)]

    if opts.only is not None:
        only_set = set(opts.only)
        filtered_only: list[Finding] = []
        for f in findings:
            updated = _filter_finding_evidence(f, only_set)
            if updated is not None:
                filtered_only.append(updated)
        findings = filtered_only

    findings.sort(key=finding_sort_key)

    if opts.top is not None and opts.top >= 0:
        findings = findings[: opts.top]

    return report.model_copy(update={"findings": findings})
