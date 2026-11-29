"""Centralized style tokens for greenline terminal rendering.

Never rely on color alone: every severity and status includes an icon and
an explicit text label so output remains unambiguous under NO_COLOR or CI logs.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TextIO

from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.segment import Segment
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


def framed_table(table: Table, title: str, border_style: str = "none", expand: bool = True) -> Panel:
    """Table inside a rounded panel with the title in the border, matching the finding cards."""
    table.box = box.SIMPLE_HEAD
    table.show_edge = False  # no blank rows above/below; the panel is the edge
    table.title = None
    table.min_width = cell_len(title) + 4  # header rule spans the panel even when the title is wider
    return Panel(table, title=Text(title), border_style=border_style, expand=expand,
                 padding=(0, 0))


@dataclass(frozen=True)
class SeverityStyle:
    color: str
    icon: str
    label: str


SEVERITY_STYLES: dict[str, SeverityStyle] = {
    "high": SeverityStyle(color="bold red", icon="✖", label="HIGH"),
    "medium": SeverityStyle(color="yellow", icon="▲", label="MED"),
    "low": SeverityStyle(color="cyan", icon="●", label="LOW"),
}

MUTANT_STATUS_COLORS: dict[str, str] = {
    "survived": "bold red",
    "killed": "green",
    "timeout": "yellow",
    "error": "magenta",
}

SOURCE_BADGE_STYLES: dict[str, tuple[str, str]] = {
    "mechanical": ("green", "PROVEN"),
    "llm": ("magenta", "AI · NOT PROVEN"),
    "external": ("blue", "IMPORTED"),
}

TUI_BRAND = "bold green"
TUI_FOCUS = "bold on grey23"  # a soft highlight; the › marker still shows it without color
CODE_HIGHLIGHT = "on grey27"  # background of the flagged lines in a code block
TUI_BORDER = "green"  # the frame matches the green "greenline" title
TUI_HINT = "dim"


def get_severity_style(severity: str) -> SeverityStyle:
    """Return SeverityStyle for a severity level, defaulting safely to low."""
    return SEVERITY_STYLES.get(severity, SEVERITY_STYLES["low"])


def worst_severity_color(severities: list[str]) -> str:
    """Border color for a list of findings: the color of its most severe one."""
    for level in ("high", "medium", "low"):
        if level in severities:
            return SEVERITY_STYLES[level].color
    return "none"


def score_color(score: int) -> str:
    """Return Rich style string for a 0..100 risk score."""
    if score >= 60:
        return "bold red"
    if score >= 30:
        return "yellow"
    return "bold green"


# Control characters except tab and newline, including C1 codes (\x9b starts an escape sequence too).
_UNSAFE_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class SafeConsole(Console):
    """A console that never lets printed text drive the terminal.

    Repo code, file names, test output, imported reports and AI text are all untrusted, and rich
    prints an ESC inside text as-is, so a crafted string could clear the screen or fake output.
    Control characters inside text become spaces here, in the one place all output passes; rich's
    own colors and cursor moves are kept, because rich adds them separately from the text.
    (Hooks rich's output step; rich is pinned to an exact version in pyproject.toml.)"""

    def _render_buffer(self, buffer: Iterable[Segment]) -> str:
        return super()._render_buffer(
            seg if seg.control else Segment(_UNSAFE_CONTROLS.sub(" ", seg.text), seg.style)
            for seg in buffer)


def make_console(
    *,
    no_color: bool = False,
    width: int | None = None,
    record: bool = False,
    file: TextIO | None = None,
    force_terminal: bool | None = None,
) -> Console:
    """Create a Rich Console honoring NO_COLOR and explicit flags."""
    env_no_color = bool(os.environ.get("NO_COLOR"))
    disable_color = no_color or env_no_color
    return SafeConsole(
        no_color=disable_color,
        color_system=None if disable_color else "auto",
        width=width,
        record=record,
        file=file,
        force_terminal=force_terminal,
    )
