"""Validated JSON completions. Only an explicit cold online request needs the SDK or a key."""

import hashlib
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .perun import MODEL, SYSTEM_MESSAGE, LLMError, PerunConfig
from .prompts import PROMPT_VERSION, clean_data, redact


class JsonClient:
    def __init__(
        self,
        cache_dir: Path,
        offline: bool = False,
        model: str | None = None,
        transport: Callable[[str, str], str] | None = None,
    ):
        self.directory = cache_dir / "llm"
        self.offline = offline
        self.model = model or MODEL
        self._config = PerunConfig.read()
        self.transport = transport if transport is not None else self._config.complete

    def request_text(self, prompt: str, schema: type[BaseModel]) -> str:
        definition = json.dumps(schema.model_json_schema(), sort_keys=True, separators=(",", ":"))
        return "Expected JSON schema: " + definition + "\n" + redact(prompt, self._config.api_key)

    def prompt_hash(self, prompt: str, schema: type[BaseModel]) -> str:
        parts = ["perun/chat/completions", self.model, SYSTEM_MESSAGE, PROMPT_VERSION, self.request_text(prompt, schema)]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode("utf-8")).hexdigest()

    def validate(self, text: str, schema: type[BaseModel], accept=None) -> dict:
        try:
            answer = schema.model_validate_json(text, strict=True).model_dump(mode="json")
        except ValidationError:
            raise LLMError("invalid_response") from None
        if clean_data(answer, self._config.api_key) != answer or (accept is not None and not accept(answer)):
            raise LLMError("invalid_response")
        return answer

    def fetch(self, prompt: str, schema: type[BaseModel], accept=None) -> dict:
        if self.offline:
            raise LLMError("offline_cache_miss")
        text = self.request_text(prompt, schema)
        for attempt in range(2):
            try:
                reply = self.transport(self.model, text)
                return self.validate(reply, schema, accept)
            except (ConnectionError, TimeoutError):
                if attempt == 1:
                    raise LLMError("network") from None

    def complete_json(self, prompt: str, schema: type[BaseModel], accept=None) -> dict:
        path = self.directory / (self.prompt_hash(prompt, schema) + ".json")
        try:
            return self.validate(path.read_text(encoding="utf-8"), schema, accept)
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise LLMError("cache_error") from None

        answer = self.fetch(prompt, schema, accept)
        # Publish a complete file. Concurrent requests all read the first valid answer.
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=self.directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(answer, stream, sort_keys=True, ensure_ascii=True)
                try:
                    os.link(name, path)
                except FileExistsError:
                    pass
            finally:
                Path(name).unlink(missing_ok=True)
            return self.validate(path.read_text(encoding="utf-8"), schema, accept)
        except (OSError, UnicodeError):
            raise LLMError("cache_error") from None
