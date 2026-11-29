# Backend agent guide

Guidelines for the LLM agent (and the human) who builds the greenline engine: everything that **runs** things.
Write your prompts from this file. Product and plan: [PLAN.md](PLAN.md), [PROJECT.md](PROJECT.md). Shared rules for all agents: [AGENTS.md](AGENTS.md).
The other two guides: [AIML_AGENT_GUIDE.md](AIML_AGENT_GUIDE.md) (what to check), [FRONTEND_AGENT_GUIDE.md](FRONTEND_AGENT_GUIDE.md) (what the human sees).

> **Status (2026-11-29):** most of the work this guide plans is done. See "Where the project stands" in [AGENTS.md](AGENTS.md) before starting anything.

### Full-project backend on `wroole` (in progress)

For the current `check`/`compare` implementation, the following supersedes the historical diff/worktree sections below. The models and JSON schema are still v2.

- New frontends send `base=""`, `refs=[]` for working files, `[ref]` for a revision, `[A, B]` for a comparison. `max_mutants=0` is Auto; manual `1..1000` includes a literal `60`. Never look up `main` as a prerequisite. Legacy callers that send a nonempty base, explicit refs and a manual limit get typed errors on an unavailable baseline or a clamped revision: old renderers cannot display the new warnings/partial result. `llm-variance` retains its actual diff base.
- `snapshots.py` copies regular Git-listed files, including non-Python test data. Working files come from disk, revisions from raw Git blobs. No index/worktree registration, checkout filters or export-ignore. `project_dir` restricts both copied inputs and analysis. Links, junctions, submodules, environments, caches and recognized credential filenames are excluded. Filename filtering is not a general content-based secret scanner. A working snapshot is identified by the paths, executable bits and bytes actually copied.
- `Report.refs.base` is a compatibility alias of A/head. Read `meta.analysis.patches[side]` for source, requested/effective ref, scope, `checks_run`, `skipped_checks`, `complete`, `tests`, `coverage` and `mutation`. A side with no usable checks does not get a fabricated score. `coverage` counts statements **inside production functions** reached in a pytest context, not branch coverage. `tests.collected` is distinct from mutation `covering_tests`. A null measurement or an absent legacy key is unavailable. `analysis.warnings` contains structured first-parent depth substitutions; depths are local even in shallow clones.
- `engine.py` budgets already-covered candidates per version, with a common auto cap from the larger covering-test count. At most four independent test subprocesses run at once; `mutation.outcomes` records the actual sample and outcomes. Same-SHA sides share one measurement. No matching conclusion should infer a fix from a missing sample. New UI progress stages for a comparison are `stage:A:sha` / `stage:B:sha`; `mutation_budget` reports selected/limit. The combined `coverage` stage runs pytest once per distinct side. The existing callback may expose a `threading.Event` as `cancel_event`; setting it interrupts supervised tests and the mutation queue (`GreenlineError("cancelled")`).
- Windows starts a trusted, isolated interpreter in the interpreter directory, assigns it to a kill-on-close Job Object and only then releases the target. Limits: per-process CPU and memory; no per-file write limit. Linux/macOS use a process group and an isolated launcher that sets CPU/file-size limits before exec; address-space caps and parent `/proc` protection are Linux-only. Process lifetime management is not a filesystem/network sandbox; on POSIX a process that leaves the group is outside group cleanup.
- Examples for renderer work: `fixtures/full_project/check.json`, `fixtures/full_project/compare_partial.json`, plus the existing `fixtures/edge/empty.json` without rollout metadata. Regenerate via `python fixtures/build_fixtures.py`. Platform validation and outstanding work are recorded in `HANDOFF.md`.

## 0. Role and boundaries

Backend answers **"how to run"**. AI/ML answers **"what to check"**. The frontend answers **"how it looks"**.

**Backend owns:**
- `greenline/models.py`, the contract. Backend is its **only editor**, and every change is announced in `HANDOFF.md`.
- `fixtures/mock_report.json`, the mock built from the contract.
- `greenline/api.py`, **the single entry point the frontend calls:** `analyze(request, on_progress) -> Report`, plus `llm_variance(...)` and `bench(...)`. It wires all modules together.
- `greenline/git.py`: worktrees and diff parsing.
- `greenline/coverage_map.py`: which tests execute which line.
- `greenline/runner.py`: running untrusted code from the analyzed repo safely. AI/ML uses it too.
- `greenline/mutator/engine.py`: executing mutants that AI/ML generates.
- `greenline/detectors/empty_tests.py`, `greenline/detectors/crap.py`, `greenline/detectors/no_coverage.py`.
- `greenline/importers/sarif.py`: importing external SARIF reports (`--import-sarif`).
- `greenline/detectors/__init__.py`: the detector registry.
- `greenline/report.py`: building the `Report`, the hash, determinism.
- `pyproject.toml`, `Dockerfile`, `action.yml`, `.github/workflows/`.

**Backend does not touch:**
- `greenline/mutator/operators.py`, `arid.py`, `equivalence.py`, `greenline/detectors/duplication.py`, `scattering.py`, `change_sim.py`, `greenline/llm/`, `greenline/scoring.py`, `bench/`. These belong to AI/ML.
- `greenline/cli.py`, `greenline/render/`, `greenline/messages.py`, `demo-repo/`. These belong to the frontend. **The CLI is the frontend's:** it parses flags, builds `AnalysisRequest`, calls `api.analyze` once, renders, and sets exit codes.
- **Backend never prints and never trims.** It returns the **complete** `Report` (every finding, all evidence, every field), and the frontend decides what to show. Backend never imports `rich` or `render`.

---

## 1. Hour 0–1: write and freeze the contract (before any agent starts)

This is the one step agents can't do among themselves, because they don't talk to each other. The only shared truth is files. A human makes the decisions here. An agent may draft the code.

Deliverables, in this order:
1. `greenline/models.py` (pydantic v2), the shape below.
2. `fixtures/mock_report.json`: a realistic report with **every evidence kind**, one `source == "llm"` finding, `Finding.explanation` filled on every finding, and a partial `checks_run`. Add a second mock, `fixtures/mock_report_noexplain.json`, where every `explanation` is `None`. Generate it from the models, and validate it with `Report.model_validate_json` in a test.
3. `fixtures/edge/*.json`: empty report, 200 findings, a very long file path, non-ASCII text, text containing `[bold]` and `[/]`, a 300-line diff. The frontend guide asks for exactly these.
4. Function stubs for every interface in section 2, so all imports work from the first commit. **`api.analyze` is stubbed to return the mock report** (with or without explanations depending on `request.explain`), so the frontend can build the whole CLI against it from hour 1.
5. A `HANDOFF.md` entry that says "contract v1 frozen".

### 1.1 `greenline/models.py` (proposed v1; adjust, then freeze)

This matches what was agreed with the frontend:
- the frontend sends one `AnalysisRequest` and gets back the **complete** `Report`;
- `--checks` selects which checks **run**;
- `--explain` fills `Finding.explanation` on **every** finding;
- evidence is a **list of tagged items**, discriminated by `kind`.

If you are unsure about a field, add it as **optional now** instead of leaving it out. Adding optional fields later is safe, but renaming or removing fields is not.

```python
from pathlib import Path
from typing import Annotated, Any, Literal, Union
from pydantic import BaseModel, Field

SCHEMA_VERSION = "2"   # v2 added the optional project_dir fields below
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
    seed: int = 0
    max_mutants: int = 60
    offline: bool = False                        # LLM from cache only
    cache_dir: Path | None = None                # None = get_app_dir("greenline")/<repo-id>/
    import_sarif: list[Path] = []                # external SARIF files to merge (source="external")
    project_dir: Path | None = None              # v2: repo-relative folder the tests run from (None = repo root)

# ---------- evidence (tagged union) ----------
class RelatedEv(BaseModel):
    kind: Literal["related"] = "related"
    file: str
    lines: Lines
    snippet: str | None = None

class MutantEv(BaseModel):
    kind: Literal["mutant"] = "mutant"
    mutant_id: str
    diff: str                                   # unified diff of one line/span
    status: Literal["survived", "killed", "timeout", "error"]
    operator: str                               # e.g. "ROR >->=", "llm"
    origin: Literal["rule", "llm"]
    tests: list[str]                            # pytest node ids that executed the line
    maybe_equivalent: bool = False

class CounterexampleEv(BaseModel):
    kind: Literal["counterexample"] = "counterexample"
    input: dict[str, Any]                        # JSON-safe input that makes paths disagree
    outputs: dict[str, Any]                      # "orders.py:create_order" -> "post"
    change: str                                  # e.g. "100 -> 200 in orders.py:2 only"

Evidence = Annotated[Union[RelatedEv, MutantEv, CounterexampleEv],
                     Field(discriminator="kind")]

class Explanation(BaseModel):                    # AI text, never proof; filled only when request.explain
    text: str
    model: str
    prompt_hash: str

# ---------- findings / report ----------
class Finding(BaseModel):
    id: str                                      # stable, see report.py rules (section 5)
    patch: str                                   # "A", "B" or "head"
    check: CheckName | Literal["external"]     # "external" only for imported SARIF
    severity: Severity
    file: str
    lines: Lines
    why: str
    source: Literal["mechanical", "llm", "external"] = "mechanical"
    tool: str | None = None                      # external tool name (e.g. "ruff") when source == "external"
    rule_id: str | None = None                   # external rule id (e.g. "B006")
    snippet: str | None = None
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
    request: AnalysisRequest                     # echo; repo/cache_dir paths stripped from the hashed part
    checks_run: list[CheckName]                  # what actually ran
    external_tools: list[str] = []               # tools whose SARIF was imported
    refs: dict[str, str]                         # {"base": sha, "A": sha, "B": sha}
    scores: dict[str, Score]                     # per patch, only from checks_run
    findings: list[Finding]                      # complete, sorted, see section 5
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
    checks: list[CheckName]                       # resolved from request (never None here)
    seed: int
    offline: bool = False
    cache_dir: Path
    project_dir: Path | None = None              # v2: same folder, so mutants are tested where the tests run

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
```

### 1.2 Contract rules
- Only Backend edits `models.py`. Other agents write a request into `CONTRACT_REQUESTS.md` and keep working on mocks.
- Every change updates `models.py`, `fixtures/mock_report.json` and `SCHEMA_VERSION` together, followed by an entry in `HANDOFF.md` that says what changed and who must react.
- A test loads every fixture through `Report.model_validate_json`, so a schema change breaks tests loudly.

---

## 2. Interfaces (the only seams between the three parts)

```python
# Backend provides to the FRONTEND (greenline/api.py), the only calls cli.py makes
def analyze(request: AnalysisRequest,
            on_progress: Callable[[str, int, int], None] | None = None) -> Report
def llm_variance(request: AnalysisRequest, runs: int) -> VarianceReport       # thin wrapper over AI/ML
def bench(dataset_dir: Path, seed: int = 0) -> Any                            # thin wrapper over AI/ML (internal tool)

# Backend provides to AI/ML
def build_context(request: AnalysisRequest) -> ContextManager[Context]  # `with build_context(req) as ctx:`; removes worktrees on exit
def run_python(worktree: Path, code: str, timeout_s: float) -> RunResult      # runner.py, used by AI/ML change_sim
def run_tests(worktree: Path, test_ids: list[str], timeout_s: float) -> RunResult
def execute(specs: list[MutantSpec], ctx: Context,
            on_progress: Callable[[str, int, int], None] | None = None) -> list[MutantResult]
def results_to_findings(results: list[MutantResult], ctx: Context) -> list[Finding]
def build_report(ctx: Context, findings: list[Finding], command: str) -> Report

# AI/ML provides (Backend calls)
def generate(ctx: Context, seed: int) -> list[MutantSpec]                     # mutator/operators.py + llm/mutants.py
def detect(ctx: Context) -> list[Finding]                                     # each of duplication/scattering/change_sim
def score(findings: list[Finding], mutant_results: list[MutantResult]) -> Score   # scoring.py, per patch
def explain_findings(findings: list[Finding], ctx: Context) -> list[Finding]  # llm/explain.py, sets .explanation
def llm_variance(ctx: Context, runs: int) -> VarianceReport                   # llm/variance.py
```

Backend calls **nothing** from the frontend. The frontend calls `api.analyze` and renders the result itself.

Until a side is ready, the caller uses the stub, which returns `[]` or a fixed mock. Integration then replaces stubs one by one. Backend never waits.

### 2.1 What `analyze` does, in order
1. **Validate the request** (a trust boundary, since values come from CLI flags):
   - `repo` is a git repo;
   - every ref resolves through `rev-parse`;
   - `checks` are known names (pydantic already enforces it);
   - `max_mutants` is in a sane range;
   - `cache_dir` is resolved.

   On failure, raise a typed `GreenlineError(code, detail)`. The frontend maps `code` to a `messages.py` text and exit 2.
2. `build_context(request)`, with `on_progress("worktree", …)` and `on_progress("coverage", …)`. **Skip the coverage map** if none of `mutation`, `no_coverage`, `crap` is requested.
3. Run **only** `ctx.checks`:
   - `mutation` → AI/ML `generate` → `execute` → `results_to_findings`;
   - every other check → its `detect` from the registry.
4. `score` per patch, using only the findings and mutant results of `checks_run`.
5. If `request.explain`, call `explain_findings(findings, ctx)` with `on_progress("explain", …)`. If the API key is missing and `offline` is off, raise `GreenlineError("no_api_key")`. **Never** silently return a report without explanations when they were asked for.
6. **Import external SARIF** (`request.import_sarif`, section 6.1). The imported findings are added to `findings` with `source="external"`, and they are **not** passed to `score`.
7. `build_report(...)` sorts, hashes and returns the **complete** report.

---

## 3. Work that does not depend on anyone (hour 1–6)

### 3.1 Entry point (`api.py`) and errors
- `analyze` as described in 2.1. Start with the stub that returns the mock, then replace the steps one by one.
- **Errors:** one `GreenlineError(code: str, detail: dict)` type, with codes such as `not_git`, `bad_ref`, `tests_fail_on_base`, `no_coverage_data`, `no_api_key`, `network`, `empty_diff`, `timeout`. The frontend owns the texts in `messages.py` and the exit codes (`0` OK, `1` `--fail-above` exceeded, `2` tool error). `detail` never contains secrets or absolute internal paths.
- If none of the requested checks apply to the diff (e.g. no `.py` changes), return a valid empty report with a `meta` note. That is not an error.
- **Cache dir:** `request.cache_dir` or `get_app_dir("greenline")` from click, one subfolder per repo (keyed by the remote URL, or the root path if there is no remote). **The tool never writes into the analyzed repo and never runs `git commit`/`push`.**

### 3.2 Git (`git.py`)
- Validate every ref with `git rev-parse --verify <ref>^{commit}` before use. Bad ref → exit 2 with a clear message.
- Create one worktree per ref in a temp dir: `git worktree add --detach <tmp> <sha>`. Always clean up, even on Ctrl+C (`try/finally`, plus `git worktree prune`).
- Changed lines come from `git diff -U0 <base>...<ref>`. Parse the `@@ -a,b +c,d @@` hunks to get new-side line numbers per `.py` file. Skip deleted files. Count renames by their new path.
- **Always call `subprocess.run([...], shell=False)` with an argument list.** Refs and paths come from the user. Never format them into a shell string.

### 3.3 Runner (`runner.py`): untrusted code
The analyzed repo's tests are untrusted code. Every execution goes through here, including the AI/ML change simulation.
- `subprocess.run` with `timeout`, its own `cwd`, a clean env (no `PERUN_API_KEY` or other secrets passed to the child), and `stdin=DEVNULL`.
- Linux: `resource.setrlimit` in `preexec_fn` (CPU seconds, address space).
- In Docker mode, the whole tool runs with `--network none`, memory/CPU limits and read-only sources.
- A timeout kills the whole process group (`start_new_session=True` + `os.killpg`).
- Returns `RunResult(returncode, stdout_tail, stderr_tail, timed_out, duration)`. Truncate output, because huge logs must not blow up memory.

### 3.4 Coverage map (`coverage_map.py`)
- Per patch: `python -m pytest` under `coverage run --context=test` with `[run] dynamic_context = test_function`, then read it through the `coverage` API (`CoverageData.contexts_by_lineno`).
- Result: `file -> line -> [test node ids]`, only for changed files.
- **Sanity check first:** if the test suite fails on the unmutated patch, stop with exit 2 ("tests fail before mutation"). Mutation results are meaningless otherwise.

---

## 4. Mutation engine (`mutator/engine.py`, hour 6–9)

AI/ML generates `MutantSpec`s. Backend only executes them, and doesn't care whether they come from rules or from the LLM.

1. **Apply by position, not by `ast.unparse`:** replace the exact span `(line, col) .. (end_line, end_col)` in the file text. Assert that the text in the span equals `spec.original`, otherwise status `error` (stale spec). Line numbers in findings must stay correct.
2. **Isolation:** every worker gets its own copy of the patch worktree (copy once per worker, then restore the one mutated file after each mutant). Never mutate the shared worktree.
3. **Run only the covering tests:** `ctx.coverage[patch][file][line]`. If that list is empty, the mutant is not executed. That line is reported by `no_coverage` instead.
4. **Status:** any test fails → `killed`. All pass → `survived`. Timeout → `timeout`, which counts as caught. A crash of the runner itself → `error`.
5. **Parallelism:** `ProcessPoolExecutor(max_workers=os.cpu_count())`. Results are re-sorted by `spec.id` afterwards, so parallel order never leaks into the report.
6. **Progress:** call `on_progress("mutation", done, total)` after each mutant. The engine never imports `rich`, the frontend's CLI passes the callback in.
7. `results_to_findings`: one finding per `survived` mutant (check `mutation`, evidence `MutantEv`). `killed` ones show up only in score parts.
8. Mock first: until AI/ML's `generate` is real, use 3 hand-written `MutantSpec`s for `demo-repo/` patch B.

Time budget: about 1 s per mutant. Cap the total with a `--max-mutants` default of 60, and say so in `meta`.

---

## 5. Report, hash, determinism (`report.py`)

- **Sort findings** by `(patch, severity desc, file, lines, check, id)`, and sort evidence within a finding deterministically.
- **Finding id:** `f"{prefix}-{sha256(check|patch|file|start|end|normalized_snippet)[:8]}"`, with prefixes `dup`, `sca`, `sim`, `mut`, `emp`, `cpx`, `cov`. Because the id includes the code, it changes when the code changes. This matters for future "accept/notes" features.
- **Hash:** sha256 over canonical JSON (`model_dump(mode="json")`, `sort_keys=True`, `separators=(",", ":")`) of the report **without** `hash`, `meta`, every `Finding.explanation`, `request.explain`, and the absolute paths in `request` (`repo`, `cache_dir`). `request.checks` **is** hashed, because a different set of checks is a different result.
- **Nothing environment-specific in the hashed part:** no timestamps, absolute paths, durations or worker counts. Those go into `meta`.
- `score` comes from AI/ML's `scoring.py`. Until it's ready, use a placeholder (sum of severities, capped at 100) and say so in `HANDOFF.md`.
- **Test:** run `compare` twice on `demo-repo/` with the same seed and get identical hashes. Run it with `--explain` and the hash is still the same.

---

## 6. Simple detectors (hour 9–12)

All three implement `detect(ctx) -> list[Finding]` and are registered in `greenline/detectors/__init__.py`. The AI/ML detectors are registered there from day one, as stubs.

- **`empty_tests`** (AST over changed test files): a test function with no `assert` / `pytest.raises` / `self.assert*`, `assert True`, `assert x is not None` as the only check, `except: pass` or `except Exception: pass`, or a mock compared to itself.
- **`crap`**, the CRAP score (Change Risk Anti-Patterns, Savoia & Evans 2007), per **changed** function: `CRAP = CC² × (1 − cov)³ + CC`.
  - `CC` is the cyclomatic complexity (`radon.complexity.cc_visit`).
  - `cov` is the line coverage of that function, from the coverage map you already build. Branch coverage is better if cheap: `coverage run --branch`.
  - Threshold: `> 30` is medium and `> 60` is high, the conventional cut-offs. Put `CC`, `cov` and the score into `why`, e.g. "CRAP 52 (CC 7, coverage 20%)", plus the delta vs base when the function existed before.
  - This replaces the old "complexity" check. Complex code that **is** tested is fine. Complex **untested** code is the risk, which is exactly our thesis.
  - Needs the coverage map, so `crap` in `checks` also triggers the coverage run (see 2.1 step 2).
- **`no_coverage`**: changed lines that no test executes, grouped into ranges. Tests for one path but not the others is exactly the demo story.

---

### 6.1 SARIF importer (`importers/sarif.py`, ≈1–2 h)
The CodeRabbit idea: don't rewrite linters, collect their results. Any tool that emits SARIF 2.1.0 (Ruff with `--output-format sarif`, Semgrep with `--sarif`, Sonar exports, CodeQL) becomes part of our report.
- Input files are **untrusted** (a trust boundary). Cap the size (e.g. 20 MB), parse with `json`, and validate the needed fields with pydantic. Skip invalid results with a counter in `meta`, never crash.
- Map each `runs[].results[]` entry:
  - `tool.driver.name` → `Finding.tool`;
  - `ruleId` → `rule_id`;
  - `level` → severity (`error`→high, `warning`→medium, `note`/none→low);
  - `message.text` → `why`;
  - first `physicalLocation` → `file` + `lines`;
  - `relatedLocations` → `RelatedEv`.
- Paths: normalize to repo-relative. Drop results that point outside the repo (`..`, absolute paths elsewhere). Keep only results on files or lines **changed in the patch**, so it stays about this PR. Use `--import-sarif-all` later if needed.
- `check = "external"`. `Finding.check` is typed `CheckName | Literal["external"]`. `"external"` is **not** a valid `--checks` value, because imports are controlled only by `--import-sarif`.
- Finding id: `ext-<sha256(tool|rule_id|file|lines)[:8]>`. Sorted and hashed like every other finding. The input file hashes go into the hashed part, so a different SARIF input gives a different hash.
- Not scored: `score()` only sees our own findings, so a noisy linter can't move our score. The frontend shows them in their own group, "From Ruff (imported)".
- Test fixtures: one real Ruff SARIF and one Semgrep SARIF on `demo-repo/` in `fixtures/sarif/`, plus a broken or oversized file.

## 7. Delivery (hour 12–16)

- `pyproject.toml` with the entry point `greenline = greenline.cli:app`, and pinned dependency versions so results are reproducible.
- `Dockerfile`: slim Python image, non-root user, `ENTRYPOINT ["greenline"]`. Document `docker run --network none --memory 2g --cpus 2 -v $PWD:/repo:ro ...`. Because the repo is mounted read-only, the worktrees go to `/tmp`.
- `action.yml` (composite action): install, run `greenline check --format sarif > results.sarif` and `--format md`, upload with `github/codeql-action/upload-sarif` (check the current major version), and post the md as a PR comment. SARIF annotations are free on **public** repos only, so use a public demo repo.
- Test PR on the demo repo, with the screenshot for the slides.

---

## 8. Security rules (non-negotiable)

- Never use `shell=True`. Pass refs, paths and test ids as arguments only. Validate refs with `rev-parse`.
- The tested code and tests are untrusted. They go through `runner.py` only, with a timeout, no secrets in env, and `--network none` in Docker.
- Secrets come only from env (`PERUN_API_KEY`). Never print or log them, and never put them in the report or `meta`.
- Paths in the report are repo-relative. Reject anything outside the worktree (no `..`, no absolute paths from git output).
- Error messages contain no stack traces, internal paths or secrets unless `--debug` is set.
- `explain_findings` / LLM output never changes findings, severity, score or the exit code. Assert it in a test: `explain=True` and `explain=False` give the same hash and scores.

---

## 9. Integration checkpoints

| Hour | Checkpoint | With |
|---|---|---|
| 1 | Contract v1 frozen, mock JSON committed, stubs import, the `api.analyze` stub returns the mock | everyone |
| 6–9 | **First end-to-end mutation run:** AI/ML `generate` → `execute` → survived findings on `demo-repo/` | AI/ML |
| 9–12 | The frontend's `greenline compare` calls the real `api.analyze` with all checks (stubs allowed), and `--checks` really skips checks | everyone |
| 12–16 | Docker + Action on the test PR | frontend (md/sarif) |
| 21–24 | Final run in Docker, offline cache ready for the demo | everyone |

## 10. Rules to put into every prompt

- You own only the Backend files in section 0. Do not edit AI/ML or frontend files. Do not change `models.py` without updating the mock, `SCHEMA_VERSION` and `HANDOFF.md`.
- Never print, never trim, never import `rich`/`render`. `api.analyze` returns the complete `Report`. Do not edit `cli.py` (frontend).
- Use `subprocess` with an argument list, no `shell=True`. All untrusted code runs through `runner.py`.
- Nothing nondeterministic in the hashed part of `Report`.
- Every new function gets a pytest on `demo-repo/` fixtures. Run `pytest` before every commit.
- Commit with a trailer (`Agent: <tool>`, plus `Needs: aiml|frontend` when someone must react).

## 11. Done checklist

- [ ] `models.py` v1 frozen, and every fixture validates.
- [ ] `api.analyze(AnalysisRequest(refs=[A, B]))` on `demo-repo/` gives patch B a higher score than A.
- [ ] `checks=["duplication"]` runs only that check: no mutants, no coverage run, and `checks_run == ["duplication"]`.
- [ ] `explain=True` fills `explanation` on every finding. The hash and scores are identical to `explain=False`.
- [ ] Two runs with the same `--seed` give the same hash.
- [ ] Mutants run only on changed and covered lines, each in isolation, with timeouts. A hanging test is killed.
- [ ] A test that tries the network fails inside Docker `--network none`.
- [ ] A bad ref, a non-git folder, failing base tests and a missing API key with `explain` all raise `GreenlineError` with the right code. No stack trace reaches the user.
- [ ] No `shell=True` anywhere (`grep -rn "shell=True" greenline/` is empty).
- [ ] The Docker image runs `greenline --help`, and the Action posts SARIF + md on the test PR.
- [ ] Worktrees are cleaned up after a normal run and after Ctrl+C.
- [ ] `crap` flags the untested complex function in patch B and not the tested one.
- [ ] `--import-sarif ruff.sarif` adds external findings (only on changed lines). The score is unchanged, and a broken SARIF file gives a counter in `meta`, not a crash.
