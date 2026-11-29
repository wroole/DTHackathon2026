"""The launcher and direct commands share one request, validation and rendering path."""

import os
import shutil
import subprocess
import sys
import sysconfig
from contextlib import nullcontext
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from rich.console import Console
from rich.text import Text
from typer.testing import CliRunner

from greenline import messages
from greenline.api import GreenlineError
from greenline.cli import app
from greenline.models import AnalysisRequest, Report
from greenline.render.interactive import page
from greenline.render.launcher import Setup, choose_run
from greenline.render.screen import Screen

runner = CliRunner()
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def keyboard(keys, *, width=100, height=24):
    console = Console(width=width, height=height, file=StringIO(), color_system=None, legacy_windows=False)
    frames = []
    def draw(frame, *, region):
        assert region == (0, 0, width - 1, height)
        with console.capture() as capture:
            console.print(frame)
        frames.append(capture.get())
    console.update_screen = draw
    events = iter(keys)
    return Screen(console, lambda timeout: next(events)), frames


def inside(line: str) -> str:
    """The text of one row of the full-screen frame, without the frame's side borders."""
    return line.strip().strip("│").strip()


def move(start: str, target: str, setup: Setup | None = None) -> list[str]:
    """Arrow presses from one start-menu field to another, worked out from the menu's own field list,
    so adding or removing a menu row never breaks a test that only wants to reach a field."""
    fields = (setup or Setup()).fields()
    steps = fields.index(target) - fields.index(start)
    return ["down"] * steps if steps > 0 else ["up"] * -steps


def launch(keys):
    screen, frames = keyboard(keys)
    with patch("greenline.cli._launcher_has_terminal", return_value=True), patch(
        "greenline.cli.open_screen", return_value=nullcontext(screen)
    ):
        result = runner.invoke(app, [], catch_exceptions=False)
    assert not result.output  # no prompts, progress or results outside the viewport
    return result.exit_code, frames


def test_arrows_configure_repo_and_flags_without_enter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / "repo with [brackets]"
    repo.mkdir()
    keys = ["right", "end", " ",                  # select directory without typing a path
            *move("repo", "action"), "right",    # compare
            *move("action", "checks", Setup(action="compare")), " ", "a", " ", "esc",  # mutation only
            *move("checks", "explain", Setup(action="compare")), "right",              # explain
            *move("explain", "seed", Setup(action="compare")), "right",                # seed 1
            *move("seed", "max_mutants", Setup(action="compare")), "right", "left",    # Max mutants: auto -> 60, then 59
            *move("max_mutants", "fail_above", Setup(action="compare")), "right", "r", # CI gate at 0 and run
            "right", "left", "esc", "down", "enter", "q"]  # detail, list, confirm leaving, settings, quit
    preview = Report.model_validate_json((FIXTURES / "mock_report.json").read_bytes())
    with patch("greenline.cli.analyze", return_value=preview) as analyze:
        code, frames = launch(keys)
    assert code == 1
    analyze.assert_called_once()
    assert analyze.call_args.args == (AnalysisRequest(repo=repo, base="", refs=["HEAD~1", "HEAD"], checks=["mutation"],
                                                     explain=True, seed=1, max_mutants=59),)
    assert callable(analyze.call_args.kwargs["on_progress"])
    assert "Workspace" in frames[0] and "Fixture preview" in frames[-4]  # before the two "Leave these results?" frames
    assert repo.name in frames[-1] and "[x]" in frames[-1]


def test_launcher_can_read_saved_report_in_place_without_analysis(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "-saved [report].json").write_bytes((FIXTURES / "mock_report_noexplain.json").read_bytes())
    with patch("greenline.cli.analyze", side_effect=AssertionError("show ran analysis")):
        code, frames = launch([*move("repo", "action"), "left",  # show a saved report
                               *move("action", "report_path", Setup(action="show")), "right", "end", " ",  # pick it
                               *move("report_path", "view", Setup(action="show")), "right", "right",  # view as json
                               "r", "pagedown", "q"])
    assert code == 0
    assert any("Fixture preview · json" in f and '"schema_version"' in f for f in frames)


def test_revision_error_is_correctable_in_same_screen(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    report = Report.model_validate_json((FIXTURES / "mock_report.json").read_bytes())
    with patch("greenline.cli.analyze", side_effect=[GreenlineError("bad_ref", {"ref": "HEAD"}), report]) as analyze:
        # "Ref to check" is the 4th field: -> switches it from the working tree to HEAD
        code, frames = launch([*move("repo", "ref"), "right", "r", "esc", " ", "clear", *"topic~37", "tab", "r", "q", "down", "enter"])
    assert code == 0 and analyze.call_count == 2
    assert analyze.call_args_list[0].args == (AnalysisRequest(repo=tmp_path, base="", refs=["HEAD"], max_mutants=0),)
    assert analyze.call_args_list[1].args[0].refs == ["topic~37"]
    assert any("could not be resolved" in frame for frame in frames)


def test_nothing_selected_does_not_fall_back_to_running_all_checks():
    with patch("greenline.cli.analyze") as analyze:
        code, frames = launch([*move("repo", "checks"), "right", "a", "esc", "r", "q", "down", "enter"])
    assert code == 0 and messages.LAUNCH_SELECT_CHECK in frames[-1]
    analyze.assert_not_called()


def test_display_filters_do_not_change_the_gate_or_the_request():
    report = Report.model_validate_json((FIXTURES / "mock_report.json").read_bytes())
    with patch("greenline.cli.analyze", return_value=report) as analyze:
        code, frames = launch(["end", *move("run", "display_opts"), "right",  # display options
                               "down", "left",                 # high severity
                               "down", "right", "a", "esc", "esc",  # hide all checks in the view only
                               *move("display_opts", "fail_above"), "right", "r", "q", "down", "enter"])  # gate at zero
    assert code == 1 and analyze.call_count == 1
    assert analyze.call_args.args[0].checks is None
    assert "No findings match" in frames[-3] and "Fixture preview" in frames[-3]  # before the quit prompt
    assert "Quit greenline?" in frames[-1]


@pytest.mark.parametrize("width", [80, 100, 120])
def test_detail_pager_keeps_long_evidence_in_the_viewport(width):
    screen, frames = keyboard(["end", "left"], width=width, height=8)
    payload = Text("\n".join(["first [bold]", *(["middle"] * 100), "last \x1b[2J"]))
    assert not page(screen, "Detail", "Fixture preview", lambda _: payload)
    first, last = (frame.splitlines() for frame in frames)
    assert len(first) == len(last) == 8
    # Inside the frame: subtitle, a rule, then the visible part of the content.
    assert [inside(line) for line in first[3:6]] == ["first [bold]", "middle", "middle"]
    assert [inside(line) for line in last[3:6]] == ["middle", "middle", "last  [2J"]
    assert messages.INTERACTIVE_DETAIL_HINT in first[-1] and messages.INTERACTIVE_DETAIL_HINT in last[-1]


def test_nonterminal_invocation_gives_direct_usage_without_reading_input():
    with patch("greenline.cli.open_screen", side_effect=AssertionError("opened a screen without a TTY")):
        result = runner.invoke(app, [])
        help_result = runner.invoke(app, ["--help"])
    assert result.exit_code == 2 and "greenline check --repo PATH" in result.stderr
    assert help_result.exit_code == 0 and "compare" in help_result.stdout


@pytest.mark.parametrize("width", [80, 100, 120])
def test_fixed_size_opening_frame_and_keyboard_focus(width):
    screen, frames = keyboard(["\x1b", "[", "B", "q"], width=width, height=12)
    assert not choose_run(screen, Setup(repo=Path("project")))
    first, second = (frame.splitlines() for frame in frames)
    assert len(first) == len(second) == 12
    assert "greenline · Workspace" in first[0] and "1–7 of 15" in first[0]  # title in the top border
    assert inside(first[1]) == messages.LAUNCH_READY
    assert inside(first[3]) == "› Repository          project"
    assert inside(first[4]) == "Project folder      whole repo"
    assert inside(second[4]) == "› Project folder      whole repo"  # the down arrow moved the focus
    assert messages.LAUNCH_HINT in first[-1] and messages.LAUNCH_HINT in second[-1]  # hint in the bottom border


def test_the_menu_keeps_its_old_fields_on_top_of_full_project_analysis():
    setup = Setup()
    default = setup.request()
    assert (default.refs, default.base, default.max_mutants) == ([], "", 0)  # working tree, auto budget
    screen, frames = keyboard([*move("repo", "ref"), "right", *move("ref", "action"), "right", "q"])  # HEAD, compare
    assert not choose_run(screen, setup)
    assert "Ref to check        working tree" in frames[0] and "Max mutants         auto" in frames[0]
    assert "Cache directory" in frames[0] and "Offline" not in frames[0]  # Offline mode was removed
    assert "Base ref" not in frames[0] and "Source " not in frames[0] and "Mutation budget" not in frames[0]
    assert any("Ref to check        HEAD" in f for f in frames)
    assert "First ref (A)" in frames[-1] and "Second ref (B)" in frames[-1]
    assert setup.request().refs == ["HEAD~1", "HEAD"]


def test_mutations_variants_is_the_only_added_form_control():
    setup = Setup(focus="mutation_generator")
    original_fields = ["repo", "project_dir", "action", "ref", "checks", "explain", "seed", "max_mutants",
                       "fail_above", "cache_dir", "sarif", "view", "display_opts", "run"]  # the restored menu
    assert [name for name in setup.fields() if name != "mutation_generator"] == original_fields
    screen, frames = keyboard([" ", "down", " ", "r"])
    assert choose_run(screen, setup)
    assert setup.request().mutation_generator == "llm" and not setup.request().explain
    assert any("Mutations variants" in frame and "LLM-generated" in frame for frame in frames)
    setup.checks = {"empty_tests"}
    assert "mutation_generator" not in setup.fields()


def test_custom_compare_refs_and_manual_budget_survive_switches():
    setup = Setup(action="compare", focus="ref_a")
    keys = [" ", "clear", *"release~125", "tab", *move("ref_a", "ref_b", Setup(action="compare")), " ", "clear", *"ab1cd23", "tab", "r"]
    assert choose_run(keyboard(keys)[0], setup)
    setup.focus = "max_mutants"
    assert choose_run(keyboard([" ", "tab", "r"])[0], setup)  # auto -> edit, prefilled with 60
    req = setup.request()
    assert (req.refs, req.base, req.max_mutants) == (["release~125", "ab1cd23"], "", 60)
    assert choose_run(keyboard(["delete", "r"])[0], setup)  # Delete: back to auto
    assert setup.request().max_mutants == 0 and setup.request().refs == ["release~125", "ab1cd23"]


def test_a_run_opens_the_findings_list_and_m_shows_the_measurements():
    # As before full-project analysis: the findings list opens first; M shows the measurement table.
    report = Report.model_validate_json((FIXTURES / "full_project/compare_partial.json").read_bytes())
    with patch("greenline.cli.analyze", return_value=report) as analyze:
        code, frames = launch([*move("repo", "action"), "right", "r", "right", "left", "m", "q", "down", "enter"])
    assert code == 2 and analyze.call_count == 1
    first_result = next(f for f in frames if "Location" in f)
    assert "Findings" in first_result and "M Measurements" in first_result
    assert any("svc/test_total.py:1" in f and "PgUp/PgDn" in f for f in frames)  # a finding's details
    assert "Project comparison" in frames[-3] and "Comparison incomplete" in frames[-3]  # before the quit prompt
    assert "Baseline (A)" in frames[-3] and "Candidate (B)" in frames[-3]


@pytest.mark.parametrize(("keys", "back"), [(["esc", "q"], True), (["q"], False)])
def test_slow_run_can_be_cancelled_and_joined_from_the_workspace(keys, back):
    joined = []

    def slow(request, on_progress):
        on_progress("mutation_budget:B:abcdef123456789", 4, 20)
        on_progress("mutation:B:abcdef123456789", 0, 4)
        assert on_progress.cancel_event.wait(5)
        joined.append(True)
        raise GreenlineError("cancelled")

    with patch("greenline.cli.analyze", side_effect=slow):
        code, frames = launch(["r", *keys])
    assert code == 2 and joined == [True]
    assert any("Running mutation tests · B (abcdef123456)" in f for f in frames)
    assert not any("Selected 4 mutants" in f for f in frames)  # the internal budget step is not shown
    assert ("Workspace" in frames[-1]) == back


def test_missing_repo_is_rejected_directly(tmp_path):
    with patch("greenline.cli.analyze") as analyze:
        result = runner.invoke(app, ["check", "--repo", str(tmp_path / "missing")])
    assert result.exit_code == 2 and "--repo" in result.stderr
    analyze.assert_not_called()


def test_installed_command_round_trips_unicode_report_outside_checkout(tmp_path):
    # Resolve this interpreter's entry point, not a stale copy elsewhere on PATH.
    executable = shutil.which("greenline", path=sysconfig.get_path("scripts"))
    assert executable, "Install greenline in the test environment first (INSTALL.md)."
    path = FIXTURES / "edge" / "non_ascii.json"
    original = Report.model_validate_json(path.read_bytes())
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    if sys.platform == "win32":
        env["PYTHONIOENCODING"] = "cp1252"
    result = subprocess.run(
        [executable, "show", str(path), "--format", "json"], cwd=tmp_path,
        env=env, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert Report.model_validate_json(result.stdout) == original


def test_a_long_error_is_shown_in_full_on_its_own_page(tmp_path, monkeypatch):
    # One settings line is far too short for errors like "tests fail on the unmutated code ...".
    monkeypatch.chdir(tmp_path)
    detail = {"patch": "head", "reason": "the test run was stopped early: a test file could not be "
              "imported, or the project's test setup stopped it on purpose", "failed": ["tests/test_x.py"],
              "summary": "1 error in 0.1s", "hint": "A module could not be imported.", "output_tail": "boom"}
    with patch("greenline.cli.analyze", side_effect=GreenlineError("tests_fail_on_base", detail)):
        code, frames = launch(["r", "esc", "q"])  # run, leave the error page, quit
    error_page = next(f for f in frames if messages.LAUNCH_ERROR_TITLE in f)
    flat = " ".join(error_page.split()).replace("│ ", "").replace(" │", "")
    assert "no minimum coverage is required" in flat  # the end of the long message is not cut off
    assert "tests/test_x.py" in flat and "A module could not be imported." in flat
    assert code == 2 and messages.LAUNCH_ERROR_NOTICE[:30] in frames[-1]  # back in the settings


@pytest.mark.parametrize("keys", [
    ["delete"],                         # Delete
    ["backspace"],                      # the key labelled Delete on Mac keyboards
    ["left"] * 5,                       # ← below 1 (5, 4, 3, 2, 1, auto)
    [" ", "clear", "tab"],              # an empty value when typing
    [" ", "clear", *"auto", "tab"],     # or "auto"
])
def test_max_mutants_can_go_back_to_auto(keys):
    setup = Setup(focus="max_mutants")
    assert choose_run(keyboard([" ", "clear", *"5", "tab", "r"])[0], setup)
    assert setup.request().max_mutants == 5
    screen, frames = keyboard([*keys, "r"])
    assert choose_run(screen, setup)
    assert setup.request().max_mutants == 0 and setup.display("max_mutants") == "auto"
    assert "Back to auto" in frames[0]  # the help names every way back


def test_max_mutants_arrows_leave_auto_at_the_last_number():
    setup = Setup(focus="max_mutants")
    assert choose_run(keyboard(["left", "r"])[0], setup)
    assert setup.request().max_mutants == 60


def test_coverage_step_says_what_it_is_waiting_for():
    def slow(request, on_progress):
        on_progress("coverage", 0, 1)
        assert on_progress.cancel_event.wait(5)
        raise GreenlineError("cancelled")

    with patch("greenline.cli.analyze", side_effect=slow):
        code, frames = launch(["r", "q"])
    assert any("Building line coverage map" in f and "pytest runs your test suite under coverage" in f
               for f in frames)
