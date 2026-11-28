"""The single entry point the frontend calls (AGENTS.md "one call in, full data out").

analyze() validates the request, builds worktrees (+ coverage only when a check needs it), runs ONLY the
requested checks, scores our own findings, merges imported SARIF (not scored), explains if asked, and
returns the complete, sorted, hashed Report. AI/ML pieces that don't exist yet fall back to stubs, and
`meta.stubbed` says which.
"""
import hashlib
import os
import time
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath
from typing import Any

import typer

from greenline import git
from greenline.context import add_context
from greenline.coverage_map import build_coverage_map
from greenline.detectors import get_detector, load_optional, stub
from greenline.errors import GreenlineError
from greenline.importers.sarif import import_sarif
from greenline.models import (
    ALL_CHECKS,
    AnalysisRequest,
    CheckName,
    Context,
    Finding,
    MutantResult,
    MutantSpec,
    PatchCtx,
    Report,
    Score,
    VarianceReport,
)
from greenline.mutator import engine
from greenline.report import build_report, placeholder_score

__all__ = ["GreenlineError", "analyze", "bench", "build_context", "llm_variance"]

ProgressFn = Callable[[str, int, int], None]
MAX_MUTANTS_RANGE = (1, 1000)
COVERAGE_TIMEOUT_S = 600.0
_COVERAGE_CHECKS = {"mutation", "no_coverage", "crap"}


def _no_progress(stage: str, done: int, total: int) -> None:
    pass


def _stub_generate(ctx: Context, seed: int) -> list[MutantSpec]:
    return []


def _placeholder_score(findings: list[Finding], results: list[MutantResult],
                       checks: list[CheckName]) -> Score:
    return placeholder_score(findings, checks)


def _missing_explain(findings: list[Finding], ctx: Context) -> list[Finding]:
    raise GreenlineError("explain_failed", {"reason": "explain is not available yet"})


# ---------- validation ----------
def _resolve_checks(request: AnalysisRequest) -> list[CheckName]:
    """Canonical order and no duplicates, so the same selection always hashes the same."""
    return [c for c in ALL_CHECKS if request.checks is None or c in request.checks]


def _validate(request: AnalysisRequest) -> Path:
    if len(request.refs) not in (1, 2):
        raise GreenlineError("bad_request", {"field": "refs", "count": len(request.refs)})
    lo, hi = MAX_MUTANTS_RANGE
    if not lo <= request.max_mutants <= hi:
        raise GreenlineError("bad_max_mutants", {"value": request.max_mutants})
    if not request.repo.is_dir():
        raise GreenlineError("not_git", {"repo": request.repo.name})
    return git.repo_root(request.repo)


def _project_dir(request: AnalysisRequest) -> Path | None:
    """The repo-relative folder pytest runs from, or None for the repo root."""
    raw = request.project_dir
    if raw is None or raw.as_posix() in ("", "."):
        return None
    if raw.is_absolute() or ".." in raw.parts:
        raise GreenlineError("bad_request", {"field": "project_dir", "value": raw.as_posix(),
                                             "reason": "must be a folder inside the repo"})
    return Path(raw.as_posix().rstrip("/"))


def _in_project(changed: dict[str, list[int]], project: Path | None) -> dict[str, list[int]]:
    if project is None:
        return changed
    return {f: lines for f, lines in changed.items() if PurePosixPath(f).is_relative_to(project.as_posix())}


def _cache_dir(request: AnalysisRequest, root: Path) -> Path:
    if request.cache_dir is not None:
        path = request.cache_dir.resolve()
    else:
        key = git.remote_url(root) or str(root)
        repo_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        path = Path(typer.get_app_dir("greenline")) / repo_id
    if path.is_relative_to(root.resolve()):  # the tool never writes into the analyzed repo
        raise GreenlineError("bad_request", {"field": "cache_dir", "reason": "inside the repo"})
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- context ----------
@contextmanager
def build_context(request: AnalysisRequest,
                  on_progress: ProgressFn | None = None) -> Generator[Context]:
    """Worktrees for every patch (removed on exit, also on Ctrl+C) + coverage if a check needs it."""
    progress = on_progress or _no_progress
    root = _validate(request)
    checks = _resolve_checks(request)
    base_sha = git.resolve_ref(root, request.base)
    names = ["head"] if len(request.refs) == 1 else ["A", "B"]
    shas = [git.resolve_ref(root, ref) for ref in request.refs]
    cache_dir = _cache_dir(request, root)
    project = _project_dir(request)
    with ExitStack() as stack:
        patches = []
        for i, (name, sha) in enumerate(zip(names, shas, strict=True), start=1):
            wt = stack.enter_context(git.worktree(root, sha))
            if project is not None and not (wt / project).is_dir():
                raise GreenlineError("bad_request", {"field": "project_dir", "value": project.as_posix(),
                                                     "reason": f"no such folder in ref {request.refs[i - 1]}"})
            changed = _in_project(git.changed_lines(root, base_sha, sha), project)
            patches.append(PatchCtx(name=name, ref=sha, worktree=wt, changed=changed))
            progress("worktree", i, len(names))
        coverage: dict[str, dict[str, dict[int, list[str]]]] = {p.name: {} for p in patches}
        if _COVERAGE_CHECKS & set(checks):
            for i, p in enumerate(patches, start=1):
                # Announce the stage before the (often long) test run, so the progress timer runs.
                progress("coverage", i - 1, len(patches))
                if p.changed:
                    coverage[p.name] = build_coverage_map(p.worktree, sorted(p.changed),
                                                          COVERAGE_TIMEOUT_S, label=p.name,
                                                          project_dir=project)
                progress("coverage", i, len(patches))
        yield Context(repo_root=root, base_ref=base_sha, patches=patches, coverage=coverage,
                      checks=checks, seed=request.seed, offline=request.offline,
                      cache_dir=cache_dir, project_dir=project)


def _echo(request: AnalysisRequest) -> AnalysisRequest:
    """The request as asked, minus absolute paths (they would leak home dirs into shared reports)."""
    return request.model_copy(update={
        "repo": Path("."), "cache_dir": None,
        "import_sarif": [Path(p.name) for p in request.import_sarif]})


# ---------- checks ----------
def _run_mutation(ctx: Context, request: AnalysisRequest, progress: ProgressFn,
                  meta: dict[str, Any]) -> tuple[list[Finding], list[MutantResult]]:
    generate = load_optional("greenline.mutator.operators", "generate", _stub_generate)
    if generate is _stub_generate:
        meta["stubbed"].append("mutation")
    specs = sorted(generate(ctx, request.seed), key=lambda s: s.id)
    capped = specs[:request.max_mutants]
    meta["mutants"] = {"generated": len(specs), "run_limit": request.max_mutants,
                       "capped": len(specs) > len(capped)}
    results = engine.execute(capped, ctx, progress)
    meta["mutants"]["executed"] = len(results)
    return engine.results_to_findings(results, ctx), results


def _run_detectors(ctx: Context, progress: ProgressFn, meta: dict[str, Any]) -> list[Finding]:
    checks = [c for c in ctx.checks if c != "mutation"]
    findings: list[Finding] = []
    for i, check in enumerate(checks, start=1):
        progress("checks", i - 1, len(checks))  # announced first, so a slow check never looks frozen
        detect = get_detector(check)
        if detect is stub:
            meta["stubbed"].append(check)
        findings.extend(detect(ctx))
        progress("checks", i, len(checks))
    return findings


def _scores(ctx: Context, findings: list[Finding], results: list[MutantResult],
            meta: dict[str, Any]) -> dict[str, Score]:
    real = load_optional("greenline.scoring", "score", None)
    if real is None:
        meta["score"] = "placeholder"
    out = {}
    for p in ctx.patches:
        own = [f for f in findings if f.patch == p.name]
        mine = [r for r in results if r.spec.patch == p.name]
        out[p.name] = real(own, mine, checks_run=ctx.checks) if real else _placeholder_score(own, mine, ctx.checks)
    return out


def _explain(findings: list[Finding], ctx: Context, progress: ProgressFn) -> list[Finding]:
    explain = load_optional("greenline.llm.explain", "explain_findings", _missing_explain)
    # One finding at a time, so the progress moves after every AI answer instead of jumping from
    # 0 to done at the end. Each finding gets its own AI call either way, so the result is the same.
    progress("explain", 0, len(findings))
    explained: list[Finding] = []
    for done, finding in enumerate(findings, start=1):
        explained.extend(explain([finding], ctx))
        progress("explain", done, len(findings))
    if len(explained) != len(findings) or any(f.explanation is None for f in explained):
        raise GreenlineError("explain_failed", {"reason": "some findings have no explanation"})
    strip = [f.model_copy(update={"explanation": None}) for f in explained]
    if strip != [f.model_copy(update={"explanation": None}) for f in findings]:
        raise GreenlineError("explain_failed", {"reason": "explain changed a finding"})  # AI is advice
    return explained


# ---------- entry points ----------
def analyze(request: AnalysisRequest, on_progress: ProgressFn | None = None) -> Report:
    """Returns the complete Report. Raises GreenlineError on bad input or a failed stage."""
    progress = on_progress or _no_progress
    start = time.monotonic()
    meta: dict[str, Any] = {"stubbed": []}
    with build_context(request, progress) as ctx:
        meta["duration_s"] = {"setup": round(time.monotonic() - start, 2)}
        own: list[Finding] = []
        results: list[MutantResult] = []
        if not any(p.changed for p in ctx.patches):
            meta["note"] = "no .py changes between base and the requested refs"
        else:
            if "mutation" in ctx.checks:
                own, results = _run_mutation(ctx, request, progress, meta)
            own += _run_detectors(ctx, progress, meta)
        scores = _scores(ctx, own, results, meta)  # imported findings are never scored
        external, tools, counters = import_sarif(request.import_sarif, ctx)
        if counters:
            meta["sarif"] = counters
        findings = add_context(own + external, ctx)  # the code around each finding, for display
        if request.explain and findings:
            findings = _explain(findings, ctx, progress)
        refs = {"base": ctx.base_ref, **{p.name: p.ref for p in ctx.patches}}
        meta["duration_s"]["total"] = round(time.monotonic() - start, 2)
        return build_report(ctx, findings, "check" if len(ctx.patches) == 1 else "compare",
                            request=_echo(request), refs=refs, scores=scores,
                            external_tools=tools, meta=meta)


def llm_variance(request: AnalysisRequest, runs: int) -> VarianceReport:
    real = load_optional("greenline.llm.variance", "llm_variance", None)
    if real is not None:
        with build_context(request) as ctx:
            diff = git._git(ctx.repo_root, "diff", "--no-ext-diff", "--no-textconv",
                            f"{ctx.base_ref}...{ctx.patches[0].ref}").stdout
            replay = request.model_copy(update={"explain": False})
            return real(ctx, runs, diff=diff, report_hash=lambda: analyze(replay).hash)
    hashes = [analyze(request).hash for _ in range(runs)]  # shortcut: no LLM verdicts until AI/ML lands
    return VarianceReport(runs=runs, model="none (AI/ML variance not available yet)", verdicts={},
                          our_hashes=hashes)


def bench(dataset_dir: Path, seed: int = 0) -> Any:
    # shortcut: stub until AI/ML bench/ exists
    return {}
