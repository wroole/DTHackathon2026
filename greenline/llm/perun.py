"""The PERUN Chat Completions transport. Credentials never leave this module as diagnostics."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import typer
from dotenv import dotenv_values

MODEL = "deepseek-v4.1-flash"
SYSTEM_MESSAGE = "Answer briefly."


class LLMError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def config_file() -> Path:
    explicit = os.environ.get("GREENLINE_ENV_FILE")
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            raise LLMError("perun_config")
        return path
    # Anchor to greenline itself. The current directory can be an untrusted target repo.
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").is_file() and (checkout / ".env").is_file():
        return checkout / ".env"
    return Path(typer.get_app_dir("greenline")) / ".env"


def mutation_workers(default: int = 4) -> int:
    """How many mutants run at once: GREENLINE_MUTATION_WORKERS, else `default`.
    Read only greenline's configuration, never the analyzed repository's dotenv."""
    try:
        path = config_file()
        values = dotenv_values(path, interpolate=False) if path.is_file() else {}
        raw = os.environ.get("GREENLINE_MUTATION_WORKERS", values.get("GREENLINE_MUTATION_WORKERS"))
        if raw is None:
            return default
        value = int(raw)
        if value < 1:
            raise ValueError
        return value
    except (OSError, UnicodeError, ValueError, TypeError):
        raise LLMError("mutation_workers") from None


@dataclass(frozen=True, repr=False)
class PerunConfig:
    base_url: str
    api_key: str = field(repr=False)
    stream: bool = True  # see read(): long answers need it

    @classmethod
    def read(cls) -> "PerunConfig":
        # Read just our settings; do not export the key or change the test runner's environment.
        path = config_file()
        try:
            values = dotenv_values(path, interpolate=False) if path.is_file() else {}
        except (OSError, UnicodeError):
            raise LLMError("perun_config") from None

        def setting(name: str) -> str:
            return (os.environ.get(name, values.get(name)) or "").strip()

        # Streaming is on unless turned off: without it, the 30 s network limit applies to the whole
        # answer, and AI mutant answers for a real project take 30-75 s, so they always timed out.
        return cls(setting("PERUN_BASE_URL"), setting("PERUN_API_KEY"),
                   setting("PERUN_STREAM").lower() not in {"0", "false", "no", "off"})

    def require_credentials(self) -> None:
        if not self.api_key:
            raise LLMError("no_api_key")
        try:
            url = urlsplit(self.base_url)
            valid = (url.scheme in {"http", "https"} and url.hostname
                     and not (url.username or url.password or url.query or url.fragment))
        except ValueError:
            valid = False
        if not valid:
            raise LLMError("perun_config")

    def complete(self, model: str, prompt: str) -> str:
        self.require_credentials()
        from httpx import HTTPError
        from openai import APIError, AuthenticationError, OpenAI

        messages = [{"role": "system", "content": SYSTEM_MESSAGE}, {"role": "user", "content": prompt}]
        try:
            # The SDK owns status/connection retries and Retry-After. No outer retry of APIError.
            # Three attempts, each with bounded network time; no hidden five-minute calls.
            with OpenAI(base_url=self.base_url, api_key=self.api_key, max_retries=2, timeout=30) as sdk:
                if self.stream:
                    with sdk.chat.completions.create(model=model, messages=messages, stream=True) as chunks:
                        text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
                else:
                    reply = sdk.chat.completions.create(model=model, messages=messages)
                    text = reply.choices[0].message.content if reply.choices else None
        except AuthenticationError:
            raise LLMError("no_api_key") from None
        except (APIError, HTTPError):
            # The SDK owns the bounded retries. Never expose response bodies or request headers.
            raise LLMError("network") from None
        except (AttributeError, TypeError, ValueError, IndexError):
            raise LLMError("invalid_response") from None
        if not isinstance(text, str) or not text.strip():
            raise LLMError("invalid_response")
        return text
