import ast
import random
from collections import Counter

import pytest

from greenline.mutator.equivalence import compiled_signature, is_viable
from greenline.mutator.operators import patch_specs, rule_mutations
from greenline.mutator.spans import SourceSpans, Span, read_source


def test_unicode_chained_comparison_uses_actual_token_not_comment_or_inner_operator():
    source = 'résultat = (a > b) == (\r\n    c  # > ignored\r\n    > d)\r\n'
    spans = SourceSpans(source)
    comparison = spans.tree.body[0].value
    assert spans.text(spans.node_span(comparison)) == '(a > b) == (\r\n    c  # > ignored\r\n    > d)'
    line = source.splitlines()[0]
    middle = spans.operator_between(
        "==",
        spans.node_span(comparison.left)[2:],
        spans.node_span(comparison.comparators[0])[:2],
    )
    assert middle == Span(1, line.index("=="), 1, line.index("==") + 2)
    edits = rule_mutations(source, {3})
    assert len(edits) == 1
    assert edits[0]["col"] == 4
    assert edits[0]["original"] == ">"
    span = Span(3, 4, 3, 5)
    assert spans.replace(span, edits[0]["replacement"]) == source.replace("> d)", ">= d)")


@pytest.mark.parametrize(("source", "operator", "original", "replacement"), [
    ("result = a >= b", "ROR", ">=", ">"),
    ("result = a != b", "ROR", "!=", "=="),
    ("result = a - b", "AOR", "-", "+"),
    ("result = a * b", "AOR", "*", "/"),
    ("result = a and b", "LCR", "and", "or"),
    ("result = not ready", "LCR", "not", ""),
    ("limit = 0x64", "CRP", "0x64", "101"),
    ("multiplier = 1.25", "CRP", "1.25", "2.25"),
    ("enabled = False", "CRP", "False", "True"),
    ('message = ""', "CRP", '""', '"x"'),
    ("def get(x): return x", "SDL", "x", "None"),
    ("def notify(): publish()", "SDL", "publish()", "pass"),
])
def test_operator_changes_exactly_the_expected_text(source, operator, original, replacement):
    edits = rule_mutations(source, {1})
    edit = next(edit for edit in edits if edit["replacement"] == replacement)
    assert (edit["operator"], edit["original"]) == (operator, original)
    assert source[edit["col"]:edit["end_col"]] == original


@pytest.mark.parametrize("source", [
    '""""""',
    'logging.info("", cost + 1)',
    "self.logger.debug(cost + 1)",
    "print(cost + 1)",
    'message = f"cost {cost + 1}"',
    'if bad: raise ValueError("", cost + 1)',
    "limit: Literal[100] = value",
    "def f(x: Literal[1]) -> Literal[2]: pass",
    "def __repr__(self): return self.cost + 1",
    "def __str__(self): return self.cost + 1",
    'if __name__ == "__main__": start(1)',
    "assert cost > 1",
])
def test_arid_context_does_not_hide_adjacent_business_code(source):
    edits = rule_mutations(source + "\nvalid = a <= b\n", {1, 2})
    assert [(edit["line"], edit["original"]) for edit in edits] == [(2, "<=")]


def test_test_assertions_and_annotated_values_can_be_mutated():
    source = "assert a >= b\nlimit: Literal[10] = 20\n"
    edits = rule_mutations(source, {1, 2}, file="tests/test_cost.py")
    assert {edit["original"] for edit in edits} == {">=", "20"}


def test_trivial_equivalence_and_invalid_edits_are_filtered_without_execution():
    source = "raise RuntimeError()\ndef outer():\n    def inner(): return 1 + 1\n    return inner\n"
    signature = compiled_signature(source)
    assert not is_viable(source.replace("1 + 1", "2"), signature)
    assert not is_viable(source.replace("1 + 1", "1 +"), signature)
    assert is_viable(source.replace("1 + 1", "3"), signature)
    assert is_viable("def f(): return other", compiled_signature("def f(): return name"))
    assert is_viable("def f(): return True", compiled_signature("def f(): return 1"))
    assert rule_mutations("broken = (", {1}) == []
    assert rule_mutations("def f(): return None", {1}) == []
    assert rule_mutations("raise RuntimeError()\nunreachable = a > b", {2}) == []


def test_changed_line_cap_and_seed_are_independent_of_global_random_state():
    state = random.getstate()
    source = "x = a < b < c < d < e\ny = a + b\nz = p and q and r and s\n"
    edits = rule_mutations(source, {1, 3}, seed=17)
    assert Counter(edit["line"] for edit in edits) == {1: 2, 3: 2}
    assert edits == rule_mutations(source, {3, 1}, seed=17)
    assert any(edits != rule_mutations(source, {1, 3}, seed=seed) for seed in range(5))
    assert random.getstate() == state
    for edit in edits:
        span = Span(edit["line"], edit["col"], edit["end_line"], edit["end_col"])
        ast.parse(SourceSpans(source).replace(span, edit["replacement"]))


def test_range_bound_is_only_suspected_equivalent():
    edits = rule_mutations("for i in range(n):\n    valid = i < n\n", {2})
    assert len(edits) == 1
    assert edits[0]["maybe_equivalent"]


def test_patch_specs_preserve_encoding_paths_and_order(tmp_path):
    root = tmp_path / "worktree"
    root.mkdir()
    source = "# coding: latin-1\r\ncafé = a / b\r\n"
    (root / "cost.py").write_bytes(source.encode("latin-1"))
    (root / "order.py").write_text("valid = a == b\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("valid = a == b\n", encoding="utf-8")
    changed = {"order.py": [1], "../outside.py": [1], "cost.py": [2], "gone.py": [1]}
    specs = patch_specs("B", root, changed, seed=3)
    assert read_source(root, "cost.py") == source
    assert {spec["file"] for spec in specs} == {"cost.py", "order.py"}
    assert all(spec["patch"] == "B" and spec["origin"] == "rule" for spec in specs)
    assert [spec["id"] for spec in specs] == sorted({spec["id"] for spec in specs})
    assert specs == patch_specs("B", root, dict(reversed(changed.items())), seed=3)


def test_test_files_are_never_mutated(tmp_path):
    # Changing a test's own inputs or expected values says nothing about how well the code is tested.
    files = {"shop/price.py": "def fee(total):\n    return 0 if total > 100 else 5\n",
             "tests/test_price.py": "def test_fee():\n    assert fee(250.0) == 0\n",
             "conftest.py": "LIMIT = 100\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    changed = {name: list(range(1, 3)) for name in files}
    mutated = {spec["file"] for spec in patch_specs("B", tmp_path, changed, seed=0)}
    assert mutated == {"shop/price.py"}
