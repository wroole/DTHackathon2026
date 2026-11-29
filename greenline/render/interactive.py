"""Full-screen finding list and paged detail, using the already computed report."""

from __future__ import annotations

import sys
from collections.abc import Callable

from rich.console import Console, Group, RenderableType
from rich.text import Text

from greenline import messages
from greenline.models import Finding, Report, Severity
from greenline.render.filters import RenderOptions, apply_filters
from greenline.render.live import LiveExplanations
from greenline.render.overview import has_measurements, incomplete, overview
from greenline.render.screen import Screen, ScreenUnavailable, move, open_screen, single_line, tail
from greenline.render.style import get_severity_style
from greenline.render.text import _compute_verdict, render_finding_card, render_text


def report_title(title: str, report: Report) -> str:
    if report.meta.get("stub"):
        return f"{messages.STUB_BADGE} · {title}"
    return f"{messages.PARTIAL_BADGE} · {title}" if incomplete(report) or report.meta.get("stubbed") else title


def page(screen: Screen, title: str, subtitle: str, content: Callable[[int], RenderableType]) -> bool:
    """Scroll *inside* the viewport. True = quit the application, False = go back."""
    return _page_action(screen, title, subtitle, content) == "quit"


def _next_key(screen: Screen, live: LiveExplanations | None) -> str:
    """The next key press, or "refresh" as soon as a new AI explanation arrived (live view only)."""
    seen = live.state() if live is not None and live.active else None
    while (key := screen.poll_key(0.15)) is None:
        if seen is not None and live.state() != seen:
            return "refresh"
    return key


def _page_action(screen: Screen, title: str, subtitle: str, content: Callable[[int], RenderableType], *,
                 open_findings: bool = False, live: LiveExplanations | None = None) -> str:
    offset, width = 0, 0
    lines: list[Text] = []
    while True:
        available = screen.inner_width
        if width != available:
            width = available
            segments = screen.console.render_lines(content(width), screen.console.options.update(width=width), pad=False)
            lines = [Text.assemble(*[(single_line(seg.text), seg.style) for seg in row if not seg.control]) for row in segments]
        last = max(0, len(lines) - screen.capacity)
        offset = min(offset, last)
        hint = messages.OVERVIEW_HINT if open_findings else messages.INTERACTIVE_DETAIL_HINT
        screen.draw(title, subtitle, lines, hint, offset=offset)
        key = _next_key(screen, live)
        if key == "refresh":
            width = 0  # render the content again, keeping the scroll position
            continue
        if key.lower() == "q":
            return "quit"
        if key in ("left", "esc"):
            return "back"
        if open_findings and key in ("right", "enter", " "):
            return "findings"
        offset = move(key, offset, last + 1, screen.capacity)


LOCATION_MAX = 36  # longer paths are cut at the start, so the file name and line stay visible


def finding_table(findings: list[Finding], *, show_patch: bool) -> tuple[Text, list[str | Text]]:
    """Column header and one aligned row per finding, like the table in the normal (non-interactive)
    output: severity, patch (when comparing two), location, check, and why it was flagged."""
    locations = [tail(f"{f.file}:{f.lines[0]}", LOCATION_MAX) for f in findings]
    checks = [messages.CHECK_LABELS.get(f.check, f.check) + (" [AI]" if f.source == "llm" else "")
              for f in findings]
    loc_w = max([len("Location"), *map(len, locations)])
    check_w = max([len("Check"), *map(len, checks)])
    cols = [("Sev", 8)] + ([("Patch", 6)] if show_patch else []) + [("Location", loc_w + 2),
                                                                     ("Check", check_w + 2), ("Why", 0)]
    header = Text("".join(name.ljust(w) if w else name for name, w in cols), style="bold")
    rows: list[str | Text] = []
    for f, loc, check in zip(findings, locations, checks, strict=True):
        sev = get_severity_style(f.severity)
        row = Text(f"{sev.icon} {sev.label}".ljust(8), style=sev.color)
        if show_patch:
            row.append(single_line(f.patch).ljust(6))
        row.append(loc.ljust(loc_w + 2))
        row.append(check.ljust(check_w + 2), style="magenta" if f.source == "llm" else
                   "blue" if f.source == "external" else "")
        row.append(single_line(f.why))
        rows.append(row)
    return header, rows


def browse_report(screen: Screen, report: Report, opts: RenderOptions,
                  live: LiveExplanations | None = None) -> bool:
    """Opens straight on the findings list, as before full-project analysis; M shows the measurements.
    With `live`, AI explanations are still loading and appear as they arrive."""
    return _browse_findings(screen, report, opts, live)


def _show_measurements(screen: Screen, report: Report) -> bool:
    """The measurement table (tests, coverage, mutation counts). True = quit the application."""
    title = messages.COMPARE_SUMMARY if report.command == "compare" else messages.CHECK_SUMMARY
    summary = overview(report).render()
    notice = messages.report_notice(report.meta)
    body = Group(Text(notice), summary) if notice else summary
    verdict, _ = _compute_verdict(report)
    return page(screen, report_title(title, report), verdict, lambda width: body)


def _browse_findings(screen: Screen, report: Report, opts: RenderOptions, live: LiveExplanations | None = None) -> bool:
    index = 0
    verdict, _ = _compute_verdict(report)
    only: Severity | None = None  # the [f] filter is exact; opts.min_severity (start option) is a minimum
    while True:
        findings = [f for f in apply_filters(report, opts).findings if only is None or f.severity == only]
        header, rows = finding_table(findings, show_patch=report.command == "compare")
        if not rows:
            rows = [messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta)]
        title = report_title(f"{messages.INTERACTIVE_HEADER} · {len(findings)}/{len(report.findings)}", report)
        subtitle = verdict + (f" · ≥ {opts.min_severity}" if opts.min_severity else "")
        subtitle += f" · only {only}" if only else ""
        if notice := messages.report_notice(report.meta):
            subtitle = f"{notice}  {subtitle}"
        if live is not None and (loading := live.progress()):
            title += f" · {loading}"  # the title, not the subtitle: a long subtitle is cut at the end
        while True:
            hint = messages.INTERACTIVE_HINT_MEASUREMENTS if has_measurements(report) else messages.INTERACTIVE_HINT
            screen.draw(title, subtitle, rows, hint, focus=index if findings else None,
                        header=header if findings else None)
            key = _next_key(screen, live)
            if key == "refresh":
                break  # redraw the subtitle with the new explanation count
            if key.lower() == "q":
                return True
            if key.lower() == "m" and has_measurements(report):
                if _show_measurements(screen, report):
                    return True
                continue
            if key in ("esc", "left"):
                return False
            if key.lower() == "f":
                severities: tuple[Severity | None, ...] = (None, "low", "medium", "high")
                choices = [value or "all" for value in severities]
                selected = screen.select(messages.INTERACTIVE_ONLY_SEVERITY, "", choices, severities.index(only))
                if selected is not None:
                    only = severities[selected]
                    index = 0
                break
            if key in ("right", "enter", " ") and findings:
                finding = findings[index]
                if live is None:
                    card = lambda width: render_finding_card(finding)
                else:
                    live.want(finding.id)  # opened: explain this one next
                    card = lambda width: render_finding_card(live.fill(finding), live.note(finding))
                if _page_action(screen, report_title(f"{finding.file}:{finding.lines[0]}", report), finding.why,
                                card, live=live) == "quit":
                    return True
                break  # back on the list: show the current explanation count
            else:
                index = move(key, index, len(findings), screen.capacity)


def render_interactive(report: Report, console: Console, opts: RenderOptions, *, fail_above: int | None = None) -> None:
    """Direct -i also gets an alternate screen; pipelines keep their text output."""
    if console.is_terminal and sys.stdin.isatty():
        try:
            with open_screen(console) as screen:
                browse_report(screen, report, opts)
            return
        except (EOFError, KeyboardInterrupt):
            return
        except ScreenUnavailable:
            pass
    render_text(report, console, opts, fail_above=fail_above)
