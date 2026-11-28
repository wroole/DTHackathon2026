"""Full-screen finding list and paged detail, using the already computed report."""

from __future__ import annotations

import sys
from collections.abc import Callable

from rich.console import Console, RenderableType
from rich.text import Text

from greenline import messages
from greenline.models import Report, Severity
from greenline.render.filters import RenderOptions, apply_filters
from greenline.render.screen import Screen, ScreenUnavailable, move, open_screen, single_line
from greenline.render.style import get_severity_style
from greenline.render.text import _compute_verdict, render_finding_card, render_text


def report_title(title: str, report: Report) -> str:
    if report.meta.get("stub"):
        return f"{messages.STUB_BADGE} · {title}"
    return f"{messages.PARTIAL_BADGE} · {title}" if report.meta.get("stubbed") else title


def page(screen: Screen, title: str, subtitle: str, content: Callable[[int], RenderableType]) -> bool:
    """Scroll *inside* the viewport. True = quit the application, False = go back."""
    offset, width = 0, 0
    lines: list[Text] = []
    while True:
        available = max(1, screen.console.width - 2)
        if width != available:
            width = available
            segments = screen.console.render_lines(content(width), screen.console.options.update(width=width), pad=False)
            lines = [Text.assemble(*[(single_line(seg.text), seg.style) for seg in row if not seg.control]) for row in segments]
        last = max(0, len(lines) - screen.capacity)
        offset = min(offset, last)
        screen.draw(title, subtitle, lines, messages.INTERACTIVE_DETAIL_HINT, offset=offset)
        key = screen.key()
        if key.lower() == "q":
            return True
        if key in ("left", "esc"):
            return False
        offset = move(key, offset, last + 1, screen.capacity)


def browse_report(screen: Screen, report: Report, opts: RenderOptions) -> bool:
    index = 0
    verdict, _ = _compute_verdict(report)
    only: Severity | None = None  # the [f] filter is exact; opts.min_severity (start option) is a minimum
    while True:
        findings = [f for f in apply_filters(report, opts).findings if only is None or f.severity == only]
        rows: list[str | Text] = []
        for f in findings:
            severity = get_severity_style(f.severity)
            source = (messages.AI_FINDING_BADGE if f.source == "llm" else
                      messages.EXTERNAL_GROUP_HEADER.format(tool=f.tool) if f.source == "external" else "")
            row = Text(f"{severity.label:<4}", style=severity.color)
            row.append(single_line(f"  {f.patch:<4}  {f.file}:{f.lines[0]}  {f.check}  {source}  {f.why}"), style="default")
            rows.append(row)
        if not rows:
            rows = [messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta)]
        title = report_title(f"{messages.INTERACTIVE_HEADER} · {len(findings)}/{len(report.findings)}", report)
        subtitle = verdict + (f" · ≥ {opts.min_severity}" if opts.min_severity else "")
        subtitle += f" · only {only}" if only else ""
        if notice := messages.report_notice(report.meta):
            subtitle = f"{notice}  {subtitle}"
        while True:
            screen.draw(title, subtitle, rows, messages.INTERACTIVE_HINT, focus=index if findings else None)
            key = screen.key()
            if key.lower() == "q":
                return True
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
                if page(screen, report_title(f"{finding.file}:{finding.lines[0]}", report), finding.why,
                        lambda width: render_finding_card(finding)):
                    return True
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
