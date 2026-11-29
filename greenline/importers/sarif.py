"""Import findings from other tools' SARIF 2.1.0 reports (Ruff, Semgrep, CodeQL, Sonar...).

Imported findings have source="external" and check="external". They are shown in their own group
and are never scored, so a noisy linter cannot move greenline's score. Only results on lines that
the patch changed are kept, so the report stays about this change.

The files come from outside greenline, so nothing in them is trusted: sizes are capped, every field
is checked, paths outside the repo are dropped, and a strange result is skipped and counted (in
report.meta["sarif"]) instead of stopping the run.
"""
import json
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from greenline.models import Context, Finding, RelatedEv
from greenline.report import finding_id

MAX_FILE_BYTES = 20 * 1024 * 1024
_SEVERITY = {"error": "high", "warning": "medium", "note": "low", "none": "low"}


MAX_TEXT = 2000  # characters kept from a message; tool and rule names are capped at 100


def _clean(value: str, limit: int, keep_newlines: bool = False) -> str:
    """Untrusted text, made safe to print: control characters (terminal escape codes such as ESC
    that could clear the screen or fake output) become spaces, and the length is capped."""
    safe = "".join(ch if ch.isprintable() or (keep_newlines and ch == "\n") else " " for ch in value)
    return safe[:limit].strip()


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _repo_path(uri: Any, roots: list[Path]) -> str | None:
    """A SARIF location as a repo-relative path, or None when it points outside the repo."""
    uri = _text(uri)
    if uri is None:
        return None
    if Path(uri).is_absolute():
        raw = uri
    else:
        parts = urlsplit(uri)
        if parts.scheme == "file":
            if parts.netloc not in ("", "localhost"):
                return None
            raw = url2pathname(parts.path)
        elif parts.scheme:
            return None
        else:
            raw = unquote(uri)
    path = PurePosixPath(raw.replace("\\", "/"))
    if Path(raw).is_absolute():
        for root in roots:
            try:
                path = PurePosixPath(Path(raw).resolve().relative_to(root).as_posix())
                break
            except ValueError:
                continue
        else:
            return None
    if not path.parts or ".." in path.parts:
        return None
    return path.as_posix().removeprefix("./")


def _lines(region: Any) -> tuple[int, int] | None:
    if not isinstance(region, dict):
        return None
    start = region.get("startLine")
    end = region.get("endLine", start)
    if not (isinstance(start, int) and isinstance(end, int)) or isinstance(start, bool) or start < 1:
        return None
    return start, max(start, end)


def _location(location: Any, roots: list[Path]) -> tuple[str, tuple[int, int]] | None:
    physical = location.get("physicalLocation") if isinstance(location, dict) else None
    if not isinstance(physical, dict):
        return None
    artifact = physical.get("artifactLocation")
    file = _repo_path(artifact.get("uri") if isinstance(artifact, dict) else None, roots)
    lines = _lines(physical.get("region"))
    return (file, lines) if file and lines else None


def _load(path: Path, counts: Counter) -> list[dict]:
    """The runs of one SARIF file, or [] (counted) if the file is unusable."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            counts["files_too_large"] += 1
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        counts["files_invalid"] += 1
        return []
    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        counts["files_invalid"] += 1
        return []
    return [run for run in runs if isinstance(run, dict)]


def _tool_name(run: dict) -> str:
    driver = run.get("tool", {}).get("driver", {}) if isinstance(run.get("tool"), dict) else {}
    name = _text(driver.get("name")) if isinstance(driver, dict) else None
    return _clean(name, 100) if name and _clean(name, 100) else "external"


def import_sarif(paths: list[Path], ctx: Context) -> tuple[list[Finding], list[str], dict[str, int]]:
    """Returns (findings, names of the tools that were imported, counters for report.meta)."""
    counts: Counter = Counter()
    roots = [ctx.repo_root.resolve(), *(p.worktree.resolve() for p in ctx.patches)]
    findings: dict[str, Finding] = {}
    tools: set[str] = set()
    for sarif_path in paths:
        for run in _load(sarif_path, counts):
            tool = _tool_name(run)
            tools.add(tool)
            results = run.get("results")
            for result in results if isinstance(results, list) else []:
                finding_list = _to_findings(result, tool, roots, ctx, counts)
                for f in finding_list:
                    findings.setdefault(f.id, f)  # the same result twice (e.g. two files) counts once
    counts["results_imported"] = len(findings)
    return list(findings.values()), sorted(tools), dict(sorted(counts.items()))


def _to_findings(result: Any, tool: str, roots: list[Path], ctx: Context,
                 counts: Counter) -> list[Finding]:
    if not isinstance(result, dict):
        counts["results_invalid"] += 1
        return []
    message = result.get("message")
    why = _text(message.get("text")) if isinstance(message, dict) else None
    why = _clean(why, MAX_TEXT, keep_newlines=True) or None if why else None
    locations = result.get("locations")
    where = _location(locations[0], roots) if isinstance(locations, list) and locations else None
    if why is None:
        counts["results_invalid"] += 1
        return []
    if where is None:  # no usable location, or one outside the repo
        counts["results_outside_repo"] += 1
        return []
    file, lines = where
    rule_id = _text(result.get("ruleId"))
    rule_id = _clean(rule_id, 100) or None if rule_id else None
    level = result.get("level") if result.get("level") in _SEVERITY else "warning"  # SARIF default
    related = []
    related_locations = result.get("relatedLocations")
    for loc in related_locations if isinstance(related_locations, list) else []:
        other = _location(loc, roots)
        if other:
            related.append(RelatedEv(file=other[0], lines=other[1]))
    out = []
    for patch in ctx.patches:  # keep it only where this patch changed those lines
        changed = set(patch.changed.get(file, []))
        if not changed & set(range(lines[0], lines[1] + 1)):
            continue
        out.append(Finding(
            id=finding_id("external", patch.name, file, lines, tool=tool, rule_id=rule_id or ""),
            patch=patch.name, check="external", severity=_SEVERITY[level], file=file, lines=lines,
            why=why, source="external", tool=tool, rule_id=rule_id, evidence=related))
    if not out:
        counts["results_outside_changes"] += 1
    return out
