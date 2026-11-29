"""AI explanations that keep arriving while the user already reads the report in the full-screen view.

The analysis thread hands over the finished report (without explanations), then fills them in one by
one. The screen asks for the finding the user opens to be explained next. Only the UI thread draws.
"""
from __future__ import annotations

import time
from concurrent.futures import Future
from threading import Event, Lock

from greenline import messages
from greenline.errors import GreenlineError
from greenline.models import Explanation, Finding, Report

STOP_WAIT_S = 90  # an AI request already sent can't be interrupted; its own timeout ends it
POLL_S = 0.05


class LiveExplanations:
    def __init__(self) -> None:
        self._lock = Lock()
        self.report: Report | None = None  # set once by the analysis thread, before any explanation
        self._answers: dict[str, Explanation] = {}
        self._wanted: list[str] = []
        self._future: Future | None = None
        self._cancel: Event | None = None

    # ---- called from the analysis thread (the hooks of api.analyze) ----
    def on_report(self, report: Report) -> None:
        self.report = report

    def on_explained(self, finding_id: str, explanation: Explanation) -> None:
        with self._lock:
            self._answers[finding_id] = explanation

    def first(self) -> list[str]:
        with self._lock:
            return list(self._wanted)

    # ---- called from the UI thread ----
    def start(self, future: Future, cancel: Event) -> None:
        """The analysis keeps running in `future`; `cancel` stops it."""
        self._future, self._cancel = future, cancel

    @property
    def active(self) -> bool:
        return self._future is not None

    def want(self, finding_id: str) -> None:
        """The user opened this finding: explain it before the others."""
        with self._lock:
            if finding_id not in self._answers:
                self._wanted = [finding_id] + [i for i in self._wanted if i != finding_id]

    def fill(self, finding: Finding) -> Finding:
        with self._lock:
            answer = self._answers.get(finding.id)
        return finding if answer is None else finding.model_copy(update={"explanation": answer})

    def wait(self, finding: Finding) -> Finding:
        """Block until this finding's explanation arrives, or the analysis ends without it (text output
        in a terminal prints each card the moment its explanation is ready)."""
        while (filled := self.fill(finding)).explanation is None and not self._future.done():
            time.sleep(POLL_S)
        return filled

    def error(self) -> str | None:
        """Why the explanations stopped early, or None while they run or after they all arrived."""
        if self._future is None or not self._future.done():
            return None
        error = self._future.exception()
        if error is None:
            return None
        if isinstance(error, GreenlineError):
            return messages.format_error(error.code, error.detail)
        return messages.format_error("unexpected")

    def state(self) -> tuple[int, bool]:
        """Changes whenever the screen has something new to show."""
        with self._lock:
            count = len(self._answers)
        return count, self._future is not None and self._future.done()

    def note(self, finding: Finding) -> str | None:
        """What a card shows in place of an explanation that hasn't arrived."""
        if self.fill(finding).explanation is not None:
            return None
        error = self.error()
        return messages.LIVE_EXPLAIN_FAILED.format(error=error) if error else messages.LIVE_EXPLAIN_LOADING

    def progress(self) -> str:
        """Subtitle text while explanations are loading, empty once they are all in."""
        total = len(self.report.findings) if self.report else 0
        count, finished = self.state()
        if error := self.error():
            return messages.LIVE_EXPLAIN_FAILED.format(error=error)
        if finished or count >= total:
            return ""
        return messages.LIVE_EXPLAIN_PROGRESS.format(done=count, total=total)

    def stop(self) -> None:
        """Leave the view: stop the remaining requests and wait until the analysis cleaned up its
        temporary copies. Answers that already arrived stay saved for the next run."""
        if self._future is None:
            return
        self._cancel.set()
        try:
            self._future.exception(timeout=STOP_WAIT_S)
        except TimeoutError:
            pass
