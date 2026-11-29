# greenline

**CI is green — but is it telling the truth?**

`greenline` is a Python CLI that surfaces maintainability risk and weak tests hidden behind passing CI checks: duplicated business rules, scattered magic thresholds, tests that pass even when code is mutated, empty test assertions, and complex untested functions (CRAP score).

## Quick start

From this checkout, install the application with [uv](https://docs.astral.sh/uv/),
then open the full-screen workspace from any directory:

```bash
uv tool install --python 3.12 .
greenline
```

In **Action → check**, choose **Source → Working tree** (the default, including uncommitted files) or
**Git revision** to enter a branch, tag, SHA or `main~N`. **Action → compare** shows **Baseline (A)** and
**Candidate (B)**. Use **←/→** to change a selection, **Space** to open a picker or edit a ref, **R** to run,
and **Q** to return to the shell. See [INSTALL.md](INSTALL.md) for PATH setup,
platform support, target test dependencies, and which checks are implemented.
Direct commands are also available:

```bash
greenline check --repo "/path/to/project" --checks empty_tests

# Compare a baseline with a candidate, in that order
greenline compare main~5 main

# Check the committed project instead of the working tree
greenline check HEAD

# Gate CI on maintainability risk score
greenline check HEAD --fail-above 60

# Re-render a saved report without re-running anything (no git, pytest, or LLM calls)
greenline compare patch-a patch-b --format json > report.json
greenline show report.json --format md > comment.md
greenline show report.json --interactive
```

## Try it on a sample project

[wroole/demorepo](https://github.com/wroole/demorepo) (Parcel Shop) is a small shop made for testing
greenline. Its tags `good` and `risky` run the same 65 pytest cases and the same CI workflow, and both
pass, yet one production-only commit raises the greenline risk score from 17 to 72:

```bash
git clone https://github.com/wroole/demorepo.git parcel-shop
cd parcel-shop
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-greenline.txt  # its test packages + the greenline build it was measured with
.venv/bin/greenline compare good risky --max-mutants 60 --seed 0
```

Its README has the Windows (PowerShell) commands, the expected exit codes and the one-commit diff.

## Commands

- `greenline check [REF]` — check the whole Python project in the working tree, or the whole committed project at `REF`.
- `greenline compare <REF_A> <REF_B>` — measure two full revisions, each with its own tests. The overview shows actual refs, risk, test counts, coverage and mutation outcomes. **→** opens the findings. When `ref~N` exceeds local first-parent history, the report shows the requested and effective revisions.
- `greenline show <REPORT_JSON>` — re-render a saved `Report` with display filters or another output format.
- `greenline llm-variance <REF> --runs N` — ask the Perun reviewer N times whether the change may be merged and count its answers; greenline's own analysis is rerun 3 times to show that its report hash never changes.
- `greenline bench <DATASET_DIR>` — benchmark entry point; this build returns no measurements.

## Key flags

### Analysis flags (select what runs)
- `--checks mutation,duplication,scattering,change_sim,empty_tests,crap,no_coverage` — run only listed checks (default: all).
- `--explain` — add an AI explanation (Perun) to every finding. Needs `PERUN_API_KEY` (see INSTALL.md); answers are saved, so repeating a run makes no new AI calls. In a terminal, the findings print right away and each detailed card prints when its explanation arrives; greenline waits only for the explanations it shows (all of them with `--verbose`). JSON, Markdown and SARIF output wait for every explanation.
- `--project-dir PATH` — select the entire project in this repo-relative folder, e.g. `fastapi_app`; its tests run from there.
- `--seed N` — deterministic seed for mutant sampling and Hypothesis input generation.
- `--max-mutants N` — set a manual limit per version (`1..1000`). The default **Auto** computes a common cap after coverage from the number of tests covering eligible candidates. In the workspace, change **Max mutants** with ←→ or Space; Delete/Backspace, ← below 1, or an empty value sets it back to **auto**.
- `--import-sarif PATH` — repeatable; import findings from other tools into the selected full-project snapshots. External findings never affect the score.

### Display & CI flags (never alter the score or report hash)
- `--format text|json|md|sarif`
- `--interactive` / `-i` — inspect findings interactively (disabled automatically when piped).
- `--quiet` / `-q`, `--verbose` / `-v`
- `--only mutant,related,counterexample,explanation`
- `--show-checks ...`, `--severity high|medium|low`, `--file "dispatch/*.py"`, `--top N`
- `--finding ID` — one finding in full; the start of an ID is enough (e.g. `--finding 3f9a2c`).
- `--search "routes.py:15"` — findings that contain every word, searched in file:line, check, severity, why, rule, snippet and ID.
- Text output prints a **By check** line (how many findings each check produced, by severity).
- `--source mechanical|llm|external` (proven / AI, not verified / imported SARIF), `--patch A|B|head`.
- Full-screen findings list: a **search bar** stays at the top while the list scrolls. Press `/`, or `↑` on the first finding, to type in it; the list filters as you type (←→ move the cursor, `↓`/Enter back to the list, Esc clears, then leaves). Its lower border shows the filters and their keys: `C` check, `F` severity, `D` file, `S` source, `P` patch (compare only). Each opens a menu with counts per value and severity. `X` clears search and filters.
- Leaving fresh results (Esc/← back to the settings, or Q) asks first, with **Stay** preselected, so pressing Esc or Enter repeatedly never discards a finished run. Saved reports (`show`) leave without asking.
- `--fail-above N` — exit `1` when the completed check or candidate B exceeds `N`. An incomplete analysis exits `2` and can still be saved as JSON. `show` uses the same gate; reports predating full-project metadata keep their original any-patch gate.

## Scoring formula (`0–100`)

`score = min(100, sum_of_parts)` computed **only** from `checks_run` (imported SARIF findings are never scored):

- **Mutation:** `40 × survived / executed` (requires `executed >= 3`)
- **Duplication / Scattering:** `min(25, 8 × (places_to_edit - 1))` per group, capped at `30`
- **Change Simulation:** `+20` per rule with a counterexample disagreement, capped at `30`
- **Empty Tests:** `+5` per empty/trivial test, capped at `15`
- **No Coverage:** `+3` per function with reported untested statements, capped at `15`
- **CRAP Score:** `+4` per function with `CRAP > 30` (`+8` if `> 60`), capped at `15`

## GitHub Actions

On pull requests, the GitHub Action adds code-scanning annotations, a job summary, a PR comment and an
optional score gate. See the usage example at the top of `action.yml`:

```yaml
- uses: actions/checkout@v7
  with: { fetch-depth: 0 }
- uses: wroole/DTHackathon2026@main
  with: { fail-above: "60" }
```

For AI explanations add `explain: "true"`, `perun-base-url: ${{ vars.PERUN_BASE_URL }}` and
`perun-api-key: ${{ secrets.PERUN_API_KEY }}`. Answers are kept between runs in GitHub's cache, so a
pull request only waits for (and pays for) explanations of new or changed findings. Pull requests from
forks get no secrets; they run without explanations and show a warning.

## Running it on your own project

greenline runs your project's test suite itself, so it needs what your tests need:

- **Your project's packages** installed in the same Python environment as greenline.
- **Services your tests use** (a database, Redis, …) running before you start.
- **No secrets in the environment:** tests run with a clean environment (only `PATH`, `HOME`, `LANG` and
  similar) so API keys never reach your code. Tests that read settings from environment variables need a default.
- **A passing test suite** on the code as it is. No minimum coverage is required; untested lines are simply
  reported instead of mutated.

If the tests cannot run, the overview marks the affected version incomplete and lists skipped checks.
Independent static checks can still return findings. A static-only selection does not start pytest.

## Honest limitations

- Analyzes Python code only (`ast`, `coverage`, `radon`, `hypothesis`).
- Mutants come from fixed rules over the code's structure (`ast` + `tokenize`): comparisons, arithmetic,
  logic and constants. LLM-suggested mutants are planned but not built.
- Mutation testing samples covered production code across the selected project; test files are never mutated.
- Native Windows and Ubuntu/WSL have been exercised locally. macOS is included in the CI matrix; see [HANDOFF.md](HANDOFF.md) for actual platform results.
- The comparison displays measurements and evidence for each version. Cross-version matching of moved or renamed findings is pending.
- The scoring weights are heuristics; no benchmark correlation is available yet.
- AI explanations are labeled "AI, not verified" and never change findings, scores or exit codes.
