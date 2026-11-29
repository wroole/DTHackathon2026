"""Untrusted text (repo code, file names, test output, imported reports, AI text) can never drive the
terminal: escape codes inside it are printed as harmless spaces, greenline's own colors still work."""
from io import StringIO
from pathlib import Path

from greenline.models import Report
from greenline.render import RenderOptions, render_text
from greenline.render.style import SafeConsole

MOCK = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"


def test_escape_codes_in_findings_are_neutralized_in_terminal_output():
    report = Report.model_validate_json(MOCK.read_text(encoding="utf-8"))
    evil = report.findings[0].model_copy(update={"why": "clear\x1b[2J screen\x9b31m", "file": "a\x1b]0;x\x07.py"})
    report = report.model_copy(update={"findings": [evil]})
    out = StringIO()
    console = SafeConsole(file=out, force_terminal=True, color_system="standard",
                          legacy_windows=False, no_color=False)
    render_text(report, console, RenderOptions())
    text = out.getvalue()
    assert "\x1b[2J" not in text and "\x9b" not in text and "\x1b]0;" not in text
    assert "clear [2J screen" in text
    assert "\x1b[" in text  # greenline's own colors are still there
