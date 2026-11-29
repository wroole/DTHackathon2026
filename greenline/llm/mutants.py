"""Perun proposes replacements for numbered, covered production-code targets only.

No model-supplied path or position is accepted. Compile checks never execute source;
only the normal mutation engine may run a validated proposal in a disposable copy.
"""
from __future__ import annotations

import ast
import hashlib
import random
from collections import defaultdict
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from greenline.errors import GreenlineError
from greenline.models import Context, MutantSpec
from greenline.mutator.arid import is_arid, is_test_file, parent_map
from greenline.mutator.equivalence import compiled_signature, is_viable
from greenline.mutator.operators import node_edits
from greenline.mutator.spans import SourceSpans, Span, read_source
from .client import JsonClient
from .perun import LLMError
from .prompts import data_prompt, redact, sensitive_file
from .scheduler import parallel_map

MUTATION_PROMPT_VERSION = "1"
TARGETS_PER_REQUEST = 24
MAX_REQUESTS = 8
_OPERATORS = ({">", ">=", "<", "<=", "==", "!="}, {"+", "-", "*", "/"}, {"and", "or"})


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1, max_length=64)
    replacement: str = Field(min_length=1, max_length=200)
    bug_description: str = Field(min_length=1, max_length=300)


class Proposals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposals: list[Proposal] = Field(max_length=48)


@dataclass(frozen=True)
class Target:
    id: str
    patch: str
    file: str
    span: Span
    original: str
    kind: str
    source: str
    context: str


def targets(ctx: Context) -> list[Target]:
    result = {}
    for patch in sorted(ctx.patches, key=lambda p: p.name):
        for file in sorted(patch.changed):
            if is_test_file(file) or sensitive_file(file) or not file.endswith(".py"):
                continue
            try:
                source = read_source(patch.worktree, file)
                spans = SourceSpans(source)
            except (OSError, ValueError, SyntaxError):
                continue
            parents = parent_map(spans.tree)
            covered = ctx.coverage.get(patch.name, {}).get(file, {})
            allowed = set(patch.changed[file])
            for node in ast.walk(spans.tree):
                if not isinstance(node, (ast.expr, ast.Return)) or is_arid(node, parents):
                    continue
                for span, _, _, _ in node_edits(spans, node, parents, False):
                    if span.line != span.end_line or span.line not in allowed or not covered.get(span.line):
                        continue
                    original = spans.text(span)
                    if not original or redact(original) != original or len(original) > 200:
                        continue
                    kind = "operator" if any(original in group for group in _OPERATORS) else (
                        "literal" if isinstance(node, ast.Constant) else "expression")
                    # Whole returns must not delete a logging/annotation/arid expression.
                    if isinstance(node, ast.Return) and any(is_arid(n, parents) for n in ast.walk(node.value)
                                                            if isinstance(n, ast.expr)):
                        continue
                    parent = node
                    while parent in parents and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        parent = parents[parent]
                    first = max(1, getattr(parent, "lineno", span.line) - 1)
                    last = getattr(parent, "end_lineno", span.line + 3)
                    # Include the whole bounded function, never a truncated target. Context is sanitized.
                    if last - first > 160:
                        first, last = max(1, span.line - 12), span.line + 12
                    context = redact("\n".join(source.splitlines()[first - 1:last]))
                    key = repr((patch.name, file, hashlib.sha256(source.encode()).hexdigest(), span, kind))
                    target_id = hashlib.sha256(key.encode()).hexdigest()[:24]
                    result[target_id] = Target(target_id, patch.name, file, span, original, kind, source, context)
    return sorted(result.values(), key=lambda t: (t.file, t.span, t.id))


def compatible(target: Target, replacement: str) -> bool:
    if "\n" in replacement or "\r" in replacement or ";" in replacement or "#" in replacement:
        return False
    if target.kind == "operator":
        return any(target.original in group and replacement in group for group in _OPERATORS)
    try:
        old = ast.parse(target.original, mode="eval").body
        new = ast.parse(replacement, mode="eval").body
    except (SyntaxError, ValueError):
        return False
    if target.kind == "literal":
        # Numeric sign changes are allowed; no calls, strings with embedded code or names.
        def literal(node):
            if isinstance(node, ast.Constant):
                return type(node.value)
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return literal(node.operand)
            return None
        return literal(old) is not None and literal(old) is literal(new)
    allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp, ast.BoolOp,
               ast.Compare, ast.operator, ast.unaryop, ast.boolop, ast.cmpop, ast.IfExp)
    names = {n.id for n in ast.walk(old) if isinstance(n, ast.Name)}
    return all(isinstance(n, allowed) and (not isinstance(n, ast.Name) or n.id in names)
               and (not isinstance(n, ast.Constant) or isinstance(n.value, (int, float, bool, type(None))))
               for n in ast.walk(new))


def validate_proposals(answer: dict, permitted: list[Target]) -> list[MutantSpec]:
    by_id = {target.id: target for target in permitted}
    accepted = {}
    for raw in answer["proposals"]:
        target = by_id.get(raw["target_id"])
        replacement = raw["replacement"].strip()
        if target is None or replacement == target.original or not compatible(target, replacement):
            continue
        spans = SourceSpans(target.source)
        if spans.text(target.span) != target.original:
            continue
        if not is_viable(spans.replace(target.span, replacement), compiled_signature(target.source)):
            continue
        key = (target.patch, target.file, target.span, replacement)
        mutant_id = hashlib.sha256(repr(key).encode()).hexdigest()[:16]
        accepted[key] = MutantSpec(id=mutant_id, patch=target.patch, file=target.file,
            **target.span._asdict(), original=target.original, replacement=replacement,
            operator="llm", origin="llm")
    # Stable per-line cap, independent of the order of proposals or network completion.
    counts = defaultdict(int)
    result = []
    for spec in sorted(accepted.values(), key=lambda s: (s.file, s.line, s.col, s.replacement, s.id)):
        key = spec.patch, spec.file, spec.line
        if counts[key] < 2:
            counts[key] += 1
            result.append(spec)
    return sorted(result, key=lambda s: s.id)


def generate(ctx: Context, seed: int, budget: int, on_progress=None,
             *, eligible: list[Target] | None = None, client: JsonClient | None = None) -> tuple[list[MutantSpec], dict]:
    eligible = targets(ctx) if eligible is None else eligible
    client = client or JsonClient(ctx.cache_dir, offline=ctx.offline)
    # Seed-rank functions/files in round-robin order before bounded prompt planning.
    groups = defaultdict(list)
    for target in eligible:
        groups[(target.file, target.context)].append(target)
    rng = random.Random(seed)
    keys = sorted(groups)
    rng.shuffle(keys)
    ordered = []
    while keys:
        for key in keys[:]:
            ordered.append(groups[key].pop(0))
            if not groups[key]:
                keys.remove(key)
    ordered = ordered[:min(MAX_REQUESTS * TARGETS_PER_REQUEST, max(budget * 2, budget))]
    chunks = [ordered[i:i + TARGETS_PER_REQUEST] for i in range(0, len(ordered), TARGETS_PER_REQUEST)]

    def propose(chunk):
        contexts = {}
        for target in chunk:
            context_id = hashlib.sha256(repr((target.file, target.context)).encode()).hexdigest()[:16]
            contexts[context_id] = {"file": target.file, "source": target.context}
        prompt = data_prompt(
            "Propose realistic subtle bugs, in English, only at the numbered targets. "
            "Return target_id, replacement and a short English bug_description. "
            "Keep the replacement compatible with its kind. No new calls, statements, paths or commands. "
            "Return at most two alternatives per target; omit unsuitable targets.",
            {"request_type": "mutation_proposals", "version": MUTATION_PROMPT_VERSION, "seed": seed,
             "budget": budget, "contexts": contexts,
             "targets": [{"target_id": t.id, "file": t.file, "line": t.span.line, "kind": t.kind,
                "original": t.original,
                "context_id": hashlib.sha256(repr((t.file, t.context)).encode()).hexdigest()[:16]} for t in chunk]})
        return validate_proposals(client.complete_json(prompt, Proposals), chunk)

    try:
        if on_progress:
            on_progress("candidates", 0, budget)
        completed = []
        ready_specs = {}

        def count_result(specs):
            ready_specs.update((s.id, s) for s in specs)
            per_line = defaultdict(int)
            for spec in ready_specs.values():
                per_line[(spec.file, spec.line)] += 1
            count = sum(min(2, n) for n in per_line.values())
            if on_progress:
                on_progress("candidates", min(budget, count), budget)

        # Completion order affects progress only, never selection.
        batches = parallel_map(chunks, propose, on_result=count_result)
        specs = sorted({s.id: s for batch in batches for s in batch}.values(), key=lambda s: s.id)
        per_line = defaultdict(int)
        for spec in specs:
            key = spec.file, spec.line
            if per_line[key] < 2:
                per_line[key] += 1
                completed.append(spec)
        if on_progress:
            on_progress("candidates", min(budget, len(completed)), budget)
    except LLMError as error:
        raise GreenlineError(error.code) from None
    return completed, {"generator": "llm", "model": client.model, "prompt_version": MUTATION_PROMPT_VERSION,
                       "eligible_targets": len(eligible), "requests": len(chunks),
                       "generation_shortfall": max(0, budget - len(completed)),
                       "generation_reason": "Not enough valid unique proposals within the request limit"
                                            if len(completed) < budget else None}
