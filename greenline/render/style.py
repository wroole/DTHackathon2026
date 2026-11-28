"""Centralized style tokens for greenline terminal rendering.

Never rely on color alone: every severity and status includes an icon and
an explicit text label so output remains unambiguous under NO_COLOR or CI logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TextIO

from rich.console import Console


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


def get_severity_style(severity: str) -> SeverityStyle:
    """Return SeverityStyle for a severity level, defaulting safely to low."""
    return SEVERITY_STYLES.get(severity, SEVERITY_STYLES["low"])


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
