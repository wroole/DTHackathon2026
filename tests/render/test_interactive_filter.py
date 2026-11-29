"""The [f] filter in the full-screen list shows ONLY the chosen severity (not a minimum)."""
from io import StringIO
from pathlib import Path

from rich.console import Console

from greenline.models import Report
from greenline.render.filters import RenderOptions
from greenline.render.interactive import browse_report
from greenline.render.screen import Screen

MOCK = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"


def _frames(keys: list[str], height: int = 30, confirm_leave: bool = False, result: list | None = None) -> list[str]:
    console = Console(width=120, height=height, file=StringIO(), color_system=None, legacy_windows=False)
    frames: list[str] = []

    def draw(frame, *, region):
        with console.capture() as capture:
            console.print(frame)
        frames.append(capture.get())

    console.update_screen = draw
    events = iter(keys)
    quit_ui = browse_report(Screen(console, lambda timeout: next(events)), Report.model_validate_json(
        MOCK.read_text(encoding="utf-8")), RenderOptions(), confirm_leave=confirm_leave)
    if result is not None:
        result.append(quit_ui)
    return frames


def test_filter_medium_then_low_then_all():
    # choices: all, low, medium, high; the cursor starts on the current value
    frames = _frames(["f", "down", "down", "enter",      # medium
                      "f", "up", "enter",                # low
                      "f", "up", "enter",                # all
                      "q"])
    lists = [f for f in frames if "/10" in f]
    medium, low, everything = lists[1], lists[2], lists[3]
    assert "5/10" in medium and "Severity: medium" in medium
    assert "HIGH" not in medium and "LOW " not in medium
    assert "2/10" in low and "Severity: low" in low
    assert "HIGH" not in low and "MED " not in low
    assert "10/10" in everything and "Severity: all" in everything


def test_findings_list_is_an_aligned_table():
    frames = _frames(["q"])
    lines = frames[0].splitlines()
    header = next(line for line in lines if "Sev" in line and "Location" in line and "Why" in line)
    rows = [line for line in lines if "HIGH" in line or "MED " in line or "LOW " in line]
    assert lines[0].startswith("╭") and lines[-1].startswith("╰")  # rounded frame
    where = header.index("Location")
    assert all(row[where - 1] == " " and row[where] != " " for row in rows)  # every location starts in its column
    assert "Duplication" in frames[0] and "No Coverage" in frames[0]  # readable check names, as in normal output


def _bar(frame: str) -> list[str]:
    lines = frame.splitlines()
    top = next(i for i, line in enumerate(lines) if "╭─ Search" in line)
    return lines[top:top + 3]


def test_search_bar_is_a_rounded_box_above_the_table():
    frame = _frames(["q"])[0]
    top, middle, bottom = _bar(frame)
    assert "10 of 10" in top and top.rstrip(" │").endswith("╮")
    assert "Press / or ↑ to search" in middle
    assert bottom.lstrip("│ ").startswith("╰") and bottom.rstrip(" │").endswith("╯")
    assert "C Check: all" in bottom and "F Severity: all" in bottom and "D File: all" in bottom
    assert "S Source: all" in bottom and "P Patch: all" in bottom  # a comparison: patch filter too
    lines = frame.splitlines()
    assert lines.index(bottom) < next(i for i, line in enumerate(lines) if "Location" in line)


def test_search_filters_live_and_letters_are_text_while_typing():
    # "q" and "f" are search text while typing; Enter goes back to the list, Q then quits
    frames = _frames(["/", *"routes mutation", "enter", "q"])
    kept = frames[-1]
    assert "1/10" in kept and "/ routes mutation" in _bar(kept)[1] and "1 of 10" in _bar(kept)[0]
    assert "dispatch/routes.py:15" in kept and "dispatch/api.py" not in kept
    assert "X Clear filters" in kept
    assert "Esc Clear/Leave" in frames[-2]  # the hint while typing


def test_up_from_the_first_finding_selects_the_search_bar_and_down_leaves_it():
    frames = _frames(["down", "up", "up", *"api", "down", "q"])
    assert "Type to search" in frames[3] and "▏" in _bar(frames[3])[1]  # ↑ on the first row
    assert "5/10" in frames[-1] and "› ▲ MED" in frames[-1] and "▏" not in _bar(frames[-1])[1]


def test_cursor_editing_and_esc_clears_then_leaves():
    frames = _frames(["/", *"rotes", "left", "left", "left", "u", "esc", "esc", "q"])
    assert "/ rou▏tes" in _bar(frames[10])[1] and "3/10" in frames[10]  # typo fixed in the middle
    assert "10/10" in frames[-1] and "Press / or ↑" in _bar(frames[-1])[1]


def test_search_finds_a_finding_by_the_start_of_its_id():
    report = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))
    frames = _frames(["/", *report.findings[4].id[:6], "esc", "esc", "q"])
    assert "1/10" in frames[-3] and "10/10" in frames[-1]


def test_check_summary_counts_findings_and_filters_to_one_check():
    frames = _frames(["c", "down", "enter", "q"])  # the first check after "All checks"
    summary = next(f for f in frames if "Findings by check" in f)
    assert "All checks" in summary and "Duplication" in summary and "1 high · 1 medium" in summary
    chosen = frames[-1]
    assert "2/10" in chosen and "C Check: Duplication" in _bar(chosen)[2]


def test_file_source_and_patch_filters_combine():
    frames = _frames(["d", "down", "enter",    # the file with most findings: dispatch/api.py (4)
                      "s", "down", "enter",    # proven findings only
                      "p", "down", "enter",    # patch B
                      "q"])
    menu = next(f for f in frames if "Findings by file" in f)
    assert "dispatch/api.py        4   3 medium · 1 low" in menu
    bottom = _bar(frames[-1])[2]
    assert "D File: dispatch/api.py" in bottom and "S Source: Proven (mechanical)" in bottom
    assert "P Patch: B" in bottom and "2/10" in frames[-1]


def test_x_clears_every_view_filter():
    frames = _frames(["c", "down", "enter", "f", "down", "down", "down", "enter", "/", "a", "enter", "x", "q"])
    assert "Severity: high" in frames[-2] and "10/10" in frames[-1]
    assert "Check: all" in _bar(frames[-1])[2] and "Press / or ↑" in _bar(frames[-1])[1]


def test_search_bar_stays_on_screen_while_the_list_scrolls():
    frames = _frames(["end", "q"], height=12)  # 12 rows: the list must scroll
    assert "of 10" in frames[-1].splitlines()[0]  # the frame shows "x–y of 10": a scrolled list
    assert "No test executes" in frames[-1] or "argument defaults" in frames[-1]
    assert len(_bar(frames[-1])) == 3 and "Search" in _bar(frames[-1])[0]


def test_spamming_esc_or_enter_never_leaves_unsaved_results():
    # Esc asks; Esc or Enter on the prompt means "stay". Only ↓ then Enter leaves.
    result = []
    frames = _frames(["esc", "esc", "esc", "enter", "esc", "esc", "q", "esc", "q", "down", "enter"],
                     confirm_leave=True, result=result)
    assert result == [True]
    assert "Leave these results?" in frames[1] and "› Stay on the results" in frames[1]
    assert "Not saved" in frames[1]
    assert "Findings" in frames[2] and "Findings" in frames[4]  # stayed both times
    assert "Quit greenline?" in frames[-1] and "› Discard the results and quit" in frames[-1]


def test_confirmed_leave_goes_back_or_quits():
    back, quit_ui = [], []
    _frames(["esc", "down", "enter"], confirm_leave=True, result=back)
    _frames(["q", "down", "enter"], confirm_leave=True, result=quit_ui)
    assert back == [False] and quit_ui == [True]


def test_saved_reports_leave_without_asking():
    result = []
    frames = _frames(["esc"], result=result)
    assert result == [False] and not any("Leave these results?" in f for f in frames)
