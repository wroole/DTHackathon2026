"""Per-finding cached explanations. The caller enables this only for request.explain."""

from __future__ import annotations

import re
import tokenize
from itertools import islice
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from greenline.errors import GreenlineError
from greenline.models import Context, Explanation, Finding
from .client import JsonClient, LLMError
from .prompts import explanation_prompt, sensitive_file
from .scheduler import parallel_map


class ExplanationAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)


def _source_context(root: Path, file: str, first: int, last: int) -> str:
    try:
        relative = Path(file)
        if relative.anchor or ".." in relative.parts or sensitive_file(file) or relative.suffix != ".py":
            return ""
        path = (root / relative).resolve()
        if sensitive_file(path.relative_to(root.resolve()).as_posix()) or not path.is_file():
            return ""
        with tokenize.open(path) as source:
            return "\n".join(line.rstrip("\r\n") for line in islice(source, max(0, first - 4), last + 3))
    except (OSError, RuntimeError, ValueError, SyntaxError):
        return ""  # Imported findings do not always have a readable surrounding source file.


def explain_records(findings: list[dict], worktrees: dict[str, Path], client: JsonClient,
                    on_done=None, on_result=None, prefer=None) -> list[dict]:
    def explain_one(finding):
        file = finding["file"]
        first, last = finding["lines"]
        root = worktrees.get(finding["patch"])
        context = _source_context(root, file, first, last) if root is not None else ""
        prompt = explanation_prompt(finding, context)
        citation = re.compile(re.escape(f"{file}:{first}") + r"(?!\d)")

        def ask(text):
            return client.complete_json(text, ExplanationAnswer,
                                        accept=lambda data: citation.search(data["text"]) is not None)
        try:
            try:
                answer = ask(prompt)
            except LLMError as error:
                if error.code != "invalid_response":
                    raise
                answer = ask(prompt)  # a rejected answer isn't saved, so this is a fresh second try
        except LLMError as error:
            if error.code in {"no_api_key", "perun_config", "network", "cache_error"}:
                raise
            raise LLMError("explain_failed") from None
        explanation = {
            "text": answer["text"], "model": client.model,
            "prompt_hash": client.prompt_hash(prompt, ExplanationAnswer),
        }
        return dict(finding, explanation=explanation)
    return parallel_map(findings, explain_one, on_done=on_done, on_result=on_result, prefer=prefer)


def explain_findings(findings: list[Finding], ctx: Context, on_done=None, on_each=None,
                     first=None) -> list[Finding]:
    """`on_each(finding_id, explanation)` is called as soon as each answer arrives; `first()` returns
    finding ids to explain before the others (asked again whenever a request slot frees up)."""
    worktrees = {patch.name: patch.worktree for patch in ctx.patches}
    position = {f.id: i for i, f in enumerate(findings)}

    def arrived(record):
        if on_each is not None:
            on_each(record["id"], Explanation(**record["explanation"]))

    def prefer():
        return [position[i] for i in first() if i in position] if first is not None else []
    try:
        client = JsonClient(ctx.cache_dir)
        records = explain_records([f.model_dump(mode="json") for f in findings], worktrees, client, on_done,
                                  on_result=arrived, prefer=prefer)
    except LLMError as error:
        raise GreenlineError(error.code) from None
    result = []
    for finding, record in zip(findings, records):
        explanation = Explanation(**record["explanation"])
        result.append(finding.model_copy(update={"explanation": explanation}))
    return result
