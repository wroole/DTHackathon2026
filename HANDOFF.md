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


## 2026-11-28 18:19: frontend (Antigravity)
- Done: Built complete pre-backend frontend on branch `ui/frontend-cli`:
  - `greenline/cli.py`, `greenline/messages.py`, `greenline/render/` (`style.py`, `filters.py`, `evidence.py`, `text.py`, `interactive.py`, `md.py`, `sarif.py`).
  - `greenline/_compat.py`: temporary v1 contract models + mock/SARIF-capable stub (`_stub_analyze`, `_stub_llm_variance`, `_stub_bench`) used only when `greenline.models` / `greenline.api` do not exist yet.
  - `demo-repo/` (orders & delivery `base`, `patch_a`, `patch_b`, plus `init_demo_repo.py`), `bench/tasks.md`, `README.md`, `scratch/mockup.py`, `slides/DEMO_SCRIPT.md`.
  - Edge-case JSON fixtures + sample Ruff/Semgrep SARIF fixtures under `tests/render/fixtures/`, snapshot goldens at 80/100/120 cols, and 33 passing tests (`tests/cli/`, `tests/render/`).
- Contract: none (followed `BACKEND_AGENT_GUIDE.md` §1.1 v1 schema inside `_compat.py`).
- Broken/unfinished: Waiting on real Backend (`models.py`, `api.py`, `importers/sarif.py`, `pyproject.toml`) to replace the stub fallback automatically.
- Needs: backend: Create `greenline/models.py`, `greenline/api.py`, `greenline/importers/sarif.py`, `fixtures/mock_report.json`, and `pyproject.toml` (with `greenline = greenline.cli:app`). Ensure `GreenlineError(code, detail)` is exported from `greenline.models` or `greenline.api`.
