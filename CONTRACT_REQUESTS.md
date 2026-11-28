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
