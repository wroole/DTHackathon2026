"""Centralized style tokens for greenline terminal rendering.

Never rely on color alone: every severity and status includes an icon and
an explicit text label so output remains unambiguous under NO_COLOR or CI logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TextIO

from rich import box
from rich.cells import cell_len
from rich.console import Console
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
    return Console(
        no_color=disable_color,
        color_system=None if disable_color else "auto",
        width=width,
        record=record,
        file=file,
        force_terminal=force_terminal,
    )
