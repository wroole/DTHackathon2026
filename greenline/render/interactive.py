"""Interactive terminal finding browser for greenline reports."""

from __future__ import annotations

from dataclasses import replace

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from greenline import messages
from greenline._compat import Report, Severity
from greenline.render.filters import RenderOptions, apply_filters
from greenline.render.style import framed_table, get_severity_style, worst_severity_color
from greenline.render.text import (
    _compute_verdict,
    render_finding_card,
    render_text,
)


def render_interactive(
    report: Report,
    console: Console,
    opts: RenderOptions,
    *,
    fail_above: int | None = None,
) -> None:
    """Browse findings interactively; falls back to text mode when piped."""
    if not console.is_terminal:
        render_text(report, console, opts, fail_above=fail_above)
        return

    current_opts = opts
    while True:
        filtered = apply_filters(report, current_opts)
        verdict, score = _compute_verdict(report)

        console.clear()
        header = Group(Text(verdict, style="bold"), Text(messages.INTERACTIVE_HEADER, style="dim"))
        console.print(Panel(header, title=Text("greenline"), expand=True))  # same header as text view

        if not filtered.findings:
            console.print(Text(messages.EMPTY_REPORT_MESSAGE, style="yellow"))
        else:
            table = Table(expand=True)
            table.add_column("#", no_wrap=True, width=4, justify="right")
            table.add_column("Sev", no_wrap=True, width=7)
            table.add_column("Patch", no_wrap=True, width=5)
            table.add_column("Location", overflow="fold")  # sized to content, so "file.py:14" doesn't break
            table.add_column("Check", no_wrap=True, width=14)
            table.add_column("Why", ratio=3, overflow="fold")
            for idx, f in enumerate(filtered.findings, start=1):
                st = get_severity_style(f.severity)
                check_txt = messages.CHECK_LABELS.get(f.check, f.check)
                if f.explanation is not None:
                    check_txt += " ⓘ"
                table.add_row(
                    Text(str(idx)),
                    Text(f"{st.icon} {st.label}", style=st.color),
                    Text(f.patch),
                    Text(f"{f.file}:{f.lines[0]}"),
                    Text(check_txt),
                    Text(f.why),
                )
            border = worst_severity_color([f.severity for f in filtered.findings])
            console.print(framed_table(table, "Findings", border_style=border))

        try:
            choice = console.input(f"\n{messages.INTERACTIVE_PROMPT}: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return

        if choice in {"q", "quit", "exit"}:
            return

        if choice == "f":
            try:
                sev_in = console.input(f"{messages.INTERACTIVE_FILTER_PROMPT}: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return
            if sev_in in {"all", ""}:
                current_opts = replace(current_opts, min_severity=None)
            elif sev_in in {"high", "medium", "low"}:
                sev: Severity = sev_in  # type: ignore[assignment]
                current_opts = replace(current_opts, min_severity=sev)
            continue

        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(filtered.findings):
                console.clear()
                console.print(render_finding_card(filtered.findings[idx - 1]))
                try:
                    detail_cmd = console.input(f"\n{messages.INTERACTIVE_DETAIL_PROMPT}: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    return
                if detail_cmd in {"q", "quit", "exit"}:
                    return
                continue

        console.print(Text(messages.INTERACTIVE_INVALID_CHOICE, style="yellow"))
