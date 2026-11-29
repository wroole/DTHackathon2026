# Contract change requests

Only Backend edits `greenline/models.py`. Everyone else requests changes here and keeps working on mocks.
Backend answers each request with `accepted` / `rejected` / `changed`, and mirrors the decision in `HANDOFF.md`.

Format:
```
## #N: <short title> (<role>, <tool>, YYYY-MM-DD HH:MM)
- Model/field: e.g. Finding.status: Literal["open","accepted","stale"] = "open"
- Why: which feature needs it
- Optional or required: optional fields are cheap, renames and removals are not
- Status: open | accepted | rejected | changed (schema v?)
```

---

## #1: Restore explicit mutation generator (backend, Codex, 2026-11-29)
- Model/field: AnalysisRequest.mutation_generator and Context.mutation_generator: Literal["rule", "llm"] = "rule".
- Why: user explicitly requested restoring LLM mutations independently of explanations, with only one UI addition: Mutations variants.
- Optional or required: additive default preserves rule-based behavior and existing v3 source context. No Report redesign; old report hashes remain compatible.
- Status: accepted (schema v4). Regenerated canonical fixtures together; no commit/push requested.
