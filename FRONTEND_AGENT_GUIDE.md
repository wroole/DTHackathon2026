# Frontend (CLI UX/UI) agent guide

Guidelines for the LLM agent that builds everything a human sees in greenline. Write your prompts from this file.
The product and the overall plan are in [PLAN.md](PLAN.md) and [PROJECT.md](PROJECT.md).

> **Status (2026-11-29):** most of the work this guide plans is done. See "Where the project stands" in [AGENTS.md](AGENTS.md) before starting anything.

**Current full-project flow on `wroole`:** the workspace defaults to **check → Working tree**; choosing **Git revision** reveals the ref editor. **compare** shows **Baseline (A)** and **Candidate (B)**. Both the launcher and direct CLI send `base=""`, `refs=[]` / `[ref]` / `[A,B]`, and `max_mutants=0` for Auto or the explicit manual limit. Display options stay local. Full-project interactive reports open on the measurement overview (→ Findings, Esc Back). Use `meta.analysis` for effective refs, warnings and unavailable results; an incomplete measurement exits 2, otherwise `--fail-above` gates head/B. Legacy saved reports retain their gate. Finding matching and quality-change conclusions await backend evidence.

## 0. Role and boundaries

**The agent owns:** `greenline/cli.py` (the whole CLI: commands, flags, exit codes), `greenline/render/` (interactive view, text, md, sarif), `greenline/messages.py`, `demo-repo/`, `bench/tasks.md`, `README.md`, `slides/`, and the CLI/render tests.

**How the frontend talks to the rest** (see [AGENTS.md](AGENTS.md), "Architecture"):
```python
from greenline.api import analyze
from greenline.models import AnalysisRequest, Report

req = AnalysisRequest(repo=..., base="", refs=refs, max_mutants=limit, checks=checks, explain=explain, seed=seed)
report: Report = analyze(req, on_progress=progress_cb)   # the ONLY backend call for check/compare
```
- **Check flags (`--checks`) go into the request.** They decide which checks **run**. Display filters (section 2) only decide what is **shown**.
- **`--explain` goes into the request.** The backend then returns `Finding.explanation` filled on every finding.
- **You get the complete `Report`**, with every finding, all evidence and every field. Nothing is pre-formatted or trimmed, and all display decisions are yours.
- `llm-variance` and `bench` call `api.llm_variance(...)` / `api.bench(...)`. `show` loads JSON with `Report.model_validate_json` and calls no backend at all.

**The agent does not touch:**
- `greenline/models.py` (`AnalysisRequest`, `Finding`, `Evidence`, `Explanation`, `Report`). Only Backend edits it. If the agent needs a field, it writes the request to `CONTRACT_REQUESTS.md` and keeps working on mocks.
- `greenline/api.py` and everything behind it (git, runner, mutator, detectors, llm, scoring).
- Score, severity or any analysis. The UI only shows what is in `Report`. It never computes or changes anything, except the exit code, which it derives from `--fail-above` and `report.scores`.

**Internal render interface** (called from `cli.py`):
```python
render_text(report: Report, console: Console, opts: RenderOptions) -> None
render_interactive(report: Report, console: Console, opts: RenderOptions) -> None   # browse/expand findings
render_md(report: Report, opts: RenderOptions) -> str
to_sarif(report: Report) -> dict
```
`RenderOptions` holds the display settings: mode (`quiet`/`normal`/`verbose`) and filters (section 2).

---

## 1. Before the contract exists (start immediately)

Nothing here reads a `Report` field, so none of it gets thrown away when the contract arrives.

### 1.1 Output design on hardcoded data
- Sketch the full `text` output with fake values in a throwaway script (`scratch/mockup.py`), top to bottom:
  1. **Verdict and score**, large: "Tests lie: 3 of 5 mutants survived · Risk 72/100".
  2. **Summary line**: counts per severity and per check.
  3. **Findings table**: severity, `file:line`, check, one-line why.
  4. **Finding cards** (verbose mode): code snippet and evidence.
  5. **Footer**: report hash, seed, how to re-run, which flags would show more.
- Make 2–3 variants and pick one with the team. A screenshot or asciinema clip is enough.
- The judges should see the answer in the first 3 lines. Everything else is detail on demand.

### 1.2 Style tokens (`greenline/render/style.py`)
- Severity → color + icon + **text label** (`HIGH`, `MED`, `LOW`). The meaning must never depend on color alone: it has to read correctly with `NO_COLOR`, in CI logs and for color-blind users.
- One place for all colors and icons. Renderers never hardcode them.
- Check: `Console(no_color=True)` output is still fully understandable.

### 1.3 Texts (`greenline/messages.py`)
- Every user-facing string lives here: verdicts, finding phrasings ("Change it in one place, forget it in two"), errors, hints.
- Every error says **what happened + what to do**: "No PERUN_API_KEY → run without --explain or export the key."
- Error list to cover: the backend raises `GreenlineError(code, detail)`, and you map each `code` to a text. Codes: `not_git`, `bad_ref`, `tests_fail_on_base`, `no_coverage_data`, `timeout`, `no_api_key`, `network`, `explain_failed`, `empty_diff`. Unknown check names in `--checks` are caught by you, before calling the backend.
- Error messages never include stack traces, absolute internal paths or secret values.

### 1.4 The CLI itself (`cli.py`, typer): the frontend builds it
- Commands: `check [ref]`, `compare <ref_a> <ref_b>`, `show <report.json>`, `llm-variance <ref> --runs N`, `bench <dir>`.
- Request flags, which go into `AnalysisRequest`: `--checks mutation,duplication,...` (comma list, validated against `CheckName`, default all), `--explain`, `--seed N`, `--max-mutants N`, `--offline`, `--cache-dir PATH`, `--import-sarif PATH` (repeatable; check that the file exists before calling the backend), `--project-dir PATH` (repos with several projects; also the "Project folder" field in the start screen).
- Output flags (frontend-only): `--format text|json|md|sarif`, `--interactive`/`-i`, `--quiet`/`--verbose`, the filters from section 2, `--fail-above N`.
- **Exit codes:** `0` OK, `1` a completed head/B score above `--fail-above`, `2` incomplete analysis or tool error. `--debug` shows tracebacks, nothing else does.
- A `--help` text for each command and flag, with an example, from `messages.py`.
- Until the backend is real, `api.analyze` is a stub that returns `fixtures/mock_report.json`, so you can build the whole CLI from hour 1.

### 1.5 Progress display
- A progress bar driven by `on_progress(stage: str, done: int, total: int)`, which you pass into `analyze`. Stages: `worktree`, `coverage`, `mutation`, `checks`, `explain`. Build it first with a fake loop: `Mutants 12/30 · 00:14`.
- The backend never imports rich. Your callback does all the drawing.
- Hide it automatically when output is not a terminal (`console.is_terminal`) and in `--quiet`.

### 1.6 Output modes spec
| Mode | Shows | For |
|---|---|---|
| `--quiet` | One line: verdict, score, exit code reason | CI logs |
| normal | Verdict, summary, table, top 3 cards | a human in the terminal |
| `--verbose` | All cards with full evidence, the formula breakdown, the hash | debugging, demo deep-dive |

### 1.7 Markdown layout (PR comment)
- Layout: verdict + score at the top, a findings table, each finding's evidence inside `<details>` so the comment stays short.
- GitHub limits comment length (about 65k characters, verify). Plan truncation: show the top N findings and a "N more in the full report" line.

### 1.8 Demo repository (`demo-repo/`)
- Orders and delivery domain. Patch A is clean. Patch B copies one rule (e.g. "free delivery over 100 €") into 3 places, and its tests pass but never check the boundary.
- The story must be readable in 30 seconds. Coordinate with AI/ML and Backend on which detector each planted problem should trigger, so the demo actually fires them.

### 1.9 Test harness for rendering
- Snapshot tests: `Console(record=True, width=100, color_system=None)` → `export_text()` → compare with golden files in `tests/render/golden/`.
- Run every snapshot at widths 80 and 120 as well. Long paths and long lines must wrap or truncate, never break the table.
- Edge-case fixtures to prepare now as plain JSON (even before the schema): empty report, 1 finding, 200 findings, very long file path, non-ASCII text, text containing `[bold]` and `[/]` (markup injection), a diff of 300 lines.

---

## 2. Commands and running on specific outputs

**Answer to "can we run commands on a particular output, like one mutant":** yes, but it splits into two kinds of work.

### 2.1 Display filters (frontend, cheap, no re-run)
The full analysis runs once, and filters only choose what to **show**. These are pure functions `Report -> Report` in `greenline/render/filters.py`.

Proposed flags:
```text
--only mutant,related,counterexample,explanation   # evidence kinds to show
--show-checks mutation,duplication               # display only these checks (they all ran)
--severity high                                    # this level and above
--file "orders/*.py"                               # glob on file path
--top N                                            # first N by severity, then file, then line
--finding <id>                                     # one finding, full card
```
Rules:
- **Filters never change the exit code or `--fail-above`.** CI decides on the full report. Otherwise `--severity high` would let a project hide medium findings from the gate.
- **Filters apply after hashing.** The report hash in the footer is always the hash of the full report, and the footer says "showing 3 of 17 findings".
- Sort order is deterministic: severity, file, line, check.

### 2.2 Re-rendering a saved report (proposed new command)
```text
greenline compare A B --format json > report.json   # run once, slow
greenline show report.json --finding mut-3f2a --verbose
greenline show report.json --format md > comment.md
```
- `show` loads JSON, validates it with `Report.model_validate_json`, renders. No git, no tests, no LLM.
- Why: instant iteration on output, offline demo backup, CI can make the md comment from the same JSON it gated on.
- The frontend can build and test all of it on mock JSON. The frontend registers it in `cli.py` itself.

### 2.3 Running only some checks (in the request, not a filter)
`--checks mutation,duplication` goes into `AnalysisRequest.checks`, and the backend runs **only** those, so it's faster. The difference from display filters:

| | `--checks` (request) | `--show-checks` etc. (display filter) |
|---|---|---|
| What runs | only the listed checks | everything that was requested |
| Score | computed only from `report.checks_run` | unchanged |
| Hash | different (the checks are part of the result) | unchanged |
| Exit code | from that score | unchanged |

Show `checks_run` in the footer ("score from 2 of 7 checks"), so a partial run never looks like a full one. Re-running a single file or mutant (`--files`, `--mutant <id>`) is not in v1. Propose it to Backend if you need it.

### 2.4 Interactive view (`--interactive` / `-i`)
Because you get the complete `Report`, you can browse it with no re-run: a list of findings → select one (number or arrow keys with `rich.prompt`, or `questionary` if added via `HANDOFF.md`) → full card with all evidence and its explanation → back. The keys `f` (filter) and `q` (quit) are enough for v1. Turn it off automatically when not on a terminal.

---

## 3. After the partial contract arrives

"Partial" here means `Finding` core fields are frozen (`id`, `patch`, `check`, `severity`, `file`, `lines`, `why`, `source`, `explanation`) and evidence kinds may still change.

1. Copy the mock: generate `fixtures/mock_report.json` from `models.py` (or get it from the contract owner). Every test validates it with `Report.model_validate_json` first, so a schema change breaks tests loudly instead of silently.
2. Build everything that uses only core fields: verdict, summary, table, filters (2.1), `show` (2.2), `--quiet`/normal modes, snapshot tests.
3. Evidence renderer as a dispatcher on `kind` with a **generic fallback**: an unknown kind prints as a key/value block. New kinds then never crash the UI, they just look plain until a proper renderer exists.
4. `source` field: findings from the LLM (`source == "llm"`) are visibly marked as "AI suggestion, not proven", in a different style from mechanical proof. Findings with `source == "external"` go into their own group per `Finding.tool` ("From Ruff (imported) · not scored") with their `rule_id`, so nobody mistakes them for greenline's own proof. This rule is fixed even before the evidence kinds are.
5. `Finding.explanation`: when it's present, show it **in every finding card** as a separate panel labeled "AI explanation, not verified · <model>". In the table, show only a marker such as "ⓘ", and keep the full text in the card or the interactive view. When it's `None`, show nothing (no "no explanation" noise).

## 4. After the full contract

1. Per-kind evidence renderers:
   - `mutant`: `Syntax(diff, "diff")`, status, and which tests ran the line. This is the main "the tests lie" picture, so make it look the best.
   - `related`: a list of `file:lines` with a short snippet each ("same rule, 3 places").
   - `counterexample`: a small table of the input that makes paths disagree.
   - (`explanation` is no longer an evidence kind. It's the `Finding.explanation` field, see section 3, step 5.)
2. `render_md` with the same structure and truncation (1.7).
3. `to_sarif` + one schema validation test (`jsonschema` against the official SARIF 2.1.0 schema). Low priority: cut it first if time runs out.
4. `--verbose` mode: formula breakdown (score parts as Backend/AI-ML report them, never recomputed in the UI), full evidence, hash, seed.
5. Swap mock for real: once Backend replaces the `api.analyze` stub, run `greenline compare` on `demo-repo/` and diff the output against expectations. Fix renderers only. If real data doesn't match the schema, that's a contract bug, so report it.
6. Usability check: someone outside the team reads the output with no explanation and says where the tests lie. Fix whatever they misread.

---

## 5. Rules to put into every prompt

- Do not edit `greenline/models.py`, `greenline/api.py` or anything behind it. Request contract changes in `CONTRACT_REQUESTS.md`.
- `cli.py` calls the backend exactly once per `check`/`compare`: `api.analyze(request, on_progress)`. No direct imports of detectors, the mutator, git or llm.
- Treat all text from `Report` as untrusted (it comes from the LLM and from the analyzed repo). In rich, use `Text(...)` or `rich.markup.escape()`. Never pass it as markup. In Markdown, escape it or put it in code blocks.
- Renderers are pure: no git, no network, no file writes except the requested output, no score math.
- Every new view gets a snapshot test at widths 80, 100 and 120 and with no color.
- All strings go through `messages.py`. No inline user-facing text in renderers.
- Output must be correct with `NO_COLOR`, when piped and in `--quiet`.

## 6. Done checklist

- [ ] `greenline check`/`compare` build a correct `AnalysisRequest` from the flags (unit test on the request object), and an unknown `--checks` name exits 2.
- [ ] Exit codes 0/1/2 are correct for an OK report, `--fail-above` exceeded, and a `GreenlineError`.
- [ ] With `--explain`, every finding card shows its explanation labeled "AI, not verified". Without it, nothing is shown.
- [ ] The footer shows `checks_run` whenever not all checks ran.
- [ ] `--interactive` lets you open any finding and go back, and it's disabled when piped.
- [ ] `greenline show fixtures/mock_report.json` works in all three modes.
- [ ] All filters work, and none of them changes the exit code or the hash.
- [ ] Snapshot tests pass at 80/100/120 columns, with and without color.
- [ ] Markup-injection fixture (`[bold]`, `[/]`, `[link=...]`) renders as literal text.
- [ ] Empty report, 200 findings and a 300-line diff all render without breaking the layout.
- [ ] `md` output fits within GitHub's comment limit with truncation.
- [ ] LLM-sourced findings and explanations are visibly marked as unproven.
- [ ] Real `compare` output on `demo-repo/` renders with no renderer changes beyond fixes.
- [ ] An outside person understands the verdict from the first 3 lines.
