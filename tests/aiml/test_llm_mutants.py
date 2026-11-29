"""Untrusted proposals are confined to program-issued targets before the runner sees them."""
import json
from dataclasses import replace

import pytest

from greenline.errors import GreenlineError
from greenline.llm.client import JsonClient
from greenline.llm.mutants import Proposals, generate, targets, validate_proposals
from greenline.models import Context, PatchCtx


def context(tmp_path, source=None, files=None):
    root = tmp_path / "code"
    root.mkdir(exist_ok=True)
    sources = files or {"calc.py": source or "def charge(total):\n    return total >= 100\n"}
    changed, cov = {}, {}
    for file, text in sources.items():
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        changed[file] = list(range(1, len(text.splitlines()) + 1))
        cov[file] = {line: ["test_calc.py::test_charge"] for line in changed[file]}
    return Context(repo_root=root, base_ref="sha", patches=[PatchCtx(name="A", ref="sha", worktree=root,
                   changed=changed)], coverage={"A": cov}, checks=["mutation"], seed=7,
                   cache_dir=tmp_path / "cache", mutation_generator="llm")


def proposal(target, replacement, **extra):
    return dict(target_id=target.id, replacement=replacement, bug_description="Incorrect boundary", **extra)


def test_targets_exclude_tests_annotations_logging_and_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("PERUN_API_KEY", "example-private-key")
    ctx = context(tmp_path, files={
        "calc.py": 'def f(x: int = 5) -> int:\n    key = "example-private-key"\n    print(x + 1)\n    return x >= 10\n',
        "tests/test_calc.py": "def test_f():\n    assert 1 + 2 == 3\n",
        "conftest.py": "VALUE = 10\n"})
    eligible = targets(ctx)
    assert eligible and {t.file for t in eligible} == {"calc.py"}
    assert all(t.span.line != 3 and "example-private-key" not in t.context for t in eligible)
    assert not any(t.original == "int" for t in eligible)
    ctx.coverage = {}
    assert targets(ctx) == []


@pytest.mark.parametrize("replacement", ["__import__('os').system('bad')", "200; danger()", "x\npass", "'200'", "(1, 2)"])
def test_rejects_incompatible_or_executable_model_replacements(tmp_path, replacement):
    eligible = targets(context(tmp_path))
    target = next(t for t in eligible if t.original == "100" and t.kind == "literal")
    assert validate_proposals({"proposals": [proposal(target, replacement)]}, eligible) == []


def test_unknown_target_stale_source_duplicates_equivalence_and_line_cap(tmp_path):
    eligible = targets(context(tmp_path))
    target = next(t for t in eligible if t.original == "100" and t.kind == "literal")
    reply = {"proposals": [proposal(target, "200"), proposal(target, "200"), proposal(target, "100"),
                           proposal(replace(target, id="wrong-version"), "300"),
                           proposal(target, "400"), proposal(target, "500")]}
    specs = validate_proposals(reply, eligible)
    assert len(specs) == 2 and all(s.origin == "llm" and s.file == "calc.py" for s in specs)
    assert validate_proposals({"proposals": [proposal(target, "200")]},
                             [replace(target, source=target.source.replace("100", "111"))]) == []
    with pytest.raises(ValueError):
        Proposals.model_validate({"proposals": [proposal(target, "200", file="elsewhere.py")]})


def test_warm_cache_selection_is_stable_and_offline_missing_is_explicit(tmp_path):
    ctx = context(tmp_path)
    calls = []
    def transport(model, prompt):
        calls.append(prompt)
        data = json.loads(prompt.splitlines()[-2])
        assert data["request_type"] == "mutation_proposals"
        return json.dumps({"proposals": [dict(target_id=t["target_id"], replacement="200",
                          bug_description="Incorrect threshold") for t in data["targets"] if t["original"] == "100"]})
    client = JsonClient(ctx.cache_dir, transport=transport)
    events = []
    first, stats = generate(ctx, 7, 6, lambda *event: events.append(event), client=client)
    second, again = generate(ctx, 7, 6, client=JsonClient(ctx.cache_dir, offline=True))
    assert first == second and stats == again and len(calls) == 1
    assert stats["generation_shortfall"] > 0
    assert events[0] == ("candidates", 0, 6) and events[-1] == ("candidates", len(first), 6)
    with pytest.raises(GreenlineError) as error:
        generate(ctx, 8, 6, client=JsonClient(ctx.cache_dir, offline=True))
    assert error.value.code == "offline_cache_miss"


def test_inactive_mutation_never_calls_llm(tiny_repo, tmp_path, monkeypatch):
    from greenline import api
    from greenline.models import AnalysisRequest
    monkeypatch.setattr("greenline.llm.mutants.generate", lambda *a, **kw: pytest.fail("inactive generator"))
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["empty_tests"],
                              mutation_generator="llm", cache_dir=tmp_path / "cache", max_mutants=0)
    assert api.analyze(request).checks_run == ["empty_tests"]
