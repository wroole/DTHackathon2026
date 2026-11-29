"""Rich terminal renderer for greenline reports."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from typing import Any

from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from greenline import messages
from greenline._compat import ALL_CHECKS, Finding, Report
from greenline.render.evidence import code_block, render_evidence_item
from greenline.render.filters import RenderOptions, apply_filters, check_summary
from greenline.render.overview import coverage_lines, exit_code, has_measurements, incomplete, overview
from greenline.render.style import (
    SOURCE_BADGE_STYLES,
    framed_table,
    worst_severity_color,
    get_severity_style,
    score_color,
)


def _compute_verdict(report: Report) -> tuple[str, int | None]:
    """Build the primary 1-line verdict and headline risk score from report fields."""
    scores = report.scores
    if has_measurements(report):
        target = "B" if report.command == "compare" else "head"
        value = scores[target].total if target in scores else None
        if incomplete(report):
            return (messages.COMPARE_INCOMPLETE if report.command == "compare" else messages.CHECK_INCOMPLETE), value
        if report.command == "compare":
            # Display the two measurements. Equal scores alone cannot prove equal quality.
            return messages.MEASURED_RISK.format(a=scores["A"].total, b=value), value
        if not report.findings:
            return messages.NO_SELECTED_FINDINGS, value
    if report.meta.get("stubbed") and not any(f.source != "external" for f in report.findings):
        return messages.INCOMPLETE_EMPTY, max((s.total for s in scores.values()), default=0)
    if report.command == "compare" and "A" in scores and "B" in scores:
        score_a = scores["A"].total
        score_b = scores["B"].total
        if score_a == score_b == 0 and not report.findings:
            return messages.VERDICT_CLEAN.format(score=0), 0
        if score_a == score_b:
            return messages.VERDICT_EQUAL.format(score=score_a), score_a
        if score_b > score_a:
            worst, worst_s, best, best_s = "B", score_b, "A", score_a
        else:
            worst, worst_s, best, best_s = "A", score_a, "B", score_b
        return (
            messages.VERDICT_COMPARE_RISK.format(
                worst=worst, worst_score=worst_s, best=best, best_score=best_s
            ),
            worst_s,
        )

    headline_score = max((s.total for s in scores.values()), default=0)
    survived = {
        ev.mutant_id
        for f in report.findings if f.check == "mutation" and f.source == "mechanical"
        for ev in f.evidence if ev.kind == "mutant" and ev.status == "survived"
    }
    if survived:
        return messages.VERDICT_MUTATION_LIES.format(survived=len(survived), score=headline_score), headline_score
    non_ext = [f for f in report.findings if f.source != "external"]
    if non_ext:
        return (
            messages.VERDICT_ISSUES.format(count=len(non_ext), score=headline_score),
            headline_score,
        )
    return messages.VERDICT_CLEAN.format(score=headline_score), headline_score


def _severity_badge(severity: str) -> Text:
    st = get_severity_style(severity)
    return Text(f"{st.icon} {st.label}", style=st.color)


def _format_location(finding: Finding) -> Text:
    start, end = finding.lines
    loc = f"{finding.file}:{start}" if start == end else f"{finding.file}:{start}-{end}"
    return Text(loc)


def _render_summary_header(
    full_report: Report,
    console: Console,
    verbose: bool = False,
) -> None:
    """Render lines 1-3: Verdict + Risk score + Severity/Check summary."""
    verdict_text, headline_score = _compute_verdict(full_report)

    header = Text()
    if notice := messages.report_notice(full_report.meta):
        header.append(notice + "\n", style="bold")
    header.append(verdict_text, style="yellow" if incomplete(full_report) else score_color(headline_score or 0))

    # The header looks as it did before full-project analysis: the verdict and the analyzed revisions.
    # Measurement warnings (e.g. a skipped check) stay here; the full measurement table is in --verbose.
    lines: list[Text] = [header]
    if has_measurements(full_report):
        lines += [Text(note, style="yellow") for note in overview(full_report).notes]
        lines += [Text(line, style="dim") for line in coverage_lines(full_report)]
    others = {v for k, v in full_report.refs.items() if k != "base"}
    ref_bits = [f"{k}={v}" for k, v in full_report.refs.items() if not (k == "base" and v in others)]
    lines.append(Text(" | ".join(ref_bits), style="dim"))
    console.print(Panel(Group(*lines), title=Text("greenline"), expand=True))
    # An incomplete run always shows the table: it says exactly what could not be measured.
    if has_measurements(full_report) and (verbose or incomplete(full_report)):
        title = messages.COMPARE_SUMMARY if full_report.command == "compare" else messages.CHECK_SUMMARY
        console.print(Panel(overview(full_report).render(), title=Text(title), expand=True))

    counts = Counter(f.severity for f in full_report.findings if f.source != "external")
    checks_str = ", ".join(messages.CHECK_LABELS.get(c, c) for c in full_report.checks_run)
    summary = Text(
        messages.SUMMARY_LINE.format(
            high=counts.get("high", 0),
            med=counts.get("medium", 0),
            low=counts.get("low", 0),
            checks=checks_str or "none",
        )
    )
    console.print(summary)
    if groups := check_summary(full_report.findings):
        console.print(Text(messages.BY_CHECK_LINE.format(groups=" · ".join(
            f"{messages.CHECK_LABELS.get(check, check)} {count} ({', '.join(f'{per[s]} {s}' for s in ('high', 'medium', 'low') if per.get(s))})"
            for check, count, per in groups)), style="dim"))


def _render_findings_table(
    findings: list[Finding],
    is_compare: bool,
    console: Console,
) -> None:
    table = Table(expand=True, show_lines=False)
    table.add_column("Sev", no_wrap=True, width=7)
    if is_compare:
        table.add_column("Patch", no_wrap=True, width=5)
    table.add_column("Location", ratio=2, overflow="fold")
    table.add_column("Check", no_wrap=True, width=18)
    table.add_column("Why", ratio=3, overflow="fold")

    has_explained = False
    for f in findings:
        check_label = Text(messages.CHECK_LABELS.get(f.check, f.check))
        if f.source == "llm":
            check_label.append(" [AI]", style="magenta")
        if f.explanation is not None:
            has_explained = True
            check_label.append(" ⓘ", style="cyan")

        row: list[RenderableType] = [_severity_badge(f.severity)]
        if is_compare:
            row.append(Text(f.patch))
        row.extend([_format_location(f), check_label, Text(f.why)])
        table.add_row(*row)

    border = worst_severity_color([f.severity for f in findings])
    console.print(framed_table(table, "Findings", border_style=border))
    if has_explained:
        console.print(Text(messages.EXPLANATION_MARKER_HINT, style="dim"))


def _render_external_groups(findings: list[Finding], console: Console) -> None:
    by_tool: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        by_tool[f.tool or "external"].append(f)

    for tool_name in sorted(by_tool.keys()):
        group = by_tool[tool_name]
        console.print()
        table = Table(expand=True, show_lines=False)
        table.add_column("Sev", no_wrap=True, width=7)
        table.add_column("Rule", no_wrap=True, width=12)
        table.add_column("Location", ratio=2, overflow="fold")
        table.add_column("Message", ratio=3, overflow="fold")
        for f in group:
            table.add_row(
                _severity_badge(f.severity),
                Text(f.rule_id or "-"),
                _format_location(f),
                Text(f.why),
            )
        title = messages.EXTERNAL_GROUP_HEADER.format(tool=tool_name)
        console.print(framed_table(table, title, border_style="blue"))


def render_finding_card(finding: Finding, explanation_note: str | None = None) -> Panel:
    """Render a detailed finding card safely (all repo/LLM text escaped). `explanation_note` stands in
    for an explanation that is still loading or failed (full-screen view with live explanations)."""
    st = get_severity_style(finding.severity)
    title = Text()
    title.append(f"{st.icon} {st.label} ", style=st.color)
    title.append(f"{messages.CHECK_LABELS.get(finding.check, finding.check)} · ")
    title.append(f"{finding.file}:{finding.lines[0]}-{finding.lines[1]} · ")
    title.append(f"[{finding.patch}] {finding.id}")

    body: list[RenderableType] = []

    if finding.source == "llm":
        badge_color, badge_text = SOURCE_BADGE_STYLES["llm"]
        body.append(Text(f"[{badge_text}] {messages.AI_FINDING_BADGE}", style=badge_color))
    elif finding.source == "external":
        tool = finding.tool or "external"
        rule = finding.rule_id or "-"
        body.append(Text(f"From {tool} ({rule}) · not scored", style="blue"))

    body.append(Text(finding.why, style="bold"))

    if finding.context:
        body.append(code_block(finding.context, finding.lines))
    elif finding.snippet:  # reports saved before v3 have no context
        body.append(Syntax(finding.snippet, "python", word_wrap=True))

    for ev in finding.evidence:
        body.extend(render_evidence_item(ev))

    if finding.explanation is not None:
        exp_title = Text(
            messages.AI_EXPLANATION_HEADER.format(model=finding.explanation.model)
        )
        body.append(
            Panel(
                Text(finding.explanation.text),
                title=exp_title,
                border_style="magenta",
                expand=True,
            )
        )
    elif explanation_note:
        body.append(Panel(Text(explanation_note), title=Text(messages.LIVE_EXPLAIN_TITLE),
                          border_style="magenta", expand=True))

    return Panel(Group(*body), title=title, border_style=st.color, expand=True)


def _render_score_breakdown(report: Report, console: Console) -> None:
    """Render score parts as reported by backend/AI-ML (never recomputed)."""
    table = Table(expand=True)
    table.add_column("Patch", no_wrap=True, width=6)
    table.add_column("Check", no_wrap=True, width=16)
    table.add_column("Count", justify="right", width=6)
    table.add_column("Points", justify="right", width=7)
    table.add_column("Note", overflow="fold")

    for patch_name, score in report.scores.items():
        for part in score.parts:
            table.add_row(
                Text(patch_name),
                Text(messages.CHECK_LABELS.get(part.check, part.check)),
                Text(str(part.count)),
                Text(str(part.points)),
                Text(part.note or ""),
            )
        table.add_row(
            Text(patch_name, style="bold"),
            Text("TOTAL", style="bold"),
            Text("-"),
            Text(f"{score.total}/100", style=score_color(score.total)),
            Text(""),
        )
    console.print()
    console.print(framed_table(table, "Score Breakdown (from checks run)"))


def _render_footer(
    full_report: Report,
    shown_count: int,
    opts: RenderOptions,
    console: Console,
) -> None:
    console.print()
    parts: list[str] = [
        f"hash={full_report.hash or 'unhashed'}",
        f"seed={full_report.request.seed}",
    ]
    if len(full_report.checks_run) < len(ALL_CHECKS):
        parts.append(
            messages.PARTIAL_CHECKS_NOTE.format(
                run=len(full_report.checks_run),
                total=len(ALL_CHECKS),
                checks=",".join(full_report.checks_run),
            )
        )
    total_count = len(full_report.findings)
    if shown_count != total_count:
        parts.append(
            messages.FILTERED_COUNT_NOTE.format(shown=shown_count, total=total_count)
        )

    console.print(Text(" · ".join(parts), style="dim"))

    if opts.mode == "normal":
        console.print(Text(messages.FOOTER_RERUN_HINT, style="dim"))
    if not full_report.request.explain and total_count > 0:
        console.print(Text(messages.FOOTER_EXPLAIN_HINT, style="dim"))


def cards_to_show(report: Report, opts: RenderOptions) -> list[Finding]:
    """The findings that get a detailed card: all in verbose mode, otherwise the first three."""
    if opts.mode == "quiet":
        return []
    filtered = apply_filters(report, opts).findings
    if opts.mode == "verbose" or opts.finding_id:
        return filtered
    internal = [f for f in filtered if f.source != "external"]
    return internal[:3] if internal else filtered[:3]


def render_text(
    report: Report,
    console: Console,
    opts: RenderOptions,
    *,
    fail_above: int | None = None,
    fill: Callable[[Finding], Finding] | None = None,
) -> None:
    """Render Report to Rich Console in quiet, normal, or verbose mode. `fill(finding)` is called just
    before each detailed card and may wait for its AI explanation, so the table prints at once."""
    filtered = apply_filters(report, opts)

    if opts.mode == "quiet":
        verdict_text, headline_score = _compute_verdict(report)
        if notice := messages.report_notice(report.meta):
            verdict_text = f"{notice} {verdict_text}"
        if has_measurements(report):
            verdict_text = " ".join([verdict_text, *overview(report).notes])
        console.print(
            Text(
                messages.VERDICT_QUIET.format(
                    verdict=verdict_text,
                    score=f"{headline_score}/100" if headline_score is not None else messages.NOT_AVAILABLE,
                    findings=len(filtered.findings),
                    exit_code=exit_code(report, fail_above),
                )
            )
        )
        return

    _render_summary_header(report, console, verbose=opts.mode == "verbose")
    if opts.mode == "verbose" and not has_measurements(report):
        console.print(Text(messages.LEGACY_MEASUREMENTS, style="dim"))

    if not filtered.findings:
        console.print()
        note = messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta)
        console.print(Text(note))
        if opts.mode == "verbose":
            _render_score_breakdown(report, console)
        _render_footer(report, 0, opts, console)
        return

    internal_findings = [f for f in filtered.findings if f.source != "external"]
    external_findings = [f for f in filtered.findings if f.source == "external"]
    is_compare = report.command == "compare"

    if internal_findings:
        console.print()
        _render_findings_table(internal_findings, is_compare, console)

    if external_findings:
        _render_external_groups(external_findings, console)

    cards = cards_to_show(report, opts)
    if cards:
        console.print()
        for f in cards:
            console.print(render_finding_card(fill(f) if fill else f))

    if opts.mode == "verbose":
        _render_score_breakdown(report, console)

    _render_footer(report, len(filtered.findings), opts, console)
