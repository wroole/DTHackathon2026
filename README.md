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

Use the arrows and Space to choose a repository, action and flags, **R** to run,
and **Q** to return to the shell. See [INSTALL.md](INSTALL.md) for PATH setup,
platform support, target test dependencies, and which checks are implemented.
Direct commands are also available:

```bash
greenline check --repo "/path/to/project" --checks empty_tests

# Compare two AI patches against main
greenline compare patch-a patch-b --base main

# Check a single branch/PR
greenline check HEAD --base main

# Gate CI on maintainability risk score
greenline check HEAD --fail-above 60

# Re-render a saved report offline (no git, pytest, or LLM calls)
greenline compare patch-a patch-b --format json > report.json
greenline show report.json --format md > comment.md
greenline show report.json --interactive
```

## Commands

- `greenline check [REF]` — analyze one ref against `--base` (default `main`).
- `greenline compare <REF_A> <REF_B>` — compare two candidate patches side by side.
- `greenline show <REPORT_JSON>` — re-render a saved `Report` with display filters or another output format.
- `greenline llm-variance <REF> --runs N` — ask the Perun reviewer N times whether the change may be merged and count its answers; greenline's own analysis is rerun 3 times to show that its report hash never changes.
- `greenline bench <DATASET_DIR>` — benchmark entry point; this build returns no measurements.

## Key flags

### Analysis flags (select what runs)
- `--checks mutation,duplication,scattering,change_sim,empty_tests,crap,no_coverage` — run only listed checks (default: all).
- `--explain` — add an AI explanation (Perun) to every finding. Needs `PERUN_API_KEY` (see INSTALL.md) or, with `--offline`, a cache from an earlier online run.
- `--project-dir PATH` — for repos that hold several projects: the folder (inside the repo) of the Python project to check, e.g. `fastapi_app`. Its tests run from there and only its changes are checked.
- `--seed N` — deterministic seed for mutant sampling and Hypothesis input generation.
- `--max-mutants N` — cap executed mutants (default `60`).
- `--import-sarif PATH` — repeatable: add findings from other tools' SARIF reports (Ruff, Semgrep, CodeQL, Sonar). They are shown in their own group, only on lines the change touched, and never change the score.

### Display & CI flags (never alter the score or report hash)
- `--format text|json|md|sarif`
- `--interactive` / `-i` — inspect findings interactively (disabled automatically when piped).
- `--quiet` / `-q`, `--verbose` / `-v`
- `--only mutant,related,counterexample,explanation`
- `--show-checks ...`, `--severity high|medium|low`, `--file "dispatch/*.py"`, `--top N`, `--finding ID`
- `--fail-above N` — exit `1` when any patch score exceeds `N` (exit `2` on tool/validation error).

## Scoring formula (`0–100`)

`score = min(100, sum_of_parts)` computed **only** from `checks_run` (imported SARIF findings are never scored):

- **Mutation:** `40 × survived / executed` (requires `executed >= 3`)
- **Duplication / Scattering:** `min(25, 8 × (places_to_edit - 1))` per group, capped at `30`
- **Change Simulation:** `+20` per rule with a counterexample disagreement, capped at `30`
- **Empty Tests:** `+5` per empty/trivial test, capped at `15`
- **No Coverage:** `+3` per function with untested changed lines, capped at `15`
- **CRAP Score:** `+4` per function with `CRAP > 30` (`+8` if `> 60`), capped at `15`

## Docker and GitHub Actions

Run greenline with no network, limited memory and CPU, and your project mounted read-only
(greenline never writes into it):

```bash
docker build -t greenline .
docker run --rm --network none --memory 2g --cpus 2 -v "$PWD:/repo:ro" greenline compare patch-a patch-b
```

If your tests need packages, build an image on top of this one that installs them (see the comment in
the `Dockerfile`).

On pull requests, the GitHub Action adds code-scanning annotations, a job summary, a PR comment and an
optional score gate. See the usage example at the top of `action.yml`:

```yaml
- uses: actions/checkout@v7
  with: { fetch-depth: 0 }
- uses: wroole/DTHackathon2026@main
  with: { fail-above: "60" }
```

## Running it on your own project

greenline runs your project's test suite itself, so it needs what your tests need:

- **Your project's packages** installed in the same Python environment as greenline.
- **Services your tests use** (a database, Redis, …) running before you start.
- **No secrets in the environment:** tests run with a clean environment (only `PATH`, `HOME`, `LANG` and
  similar) so API keys never reach your code. Tests that read settings from environment variables need a default.
- **A passing test suite** on the code as it is. No minimum coverage is required; untested lines are simply
  reported instead of mutated.

If the tests fail before any check starts, greenline says why: the failing tests, the reason, a hint
(missing package, service not running, environment variable) and the end of the test output.

## Honest limitations

- Analyzes Python code only (`ast`, `coverage`, `radon`, `hypothesis`).
- Mutants come from fixed rules over the code's structure (`ast` + `tokenize`): comparisons, arithmetic,
  logic and constants. LLM-suggested mutants are planned but not built.
- Mutation testing runs only on changed, covered lines and never inside test files (`~1s` per mutant).
- Running your tests needs Linux, WSL or the Docker image (the runner uses POSIX process groups).
- The scoring weights are heuristics; no benchmark correlation is available yet.
- AI explanations are labeled "AI, not verified" and never change findings, scores or exit codes.
