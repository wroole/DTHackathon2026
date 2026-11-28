"""Frontend compatibility layer for pre-backend and post-backend operation.

Imports the real contract and API from ``greenline.models`` / ``greenline.api``
when Backend modules are present, and falls back to contract-compatible v1
models and a mock/SARIF-capable stub when running before Backend merges.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated, Any, Callable, Literal, Union

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 1. Contract models (owned by Backend once greenline/models.py exists)
# ---------------------------------------------------------------------------
try:  # pragma: no cover - exercised once Backend lands models.py
    from greenline.models import (  # type: ignore[import-not-found]
        ALL_CHECKS,
        SCHEMA_VERSION,
        AnalysisRequest,
        CheckName,
        CounterexampleEv,
        Evidence,
        Explanation,
        Finding,
        Lines,
        MutantEv,
        RelatedEv,
        Report,
        Score,
        ScorePart,
        Severity,
        VarianceReport,
    )

    USING_REAL_MODELS = True
except ImportError:
    USING_REAL_MODELS = False
    SCHEMA_VERSION = "1"
    Severity = Literal["low", "medium", "high"]
    Lines = tuple[int, int]
    CheckName = Literal[
        "mutation",
        "duplication",
        "scattering",
        "change_sim",
        "empty_tests",
        "crap",
        "no_coverage",
    ]
    ALL_CHECKS: tuple[CheckName, ...] = (
        "mutation",
        "duplication",
        "scattering",
        "change_sim",
        "empty_tests",
        "crap",
        "no_coverage",
    )

    class AnalysisRequest(BaseModel):
        repo: Path
        base: str = "main"
        refs: list[str]
        checks: list[CheckName] | None = None
        explain: bool = False
        seed: int = 0
        max_mutants: int = 60
        offline: bool = False
        cache_dir: Path | None = None
        import_sarif: list[Path] = []

    class RelatedEv(BaseModel):
        kind: Literal["related"] = "related"
        file: str
        lines: Lines
        snippet: str | None = None

    class MutantEv(BaseModel):
        kind: Literal["mutant"] = "mutant"
        mutant_id: str
        diff: str
        status: Literal["survived", "killed", "timeout", "error"]
        operator: str
        origin: Literal["rule", "llm"]
        tests: list[str]
        maybe_equivalent: bool = False

    class CounterexampleEv(BaseModel):
        kind: Literal["counterexample"] = "counterexample"
        input: dict[str, Any]
        outputs: dict[str, Any]
        change: str

    Evidence = Annotated[
        Union[RelatedEv, MutantEv, CounterexampleEv],
        Field(discriminator="kind"),
    ]

    class Explanation(BaseModel):
        text: str
        model: str
        prompt_hash: str

    class Finding(BaseModel):
        id: str
        patch: str
        check: CheckName | Literal["external"]
        severity: Severity
        file: str
        lines: Lines
        why: str
        source: Literal["mechanical", "llm", "external"] = "mechanical"
        tool: str | None = None
        rule_id: str | None = None
        snippet: str | None = None
        evidence: list[Evidence] = []
        explanation: Explanation | None = None

    class ScorePart(BaseModel):
        check: CheckName
        points: int
        count: int
        note: str | None = None

    class Score(BaseModel):
        total: int
        parts: list[ScorePart]

    class Report(BaseModel):
        schema_version: str = SCHEMA_VERSION
        tool_version: str
        command: Literal["compare", "check"]
        request: AnalysisRequest
        checks_run: list[CheckName]
        external_tools: list[str] = []
        refs: dict[str, str]
        scores: dict[str, Score]
        findings: list[Finding]
        hash: str = ""
        meta: dict[str, Any] = {}

    class VarianceReport(BaseModel):
        runs: int
        model: str
        verdicts: dict[str, int]
        our_hashes: list[str]


# ---------------------------------------------------------------------------
# 2. Typed backend error
# ---------------------------------------------------------------------------
try:  # pragma: no cover
    from greenline.models import GreenlineError  # type: ignore[import-not-found,attr-defined]
except ImportError:
    try:  # pragma: no cover
        from greenline.api import GreenlineError  # type: ignore[import-not-found,attr-defined]
    except ImportError:

        class GreenlineError(Exception):
            """Typed error raised by backend validation/execution."""

            def __init__(self, code: str, detail: dict[str, Any] | None = None) -> None:
                self.code = code
                self.detail = detail or {}
                super().__init__(f"{code}: {self.detail}")


# ---------------------------------------------------------------------------
# 3. Backend entry points (owned by Backend once greenline/api.py exists)
# ---------------------------------------------------------------------------
_MAX_SARIF_BYTES = 20 * 1024 * 1024
_SARIF_LEVEL_MAP: dict[str, Severity] = {
    "error": "high",
    "warning": "medium",
    "note": "low",
    "none": "low",
}


def _compute_report_hash(report: Report) -> str:
    """Compute canonical sha256 excluding non-deterministic/UI-only fields."""
    payload = report.model_dump(mode="json")
    payload.pop("hash", None)
    payload.pop("meta", None)
    req = payload.get("request", {})
    if isinstance(req, dict):
        req.pop("explain", None)
        req.pop("repo", None)
        req.pop("cache_dir", None)
    for finding in payload.get("findings", []):
        if isinstance(finding, dict):
            finding.pop("explanation", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _normalize_sarif_uri(uri: str) -> str | None:
    """Keep repo-relative paths and reject traversal outside the repo."""
    cleaned = uri.removeprefix("file://").lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None
    return cleaned


def _parse_sarif_files(paths: list[Path], patch_name: str) -> tuple[list[Finding], list[str], int]:
    """Lightweight pre-backend SARIF 2.1.0 importer for CLI testing."""
    findings: list[Finding] = []
    tools: list[str] = []
    skipped = 0

    for sarif_path in paths:
        if not sarif_path.exists() or sarif_path.stat().st_size > _MAX_SARIF_BYTES:
            skipped += 1
            continue
        try:
            raw = json.loads(sarif_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            skipped += 1
            continue
        runs = raw.get("runs")
        if not isinstance(runs, list):
            skipped += 1
            continue

        for run in runs:
            if not isinstance(run, dict):
                skipped += 1
                continue
            driver = (run.get("tool") or {}).get("driver") or {}
            tool_name = str(driver.get("name") or sarif_path.stem)
            if tool_name not in tools:
                tools.append(tool_name)
            for result in run.get("results") or []:
                if not isinstance(result, dict):
                    skipped += 1
                    continue
                locations = result.get("locations") or []
                if not locations:
                    skipped += 1
                    continue
                phys = (locations[0] or {}).get("physicalLocation") or {}
                uri = ((phys.get("artifactLocation") or {}).get("uri")) or ""
                rel_path = _normalize_sarif_uri(str(uri))
                if not rel_path:
                    skipped += 1
                    continue
                region = phys.get("region") or {}
                start_line = max(1, int(region.get("startLine") or 1))
                end_line = max(start_line, int(region.get("endLine") or start_line))
                rule_id = str(result.get("ruleId") or "external-rule")
                level = str(result.get("level") or "warning").lower()
                severity: Severity = _SARIF_LEVEL_MAP.get(level, "medium")
                msg_text = str(((result.get("message") or {}).get("text")) or rule_id)
                related: list[Evidence] = []
                for rel in result.get("relatedLocations") or []:
                    r_phys = (rel or {}).get("physicalLocation") or {}
                    r_uri = _normalize_sarif_uri(str(((r_phys.get("artifactLocation") or {}).get("uri")) or ""))
                    if r_uri:
                        r_reg = r_phys.get("region") or {}
                        r_start = max(1, int(r_reg.get("startLine") or 1))
                        r_end = max(r_start, int(r_reg.get("endLine") or r_start))
                        related.append(RelatedEv(file=r_uri, lines=(r_start, r_end)))
                fid_src = f"{tool_name}|{rule_id}|{rel_path}|{start_line}:{end_line}"
                fid = f"ext-{hashlib.sha256(fid_src.encode()).hexdigest()[:8]}"
                findings.append(
                    Finding(
                        id=fid,
                        patch=patch_name,
                        check="external",
                        severity=severity,
                        file=rel_path,
                        lines=(start_line, end_line),
                        why=msg_text,
                        source="external",
                        tool=tool_name,
                        rule_id=rule_id,
                        evidence=related,
                    )
                )
    return findings, tools, skipped


def _default_stub_findings(patch_b: str, has_compare: bool) -> list[Finding]:
    """Representative deterministic demo findings matching demo-repo/ story."""
    findings = [
        Finding(
            id="mut-a1b2c3d4",
            patch=patch_b,
            check="mutation",
            severity="high",
            file="dispatch/shipping.py",
            lines=(12, 12),
            why="Mutant survived: boundary > 100 changed to >= 100 and all tests stayed green",
            source="mechanical",
            snippet="if order.total > 100:\n    return 'free'",
            evidence=[
                MutantEv(
                    mutant_id="mut-a1b2c3d4",
                    diff="--- a/dispatch/shipping.py\n+++ b/dispatch/shipping.py\n@@ -12,1 +12,1 @@\n-    if order.total > 100:\n+    if order.total >= 100:",
                    status="survived",
                    operator="ROR >->=",
                    origin="rule",
                    tests=["tests/test_dispatch.py::test_free_delivery_large_order"],
                )
            ],
        ),
        Finding(
            id="sim-e5f60718",
            patch=patch_b,
            check="change_sim",
            severity="high",
            file="dispatch/shipping.py",
            lines=(12, 15),
            why="Changing threshold 100 -> 200 in shipping.py breaks agreement with pricing.py",
            source="mechanical",
            snippet="if order.total > 100:",
            evidence=[
                CounterexampleEv(
                    input={"total": 150, "urgent": False},
                    outputs={
                        "dispatch/shipping.py:select_tier": "standard",
                        "dispatch/pricing.py:delivery_fee": "free",
                    },
                    change="100 -> 200 in dispatch/shipping.py:12 only",
                )
            ],
        ),
        Finding(
            id="dup-90ab12cd",
            patch=patch_b,
            check="duplication",
            severity="high",
            file="dispatch/shipping.py",
            lines=(11, 16),
            why="Same rule in 3 places — change it in one place, forget it in two",
            source="mechanical",
            snippet="if order.total > 100:\n    return 0",
            evidence=[
                RelatedEv(
                    file="dispatch/pricing.py",
                    lines=(24, 29),
                    snippet="if cart.total > 100:\n    fee = 0",
                ),
                RelatedEv(
                    file="dispatch/invoice.py",
                    lines=(41, 46),
                    snippet="if invoice.total > 100:\n    shipping_cost = 0",
                ),
            ],
        ),
        Finding(
            id="sca-34ef56ab",
            patch=patch_b,
            check="scattering",
            severity="medium",
            file="dispatch/pricing.py",
            lines=(24, 24),
            why="Places to edit to change this rule = 3 (total > 100)",
            source="mechanical",
            snippet="if cart.total > 100:",
            evidence=[
                RelatedEv(file="dispatch/shipping.py", lines=(12, 12)),
                RelatedEv(file="dispatch/invoice.py", lines=(41, 41)),
            ],
        ),
        Finding(
            id="mut-llm77889",
            patch=patch_b,
            check="mutation",
            severity="medium",
            file="dispatch/pricing.py",
            lines=(26, 26),
            why="LLM-proposed boundary bug survived: urgent surcharge skipped at boundary",
            source="llm",
            snippet="if order.urgent and order.total <= 100:",
            evidence=[
                MutantEv(
                    mutant_id="mut-llm77889",
                    diff="--- a/dispatch/pricing.py\n+++ b/dispatch/pricing.py\n@@ -26,1 +26,1 @@\n-    if order.urgent and order.total <= 100:\n+    if order.urgent and order.total < 100:",
                    status="survived",
                    operator="llm:Compare",
                    origin="llm",
                    tests=["tests/test_dispatch.py::test_urgent_small_order"],
                )
            ],
        ),
        Finding(
            id="emp-11223344",
            patch=patch_b,
            check="empty_tests",
            severity="medium",
            file="tests/test_invoice.py",
            lines=(18, 22),
            why="Test calls summarize_invoice() with no assert statement",
            source="mechanical",
            snippet="def test_invoice_smoke():\n    summarize_invoice(sample_order)",
        ),
        Finding(
            id="cpx-55667788",
            patch=patch_b,
            check="crap",
            severity="medium",
            file="dispatch/invoice.py",
            lines=(38, 56),
            why="CRAP 44 (CC 6, coverage 22%) — complex and poorly covered",
            source="mechanical",
            snippet="def compute_invoice_shipping(invoice):",
        ),
        Finding(
            id="cov-99aabbcc",
            patch=patch_b,
            check="no_coverage",
            severity="low",
            file="dispatch/invoice.py",
            lines=(48, 53),
            why="6 changed lines are never executed by any test",
            source="mechanical",
            snippet="else:\n    return base_fee + surcharge",
        ),
    ]
    if has_compare:
        findings.append(
            Finding(
                id="cov-00112233",
                patch="A",
                check="no_coverage",
                severity="low",
                file="dispatch/rules.py",
                lines=(28, 29),
                why="2 changed lines are never executed by any test",
                source="mechanical",
            )
        )
    return findings


def _build_score_for_patch(
    patch_findings: list[Finding],
    checks_run: list[CheckName],
) -> Score:
    """Compute realistic deterministic stub score parts from selected checks."""
    weights: dict[CheckName, int] = {
        "mutation": 24,
        "duplication": 16,
        "scattering": 12,
        "change_sim": 20,
        "empty_tests": 5,
        "crap": 4,
        "no_coverage": 3,
    }
    parts: list[ScorePart] = []
    total = 0
    for chk in checks_run:
        matching = [f for f in patch_findings if f.check == chk]
        pts = min(30, len(matching) * weights[chk])
        note = None
        if chk == "mutation" and matching:
            note = f"{len(matching)} survived in stub run"
        parts.append(ScorePart(check=chk, points=pts, count=len(matching), note=note))
        total += pts
    return Score(total=min(100, total), parts=parts)


def _stub_analyze(
    request: AnalysisRequest,
    on_progress: Callable[[str, int, int], None] | None = None,
) -> Report:
    """Pre-backend stub for api.analyze honoring checks, explain, refs, and import_sarif."""
    if not request.repo.exists():
        raise GreenlineError("not_git", {"path": request.repo.name})

    checks_run: list[CheckName] = list(request.checks) if request.checks else list(ALL_CHECKS)
    has_compare = len(request.refs) >= 2
    command: Literal["compare", "check"] = "compare" if has_compare else "check"
    target_patch = "B" if has_compare else "head"

    stages = [("worktree", 2), ("checks", len(checks_run))]
    if any(c in checks_run for c in ("mutation", "crap", "no_coverage")):
        stages.insert(1, ("coverage", 2))
    if "mutation" in checks_run:
        stages.insert(-1, ("mutation", min(request.max_mutants, 5)))
    if request.explain:
        stages.append(("explain", 3))

    if on_progress is not None:
        for stage, total in stages:
            for idx in range(1, total + 1):
                on_progress(stage, idx, total)

    all_findings = [
        f for f in _default_stub_findings(target_patch, has_compare) if f.check in checks_run
    ]

    ext_findings, ext_tools, sarif_skipped = _parse_sarif_files(request.import_sarif, target_patch)
    all_findings.extend(ext_findings)

    if request.explain:
        explained: list[Finding] = []
        for f in all_findings:
            exp = Explanation(
                text=(
                    f"In {f.file}:{f.lines[0]}-{f.lines[1]}, {f.why}. "
                    "Centralize the rule or add a boundary assertion so future edits cannot drift."
                ),
                model="deepseek-v4.1-flash (stub)",
                prompt_hash=hashlib.sha256(f.id.encode()).hexdigest()[:12],
            )
            explained.append(f.model_copy(update={"explanation": exp}))
        all_findings = explained

    if has_compare:
        refs = {"base": request.base, "A": request.refs[0], "B": request.refs[1]}
        scores = {
            "A": _build_score_for_patch([f for f in all_findings if f.patch == "A"], checks_run),
            "B": _build_score_for_patch([f for f in all_findings if f.patch == "B"], checks_run),
        }
    else:
        ref = request.refs[0] if request.refs else "HEAD"
        refs = {"base": request.base, "head": ref}
        scores = {
            "head": _build_score_for_patch([f for f in all_findings if f.patch == "head"], checks_run)
        }

    report = Report(
        schema_version=SCHEMA_VERSION,
        tool_version="0.1.0",
        command=command,
        request=request.model_copy(update={"repo": Path(".")}),
        checks_run=checks_run,
        external_tools=ext_tools,
        refs=refs,
        scores=scores,
        findings=all_findings,
        meta={"stub": True, "seed": request.seed, "sarif_skipped": sarif_skipped},
    )
    report.hash = _compute_report_hash(report)
    return report


def _stub_llm_variance(request: AnalysisRequest, runs: int) -> VarianceReport:
    """Pre-backend stub for api.llm_variance."""
    if not request.repo.exists():
        raise GreenlineError("not_git", {"path": request.repo.name})
    approve = max(1, (runs * 6) // 10)
    reject = max(0, runs - approve)
    sample_hash = hashlib.sha256(f"variance|{request.seed}|{','.join(request.refs)}".encode()).hexdigest()[:16]
    return VarianceReport(
        runs=runs,
        model="deepseek-v4.1-flash (stub)",
        verdicts={"approve": approve, "reject": reject},
        our_hashes=[sample_hash, sample_hash, sample_hash],
    )


def _stub_bench(dataset_dir: Path, seed: int = 0) -> dict[str, Any]:
    """Pre-backend stub for api.bench."""
    if not dataset_dir.exists():
        raise GreenlineError("bad_path", {"path": str(dataset_dir)})
    return {
        "stub": True,
        "dataset": str(dataset_dir),
        "seed": seed,
        "variants": 0,
        "note": "Backend/AI-ML bench engine not yet connected; showing stub summary.",
    }


try:  # pragma: no cover - exercised once Backend lands api.py
    from greenline.api import analyze, bench, llm_variance  # type: ignore[import-not-found]

    USING_REAL_API = True
except ImportError:
    USING_REAL_API = False
    analyze = _stub_analyze
    llm_variance = _stub_llm_variance
    bench = _stub_bench
