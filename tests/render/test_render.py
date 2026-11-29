"""Render & snapshot tests at 80, 100, 120 columns, with/without color, and edge cases."""

from __future__ import annotations

import json
import os
from io import StringIO
from pathlib import Path

import jsonschema
import pytest
from rich.console import Console

from greenline.models import Report
from greenline.render import RenderOptions, apply_filters, render_md, render_text, to_sarif
from greenline.render.evidence import render_evidence_item

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
GOLDEN_DIR = Path(__file__).resolve().parent / "golden"

# Minimal official-compatible SARIF 2.1.0 structural schema for validation test
SARIF_210_SCHEMA = {
    "type": "object",
    "required": ["version", "runs"],
    "properties": {
        "$schema": {"type": "string"},
        "version": {"const": "2.1.0"},
        "runs": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["tool", "results"],
                "properties": {
                    "tool": {
                        "type": "object",
                        "required": ["driver"],
                        "properties": {
                            "driver": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "rules": {"type": "array"},
                                },
                            }
                        },
                    },
                    "results": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["ruleId", "level", "message", "locations"],
                            "properties": {
                                "ruleId": {"type": "string"},
                                "level": {"enum": ["none", "note", "warning", "error"]},
                                "message": {
                                    "type": "object",
                                    "required": ["text"],
                                    "properties": {"text": {"type": "string"}},
                                },
                                "locations": {
                                    "type": "array",
                                    "minItems": 1,
                                },
                            },
                        },
                    },
                },
            },
        },
    },
}


def _load(name: str) -> Report:
    return Report.model_validate_json((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _render_to_str(report: Report, *, width: int, no_color: bool = True, mode: str = "normal") -> str:
    console = Console(
        record=True,
        file=StringIO(),
        width=width,
        legacy_windows=False,  # Match the goldens' modern terminal, including its rounded borders.
        color_system=None if no_color else "truecolor",
        no_color=no_color,
    )
    render_text(report, console, RenderOptions(mode=mode, no_color=no_color))  # type: ignore[arg-type]
    return console.export_text()


@pytest.mark.parametrize(
    "fixture_name",
    [
        "mock_report.json",
        "mock_report_noexplain.json",
        "empty.json",
        "one_finding.json",
        "many_findings_200.json",
        "long_path.json",
        "non_ascii.json",
        "markup_injection.json",
        "long_diff_300.json",
    ],
)
def test_all_fixtures_validate_and_render_at_widths(fixture_name: str) -> None:
    report = _load(fixture_name)
    for width in (80, 100, 120):
        out_plain = _render_to_str(report, width=width, no_color=True)
        out_color = _render_to_str(report, width=width, no_color=False)
        assert out_plain.strip()
        assert out_color.strip()


@pytest.mark.parametrize("width", [80, 100, 120])
def test_snapshot_mock_report(width: int) -> None:
    report = _load("mock_report.json")
    actual = _render_to_str(report, width=width, no_color=True, mode="normal")
    golden = GOLDEN_DIR / f"mock_report_w{width}.txt"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        golden.write_text(actual, encoding="utf-8")
    assert golden.exists(), f"Missing golden snapshot {golden}"
    assert actual == golden.read_text(encoding="utf-8")


@pytest.mark.parametrize("width", [80, 100, 120])
def test_snapshot_empty_report(width: int) -> None:
    report = _load("empty.json")
    actual = _render_to_str(report, width=width, no_color=True, mode="normal")
    golden = GOLDEN_DIR / f"empty_w{width}.txt"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        golden.write_text(actual, encoding="utf-8")
    assert golden.exists(), f"Missing golden snapshot {golden}"
    assert actual == golden.read_text(encoding="utf-8")


def test_markup_injection_renders_literally() -> None:
    report = _load("markup_injection.json")
    out = _render_to_str(report, width=100, no_color=True, mode="verbose")
    assert "[bold red]fake[/]" in out
    assert "[link=https://evil.test]click[/link]" in out
    assert "[bold]evil[/]" in out
    assert "[red]tags[/red]" in out


def test_explain_present_vs_absent() -> None:
    with_exp = _load("mock_report.json")
    no_exp = _load("mock_report_noexplain.json")

    out_with = _render_to_str(with_exp, width=100, no_color=True, mode="verbose")
    out_without = _render_to_str(no_exp, width=100, no_color=True, mode="verbose")

    assert "AI explanation, not verified" in out_with
    assert "AI explanation, not verified" not in out_without


def test_llm_and_external_findings_clearly_labeled() -> None:
    report = _load("mock_report.json")
    out = _render_to_str(report, width=100, no_color=True, mode="verbose")
    assert "AI suggestion, not proven" in out
    assert "From Ruff (imported)" in out
    assert "not scored" in out
    assert "B006" in out


def test_partial_checks_footer() -> None:
    report = _load("mock_report.json")
    out = _render_to_str(report, width=100, no_color=True, mode="normal")
    assert "score from 6 of 7 checks" in out


def test_unknown_evidence_kind_fallback() -> None:
    items = render_evidence_item({"kind": "future_ast_proof", "score_delta": 12, "note": "[bold]ok[/]"})
    console = Console(record=True, file=StringIO(), width=100, color_system=None)
    for item in items:
        console.print(item)
    txt = console.export_text()
    assert "future_ast_proof" in txt
    assert "[bold]ok[/]" in txt


def test_markdown_stays_under_github_limit_on_200_findings() -> None:
    report = _load("many_findings_200.json")
    md = render_md(report, RenderOptions(mode="normal"))
    assert len(md) <= 65_000
    assert "omitted" in md


def test_sarif_export_validates_against_schema() -> None:
    report = _load("mock_report.json")
    sarif_doc = to_sarif(report)
    jsonschema.validate(instance=sarif_doc, schema=SARIF_210_SCHEMA)
    # External findings (Ruff B006) should not be re-exported as greenline results
    rule_ids = {r["ruleId"] for r in sarif_doc["runs"][0]["results"]}
    assert "B006" not in rule_ids
    assert any(r.startswith("greenline/") for r in rule_ids)


def test_filters_do_not_mutate_hash_or_scores() -> None:
    report = _load("mock_report.json")
    orig_hash = report.hash
    orig_scores = report.scores.copy()

    filtered = apply_filters(
        report,
        RenderOptions(min_severity="high", show_checks=["mutation"], top=1),
    )
    assert filtered.hash == orig_hash
    assert filtered.scores == orig_scores
    assert len(filtered.findings) == 1
    assert filtered.findings[0].severity == "high"
    assert filtered.findings[0].check == "mutation"


def test_reserved_path_characters_and_nested_markdown_fences_are_preserved():
    from greenline.models import RelatedEv

    report = _load("one_finding.json")
    peer = RelatedEv(file="dispatch/fee #2.py", lines=(3, 4))
    snippet = '"""Example:\n````python\nprint(1)\n````\n"""'
    finding = report.findings[0].model_copy(update={
        "file": "dispatch/fee #1.py", "snippet": snippet, "evidence": [peer], "why": "See [rates](notes.md) and *fees*",
    })
    report = report.model_copy(update={"findings": [finding]})
    result, = to_sarif(report)["runs"][0]["results"]
    assert result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "dispatch/fee%20%231.py"
    assert result["relatedLocations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "dispatch/fee%20%232.py"
    markdown = render_md(report, RenderOptions())
    assert f"`````python\n{snippet}\n`````" in markdown
    assert r"\[rates\](notes.md) and \*fees\*" in markdown
