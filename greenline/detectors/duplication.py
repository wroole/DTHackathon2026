"""Maximal structural clones. Two locations are medium severity; three or more are high."""

from __future__ import annotations

import ast
import copy
import hashlib
import tokenize
from collections import defaultdict
from pathlib import Path

from greenline.models import Context, Finding
from greenline.mutator.arid import is_test_file
from greenline.mutator.spans import SourceSpans, Span, read_source
from greenline.report import finding_id


def patch_sources(worktree: Path, changed: dict[str, list[int]]) -> dict[str, str]:
    sources = {}
    for file in sorted(changed):
        if file.endswith(".py") and not is_test_file(file):
            try:
                sources[file] = read_source(worktree, file)
            except (OSError, ValueError, SyntaxError):
                continue
    return sources


def location(file: str, span: Span, snippet: str) -> dict:
    return {"file": file, "lines": (span.line, span.end_line), "snippet": snippet}


def group_finding(check: str, patch: str, places: list[dict], why: str) -> dict:
    anchor = places[0]
    return {
        **anchor,
        "id": finding_id(check, patch, anchor["file"], anchor["lines"], anchor["snippet"]),
        "check": check,
        "patch": patch,
        "severity": "high" if len(places) >= 3 else "medium",
        "source": "mechanical",
        "why": why,
        "evidence": [dict(place, kind="related") for place in places[1:]],
    }


def normalized_block(block: ast.AST) -> str:
    tree = copy.deepcopy(block)
    names = {}
    identifiers = [node for node in ast.walk(tree) if isinstance(node, (ast.Name, ast.arg))]
    for node in sorted(identifiers, key=lambda n: (n.lineno, n.col_offset)):
        name = node.id if isinstance(node, ast.Name) else node.arg
        replacement = names.setdefault(name, f"v{len(names)}")
        if isinstance(node, ast.Name):
            node.id = replacement
        else:
            node.arg = replacement
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            value_type = type(node.value).__name__
            if value_type in ("int", "float", "complex"):
                value_type = "NUM"
            node.value = value_type
            node.kind = None
    return ast.dump(tree, include_attributes=False)


def blocks(spans: SourceSpans):
    for node in ast.walk(spans.tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    body = body[1:]
            if not body:
                continue
            block = ast.Module(body=body, type_ignores=[])
            span = Span(*spans.node_span(body[0])[:2], *spans.node_span(body[-1])[2:])
        elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            block = node
            span = spans.node_span(node)
        elif isinstance(node, ast.Return) and isinstance(node.value, (ast.BoolOp, ast.Compare)):
            block = node
            span = spans.node_span(node)
        else:
            continue
        size = sum(1 for _ in ast.walk(block))
        if size >= 8 or span.end_line - span.line >= 2:
            yield block, span, size


def duplication_findings(patch: str, sources: dict[str, str], changed: dict) -> list[dict]:
    groups = defaultdict(list)
    for file in sorted(sources):
        if file not in changed or is_test_file(file):
            continue
        try:
            spans = SourceSpans(sources[file])
            for block, span, size in blocks(spans):
                key = hashlib.sha256(normalized_block(block).encode("utf-8")).hexdigest()
                groups[key].append((file, span, size, spans.text(span)))
        except (SyntaxError, ValueError, RecursionError, tokenize.TokenError):
            continue

    findings = []
    covered = defaultdict(list)
    # Consider large clones first. A cloned function body can contain several cloned ifs.
    keys = sorted(groups, key=lambda key: (-groups[key][0][2], key))
    for key in keys:
        if len(groups[key]) < 2:
            continue
        places = []
        touched = False
        for file, span, _, snippet in sorted(groups[key]):
            if any(outer[:2] <= span[:2] and span[2:] <= outer[2:] for outer in covered[file]):
                continue
            places.append((file, span, snippet))
            if any(span.line <= line <= span.end_line for line in changed[file]):
                touched = True
        if len(places) < 2 or not touched:
            continue
        locations = []
        for file, span, snippet in places:
            covered[file].append(span)
            locations.append(location(file, span, snippet))
        why = f"Same rule in {len(locations)} places"
        findings.append(group_finding("duplication", patch, locations, why))
    return sorted(findings, key=lambda f: (f["file"], f["lines"], f["id"]))


def detect_patches(ctx: Context, find) -> list[Finding]:
    findings = []
    for patch in sorted(ctx.patches, key=lambda p: p.name):
        sources = patch_sources(patch.worktree, patch.changed)
        for item in find(patch.name, sources, patch.changed):
            findings.append(Finding(**item))
    return findings


def detect(ctx: Context) -> list[Finding]:
    return detect_patches(ctx, duplication_findings)
