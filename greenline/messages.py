"""All user-facing strings, help texts, verdicts, and error messages for greenline."""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# CLI Help & Descriptions
# ---------------------------------------------------------------------------
APP_EPILOG = (
    "Each command has its own options. See them with: greenline check --help "
    "(also compare, show, llm-variance, bench)."
)
APP_HELP = (
    "Expose where a passing green CI hides duplicated rules, weak tests, "
    "and maintainability risk. Run greenline with no arguments in a terminal "
    "to choose a repository and action."
)

CMD_CHECK_HELP = (
    "Check the full Python project. With no REF, use the working tree, including uncommitted files. "
    "Pass a Git revision to check its committed contents instead.\n\n"
    "Examples: greenline check --checks empty_tests; greenline check HEAD~1"
)

CMD_COMPARE_HELP = (
    "Compare two complete Git revisions: baseline A → candidate B. Each version runs its own selected checks.\n\n"
    "Example: greenline compare main~5 main --checks mutation,duplication"
)

CMD_SHOW_HELP = (
    "Re-render a saved JSON report with no git, test, or LLM calls.\n\n"
    "Example: greenline show report.json --format md --severity high"
)

CMD_LLM_VARIANCE_HELP = (
    "Measure LLM reviewer inconsistency vs deterministic greenline hashes.\n\n"
    "Example: greenline llm-variance patch-b --runs 10"
)

CMD_BENCH_HELP = (
    "Run greenline's benchmark evaluation on a task dataset.\n\n"
    "Example: greenline bench ./bench"
)

# ---------------------------------------------------------------------------
# Flag Help Texts
# ---------------------------------------------------------------------------
HELP_REPO = "Path to the git repository to analyze."
HELP_BASE = "Base branch or commit to diff against (default: main)."
HELP_REF = "Optional branch, tag, commit SHA or revision expression. Omit for the working tree."
HELP_REF_A = "Baseline revision (A): branch, tag, SHA or expression such as main~5."
HELP_REF_B = "Candidate revision (B) to compare with A."
HELP_CHECKS = (
    "Comma-separated checks to RUN: mutation,duplication,scattering,"
    "change_sim,empty_tests,crap,no_coverage."
)
HELP_EXPLAIN = "Explain every finding with Perun / deepseek-v4.1-flash (PERUN_API_KEY in .env or warm cache)."
HELP_SEED = "Deterministic seed for mutation selection and hypothesis."
HELP_MAX_MUTANTS = "Manual mutation limit per version (1–1000). Default: Auto, calculated after coverage."
HELP_CACHE_DIR = "Override LLM/analysis cache directory."
HELP_IMPORT_SARIF = "Import external SARIF 2.1.0 file (Ruff, Semgrep, Sonar). Repeatable."
HELP_PROJECT_DIR = "Check this entire repo-relative project folder and run its tests there (default: whole repository)."
LAUNCH_VIEW_HELP = ("interactive (-i): a full-screen list of findings you move through with the arrow keys, "
                    "the same as `greenline check ... -i`. text, json, md, sarif: the report as a scrollable page.")
HELP_FORMAT = "Output format: text, json, md, or sarif. JSON saves the complete report, including hidden findings."
HELP_INTERACTIVE = "Open interactive terminal finding browser (disabled when piped)."
HELP_QUIET = "Single-line summary output for CI logs."
HELP_VERBOSE = "Show all finding cards, full evidence, score formula breakdown, and hash."
HELP_ONLY = "Display filter: comma-separated evidence kinds (mutant,related,counterexample,explanation)."
HELP_SHOW_CHECKS = "Display filter: show only findings from these checks (does not change score)."
HELP_SEVERITY = "Display filter: minimum severity to show (low, medium, high)."
HELP_FILE = "Display filter: glob pattern on repo-relative file path (e.g. 'dispatch/*.py')."
HELP_TOP = "Display filter: show only the first N findings after sorting."
HELP_FINDING = "Display filter: inspect one finding in full detail by its id or the start of it (e.g. 3f9a2c)."
HELP_SOURCE = "Display filter: mechanical (proven), llm (AI, not verified) or external (imported SARIF)."
HELP_PATCH = "Display filter: only the findings of one patch (A or B when comparing)."
HELP_SEARCH = ("Display filter: show findings that contain every word, searched in file:line, check, "
               "severity, why, rule, snippet and id (e.g. 'routes.py:42' or 'mutation >=').")
HELP_FAIL_ABOVE = "Exit 1 if the completed check or candidate B exceeds N. An incomplete analysis exits 2."
HELP_NO_COLOR = "Disable colored output (also respects NO_COLOR env var)."
HELP_DEBUG = "Show tracebacks on unexpected errors."
HELP_RUNS = "Number of uncached LLM review runs to compare."

# ---------------------------------------------------------------------------
# Check Labels & Display Metadata
# ---------------------------------------------------------------------------
CHECK_LABELS: dict[str, str] = {
    "mutation": "Mutation",
    "duplication": "Duplication",
    "scattering": "Scattering",
    "change_sim": "Change Sim",
    "empty_tests": "Empty Tests",
    "crap": "CRAP Score",
    "no_coverage": "No Coverage",
    "external": "External SARIF",
}

STAGE_LABELS: dict[str, str] = {  # the step names from before full-project analysis
    "worktree": "Preparing a copy of the code",
    "coverage": "Building line coverage map",
    "candidates": "Finding covered mutation candidates",  # internal; not shown as a step on screen
    "ai_mutants": "Generating AI mutants",
    "mutation_budget": "Mutation budget",  # internal; not shown as a step on screen
    "mutation": "Running mutation tests",
    "checks": "Running maintainability checks",
    "explain": "Generating AI explanations",
}
STAGE_DETAILS: dict[str, str] = {  # shown under a step while it runs
    "coverage": "pytest runs your test suite under coverage to record which tests run each line. "
                "This step takes about as long as your tests.",
}
STAGE_RUNNING = {"coverage": "running your tests (pytest + coverage)"}  # the one-line CLI progress
COVERAGE_LINE = "Line coverage{side}: {tests} · {executed} tests run · {covered} function statements covered"
HIDDEN_STAGES = ("candidates", "mutation_budget")  # bookkeeping steps that finish instantly

MUTATION_VARIANTS = "Mutations variants"
MUTATION_VARIANT_LABELS = {"rule": "Rule-based", "llm": "LLM-generated"}
MUTATION_VARIANTS_HELP = "Select Rule-based mutations or Perun-generated mutations; AI explanations are independent."

# ---------------------------------------------------------------------------
# Verdicts, Labels & Hints
# ---------------------------------------------------------------------------
VERDICT_MUTATION_LIES = "Surviving mutants: {survived} · Risk {score}/100"
VERDICT_COMPARE_RISK = "Patch {worst} carries higher risk ({worst_score}/100 vs {best} {best_score}/100)"
VERDICT_EQUAL = "Patches A and B have the same risk score ({score}/100)"
VERDICT_CLEAN = "Clean: no maintainability lies detected · Risk {score}/100"
VERDICT_ISSUES = "Maintainability risks found ({count} findings) · Risk {score}/100"
VERDICT_QUIET = "{verdict} | score={score} | findings={findings} | exit={exit_code}"
NOT_AVAILABLE = "Not available"
CHECK_SUMMARY = "Full-project check"
COMPARE_SUMMARY = "Project comparison · A → B"
CHECK_INCOMPLETE = "Analysis incomplete"
COMPARE_INCOMPLETE = "Comparison incomplete"
SAME_REVISION = "Both references resolve to the same revision."
MEASURED_RISK = "Measured risk: A {a}/100 → B {b}/100"
NO_SELECTED_FINDINGS = "No findings from the selected checks."
NO_MEASURED_FINDINGS = "No findings from the checks that completed."
LEGACY_MEASUREMENTS = "Full-project measurements: Not available in this saved report."
REF_CLAMPED = ("Warning ({side}): requested {requested}, but only {steps} first-parent steps are available "
               "locally. Using {effective} ({sha}).")
SMALL_SAMPLE = "{side}: small mutation sample (fewer than three killed or survived)."
MUTATION_PARTIAL = "{side}: mutation outcomes unavailable ({timeout} timed out, {error} errors)."
SKIPPED_REASON = "{side} · {checks} skipped: {reason}."
TEST_STATES = {"passed": "Tests passed", "failed": "Tests failed", "no_tests_collected": "No tests collected",
               "no_tests_executed": "No tests executed", "environment_error": "Test environment error",
               "timed_out": "Analysis timed out", "not_requested": "Tests not requested", "not_run": "Tests not run"}
SKIP_REASONS = {**TEST_STATES, "no_python_files": "No Python files found", "project_missing": "Project folder missing",
                "no_coverage_data": "No coverage data", "no_covered_candidates": "No covered mutation candidates",
                "unavailable": "Check unavailable"}
OVERVIEW_HINT = "↑↓ Scroll   → or Space Findings   Esc Back   Q Quit"
PROGRESS_COUNT = "{done} of {total} done"
PROGRESS_BUDGET = "Selected {done} mutants · budget {total}"
METRIC_COLUMNS = ("Measurement", "Result", "Δ B−A")
METRIC_LABELS = {"files": "Python files", "risk": "Measured risk", "tests": "Tests", "collected": "Tests collected",
                 "executed_tests": "Tests executed", "coverage": "Function statements covered", "checks": "Checks run"}
MUTATION_METRICS = {"eligible_candidates": "Eligible candidates", "covering_tests": "Covering tests",
                    "executed": "Mutations run", "killed": "Killed", "survived": "Survived",
                    "timeout": "Timed out", "error": "Errors"}
BUSY_HINT = "Esc Cancel   Q Quit"
BUSY_CANCELLING = "Cancelling analysis and cleaning up…"

SUMMARY_LINE = "Summary: {high} HIGH · {med} MED · {low} LOW  |  Checks: {checks}"
BY_CHECK_LINE = "By check: {groups}"  # e.g. "Mutation 2 (2 high) · Duplication 2 (1 high · 1 medium)"
EXTERNAL_GROUP_HEADER = "From {tool} (imported) · not scored"
AI_FINDING_BADGE = "AI suggestion, not proven"
AI_EXPLANATION_HEADER = "AI explanation, not verified · {model}"
# Explanations that arrive while the full-screen list is already open
LIVE_EXPLAIN_PROGRESS = "AI explanations {done}/{total}"
LIVE_EXPLAIN_TITLE = "AI explanation"
LIVE_EXPLAIN_LOADING = "Loading… this finding was moved to the front of the queue."
LIVE_EXPLAIN_FAILED = "AI explanations stopped: {error}"
LIVE_EXPLAIN_STOPPING = "Stopping AI explanations…"
EXPLANATION_MARKER_HINT = "ⓘ = AI explanation attached"

PARTIAL_CHECKS_NOTE = "score from {run} of {total} checks ({checks})"
FILTERED_COUNT_NOTE = "showing {shown} of {total} findings"
STUB_MODE_NOTICE = "Fixture preview: no repository analysis was run."
STUB_BADGE = "Fixture preview"
PARTIAL_BADGE = "Partial report"
INCOMPLETE_EMPTY = "No findings from the implemented checks."
PLACEHOLDER_SCORE = "Placeholder score."
STUB_VARIANCE_NOTICE = "Fixture preview: no live reviews or repeated analyses were run."
BENCH_EMPTY = "No benchmark measurements were returned."
EMPTY_REPORT_MESSAGE = "No findings to display. All requested checks passed cleanly."
FILTERED_EMPTY_MESSAGE = "No findings match the display filters."

FOOTER_RERUN_HINT = "Re-run with --verbose for full cards & score formula, or -i to browse interactively."
FOOTER_EXPLAIN_HINT = "Add --explain to generate per-finding explanations (requires PERUN_API_KEY)."

# ---------------------------------------------------------------------------
# Markdown Export Labels
# ---------------------------------------------------------------------------
MD_TRUNCATION_NOTICE = "... {remaining} more findings omitted to stay within GitHub PR comment limits (see full JSON/SARIF report)."
MD_TITLE = "## greenline Maintainability Risk Report"

# ---------------------------------------------------------------------------
# Interactive Mode Prompts & Keys
# ---------------------------------------------------------------------------
LAUNCH_HEADER = "Workspace"
LAUNCH_HINT = "↑↓ Move   ←→ Change   Space Open   R Run   Q Quit"
LAUNCH_ACTION = "Action"
LAUNCH_REPO = "Repository"
LAUNCH_SOURCE = "Source"
WORKING_TREE = "Working tree"
GIT_REVISION = "Git revision"
LAUNCH_REF = "Ref to check"
LAUNCH_REF_A = "First ref (A)"  # the start menu uses the names from before full-project analysis
LAUNCH_REF_B = "Second ref (B)"
COLUMN_A = "Baseline (A)"  # the measurement table compares a baseline with a candidate
COLUMN_B = "Candidate (B)"
LAUNCH_CACHE = "Cache directory"
LAUNCH_WORKING_TREE = "working tree"  # "Ref to check" value: your files as they are now
LAUNCH_MUTANTS_AUTO = "auto"  # "Max mutants" value: greenline picks the number
LAUNCH_CHECK_REF_HELP = ("working tree = your files as they are now, uncommitted changes included. "
                         "←→ for HEAD and other refs, Space to type a branch or commit.")
LAUNCH_MAX_MUTANTS_HELP = "auto = picked from your tests. Back to auto: Delete/Backspace, ← below 1, or empty."
LAUNCH_MAX_MUTANTS_EDIT = "A number {lo}–{hi}, or leave empty (or type auto) for auto."
ACTION_LABELS = {"check": "check · Full project", "compare": "compare · A → B", "show": "show · Saved report"}
LAUNCH_REPORT = "Saved report"
LAUNCH_CHECKS = "Checks to run"
LAUNCH_EXPLAIN = "AI explanations"
LAUNCH_OUTPUT = "Show results as"
LAUNCH_DISPLAY = "Display options"
LAUNCH_MODE = "Verbosity"
LAUNCH_VISIBLE = "Visible checks"
LAUNCH_EVIDENCE = "Evidence kinds"
LAUNCH_TOP = "Finding limit"
LAUNCH_FILE = "File glob"
LAUNCH_FINDING = "Finding ID"
LAUNCH_SEARCH = "Search"
LAUNCH_SOURCE = "Finding source"
LAUNCH_NO_COLOR = "No color"
LAUNCH_DISPLAY_HINT = "↑↓ Move   ←→ Change   Space Edit   Delete/Backspace Reset   Esc Back"
LAUNCH_DISPLAY_HELP = "Display filters change the view only. JSON keeps the complete report."
LAUNCH_REF_HINT = "←→ Common refs   Space Edit a branch, tag, SHA or main~N"
LAUNCH_SOURCE_HELP = "Working tree includes uncommitted files. Git revision checks a saved commit."
LAUNCH_SEED = "Seed"
LAUNCH_BUDGET = "Mutation budget"
BUDGET_AUTO = "Auto"
BUDGET_MANUAL = "Manual"
LAUNCH_MAX_MUTANTS = "Max mutants"
LAUNCH_BUDGET_HELP = "Auto after coverage: max(20, ceil(10 × √covering tests)), capped by candidates."
LAUNCH_GATE = "Fail above"
LAUNCH_SARIF = "Import SARIF"
LAUNCH_PROJECT_DIR = "Project folder"
LAUNCH_WHOLE_REPO = "whole repo"
LAUNCH_PROJECT_DIR_HELP = ("Only for repos that hold several projects: the folder of the Python project to check, "
                           "e.g. fastapi_app. Space to type it, Delete to go back to the whole repo.")
LAUNCH_RUN = "Run"
LAUNCH_READY = "Space to browse folders. Press R to run with the settings below."
LAUNCH_ACTION_HELP = "Check a full project, compare baseline A → candidate B, or open a saved report."
LAUNCH_DEFAULT = "default"
LAUNCH_OFF = "off"
LAUNCH_NONE = "none"
LAUNCH_CURRENT = "Use this directory"
LAUNCH_PARENT = "..  Parent directory"
LAUNCH_PICK_HINT = "↑↓ Move   → Open   ← Parent   Space Select   / Path   Esc Back"
LAUNCH_PICK_ERROR = "Cannot open that directory. Choose another path."
LAUNCH_BAD_PATH = "Choose an existing directory or matching file."
LAUNCH_SELECT_CHECK = "Select at least one check to run."
LAUNCH_CHECK_HINT = "↑↓ Move   Space Toggle   A All/none   ← or Esc Back"
LAUNCH_CHECK_HELP = "Select the checks to run. Display filters are separate."
LAUNCH_EDIT_HINT = "Type a value   ←→ Cursor   Ctrl+U Clear   Tab Save   Esc Cancel"
LAUNCH_VALUE_ERROR = "Enter a value within the displayed range."
LAUNCH_OPTION_HINT = "←→ Adjust   Space Edit   Delete/Backspace Reset"
LAUNCH_PICK_OPTION = "Space Browse   Delete Clear"
LAUNCH_BUSY = "Running"
LAUNCH_LOADING = "Preparing report…"
LAUNCH_SCREEN_ERROR = "This UI needs a terminal with an alternate screen. Open Windows Terminal or a Linux terminal."
LAUNCH_NEEDS_TERMINAL = (
    "The launcher needs an interactive terminal. Use 'greenline check --repo PATH' "
    "to run directly, or 'greenline --help' for all commands."
)

INTERACTIVE_HEADER = "Findings"
INTERACTIVE_HINT = "↑↓ Move   → Inspect   / Search   Esc Back   Q Quit"
INTERACTIVE_HINT_MEASUREMENTS = "↑↓ Move   → Inspect   / Search   M Measurements   Esc Back   Q Quit"
CLEAR_FILTERS_HINT = "X Clear filters"
# Asked before leaving results that exist only on screen; the safe choice is first and the default,
# so pressing Esc or Enter repeatedly never discards them.
LEAVE_BACK_TITLE = "Leave these results?"
LEAVE_QUIT_TITLE = "Quit greenline?"
LEAVE_HELP = "Not saved: getting them back means running the analysis again. Keep a copy with the json view."
LEAVE_STAY = "Stay on the results"
LEAVE_BACK = "Discard the results and go back to the settings"
LEAVE_QUIT = "Discard the results and quit"
SEARCH_TITLE = "Search"
SEARCH_PLACEHOLDER = "Press / or ↑ to search file:line, check, text or ID"
SEARCH_MATCHES = "{shown} of {total}"
SEARCH_HINT = "Type to search   ←→ Cursor   ↓ or Enter Findings   Ctrl+U Clear   Esc Clear/Leave"
FILTER_ALL = "all"
# The search bar's lower border: key, name and the current value of each in-view filter.
FILTER_KEYS = {"check": ("C", "Check"), "severity": ("F", "Severity"), "file": ("D", "File"),
               "source": ("S", "Source"), "patch": ("P", "Patch")}
FILTER_TITLES = {"check": "Findings by check", "severity": "Show only severity", "file": "Findings by file",
                 "source": "Findings by source", "patch": "Findings by patch"}
FILTER_HELP = {"check": "How many findings each check produced, by severity. Select one to show only that check.",
               "severity": "Show only one severity. The numbers count the findings the other filters leave.",
               "file": "Files with findings, most first, by severity. Select one to show only that file.",
               "source": "Proven by greenline, suggested by AI (not verified), or imported from another tool.",
               "patch": "Show only the findings of baseline A or candidate B."}
SOURCE_LABELS = {"mechanical": "Proven (mechanical)", "llm": "AI, not verified", "external": "Imported (SARIF)"}
SUMMARY_ALL = {"check": "All checks", "severity": "all", "file": "All files", "source": "All sources",
               "patch": "Both patches"}
INTERACTIVE_DETAIL_HINT = "↑↓ Scroll   PgUp/PgDn Page   ← or Esc Back   Q Quit"
INTERACTIVE_SEVERITY = "Minimum severity"

LAUNCH_ERROR_TITLE = "Run failed"
LAUNCH_ERROR_SUBTITLE = "Why the run stopped. ← or Esc: back to the settings to fix it. Q: quit."
LAUNCH_ERROR_NOTICE = "The last run failed. Fix the setting it names, then press R to run again."
LAUNCH_BUSY_TOTAL = "Running for"
LAUNCH_BUSY_WAIT = "Your project's tests are running. This can take a minute; the screen updates after each step."
INTERACTIVE_SELECT_HINT = "↑↓ Move   Space Select   Esc Back"

# ---------------------------------------------------------------------------
# Error Messages (what happened + what to do; never paths/secrets/tracebacks)
# ---------------------------------------------------------------------------
ERROR_TEMPLATES: dict[str, str] = {
    "mutation_workers": "GREENLINE_MUTATION_WORKERS must be a positive integer in greenline's .env or environment.",
    "invalid_response": "Perun returned invalid data. Retry the selected LLM operation; no fallback generator was used.",
    "removed_base": "--base is no longer used. Use 'greenline check [REF]' for one full project or 'greenline compare A B' for two revisions.",
    "cancelled": "Analysis cancelled.",
    "not_git": "Target repository is not a valid git repository. Pass --repo PATH pointing to a git repo.",
    "bad_ref": "Git reference '{ref}' could not be resolved. Check branch/commit name with 'git branch -a'.",
    "bad_request": "Invalid {field} '{value}': {reason}.",
    "tests_fail_on_base": "Tests fail on the unmutated code of patch {patch}: {reason}. greenline needs a passing test suite before it can check anything (no minimum coverage is required).",
    "no_coverage_data": "No Python line coverage data was collected. Ensure pytest runs and covers Python files.",
    "timeout": "Analysis timed out while executing repository tests. Reduce scope with --max-mutants or --checks.",
    "no_api_key": "Perun API key is missing or rejected. Set PERUN_API_KEY in greenline's .env, or choose Rule-based mutants and run without --explain.",
    "perun_config": "Set PERUN_BASE_URL in greenline's .env. GREENLINE_ENV_FILE must be an absolute path.",
    "cache_error": "Cannot read or write the Perun cache. Choose a writable --cache-dir outside the repository.",
    "network": "Network error calling Perun API. Retry, or drop --explain.",
    "explain_failed": "Failed to generate AI explanations for all findings. Retry or run without --explain.",
    "empty_diff": "No Python changes found between base and target ref. Nothing to analyze.",
    "unknown_check": "Unknown check '{value}'. Valid checks: mutation, duplication, scattering, change_sim, empty_tests, crap, no_coverage.",
    "sarif_not_found": "SARIF file '{value}' does not exist. Verify the --import-sarif path.",
    "invalid_sarif": "Could not read valid SARIF 2.1.0 JSON from '{value}'. Export SARIF 2.1.0 from Ruff/Semgrep/Sonar.",
    "report_not_found": "Report file '{value}' was not found. Generate one first with '--format json > report.json'.",
    "invalid_report": "File '{value}' is not a valid greenline JSON report.",
    "invalid_severity": "Invalid --severity '{value}'. Choose one of: low, medium, high.",
    "invalid_source": "Invalid --source '{value}'. Choose one of: mechanical, llm, external.",
    "invalid_patch": "Invalid --patch '{value}'. Choose A or B (compare) or head (check).",
    "invalid_only": "Invalid --only evidence kind '{value}'. Choose from: mutant, related, counterexample, explanation.",
    "invalid_format": "Invalid --format '{value}'. Choose one of: text, json, md, sarif.",
    "invalid_aux_format": "Invalid --format '{value}'. Choose text or json.",
    "bad_fail_above": "--fail-above must be between 0 and 100.",
    "bad_max_mutants": "--max-mutants must be between 1 and 1000.",
    "bad_runs": "--runs must be between 1 and 100.",
    "bad_path": "Directory '{path}' does not exist. Provide an existing dataset directory.",
}


def report_notice(meta: dict[str, Any]) -> str:
    """Distinguish saved samples from real runs with unavailable components."""
    if meta.get("stub"):
        return STUB_MODE_NOTICE
    stubbed = meta.get("stubbed")
    names = [name for name in CHECK_LABELS if name in stubbed] if isinstance(stubbed, list) else []
    parts = ["Unavailable checks: " + ", ".join(names) + "."] if names else []
    if meta.get("score") == "placeholder":
        parts.append(PLACEHOLDER_SCORE)
    return " ".join(parts)


def empty_message(meta: dict[str, Any]) -> str:
    if isinstance(analysis := meta.get("analysis"), dict):
        return NO_SELECTED_FINDINGS if analysis.get("complete") is True else NO_MEASURED_FINDINGS
    return INCOMPLETE_EMPTY if meta.get("stubbed") else EMPTY_REPORT_MESSAGE


def format_error(code: str, detail: dict[str, Any] | None = None) -> str:
    """Format a GreenlineError code into a safe, actionable message."""
    template = ERROR_TEMPLATES.get(code)
    if template is None:
        return f"Analysis failed ({code}). Re-run with --debug for diagnostics."
    safe_detail = {k: str(v) for k, v in (detail or {}).items()}
    try:
        return template.format_map(_SafeDict(safe_detail))
    except Exception:
        return template


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return f"<{key}>"


ERROR_OUTPUT_LINES = 25


def format_error_details(code: str, detail: dict[str, Any] | None = None) -> list[str]:
    """Extra lines printed under the error line. Values are repo/test output: render as plain text."""
    d = detail or {}
    if code != "tests_fail_on_base":
        return []
    lines: list[str] = []
    failed = d.get("failed") or []
    if failed:
        lines.append(f"Failing tests ({len(failed)}):")
        lines.extend(f"  - {t}" for t in failed)
    if d.get("summary"):
        lines.append(f"pytest summary: {d['summary']}")
    if d.get("hint"):
        lines.append(f"Hint: {d['hint']}")
    output = str(d.get("output_tail") or d.get("stderr_tail") or "").rstrip()
    if output:
        tail = output.splitlines()[-ERROR_OUTPUT_LINES:]
        lines.append(f"Last {len(tail)} lines of the test output:")
        lines.extend(f"  | {line}" for line in tail)
    return lines
