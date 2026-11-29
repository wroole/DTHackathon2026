"""GitHub PR comment Markdown renderer with 65k character limit protection."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from html import escape
from typing import Any

from greenline import messages
from greenline._compat import ALL_CHECKS, Finding, Report
from greenline.render.filters import RenderOptions, apply_filters
from greenline.render.overview import has_measurements, overview
from greenline.render.text import _compute_verdict

# GitHub PR comments have a ~65,536 char ceiling; keep a safe margin.
MAX_MD_CHARS = 60_000


def _md_escape_cell(text: str) -> str:
    """Keep report text literal inside a Markdown table, heading or summary."""
    plain = escape(" ".join(text.splitlines()), quote=False)
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", plain)


def _code_span(value: str) -> str:
    text = " ".join(value.splitlines()).replace("|", r"\|")
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    if longest or text != text.strip():
        text = f" {text} "
    return f"{fence}{text}{fence}"


def _fence_block(content: str, lang: str = "") -> str:
    """Wrap untrusted content in a safe fenced block using enough backticks."""
    longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{lang}\n{content.rstrip()}\n{fence}"


def _format_evidence_md(ev: Any) -> list[str]:
    data = ev.model_dump() if hasattr(ev, "model_dump") else dict(ev) if isinstance(ev, dict) else {}
    kind = str(data.get("kind", "unknown"))
    lines: list[str] = []

    if kind == "mutant":
        status = str(data.get("status", "unknown")).upper()
        op = str(data.get("operator", ""))
        lines.append(f"- **Mutant** {_code_span(status)} ({_code_span(op)})")
        diff = str(data.get("diff", ""))
        if diff:
            lines.append(_fence_block(diff, "diff"))
        tests = data.get("tests") or []
        if tests:
            lines.append(f"- Tests hitting line: {', '.join(_code_span(t) for t in tests)}")
    elif kind == "related":
        r_lines = data.get("lines", (1, 1))
        loc = f"{data.get('file', '')}:{r_lines[0]}-{r_lines[1]}"
        lines.append(f"- **Related**: {_code_span(loc)}")
        if data.get("snippet"):
            lines.append(_fence_block(str(data["snippet"]), "python"))
    elif kind == "counterexample":
        lines.append(f"- **Counterexample**: {_code_span(str(data.get('change', '')))}")
        lines.append(_fence_block(json.dumps({"input": data.get("input"), "outputs": data.get("outputs")}, indent=2), "json"))
    else:
        lines.append(f"- **Evidence ({_md_escape_cell(kind)})**:")
        lines.append(_fence_block(json.dumps(data, indent=2, default=str), "json"))

    return lines


def _format_finding_details(f: Finding) -> str:
    sev = f.severity.upper()
    loc = f"{f.file}:{f.lines[0]}-{f.lines[1]}"
    summary = _md_escape_cell(f"[{sev}] {f.check} · {loc} — {f.why}")
    parts = [f"<details>\n<summary>{summary}</summary>\n"]

    if f.source == "llm":
        parts.append(f"*{messages.AI_FINDING_BADGE}*\n")
    elif f.source == "external":
        parts.append(f"*From {_md_escape_cell(f.tool or 'external')} ({_md_escape_cell(f.rule_id or '-')}) · not scored*\n")

    if f.snippet:
        parts.append(_fence_block(f.snippet, "python"))

    for ev in f.evidence:
        parts.extend(_format_evidence_md(ev))

    if f.explanation is not None:
        header = messages.AI_EXPLANATION_HEADER.format(model=f.explanation.model)
        parts.append(f"\n**{_md_escape_cell(header)}**\n")
        parts.append(_fence_block(f.explanation.text, "text"))

    parts.append("\n</details>")
    return "\n".join(parts)


def render_md(report: Report, opts: RenderOptions) -> str:
    """Render Report as GitHub-flavored Markdown within PR comment size limits."""
    filtered = apply_filters(report, opts)
    verdict_text, _ = _compute_verdict(report)

    header_lines: list[str] = [
        messages.MD_TITLE,
        "",
        f"**{_md_escape_cell(verdict_text)}**",
        "",
    ]
    if notice := messages.report_notice(report.meta):
        header_lines.extend((_md_escape_cell(notice), ""))

    if has_measurements(report):
        summary = overview(report)
        for note in summary.notes:
            header_lines.append(_md_escape_cell(note))
        header_lines.extend(("", "| " + " | ".join(summary.columns) + " |", "|" + "---|" * len(summary.columns)))
        for row in summary.rows:
            header_lines.append("| " + " | ".join(_md_escape_cell(cell) for cell in row) + " |")
        header_lines.append("")
    elif report.scores:
        score_bits = [f"{_code_span(k)}: **{v.total}/100**" for k, v in report.scores.items()]
        header_lines.append("Scores: " + " · ".join(score_bits))
        if len(report.checks_run) < len(ALL_CHECKS):
            header_lines.append(
                f"_{messages.PARTIAL_CHECKS_NOTE.format(run=len(report.checks_run), total=len(ALL_CHECKS), checks=', '.join(report.checks_run))}_"
            )
        header_lines.append("")

    internal = [f for f in filtered.findings if f.source != "external"]
    external = [f for f in filtered.findings if f.source == "external"]

    if not filtered.findings:
        header_lines.append(messages.FILTERED_EMPTY_MESSAGE if report.findings else messages.empty_message(report.meta))
        header_lines.append("")
        header_lines.append(f"{_code_span('hash=' + report.hash)} · `seed={report.request.seed}`")
        return "\n".join(header_lines)

    table_lines: list[str] = []
    if internal:
        table_lines.extend(
            [
                "| Sev | Patch | Location | Check | Why |",
                "|---|---|---|---|---|",
            ]
        )
        for f in internal:
            sev = f.severity.upper()
            loc = _code_span(f"{f.file}:{f.lines[0]}")
            chk = _md_escape_cell(f.check)
            if f.source == "llm":
                chk += " (AI)"
            if f.explanation is not None:
                chk += " ⓘ"
            table_lines.append(
                f"| {sev} | {_code_span(f.patch)} | {loc} | {chk} | {_md_escape_cell(f.why)} |"
            )
        table_lines.append("")

    if external:
        by_tool: dict[str, list[Finding]] = defaultdict(list)
        for f in external:
            by_tool[f.tool or "external"].append(f)
        for tool in sorted(by_tool):
            table_lines.append(f"### {_md_escape_cell(messages.EXTERNAL_GROUP_HEADER.format(tool=tool))}")
            table_lines.append("")
            table_lines.append("| Sev | Rule | Location | Message |")
            table_lines.append("|---|---|---|---|")
            for f in by_tool[tool]:
                loc = _code_span(f"{f.file}:{f.lines[0]}")
                table_lines.append(
                    f"| {f.severity.upper()} | {_code_span(f.rule_id or '-')} | {loc} | {_md_escape_cell(f.why)} |"
                )
            table_lines.append("")

    footer = f"\n---\n{_code_span('hash=' + report.hash)} · `seed={report.request.seed}`"

    base_text = "\n".join(header_lines + table_lines)
    # Truncate finding table/details safely if the report is huge (e.g. 200 findings)
    if len(base_text) + len(footer) > MAX_MD_CHARS:
        # Rebuild progressively by keeping top rows until budget is reached
        kept_rows: list[str] = []
        budget = MAX_MD_CHARS - len("\n".join(header_lines)) - len(footer) - 300
        used = 0
        rows_header = ["| Sev | Patch | Location | Check | Why |", "|---|---|---|---|---|"]
        all_rows = [
            f"| {f.severity.upper()} | {_code_span(f.patch)} | "
            f"{_code_span(f'{f.file}:{f.lines[0]}')} | {_md_escape_cell(f.check)} | {_md_escape_cell(f.why)} |"
            for f in filtered.findings
        ]
        for row in all_rows:
            if used + len(row) + 1 > budget:
                break
            kept_rows.append(row)
            used += len(row) + 1
        remaining = len(all_rows) - len(kept_rows)
        truncated_body = "\n".join(header_lines + rows_header + kept_rows)
        if remaining > 0:
            truncated_body += "\n\n" + messages.MD_TRUNCATION_NOTICE.format(remaining=remaining)
        return truncated_body + footer

    detail_blocks: list[str] = []
    running_len = len(base_text) + len(footer)
    omitted = 0
    for idx, f in enumerate(filtered.findings):
        block = _format_finding_details(f)
        if running_len + len(block) + 200 > MAX_MD_CHARS:
            omitted = len(filtered.findings) - idx
            break
        detail_blocks.append(block)
        running_len += len(block) + 2

    out = base_text + "\n".join(detail_blocks)
    if omitted > 0:
        out += "\n\n" + messages.MD_TRUNCATION_NOTICE.format(remaining=omitted)
    return out + footer
