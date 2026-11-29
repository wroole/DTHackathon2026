"""Full-screen finding list and paged detail, using the already computed report."""

from __future__ import annotations

import sys
from collections.abc import Callable

from rich.console import Console, Group, RenderableType
from rich.text import Text

from greenline import messages
from greenline.models import Finding, Report, Severity
from greenline.render.filters import RenderOptions, apply_filters, check_summary, matches_search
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


def _severity_counts(per: dict[str, int]) -> str:
    return " · ".join(f"{per[sev]} {sev}" for sev in ("high", "medium", "low") if per.get(sev))


def _check_choices(findings: list[Finding]) -> tuple[list[str | None], list[str]]:
    """The [c] summary: every check that has findings, with how many and of which severity."""
    summary = check_summary(findings)
    width = max([len(messages.SUMMARY_ALL_CHECKS),
                 *(len(messages.CHECK_LABELS.get(check, check)) for check, _, _ in summary)]) + 2
    values: list[str | None] = [None]
    labels = [f"{messages.SUMMARY_ALL_CHECKS:<{width}}{len(findings):>4}"]
    for check, count, per in summary:
        values.append(check)
        labels.append(f"{messages.CHECK_LABELS.get(check, check):<{width}}{count:>4}   {_severity_counts(per)}")
    return values, labels


def _browse_findings(screen: Screen, report: Report, opts: RenderOptions, live: LiveExplanations | None = None) -> bool:
    index = 0
    verdict, _ = _compute_verdict(report)
    only: Severity | None = None  # the [f] filter is exact; opts.min_severity (start option) is a minimum
    check: str | None = None  # the [c] filter: one check
    query = ""  # the [/] search: words that must all occur in the finding
    typing = False
    while True:
        shown = apply_filters(report, opts).findings  # the start options, then the filters of this view
        searched = [f for f in shown if not query.strip() or matches_search(f, query)]
        findings = [f for f in searched if (only is None or f.severity == only) and (check is None or f.check == check)]
        index = min(index, max(0, len(findings) - 1))
        header, rows = finding_table(findings, show_patch=report.command == "compare")
        if not rows:
            rows = [messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta)]
        title = report_title(f"{messages.INTERACTIVE_HEADER} · {len(findings)}/{len(report.findings)}", report)
        filters = [f"≥ {opts.min_severity}"] if opts.min_severity else []
        filters += [f"only {only}"] if only else []
        filters += [f"only {messages.CHECK_LABELS.get(check, check)}"] if check else []
        if typing or query:
            filters.append(f"{messages.SEARCH_LABEL}: {query}" + ("▏" if typing else ""))
        subtitle = verdict
        if notice := messages.report_notice(report.meta):
            subtitle = f"{notice}  {subtitle}"
        if filters:  # first: a long subtitle is cut at the end, and the filters must stay visible
            subtitle = " · ".join(filters) + "  │  " + subtitle
        if live is not None and (loading := live.progress()):
            title += f" · {loading}"  # the title, not the subtitle: a long subtitle is cut at the end
        filtered = bool(only or check or query)
        while True:
            if typing:
                hint = messages.SEARCH_HINT
            else:
                hint = messages.INTERACTIVE_HINT_MEASUREMENTS if has_measurements(report) else messages.INTERACTIVE_HINT
                hint = f"{hint}   {messages.CLEAR_FILTERS_HINT}" if filtered else hint
            screen.draw(title, subtitle, rows, hint, focus=index if findings else None,
                        header=header if findings else None)
            key = _next_key(screen, live)
            if key == "refresh":
                break  # redraw the subtitle with the new explanation count
            if typing:  # every printable key is part of the search text, q and f included
                if key == "esc":
                    query, typing = "", False
                elif key in ("enter", "tab", "up", "down", "pageup", "pagedown"):
                    typing = False
                    if key not in ("enter", "tab"):
                        index = move(key, index, len(findings), screen.capacity)
                elif key == "backspace":
                    query = query[:-1]
                elif key == "clear":
                    query = ""
                elif len(key) == 1 and key.isprintable():
                    query += key
                    index = 0
                else:
                    continue
                break
            if key.lower() == "q":
                return True
            if key.lower() == "m" and has_measurements(report):
                if _show_measurements(screen, report):
                    return True
                continue
            if key in ("esc", "left"):
                return False
            if key == "/":
                typing = True
                break
            if key.lower() == "x" and filtered:
                only, check, query, index = None, None, "", 0
                break
            if key.lower() == "f":
                severities: tuple[Severity | None, ...] = (None, "low", "medium", "high")
                pool = [f for f in searched if check is None or f.check == check]
                counts = {sev: sum(f.severity == sev for f in pool) for sev in severities if sev}
                choices = [f"{value or 'all':<8}{len(pool) if value is None else counts[value]:>4}"
                           for value in severities]
                selected = screen.select(messages.INTERACTIVE_ONLY_SEVERITY, "", choices, severities.index(only))
                if selected is not None:
                    only = severities[selected]
                    index = 0
                break
            if key.lower() == "c":
                values, labels = _check_choices([f for f in searched if only is None or f.severity == only])
                selected = screen.select(messages.SUMMARY_TITLE, messages.SUMMARY_HELP, labels,
                                         values.index(check) if check in values else 0)
                if selected is not None:
                    check = values[selected]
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
