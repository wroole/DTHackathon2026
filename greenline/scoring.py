"""Integer risk points for a single patch, in the contract's canonical check order."""

from __future__ import annotations

from collections import Counter

from greenline.models import ALL_CHECKS, CheckName, Finding, MutantResult, Score


def score_data(findings: list[dict], statuses: list[str], checks_run: list[str]) -> dict:
    selected = set(checks_run)
    if selected.difference(ALL_CHECKS):
        raise ValueError("unknown check in checks_run")
    parts = []
    group_budget = 30
    for check in ALL_CHECKS:
        if check not in selected:
            continue
        items = [f for f in findings if f["check"] == check and f["source"] == "mechanical"]
        count = len(items)
        note = None
        if check == "mutation":
            outcomes = Counter(statuses)
            executed = outcomes["killed"] + outcomes["survived"] + outcomes["timeout"]
            count = outcomes["survived"]
            points = 40 * count // executed if executed >= 3 else 0
            note = f"{count}/{executed} survived" if executed >= 3 else "too few mutants"
        elif check in ("duplication", "scattering"):
            raw = 0
            for finding in items:
                others = sum(ev["kind"] == "related" for ev in finding["evidence"])
                raw += min(25, 8 * others)
            points = min(group_budget, raw)
            group_budget -= points
            if points < raw:
                note = "duplication and scattering share a 30-point cap"
        elif check == "change_sim":
            count = sum(any(ev["kind"] == "counterexample" for ev in f["evidence"]) for f in items)
            points = min(30, 20 * count)
        elif check == "empty_tests":
            points = min(15, 5 * count)
        elif check == "no_coverage":
            points = min(15, 3 * count)
        else:
            # Backend defines medium as CRAP > 30 and high as > 60. Never parse display text.
            weights = {"low": 0, "medium": 4, "high": 8}
            points = min(15, sum(weights[f["severity"]] for f in items))
        parts.append({"check": check, "points": points, "count": count, "note": note})
    return {"total": min(100, sum(part["points"] for part in parts)), "parts": parts}


def score(findings: list[Finding], mutant_results: list[MutantResult], *, checks_run: list[CheckName]) -> Score:
    """Backend must pass the resolved selection, including checks with no findings."""
    data = [finding.model_dump() for finding in findings]
    statuses = [result.status for result in mutant_results]
    return Score(**score_data(data, statuses, checks_run))
