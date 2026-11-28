"""High severity only for an observed disagreement on the same concrete input."""

from __future__ import annotations

import io
import json
import operator
import shutil
import tempfile
import tokenize
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING

from greenline.mutator.spans import SourceSpans
from .duplication import group_finding, location, patch_sources
from .scattering import RuleGroup, rule_groups

if TYPE_CHECKING:
    from greenline.models import Context, Finding


ORDERED_TESTS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


# This program is sent to Backend's runner. Even type-hint resolution and factory
# imports must happen there: either can execute code from the analyzed repository.
WORKER = '''
import copy
import dataclasses
import importlib
import inspect
import json
import os
import sys
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from typing import get_type_hints

def load(name):
    module, path = name.split(":", 1)
    obj = importlib.import_module(module)
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj

def plain(value):
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        return {"$float": repr(value)}
    if dataclasses.is_dataclass(value):
        return plain(dataclasses.asdict(value))
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: plain(item) for key, item in value.items()}
    if hasattr(value, "__dict__"):
        return plain(vars(value))
    raise ValueError("unsupported evidence type")

def with_boundary(obj, path, value):
    if not path:
        if type(obj) not in (int, float):
            raise ValueError("not a numeric field")
        return type(obj)(value)
    field, *rest = path
    old = obj[field] if isinstance(obj, dict) else getattr(obj, field)
    new = with_boundary(old, rest, value)
    if dataclasses.is_dataclass(obj):
        return dataclasses.replace(obj, **{field: new})
    obj = copy.deepcopy(obj)
    if isinstance(obj, dict):
        obj[field] = new
    else:
        setattr(obj, field, new)
    return obj

def argument_layout(func, names, reference_hints, hints):
    parameters = inspect.signature(func).parameters
    if len(parameters) != len(names):
        return None
    missing = [name for name in names if name not in parameters]
    if len(missing) > 1:
        return None  # More than one renamed input: we cannot tell which values correspond.
    positional = []
    keywords = {}
    for name, parameter in parameters.items():
        source_name = name if name in names else missing[0]
        if source_name in reference_hints and name in hints and reference_hints[source_name] != hints[name]:
            return None
        index = names.index(source_name)
        if parameter.kind == inspect.Parameter.KEYWORD_ONLY:
            keywords[name] = index
        elif parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            positional.append(index)
        else:
            return None
    return positional, keywords

def observe(config):
    sys.path.insert(0, str(Path.cwd()))
    if Path("src").is_dir():
        sys.path.insert(0, str(Path("src").resolve()))
    paths = {label: load(target) for label, target in config["entries"].items()}
    first = next(iter(paths.values()))
    names = list(inspect.signature(first).parameters)
    hints = get_type_hints(first)
    layouts = {}
    return_types = set()
    for label, func in paths.items():
        target_hints = hints if func is first else get_type_hints(func)
        layout = argument_layout(func, names, hints, target_hints)
        if layout is None:
            return []
        layouts[label] = layout
        if "return" in target_hints:
            return_types.add(target_hints["return"])
    if len(return_types) > 1 and not config["ordered"]:
        return []
    cases = []
    if names and all(name in hints for name in names):
        from hypothesis import Phase, given, seed, settings, strategies as st
        strategy = st.tuples(*(st.from_type(hints[name]) for name in names))
        @seed(config["seed"])
        @settings(max_examples=40, database=None, deadline=None, phases=[Phase.generate])
        @given(strategy)
        def collect(args):
            cases.append(args)
        collect()
    elif len(names) == 1 and Path("pyproject.toml").is_file():
        with Path("pyproject.toml").open("rb") as stream:
            sim = tomllib.load(stream).get("tool", {}).get("greenline", {}).get("sim", {})
        if sim.get("factory"):
            factory = load(sim["factory"])
            field = config["attribute"].split(".")[-1]
            kwargs = {field: config["bounds"][0]} if field in inspect.signature(factory).parameters else {}
            cases.append((factory(**kwargs),))
    if not cases:
        return []
    boundaries = []
    for value in config["bounds"]:
        for i, name in enumerate(names):
            path = config["attribute"].split(".") if config["attribute"] else []
            if path == [name] and type(cases[0][i]) in (int, float):
                path = []
            try:
                arg = with_boundary(cases[0][i], path, value)
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            args = list(cases[0])
            args[i] = arg
            boundaries.append((tuple(args), {"field": [name, *path], "value": value}))
            break
    seen = set()
    rows = []
    boundary_rows = []
    # Prefer the explicitly constructed input on a duplicate; emit controls last for stdout_tail.
    trials = boundaries + [(args, None) for args in cases]
    for args, boundary in trials[:50]:
        try:
            inputs = plain(dict(zip(names, args)))
            key = json.dumps(inputs, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            outputs = {}
            result_types = set()
            for label, func in paths.items():
                local = copy.deepcopy(args)
                positional, keywords = layouts[label]
                values = [local[index] for index in positional]
                kwargs = {name: local[index] for name, index in keywords.items()}
                result = func(*values, **kwargs)
                result_types.add(type(result))
                after = plain(dict(zip(names, local)))
                if result is None and after != inputs:
                    result = {"changed": {name: v for name, v in after.items() if inputs[name] != v}}
                outputs[label] = plain(result)
            record = {"input": inputs, "outputs": outputs}
            if len(return_types) > 1 or len(result_types) > 1:
                record["mixed_returns"] = True
            if boundary is not None:
                record["boundary"] = boundary
            row = json.dumps(record, sort_keys=True)
        except Exception:
            continue
        if boundary is None:
            rows.append(row)
        else:
            boundary_rows.append(row)
    return rows + boundary_rows
'''


def worker_script(group: RuleGroup, new_value: int, seed: int,
                  project_dir: Path | None = None) -> tuple[str, set[str]]:
    entries = {}
    for place in group.places:
        parts = list(Path(place.file).with_suffix("").parts)
        # With a project folder, the code runs from inside it, so module names start there
        # (fastapi_app/services/flow.py is imported as services.flow).
        if project_dir is not None and parts[:len(project_dir.parts)] == list(project_dir.parts):
            parts = parts[len(project_dir.parts):]
        if parts[:1] == ["src"]:
            parts = parts[1:]
        if parts[-1:] == ["__init__"]:
            parts = parts[:-1]
        if not parts or not all(part.isidentifier() for part in parts):
            return "", set()
        label = f"{place.file}:{place.function}"
        entries[label] = ".".join(parts) + ":" + place.function
    bounds = {value + offset for value in (group.value, new_value) for offset in (-1, 0, 1)}
    bounds.add((group.value + new_value) // 2)
    config = {
        "entries": entries,
        "attribute": group.attribute,
        "ordered": group.operator in ORDERED_TESTS,
        "bounds": sorted(bounds),
        "seed": seed,
    }
    script = WORKER + f'''
with open(os.devnull, "w") as sink, redirect_stdout(sink):
    rows = observe({config!r})
for row in rows:
    print("GREENLINE_SIM " + row)
'''
    return script, set(entries)


def canonical(value) -> str:
    # JSON distinguishes false from 0, unlike Python dict equality.
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def reject_float(text: str):
    raise ValueError("expected an integer or a tagged float")


def observations(run, labels: set[str]) -> dict:
    rows = {}
    if run.timed_out or run.returncode != 0:
        return rows
    for line in run.stdout_tail.splitlines():
        prefix = "GREENLINE_SIM "
        if not line.startswith(prefix):
            continue
        try:
            row = json.loads(line[len(prefix):], parse_float=reject_float, parse_constant=reject_float)
            if not isinstance(row, dict) or not isinstance(row.get("input"), dict):
                continue
            if not isinstance(row.get("outputs"), dict) or set(row["outputs"]) != labels:
                continue
            if type(row.get("mixed_returns", False)) is not bool:
                continue
            rows[canonical(row["input"])] = row
        except (ValueError, RecursionError):
            continue
    return rows


def first_disagreement(rows: dict, allowed: set[str]) -> dict | None:
    for key in sorted(allowed.intersection(rows)):
        row = rows[key]
        values = {canonical(value) for value in row["outputs"].values()}
        if len(values) > 1:
            return row
    return None


def boundary_series(rows: dict) -> dict:
    """Group actual inputs that differ only at the field varied by the runner."""
    series = {}
    for key, row in rows.items():
        boundary = row.get("boundary")
        if not isinstance(boundary, dict):
            continue
        field = boundary.get("field")
        value = boundary.get("value")
        if not isinstance(field, list) or not field or not all(isinstance(part, str) for part in field):
            continue
        if type(value) is not int:
            continue
        fixed = deepcopy(row["input"])
        parent = fixed
        for part in field[:-1]:
            parent = parent.get(part) if isinstance(parent, dict) else None
        if not isinstance(parent, dict) or field[-1] not in parent:
            continue
        actual = parent.pop(field[-1])
        if type(actual) is int and actual == value:
            kind = "int"
        elif isinstance(actual, dict) and set(actual) == {"$float"}:
            try:
                number = float(value)
            except OverflowError:
                continue
            if number != value or actual["$float"] != repr(number):
                continue
            kind = "float"
        else:
            continue
        context = (tuple(field), kind, canonical(fixed))
        series.setdefault(context, {})[value] = key
    return series


def controlled_disagreement(
    baseline: dict,
    observed: dict,
    target: str,
    group: RuleGroup,
    new_value: int,
) -> tuple[dict, str] | None:
    """Compare each endpoint to its own low/high outputs, never a label to a fee."""
    test = ORDERED_TESTS.get(group.operator)
    if test is None:
        return None
    old = group.value
    low, high = min(old, new_value) - 1, max(old, new_value) + 1
    old_side, new_side = (high, low) if old < new_value else (low, high)
    for (field, _, _), series in sorted(boundary_series(baseline).items()):
        if low not in series or high not in series:
            continue
        keys = [series[low], series[high]]
        if not all(k in observed for k in keys):
            continue
        if any(canonical(baseline[k]["outputs"]) != canonical(observed[k]["outputs"]) for k in keys):
            continue
        old_control = baseline[series[old_side]]["outputs"]
        new_control = baseline[series[new_side]]["outputs"]
        responsive = [p for p in old_control if canonical(old_control[p]) != canonical(new_control[p])]
        if target not in responsive or len(responsive) < 2:
            continue
        expected = dict(old_control)
        expected[target] = new_control[target]
        for value in sorted(series, key=lambda n: (abs(2 * n - old - new_value), n)):
            key = series[value]
            if key not in observed or test(value, old) == test(value, new_value):
                continue
            before = baseline[key]["outputs"]
            after = observed[key]["outputs"]
            if canonical(before) != canonical(old_control) or canonical(after) != canonical(expected):
                continue
            axis = ".".join(field)
            outputs = {}
            for path in sorted(before):
                controls = {}
                for side, n in (("low", low), ("high", high)):
                    control = baseline[series[n]]
                    controls[side] = {"input": control["input"], "output": control["outputs"][path]}
                outputs[path] = {"before": before[path], "after": after[path], "controls": controls}
            why = (
                f"{len(responsive)} paths distinguished {axis}={low} from {axis}={high}. "
                f"At {axis}={value}, only {target} switched from its {old_side} result to its {new_side} result."
            )
            return {"input": baseline[key]["input"], "outputs": outputs}, why
    return None


def ignored_files(directory: str, names: list[str]) -> list[str]:
    ignored = []
    for name in names:
        path = Path(directory, name)
        if name in (".git", ".venv", "__pycache__", ".pytest_cache") or name.startswith(".env"):
            ignored.append(name)
        elif path.is_symlink() or path.is_junction():
            ignored.append(name)
    return ignored


def simulate_patch(patch: str, worktree: Path, changed: dict, seed: int, run_python,
                   project_dir: Path | None = None) -> list[dict]:
    sources = patch_sources(worktree, changed)
    findings = []
    for group in rule_groups(sources, changed):
        if type(group.value) is not int:
            continue
        value = group.value
        new_value = value * 2 if abs(value) > 1 else value + 1
        script, labels = worker_script(group, new_value, seed, project_dir)
        if len(labels) < 2:
            continue
        place = next(p for p in group.places if any(p.span.line <= n <= p.span.end_line for n in changed[p.file]))
        if Path(tempfile.gettempdir()).resolve().is_relative_to(worktree.resolve()):
            raise ValueError("simulation scratch directory must be outside the worktree")
        with tempfile.TemporaryDirectory(prefix="greenline-sim-") as temp:
            base = Path(temp, "original")
            edited = Path(temp, "edited")
            shutil.copytree(worktree, base, ignore=ignored_files)
            baseline = observations(run_python(base / project_dir if project_dir else base, script, 10), labels)
            if not baseline:
                continue
            mixed = any(row.get("mixed_returns") for row in baseline.values())
            if mixed and group.operator not in ORDERED_TESTS:
                continue
            example = None if mixed else first_disagreement(baseline, set(baseline))
            reason = "Same input produced different answers."
            change = "No edit: original paths already disagree"
            if example is None:
                # Copy from the clean worktree: baseline imports may have side effects or create .pyc files.
                shutil.copytree(worktree, edited, ignore=ignored_files)
                path = edited / place.file
                if not path.is_file():
                    continue
                data = path.read_bytes()
                encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
                source = data.decode(encoding)
                if source != sources[place.file]:
                    continue
                spans = SourceSpans(source)
                result = spans.replace(place.literal_span, str(new_value))
                path.write_bytes(result.encode(encoding))
                observed = observations(run_python(edited / project_dir if project_dir else edited, script, 10),
                                        labels)
                target = f"{place.file}:{place.function}"
                if mixed:
                    proof = controlled_disagreement(baseline, observed, target, group, new_value)
                    if proof is not None:
                        example, reason = proof
                else:
                    # A different answer from an untouched path is not proof of this edit.
                    untouched = labels - {target}
                    comparable = set()
                    for key in baseline.keys() & observed.keys():
                        before = baseline[key]["outputs"]
                        after = observed[key]["outputs"]
                        if all(canonical(before[k]) == canonical(after[k]) for k in untouched):
                            comparable.add(key)
                    example = first_disagreement(observed, comparable)
                change = f"{value} -> {new_value} in {place.file}:{place.literal_span.line} only"
        if example is not None:
            locations = [location(p.file, p.span, p.snippet) for p in group.places]
            finding = group_finding("change_sim", patch, locations, f"{reason} {change}")
            finding["severity"] = "high"
            finding["evidence"].append({
                "kind": "counterexample",
                "change": change,
                "input": example["input"],
                "outputs": example["outputs"],
            })
            findings.append(finding)
    return sorted(findings, key=lambda f: (f["file"], f["lines"], f["id"]))


def detect(ctx: Context) -> list[Finding]:
    from greenline.models import Finding
    from greenline.runner import run_python

    findings = []
    for patch in sorted(ctx.patches, key=lambda p: p.name):
        items = simulate_patch(patch.name, patch.worktree, patch.changed, ctx.seed, run_python,
                               project_dir=ctx.project_dir)
        findings.extend(Finding(**item) for item in items)
    return findings
