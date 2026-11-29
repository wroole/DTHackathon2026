"""Report assembly: stable finding ids, deterministic order, canonical hash (BACKEND_AGENT_GUIDE §5)."""
import hashlib
import json
from collections.abc import Iterable
from typing import Any

from greenline.models import (
    AnalysisRequest,
    CheckName,
    Context,
    Finding,
    Report,
    Score,
    ScorePart,
)

TOOL_VERSION = "0.1.0"
ID_PREFIX: dict[str, str] = {
    "duplication": "dup", "scattering": "sca", "change_sim": "sim", "mutation": "mut",
    "empty_tests": "emp", "crap": "cpx", "no_coverage": "cov", "external": "ext",
}
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
# shortcut: placeholder until AI/ML scoring.py exists, then api.py calls scoring.score instead
_PLACEHOLDER_POINTS = {"high": 10, "medium": 5, "low": 2}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def finding_id(check: str, patch: str, file: str, lines: tuple[int, int],
               snippet: str | None = None, *, tool: str = "", rule_id: str = "") -> str:
    """Stable id. It includes the code, so it changes when the code changes."""
    if check == "external":
        key = f"{tool}|{rule_id}|{patch}|{file}|{lines[0]}|{lines[1]}"  # patch: A and B may both have it
    else:
        normalized = " ".join((snippet or "").split())
        key = f"{check}|{patch}|{file}|{lines[0]}|{lines[1]}|{normalized}"
    return f"{ID_PREFIX[check]}-{_sha(key)[:8]}"


def _sorted_finding(f: Finding) -> Finding:
    evidence = sorted(f.evidence, key=lambda e: _canonical(e.model_dump(mode="json")))
    return f.model_copy(update={"evidence": evidence})


def sort_findings(findings: Iterable[Finding]) -> list[Finding]:
    return sorted(
        (_sorted_finding(f) for f in findings),
        key=lambda f: (f.patch, _SEVERITY_RANK[f.severity], f.file, f.lines, f.check, f.id),
    )


def hashed_part(report: Report) -> dict[str, Any]:
    """Everything that defines the result, minus AI text and environment-specific values."""
    data = report.model_dump(mode="json", exclude={"hash", "meta"})
    # Absolute paths and the explain/offline flags are not part of the result (offline only says the
    # LLM answers come from cache). import_sarif paths are environment-specific too; the imported
    # findings themselves are hashed.
    for key in ("repo", "cache_dir", "explain", "offline", "import_sarif"):
        data["request"].pop(key, None)
    if report.schema_version in {"1", "2", "3"}:
        data["request"].pop("mutation_generator", None)  # preserve old reports' canonical hash
    for f in data["findings"]:
        f.pop("explanation", None)
    return data


def compute_hash(report: Report) -> str:
    return _sha(_canonical(hashed_part(report)))


def finalize(report: Report) -> Report:
    """Sort findings and set the hash. Call this on every report before returning it."""
    out = report.model_copy(update={"findings": sort_findings(report.findings)})
    return out.model_copy(update={"hash": compute_hash(out)})


def placeholder_score(findings: list[Finding], checks_run: list[CheckName]) -> Score:
    parts = []
    for check in checks_run:
        own = [f for f in findings if f.check == check]
        points = sum(_PLACEHOLDER_POINTS[f.severity] for f in own)
        parts.append(ScorePart(check=check, points=points, count=len(own), note="placeholder"))
    return Score(total=min(100, sum(p.points for p in parts)), parts=parts)


def build_report(ctx: Context, findings: list[Finding], command: str, *,
                 request: AnalysisRequest, refs: dict[str, str],
                 scores: dict[str, Score] | None = None, external_tools: list[str] | None = None,
                 meta: dict[str, Any] | None = None) -> Report:
    if scores is None:
        own = [f for f in findings if f.source != "external"]
        scores = {p.name: placeholder_score([f for f in own if f.patch == p.name], ctx.checks)
                  for p in ctx.patches}
    report = Report(
        tool_version=TOOL_VERSION, command=command, request=request, checks_run=ctx.checks,
        external_tools=sorted(external_tools or []), refs=refs, scores=scores,
        findings=findings, meta=meta or {},
    )
    return finalize(report)
