"""Keyboard-operated settings for the no-argument terminal workspace."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from greenline import messages as m
from greenline.models import ALL_CHECKS, AnalysisRequest, CheckName, Severity
from greenline.render.filters import VALID_EVIDENCE_KINDS, RenderOptions
from greenline.render.picker import pick_path
from greenline.render.screen import Screen, move, tail


_VISIBLE = (*ALL_CHECKS, "external")
_EVIDENCE = tuple(sorted(VALID_EVIDENCE_KINDS))


# The same full-screen finding list that `greenline check ... -i` opens.
INTERACTIVE_VIEW = "interactive (-i)"


@dataclass
class Setup:
    repo: Path = field(default_factory=Path.cwd)
    project_dir: str = ""  # folder inside the repo that holds the Python project; empty = whole repo
    action: str = "check"
    report_path: Path = field(default_factory=lambda: Path("report.json"))
    ref: str = m.LAUNCH_WORKING_TREE  # or a branch/commit; the working tree is analyzed by default
    ref_a: str = "HEAD~1"
    ref_b: str = "HEAD"
    checks: set[CheckName] = field(default_factory=lambda: set(ALL_CHECKS))
    explain: bool = False
    mutation_generator: Literal["rule", "llm"] = "rule"
    seed: int = 0
    budget: str = m.BUDGET_AUTO
    max_mutants: int = 60
    fail_above: int | None = None
    cache_dir: Path | None = None
    sarif: list[Path] = field(default_factory=list)
    view: str = INTERACTIVE_VIEW
    mode: Literal["normal", "quiet", "verbose"] = "normal"
    severity: Severity | Literal["all"] = "all"
    visible: set[str] = field(default_factory=lambda: set(_VISIBLE))
    evidence: set[str] = field(default_factory=lambda: set(_EVIDENCE))
    top: int | None = None
    file_glob: str = ""
    finding_id: str = ""
    search: str = ""
    source: str = "all"
    no_color: bool = False
    focus: str = "repo"

    def request(self) -> AnalysisRequest:
        checks = [c for c in ALL_CHECKS if c in self.checks]
        refs = [self.ref_a, self.ref_b] if self.action == "compare" else (
            [] if self.ref == m.LAUNCH_WORKING_TREE else [self.ref])
        return AnalysisRequest(repo=self.repo, base="", refs=refs,
                               checks=None if len(checks) == len(ALL_CHECKS) else checks,
                               explain=self.explain, seed=self.seed,
                               mutation_generator=self.mutation_generator,
                               max_mutants=self.max_mutants if self.budget == m.BUDGET_MANUAL else 0,
                               cache_dir=self.cache_dir, import_sarif=self.sarif,
                               project_dir=Path(self.project_dir) if self.project_dir else None)

    def options(self) -> RenderOptions:
        return RenderOptions(mode=self.mode, min_severity=None if self.severity == "all" else self.severity,
                             show_checks=None if len(self.visible) == len(_VISIBLE) else sorted(self.visible),
                             only=None if len(self.evidence) == len(_EVIDENCE) else sorted(self.evidence),
                             top=self.top, file_glob=self.file_glob or None, finding_id=self.finding_id or None,
                             search=self.search or None,
                             source=None if self.source == "all" else self.source,
                             no_color=self.no_color)

    def fields(self) -> list[str]:
        if self.action == "show":
            return ["action", "report_path", "fail_above", "view", "display_opts", "run"]
        refs = ["ref_a", "ref_b"] if self.action == "compare" else ["ref"]
        variants = ["mutation_generator"] if "mutation" in self.checks else []
        return ["repo", "project_dir", "action", *refs, "checks", "explain", "seed", "max_mutants",
                "fail_above", "cache_dir", "sarif", *variants, "view", "display_opts", "run"]

    def display(self, name: str) -> str:
        if name == "max_mutants" and self.budget == m.BUDGET_AUTO:
            return m.LAUNCH_MUTANTS_AUTO
        if name == "mutation_generator":
            return m.MUTATION_VARIANT_LABELS[self.mutation_generator]
        if name == "run":
            return "[R]"
        if name in _MULTI:
            return f"{len(getattr(self, name))} / {len(_MULTI[name])}"
        if name == "display_opts":
            return self.mode
        if name == "sarif":
            return ", ".join(p.name for p in self.sarif) or m.LAUNCH_NONE
        if name == "project_dir":
            return self.project_dir or m.LAUNCH_WHOLE_REPO
        value = getattr(self, name)
        if isinstance(value, bool):
            return "[x]" if value else "[ ]"
        if value is None:
            return m.LAUNCH_OFF if name == "fail_above" else m.LAUNCH_DEFAULT
        return str(value) or m.LAUNCH_NONE


_LABELS = {"repo": m.LAUNCH_REPO, "action": m.LAUNCH_ACTION, "ref": m.LAUNCH_REF,
           "mutation_generator": m.MUTATION_VARIANTS,
           "ref_a": m.LAUNCH_REF_A, "ref_b": m.LAUNCH_REF_B, "checks": m.LAUNCH_CHECKS,
           "explain": m.LAUNCH_EXPLAIN, "seed": m.LAUNCH_SEED,
           "max_mutants": m.LAUNCH_MAX_MUTANTS, "fail_above": m.LAUNCH_GATE, "cache_dir": m.LAUNCH_CACHE,
           "sarif": m.LAUNCH_SARIF, "project_dir": m.LAUNCH_PROJECT_DIR, "view": m.LAUNCH_OUTPUT, "report_path": m.LAUNCH_REPORT, "run": m.LAUNCH_RUN,
           "display_opts": m.LAUNCH_DISPLAY, "mode": m.LAUNCH_MODE, "severity": m.INTERACTIVE_SEVERITY,
           "visible": m.LAUNCH_VISIBLE, "evidence": m.LAUNCH_EVIDENCE, "top": m.LAUNCH_TOP,
           "file_glob": m.LAUNCH_FILE, "finding_id": m.LAUNCH_FINDING, "search": m.LAUNCH_SEARCH, "source": m.LAUNCH_SOURCE, "no_color": m.LAUNCH_NO_COLOR}
_CHOICES = {"action": ("check", "compare", "show"), "view": (INTERACTIVE_VIEW, "text", "json", "md", "sarif"),
            "mutation_generator": ("rule", "llm"),
            "mode": ("normal", "quiet", "verbose"), "severity": ("all", "low", "medium", "high"),
            "source": ("all", "mechanical", "llm", "external")}
_MULTI = {"checks": ALL_CHECKS, "visible": _VISIBLE, "evidence": _EVIDENCE}
_BOUNDS = {"seed": (None, None), "max_mutants": (1, 1000), "fail_above": (0, 100), "top": (0, None)}
_PATHS = {"repo": (), "cache_dir": (), "report_path": (".json",), "sarif": (".sarif", ".json")}
_REFS = ("ref", "ref_a", "ref_b")
_HELP = {"repo": m.LAUNCH_READY, "action": m.LAUNCH_ACTION_HELP, "checks": m.LAUNCH_CHECK_HELP,
         "mutation_generator": m.MUTATION_VARIANTS_HELP,
         "explain": m.HELP_EXPLAIN, "view": m.LAUNCH_VIEW_HELP,
         "project_dir": m.LAUNCH_PROJECT_DIR_HELP,
         "display_opts": m.LAUNCH_DISPLAY_HELP, "report_path": m.LAUNCH_PICK_HINT,
         **dict.fromkeys(("cache_dir", "sarif"), m.LAUNCH_PICK_OPTION),
         **dict.fromkeys(_REFS, m.LAUNCH_REF_HINT), **dict.fromkeys(_BOUNDS, m.LAUNCH_OPTION_HINT),
         "ref": m.LAUNCH_CHECK_REF_HELP,
         "max_mutants": m.LAUNCH_MAX_MUTANTS_HELP}  # last: the generic number hint above must not hide it


def _toggle_many(screen: Screen, name: str, selected: set[str]) -> None:
    choices = _MULTI[name]
    index = 0
    while True:
        rows = [f"[{'x' if c in selected else ' '}]  {m.CHECK_LABELS.get(c, c)}" for c in choices]
        help_text = m.LAUNCH_CHECK_HELP if name == "checks" else m.LAUNCH_DISPLAY_HELP
        screen.draw(_LABELS[name], help_text, rows, m.LAUNCH_CHECK_HINT, focus=index)
        key = screen.key()
        if key in ("left", "esc", "q"):
            return
        if key in (" ", "enter", "right"):
            selected.symmetric_difference_update([choices[index]])
        elif key.lower() == "a":
            if len(selected) == len(choices):
                selected.clear()
            else:
                selected.update(choices)
        else:
            index = move(key, index, len(rows), screen.capacity)


def _number(screen: Screen, name: str, value: int | None, key: str) -> int | None:
    lo, hi = _BOUNDS[name]
    optional = name in ("fail_above", "top")
    if key in ("left", "right"):
        if value is None:
            return 0 if key == "right" else None
        n = value + (1 if key == "right" else -1)
        if optional and n < 0:
            return None
        n = max(lo, n) if lo is not None else n
        return min(hi, n) if hi is not None else n
    limits = "" if lo is None else f"{lo}+" if hi is None else f"{lo}–{hi}"
    text = screen.edit(_LABELS[name], "" if value is None else str(value), limits)
    if text is None:
        return value
    if not text and optional:
        return None
    n = int(text)
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise ValueError
    return n


def _change_budget(screen: Screen, setup: Setup, key: str) -> str:
    """Max mutants is auto or a fixed number, and every way of changing it can reach auto again:
    Delete/Backspace, ← below the lowest number, or an empty / "auto" value when typing."""
    lo, hi = _BOUNDS["max_mutants"]
    auto = setup.budget == m.BUDGET_AUTO
    if key == "delete":
        setup.budget = m.BUDGET_AUTO
    elif key in ("left", "right"):
        if auto:  # either arrow leaves auto at the last fixed number (60 at first)
            setup.budget = m.BUDGET_MANUAL
        elif key == "left" and setup.max_mutants <= lo:
            setup.budget = m.BUDGET_AUTO
        else:
            setup.max_mutants = max(lo, min(hi, setup.max_mutants + (1 if key == "right" else -1)))
    else:
        text = screen.edit(m.LAUNCH_MAX_MUTANTS, str(setup.max_mutants),
                           m.LAUNCH_MAX_MUTANTS_EDIT.format(lo=lo, hi=hi))
        if text is None:
            return ""
        text = text.strip()
        if not text or text.casefold() == m.LAUNCH_MUTANTS_AUTO:
            setup.budget = m.BUDGET_AUTO
            return ""
        try:
            n = int(text)
        except ValueError:
            return m.LAUNCH_VALUE_ERROR
        if not lo <= n <= hi:
            return m.LAUNCH_VALUE_ERROR
        setup.budget, setup.max_mutants = m.BUDGET_MANUAL, n
    return ""


def _change(screen: Screen, setup: Setup, name: str, key: str) -> str:
    label = _LABELS[name]
    value = getattr(setup, name)
    if name == "max_mutants":
        return _change_budget(screen, setup, key)
    if key == "delete":
        setattr(setup, name, getattr(Setup(), name))
    elif name in _REFS and key in ("left", "right"):
        first = (m.LAUNCH_WORKING_TREE,) if name == "ref" else ()
        refs = list(dict.fromkeys((*first, "HEAD", "HEAD~1", "main", "main~1", value)))
        setattr(setup, name, refs[(refs.index(value) + (1 if key == "right" else -1)) % len(refs)])
    elif name in _CHOICES:
        choices = _CHOICES[name]
        index = choices.index(value)
        if key in ("left", "right"):
            index = (index + (1 if key == "right" else -1)) % len(choices)
        else:
            labels = [m.MUTATION_VARIANT_LABELS[c] for c in choices] if name == "mutation_generator" else choices
            index = screen.select(label, _HELP.get(name, ""), labels, index)
        if index is not None:
            setattr(setup, name, choices[index])
    elif isinstance(value, bool):
        setattr(setup, name, not value)
    elif name in _BOUNDS:
        try:
            setattr(setup, name, _number(screen, name, value, key))
        except ValueError:
            return m.LAUNCH_VALUE_ERROR
    elif key != "left":
        if name in _PATHS:
            start = value if isinstance(value, Path) else setup.repo
            path = pick_path(screen, label, start, suffixes=_PATHS[name])
            if path is not None:
                if name == "sarif":
                    if path in setup.sarif:
                        setup.sarif.remove(path)
                    else:
                        setup.sarif.append(path)
                else:
                    setattr(setup, name, path)
        elif name in _MULTI:
            _toggle_many(screen, name, value)
        else:
            text = screen.edit(label, value, m.LAUNCH_REF_HINT if name in _REFS else "")
            if text is not None and (text.strip() or name not in _REFS):
                setattr(setup, name, text.strip())
    return ""


def _rows(screen: Screen, setup: Setup, fields: list[str]) -> list[str]:
    # 20 columns for the label and 2 for the › focus marker; long values keep their end visible
    return [f"{_LABELS[k]:<19} {tail(setup.display(k), screen.inner_width - 22)}" for k in fields]


def _display_options(screen: Screen, setup: Setup) -> None:
    fields = ["mode", "severity", "visible", "evidence", "top", "file_glob", "finding_id", "search", "source", "no_color"]
    index, notice = 0, ""
    while True:
        screen.set_no_color(setup.no_color)
        screen.draw(m.LAUNCH_DISPLAY, notice or m.LAUNCH_DISPLAY_HELP, _rows(screen, setup, fields),
                    m.LAUNCH_DISPLAY_HINT, focus=index)
        key = screen.key()
        if key in ("esc", "q"):
            return
        if key in ("left", "right", " ", "enter", "delete", "backspace"):
            notice = _change(screen, setup, fields[index], "delete" if key == "backspace" else key)
        else:
            index = move(key, index, len(fields), screen.capacity)


def choose_run(screen: Screen, setup: Setup, notice: str = "") -> bool:
    """Return on Run or Quit; all settings stay available when returning from a report."""
    while True:
        fields = setup.fields()
        name = setup.focus
        index = fields.index(name)
        screen.draw(m.LAUNCH_HEADER, notice or _HELP.get(name, m.LAUNCH_HINT), _rows(screen, setup, fields),
                    m.LAUNCH_HINT, focus=index)
        key = screen.key()
        if key.lower() in ("q", "esc"):
            return False
        if key.lower() == "r" or (name == "run" and key in (" ", "enter", "right")):
            if setup.action != "show" and not setup.checks:
                notice = m.LAUNCH_SELECT_CHECK
                setup.focus = "checks"
                continue
            return True
        if name == "display_opts" and key in ("right", " ", "enter"):
            _display_options(screen, setup)
            notice = ""
        elif name not in ("run", "display_opts") and key in ("left", "right", " ", "enter", "delete", "backspace"):
            # Backspace too: the key labelled Delete on Mac keyboards sends it
            notice = _change(screen, setup, name, "delete" if key == "backspace" else key)
        else:
            setup.focus = fields[move(key, index, len(fields), screen.capacity)]
