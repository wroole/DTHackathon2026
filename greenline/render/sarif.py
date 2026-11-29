"""SARIF 2.1.0 exporter for greenline reports."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from greenline import messages
from greenline._compat import Finding, Report
from greenline.render.overview import has_measurements, incomplete, overview

SARIF_SCHEMA_URL = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"

_SEVERITY_TO_SARIF: dict[str, str] = {
    "high": "error",
    "medium": "warning",
    "low": "note",
}


def _build_rules(findings: list[Finding]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    rules: list[dict[str, Any]] = []
    for f in findings:
        rule_id = f"greenline/{f.check}"
        if rule_id in seen:
            continue
        seen.add(rule_id)
        label = messages.CHECK_LABELS.get(f.check, f.check)
        rules.append(
            {
                "id": rule_id,
                "name": label,
                "shortDescription": {"text": f"greenline {label} check"},
            }
        )
    return rules


def _related_locations(finding: Finding) -> list[dict[str, Any]]:
    related: list[dict[str, Any]] = []
    for idx, ev in enumerate(finding.evidence, start=1):
        kind = getattr(ev, "kind", None) or (ev.get("kind") if isinstance(ev, dict) else None)
        if kind != "related":
            continue
        r_file = getattr(ev, "file", None) or (ev.get("file") if isinstance(ev, dict) else "")
        r_lines = getattr(ev, "lines", None) or (ev.get("lines") if isinstance(ev, dict) else (1, 1))
        related.append(
            {
                "id": idx,
                "physicalLocation": {
                    "artifactLocation": {"uri": quote(str(r_file), safe="/")},
                    "region": {
                        "startLine": max(1, int(r_lines[0])),
                        "endLine": max(1, int(r_lines[1])),
                    },
                },
            }
        )
    return related


def to_sarif(report: Report) -> dict[str, Any]:
    """Convert greenline Report to a SARIF 2.1.0 JSON-serializable dict."""
    # Export greenline's own findings (do not re-export externally imported SARIF results).
    own_findings = [f for f in report.findings if f.source != "external"]

    results: list[dict[str, Any]] = []
    for f in own_findings:
        msg = f"[{f.patch}] {f.why}"
        if f.source == "llm":
            msg = f"({messages.AI_FINDING_BADGE}) {msg}"
        start_line = max(1, int(f.lines[0]))
        end_line = max(start_line, int(f.lines[1]))

        entry: dict[str, Any] = {
            "ruleId": f"greenline/{f.check}",
            "level": _SEVERITY_TO_SARIF.get(f.severity, "warning"),
            "message": {"text": msg},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": quote(f.file, safe="/")},
                        "region": {
                            "startLine": start_line,
                            "endLine": end_line,
                        },
                    }
                }
            ],
            "partialFingerprints": {"greenlineFindingId": f.id},
        }
        related = _related_locations(f)
        if related:
            entry["relatedLocations"] = related
        results.append(entry)

    document = {
        "$schema": SARIF_SCHEMA_URL,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "greenline",
                        "version": report.tool_version,
                        "informationUri": "https://github.com/wroole/DTHackathon2026",
                        "rules": _build_rules(own_findings),
                    }
                },
                "results": results,
            }
        ],
    }
    if report.meta.get("stub"):
        document["runs"][0]["properties"] = {"greenlinePreview": True}
    elif notice := messages.report_notice(report.meta):
        document["runs"][0]["properties"] = {"greenlineAnalysisNotice": notice}
    if has_measurements(report):
        summary = overview(report)
        properties = document["runs"][0].setdefault("properties", {})
        properties["greenlineComplete"] = not incomplete(report)
        properties["greenlineMeasurements"] = {"columns": summary.columns, "rows": summary.rows, "notes": summary.notes}
        properties["greenlineRevisions"] = {k: v for k, v in report.refs.items() if k != "base"}
    return document
