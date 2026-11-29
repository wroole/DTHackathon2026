"""Evidence dispatcher for terminal rendering with generic fallback."""

from __future__ import annotations

import json
from typing import Any

from rich.console import RenderableType
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from greenline.render.style import CODE_HIGHLIGHT, MUTANT_STATUS_COLORS, framed_table


def _get_field(ev: Any, name: str, default: Any = None) -> Any:
    if isinstance(ev, dict):
        return ev.get(name, default)
    return getattr(ev, name, default)


def _render_mutant(ev: Any) -> list[RenderableType]:
    status = str(_get_field(ev, "status", "unknown"))
    operator = str(_get_field(ev, "operator", ""))
    origin = str(_get_field(ev, "origin", "rule"))
    diff = str(_get_field(ev, "diff", ""))
    tests = list(_get_field(ev, "tests", []) or [])
    maybe_equiv = bool(_get_field(ev, "maybe_equivalent", False))

    header = Text("Mutant ")
    header.append(status.upper(), style=MUTANT_STATUS_COLORS.get(status, "bold"))
    if operator:
        header.append(f"  ({operator}, origin={origin})")
    if maybe_equiv:
        header.append("  [possible equivalent]", style="yellow")

    items: list[RenderableType] = [header]
    if diff:
        items.append(Syntax(diff, "diff", word_wrap=True))

    if tests:
        tests_line = Text("Tests hitting this line: ")
        tests_line.append(", ".join(str(t) for t in tests))
        items.append(tests_line)
    else:
        items.append(Text("Tests hitting this line: (none recorded)"))

    return items


def code_block(context: Any, flagged: tuple[int, int]) -> Text:
    """Code with line numbers and syntax colors; the flagged lines get a background highlight
    (nothing else marks them, no arrow), the lines around them give context."""
    start = int(_get_field(context, "start", 1))
    source = list(_get_field(context, "lines", []))
    painted = Syntax("", "python", background_color="default").highlight("\n".join(source))
    width = len(str(start + len(source) - 1))
    block = Text()
    for offset, line in enumerate(painted.split("\n", allow_blank=True)[:len(source)]):
        number = start + offset
        block.append(f"{number:>{width}} ", style="dim")
        if flagged[0] <= number <= flagged[1]:
            line.stylize(CODE_HIGHLIGHT)
        block.append_text(line)
        if offset < len(source) - 1:
            block.append("\n")
    return block


def _render_related(ev: Any) -> list[RenderableType]:
    file_path = str(_get_field(ev, "file", ""))
    lines = _get_field(ev, "lines", (1, 1))
    snippet = _get_field(ev, "snippet", None)

    loc = Text("Related: ", style="bold")
    loc.append(f"{file_path}:{lines[0]}-{lines[1]}")
    items: list[RenderableType] = [Text(""), loc]  # an empty line first, so the code blocks stay apart
    context = _get_field(ev, "context", None)
    if context:
        items.append(code_block(context, (lines[0], lines[1])))
    elif snippet:  # reports saved before v3 have no context
        items.append(Syntax(str(snippet), "python", word_wrap=True))
    return items


def _render_counterexample(ev: Any) -> list[RenderableType]:
    change = str(_get_field(ev, "change", ""))
    inputs = _get_field(ev, "input", {}) or {}
    outputs = _get_field(ev, "outputs", {}) or {}

    table = Table(show_header=True, expand=False)
    table.add_column("Aspect", style="bold")
    table.add_column("Value", overflow="fold")

    table.add_row(Text("Input"), Text(json.dumps(inputs, ensure_ascii=False)))
    for path_fn, out_val in outputs.items():
        table.add_row(Text(str(path_fn)), Text(json.dumps(out_val, ensure_ascii=False)))
    title = f"Counterexample: {change}" if change else "Counterexample"
    return [framed_table(table, title, expand=False)]


def _render_generic(ev: Any) -> list[RenderableType]:
    """Safe fallback for unknown or future evidence kinds."""
    data = ev.model_dump() if hasattr(ev, "model_dump") else dict(ev) if isinstance(ev, dict) else {"value": repr(ev)}
    kind = str(data.get("kind", "unknown"))
    body = Text()
    for key in sorted(data.keys()):
        if key == "kind":
            continue
        body.append(f"{key}: ", style="bold")
        body.append(f"{data[key]}\n")
    return [Panel(body, title=Text(f"Evidence ({kind})"), expand=False)]


def render_evidence_item(ev: Any) -> list[RenderableType]:
    """Dispatch rendering by evidence.kind with a safe generic fallback."""
    kind = str(_get_field(ev, "kind", "unknown"))
    if kind == "mutant":
        return _render_mutant(ev)
    if kind == "related":
        return _render_related(ev)
    if kind == "counterexample":
        return _render_counterexample(ev)
    return _render_generic(ev)
