"""Full-screen finding list and paged detail, using the already computed report."""

from __future__ import annotations

import sys
from collections.abc import Callable

from rich.console import Console, Group, RenderableType
from rich.text import Text

from greenline import messages
from greenline.models import Finding, Report
from greenline.render.filters import RenderOptions, apply_filters, matches_search
from greenline.render.live import LiveExplanations
from greenline.render.overview import has_measurements, incomplete, overview
from greenline.render.screen import Screen, ScreenUnavailable, move, open_screen, single_line, tail
from greenline.render.style import TUI_HINT, get_severity_style
from greenline.render.text import _compute_verdict, render_finding_card, render_text


def report_title(title: str, report: Report) -> str:
    if report.meta.get("stub"):
        return f"{messages.STUB_BADGE} · {title}"
    return f"{messages.PARTIAL_BADGE} · {title}" if incomplete(report) or report.meta.get("stubbed") else title


def page(screen: Screen, title: str, subtitle: str, content: Callable[[int], RenderableType], *,
         confirm_leave: bool = False) -> bool:
    """Scroll *inside* the viewport. True = quit the application, False = go back.
    With `confirm_leave`, leaving asks first (the page shows results that are not saved)."""
    while True:
        action = _page_action(screen, title, subtitle, content)
        if not confirm_leave or leave_results(screen, quit_ui=action == "quit"):
            return action == "quit"


def leave_results(screen: Screen, *, quit_ui: bool) -> bool:
    """Ask before unsaved results are discarded. True = leave. "Stay" is first and preselected, and
    Esc means stay, so pressing Esc or Enter again and again never discards anything."""
    title = messages.LEAVE_QUIT_TITLE if quit_ui else messages.LEAVE_BACK_TITLE
    choices = [messages.LEAVE_STAY, messages.LEAVE_QUIT if quit_ui else messages.LEAVE_BACK]
    return screen.select(title, messages.LEAVE_HELP, choices, 0) == 1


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
                  live: LiveExplanations | None = None, *, confirm_leave: bool = False) -> bool:
    """Opens straight on the findings list, as before full-project analysis; M shows the measurements.
    With `live`, AI explanations are still loading and appear as they arrive. With `confirm_leave`
    (a fresh run that is not saved anywhere), going back or quitting asks first."""
    return _browse_findings(screen, report, opts, live, confirm_leave)


def _show_measurements(screen: Screen, report: Report) -> bool:
    """The measurement table (tests, coverage, mutation counts). True = quit the application."""
    title = messages.COMPARE_SUMMARY if report.command == "compare" else messages.CHECK_SUMMARY
    summary = overview(report).render()
    notice = messages.report_notice(report.meta)
    body = Group(Text(notice), summary) if notice else summary
    verdict, _ = _compute_verdict(report)
    return page(screen, report_title(title, report), verdict, lambda width: body)


_FILTERS = ("check", "severity", "file", "source", "patch")  # the order in the search bar's border
_SEVERITY_CHOICES: tuple[str | None, ...] = (None, "low", "medium", "high")
SEARCH_BAR_LINES = 3


def _severity_counts(per: dict[str, int]) -> str:
    return " · ".join(f"{per[sev]} {sev}" for sev in ("high", "medium", "low") if per.get(sev))


def _filter_label(name: str, value: str) -> str:
    if name == "check":
        return messages.CHECK_LABELS.get(value, value)
    if name == "source":
        return messages.SOURCE_LABELS.get(value, value)
    return value


def _choices(findings: list[Finding], name: str) -> tuple[list[str | None], list[str]]:
    """One in-view filter's menu: "all" first, then each value with its count and severity split."""
    groups: dict[str, dict[str, int]] = {}
    for f in findings:
        per = groups.setdefault(getattr(f, name), {})
        per[f.severity] = per.get(f.severity, 0) + 1
    if name == "severity":  # always all three, in the order of the original [f] menu
        values: list[str | None] = list(_SEVERITY_CHOICES)
    else:
        values = [None, *sorted(groups, key=lambda v: (-sum(groups[v].values()), v))]
    labels = [messages.SUMMARY_ALL[name], *(_filter_label(name, v) for v in values[1:])]
    width = max(map(len, labels)) + 2
    rows = []
    for value, label in zip(values, labels):
        per = groups.get(value, {}) if value is not None else {}
        count = len(findings) if value is None else sum(per.values())
        split = "" if name == "severity" or value is None else f"   {_severity_counts(per)}"
        rows.append(f"{label:<{width}}{count:>4}{split}")
    return values, rows


def search_bar(width: int, query: str, cursor: int, focused: bool, shown: int, total: int,
               active: dict[str, str | None], keys: tuple[str, ...], minimum: str | None) -> list[Text]:
    """A rounded box that stays above the list: the search text, the number of matches, and in its
    lower border every in-view filter with its key and current value."""
    border = "bold cyan" if focused else "grey50"
    inner = max(4, width - 4)  # "│ " + text + " │"
    count = messages.SEARCH_MATCHES.format(shown=shown, total=total)
    top = Text("╭─ ", style=border)
    top.append(messages.SEARCH_TITLE, style="bold" if focused else "")
    top.append(" " + "─" * max(0, width - 8 - len(messages.SEARCH_TITLE) - len(count)) + " ", style=border)
    top.append(count, style="bold" if focused else TUI_HINT)
    top.append(" ─╮", style=border)

    if query or focused:
        before = tail(query[:cursor], max(1, inner - 2))
        text = Text("/ ", style=TUI_HINT)
        text.append(before)
        if focused:
            text.append("▏", style="bold cyan")
        text.append(single_line(query[cursor:]))
    else:
        text = Text(f"/ {messages.SEARCH_PLACEHOLDER}", style=TUI_HINT)
    text.truncate(inner, overflow="ellipsis", pad=True)
    middle = Text("│ ", style=border) + text + Text(" │", style=border)

    parts = Text()
    for name in keys:
        key, label = messages.FILTER_KEYS[name]
        if parts:
            parts.append(" · ", style=TUI_HINT)
        parts.append(key, style="bold cyan")
        value = active.get(name)
        if name == "severity" and value is None and minimum:
            shown_value, on = f"≥ {minimum}", True  # the start option, a minimum
        else:
            shown_value, on = (_filter_label(name, value), True) if value else (messages.FILTER_ALL, False)
        parts.append(f" {label}: ", style="" if on else TUI_HINT)
        parts.append(single_line(shown_value), style="bold yellow" if on else TUI_HINT)
    parts.truncate(max(1, width - 6), overflow="ellipsis")
    bottom = Text("╰─ ", style=border) + parts
    bottom.append(" " + "─" * max(0, width - 5 - parts.cell_len) + "╯", style=border)
    return [top, middle, bottom]


def _edit_query(key: str, query: str, cursor: int) -> tuple[str, int] | None:
    """Apply one key to the search text; None = the key is not an editing key."""
    if key == "backspace":
        return (query[:cursor - 1] + query[cursor:], cursor - 1) if cursor else (query, cursor)
    if key == "delete":
        return query[:cursor] + query[cursor + 1:], cursor
    if key == "clear":
        return "", 0
    if key in ("left", "right", "home", "end"):
        return query, {"left": max(0, cursor - 1), "right": min(len(query), cursor + 1),
                       "home": 0, "end": len(query)}[key]
    if len(key) == 1 and key.isprintable():
        return query[:cursor] + key + query[cursor:], cursor + 1
    return None


def _browse_findings(screen: Screen, report: Report, opts: RenderOptions, live: LiveExplanations | None = None,
                     confirm_leave: bool = False) -> bool:
    def leave(quit_ui: bool) -> bool:
        return not confirm_leave or leave_results(screen, quit_ui=quit_ui)

    index = 0
    verdict, _ = _compute_verdict(report)
    # In-view filters, exact matches; opts.min_severity (a start option) stays a minimum.
    active: dict[str, str | None] = dict.fromkeys(_FILTERS)
    keys = tuple(n for n in _FILTERS if n != "patch" or report.command == "compare")
    shortcuts = {messages.FILTER_KEYS[n][0].lower(): n for n in keys}
    query, cursor = "", 0  # the search bar: words that must all occur in the finding
    typing = False  # the keyboard is in the search bar (/ or ↑ from the first finding)

    def keep(f: Finding, skip: str | None = None) -> bool:
        return all(name == skip or value is None or getattr(f, name) == value for name, value in active.items())

    while True:
        shown = apply_filters(report, opts).findings  # the start options, then the filters of this view
        searched = [f for f in shown if not query.strip() or matches_search(f, query)]
        findings = [f for f in searched if keep(f)]
        index = min(index, max(0, len(findings) - 1))
        header, rows = finding_table(findings, show_patch=report.command == "compare")
        if not rows:
            rows = [messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta)]
        title = report_title(f"{messages.INTERACTIVE_HEADER} · {len(findings)}/{len(report.findings)}", report)
        subtitle = verdict
        if notice := messages.report_notice(report.meta):
            subtitle = f"{notice}  {subtitle}"
        if live is not None and (loading := live.progress()):
            title += f" · {loading}"  # the title, not the subtitle: a long subtitle is cut at the end
        filtered = bool(query or any(active.values()))
        page_rows = screen.list_capacity(SEARCH_BAR_LINES)
        while True:
            if typing:
                hint = messages.SEARCH_HINT
            else:
                hint = messages.INTERACTIVE_HINT_MEASUREMENTS if has_measurements(report) else messages.INTERACTIVE_HINT
                hint = f"{hint}   {messages.CLEAR_FILTERS_HINT}" if filtered else hint
            bar = search_bar(screen.inner_width, query, cursor, typing, len(findings), len(report.findings),
                             active, keys, opts.min_severity)
            screen.draw(title, subtitle, rows, hint, focus=index if findings and not typing else None,
                        header=header if findings else None, pinned=bar, indent=bool(findings))
            key = _next_key(screen, live)
            if key == "refresh":
                break  # redraw the title with the new explanation count
            if typing:  # every printable key is search text here, q and f included
                if key == "esc":
                    if query:
                        query, cursor = "", 0
                    else:
                        typing = False
                elif key in ("enter", "tab", "down", "pagedown"):
                    typing, index = False, 0
                elif key == "up":
                    continue
                elif (edited := _edit_query(key, query, cursor)) is not None:
                    query, cursor = edited
                    index = 0
                else:
                    continue
                break
            if key.lower() == "q":
                if leave(quit_ui=True):
                    return True
                break
            if key.lower() == "m" and has_measurements(report):
                if _show_measurements(screen, report) and leave(quit_ui=True):
                    return True
                break
            if key in ("esc", "left"):
                if leave(quit_ui=False):
                    return False
                break
            if key == "/" or (key == "up" and index == 0):
                typing, cursor = True, len(query)
                break
            if key.lower() == "x" and filtered:
                active, query, cursor, index = dict.fromkeys(_FILTERS), "", 0, 0
                break
            if (name := shortcuts.get(key.lower())) is not None:
                values, labels = _choices([f for f in searched if keep(f, skip=name)], name)
                current = values.index(active[name]) if active[name] in values else 0
                selected = screen.select(messages.FILTER_TITLES[name], messages.FILTER_HELP[name], labels, current)
                if selected is not None:
                    active[name] = values[selected]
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
                                card, live=live) == "quit" and leave(quit_ui=True):
                    return True
                break  # back on the list: show the current explanation count
            else:
                index = move(key, index, len(findings), page_rows)


def render_interactive(report: Report, console: Console, opts: RenderOptions, *, fail_above: int | None = None,
                       confirm_leave: bool = False) -> None:
    """Direct -i also gets an alternate screen; pipelines keep their text output."""
    if console.is_terminal and sys.stdin.isatty():
        try:
            with open_screen(console) as screen:
                browse_report(screen, report, opts, confirm_leave=confirm_leave)
            return
        except (EOFError, KeyboardInterrupt):
            return
        except ScreenUnavailable:
            pass
    render_text(report, console, opts, fail_above=fail_above)
