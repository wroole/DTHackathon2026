"""The full-screen mode shows each step with a live timer, like the normal command-line mode."""
import time
from io import StringIO

from rich.console import Console

from greenline.render.progress_view import LiveProgress, clock
from greenline.render.screen import Screen


def _screen():
    console = Console(width=100, height=20, file=StringIO(), color_system=None, legacy_windows=False)
    frames: list[tuple[float, str]] = []

    def draw(frame, *, region):
        with console.capture() as capture:
            console.print(frame)
        frames.append((time.monotonic(), capture.get()))

    console.update_screen = draw
    return Screen(console, lambda timeout: None), frames


def test_clock_matches_the_command_line_timer_format():
    assert [clock(s) for s in (0, 7.9, 65, 3725)] == ["0:00:00", "0:00:07", "0:01:05", "1:02:05"]


def test_each_step_gets_a_line_and_finished_steps_are_ticked():
    now = [100.0]
    screen, _ = _screen()
    live = LiveProgress(screen, clock_fn=lambda: now[0])
    live.update("worktree", 1, 1)
    live.update("coverage", 0, 1)
    now[0] += 12.4  # the test suite runs for a while without reporting anything
    worktree, coverage = (str(row) for row in live.rows(tick=0)[:2])
    assert worktree.startswith("✓ Preparing snapshot") and worktree.endswith("1/1  0:00:00")
    assert coverage.startswith("⠋ Running tests and collecting coverage") and coverage.endswith("0/1  0:00:12")
    live.update("checks", 0, 6)  # the next step starting means the coverage step is over
    assert str(live.rows(tick=0)[1]).startswith("✓ Running tests and collecting coverage")


def test_the_screen_keeps_redrawing_while_a_step_is_silent():
    screen, frames = _screen()
    with LiveProgress(screen) as live:
        live.update("worktree", 1, 1)
        live.update("coverage", 0, 1)
        time.sleep(1.2)  # like a long test run: no progress reports at all
        live.update("coverage", 1, 1)
    silent = [text for _, text in frames if "Running tests and collecting coverage" in text and "0/1" in text]
    assert len(silent) >= 4  # redrawn several times while nothing was reported
    assert "0:00:01" in silent[-1]  # and the timer moved on during the silence
    count = len(frames)
    time.sleep(0.5)
    assert len(frames) == count  # leaving the block stops the redraws for good


def test_the_final_state_is_drawn_even_if_it_arrives_between_redraws():
    screen, frames = _screen()
    with LiveProgress(screen) as live:
        live.update("explain", 0, 15)
        time.sleep(0.3)
        live.update("explain", 15, 15)  # the last answer arrives right before the run ends
    assert "15/15" in frames[-1][1]
