"""Progress labels and cancellable work in the alternate screen. Only the UI thread draws."""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from queue import Empty, SimpleQueue
from threading import Event

from greenline import messages as m
from greenline.models import Report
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
                    name, _, side = stage.partition(":")
                    count = m.PROGRESS_COUNT.format(done=done, total=total)
                    if name == "mutation_budget":
                        budgets[side] = m.PROGRESS_BUDGET.format(done=done, total=total)
                        count = ""
                    redraw = True
                if redraw:
                    rows = [s for s in (count, budgets.get(stage.partition(":")[2])) if s]
                    screen.draw(m.LAUNCH_BUSY, stage_label(stage), rows, m.BUSY_HINT)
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
