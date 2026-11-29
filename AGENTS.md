# greenline: shared rules for every AI agent

greenline is a Python CLI that shows where a green CI lies about AI-generated code (duplicated rules, tests that catch nothing). Product: [PROJECT.md](PROJECT.md). Plan: [PLAN.md](PLAN.md).

> **This file wins.** If a role guide or PLAN.md disagrees with this file, follow this file and write the conflict to `HANDOFF.md`. Known outdated parts are listed at the bottom.

> **Approved next stage (2026-11-29, in progress):** the user approved the updated [PLAN.md](PLAN.md): full-project `check`, two-version `compare A B` with quality-change conclusions, automatic mutation budgets, matching CLI/full-screen UI updates, and native Windows/Linux/macOS support. These user-approved target semantics supersede older diff-only planning instructions. In `wroole`, both the CLI and full-screen workspace use the backend snapshot/measurement path. See [HANDOFF.md](HANDOFF.md) for request conventions, platform checks and pending cross-version finding matching and conclusions. Preserve the current models/JSON schema v2. All product messages must be English. Work in `wroole`; do not treat the plan as completed functionality.

## Before you start (every session)
1. `git pull`
2. Read the end of `HANDOFF.md` and `CONTRACT_REQUESTS.md`.
3. Run `git log --oneline -20` and `git log --grep="Needs: <your-role>"`.
4. Read your role guide, and work only inside your role.

## Architecture: one call in, full data out

```
user ──▶ Frontend CLI (typer)                         greenline/cli.py
           │  parses repo + flags into AnalysisRequest
           ▼
         Backend entry point                          greenline/api.py
           analyze(request, on_progress) -> Report
           │  runs ONLY the requested checks
           │  ├─ Backend: git, coverage, mutation engine, simple checks
           │  ├─ AI/ML:   mutant generation, smart checks, scoring
           │  └─ AI/ML:   if request.explain → Finding.explanation on EVERY finding
           ▼
         Report (complete pydantic objects, nothing trimmed)
           │
           ▼
         Frontend renders interactively + exports    greenline/render/
           (text / interactive view / json / md / sarif)
```

Rules of this architecture:
1. **Frontend makes exactly one call:** `api.analyze(request, on_progress)`, optionally with the live-explanation hooks `on_report`, `on_explained`, `explain_first` (below). It never calls detectors, the mutator, git or the LLM directly. The `llm-variance` and `bench` commands also go through `api.py` (`api.llm_variance(...)`, `api.bench(...)`).
2. **Check flags select what runs, not what is shown.** A check that is not requested is never executed, so it costs no time. The report lists `checks_run`, and the score is computed only from them.
3. **`--explain` is per finding.** When `request.explain` is true, AI/ML fills `Finding.explanation` on every finding before the report is returned. When it's false, the field is `None` and no LLM call happens.
   **Live explanations (full-screen view):** with `on_report`, `analyze` hands over the finished report *without* explanations as soon as the analysis is done, then keeps explaining in the same call (the project copies the prompts read from still exist), in display order, calling `on_explained(finding_id, explanation)` per answer; `explain_first()` returns ids to explain next (the card the user opened). The returned report is identical to a run without the hooks. The frontend runs this call in its worker thread and shows the list meanwhile (`render/live.py`); file formats and CI still wait for the complete report.
4. **Full data goes to the frontend.** `Report` contains every finding with all evidence and all fields. Backend never pre-formats, truncates or prints. The frontend decides what to show and how, interactively.
5. The same `Report` serializes to JSON (`report.model_dump_json()`), so `greenline show report.json` can re-render a saved run with no re-analysis.

## Contract (`greenline/models.py`)

The single source of truth. **Only Backend edits it.** Others request changes in `CONTRACT_REQUESTS.md` and keep working on `fixtures/mock_report.json`.

```python
CheckName = Literal["mutation", "duplication", "scattering", "change_sim",
                    "empty_tests", "crap", "no_coverage"]

class AnalysisRequest(BaseModel):          # built by Frontend, consumed by Backend
    repo: Path
    base: str = "main"                    # full-project frontends send ""; variance still uses its base
    refs: list[str]                        # [] = working tree, [ref] = commit, [A, B] = compare
    checks: list[CheckName] | None = None  # None = all checks
    explain: bool = False                  # adds Finding.explanation everywhere
    seed: int = 0
    max_mutants: int = 60                  # new CLI/UI send 0 for Auto; explicit 60 is manual
    cache_dir: Path | None = None          # None = app dir (get_app_dir("greenline"))
    import_sarif: list[Path] = []          # external SARIF reports (Ruff, Semgrep, Sonar…) to merge in
    project_dir: Path | None = None        # v2: folder inside the repo to run the tests from (repos with several projects)

class Explanation(BaseModel):              # AI text, never proof
    text: str
    model: str
    prompt_hash: str

class Finding(BaseModel):
    id: str                                # stable: hash of detector|patch|file|lines|code
    patch: str                             # "A" | "B" | "head"
    check: CheckName | Literal["external"]  # "external" = imported SARIF, not a --checks value
    severity: Literal["low", "medium", "high"]
    file: str                              # repo-relative
    lines: tuple[int, int]                 # 1-based, inclusive
    why: str
    source: Literal["mechanical", "llm", "external"]   # proven / suggested by AI / imported from another tool
    snippet: str | None = None
    context: CodeContext | None = None     # v3: the flagged lines plus a few around them {start, lines}; also on RelatedEv
    evidence: list[Evidence] = []          # tagged union on `kind`: related | mutant | counterexample
    explanation: Explanation | None = None # filled only when request.explain

class Report(BaseModel):
    schema_version: str
    tool_version: str
    request: AnalysisRequest               # echo of what was asked (paths made repo-relative)
    checks_run: list[CheckName]
    external_tools: list[str] = []         # names of tools whose SARIF was imported
    refs: dict[str, str]                   # {"base": sha, "A": sha, "B": sha}
    scores: dict[str, Score]               # per patch, only from checks_run
    findings: list[Finding]                # deterministic order
    hash: str                              # excludes every `explanation`, `meta`, `hash`
    meta: dict[str, Any] = {}              # durations etc., not hashed
```

The full `models.py` v1 (evidence kinds, `Score`/`ScorePart`, and the internal models `Context`, `MutantSpec`, `MutantResult`, `VarianceReport`) is in [BACKEND_AGENT_GUIDE.md](BACKEND_AGENT_GUIDE.md) §1.1.

Contract change process: update `models.py`, `fixtures/mock_report.json` and `SCHEMA_VERSION` in one commit, with the trailer `Contract-Change: <what>`, plus a `HANDOFF.md` entry that says who must react.

## Roles and ownership

| Role | Guide | Owns | Interface it provides |
|---|---|---|---|
| **Frontend (CLI UX/UI)** | [FRONTEND_AGENT_GUIDE.md](FRONTEND_AGENT_GUIDE.md) | `greenline/cli.py` (commands, flags, exit codes), `greenline/render/` (interactive view, text, md, sarif), `greenline/messages.py`, `bench/tasks.md`, `README.md`, `slides/` | the CLI itself: builds `AnalysisRequest`, calls `api.analyze`, renders `Report` |
| **Backend** | [BACKEND_AGENT_GUIDE.md](BACKEND_AGENT_GUIDE.md) | `greenline/models.py` (contract), `greenline/api.py`, `git.py`, `coverage_map.py`, `runner.py`, `mutator/engine.py`, `report.py`, `detectors/{empty_tests,crap,no_coverage,__init__}.py`, `importers/sarif.py`, `pyproject.toml`, `action.yml`, `.github/`, `fixtures/` | `analyze(request, on_progress) -> Report`, `llm_variance(...)`, `bench(...)` |
| **AI/ML** | [AIML_AGENT_GUIDE.md](AIML_AGENT_GUIDE.md) | `mutator/{operators,spans,arid,equivalence}.py`, `detectors/{duplication,scattering,change_sim}.py`, `llm/` (client, prompts, mutants, explain, variance), `scoring.py`, `bench/` (except `tasks.md`) | `generate(ctx, seed)`, `detect(ctx)`, `score(...)`, `explain_findings(findings, ctx) -> list[Finding]`, `llm_variance(...)` |

Do not edit files outside your role. If you need a change there, write it in `HANDOFF.md` with `Needs: <role>`.

### Who does what in one run
1. **Frontend:** parses `greenline check|compare <refs> --checks ... --explain ...` into an `AnalysisRequest` and validates the flags (unknown check name → exit 2 with a message).
2. **Backend:** validates the request (refs exist, repo is git, paths inside the repo), builds worktrees and the coverage map, then runs only the requested checks:
   - mutation → AI/ML `generate` → Backend `execute`;
   - `duplication` / `scattering` / `change_sim` → AI/ML detectors;
   - `empty_tests` / `crap` / `no_coverage` → Backend detectors;
   - every `--import-sarif` file → Backend importer → findings with `source="external"` (shown, **not scored**).
3. **AI/ML:** `score` per patch. If `explain`, then `explain_findings` adds `Finding.explanation` to each finding (cached, one call per finding or batched).
4. **Backend:** sorts, hashes and returns the complete `Report`.
5. **Frontend:** renders or exports the report. Incomplete full-project runs exit 2; completed runs gate head/B on `--fail-above` (exit 1 if exceeded). Saved legacy reports keep their original any-score gate.

### Progress
`on_progress(stage: str, done: int, total: int)` is passed in by the frontend. Backend calls it for stages like `worktree`, `coverage`, `mutation`, `checks` and `explain`. Backend never imports `rich`.

## Flags (frontend implements, backend honors through `AnalysisRequest`)
```text
greenline check [ref]                    [--checks mutation,duplication] [--explain] [--seed N]
greenline compare <ref_a> <ref_b> ... same flags
greenline show <report.json>             # re-render a saved Report, no analysis
greenline llm-variance <ref> --runs N
greenline bench <dir>
Common: --format text|json|md|sarif, --fail-above N, --cache-dir PATH, --max-mutants N,
        --import-sarif PATH (repeatable: merge findings from Ruff/Semgrep/Sonar/…),
        --project-dir PATH (repos with several projects: check the entire folder and run its tests there)
```
- Default `--checks` is all checks. `--explain` is off by default, because it needs `PERUN_API_KEY` (answers are cached, so a repeated run makes no new AI calls).
- Display options (filters, collapse/expand, verbosity) are frontend-only. They never change the request, the hash or the exit code.

## Agreed for later (not in v1, do not build yet)
- **`--suggest-tests` (Meta ACH idea):** for every survived mutant, an LLM writes a test that should kill it. greenline then verifies it mechanically: the test must pass on the original code and fail on the mutant. Only verified tests are shown. Owners: AI/ML (generation), Backend (verification through `runner`), Frontend (display). Start only after the core demo works and the team agrees in `HANDOFF.md`.

## Communication between agents (files only)
- **`HANDOFF.md`**: append-only log of what changed, what is broken, and who must react.
- **Commit trailers:** `Agent: <tool>`, `Needs: frontend|backend|aiml`, `Contract-Change: <what>|none`. Use conventional commits.
- **`CONTRACT_REQUESTS.md`**: requests for `models.py` changes.

## Git process
- **Local workflow for this checkout (user instruction):** use the existing `wroole` branch for code and documentation changes. Do not create temporary branches or additional worktrees unless the user explicitly requests them. This overrides the general branch-naming recommendation below for this checkout.
- Short branches named `ui/...`, `backend/...` or `aiml/...`, with small PRs merged into `main` several times per hour.
- `main` stays green: run `pytest` before every commit and every merge. Never force-push `main`.

## Hard rules for everyone
- **Determinism:** the same request gives the same `Report.hash`. Use seeded RNG and sorted outputs. LLM text reaches the report only through the cache, and it is excluded from the hash.
- **Untrusted code:** the analyzed repo's code and tests run only through `greenline/runner.py`. No `shell=True`, no `eval`/`exec`.
- **Untrusted text:** repo code and LLM output are untrusted. The frontend renders them as plain text (`rich.text.Text` / `escape`), never as markup.
- **Secrets:** `PERUN_API_KEY` comes from greenline's .env or environment. Never print, log, cache or put it in the report.
- **AI is advice:** `Finding.explanation` and LLM-suggested findings never change severity, score or exit code. The UI always labels them "AI, not verified".
- The tool never writes into the analyzed repo and never runs `git commit`/`push`.
- No new dependency without a `HANDOFF.md` entry.

## Stack and commands
Python 3.12, `typer` + `rich`, `pydantic` v2, `pytest`, `coverage`, `radon`, `hypothesis`, Perun via OpenAI SDK.
Install with `pip install -e ".[dev]"`. Test with `pytest`. Run `greenline check` (or `greenline compare <ref_a> <ref_b>`) inside any Python project with pytest tests.

## Tool notes
- **Codex:** reads this file automatically.
- **Claude Code:** reads `CLAUDE.md`, which imports this file.
- **Antigravity:** check in the first 10 minutes whether it picks up `AGENTS.md`. If it doesn't, add a workspace rule that says "Follow AGENTS.md and your role guide".
- **ChatGPT (chat):** no repo access. Paste this file, your role guide and the files you change, and bring the result back through a PR.

## Where the project stands (2026-11-29)
The guides below were written as plans; this is what exists now. If a guide says "stub" or "later"
for something listed here as done, this list is right.
- **Contract v4** (`SCHEMA_VERSION = "4"`): v1 plus the optional `AnalysisRequest.project_dir` and
  `Context.project_dir` (v2), the optional `context` (the code around a flagged place) on `Finding`
  and `RelatedEv` (v3), and **no `offline` flag** any more (v4: the Offline mode was removed). Saved
  v1–v3 reports still load; their old `offline` value is ignored.
- **Done:** the real `api.analyze` pipeline; git worktrees; coverage map with pytest test names; the
  safe test runner; the mutation engine; all seven checks (mutation, duplication, scattering,
  change_sim, empty_tests, crap, no_coverage); the real score; Perun explanations (`--explain`) and
  `llm-variance`; `--project-dir`; detailed errors when the tests fail before analysis; the CLI, the
  full-screen start screen and finding list, and all output formats.
- **Mutants** come only from fixed rules over the code's structure (`ast` + `tokenize`), never from an
  LLM yet, and test files are never mutated. One rule decides what a test file is:
  `greenline/mutator/arid.is_test_file`.
- **SARIF import** (`--import-sarif`): other tools' findings on changed lines, shown but never scored;
  skipped results are counted in `report.meta["sarif"]`.
- **CI:** `action.yml` (GitHub Action: SARIF annotations, job summary, PR comment, score gate) and
  `.github/workflows/ci.yml` (runs `pytest`). greenline copies each ref with a private git index, so it
  never writes into the analyzed repo.
- **No Docker image, by decision (2026-11-29):** greenline runs directly on Linux or WSL, so users need
  nothing extra installed. Ignore the Dockerfile steps the guides and PLAN.md still describe.
- **Not done yet:** LLM-proposed mutants and `bench` measurements.
- **No demo repository (2026-11-29):** `demo-repo/`, its tests and the demo script were removed by decision. Ignore the guides' steps that mention `demo-repo/`; test on `tests/conftest.py`'s `tiny_repo` or a real project.

## Docs status
All role guides and PLAN.md are synced with this architecture: `cli.py` belongs to Frontend, `api.py` to Backend, `--explain` is per finding, `Finding.check` matches `--checks`, and check selection is part of the request. If you find a contradiction, this file wins. Log the contradiction in `HANDOFF.md`.
