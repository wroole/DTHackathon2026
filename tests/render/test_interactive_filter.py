"""The [f] filter in the full-screen list shows ONLY the chosen severity (not a minimum)."""
from io import StringIO
from pathlib import Path

from rich.console import Console

from greenline.models import Report
from greenline.render.filters import RenderOptions
from greenline.render.interactive import browse_report
from greenline.render.screen import Screen

MOCK = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"


def _frames(keys: list[str]) -> list[str]:
    console = Console(width=120, height=30, file=StringIO(), color_system=None, legacy_windows=False)
    frames: list[str] = []

    def draw(frame, *, region):
        with console.capture() as capture:
            console.print(frame)
        frames.append(capture.get())

    console.update_screen = draw
    events = iter(keys)
    browse_report(Screen(console, lambda timeout: next(events)), Report.model_validate_json(
        MOCK.read_text(encoding="utf-8")), RenderOptions())
    return frames


def test_filter_medium_then_low_then_all():
    # choices: all, low, medium, high; the cursor starts on the current value
    frames = _frames(["f", "down", "down", "enter",      # medium
                      "f", "up", "enter",                # low
                      "f", "up", "enter",                # all
                      "q"])
    lists = [f for f in frames if "/10" in f]
    medium, low, everything = lists[1], lists[2], lists[3]
    assert "5/10" in medium and "only medium" in medium
    assert "HIGH" not in medium and "LOW " not in medium
    assert "2/10" in low and "only low" in low
    assert "HIGH" not in low and "MED " not in low
    assert "10/10" in everything and "· only " not in everything


def test_findings_list_is_an_aligned_table():
    frames = _frames(["q"])
    lines = frames[0].splitlines()
    header = next(line for line in lines if "Sev" in line and "Location" in line and "Why" in line)
    rows = [line for line in lines if "HIGH" in line or "MED " in line or "LOW " in line]
    assert lines[0].startswith("╭") and lines[-1].startswith("╰")  # rounded frame
    where = header.index("Location")
    assert all(row[where - 1] == " " and row[where] != " " for row in rows)  # every location starts in its column
    assert "Duplication" in frames[0] and "No Coverage" in frames[0]  # readable check names, as in normal output


def test_search_filters_live_and_letters_are_text_while_typing():
    # "q" and "f" are part of the search text while typing; Enter keeps the search, Q then quits
    frames = _frames(["/", *"routes mutation", "enter", "q"])
    typed = frames[-1]  # after Enter: the search is kept
    assert "1/10" in typed and "search: routes mutation" in typed
    assert "dispatch/routes.py:15" in typed and "dispatch/api.py" not in typed
    assert "X Clear filters" in typed


def test_search_finds_a_finding_by_the_start_of_its_id_and_esc_clears_it():
    report = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))
    frames = _frames(["/", *report.findings[4].id[:6], "esc", "q"])
    assert "1/10" in frames[-3] and "10/10" in frames[-1] and "search:" not in frames[-1]


def test_check_summary_counts_findings_and_filters_to_one_check():
    frames = _frames(["c", "down", "enter", "q"])  # the first check after "All checks"
    summary = next(f for f in frames if "Findings by check" in f)
    assert "All checks" in summary and "10" in summary
    assert "Duplication" in summary and "1 high · 1 medium" in summary
    chosen = frames[-1]
    assert "2/10" in chosen and "only Duplication" in chosen and "Mutation" not in chosen.split("Why")[1]


def test_x_clears_every_view_filter():
    frames = _frames(["c", "down", "enter", "f", "down", "down", "down", "enter", "x", "q"])
    assert "only high" in frames[-2] and "10/10" in frames[-1]
    assert "only high" not in frames[-1] and "only Duplication" not in frames[-1]
