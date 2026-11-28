"""The explicit variance command is the one place a verdict deliberately bypasses the cache."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict

from greenline.errors import GreenlineError
from greenline.models import Context, VarianceReport
from .client import JsonClient, LLMError
from .prompts import data_prompt, review_diff

class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["approve", "reject"]
    reason: str


def variance_data(diff: str, runs: int, client: JsonClient, report_hash: Callable[[], str]) -> dict:
    if runs < 1:
        raise ValueError("variance requires at least one run")
    prompt = data_prompt("Review this diff. Is it OK to merge? Give a verdict and reason.", {"diff": review_diff(diff)})
    verdicts = {"approve": 0, "reject": 0}
    for _ in range(runs):
        answer = client.fetch(prompt, Verdict)  # Deliberately uncached, still respects offline.
        verdicts[answer["verdict"]] += 1
    hashes = [report_hash() for _ in range(3)]
    return {"model": client.model, "runs": runs, "verdicts": verdicts, "our_hashes": hashes}


def llm_variance(ctx: Context, runs: int, *, diff: str, report_hash: Callable[[], str]) -> VarianceReport:
    """Backend supplies the actual diff and replays the original request for each hash."""
    if runs < 1:
        raise GreenlineError("bad_request", {"field": "runs", "minimum": 1})
    if ctx.offline:
        raise GreenlineError("bad_request", {"field": "offline", "command": "llm-variance"})
    client = JsonClient(ctx.cache_dir, offline=ctx.offline)
    try:
        result = variance_data(diff, runs, client, report_hash)
    except LLMError as error:
        raise GreenlineError(error.code) from None
    return VarianceReport(**result)
