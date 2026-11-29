"""The single entry point the frontend calls (AGENTS.md "one call in, full data out").

analyze() validates the request, snapshots whole projects (+ coverage only when a check needs it), runs ONLY the
requested checks, scores our own findings, merges imported SARIF (not scored), explains if asked, and
returns the complete, sorted, hashed Report. AI/ML pieces that don't exist yet fall back to stubs, and
`meta.stubbed` says which.
"""
import hashlib
import shutil
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Generator
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from threading import Event
from typing import Any

import typer

from greenline import git, runner
from greenline.context import add_context
from greenline.coverage_map import coverage_totals, measure
from greenline.detectors import get_detector, load_optional, stub
from greenline.errors import GreenlineError
from greenline.importers.sarif import import_sarif
from greenline.models import (
    ALL_CHECKS,
    AnalysisRequest,
    CheckName,
    Context,
    Explanation,
    Finding,
    MutantResult,
    MutantSpec,
    PatchCtx,
    Report,
    Score,
    VarianceReport,
)
from greenline.mutator import engine
from greenline.mutator.arid import is_test_file
from greenline.report import build_report, finding_id, placeholder_score
from greenline.snapshots import snapshot

__all__ = ["GreenlineError", "analyze", "bench", "build_context", "llm_variance"]

ProgressFn = Callable[[str, int, int], None]
MAX_MUTANTS_RANGE = (1, 1000)
COVERAGE_TIMEOUT_S = 600.0
_COVERAGE_CHECKS = {"mutation", "no_coverage", "crap"}


def _no_progress(stage: str, done: int, total: int) -> None:
    pass


@contextmanager
def _progress_scope(callback):
    """A UI may attach a threading.Event named cancel_event to its regular progress callback."""
    event = getattr(callback, "cancel_event", None)
    event = event if isinstance(event, Event) else None
    token = runner.analysis_cancel.set(event)

    def notify(stage, done, total):
        if event is not None and event.is_set():
            raise CancelledError
        if callback is not None:
            callback(stage, done, total)

    try:
        yield notify
    except CancelledError:
        raise GreenlineError("cancelled") from None
    finally:
        runner.analysis_cancel.reset(token)


def _stub_generate(ctx: Context, seed: int) -> list[MutantSpec]:
    return []


def _placeholder_score(findings: list[Finding], results: list[MutantResult],
                       checks: list[CheckName]) -> Score:
    return placeholder_score(findings, checks)


def _missing_explain(findings: list[Finding], ctx: Context, on_done=None, **_) -> list[Finding]:
    raise GreenlineError("explain_failed", {"reason": "explain is not available yet"})


# ---------- validation ----------
def _resolve_checks(request: AnalysisRequest) -> list[CheckName]:
    """Canonical order and no duplicates, so the same selection always hashes the same."""
    return [c for c in ALL_CHECKS if request.checks is None or c in request.checks]


def _validate(request: AnalysisRequest) -> Path:
    if len(request.refs) > 2:
        raise GreenlineError("bad_request", {"field": "refs", "count": len(request.refs)})
    lo, hi = MAX_MUTANTS_RANGE
    if request.max_mutants != 0 and not lo <= request.max_mutants <= hi:
        raise GreenlineError("bad_max_mutants", {"value": request.max_mutants})
    if not request.repo.is_dir():
        raise GreenlineError("not_git", {"repo": request.repo.name})
    return git.repo_root(request.repo)


def _project_dir(request: AnalysisRequest, root: Path) -> Path | None:
    """The repo-relative folder pytest runs from, or None for the repo root.

    A full path (as a shell's Tab completion or ~ produces) is accepted when it lies inside the repo
    and is turned into the repo-relative form; anything outside the repo is refused."""
    raw = request.project_dir
    if raw is not None and raw.expanduser().is_absolute():
        try:
            raw = raw.expanduser().resolve().relative_to(root.resolve())
        except ValueError:
            raise GreenlineError("bad_request", {"field": "project_dir", "value": raw.as_posix(),
                                                 "reason": "must be a folder inside the repo"}) from None
    if raw is None or raw.as_posix() in ("", "."):
        return None
    if raw.anchor or PureWindowsPath(raw.as_posix()).anchor or ".." in PureWindowsPath(raw.as_posix()).parts:
        raise GreenlineError("bad_request", {"field": "project_dir", "value": raw.as_posix(),
                                             "reason": "must be a folder inside the repo"})
    return Path(raw.as_posix().rstrip("/"))


def _cache_dir(request: AnalysisRequest, root: Path) -> Path:
    if request.cache_dir is not None:
        path = request.cache_dir.resolve()
    else:
        key = git.remote_url(root) or str(root)
        repo_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        path = Path(typer.get_app_dir("greenline")) / repo_id
    path = path.resolve()
    if path.is_relative_to(root.resolve()):  # the tool never writes into the analyzed repo
        raise GreenlineError("bad_request", {"field": "cache_dir", "reason": "inside the repo"})
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- full-project context ----------
@dataclass
class Side:
    patch: PatchCtx
    info: dict[str, Any]
    error: GreenlineError | None = None
    specs: list[MutantSpec] = field(default_factory=list)
    results: list[MutantResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _legacy_request(request: AnalysisRequest) -> bool:
    """Old frontends always sent an explicit ref, a nonempty base and a manual budget."""
    return bool(request.refs and request.max_mutants and request.base)


@contextmanager
def _prepare(request: AnalysisRequest, progress: ProgressFn):
    root = _validate(request)
    if request.base not in ("", "main"):
        raise GreenlineError("bad_request", {"field": "base", "value": request.base,
                             "reason": "Use check REF or compare A B; no separate base revision is needed"})
    checks = _resolve_checks(request)
    names = ["A", "B"] if len(request.refs) == 2 else ["head"]
    revisions = [git.resolve_revision(root, ref) for ref in request.refs] or [None]
    cache_dir = _cache_dir(request, root)
    project = _project_dir(request, root)
    sides: list[Side] = []
    warnings = []
    coverage = {}
    with ExitStack() as stack:
        for name, rev in zip(names, revisions, strict=True):
            requested = {"requested_ref": rev.requested if rev else None,
                         "effective_ref": rev.effective if rev else None}
            if rev and rev.available_steps is not None:
                if _legacy_request(request):  # this renderer cannot display a stored substitution warning
                    raise GreenlineError("bad_request", {"field": "ref", "value": rev.requested,
                        "reason": f"Only {rev.available_steps} first-parent steps are available locally. "
                                  f"Use {rev.effective} ({rev.sha[:7]})"})
                warnings.append({"code": "ref_depth_clamped", "patch": name, **requested,
                                 "available_first_parent_steps": rev.available_steps, "sha": rev.sha})
            if name == "B" and rev.sha == sides[0].patch.ref:
                first = sides[0]
                sides.append(Side(first.patch.model_copy(update={"name": name}),
                                  {**deepcopy(first.info), **requested, "reused_from": "A"}, first.error))
                coverage[name] = coverage["A"]
                continue
            suffix = f":{name}:{rev.sha}" if len(names) == 2 else ""
            progress("worktree" + suffix, 0, 1)
            snap = stack.enter_context(snapshot(root, rev.sha if rev else None, project))
            patch = PatchCtx(name=name, ref=snap.identity, worktree=snap.root, changed=snap.lines)
            progress("worktree" + suffix, 1, 1)
            scope = ("project_missing" if not snap.project_exists else
                     "ready" if snap.lines else "no_python_files")
            info = {**requested, "source": "revision" if rev else "working_tree", "scope": scope,
                    "python_files": len(snap.lines), "checks_run": [], "skipped_checks": {},
                    "tests": {"status": "not_requested", "collected": None, "executed": None},
                    "coverage": None, "mutation": None}
            side = Side(patch, info)
            sides.append(side)
            coverage[name] = {}
            if scope != "ready":
                info["skipped_checks"] = dict.fromkeys(checks, scope)
                if _COVERAGE_CHECKS.intersection(checks):
                    info["tests"]["status"] = "not_run"
                side.error = GreenlineError("bad_request", {"field": "project_dir", "value": str(project or "."),
                                            "reason": "No such project folder" if not snap.project_exists else "No Python files found"})
            elif _COVERAGE_CHECKS.intersection(checks):
                progress("coverage" + suffix, 0, 1)
                # The suite may write to its cwd. Detectors and mutants must see the pristine snapshot.
                with tempfile.TemporaryDirectory(prefix="greenline-baseline-") as tmp:
                    copy = Path(tmp) / "code"
                    shutil.copytree(snap.root, copy)
                    run = measure(copy, sorted(snap.lines), COVERAGE_TIMEOUT_S, name, project,
                                  on_tests=lambda done, total, stage="coverage" + suffix: progress(stage, done, total))
                info["tests"] = run.tests
                if run.tests["status"] == "passed" and not run.error:
                    coverage[name] = run.lines
                    info["coverage"] = coverage_totals(snap.root, snap.lines, run.lines)
                else:
                    reason = run.tests["status"] if run.tests["status"] != "passed" else "no_coverage_data"
                    info["skipped_checks"] = {c: reason for c in checks if c in _COVERAGE_CHECKS}
                    side.error = run.error or GreenlineError("tests_fail_on_base", {"patch": name,
                                      "reason": "No tests collected" if reason == "no_tests_collected" else "No tests executed"})
                ran = run.tests.get("collected") or 1  # end on "N/N tests", not "1/1"
                progress("coverage" + suffix, ran, ran)
        ctx = Context(repo_root=root, base_ref=sides[0].patch.ref, patches=[s.patch for s in sides],
                      coverage=coverage, checks=checks, seed=request.seed,
                      mutation_generator=request.mutation_generator,
                      cache_dir=cache_dir, project_dir=project)
        yield ctx, sides, warnings


@contextmanager
def build_context(request: AnalysisRequest, on_progress: ProgressFn | None = None) -> Generator[Context]:
    """Strict helper for consumers that need complete snapshots and coverage rather than a report."""
    with _prepare(request, on_progress or _no_progress) as (ctx, sides, _):
        for side in sides:
            if side.error:
                raise side.error
        yield ctx


def _echo(request: AnalysisRequest, project_dir: Path | None) -> AnalysisRequest:
    """The request as asked, minus absolute paths (they would leak home dirs into shared reports).
    The project folder is stored in its repo-relative form however it was typed, so the report and
    its hash are the same for `fastapi_app`, `./fastapi_app/` and a full path to it."""
    return request.model_copy(update={
        "repo": Path("."), "cache_dir": None, "project_dir": project_dir,
        "import_sarif": [Path(p.name) for p in request.import_sarif]})


# ---------- checks ----------
def _side_progress(progress, ctx, patch):
    if len(ctx.patches) == 1:
        return progress
    return lambda stage, done, total: progress(f"{stage}:{patch.name}:{patch.ref}", done, total)


def _mutation_budget(ctx, sides, request, meta, progress):
    if "mutation" not in ctx.checks:
        return
    generate = load_optional("greenline.mutator.operators", "generate", _stub_generate)
    llm_targets = {}
    for side in sides:
        info, patch = side.info, side.patch
        if "mutation" in info["skipped_checks"] or "reused_from" in info:
            continue
        if generate is _stub_generate and request.mutation_generator == "rule":
            info["skipped_checks"]["mutation"] = "unavailable"
            meta["stubbed"].append("mutation")
            continue
        cov = ctx.coverage[patch.name]
        covered = {f: sorted(lines) for f, lines in cov.items() if f in patch.changed and not is_test_file(f)}
        selected = ctx.model_copy(update={"patches": [patch.model_copy(update={"changed": covered})]})
        cb = _side_progress(progress, ctx, patch)
        cb("candidates", 0, 1)
        if request.mutation_generator == "llm":
            from greenline.llm.mutants import targets
            eligible = targets(selected)
            llm_targets[patch.name] = (selected, eligible)
            tests = {t for target in eligible for t in cov[target.file][target.span.line]}
        else:
            side.specs = [s for s in generate(selected, ctx.seed) if s.patch == patch.name and
                          s.file in covered and cov[s.file].get(s.line)]
            tests = {t for s in side.specs for t in cov[s.file][s.line]}
        info["mutation"] = {"eligible_candidates": len(side.specs), "covering_tests": len(tests),
                            "mode": "manual" if request.max_mutants else "auto",
                            "generator": request.mutation_generator}
        cb("candidates", 1, 1)
    largest = max((s.info["mutation"]["covering_tests"] for s in sides if s.info["mutation"]), default=0)
    budget = request.max_mutants or engine.auto_budget(largest)
    generated = executed = 0
    capped = False
    selected_sides = []
    for side in sides:
        stats, patch = side.info["mutation"], side.patch
        if stats is None:
            continue
        stats["budget"] = budget
        cb = _side_progress(progress, ctx, patch)
        if request.mutation_generator == "llm":
            from greenline.llm.mutants import generate as propose
            selected, eligible = llm_targets[patch.name]
            if budget and eligible:
                side.specs, details = propose(selected, ctx.seed, budget, cb, eligible=eligible)
                stats.update(details)
            stats["eligible_candidates"] = len(side.specs)
        specs = engine.select(side.specs, budget, ctx.seed, patch.worktree)
        generated += len(side.specs)
        capped |= len(specs) < len(side.specs)
        cb("mutation_budget", len(specs), budget)
        selected_sides.append(specs)
    # Interleave A/B before one engine call: one configured limit for the entire comparison.
    from itertools import zip_longest
    jobs = [spec for pair in zip_longest(*selected_sides) for spec in pair if spec is not None]
    results = engine.execute(jobs, ctx, progress) if jobs else []
    for side in sides:
        stats = side.info["mutation"]
        if stats is None or "reused_from" in side.info:
            continue
        side.results = [r for r in results if r.spec.patch == side.patch.name]
        executed += len(side.results)
        counts = Counter(r.status for r in side.results)
        stats.update(executed=len(side.results), small_sample=counts["survived"] + counts["killed"] < 3,
                     **{k: counts[k] for k in ("killed", "survived", "timeout", "error")})
        stats["outcomes"] = [{**r.spec.model_dump(exclude={"patch"}), "status": r.status, "tests": r.tests}
                             for r in side.results]
        if not side.results:
            side.info["skipped_checks"]["mutation"] = "no_covered_candidates"
        else:
            side.info["checks_run"].append("mutation")
    meta["mutants"] = {"generated": generated, "run_limit": budget, "capped": capped, "executed": executed}


def _checks(ctx, sides, progress, meta):
    for side in sides:
        patch = side.patch
        if "reused_from" in side.info:
            original = sides[0]
            for field in ("mutation", "checks_run", "skipped_checks"):
                side.info[field] = deepcopy(original.info[field])
            # The mutation evidence refers to the same physical experiment. Findings are per side.
            side.results = [r.model_copy(update={"spec": r.spec.model_copy(update={"patch": patch.name})})
                            for r in original.results]
            side.findings = [f.model_copy(update={"patch": patch.name, "id": finding_id(
                f.check, patch.name, f.file, f.lines, f.snippet)}) for f in original.findings if f.check != "mutation"]
        else:
            one = ctx.model_copy(update={"patches": [patch]})
            cb = _side_progress(progress, ctx, patch)
            checks = [c for c in ctx.checks if c != "mutation" and c not in side.info["skipped_checks"]]
            for i, check in enumerate(checks):
                cb("checks", i, len(checks))
                detect = get_detector(check)
                if detect is stub:
                    side.info["skipped_checks"][check] = "unavailable"
                    meta["stubbed"].append(check)
                else:
                    side.findings.extend(detect(one))
                    side.info["checks_run"].append(check)
                cb("checks", i + 1, len(checks))
        side.findings.extend(engine.results_to_findings(side.results, ctx))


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


def _explain(findings: list[Finding], ctx: Context, progress: ProgressFn, order: list[str] | None = None,
             on_each=None, first=None) -> list[Finding]:
    """`order`: finding ids in display order, so the top of the list is explained first."""
    explain = load_optional("greenline.llm.explain", "explain_findings", _missing_explain)
    rank = {fid: i for i, fid in enumerate(order or [])}
    picks = sorted(range(len(findings)), key=lambda i: rank.get(findings[i].id, len(rank)))
    progress("explain", 0, len(findings))
    answers = explain([findings[i] for i in picks], ctx, on_done=lambda done, total: progress("explain", done, total),
                      on_each=on_each, first=first)
    explained: list[Finding | None] = [None] * len(findings)
    for i, finding in zip(picks, answers):
        explained[i] = finding
    if len(answers) != len(findings) or any(f is None or f.explanation is None for f in explained):
        raise GreenlineError("explain_failed", {"reason": "some findings have no explanation"})
    strip = [f.model_copy(update={"explanation": None}) for f in explained]
    if strip != [f.model_copy(update={"explanation": None}) for f in findings]:
        raise GreenlineError("explain_failed", {"reason": "explain changed a finding"})  # AI is advice
    return explained


# ---------- entry points ----------
def analyze(request: AnalysisRequest, on_progress: ProgressFn | None = None, *,
            on_report: Callable[[Report], None] | None = None,
            on_explained: Callable[[str, Explanation], None] | None = None,
            explain_first: Callable[[], list[str]] | None = None) -> Report:
    """Analyze one working directory/commit or two complete commits. No Git merge base is required.

    For a viewer that shows results before the AI explanations (only used with request.explain):
    `on_report` gets the finished report without explanations as soon as the analysis is done;
    `on_explained(finding_id, explanation)` is called as each explanation arrives; `explain_first()`
    returns finding ids to explain next (e.g. the one the user opened). The returned report is the
    same as without these hooks: explanations never change findings, scores or the hash."""
    start = time.monotonic()
    meta: dict[str, Any] = {"stubbed": []}
    with _progress_scope(on_progress) as progress, _prepare(request, progress) as (ctx, sides, warnings):
        # Older frontends don't know how to display or gate a partial report. During the v2 rollout,
        # fail closed for that original request shape; the new CLI sends base='' (no diff base).
        legacy = _legacy_request(request)
        if legacy:
            for side in sides:
                if side.error:
                    raise side.error
        meta["duration_s"] = {"setup": round(time.monotonic() - start, 2)}
        _mutation_budget(ctx, sides, request, meta, progress)
        _checks(ctx, sides, progress, meta)
        for side in sides:
            side.findings = add_context(side.findings, ctx)
        scores = {}
        for side in sides:
            info = side.info
            stats = info["mutation"] or {}
            info["complete"] = bool(ctx.checks and not info["skipped_checks"] and
                                    not (stats.get("timeout") or stats.get("error")))
            if legacy and (info["skipped_checks"].get("mutation") == "no_covered_candidates"
                           or stats.get("timeout") or stats.get("error")):
                raise GreenlineError("bad_request", {"field": "mutation", "value": side.patch.name,
                    "reason": "No covered mutation candidates" if not stats.get("executed") else
                              "Some mutation results are unavailable (timeout or execution error)"})
            if info["checks_run"] or not ctx.checks:
                one = ctx.model_copy(update={"patches": [side.patch], "checks": info["checks_run"]})
                scores.update(_scores(one, side.findings, side.results, meta))
            elif meta["stubbed"] and load_optional("greenline.scoring", "score", None) is None:
                meta["score"] = "placeholder"
        meta["stubbed"] = sorted(set(meta["stubbed"]))
        meta["analysis"] = {"complete": all(s.info["complete"] for s in sides), "warnings": warnings,
                            "patches": {s.patch.name: s.info for s in sides},
                            "same_revision": len(sides) == 2 and sides[0].patch.ref == sides[1].patch.ref}
        external, tools, counters = import_sarif(request.import_sarif, ctx) if request.import_sarif else ([], [], {})
        if counters:
            meta["sarif"] = counters
        external = add_context(external, ctx)
        findings = [f for side in sides for f in side.findings] + external
        refs = {"base": ctx.base_ref, **{p.name: p.ref for p in ctx.patches}}
        ran = [c for c in ctx.checks if any(c in s.info["checks_run"] for s in sides)]

        def report(found: list[Finding]) -> Report:
            meta["duration_s"]["total"] = round(time.monotonic() - start, 2)
            return build_report(ctx.model_copy(update={"checks": ran}), found,
                                "check" if len(ctx.patches) == 1 else "compare",
                                request=_echo(request, ctx.project_dir), refs=refs, scores=scores,
                                external_tools=tools, meta=deepcopy(meta))
        if request.explain and findings:
            order, twin = None, {}
            if on_report is not None:
                preview = report(findings)
                order = [f.id for f in preview.findings]
                on_report(preview)
            if meta["analysis"]["same_revision"]:
                first, second = sides
                twin = {a.id: b.id for a, b in zip(first.findings, second.findings, strict=True)}
            back = {b: a for a, b in twin.items()}  # B's findings reuse A's explanations

            def on_each(finding_id: str, explanation: Explanation) -> None:
                if on_explained is not None:
                    for fid in (finding_id, twin.get(finding_id)):
                        if fid is not None:
                            on_explained(fid, explanation)
            wanted = (lambda: [back.get(i, i) for i in explain_first()]) if explain_first else None
            if meta["analysis"]["same_revision"]:
                explained = _explain(first.findings + external, ctx, progress, order, on_each, wanted)
                n = len(first.findings)
                reused = [b.model_copy(update={"explanation": a.explanation})
                          for a, b in zip(explained[:n], second.findings, strict=True)]
                findings = explained[:n] + reused + explained[n:]
            else:
                findings = _explain(findings, ctx, progress, order, on_each, wanted)
        return report(findings)


def llm_variance(request: AnalysisRequest, runs: int) -> VarianceReport:
    real = load_optional("greenline.llm.variance", "llm_variance", None)
    if real is not None:
        if len(request.refs) != 1:
            raise GreenlineError("bad_request", {"field": "refs", "reason": "llm-variance needs one revision"})
        # The variance prompt still reviews an actual diff. Replays measure the whole selected ref.
        replay = request.model_copy(update={"base": "", "explain": False})
        with build_context(replay.model_copy(update={"checks": []})) as ctx:
            base = git.resolve_ref(ctx.repo_root, request.base)
            diff = git._git(ctx.repo_root, "diff", "--no-ext-diff", "--no-textconv",
                            f"{base}...{ctx.patches[0].ref}").stdout
            return real(ctx, runs, diff=diff, report_hash=lambda: analyze(replay).hash)
    hashes = [analyze(request).hash for _ in range(runs)]  # shortcut: no LLM verdicts until AI/ML lands
    return VarianceReport(runs=runs, model="none (AI/ML variance not available yet)", verdicts={},
                          our_hashes=hashes)


def bench(dataset_dir: Path, seed: int = 0) -> Any:
    # shortcut: stub until AI/ML bench/ exists
    return {}
