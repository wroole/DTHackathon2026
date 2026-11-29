# Install greenline

From the greenline checkout (the directory containing `pyproject.toml`), run
this command in PowerShell, Bash, or WSL:

```sh
uv tool install --python 3.12 .
```

This builds a wheel, installs greenline and its application dependencies (including
the runner's `pytest`) in an isolated tool environment, and puts `greenline` in
uv's user executable directory. The wheel includes the preview data. After
installation you can move or remove the checkout and use a new terminal without
activating a virtual environment.

**Prerequisites:** [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.12 (uv can download it if needed), and access to the dependency index
or a populated uv cache. For Git operations, have `git` on `PATH`. Make sure
the directory printed by `uv tool dir --bin` is on `PATH`; if it isn't, run
`uv tool update-shell` once and open a new terminal. If another copy of
`greenline` is installed, check `command -v greenline` (PowerShell:
`Get-Command greenline -All`) to see which one your shell will run. Put uv's
executable directory before the old copy on `PATH` if necessary.

To update a previous **uv tool** installation to this copy, run once:
`uv tool install --reinstall --python 3.12 .` from the checkout. To remove it,
run `uv tool uninstall greenline`. The `dev` extra is only needed for work on
greenline's own test suite.

## Run it from any directory

```sh
greenline
```

The bare command immediately opens a full-screen workspace, with the current
directory and **check → Working tree** selected. No startup confirmation is
needed. Use **↑/↓** to move between settings, **←/→** to change values, and
**Space** to open a picker or toggle a checkbox. In **Repository**, browse with
the arrows and press **Space** on a folder to select it. **Action** also offers
**compare** and **show** (a saved JSON report). **Project folder** is only for repos that hold several
projects: type the folder of the Python project to check (e.g. `fastapi_app`); empty means the whole
repo. For **check**, choose **Source → Git revision** to reveal the **Revision** field. For **compare**,
edit **Baseline (A)** and **Candidate (B)**. Cycle common refs with **←/→**, or use **Space** to enter a
branch, tag, SHA or `main~N` and **Tab** to save. **Mutation budget** defaults to **Auto**; **Manual**
reveals **Mutants per version**. **Display options**
sets verbosity, severity, visible checks, evidence, and other display filters. **Show results as**
chooses how the result opens: **interactive (-i)** (the default) opens the full-project overview and findings,
the same as `greenline check ... -i`; text, json, md and sarif show the report as a scrollable page.

Press **R** from the workspace to run, or **Esc** during analysis to cancel and return to settings.
Press **→** in the overview to browse findings. In the list, use **↑/↓** to select a
finding, **→** to inspect it, **F** to show only one severity, and **Esc** to go back. **Q** quits from the
workspace or report and restores your original terminal screen. The menu, progress,
results and errors stay within the terminal window. For scripts or pipes, use a subcommand:

```sh
greenline check --repo "/path/to/my project" --checks empty_tests --offline
greenline compare patch-a patch-b --repo "/path/to/my project" --format json > report.json
greenline show report.json --interactive
```

Replace the example paths and refs with your own. For instance, use
`--repo "C:\work\my project"` in PowerShell or `--repo "/mnt/c/work/my project"`
for the same directory in WSL. Save JSON as UTF-8 (for
example, using Bash or PowerShell 7.4+ redirection). `--repo` defaults to the
current directory; `check` uses the current files and `check HEAD` uses the last commit. `greenline --help`
lists all commands, including `llm-variance` and `bench`. `greenline check --help`
lists the analysis, display and CI flags. Exit codes are `0` for success, `1`
when the check or candidate B exceeds `--fail-above`, and `2` for a usage error or incomplete analysis.

## What runs in this build?

`check` and `compare` analyze the selected Git refs with all seven checks: mutation, duplication,
scattering, change_sim, empty_tests, crap and no_coverage, plus the real score. A check that cannot run
is listed as unavailable (`meta.stubbed`), and such a report is never shown as clean. AI explanations
come from Perun (below). Benchmark measurements are not yet available.

To try the UI without a target environment, choose **show** and select
`fixtures/mock_report.json` from the checkout. Saved reports open without any
analysis; the supplied sample reports are explicitly labeled **Fixture preview**
(`meta.stub: true` in JSON, `greenlinePreview: true` on SARIF export).

**The target's environment is separate from installation.** `--repo` selects
a directory. It does not install that project's requirements or select its
`.venv`. The existing test runner uses greenline's own Python interpreter. To
run checks that execute target tests, use a dedicated environment containing
both greenline and the target's test dependencies. The runner has been tested on native Windows
and on Linux (Ubuntu/WSL); macOS is configured in the CI matrix.

Tests run with a clean environment (no API keys or other secrets), so start any service they need
(database, Redis, …) yourself first. In a repo with several projects, pass `--project-dir` (or set
**Project folder**) so the tests run from that project's folder with its own pytest settings. If the
tests fail, the overview shows the test status, skipped checks and any available environment hint.

To reproduce the clean-install check from a development checkout, run
`python -m pytest tests/packaging/install.py`. It uses temporary uv tool and
executable directories, removes its unpacked source copy, then runs the installed
command from an unrelated directory.


## Perun explanations

Model: `deepseek-v4.1-flash` via Perun. Copy `.env.example` to `.env` in the greenline checkout and fill `PERUN_API_KEY` and `PERUN_BASE_URL` (including the API version path). Never commit `.env`. For an installed copy, set `GREENLINE_ENV_FILE` to the absolute config file path; otherwise the application directory is used. Environment values take precedence.

`--explain` fills every finding with a validated explanation. Warm repeats use the cache; `--offline --explain` requires a populated cache. Provider/config/cache errors never fall back to sample explanations. Scores and severity are unaffected.
