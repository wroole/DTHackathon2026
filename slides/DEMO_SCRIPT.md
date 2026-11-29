# 3-Minute Demo Script (`demo-repo/`)

1. **Setup (`0:00–0:30`)**: Show `demo-repo/` orders & delivery domain. Both `patch-a` and `patch-b` pass `pytest` (green CI!).
2. **Compare (`0:30–1:30`)**:
   `greenline compare patch-a patch-b`
   Show baseline A and candidate B, their measured risks and the evidence behind the difference.
   Show survived boundary mutant (`> 100` -> `>= 100`), 3 duplicated locations, and the `change_sim` counterexample (`total=150` diverges).
3. **Determinism vs LLM judge (`1:30–2:15`)**:
   `greenline llm-variance patch-b --runs 10`
   LLM flips approve/reject; greenline produces identical deterministic hashes.
4. **CI integration (`2:15–3:00`)**:
   `greenline check patch-b --fail-above 60 --format md` and `--format sarif` + `--import-sarif`.
