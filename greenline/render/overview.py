"""Display the recorded full-project measurements consistently in each report view."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from rich import box
from rich.console import Group
from rich.table import Table
from rich.text import Text

from greenline import messages as m
from greenline.models import Report
from greenline.render.screen import single_line


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def has_measurements(report: Report) -> bool:
    return isinstance(report.meta.get("analysis"), dict)


def incomplete(report: Report) -> bool:
    if not has_measurements(report):
        return False
    sides = ("A", "B") if report.command == "compare" else ("head",)
    return report.meta["analysis"].get("complete") is not True or any(s not in report.scores for s in sides)


def exit_code(report: Report, fail_above: int | None) -> int:
    if incomplete(report):
        return 2
    if fail_above is None:
        return 0
    if has_measurements(report):
        target = "B" if report.command == "compare" else "head"
        return int(report.scores[target].total > fail_above)
    return int(any(s.total > fail_above for s in report.scores.values()))  # legacy report gate


def _value(value: Any) -> str:
    return single_line(str(value)) if isinstance(value, (str, int)) and value != "" else m.NOT_AVAILABLE


def _short(ref: Any) -> str:
    return ref.removeprefix("worktree:")[:12] if isinstance(ref, str) and ref else m.NOT_AVAILABLE


def warnings(report: Report) -> list[str]:
    items = _dict(report.meta.get("analysis")).get("warnings")
    if not isinstance(items, list):
        return []
    return [m.REF_CLAMPED.format(side=_value(w.get("patch")), requested=_value(w.get("requested_ref")),
                steps=_value(w.get("available_first_parent_steps")), effective=_value(w.get("effective_ref")),
                sha=_value(_short(w.get("sha")))) for w in items if _dict(w).get("code") == "ref_depth_clamped"]


@dataclass
class Overview:
    columns: tuple[str, ...]
    rows: list[tuple[str, ...]]
    notes: list[str]

    def render(self) -> Group:
        table = Table(expand=True, show_edge=False, padding=(0, 1), box=box.SIMPLE_HEAD)
        for i, name in enumerate(self.columns):
            delta = len(self.columns) == 4 and i == 3
            table.add_column(Text(name), ratio=1 if i and not delta else None,
                             justify="right" if delta else "left", overflow="fold")
        for row in self.rows:
            table.add_row(*(Text(cell) for cell in row))
        return Group(*(Text(note, style="yellow") for note in self.notes), table)


def overview(report: Report) -> Overview:
    compare = report.command == "compare"
    names = ("A", "B") if compare else ("head",)
    measure, result, change = m.METRIC_COLUMNS
    columns = (measure, m.COLUMN_A, m.COLUMN_B, change) if compare else (measure, result)
    analysis = _dict(report.meta.get("analysis"))
    patches = [_dict(_dict(analysis.get("patches")).get(n)) for n in names]
    rows: list[tuple[str, ...]] = []
    notes = warnings(report)
    if analysis.get("same_revision") is True:
        notes.append(m.SAME_REVISION)

    def row(label, values, delta="—"):
        rows.append((label, *(_value(v) for v in values), *((delta,) if compare else ())))

    def numbers(label, values, suffix=""):
        delta = "—"
        if compare and not incomplete(report) and all(type(v) is int for v in values):
            delta = f"{values[1] - values[0]:+d}"
        row(label, [f"{v}{suffix}" if type(v) is int else None for v in values], delta)

    sources = [m.WORKING_TREE if p.get("source") == "working_tree" else _value(p.get("effective_ref")) for p in patches]
    row(m.LAUNCH_SOURCE, [f"{source} ({_short(report.refs.get(n))})" for n, source in zip(names, sources)])
    row(m.LAUNCH_PROJECT_DIR, [report.request.project_dir.as_posix() if report.request.project_dir else m.LAUNCH_WHOLE_REPO] * len(names))
    numbers(m.METRIC_LABELS["files"], [p.get("python_files") for p in patches])
    numbers(m.METRIC_LABELS["risk"], [report.scores[n].total if n in report.scores else None for n in names], "/100")
    tests = [_dict(p.get("tests")) for p in patches]
    row(m.METRIC_LABELS["tests"], [m.TEST_STATES.get(_value(t.get("status")), m.NOT_AVAILABLE) for t in tests])
    if any(t.get("status") != "not_requested" for t in tests):
        numbers(m.METRIC_LABELS["collected"], [t.get("collected") for t in tests])
        numbers(m.METRIC_LABELS["executed_tests"], [t.get("executed") for t in tests])
        coverage = []
        rates = []
        for p in patches:
            cov = _dict(p.get("coverage"))
            hit, total = cov.get("covered_statements"), cov.get("total_statements")
            rate = 100 * hit / total if type(total) is int and total > 0 and type(hit) is int and 0 <= hit <= total else None
            coverage.append(f"{hit}/{total} ({rate:.1f}%)" if rate is not None else
                            "0/0" if hit == total == 0 else None)
            rates.append(rate)
        delta = (f"{rates[1] - rates[0]:+.1f} pp" if compare and not incomplete(report)
                 and all(rate is not None for rate in rates) else "—")
        row(m.METRIC_LABELS["coverage"], coverage, delta)
    mutation = [_dict(p.get("mutation")) for p in patches]
    if report.request.checks is None or "mutation" in report.request.checks:
        row(m.LAUNCH_BUDGET, [f"{m.BUDGET_AUTO if s['mode'] == 'auto' else m.BUDGET_MANUAL}: {s['budget']}"
                              if s.get("mode") in ("auto", "manual") and type(s.get("budget")) is int else None for s in mutation])
        for key, label in m.MUTATION_METRICS.items():
            numbers(label, [s.get(key) for s in mutation])
    row(m.METRIC_LABELS["checks"], [(", ".join(map(str, p["checks_run"])) or m.LAUNCH_NONE)
                                    if isinstance(p.get("checks_run"), list) else None for p in patches])
    for name, p, t, stats in zip(names, patches, tests, mutation):
        if stats.get("small_sample") is True:
            notes.append(m.SMALL_SAMPLE.format(side=name))
        if stats.get("timeout") or stats.get("error"):
            notes.append(m.MUTATION_PARTIAL.format(side=name, timeout=_value(stats.get("timeout")),
                                                    error=_value(stats.get("error"))))
        reasons: dict[str, list[str]] = defaultdict(list)
        for check, reason in _dict(p.get("skipped_checks")).items():
            reasons[_value(reason)].append(_value(check))
        for reason, checks in reasons.items():
            notes.append(m.SKIPPED_REASON.format(side=name, checks=", ".join(checks), reason=m.SKIP_REASONS.get(reason, reason)))
        if t.get("hint") or t.get("reason"):
            notes.append(f"{name}: {_value(t.get('hint') or t.get('reason'))}")
    return Overview(columns, rows, notes)


def coverage_lines(report: Report) -> list[str]:
    """One line per analyzed version with the result of the coverage step (empty when not run)."""
    if not has_measurements(report):
        return []
    compare = report.command == "compare"
    patches = _dict(_dict(report.meta.get("analysis")).get("patches"))
    out = []
    for name in (("A", "B") if compare else ("head",)):
        p = _dict(patches.get(name))
        tests = _dict(p.get("tests"))
        status = tests.get("status")
        if status in (None, "not_requested"):
            continue
        cov = _dict(p.get("coverage"))
        hit, total = cov.get("covered_statements"), cov.get("total_statements")
        covered = (f"{hit}/{total} ({100 * hit / total:.1f}%)" if type(hit) is int and type(total) is int
                   and 0 <= hit <= total and total > 0 else m.NOT_AVAILABLE)
        executed = tests.get("executed")
        out.append(m.COVERAGE_LINE.format(side=f" ({name})" if compare else "",
                                          tests=m.TEST_STATES.get(_value(status), m.NOT_AVAILABLE),
                                          executed=executed if type(executed) is int else m.NOT_AVAILABLE,
                                          covered=covered))
    return out
