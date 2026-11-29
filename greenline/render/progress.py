"""Progress labels and cancellable work in the alternate screen. Only the UI thread draws."""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from queue import Empty, SimpleQueue
from threading import Event
import time

from greenline import messages as m
from greenline.models import Report
from greenline.render.progress_view import LiveProgress, REDRAW_SECONDS, clock
from greenline.render.screen import Screen, single_line


def stage_label(stage: str) -> str:
    name, *side = stage.split(":", 2)
    label = m.STAGE_LABELS.get(name, single_line(name))
    if len(side) == 2 and side[0] in ("A", "B"):
        return f"{label} · {side[0]} ({single_line(side[1][:12])})"
    return label


class WorkspaceCancelled(Exception):
    def __init__(self, quit_ui: bool):
        self.quit_ui = quit_ui


class _Updates:
    def __init__(self):
        self.cancel_event = Event()  # observed by api.analyze and its supervised subprocesses
        self.queue: SimpleQueue[tuple[str, int, int]] = SimpleQueue()

    def __call__(self, stage: str, done: int, total: int) -> None:
        self.queue.put((stage, done, total))


def run_in_screen(screen: Screen, work: Callable[[_Updates], Report]) -> Report:
    updates = _Updates()
    stage, count = "worktree", ""
    budgets: dict[str, str] = {}
    redraw = True
    live = LiveProgress(screen)  # reuse timer rendering; only this UI thread draws
    started = last_draw = time.monotonic()
    tick = 0
    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(work, updates)
        try:
            while True:
                wait([future], timeout=0.08)
                while True:
                    try:
                        stage, done, total = updates.queue.get_nowait()
                    except Empty:
                        break
                    live.update(stage_label(stage), done, total)
                    name, _, side = stage.partition(":")
                    count = m.PROGRESS_COUNT.format(done=done, total=total)
                    if name == "mutation_budget":
                        budgets[side] = m.PROGRESS_BUDGET.format(done=done, total=total)
                        count = ""
                    redraw = True
                if redraw or time.monotonic() - last_draw >= REDRAW_SECONDS:
                    rows = live.rows(tick)
                    if budget := budgets.get(stage.partition(":")[2]):
                        rows = [*rows, budget]
                    screen.draw(m.LAUNCH_BUSY, f"{m.LAUNCH_BUSY_TOTAL} {clock(time.monotonic() - started)}", rows, m.BUSY_HINT)
                    last_draw = time.monotonic()
                    tick += 1
                if future.done():
                    return future.result()
                key = screen.poll_key()
                if key and key.lower() in ("esc", "q"):
                    updates.cancel_event.set()
                    screen.draw(m.LAUNCH_BUSY, m.BUSY_CANCELLING, [], "")
                    raise WorkspaceCancelled(quit_ui=key.lower() == "q")
                redraw = key == "resize"
        finally:
            updates.cancel_event.set()  # on signals/errors too; the executor joins before leaving the screen
