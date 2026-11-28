"""Rules repeated across functions. Two places to edit are medium severity; three or more are high."""

from __future__ import annotations

import ast
import math
import tokenize
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from greenline.mutator.arid import is_arid, is_test_file, parent_map
from greenline.mutator.spans import SourceSpans, Span
from .duplication import detect_patches, group_finding, location

if TYPE_CHECKING:
    from greenline.models import Context, Finding


COMPARISONS = {
    ast.Lt: ("<", ">"), ast.LtE: ("<=", ">="), ast.Gt: (">", "<"), ast.GtE: (">=", "<="),
    ast.Eq: ("==", "=="), ast.NotEq: ("!=", "!="), ast.Is: ("is", "is"), ast.IsNot: ("is not", "is not"),
}


@dataclass(frozen=True)
class Occurrence:
    file: str
    function: str
    function_line: int
    span: Span
    literal_span: Span
    snippet: str


@dataclass
class RuleGroup:
    attribute: str
    operator: str
    value: int | float | bool | str
    places: list[Occurrence]


def attribute_chain(node: ast.expr) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join(reversed(parts)) if parts else node.id


def literal(node: ast.expr):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, str, float)):
        if not isinstance(node.value, float) or math.isfinite(node.value):
            return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        if isinstance(node.operand, ast.Constant) and type(node.operand.value) in (int, float):
            value = node.operand.value
            if not isinstance(value, float) or math.isfinite(value):
                return -value if isinstance(node.op, ast.USub) else value
    return None


def enclosing_function(node: ast.AST, parents: dict) -> tuple[str, int] | None:
    names = []
    line = None
    while node in parents:
        parent = parents[node]
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if line is None and node not in parent.body:
                return None  # Defaults, decorators and annotations aren't run on entry.
            if line is None:
                line = parent.lineno
            names.append(parent.name)
        elif isinstance(parent, ast.ClassDef):
            names.append(parent.name)
        node = parent
    if line is None:
        return None
    return ".".join(reversed(names)), line


def rule_atoms(spans: SourceSpans):
    parents = parent_map(spans.tree)
    used = set()
    for node in ast.walk(spans.tree):
        if not isinstance(node, ast.Compare) or is_arid(node, parents):
            continue
        owner = enclosing_function(node, parents)
        if owner is None:
            continue
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            if type(op) in COMPARISONS:
                for variable, constant, spelling in zip((left, right), (right, left), COMPARISONS[type(op)]):
                    chain = attribute_chain(variable)
                    value = literal(constant)
                    if chain and value is not None:
                        span = Span(*spans.node_span(left)[:2], *spans.node_span(right)[2:])
                        yield chain, spelling, value, owner, span, spans.node_span(constant)
                        used.add(constant)
            left = right

    for node in ast.walk(spans.tree):
        if not isinstance(node, (ast.Constant, ast.UnaryOp)) or node in used:
            continue
        parent = parents.get(node)
        if isinstance(parent, ast.UnaryOp) and literal(parent) is not None:
            continue
        value = literal(node)
        if value in (None, "", -1, 0, 1) or is_arid(node, parents):
            continue
        owner = enclosing_function(node, parents)
        if owner is not None:
            span = spans.node_span(node)
            yield "", "literal", value, owner, span, span


def rule_groups(sources: dict[str, str], changed: dict) -> list[RuleGroup]:
    groups = defaultdict(list)
    for file in sorted(sources):
        if file not in changed or is_test_file(file):
            continue
        try:
            spans = SourceSpans(sources[file])
            for attr, op, value, owner, span, target in rule_atoms(spans):
                key = (attr, op, type(value).__name__, value)
                groups[key].append(Occurrence(file, *owner, span, target, spans.text(span)))
        except (SyntaxError, ValueError, RecursionError, tokenize.TokenError):
            continue

    result = []
    for (attribute, operator, _, value), places in sorted(groups.items()):
        functions = {(p.file, p.function_line) for p in places}
        if len(functions) < 2:
            continue
        if not any(p.span.line <= line <= p.span.end_line for p in places for line in changed[p.file]):
            continue
        places.sort(key=lambda p: (p.file, p.span, p.function))
        result.append(RuleGroup(attribute, operator, value, places))
    return result


def scattering_findings(patch: str, sources: dict[str, str], changed: dict) -> list[dict]:
    findings = []
    for group in rule_groups(sources, changed):
        locations = [location(p.file, p.span, p.snippet) for p in group.places]
        rule = f"{group.attribute} {group.operator} {group.value!r}".strip()
        why = f"Places to edit to change this rule ({rule}) = {len(locations)}"
        findings.append(group_finding("scattering", patch, locations, why))
    return sorted(findings, key=lambda f: (f["file"], f["lines"], f["id"]))


def detect(ctx: Context) -> list[Finding]:
    return detect_patches(ctx, scattering_findings)
