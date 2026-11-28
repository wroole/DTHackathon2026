# greenline

**CI is green — but is it telling the truth?**

`greenline` is a Python CLI that surfaces maintainability risk and weak tests hidden behind passing CI checks: duplicated business rules, scattered magic thresholds, tests that pass even when code is mutated, empty test assertions, and complex untested functions (CRAP score).

## Quick start

```bash
pip install -e ".[dev]"

# Compare two AI patches against main
greenline compare patch-a patch-b --base main

# Check a single branch/PR
greenline check HEAD --base main

# Gate CI on maintainability risk score
greenline check HEAD --fail-above 60

# Import external SARIF results (Ruff, Semgrep, Sonar) without affecting greenline's score
greenline check HEAD --import-sarif ruff.sarif --import-sarif semgrep.sarif

# Re-render a saved report offline (no git, pytest, or LLM calls)
greenline compare patch-a patch-b --format json > report.json
greenline show report.json --format md > comment.md
greenline show report.json --interactive
```

## Commands

- `greenline check [REF]` — analyze one ref against `--base` (default `main`).
- `greenline compare <REF_A> <REF_B>` — compare two candidate patches side by side.
- `greenline show <REPORT_JSON>` — re-render a saved `Report` with display filters or another output format.
- `greenline llm-variance <REF> --runs N` — compare inconsistent uncached LLM code-review verdicts against deterministic greenline report hashes.
- `greenline bench <DATASET_DIR>` — evaluate risk score correlation against future rule-change breakages.

## Key flags

### Analysis flags (select what runs)
- `--checks mutation,duplication,scattering,change_sim,empty_tests,crap,no_coverage` — run only listed checks (default: all).
- `--explain` — attach per-finding AI explanations (`ANTHROPIC_API_KEY` from env, or cached with `--offline`).
- `--seed N` — deterministic seed for mutant sampling and Hypothesis input generation.
- `--max-mutants N` — cap executed mutants (default `60`).
- `--import-sarif PATH` — repeatable; merge external SARIF 2.1.0 findings into a separate `"From <Tool> (imported)"` section.

### Display & CI flags (never alter the score or report hash)
- `--format text|json|md|sarif`
- `--interactive` / `-i` — inspect findings interactively (disabled automatically when piped).
- `--quiet` / `-q`, `--verbose` / `-v`
- `--only mutant,related,counterexample,explanation`
- `--show-checks ...`, `--severity high|medium|low`, `--file "dispatch/*.py"`, `--top N`, `--finding ID`
- `--fail-above N` — exit `1` when any patch score exceeds `N` (exit `2` on tool/validation error).

## Open scoring formula (`0–100`)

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
- Scoring weights are expert-chosen heuristics; `greenline bench` checks correlation on small synthetic datasets.
- AI explanations and LLM-suggested mutants are explicitly labeled unverified/unproven and never alter scores or exit codes.
