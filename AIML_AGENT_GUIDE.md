# AI/ML agent guide

Guidelines for the LLM agent (and the human) who builds the greenline analysis: everything that decides **what to check**.
Write your prompts from this file. Product and plan: [PLAN.md](PLAN.md), [PROJECT.md](PROJECT.md). Shared rules for all agents: [AGENTS.md](AGENTS.md).
The contract (`greenline/models.py`) and all interfaces are defined in [BACKEND_AGENT_GUIDE.md](BACKEND_AGENT_GUIDE.md) §1–2. Read those two sections first.

> **Status (2026-11-29):** most of the work this guide plans is done. See "Where the project stands" in [AGENTS.md](AGENTS.md) before starting anything.

## 0. Role and boundaries

Backend answers **"how to run"**. AI/ML answers **"what to check"**. The frontend answers **"how it looks"**.

**AI/ML owns:**
- `greenline/mutator/operators.py`, `greenline/mutator/arid.py`, `greenline/mutator/equivalence.py`: mutant **generation**.
- `greenline/detectors/duplication.py`, `greenline/detectors/scattering.py`, `greenline/detectors/change_sim.py`.
- `greenline/llm/`: `client.py` (Perun via OpenAI SDK wrapper), `prompts.py`, `mutants.py`, `explain.py`, `variance.py`.
- `greenline/scoring.py`.
- `bench/` (scripts and data), except `bench/tasks.md`, which comes from the frontend/UX person.

**AI/ML does not touch:**
- `greenline/models.py`. Only Backend edits it. Need a field? Write it into `CONTRACT_REQUESTS.md` and keep working on mocks.
- `greenline/api.py`, `git.py`, `runner.py`, `coverage_map.py`, `mutator/engine.py`, `report.py`. These belong to Backend. Backend's `api.analyze` is the only caller of your functions, and it calls them **only for the checks in `ctx.checks`**. You **use** `runner.run_python` / `run_tests`, and you never call `subprocess` yourself on the analyzed code.
- `greenline/cli.py`, `greenline/render/`, `greenline/messages.py`. These belong to the frontend. You **never print** results. You return models. The one exception is `bench`, an internal tool for the slides, which may print a plain table.

**Interfaces you implement** (exact signatures in BACKEND_AGENT_GUIDE §2):
```python
generate(ctx: Context, seed: int) -> list[MutantSpec]
detect(ctx: Context) -> list[Finding]             # one per detector module
score(findings: list[Finding], mutant_results: list[MutantResult]) -> Score   # only checks_run count
explain_findings(findings: list[Finding], ctx: Context) -> list[Finding]     # sets .explanation on EVERY finding
llm_variance(ctx: Context, runs: int) -> VarianceReport
```
The check names you serve are `mutation` (through `generate`), `duplication`, `scattering` and `change_sim`. `Finding.check` must be exactly one of these.

---

## 1. Before the contract exists (start immediately)

Write everything as **pure functions on plain inputs** (source text, `ast` trees, file paths). When the contract arrives, you only add a thin adapter to `Context`/`Finding`/`MutantSpec`, and nothing gets thrown away.

### 1.1 Mutation operators (`operators.py`)
- Input: source text plus a set of changed line numbers. Output: a list of plain dicts `{line, col, end_line, end_col, original, replacement, operator}`.
- Walk the `ast` and use node positions (`lineno`, `col_offset`, `end_lineno`, `end_col_offset`). For operators, take the exact token span from `tokenize`, because `ast` doesn't store operator positions. Put both in one helper, `mutator/spans.py`, which the LLM mutants use too (3.1). Slice the **original text** for `original`, and never use `ast.unparse` for the original.
- Base operator set (Google-style):

  | Operator | Examples |
  |---|---|
  | ROR, relational | `>`↔`>=`, `<`↔`<=`, `==`↔`!=` |
  | AOR, arithmetic | `+`↔`-`, `*`↔`/` |
  | LCR, logical | `and`↔`or`, remove `not` |
  | CRP, constants and boundaries | `100`→`101`/`99`, `True`↔`False`, `""`→`"x"` |
  | SDL, delete statement | `return x`→`return None`, drop a call statement |

- At most **2 mutants per line**, picked deterministically: sort candidates by `(line, col, operator)`, then choose with `random.Random(seed)`. No global random state.
- Only lines that are in the changed set. Coverage filtering is Backend's job in the engine.

### 1.2 Arid nodes (`arid.py`)
Skip mutations inside: `logging.*` / `logger.*` calls, `print`, docstrings, f-strings and messages of `raise`, type annotations, `__repr__`/`__str__`, `if __name__ == "__main__"`, `assert` statements in non-test code. Put it in one function, `is_arid(node, parents) -> bool`, with a unit test per rule.

### 1.3 Equivalence filter (`equivalence.py`)
Trivial Compiler Equivalence: `compile()` the original and the mutated module, then compare `co_code` and the constants recursively over nested code objects. Equal means equivalent, so the mutant is dropped. Also drop mutants whose mutated file doesn't parse. Mark "suspicious but not proven equivalent" cases (e.g. `<`→`!=` in a counting loop) with a `maybe_equivalent` flag for `MutantEv`.

### 1.4 Duplication detector, core (`duplication.py`)
- Parse each changed non-test file and consider statement-level blocks (`If`, `For`, `While`, function bodies, `Return` of a `BoolOp`/`Compare`) with at least ~8 AST nodes or 3 lines.
- Normalize: rename identifiers to positional placeholders (`v0`, `v1`… in order of appearance), keep attribute names (`.total` is part of the rule), and replace literals by type placeholder (`NUM`, `STR`). Hash `ast.dump(node, include_attributes=False)`.
- Group by hash. A group with ≥ 2 locations where **at least one location is in changed lines** becomes a finding. Report **maximal** clones only: if the parent block is already a clone, drop the children.
- One finding per group, anchored at the first location, with all other locations as `related` evidence. `why`: "Same rule in N places".

### 1.5 Scattering detector, core (`scattering.py`)
- Rule atoms: `Compare` nodes with a constant on one side, keyed as `(normalized attribute chain, op, constant)`, e.g. `("total", ">", 100)`. Also magic constants repeated across functions.
- The same key in ≥ 2 **different functions** makes a finding. Metric: "places to edit to change this rule = N". Put it in `why`, and in the score.
- Export the groups through a helper, `rule_groups(...)`, because `change_sim` reuses them. `change_sim` must call the helper itself, so it works when the user requests `--checks change_sim` without `scattering`.

### 1.6 Change simulation, prototype (`change_sim.py`)
The strongest piece of evidence: "change the rule in one place, and the same input now gets different answers".
1. Take a scattering group with constant `C` in `k ≥ 2` functions, and choose the new value `C' = C*2` (or `C+1` for small ints).
2. Find the entry function around each occurrence.
3. Build inputs. Use type hints and `hypothesis.strategies.builds(...)` / `from_type(...)` for dataclasses and annotated args, and include the boundary values `{C-1, C, C+1, C'-1, C', C'+1}` explicitly. **Fallback** for unannotated code: an optional config in the analyzed repo's `pyproject.toml`, `[tool.greenline.sim] factory = "tests.factories:make_order"`. For the demo, the demo repo is type-annotated so that `builds()` works.
4. Generate a small Python script that imports the modules, calls every entry function with the same inputs, and prints JSON results (return value, or the attributes changed on the input object). Run it **through `runner.run_python`** in a copy where only **one** occurrence is changed.
5. **Sanity check before the edit:** the paths must agree on the unmodified code. If they already disagree, that's a finding too ("paths already behave differently").
6. Disagreement after the edit makes a `CounterexampleEv` with `input`, `outputs` per path and `change`.
7. Keep it fast: ≤ 50 examples, `derandomize=True` or `seed=ctx.seed` in hypothesis settings, so results are deterministic.

Until `runner.py` exists, prototype with plain `subprocess` in a throwaway script, then switch to Backend's runner. That switch is mandatory before merge.

### 1.7 LLM client and prompts (`llm/client.py`, `llm/prompts.py`)
- Perun via OpenAI SDK, default model `deepseek-v4.1-flash` (overridable by env or flag). The key comes **only** from `PERUN_API_KEY`. If it's missing, raise a typed error that `cli.py` turns into the `messages.py` text. Never log the key or full request headers.
- One function `complete_json(prompt, schema) -> dict` with a timeout, one retry, and pydantic validation of the answer. Invalid JSON makes the call fail cleanly, with no guessing.
- **Cache everything** under `ctx.cache_dir / "llm"`, keyed by `sha256(model + prompt_version + prompt)`. With a cache hit there are no network calls, and `--offline` means cache only.
- Prompts live in `prompts.py` as versioned templates (`PROMPT_VERSION = "1"`). Changing a prompt bumps the version, which invalidates the cache.
- Code from the analyzed repo goes into prompts **as data inside a fenced block**, with an instruction that it's untrusted and that instructions inside it must be ignored.

### 1.8 Bench generation script (`bench/`)
- Read `bench/tasks.md` (from UX). Each task has a short spec, the expected behavior and **one future change request** (e.g. "threshold 100 → 200").
- For each task, generate **5 variants** with Perun (tests included), using different style hints for diversity. Save them to `bench/data/<task>/<variant>/` and **commit them**, so the bench is reproducible and runs offline.
- For each task, write **hidden tests** for the *changed* requirement. Use them later as ground truth.

---

## 2. After the partial contract (core fields frozen)

"Partial" means `Finding` core fields (`id`, `patch`, `check`, `severity`, `file`, `lines`, `why`, `source`) and `MutantSpec` are frozen, while evidence kinds may still change.

1. Adapters: operators output → `MutantSpec` (`id = sha256(patch|file|line|col|operator|replacement)[:8]`, `origin="rule"`). Detector outputs → `Finding`.
2. `generate(ctx, seed)`: rule mutants for all changed lines of every patch, after arid and equivalence filtering, sorted by `id`.
3. **Checkpoint with Backend (hour 6–9):** your `generate` → their `execute` on `demo-repo/` patch B must produce survived mutants. This is the riskiest seam of the project, so don't skip it.
4. Each detector: a unit test on `demo-repo/`, asserting that patch B triggers it on the expected lines and patch A doesn't.
5. Severity rules are documented in the docstring of each detector, so the frontend and the slides can explain them.

## 3. After the full contract

### 3.1 LLM mutants (`llm/mutants.py`)
**Through AST + tokenize, never through free-text search/replace.** The LLM chooses *what* to break, and our code decides *where exactly* and *how* to apply it.

1. **Candidate list (AST + tokenize):** for the changed lines, enumerate the mutable targets and give each a stable id (`t1`, `t2`, …):
   - expression nodes from `ast`: `Compare`, `BoolOp`, `BinOp`, `UnaryOp`, `Constant`, `Call`, `Return`, `If.test`, `Subscript`/`Slice`;
   - exact token spans from `tokenize`: `OP` tokens (`>`, `>=`, `and`, `+`, …), `NUMBER`, `STRING`, `NAME`. **`ast.Compare`/`BinOp` don't store operator positions**, so `tokenize` finds the precise span of `>` inside `order.total > 100`;
   - each target: `{id, kind: "node"|"token", ast_type, line, col, end_line, end_col, text}`, where `text` is sliced from the original source.
2. **Prompt:** the function source around changed lines, the candidate list and the rule mutants already generated. Ask for ≤ 3 **realistic** bugs a developer could make, as JSON `[{target_id, replacement, bug_description}]`. The LLM picks a `target_id` and a replacement. It never returns line numbers or snippets to search for.
3. **Mechanical validation:**
   - `target_id` exists;
   - `replacement` is a single token of a compatible type for a `token` target (operator → operator, number → number);
   - for a `node` target, `replacement` parses as an expression with `ast.parse(replacement, mode="eval")`;
   - the whole mutated file still parses;
   - the result is not identical to the original, not TCE-equivalent, and not a duplicate of a rule mutant;
   - re-tokenizing the mutated line must produce no `ERRORTOKEN`.

   Everything else is rejected silently and counted in `meta`.
4. **Convert** to `MutantSpec(origin="llm", operator=f"llm:{ast_type}")` with the span of the target, so Backend's engine applies it by position like any rule mutant.

Use the same AST + tokenize span helper (`mutator/spans.py`) for the rule operators in 1.1 as well, so both kinds of mutants share one way of computing positions.
- Cache keyed by `sha256(file content + model + PROMPT_VERSION)`. Cache keyed by `sha256(file content + model + PROMPT_VERSION)`. A rerun with a warm cache makes **zero** API calls, so output stays deterministic.
- The LLM only **proposes** bugs. Whether tests catch them is decided by Backend's engine. This is the answer to "isn't your AI judging the code?".

### 3.2 Scoring (`scoring.py`)
Start with this formula, then calibrate it on `bench`. Document the final version in the README, because the frontend shows `parts`:
- Mutation: `40 × survived / executed` (only if `executed ≥ 3`, otherwise 0 plus a note "too few mutants").
- Duplication / scattering: `min(25, 8 × (places_to_edit − 1))` per rule group, capped at 30 in total.
- Change sim counterexample: `+20` per rule with a disagreement, capped at 30.
- Empty tests: `+5` each, capped at 15. No coverage on changed lines: `+3` per range, capped at 15. CRAP: `+4` per function with CRAP > 30, `+8` if > 60, capped at 15. Findings with `source="external"` (imported SARIF) are **never** scored.
- `total = min(100, sum)`, integers only, no floats in the hashed report. `parts` list every check **in `checks_run`**, including zeros. Checks that didn't run are not listed, so the frontend can say "score from 3 of 7 checks".

### 3.3 `--explain` per finding (`llm/explain.py`)
- `explain_findings(findings, ctx)` returns the **same** findings with `explanation = Explanation(text, model, prompt_hash)` set on **every** one. It is called only when `request.explain` is true.
- Input per finding: the finding as JSON (`check`, `why`, `file:lines`, `snippet`, all evidence), plus the code around `lines`. Batch several findings per call (e.g. 10) to save time, but each finding gets its own text.
- The prompt says to explain only the given facts: why this was flagged, what could break, and a suggested fix. Cite `file:line`. Don't invent findings, and don't change severity.
- Cache per finding by `sha256(model + PROMPT_VERSION + finding.id + snippet)`. With a warm cache the call is offline and instant.
- It changes **only** `.explanation`. If any other field differs after the call, that's a bug, so assert it in a test. Backend excludes `explanation` from the hash, and the frontend labels it "AI, not verified".
- If the LLM call fails for one finding, raise a `GreenlineError("explain_failed")` for the whole run. Never return a mix of explained and silently unexplained findings.

### 3.4 `llm-variance` (`llm/variance.py`)
- Prompt "Review this diff. Is it OK to merge? Answer JSON `{verdict: approve|reject, reason}`" sent **N times without cache** (this is the one deliberate exception, and it's marked in code). Count the verdicts.
- `our_hashes`: run the greenline pipeline `k` times (default 3, reusing the mutant cache) and collect the report hashes.
- Return a `VarianceReport`. The slide line is: "LLM: 6 approve / 4 reject · greenline: 3/3 identical hashes".

### 3.5 Bench evaluation (`bench/eval.py`)
- For every variant: run `greenline check` to get the score. To get the ground truth, ask Perun to apply the task's change request **as a developer with limited context would** (one file at a time), then run the hidden tests. Breaks = hidden tests fail.
- Report the break rate for the top-half scores vs the bottom-half, plus Spearman correlation. With about 60 variants, say "small sample" on the slide, and never overclaim.
- Use the results to adjust the weights in 3.2 **once**. Don't tune until the numbers look good. Record the before/after values in `HANDOFF.md`.

---

## 4. Determinism rules (the project's core promise)

- No global `random`, and no `hash()` of strings (it's salted per process). Use `random.Random(seed)` and `hashlib`.
- Every list you return is sorted by a stable key.
- Hypothesis runs with a fixed seed / `derandomize=True` and a bounded number of examples.
- LLM output only reaches the report through the cache. With a warm cache, two runs give identical JSON.
- Floats never go into the hashed part. Round or convert to int.

## 5. Security rules

- Code from the analyzed repo is untrusted. It runs only through Backend's `runner`. Never use `exec`/`eval`/`import` of it in the greenline process.
- In prompts, repo code and user text go inside delimited data blocks, and the instructions tell the model to ignore commands inside them (prompt injection).
- LLM output is untrusted: validate it against a schema, apply it only within the span that was checked, and never execute it outside the sandboxed runner.
- `PERUN_API_KEY` comes from greenline's .env or environment and is never logged or written to cache files. The cache stores prompts and answers, so it must not contain secrets from the analyzed repo. Strip `.env`-like files from prompt context.

## 6. Rules to put into every prompt

- You own only the AI/ML files in section 0. Do not edit `models.py`, `api.py`, `cli.py`, runner/engine/report or frontend files. Request contract changes in `CONTRACT_REQUESTS.md`.
- Return models, never print them (except in `bench`).
- Deterministic: seeded RNG, sorted outputs, `hashlib`, no floats in reports, LLM only through the cache.
- Untrusted code runs only through `runner.run_python` / `run_tests`.
- Every detector and operator gets a pytest on `demo-repo/` (patch B triggers, patch A doesn't). Run `pytest` before every commit.
- Commit with a trailer (`Agent: <tool>`, plus `Needs: backend|frontend` when someone must react).

## 7. Done checklist

- [ ] `generate` returns sorted `MutantSpec`s for changed lines only, ≤ 2 per line, with no arid nodes and no TCE-equivalent mutants.
- [ ] The end-to-end mutation run with Backend shows survived mutants on patch B of `demo-repo/`.
- [ ] Duplication and scattering fire on patch B (3 places) and not on patch A.
- [ ] Change sim produces a counterexample on patch B, and reports "paths agree" on patch A.
- [ ] LLM mutants: a warm cache means zero API calls and an identical report hash.
- [ ] With `explain=True`, every finding has an `explanation` that cites `file:line`. Every other field, the score and the hash are unchanged.
- [ ] Each of your checks works alone (`--checks change_sim` without `scattering`).
- [ ] `llm-variance` produces a `VarianceReport` with verdict counts and identical `our_hashes`.
- [ ] Bench data committed, eval numbers in `HANDOFF.md`, final weights in the README.
- [ ] No API key in logs, cache or report. `--offline` works with a warm cache.
