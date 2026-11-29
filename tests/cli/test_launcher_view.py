"""From the start screen (plain `greenline`), the interactive (-i) view is an explicit choice."""
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from rich.console import Console

from greenline import cli, messages
from greenline.models import Report
from greenline.render.launcher import INTERACTIVE_VIEW, Setup
from greenline.render.screen import Screen

from cli.test_launcher import move  # arrow presses worked out from the menu's field list

MOCK = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"


def _run(keys: list[str]) -> list[str]:
    console = Console(width=110, height=24, file=StringIO(), color_system=None, legacy_windows=False)
    frames: list[str] = []

    def draw(frame, *, region):
        with console.capture() as capture:
            console.print(frame)
        frames.append(capture.get())

    console.update_screen = draw
    events = iter(keys)
    report = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))
    with patch("greenline.cli._analyze_request", return_value=report):  # no real analysis needed here
        cli._workspace(Screen(console, lambda timeout: next(events)))
    return frames


def test_interactive_is_the_default_view_and_opens_the_findings_list():
    assert Setup().view == INTERACTIVE_VIEW == "interactive (-i)"
    frames = _run(["r", "q"])  # run with the default settings, then quit from the findings list
    assert "Show results as" in frames[0] and "interactive (-i)" in frames[0]
    assert "Findings" in frames[-1] and "Location" in frames[-1]  # the same list `-i` opens


def test_the_view_field_explains_what_interactive_means():
    frames = _run(["end", *move("run", "view"), "q"])  # move to the "Show results as" field, then quit
    assert any(messages.LAUNCH_VIEW_HELP[:40] in frame for frame in frames)


def test_project_folder_field_is_sent_with_the_run():
    console = Console(width=110, height=24, file=StringIO(), color_system=None, legacy_windows=False)
    console.update_screen = lambda frame, *, region: None
    keys = iter([*move("repo", "project_dir"), " ", *"fastapi_app", "enter", "r", "q"])  # type the folder, run, quit
    report = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))
    with patch("greenline.cli._analyze_request", return_value=report) as analyze:
        cli._workspace(Screen(console, lambda timeout: next(keys)))
    assert analyze.call_args.args[0].project_dir == Path("fastapi_app")
    assert Setup().request().project_dir is None  # empty field = the whole repo
