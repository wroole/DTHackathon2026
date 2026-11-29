"""The selected generator, mechanical execution and explanations share the production API."""
import json

import pytest

from greenline import api
from greenline.models import AnalysisRequest


def transport(calls):
    def answer(self, model, prompt):
        data = json.loads(prompt.splitlines()[-2])
        calls.append(data)
        if data.get("request_type") == "mutation_proposals":
            proposals = []
            for target in data["targets"]:
                original = target["original"]
                if target["kind"] == "expression" and original in ("a + b", "total"):
                    proposals.append(dict(target_id=target["target_id"],
                        replacement="b + a" if original == "a + b" else "total + 0",
                        bug_description="Changes the calculation"))
            return json.dumps({"proposals": proposals})
        return json.dumps({"text": f"Check {data['file']}:{data['lines'][0]}"})
    return answer


@pytest.mark.parametrize("generator", ["rule", "llm"])
@pytest.mark.parametrize("explain", [False, True])
def test_generator_and_explanations_are_independent(tiny_repo, tmp_path, monkeypatch, generator, explain):
    calls = []
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", transport(calls))
    (tiny_repo / "tests/test_empty.py").write_text("def test_empty():\n    pass\n")
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["mutation", "empty_tests"],
        mutation_generator=generator, explain=explain, max_mutants=1, cache_dir=tmp_path / "cache")
    report = api.analyze(request)
    assert report.request.mutation_generator == generator
    assert report.findings and all((f.explanation is not None) == explain for f in report.findings)
    proposals = [c for c in calls if c.get("request_type") == "mutation_proposals"]
    assert bool(proposals) == (generator == "llm")
    if generator == "rule" and not explain:
        assert not calls
    if generator == "llm":
        mutant = next(f for f in report.findings if f.check == "mutation")
        assert mutant.source == "mechanical" and mutant.evidence[0].origin == "llm"
        assert mutant.evidence[0].tests and "b + a" in mutant.evidence[0].diff
        # A repeated run reuses exactly the same saved proposal and explanation: no new AI calls.
        before = len(calls)
        warm = api.analyze(request)
        assert len(calls) == before and warm.hash == report.hash and warm.scores == report.scores


def test_compare_uses_one_execution_queue_and_equal_shas_reuse_llm(tiny_repo, tmp_path, monkeypatch):
    calls, queues = [], []
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", transport(calls))
    real = api.engine.execute
    def execute(specs, ctx, on_progress):
        queues.append({s.patch for s in specs})
        return real(specs, ctx, on_progress)
    monkeypatch.setattr(api.engine, "execute", execute)
    request = AnalysisRequest(repo=tiny_repo, base="", refs=["main", "patch"], checks=["mutation"],
        mutation_generator="llm", max_mutants=1, cache_dir=tmp_path / "cache")
    report = api.analyze(request)
    assert queues == [{"A", "B"}]
    assert {f.patch for f in report.findings} == {"A", "B"}
    assert report.meta["analysis"]["patches"]["A"]["mutation"]["budget"] == 1
    assert report.meta["analysis"]["patches"]["B"]["mutation"]["budget"] == 1
    calls.clear()
    queues.clear()
    same = api.analyze(request.model_copy(update={"refs": ["main", "main"]}))
    assert same.meta["analysis"]["same_revision"] and queues == [{"A"}]
    assert not calls  # A/main proposals are warm; B is the same physical experiment


def test_report_is_shown_before_explanations_and_the_opened_finding_goes_first(tiny_repo, tmp_path, monkeypatch):
    import threading
    calls, events = [], []
    answer, both_started = transport(calls), threading.Barrier(2, timeout=5)

    def held(self, model, prompt):  # the first two requests wait for each other: both slots are filled
        reply = answer(self, model, prompt)
        if len(calls) <= 2:
            both_started.wait()
        return reply
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", held)
    for name in ("test_empty", "test_also_empty", "test_third_empty", "test_fourth_empty"):
        (tiny_repo / f"tests/{name}.py").write_text(f"def {name}():\n    pass\n")
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["mutation", "empty_tests"],
        explain=True, max_mutants=1, cache_dir=tmp_path / "cache")
    shown = []

    def on_report(report):
        shown.append(report)
        events.append(("report", len(calls)))
    final = api.analyze(request, on_report=on_report,
                        on_explained=lambda fid, explanation: events.append((fid, explanation)),
                        explain_first=lambda: [shown[0].findings[-1].id])  # the user opened the last one
    preview, = shown
    assert len(preview.findings) >= 3 and all(f.explanation is None for f in preview.findings)
    assert events[0] == ("report", 0)  # the report came before any AI request
    assert preview.hash == final.hash and preview.scores == final.scores  # AI is advice only
    arrived = dict(events[1:])
    assert arrived == {f.id: f.explanation for f in final.findings}  # every finding, once each
    opened = preview.findings[-1]
    assert opened.file in {c["file"] for c in calls[:2]}  # sent in the first pair, not last


def test_screen_gets_the_report_early_and_leaving_stops_the_remaining_requests(tiny_repo, tmp_path, monkeypatch):
    import time
    from io import StringIO

    from rich.console import Console

    from greenline.cli import _analyze_request
    from greenline.errors import GreenlineError
    from greenline.render.live import LiveExplanations
    from greenline.render.progress import run_in_screen
    from greenline.render.screen import Screen

    calls = []
    answer = transport(calls)

    def slow(self, model, prompt):
        time.sleep(0.4)
        return answer(self, model, prompt)
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", slow)
    for i in range(6):
        (tiny_repo / f"tests/test_empty_{i}.py").write_text(f"def test_empty_{i}():\n    pass\n")
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["empty_tests"],
                              explain=True, cache_dir=tmp_path / "cache")
    console = Console(width=100, height=24, file=StringIO(), color_system=None, legacy_windows=False)
    console.update_screen = lambda frame, *, region: None
    live = LiveExplanations()
    report = run_in_screen(Screen(console, lambda timeout: None),
                           lambda progress: _analyze_request(request, progress, live), live)
    assert len(report.findings) == 6 and all(f.explanation is None for f in report.findings)
    assert live.active and not live.state()[1]  # explanations are still loading in the background
    live.stop()
    assert live.state()[1] and len(calls) < 6   # stopped early: not every request was sent
    error = live._future.exception()
    assert isinstance(error, GreenlineError) and error.code == "cancelled"


def _empty_tests(repo, count):
    for i in range(count):
        (repo / f"tests/test_empty_{i}.py").write_text(f"def test_empty_{i}():\n    pass\n")


def test_terminal_text_waits_only_for_the_explanations_it_shows(tiny_repo, tmp_path, monkeypatch):
    import time

    from greenline.cli import _analyze_streaming

    calls = []
    answer = transport(calls)

    def slow(self, model, prompt):
        time.sleep(0.3)
        return answer(self, model, prompt)
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", slow)
    _empty_tests(tiny_repo, 8)
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["empty_tests"],
                              explain=True, cache_dir=tmp_path / "cache")
    printed = []

    def print_early(preview, live):  # like the text output: shows the last two findings as cards
        shown = preview.findings[-2:]
        for f in reversed(shown):
            live.want(f.id)
        printed.extend(live.wait(f) for f in shown)
    report = _analyze_streaming(request, None, print_early)
    assert [f.explanation is not None for f in printed] == [True, True]  # the shown cards were explained
    assert len(calls) < 8                                     # the unshown rest was not all requested
    assert all(f.explanation is None for f in report.findings)  # the report printed, same scores
    assert report.findings[-1].id == printed[-1].id


def test_terminal_text_still_reports_a_missing_key(tiny_repo, tmp_path, monkeypatch):
    from greenline.cli import _analyze_streaming
    from greenline.errors import GreenlineError
    from greenline.llm.perun import LLMError

    def rejected(self, model, prompt):
        raise LLMError("no_api_key")
    monkeypatch.setattr("greenline.llm.perun.PerunConfig.complete", rejected)
    _empty_tests(tiny_repo, 3)
    request = AnalysisRequest(repo=tiny_repo, base="", refs=[], checks=["empty_tests"],
                              explain=True, cache_dir=tmp_path / "cache")
    printed = []
    with pytest.raises(GreenlineError) as error:
        _analyze_streaming(request, None, lambda preview, live: printed.extend(live.wait(f) for f in preview.findings))
    assert error.value.code == "no_api_key" and len(printed) == 3  # the findings still printed first
