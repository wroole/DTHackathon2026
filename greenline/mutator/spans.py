"""Positions in the original source: 1-based lines, half-open character columns."""

import ast
import io
import re
import tokenize
import warnings
from bisect import bisect_left
from pathlib import Path
from typing import NamedTuple


class Span(NamedTuple):
    line: int
    col: int
    end_line: int
    end_col: int


def read_source(root: Path, file: str) -> str:
    relative = Path(file)
    path = (root / relative).resolve()
    if relative.anchor or ".." in relative.parts or not path.is_relative_to(root.resolve()):
        raise ValueError("source outside worktree")
    if not path.is_file():
        raise ValueError("not a regular source file")

    data = path.read_bytes()
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding)


class SourceSpans:
    def __init__(self, source: str):
        self.source = source
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            self.tree = ast.parse(source)
        self.line_starts = [0]
        for newline in re.finditer(r"\r\n?|\n", source):
            self.line_starts.append(newline.end())

        reader = io.StringIO(source, newline=None).readline
        self.tokens = list(tokenize.generate_tokens(reader))
        self.token_starts = [token.start for token in self.tokens]

    def character_col(self, line: int, byte_col: int) -> int:
        # AST columns count UTF-8 bytes, even for files with another coding cookie.
        start = self.line_starts[line - 1]
        end = self.line_starts[line] if line < len(self.line_starts) else len(self.source)
        text = self.source[start:end]
        if text.isascii():
            return byte_col
        prefix = text.encode("utf-8")[:byte_col]
        return len(prefix.decode("utf-8"))

    def node_span(self, node: ast.expr | ast.stmt) -> Span:
        return Span(
            node.lineno,
            self.character_col(node.lineno, node.col_offset),
            node.end_lineno,
            self.character_col(node.end_lineno, node.end_col_offset),
        )

    def operator_between(
        self,
        spelling: str,
        start: tuple[int, int],
        end: tuple[int, int],
    ) -> Span | None:
        index = bisect_left(self.token_starts, start)
        while index < len(self.tokens):
            token = self.tokens[index]
            if token.start >= end:
                break
            # Python's tokenizer returns NAME for `and`, `or`, and `not`.
            if token.type in (tokenize.OP, tokenize.NAME) and token.string == spelling:
                if token.end <= end:
                    return Span(*token.start, *token.end)
            index += 1
        return None

    def offsets(self, span: Span) -> tuple[int, int]:
        start = self.line_starts[span.line - 1] + span.col
        end = self.line_starts[span.end_line - 1] + span.end_col
        return start, end

    def text(self, span: Span) -> str:
        start, end = self.offsets(span)
        return self.source[start:end]

    def replace(self, span: Span, replacement: str) -> str:
        start, end = self.offsets(span)
        return self.source[:start] + replacement + self.source[end:]
