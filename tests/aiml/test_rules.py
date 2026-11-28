from greenline.detectors.duplication import duplication_findings
from greenline.detectors.scattering import rule_groups, scattering_findings


def route(name, arg, attribute="total", limit=100):
    return (
        f"def {name}({arg}):\n"
        f"    if {arg}.{attribute} > {limit}:\n"
        "        return True\n"
        "    return False\n"
    )


def test_patch_b_reports_one_maximal_rule_and_all_three_edit_locations():
    sources = {
        "routes.py": route("create", "order") + route("update", "request"),
        "api.py": route("handle", "record"),
        "tests/test_api.py": route("test_api", "fixture"),
    }
    changed = {"api.py": [], "routes.py": [6], "tests/test_api.py": [2]}
    clones = duplication_findings("B", sources, changed)
    scattered = scattering_findings("B", sources, changed)
    assert len(clones) == len(scattered) == 1
    assert clones[0]["file"] == "api.py"
    assert clones[0]["lines"] == (2, 4)
    assert clones[0]["why"] == "Same rule in 3 places"
    assert [e["lines"] for e in clones[0]["evidence"]] == [(2, 4), (6, 8)]
    assert scattered[0]["lines"] == (2, 2)
    assert scattered[0]["why"].endswith("(total > 100) = 3")
    assert [e["lines"] for e in scattered[0]["evidence"]] == [(2, 2), (6, 6)]
    assert scattered == scattering_findings("B", dict(reversed(sources.items())), changed)
    assert clones == duplication_findings("B", dict(reversed(sources.items())), changed)


def test_centralized_patch_a_has_no_clone_or_scattering_group():
    source = route("dispatch", "order")
    source += "def create(order): return dispatch(order)\ndef update(order): return dispatch(order)\n"
    sources = {"routes.py": source}
    changed = {"routes.py": list(range(1, 7))}
    assert duplication_findings("A", sources, changed) == []
    assert scattering_findings("A", sources, changed) == []


def test_clone_normalization_keeps_attributes_and_identifier_relationships():
    sources = {"rules.py": route("a", "x", limit=10) + route("b", "y", limit=20)}
    changed = {"rules.py": [6]}
    assert len(duplication_findings("B", sources, changed)) == 1
    assert rule_groups(sources, changed) == []  # Different actual thresholds.
    sources["rules.py"] = route("a", "x") + route("b", "y", attribute="subtotal")
    assert duplication_findings("B", sources, changed) == []
    sources["rules.py"] = "def a(x, y): return x.total > x.limit\ndef b(x, y): return x.total > y.limit\n"
    assert duplication_findings("B", sources, {"rules.py": [2]}) == []


def test_changing_only_an_unrelated_line_does_not_report_historical_rules():
    sources = {"rules.py": route("a", "x") + route("b", "y") + "notice = True\n"}
    changed = {"rules.py": [9]}
    assert duplication_findings("head", sources, changed) == []
    assert scattering_findings("head", sources, changed) == []


def test_scattering_normalizes_comparison_direction_and_tracks_exact_signed_literal():
    sources = {
        "a.py": "def a(order): return order.cart.total > -10\n",
        "b.py": "def b(item): return -10 < item.cart.total\n",
    }
    groups = rule_groups(sources, {"a.py": [1], "b.py": []})
    assert len(groups) == 1
    group = groups[0]
    assert (group.attribute, group.operator, group.value) == ("cart.total", ">", -10)
    assert [place.function for place in group.places] == ["a", "b"]
    for place in group.places:
        span = place.literal_span
        assert sources[place.file][span.col:span.end_col] == "-10"


def test_magic_values_need_distinct_functions_and_skip_noise():
    source = (
        "def one():\n    x = 90\n    return x + 90\n"
        "def two(x):\n    logger.info(90)\n    return x + 1\n"
    )
    assert rule_groups({"r.py": source}, {"r.py": [2]}) == []
    source += "def three(x): return x * 90\n"
    groups = rule_groups({"r.py": source}, {"r.py": [7]})
    assert len(groups) == 1
    assert groups[0].operator == "literal"
    assert [p.function for p in groups[0].places] == ["one", "one", "three"]
