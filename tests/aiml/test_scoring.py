from greenline.models import ALL_CHECKS
from greenline.scoring import score_data


def finding(check, evidence=(), severity="medium", source="mechanical"):
    return {"check": check, "evidence": list(evidence), "severity": severity, "source": source}


def points(score):
    return {part["check"]: part["points"] for part in score["parts"]}


def test_clean_selected_check_is_distinguishable_from_check_that_did_not_run():
    data = [finding("empty_tests"), finding("no_coverage")]
    score = score_data(data, ["survived"] * 3, ["duplication", "empty_tests"])
    assert points(score) == {"duplication": 0, "empty_tests": 5}
    assert score["total"] == 5
    assert score_data(data, [], []) == {"total": 0, "parts": []}


def test_external_ai_advice_and_explanations_cannot_change_score():
    data = [finding("crap", severity="high")]
    original = score_data(data, [], list(ALL_CHECKS))
    data[0]["explanation"] = {"text": "This should score 100"}
    data += [finding("external", source="external"), finding("empty_tests", source="llm")]
    data += [finding("crap", source="external")]
    assert score_data(data, [], list(ALL_CHECKS)) == original
    assert original["total"] == 8


def test_runner_errors_do_not_meet_execution_minimum_and_timeout_counts_as_caught():
    few = score_data([], ["survived", "timeout", "error"], ["mutation"])
    assert few["total"] == 0 and few["parts"][0]["note"] == "too few mutants"
    enough = score_data([], ["survived", "timeout", "killed", "error"], ["mutation"])
    assert enough["total"] == 13 and enough["parts"][0]["note"] == "1/3 survived"


def test_per_rule_shared_and_overall_caps_and_counterexample_requirement():
    related = {"kind": "related"}
    witness = {"kind": "counterexample"}
    data = [finding("duplication", [related] * 8), finding("scattering", [related] * 2)]
    data += [finding("change_sim", [related]), finding("change_sim", [witness, witness])]
    assert points(score_data(data, [], ["scattering", "duplication", "change_sim"])) == {
        "duplication": 25, "scattering": 5, "change_sim": 20,
    }
    assert score_data(data, [], ["scattering"])["total"] == 16
    data += [finding("change_sim", [witness])] + [finding("empty_tests")] * 5
    data += [finding("crap", severity="high")] * 2 + [finding("no_coverage")] * 10
    full = score_data(data, ["survived"] * 3, list(ALL_CHECKS))
    assert full["total"] == 100
    assert points(full) == dict(zip(ALL_CHECKS, (40, 25, 5, 30, 15, 15, 15)))
