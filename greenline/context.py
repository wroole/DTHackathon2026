"""Adds the code around each flagged place to the report, so a finding can show a few lines before and
after the flagged lines instead of only the flagged fragment (e.g. just `2`).

The code is read from greenline's own copy of each patch, while that copy still exists, and saved in
the report, so `greenline show report.json` can display it later without the repo.
"""
from greenline.models import CodeContext, Context, Finding, RelatedEv

AROUND_FINDING = 3   # lines shown before and after a finding's flagged lines
AROUND_RELATED = 1   # fewer for "Related" places, so ten of them don't become a wall of code
MAX_FLAGGED = 30     # a finding over a long function keeps only its first lines
MAX_LINE = 300       # characters per line, so a minified file cannot blow up the report


def _window(source: list[str], lines: tuple[int, int], around: int) -> CodeContext | None:
    first, last = lines
    if not source or first < 1 or first > len(source):
        return None
    last = min(max(first, last), len(source), first + MAX_FLAGGED - 1)
    start = max(1, first - around)
    end = min(len(source), last + around)
    return CodeContext(start=start, lines=[line[:MAX_LINE] for line in source[start - 1:end]])


def add_context(findings: list[Finding], ctx: Context) -> list[Finding]:
    """The same findings with `context` filled in wherever the file can be read."""
    worktrees = {p.name: p.worktree for p in ctx.patches}
    cache: dict[tuple[str, str], list[str]] = {}

    def source(patch: str, file: str) -> list[str]:
        key = (patch, file)
        if key not in cache:
            cache[key] = []  # deleted, binary, unreadable or outside the copy: no context shown
            root = worktrees.get(patch)
            if root is not None:
                try:
                    path = (root / file).resolve()
                    if path.is_relative_to(root.resolve()):
                        cache[key] = path.read_text(encoding="utf-8").splitlines()
                except (OSError, UnicodeDecodeError, ValueError):
                    pass
        return cache[key]

    out = []
    for f in findings:
        evidence = [ev.model_copy(update={"context": _window(source(f.patch, ev.file), ev.lines, AROUND_RELATED)})
                    if isinstance(ev, RelatedEv) else ev for ev in f.evidence]
        out.append(f.model_copy(update={
            "context": _window(source(f.patch, f.file), f.lines, AROUND_FINDING), "evidence": evidence}))
    return out
