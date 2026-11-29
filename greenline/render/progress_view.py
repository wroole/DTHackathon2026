"""Live progress for the full-screen mode: one line per step with a spinner, a bar, the count and a
timer that keeps running even while a step (such as your test suite) reports nothing for a while.

The analysis keeps running in the main thread, so Ctrl+C still stops it and cleans up. A small
background thread only redraws the screen a few times per second; it is the only thing drawing
while the analysis runs, so two parts of the program never draw at the same time.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from rich.text import Text

from greenline import messages
from greenline.render.screen import Screen

REDRAW_SECONDS = 0.2
BAR_WIDTH = 20
_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


@dataclass
class _Step:
    label: str
    done: int
    total: int
    started: float
    finished: float | None = None
    detail: str | None = None  # what the step is doing, shown under it while it runs


def clock(seconds: float) -> str:
    """0:00:07, the same format as the timer in the normal command-line mode."""
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"


def step_line(step: _Step, now: float, tick: int, label_width: int = 34) -> Text:
    total = max(1, step.total)
    filled = BAR_WIDTH * min(step.done, total) // total
    mark = "✓" if step.finished is not None else _SPINNER[tick % len(_SPINNER)]
    line = Text(f"{mark} ", style="green" if step.finished is not None else "cyan")
    line.append(f"{step.label:<{label_width}}")
    line.append("━" * filled, style="green")
    line.append("━" * (BAR_WIDTH - filled), style="grey30")
    line.append(f"  {step.done}/{step.total}  {clock((step.finished or now) - step.started)}")
    return line


class LiveProgress:
    """Use as `with LiveProgress(screen) as progress: analyze(request, progress.update)`."""

    def __init__(self, screen: Screen, clock_fn: Callable[[], float] = time.monotonic) -> None:
        self._screen = screen
        self._now = clock_fn
        self._steps: dict[str, _Step] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="greenline-progress", daemon=True)
        self._started = clock_fn()

    def update(self, stage: str, done: int, total: int, detail: str | None = None) -> None:
        """The on_progress callback: only records the state; the background thread draws it."""
        with self._lock:
            now = self._now()
            step = self._steps.get(stage)
            if step is None:
                step = self._steps[stage] = _Step(messages.STAGE_LABELS.get(stage, stage), done, total, now)
            step.done, step.total = done, total
            step.detail = detail if detail is not None else messages.STAGE_DETAILS.get(stage.partition(":")[0])
            step.finished = now if total and done >= total else None
            for other in self._steps.values():  # a new step starting means the earlier ones are over
                if other is not step and other.finished is None:
                    other.finished = now

    def rows(self, tick: int) -> list[str | Text]:
        with self._lock:
            now = self._now()
            # The label column fits the longest name, so no label runs into its progress bar.
            width = max([34, *(len(s.label) + 2 for s in self._steps.values())])
            lines: list[str | Text] = []
            for s in self._steps.values():
                lines.append(step_line(s, now, tick, width))
                if s.detail and s.finished is None:
                    lines.append(Text(f"  └ {s.detail}", style="dim"))
        if not lines:
            lines = [Text(f"{_SPINNER[tick % len(_SPINNER)]} {messages.LAUNCH_LOADING}", style="cyan")]
        return [*lines, "", messages.LAUNCH_BUSY_WAIT]

    def _draw(self, tick: int) -> None:
        subtitle = f"{messages.LAUNCH_BUSY_TOTAL} {clock(self._now() - self._started)}"
        self._screen.draw(messages.LAUNCH_BUSY, subtitle, self.rows(tick), "")

    def _run(self) -> None:
        tick = 0
        while not self._stop.is_set():
            self._draw(tick)
            tick += 1
            self._stop.wait(REDRAW_SECONDS)

    def __enter__(self) -> LiveProgress:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()  # never draw over whatever the main thread shows next
        if exc[0] is None:
            self._draw(0)  # the final state (e.g. 15/15 done), which the last redraw may have missed
