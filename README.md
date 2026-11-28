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
- `greenline llm-variance <REF> --runs N` — rerun the mechanical analysis and compare hashes. No live LLM reviewer is included yet.
- `greenline bench <DATASET_DIR>` — benchmark entry point; this build returns no measurements.

## Key flags

### Analysis flags (select what runs)
- `--checks mutation,duplication,scattering,change_sim,empty_tests,crap,no_coverage` — run only listed checks (default: all).
- `--explain` — request per-finding AI explanations. The provider is not yet included in this build.
- `--seed N` — deterministic seed for mutant sampling and Hypothesis input generation.
- `--max-mutants N` — cap executed mutants (default `60`).
- `--import-sarif PATH` — repeatable; the CLI validates input files, but the backend importer is not implemented yet.

### Display & CI flags (never alter the score or report hash)
- `--format text|json|md|sarif`
- `--interactive` / `-i` — inspect findings interactively (disabled automatically when piped).
- `--quiet` / `-q`, `--verbose` / `-v`
- `--only mutant,related,counterexample,explanation`
- `--show-checks ...`, `--severity high|medium|low`, `--file "dispatch/*.py"`, `--top N`, `--finding ID`
- `--fail-above N` — exit `1` when any patch score exceeds `N` (exit `2` on tool/validation error).

## Planned scoring formula (`0–100`)

This build marks the temporary severity-based score as `meta.score: "placeholder"`.

`score = min(100, sum_of_parts)` computed **only** from `checks_run` (imported SARIF findings are never scored):

- **Mutation:** `40 × survived / executed` (requires `executed >= 3`)
- **Duplication / Scattering:** `min(25, 8 × (places_to_edit - 1))` per group, capped at `30`
- **Change Simulation:** `+20` per rule with a counterexample disagreement, capped at `30`
- **Empty Tests:** `+5` per empty/trivial test, capped at `15`
- **No Coverage:** `+3` per uncovered changed range, capped at `15`
- **CRAP Score:** `+4` per function with `CRAP > 30` (`+8` if `> 60`), capped at `15`

## Honest limitations

- Analyzes Python code only (`ast`, `coverage`, `radon`, `hypothesis`).
- Mutation testing runs only on changed and covered lines to stay fast (`~1s` per mutant).
- The planned scoring weights are heuristics; no benchmark correlation is available yet.
- AI explanations and LLM-suggested mutants are explicitly labeled unverified/unproven and never alter scores or exit codes.
