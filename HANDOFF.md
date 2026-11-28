# HANDOFF: append-only log between agents

Add new entries at the **bottom**. Keep each one short: what changed, what is broken or unfinished, who must react.

Format:
```
## YYYY-MM-DD HH:MM: <role> (<tool>)
- Done: ...
- Contract: none | changed X (see CONTRACT_REQUESTS #N)
- Broken/unfinished: ...
- Needs: backend | aiml | frontend: <what exactly>
```

## Open decisions (resolve, then log the answer here)
- `greenline show <report.json>` command (frontend proposal): add to v1?
- Notes / `accept` feature (frontend proposal, see PLAN.md "what's next"): keep for the "what's next" slide unless the core demo is done early.
- Cache location: default in the app dir (`get_app_dir`), with `--cache-dir` for CI/demo. OK?

## Agreed for later (do not build in v1)
- **`--suggest-tests` (Meta ACH idea):** an LLM writes a test for each survived mutant, and greenline verifies that it passes on the original and fails on the mutant. Start after the core demo works. See AGENTS.md "Agreed for later" and PLAN.md, mutator levels.

---
