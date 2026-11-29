"""greenline CLI built with Typer.

Builds AnalysisRequest, invokes api.analyze/llm_variance/bench exactly once,
and delegates all output to greenline.render.
"""

from __future__ import annotations

import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from io import StringIO, TextIOWrapper
from pathlib import Path
from threading import Event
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
from greenline.render.interactive import browse_report, page, report_title
from greenline.render.launcher import INTERACTIVE_VIEW, Setup, choose_run
from greenline.render.overview import exit_code as _compute_exit_code
from greenline.render.live import LiveExplanations
from greenline.render.progress import WorkspaceCancelled, run_in_screen, stage_label
from greenline.render.screen import Screen, ScreenUnavailable, open_screen
from greenline.render.style import make_console
from greenline.render.text import cards_to_show

app = typer.Typer(
    name="greenline",
    help=messages.APP_HELP,
    epilog=messages.APP_EPILOG,
    no_args_is_help=False,
    add_completion=False,
)

_VALID_FORMATS = frozenset({"text", "json", "md", "sarif"})
_VALID_SEVERITIES = frozenset({"low", "medium", "high"})


def _launcher_has_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


@app.callback(invoke_without_command=True)
def launch(ctx: typer.Context) -> None:
    # Windows uses an ANSI code page for pipes by default. Reports (including
    # saved JSON) must round-trip non-ASCII filenames, evidence and labels.
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, TextIOWrapper) and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors=stream.errors)

    if ctx.invoked_subcommand is not None:
        return
    if not _launcher_has_terminal():
        typer.echo(messages.LAUNCH_NEEDS_TERMINAL, err=True)
        raise typer.Exit(code=2)

    try:
        with open_screen(make_console()) as screen:
            code = _workspace(screen)
    except (EOFError, KeyboardInterrupt):
        return
    except ScreenUnavailable:
        typer.echo(messages.LAUNCH_SCREEN_ERROR, err=True)
        raise typer.Exit(code=2)
    raise typer.Exit(code=code)


def _project_dir_arg(project_dir: Path | None) -> Path | None:
    """--project-dir is read like any shell path: relative to the current folder when it exists there
    (e.g. ../fastapi_app from a neighbouring folder); otherwise it is taken as relative to the repo."""
    if project_dir is not None and not project_dir.expanduser().is_absolute():
        here = Path.cwd() / project_dir
        if here.is_dir():
            return here.resolve()
    return project_dir


def _workspace(screen: Screen) -> int:
    setup = Setup()
    notice, code = "", 0

    while choose_run(screen, setup, notice):
        live = None
        try:
            if setup.action == "show":
                report = _read_report(setup.report_path)
            else:
                request = setup.request()
                # The finding list opens before the AI explanations, which then load in the background.
                live = LiveExplanations() if request.explain and setup.view == INTERACTIVE_VIEW else None
                report = run_in_screen(screen, lambda progress: _analyze_request(request, progress, live), live)
        except WorkspaceCancelled as exc:
            if exc.quit_ui:
                return 2
            notice, code = messages.format_error("cancelled"), 2
            continue
        except (_CliValidationError, GreenlineError) as exc:
            # The whole error gets its own scrollable page: one settings line is far too short for it.
            message = messages.format_error(exc.code, exc.detail)
            lines = [message, "", *messages.format_error_details(exc.code, exc.detail)]
            if page(screen, messages.LAUNCH_ERROR_TITLE, messages.LAUNCH_ERROR_SUBTITLE,
                    lambda width: Text("\n".join(lines))):
                break  # Q on the error page quits
            notice, code = messages.LAUNCH_ERROR_NOTICE, 2
            continue
        except Exception:
            notice, code = messages.format_error("unexpected"), 2
            continue
        notice, code = "", _compute_exit_code(report, setup.fail_above)
        opts = setup.options()
        unsaved = setup.action != "show"  # a saved report can simply be opened again
        if setup.view == INTERACTIVE_VIEW and live is not None and live.active:
            try:
                quit_ui = browse_report(screen, report, opts, live, confirm_leave=unsaved)
            finally:
                if not live.state()[1]:  # still running: say why leaving may take a moment
                    screen.draw(messages.LAUNCH_BUSY, messages.LIVE_EXPLAIN_STOPPING, [], "")
                live.stop()
        elif setup.view == INTERACTIVE_VIEW:
            quit_ui = browse_report(screen, report, opts, confirm_leave=unsaved)
        else:
            def content(width: int) -> Text:
                if setup.view != "text":
                    return Text(_serialize_report(report, setup.view, opts))
                stream = StringIO()
                render_text(report, make_console(no_color=True, width=width, file=stream), opts, fail_above=setup.fail_above)
                return Text(stream.getvalue())

            quit_ui = page(screen, report_title(setup.view, report), report.hash, content, confirm_leave=unsaved)
        if quit_ui:
            break
    return code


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


def _parse_choice(raw: str | None, valid: tuple[str, ...], code: str) -> str | None:
    """A display-filter value, case-insensitive (`--patch b` = `--patch B`)."""
    if raw is None or not raw.strip():
        return None
    by_lower = {v.lower(): v for v in valid}
    if (val := by_lower.get(raw.strip().lower())) is None:
        raise _CliValidationError(code, {"value": raw})
    return val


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
    search: str | None = None,
    source: str | None = None,
    patch_name: str | None = None,
    no_color: bool,
) -> RenderOptions:
    mode = "quiet" if quiet else ("verbose" if verbose else "normal")
    parsed_only = _parse_only(only)
    parsed_show_checks = _parse_checks(show_checks)
    parsed_sev = _parse_severity(severity)
    return RenderOptions(
        mode=mode,
        only=parsed_only or None,
        show_checks=[str(c) for c in parsed_show_checks] if parsed_show_checks else None,
        min_severity=parsed_sev,
        file_glob=file_glob,
        top=top,
        finding_id=finding,
        search=search,
        source=_parse_choice(source, ("mechanical", "llm", "external"), "invalid_source"),
        patch=_parse_choice(patch_name, ("A", "B", "head"), "invalid_patch"),
        no_color=no_color,
    )


def _serialize_report(report: Report, fmt: str, opts: RenderOptions) -> str:
    if fmt == "json":
        return report.model_dump_json(indent=2)  # full saved report, including hidden findings
    if fmt == "md":
        return render_md(report, opts)
    return json.dumps(to_sarif(apply_filters(report, opts)), indent=2)


def _emit_report(
    report: Report,
    *,
    fmt: str,
    interactive: bool,
    opts: RenderOptions,
    fail_above: int | None,
    confirm_leave: bool = False,
) -> int:
    console = make_console(no_color=opts.no_color)

    if fmt != "text":
        sys.stdout.write(_serialize_report(report, fmt, opts) + "\n")
    elif interactive:
        render_interactive(report, console, opts, fail_above=fail_above, confirm_leave=confirm_leave)
    else:
        render_text(report, console, opts, fail_above=fail_above)

    return _compute_exit_code(report, fail_above)


def _aux_format(raw: str) -> str:
    fmt = raw.strip().lower()
    if fmt not in ("text", "json"):
        raise _CliValidationError("invalid_aux_format", {"value": raw})
    return fmt


def _analyze_request(request: AnalysisRequest, on_progress: Callable[[str, int, int], None] | None,
                     live: LiveExplanations | None = None) -> Report:
    if not request.repo.is_dir():
        raise _CliValidationError("not_git")
    if not (0 <= request.max_mutants <= 1000):
        raise _CliValidationError("bad_max_mutants")
    _validate_sarif_paths(request.import_sarif)
    if live is None:
        return analyze(request, on_progress=on_progress)
    return analyze(request, on_progress=on_progress, on_report=live.on_report,
                   on_explained=live.on_explained, explain_first=live.first)


def _analyze_streaming(request: AnalysisRequest, on_progress: Callable[[str, int, int], None] | None,
                       on_early: Callable[[Report, LiveExplanations], None]) -> Report:
    """Run the analysis in a worker thread; as soon as its report is ready (before the AI explanations),
    `on_early` prints it here, waiting only for the explanations it shows. The explanations it doesn't
    show are then not waited for: the remaining requests stop (answers so far stay saved), and the
    returned report is the one printed, which has the same scores and exit code."""
    live, cancel = LiveExplanations(), Event()

    def progress(stage: str, done: int, total: int) -> None:
        if on_progress is not None:
            on_progress(stage, done, total)
    progress.cancel_event = cancel  # type: ignore[attr-defined]  # api.analyze stops when it is set
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_analyze_request, request, progress, live)
        try:
            while live.report is None and not future.done():
                wait([future], timeout=0.05)
            if live.report is not None:
                live.start(future, cancel)
                on_early(live.report, live)
            if live.report is None or future.done():
                return future.result()  # also raises a failed explanation (e.g. no API key)
            cancel.set()  # everything shown is printed; the other answers would not be displayed
            try:
                future.result()
            except GreenlineError as error:
                if error.code != "cancelled":
                    raise
            return live.report
        except BaseException:  # Ctrl-C or an error while printing: stop the analysis before leaving
            cancel.set()
            raise


def _run_with_progress(
    request: AnalysisRequest,
    *,
    show_progress: bool,
    no_color: bool,
    on_early: Callable[[Report, LiveExplanations], None] | None = None,
) -> Report:
    """Invoke api.analyze with a Rich progress callback when interactive on a TTY. With `on_early`
    (text output with --explain in a terminal), the report is printed before its AI explanations."""
    if not show_progress:
        return _analyze_request(request, None)

    console = make_console(no_color=no_color, file=sys.stderr)
    progress = Progress(
        SpinnerColumn(),
        TextColumn("{task.description}", style="progress.description", markup=False),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    )
    tasks: dict[str, TaskID] = {}

    def on_progress(stage: str, done: int, total: int) -> None:
        if stage.partition(":")[0] in messages.HIDDEN_STAGES:  # bookkeeping, not a step worth a bar
            return
        label = stage_label(stage)
        safe_total = max(0, total)
        running = messages.STAGE_RUNNING.get(stage.partition(":")[0])
        if running and done < safe_total:
            label = f"{label} · {running}"  # a long, silent step says what it is waiting for
        if stage not in tasks:
            tasks[stage] = progress.add_task(label, total=safe_total)
        progress.update(tasks[stage], description=label, completed=min(done, safe_total), total=safe_total)

    with progress if console.is_terminal else nullcontext():
        callback = on_progress if console.is_terminal else None
        if on_early is not None and request.explain:
            return _analyze_streaming(request, callback, on_early)
        return _analyze_request(request, callback)


def _execute_analysis(
    *,
    repo: Path,
    base: str | None,
    refs: list[str],
    checks: str | None,
    explain: bool,
    seed: int,
    max_mutants: int | None,
    cache_dir: Path | None,
    import_sarif: list[Path] | None,
    project_dir: Path | None,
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
    search: str | None = None,
    source: str | None = None,
    patch_name: str | None = None,
    fail_above: int | None,
    no_color: bool,
    debug: bool,
) -> None:
    try:
        if base is not None:
            raise _CliValidationError("removed_base")
        if max_mutants is not None and not 1 <= max_mutants <= 1000:
            raise _CliValidationError("bad_max_mutants")
        fmt_clean = fmt.strip().lower()
        if fmt_clean not in _VALID_FORMATS:
            raise _CliValidationError("invalid_format", {"value": fmt})
        if fail_above is not None and not (0 <= fail_above <= 100):
            raise _CliValidationError("bad_fail_above")
        parsed_checks = _parse_checks(checks)
        opts = _build_render_options(
            quiet=quiet,
            verbose=verbose,
            only=only,
            show_checks=show_checks,
            severity=severity,
            file_glob=file_glob,
            top=top,
            finding=finding,
            search=search,
            source=source,
            patch_name=patch_name,
            no_color=no_color,
        )

        request = AnalysisRequest(
            repo=repo,
            base="",
            refs=refs,
            checks=parsed_checks,
            explain=explain,
            seed=seed,
            max_mutants=0 if max_mutants is None else max_mutants,
            cache_dir=cache_dir,
            import_sarif=list(import_sarif or []),
            project_dir=_project_dir_arg(project_dir),
        )

        console = make_console(no_color=no_color)
        show_progress = fmt_clean == "text" and not quiet and console.is_terminal
        printed = []

        def print_early(preview: Report, live: LiveExplanations) -> None:
            # The table prints now; each card prints the moment its explanation arrives, so the
            # final output is the same as waiting for all of them. Cards are explained first.
            for card in reversed(cards_to_show(preview, opts)):
                live.want(card.id)
            render_text(preview, make_console(no_color=opts.no_color), opts, fail_above=fail_above, fill=live.wait)
            printed.append(True)
        streaming = show_progress and fmt_clean == "text" and not interactive
        report = _run_with_progress(request, show_progress=show_progress, no_color=no_color,
                                    on_early=print_early if streaming else None)
        if printed:
            raise typer.Exit(code=_compute_exit_code(report, fail_above))
        exit_code = _emit_report(
            report,
            fmt=fmt_clean,
            interactive=interactive,
            opts=opts,
            fail_above=fail_above,
            confirm_leave=True,  # a fresh run: leaving the full-screen view loses it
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
    ref: Optional[str] = typer.Argument(None, help=messages.HELP_REF),
    repo: Path = typer.Option(Path("."), "--repo", exists=True, file_okay=False, help=messages.HELP_REPO),
    base: Optional[str] = typer.Option(None, "--base", hidden=True),
    checks: Optional[str] = typer.Option(None, "--checks", help=messages.HELP_CHECKS),
    explain: bool = typer.Option(False, "--explain", help=messages.HELP_EXPLAIN),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    max_mutants: Optional[int] = typer.Option(None, "--max-mutants", help=messages.HELP_MAX_MUTANTS),
    cache_dir: Optional[Path] = typer.Option(None, "--cache-dir", help=messages.HELP_CACHE_DIR),
    import_sarif: Optional[list[Path]] = typer.Option(None, "--import-sarif", help=messages.HELP_IMPORT_SARIF),
    project_dir: Optional[Path] = typer.Option(None, "--project-dir", help=messages.HELP_PROJECT_DIR),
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
    search: Optional[str] = typer.Option(None, "--search", help=messages.HELP_SEARCH),
    source: Optional[str] = typer.Option(None, "--source", help=messages.HELP_SOURCE),
    patch_name: Optional[str] = typer.Option(None, "--patch", help=messages.HELP_PATCH),
    fail_above: Optional[int] = typer.Option(None, "--fail-above", help=messages.HELP_FAIL_ABOVE),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    _execute_analysis(
        repo=repo,
        base=base,
        refs=[] if ref is None else [ref],
        checks=checks,
        explain=explain,
        seed=seed,
        max_mutants=max_mutants,
        cache_dir=cache_dir,
        import_sarif=import_sarif,
        project_dir=project_dir,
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
        search=search,
        source=source,
        patch_name=patch_name,
        fail_above=fail_above,
        no_color=no_color,
        debug=debug,
    )


@app.command(help=messages.CMD_COMPARE_HELP)
def compare(
    ref_a: str = typer.Argument(..., help=messages.HELP_REF_A),
    ref_b: str = typer.Argument(..., help=messages.HELP_REF_B),
    repo: Path = typer.Option(Path("."), "--repo", exists=True, file_okay=False, help=messages.HELP_REPO),
    base: Optional[str] = typer.Option(None, "--base", hidden=True),
    checks: Optional[str] = typer.Option(None, "--checks", help=messages.HELP_CHECKS),
    explain: bool = typer.Option(False, "--explain", help=messages.HELP_EXPLAIN),
    seed: int = typer.Option(0, "--seed", help=messages.HELP_SEED),
    max_mutants: Optional[int] = typer.Option(None, "--max-mutants", help=messages.HELP_MAX_MUTANTS),
    cache_dir: Optional[Path] = typer.Option(None, "--cache-dir", help=messages.HELP_CACHE_DIR),
    import_sarif: Optional[list[Path]] = typer.Option(None, "--import-sarif", help=messages.HELP_IMPORT_SARIF),
    project_dir: Optional[Path] = typer.Option(None, "--project-dir", help=messages.HELP_PROJECT_DIR),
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
    search: Optional[str] = typer.Option(None, "--search", help=messages.HELP_SEARCH),
    source: Optional[str] = typer.Option(None, "--source", help=messages.HELP_SOURCE),
    patch_name: Optional[str] = typer.Option(None, "--patch", help=messages.HELP_PATCH),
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
        cache_dir=cache_dir,
        import_sarif=import_sarif,
        project_dir=project_dir,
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
        search=search,
        source=source,
        patch_name=patch_name,
        fail_above=fail_above,
        no_color=no_color,
        debug=debug,
    )


def _read_report(path: Path) -> Report:
    if not path.is_file():
        raise _CliValidationError("report_not_found", {"value": str(path)})
    try:
        return Report.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        raise _CliValidationError("invalid_report", {"value": str(path)}) from exc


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
    search: Optional[str] = typer.Option(None, "--search", help=messages.HELP_SEARCH),
    source: Optional[str] = typer.Option(None, "--source", help=messages.HELP_SOURCE),
    patch_name: Optional[str] = typer.Option(None, "--patch", help=messages.HELP_PATCH),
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
        report = _read_report(report_path)

        opts = _build_render_options(
            quiet=quiet,
            verbose=verbose,
            only=only,
            show_checks=show_checks,
            severity=severity,
            file_glob=file_glob,
            top=top,
            finding=finding,
            search=search,
            source=source,
            patch_name=patch_name,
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
    project_dir: Optional[Path] = typer.Option(None, "--project-dir", help=messages.HELP_PROJECT_DIR),
    fmt: str = typer.Option("text", "--format", help="Output format: text or json."),
    no_color: bool = typer.Option(False, "--no-color", help=messages.HELP_NO_COLOR),
    debug: bool = typer.Option(False, "--debug", help=messages.HELP_DEBUG),
) -> None:
    try:
        if not (1 <= runs <= 100):
            raise _CliValidationError("bad_runs")
        fmt = _aux_format(fmt)
        req = AnalysisRequest(repo=repo, base=base, refs=[ref], seed=seed, cache_dir=cache_dir,
                              project_dir=_project_dir_arg(project_dir))
        result: VarianceReport = api_llm_variance(req, runs=runs)

        if fmt == "json":
            sys.stdout.write(result.model_dump_json(indent=2) + "\n")
            raise typer.Exit(code=0)

        console = make_console(no_color=no_color)
        if result.model == "stub":
            console.print(Text(messages.STUB_VARIANCE_NOTICE))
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
        fmt = _aux_format(fmt)
        if not dataset_dir.is_dir():
            raise _CliValidationError("bad_path", {"path": str(dataset_dir)})
        res = api_bench(dataset_dir, seed=seed)
        if fmt == "json":
            sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
            raise typer.Exit(code=0)
        console = make_console(no_color=no_color)
        console.print(Text("greenline bench summary", style="bold"))
        if res == {}:
            console.print(Text(messages.BENCH_EMPTY))
        if isinstance(res, dict):
            for k, v in res.items():
                console.print(Text(f"  {k}: {v}"))
        else:
            console.print(Text(str(res)))
        raise typer.Exit(code=0)
    except typer.Exit:
        raise
    except _CliValidationError as exc:
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc
    except GreenlineError as exc:
        if debug:
            traceback.print_exc(file=sys.stderr)
        raise _fail(exc.code, exc.detail, no_color=no_color) from exc


if __name__ == "__main__":
    app()
