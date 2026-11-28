"""Rule mutants on changed lines. Coverage and execution belong to the engine."""

from __future__ import annotations

import ast
import hashlib
import math
import random
import tokenize
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from .arid import is_arid, is_test_file, parent_map
from .equivalence import compiled_signature, is_viable, maybe_equivalent
from .spans import SourceSpans, Span, read_source

if TYPE_CHECKING:
    from greenline.models import Context, MutantSpec


RELATIONAL = {
    ast.Gt: (">", ">="), ast.GtE: (">=", ">"),
    ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"),
    ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="),
}
ARITHMETIC = {
    ast.Add: ("+", "-"), ast.Sub: ("-", "+"),
    ast.Mult: ("*", "/"), ast.Div: ("/", "*"),
}


def infix_edit(spans, left, right, spellings, operator, suspect=False):
    start = spans.node_span(left)[2:]
    end = spans.node_span(right)[:2]
    original, replacement = spellings
    span = spans.operator_between(original, start, end)
    if span is not None:
        yield span, replacement, operator, suspect


def node_edits(
    spans: SourceSpans,
    node: ast.AST,
    parents: dict[ast.AST, ast.AST],
    is_test: bool,
) -> Iterator[tuple[Span, str, str, bool]]:
    if isinstance(node, ast.Compare):
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            spellings = RELATIONAL.get(type(op))
            if spellings:
                yield from infix_edit(spans, left, right, spellings, "ROR", maybe_equivalent(node, parents))
            left = right
    elif isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
        yield from infix_edit(spans, node.left, node.right, ARITHMETIC[type(node.op)], "AOR")
    elif isinstance(node, ast.BoolOp):
        spellings = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
        for left, right in zip(node.values, node.values[1:]):
            yield from infix_edit(spans, left, right, spellings, "LCR")
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        start = spans.node_span(node)[:2]
        end = spans.node_span(node.operand)[:2]
        span = spans.operator_between("not", start, end)
        if span is not None:
            yield span, "", "LCR", False
    elif isinstance(node, ast.Constant):
        span = spans.node_span(node)
        if isinstance(node.value, bool):
            yield span, str(not node.value), "CRP", False
        elif isinstance(node.value, int):
            yield span, str(node.value + 1), "CRP", False
            yield span, str(node.value - 1), "CRP", False
        elif isinstance(node.value, float) and math.isfinite(node.value):
            for delta in (1, -1):
                value = node.value + delta
                if value != node.value and math.isfinite(value):
                    yield span, repr(value), "CRP", False
        elif node.value == "":
            yield span, '"x"', "CRP", False
    elif isinstance(node, (ast.Return, ast.Expr)) and node.value is not None:
        if isinstance(node, ast.Expr) and not isinstance(node.value, ast.Call):
            return
        expressions = (child for child in ast.walk(node.value) if isinstance(child, ast.expr))
        if any(is_arid(child, parents, is_test) for child in expressions):
            return
        if isinstance(node, ast.Return):
            yield spans.node_span(node.value), "None", "SDL", False
        else:
            yield spans.node_span(node), "pass", "SDL", False


def rule_mutations(
    source: str,
    changed_lines: set[int],
    seed: int = 0,
    file: str = "module.py",
) -> list[dict]:
    if not changed_lines:
        return []
    try:
        original_signature = compiled_signature(source)
        spans = SourceSpans(source)
    except (SyntaxError, ValueError, OverflowError, RecursionError, tokenize.TokenError):
        return []

    parents = parent_map(spans.tree)
    is_test = is_test_file(file)
    by_line = defaultdict(set)
    changed = sorted(changed_lines)
    for node in ast.walk(spans.tree):
        if not isinstance(node, (ast.expr, ast.Return, ast.Expr)):
            continue
        index = bisect_left(changed, node.lineno)
        if index == len(changed) or changed[index] > node.end_lineno or is_arid(node, parents, is_test):
            continue
        for span, replacement, operator, suspect in node_edits(spans, node, parents, is_test):
            # A broad statement edit must not remove another line or alter an unchanged line.
            if span.line == span.end_line and span.line in changed_lines:
                if spans.text(span) != replacement:
                    by_line[span.line].add((span, operator, replacement, suspect))

    rng = random.Random(seed)
    mutations = []
    for line in sorted(by_line):
        choices = sorted(by_line[line], key=lambda item: (item[0].col, item[1], item[2], item[0]))
        rng.shuffle(choices)
        kept = 0
        for span, operator, replacement, suspect in choices:
            if not is_viable(spans.replace(span, replacement), original_signature):
                continue
            mutation = dict(
                span._asdict(),
                original=spans.text(span),
                replacement=replacement,
                operator=operator,
            )
            if suspect:
                mutation["maybe_equivalent"] = True
            mutations.append(mutation)
            kept += 1
            if kept == 2:
                break
    return sorted(mutations, key=lambda m: (m["line"], m["col"], m["operator"], m["replacement"]))


def patch_specs(patch: str, worktree: Path, changed: dict[str, list[int]], seed: int) -> list[dict]:
    specs = []
    for file in sorted(changed):
        # Mutating a test's own code (its inputs or expected values) says nothing about how well the
        # project is tested, so test files are never mutated; the same rule the other checks use.
        if not file.endswith(".py") or not changed[file] or is_test_file(file):
            continue
        try:
            source = read_source(worktree, file)
        except (OSError, ValueError, SyntaxError):
            continue
        path = Path(file).as_posix()
        for edit in rule_mutations(source, set(changed[file]), seed, path):
            key = f"{patch}|{path}|{edit['line']}|{edit['col']}|{edit['operator']}|{edit['replacement']}"
            mutant_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
            specs.append(dict(edit, id=mutant_id, patch=patch, file=path, origin="rule"))
    return sorted(specs, key=lambda spec: spec["id"])


def generate(ctx: Context, seed: int) -> list[MutantSpec]:
    from greenline.models import MutantSpec

    mutants = []
    for patch in sorted(ctx.patches, key=lambda p: p.name):
        for spec in patch_specs(patch.name, patch.worktree, patch.changed, seed):
            if "maybe_equivalent" not in MutantSpec.model_fields:
                spec.pop("maybe_equivalent", None)  # Contract request #1.
            mutants.append(MutantSpec(**spec))
    return sorted(mutants, key=lambda spec: spec.id)
