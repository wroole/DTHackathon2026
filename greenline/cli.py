"""greenline CLI built with Typer.

Builds AnalysisRequest, invokes api.analyze/llm_variance/bench exactly once,
and delegates all output to greenline.render.
"""

from __future__ import annotations

import json
import sys
import traceback
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Optional

import typer
from pydantic import ValidationError
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table
from rich.text import Text

from greenline import messages
from greenline.api import GreenlineError, analyze
from greenline.api import bench as api_bench
from greenline.api import llm_variance as api_llm_variance
from greenline.models import (
    ALL_CHECKS,
    AnalysisRequest,
    CheckName,
    Report,
    Severity,
    VarianceReport,
)
from greenline.render import (
    RenderOptions,
    apply_filters,
    render_interactive,
    render_md,
    render_text,
    to_sarif,
)
from greenline.render.filters import VALID_EVIDENCE_KINDS
from greenline.render.style import make_console

app = typer.Typer(
    name="greenline",
    help=messages.APP_HELP,
    no_args_is_help=True,
    add_completion=False,
)

_VALID_FORMATS = frozenset({"text", "json", "md", "sarif"})
_VALID_SEVERITIES = frozenset({"low", "medium", "high"})


def _fail(code: str, detail: dict[str, Any] | None = None, *, no_color: bool = False) -> typer.Exit:
    err_console = make_console(no_color=no_color, file=sys.stderr)
    err_console.print(Text(f"Error: {messages.format_error(code, detail)}", style="bold red"))
    for line in messages.format_error_details(code, detail):  # test output: plain Text, never markup
        err_console.print(Text(line), soft_wrap=True)
    return typer.Exit(code=2)


def _parse_checks(raw: str | None, *, code_on_error: str = "unknown_check", no_color: bool = False) -> list[CheckName] | None:
    if raw is None or not raw.strip():
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    valid = set(ALL_CHECKS)
    for item in items:
        if item not in valid:
            raise _CliValidationError(code_on_error, {"value": item})
    return items  # type: ignore[return-value]


def _parse_only(raw: str | None) -> list[str] | None:
    if raw is None or not raw.strip():
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    for item in items:
        if item not in VALID_EVIDENCE_KINDS:
            raise _CliValidationError("invalid_only", {"value": item})
    return items


def _parse_severity(raw: str | None) -> Severity | None:
    if raw is None or not raw.strip():
        return None
    val = raw.strip().lower()
    if val not in _VALID_SEVERITIES:
        raise _CliValidationError("invalid_severity", {"value": raw})
    return val  # type: ignore[return-value]


def _validate_sarif_paths(paths: list[Path]) -> list[Path]:
    for p in paths:
        if not p.exists() or not p.is_file():
            raise _CliValidationError("sarif_not_found", {"value": str(p)})
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise _CliValidationError("invalid_sarif", {"value": str(p)}) from exc
        if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
            raise _CliValidationError("invalid_sarif", {"value": str(p)})
    return paths


class _CliValidationError(Exception):
    def __init__(self, code: str, detail: dict[str, Any] | None = None) -> None:
        self.code = code
        self.detail = detail or {}
        super().__init__(code)


def _build_render_options(
    *,
    quiet: bool,
    verbose: bool,
    only: str | None,
    show_checks: str | None,
    severity: str | None,
    file_glob: str | None,
    top: int | None,
    finding: str | None,
    no_color: bool,
) -> RenderOptions:
    mode = "quiet" if quiet else ("verbose" if verbose else "normal")
    parsed_only = _parse_only(only)
    parsed_show_checks = _parse_checks(show_checks)
    parsed_sev = _parse_severity(severity)
    return RenderOptions(
        mode=mode,
        only=parsed_only,
        show_checks=[str(c) for c in parsed_show_checks] if parsed_show_checks else None,
        min_severity=parsed_sev,
        file_glob=file_glob,
        top=top,
        finding_id=finding,
        no_color=no_color,
    )


def _compute_exit_code(report: Report, fail_above: int | None) -> int:
    if fail_above is None:
        return 0
    if any(score.total > fail_above for score in report.scores.values()):
        return 1
    return 0


def _emit_report(
    report: Report,
    *,
    fmt: str,
    interactive: bool,
    opts: RenderOptions,
    fail_above: int | None,
) -> int:
    console = make_console(no_color=opts.no_color)

    if fmt == "json":
        filtered = apply_filters(report, opts)
        sys.stdout.write(filtered.model_dump_json(indent=2) + "\n")
    elif fmt == "md":
        sys.stdout.write(render_md(report, opts) + "\n")
    elif fmt == "sarif":
        filtered = apply_filters(report, opts)
        sys.stdout.write(json.dumps(to_sarif(filtered), indent=2) + "\n")
    elif interactive:
        render_interactive(report, console, opts, fail_above=fail_above)
    else:
        render_text(report, console, opts, fail_above=fail_above)

    return _compute_exit_code(report, fail_above)


def _run_with_progress(
    request: AnalysisRequest,
    *,
    show_progress: bool,
    no_color: bool,
) -> Report:
    """Invoke api.analyze with a Rich progress callback when interactive on a TTY."""
    if not show_progress:
        return analyze(request, on_progress=None)

    console = make_console(no_color=no_color, file=sys.stderr)
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    )
    tasks: dict[str, TaskID] = {}

    def on_progress(stage: str, done: int, total: int) -> None:
        label = messages.STAGE_LABELS.get(stage, stage.title())
        safe_total = max(1, total)
        if stage not in tasks:
            tasks[stage] = progress.add_task(label, total=safe_total)
        progress.update(tasks[stage], completed=min(done, safe_total), total=safe_total)

    with progress if console.is_terminal else nullcontext():
        return analyze(request, on_progress=on_progress if console.is_terminal else None)


def _execute_analysis(
    *,
    repo: Path,
    base: str,
    refs: list[str],
    checks: str | None,
    explain: bool,
    seed: int,
    max_mutants: int,
    offline: bool,
    cache_dir: Path | None,
    import_sarif: list[Path] | None,
    fmt: str,
    interactive: bool,
    quiet: bool,
    verbose: bool,
    only: str | None,
    show_checks: str | None,
    severity: str | None,
    file_glob: str | None,
    top: int | None,
    finding: str | None,
    fail_above: int | None,
    no_color: bool,
    debug: bool,
) -> None:
    try:
        fmt_clean = fmt.strip().lower()
        if fmt_clean not in _VALID_FORMATS:
            raise _CliValidationError("invalid_format", {"value": fmt})
        if fail_above is not None and not (0 <= fail_above <= 100):
            raise _CliValidationError("bad_fail_above")
        if not (1 <= max_mutants <= 1000):
            raise _CliValidationError("bad_max_mutants")

        parsed_checks = _parse_checks(checks)
        sarif_list = _validate_sarif_paths(list(import_sarif or []))
        opts = _build_render_options(
            quiet=quiet,
            verbose=verbose,
            only=only,
            show_checks=show_checks,
            severity=severity,
            file_glob=file_glob,
            top=top,
            finding=finding,
            no_color=no_color,
        )

        request = AnalysisRequest(
            repo=repo,
            base=base,
            refs=refs,
            checks=parsed_checks,
            explain=explain,
            seed=seed,
            max_mutants=max_mutants,
            offline=offline,
            cache_dir=cache_dir,
            import_sarif=sarif_list,
        )

        console = make_console(no_color=no_color)
        show_progress = fmt_clean == "text" and not quiet and console.is_terminal
        report = _run_with_progress(request, show_progress=show_progress, no_color=no_color)
        exit_code = _emit_report(
            report,
            fmt=fmt_clean,
            interactive=interactive,
            opts=opts,
            fail_above=fail_above,
        )
        raise typer.Exit(code=exit_code)

    except typer.Exit:
        raise
    except _CliValidationError as exc:
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc
    except GreenlineError as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc
    except Exception as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail("unexpected", {"detail": type(exc).__name__}, no_color=no_color) from exc


@app.command(help=messages.CMD_CHECK_HELP)
def check(
    ref: str = typer.Argument("HEAD", help="Git ref or branch to check."),
    repo: Path = typer.Option(Path("."), "--repo", help=messages.HELP_REPO),
    base: str = typer.Option("main", "--base", help=messages.HELP_BASE),
    checks: Optional[str] = typer.Option(None, "--checks", help=messages.HELP_CHECKS),
    explain: bool = typer.Option(False, "--explain", help=messages.HELP_EXPLAIN),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    max_mutants: int = typer.Option(60, "--max-mutants", help=messages.HELP_MAX_MUTANTS),
    offline: bool = typer.Option(False, "--offline", help=messages.HELP_OFFLINE),
    cache_dir: Optional[Path] = typer.Option(None, "--cache-dir", help=messages.HELP_CACHE_DIR),
    import_sarif: Optional[list[Path]] = typer.Option(None, "--import-sarif", help=messages.HELP_IMPORT_SARIF),
    fmt: str = typer.Option("text", "--format", help=messages.HELP_FORMAT),
    interactive: bool = typer.Option(False, "--interactive", "-i", help=messages.HELP_INTERACTIVE),
    quiet: bool = typer.Option(False, "--quiet", "-q", help=messages.HELP_QUIET),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=messages.HELP_VERBOSE),
    only: Optional[str] = typer.Option(None, "--only", help=messages.HELP_ONLY),
    show_checks: Optional[str] = typer.Option(None, "--show-checks", help=messages.HELP_SHOW_CHECKS),
    severity: Optional[str] = typer.Option(None, "--severity", help=messages.HELP_SEVERITY),
    file_glob: Optional[str] = typer.Option(None, "--file", help=messages.HELP_FILE),
    top: Optional[int] = typer.Option(None, "--top", help=messages.HELP_TOP),
    finding: Optional[str] = typer.Option(None, "--finding", help=messages.HELP_FINDING),
    fail_above: Optional[int] = typer.Option(None, "--fail-above", help=messages.HELP_FAIL_ABOVE),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    _execute_analysis(
        repo=repo,
        base=base,
        refs=[ref],
        checks=checks,
        explain=explain,
        seed=seed,
        max_mutants=max_mutants,
        offline=offline,
        cache_dir=cache_dir,
        import_sarif=import_sarif,
        fmt=fmt,
        interactive=interactive,
        quiet=quiet,
        verbose=verbose,
        only=only,
        show_checks=show_checks,
        severity=severity,
        file_glob=file_glob,
        top=top,
        finding=finding,
        fail_above=fail_above,
        no_color=no_color,
        debug=debug,
    )


@app.command(help=messages.CMD_COMPARE_HELP)
def compare(
    ref_a: str = typer.Argument(..., help="First ref/patch (A)."),
    ref_b: str = typer.Argument(..., help="Second ref/patch (B)."),
    repo: Path = typer.Option(Path("."), "--repo", help=messages.HELP_REPO),
    base: str = typer.Option("main", "--base", help=messages.HELP_BASE),
    checks: Optional[str] = typer.Option(None, "--checks", help=messages.HELP_CHECKS),
    explain: bool = typer.Option(False, "--explain", help=messages.HELP_EXPLAIN),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    max_mutants: int = typer.Option(60, "--max-mutants", help=messages.HELP_MAX_MUTANTS),
    offline: bool = typer.Option(False, "--offline", help=messages.HELP_OFFLINE),
    cache_dir: Optional[Path] = typer.Option(None, "--cache-dir", help=messages.HELP_CACHE_DIR),
    import_sarif: Optional[list[Path]] = typer.Option(None, "--import-sarif", help=messages.HELP_IMPORT_SARIF),
    fmt: str = typer.Option("text", "--format", help=messages.HELP_FORMAT),
    interactive: bool = typer.Option(False, "--interactive", "-i", help=messages.HELP_INTERACTIVE),
    quiet: bool = typer.Option(False, "--quiet", "-q", help=messages.HELP_QUIET),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=messages.HELP_VERBOSE),
    only: Optional[str] = typer.Option(None, "--only", help=messages.HELP_ONLY),
    show_checks: Optional[str] = typer.Option(None, "--show-checks", help=messages.HELP_SHOW_CHECKS),
    severity: Optional[str] = typer.Option(None, "--severity", help=messages.HELP_SEVERITY),
    file_glob: Optional[str] = typer.Option(None, "--file", help=messages.HELP_FILE),
    top: Optional[int] = typer.Option(None, "--top", help=messages.HELP_TOP),
    finding: Optional[str] = typer.Option(None, "--finding", help=messages.HELP_FINDING),
    fail_above: Optional[int] = typer.Option(None, "--fail-above", help=messages.HELP_FAIL_ABOVE),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    _execute_analysis(
        repo=repo,
        base=base,
        refs=[ref_a, ref_b],
        checks=checks,
        explain=explain,
        seed=seed,
        max_mutants=max_mutants,
        offline=offline,
        cache_dir=cache_dir,
        import_sarif=import_sarif,
        fmt=fmt,
        interactive=interactive,
        quiet=quiet,
        verbose=verbose,
        only=only,
        show_checks=show_checks,
        severity=severity,
        file_glob=file_glob,
        top=top,
        finding=finding,
        fail_above=fail_above,
        no_color=no_color,
        debug=debug,
    )


@app.command(help=messages.CMD_SHOW_HELP)
def show(
    report_path: Path = typer.Argument(..., help="Saved greenline JSON report path."),
    fmt: str = typer.Option("text", "--format", help=messages.HELP_FORMAT),
    interactive: bool = typer.Option(False, "--interactive", "-i", help=messages.HELP_INTERACTIVE),
    quiet: bool = typer.Option(False, "--quiet", "-q", help=messages.HELP_QUIET),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=messages.HELP_VERBOSE),
    only: Optional[str] = typer.Option(None, "--only", help=messages.HELP_ONLY),
    show_checks: Optional[str] = typer.Option(None, "--show-checks", help=messages.HELP_SHOW_CHECKS),
    severity: Optional[str] = typer.Option(None, "--severity", help=messages.HELP_SEVERITY),
    file_glob: Optional[str] = typer.Option(None, "--file", help=messages.HELP_FILE),
    top: Optional[int] = typer.Option(None, "--top", help=messages.HELP_TOP),
    finding: Optional[str] = typer.Option(None, "--finding", help=messages.HELP_FINDING),
    fail_above: Optional[int] = typer.Option(None, "--fail-above", help=messages.HELP_FAIL_ABOVE),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    try:
        fmt_clean = fmt.strip().lower()
        if fmt_clean not in _VALID_FORMATS:
            raise _CliValidationError("invalid_format", {"value": fmt})
        if fail_above is not None and not (0 <= fail_above <= 100):
            raise _CliValidationError("bad_fail_above")
        if not report_path.exists() or not report_path.is_file():
            raise _CliValidationError("report_not_found", {"value": str(report_path)})

        try:
            raw_json = report_path.read_text(encoding="utf-8")
            report = Report.model_validate_json(raw_json)
        except (OSError, ValidationError, ValueError) as exc:
            raise _CliValidationError("invalid_report", {"value": str(report_path)}) from exc

        opts = _build_render_options(
            quiet=quiet,
            verbose=verbose,
            only=only,
            show_checks=show_checks,
            severity=severity,
            file_glob=file_glob,
            top=top,
            finding=finding,
            no_color=no_color,
        )
        exit_code = _emit_report(
            report,
            fmt=fmt_clean,
            interactive=interactive,
            opts=opts,
            fail_above=fail_above,
        )
        raise typer.Exit(code=exit_code)
    except typer.Exit:
        raise
    except _CliValidationError as exc:
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc
    except Exception as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail("unexpected", {"detail": type(exc).__name__}, no_color=no_color) from exc


@app.command("llm-variance", help=messages.CMD_LLM_VARIANCE_HELP)
def llm_variance(
    ref: str = typer.Argument(..., help="Git ref to evaluate."),
    repo: Path = typer.Option(Path("."), "--repo", help=messages.HELP_REPO),
    base: str = typer.Option("main", "--base", help=messages.HELP_BASE),
    runs: int = typer.Option(10, "--runs", help=messages.HELP_RUNS),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    cache_dir: Optional[Path] = typer.Option(None, "--cache-dir", help=messages.HELP_CACHE_DIR),
    fmt: str = typer.Option("text", "--format", help="Output format: text or json."),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    try:
        if not (1 <= runs <= 100):
            raise _CliValidationError("bad_runs")
        req = AnalysisRequest(repo=repo, base=base, refs=[ref], seed=seed, cache_dir=cache_dir)
        result: VarianceReport = api_llm_variance(req, runs=runs)

        if fmt.strip().lower() == "json":
            sys.stdout.write(result.model_dump_json(indent=2) + "\n")
            raise typer.Exit(code=0)

        console = make_console(no_color=no_color)
        verdict_bits = ", ".join(f"{k}: {v}" for k, v in sorted(result.verdicts.items()))
        unique_hashes = len(set(result.our_hashes))
        table = Table(title=Text("LLM Reviewer Variance vs greenline Determinism"))
        table.add_column("Metric", style="bold")
        table.add_column("Result")
        table.add_row(Text("LLM model"), Text(result.model))
        table.add_row(Text(f"LLM verdicts ({result.runs} runs)"), Text(verdict_bits or "none"))
        table.add_row(
            Text("greenline hashes"),
            Text(f"{len(result.our_hashes)} runs -> {unique_hashes} unique hash(es)"),
        )
        console.print(table)
        raise typer.Exit(code=0)
    except typer.Exit:
        raise
    except _CliValidationError as exc:
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc
    except GreenlineError as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc


@app.command(help=messages.CMD_BENCH_HELP)
def bench(
    dataset_dir: Path = typer.Argument(..., help="Directory containing benchmark dataset."),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    fmt: str = typer.Option("text", "--format", help="Output format: text or json."),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    try:
        res = api_bench(dataset_dir, seed=seed)
        if fmt.strip().lower() == "json":
            sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
            raise typer.Exit(code=0)
        console = make_console(no_color=no_color)
        console.print(Text("greenline bench summary", style="bold"))
        if isinstance(res, dict):
            for k, v in res.items():
                console.print(Text(f"  {k}: {v}"))
        else:
            console.print(Text(str(res)))
        raise typer.Exit(code=0)
    except typer.Exit:
        raise
    except GreenlineError as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc


if __name__ == "__main__":
    app()
