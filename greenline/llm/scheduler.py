"""Bounded, cancellable orchestration shared by proposals and explanations."""
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, CancelledError, ThreadPoolExecutor, wait
from threading import BoundedSemaphore, Event
from typing import TypeVar

from greenline import runner

API_LIMIT = 2
api_slots = BoundedSemaphore(API_LIMIT)
T = TypeVar("T")
R = TypeVar("R")


def check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CancelledError


def parallel_map(items: Sequence[T], work: Callable[[T], R], *,
                 on_done: Callable[[int, int], None] | None = None,
                 on_result: Callable[[R], None] | None = None,
                 prefer: Callable[[], Sequence[int]] | None = None) -> list[R]:
    """Bound submissions, report completion, return in input order; don't mutate callers' data.
    `prefer` names item indexes to start next (e.g. the finding a user just opened); it is asked each
    time a slot frees up, and running work is never interrupted for it."""
    parent = runner.analysis_cancel.get()
    stop = Event()
    results = [None] * len(items)

    def run(item):
        check_cancel(parent)
        check_cancel(stop)
        token = runner.analysis_cancel.set(parent or stop)
        try:
            return work(item)
        finally:
            runner.analysis_cancel.reset(token)

    waiting = list(range(len(items)))  # in input order

    def next_index() -> int | None:
        for wanted in (prefer() if prefer else ()):
            if wanted in waiting:
                waiting.remove(wanted)
                return wanted
        return waiting.pop(0) if waiting else None
    with ThreadPoolExecutor(max_workers=API_LIMIT, thread_name_prefix="greenline-perun") as pool:
        active = {}
        done_count = 0
        try:
            while True:
                check_cancel(parent)
                while len(active) < API_LIMIT:
                    index = next_index()
                    if index is None:
                        break
                    active[pool.submit(run, items[index])] = index
                if not active:
                    break
                ready, _ = wait(active, timeout=0.05, return_when=FIRST_COMPLETED)
                for future in ready:
                    result = future.result()
                    results[active.pop(future)] = result
                    if on_result:
                        on_result(result)
                    done_count += 1
                    if on_done:
                        on_done(done_count, len(items))
        finally:
            stop.set()
            for future in active:
                future.cancel()
    return results
