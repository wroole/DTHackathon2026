"""The contract between Frontend, Backend and AI/ML. Only Backend edits this file.

Every change updates this file, fixtures/ and SCHEMA_VERSION together, plus a HANDOFF.md entry.
"""
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "4"
Severity = Literal["low", "medium", "high"]
Lines = tuple[int, int]                     # 1-based, inclusive, repo-relative file paths
CheckName = Literal["mutation", "duplication", "scattering", "change_sim",
                    "empty_tests", "crap", "no_coverage"]
ALL_CHECKS: tuple[CheckName, ...] = ("mutation", "duplication", "scattering", "change_sim",
                                     "empty_tests", "crap", "no_coverage")


# ---------- request (built by frontend cli.py) ----------
class AnalysisRequest(BaseModel):
    repo: Path
    base: str = "main"
    refs: list[str]                              # 1 ref = check, 2 refs = compare (A, B)
    checks: list[CheckName] | None = None        # None = ALL_CHECKS
    explain: bool = False                        # fill Finding.explanation everywhere
    mutation_generator: Literal["rule", "llm"] = "rule"  # v4: explicit, independent of explain
    seed: int = 0
    max_mutants: int = 60
    offline: bool = False                        # LLM from cache only
    cache_dir: Path | None = None                # None = get_app_dir("greenline")/<repo-id>/
    import_sarif: list[Path] = []                # external SARIF files to merge (source="external")
    project_dir: Path | None = None              # added in v2: folder inside the repo to run the tests from,
                                                 # for repos that hold several projects (None = repo root)


# ---------- evidence (tagged union) ----------
class CodeContext(BaseModel):                    # added in v3: the code around a flagged place
    start: int                                   # line number of lines[0] (1-based)
    lines: list[str]                             # a few lines before, the flagged lines, a few after


class RelatedEv(BaseModel):
    kind: Literal["related"] = "related"
    file: str
    lines: Lines
    snippet: str | None = None
    context: CodeContext | None = None           # added in v3


class MutantEv(BaseModel):
    kind: Literal["mutant"] = "mutant"
    mutant_id: str
    diff: str                                    # unified diff of one line/span
    status: Literal["survived", "killed", "timeout", "error"]
    operator: str                                # e.g. "ROR >->=", "llm"
    origin: Literal["rule", "llm"]
    tests: list[str]                             # pytest node ids that executed the line
    maybe_equivalent: bool = False


class CounterexampleEv(BaseModel):
    kind: Literal["counterexample"] = "counterexample"
    input: dict[str, Any]                        # JSON-safe input that makes paths disagree
    outputs: dict[str, Any]                      # "orders.py:create_order" -> "post"
    change: str                                  # e.g. "100 -> 200 in orders.py:2 only"


Evidence = Annotated[RelatedEv | MutantEv | CounterexampleEv, Field(discriminator="kind")]


class Explanation(BaseModel):                    # AI text, never proof; filled only when request.explain
    text: str
    model: str
    prompt_hash: str


# ---------- findings / report ----------
class Finding(BaseModel):
    id: str                                      # stable, see report.py
    patch: str                                   # "A", "B" or "head"
    check: CheckName | Literal["external"]       # "external" only for imported SARIF
    severity: Severity
    file: str
    lines: Lines
    why: str
    source: Literal["mechanical", "llm", "external"] = "mechanical"
    tool: str | None = None                      # external tool name (e.g. "ruff") when source == "external"
    rule_id: str | None = None                   # external rule id (e.g. "B006")
    snippet: str | None = None
    context: CodeContext | None = None           # added in v3: the flagged lines with code around them
    evidence: list[Evidence] = []
    explanation: Explanation | None = None       # NOT hashed


class ScorePart(BaseModel):
    check: CheckName
    points: int
    count: int
    note: str | None = None


class Score(BaseModel):
    total: int                                   # 0..100
    parts: list[ScorePart]


class Report(BaseModel):
    schema_version: str = SCHEMA_VERSION
    tool_version: str
    command: Literal["compare", "check"]
    request: AnalysisRequest                     # echo; repo/cache_dir stripped from the hashed part
    checks_run: list[CheckName]                  # what actually ran
    external_tools: list[str] = []               # tools whose SARIF was imported
    refs: dict[str, str]                         # {"base": sha, "A": sha, "B": sha}
    scores: dict[str, Score]                     # per patch, only from checks_run
    findings: list[Finding]                      # complete, sorted
    hash: str = ""                               # sha256 of the canonical hashed part
    meta: dict[str, Any] = {}                    # durations, host info, NOT hashed


# ---------- internal (engine <-> AI/ML), not rendered ----------
class PatchCtx(BaseModel):
    name: str
    ref: str
    worktree: Path
    changed: dict[str, list[int]]                # file -> changed line numbers (new side)


class Context(BaseModel):
    repo_root: Path
    base_ref: str
    patches: list[PatchCtx]
    coverage: dict[str, dict[str, dict[int, list[str]]]]   # patch -> file -> line -> test ids
    checks: list[CheckName]                      # resolved from request (never None here)
    seed: int
    mutation_generator: Literal["rule", "llm"] = "rule"
    offline: bool = False
    cache_dir: Path
    project_dir: Path | None = None              # added in v2: same folder, so mutants are tested where the tests run


class MutantSpec(BaseModel):                     # named *Spec* so it never clashes with MutantEv
    id: str
    patch: str
    file: str
    line: int
    col: int
    end_line: int
    end_col: int
    original: str
    replacement: str
    operator: str
    origin: Literal["rule", "llm"]


class MutantResult(BaseModel):
    spec: MutantSpec
    status: Literal["survived", "killed", "timeout", "error"]
    tests: list[str]


class VarianceReport(BaseModel):                 # output of `llm-variance`, built by AI/ML
    runs: int
    model: str
    verdicts: dict[str, int]                     # {"approve": 6, "reject": 4}
    our_hashes: list[str]                        # identical if we are deterministic
