# AGENTS.md

This file provides guidance to AI coding agents when working with code in this repository.

Blender Launcher V2 is a cross-platform (Windows, Linux, macOS) PySide6 desktop app that scrapes, downloads, extracts, manages and launches builds of Blender and its forks (Bforartists, UPBGE).

## Commands

Run everything from the repository root; some resource paths are resolved relative to the current directory.

```bash
uv sync --all-extras              # install, including the docs, ruff and test extras
uv run build_style.py             # generate global.qss and source/resources_rc.py (both gitignored)
uv run source/main.py             # run the app
uv run pytest                     # all tests
uv run pytest tests/backend/test_version_matcher.py            # one file
uv run pytest tests/backend/test_build_parser.py::test_parser  # one test
uv run ruff check .
uv run ruff format .
uv run python scripts/language_coverage.py --language fr       # missing translation keys
```

- `build_style.py` must run once before the first launch, and again after any change to `source/resources/styles/*.css`, `resources.qrc` or the icons. `run.ps1` (Windows) runs it and then the app.
- `make test` points at a file with no tests; use `uv run pytest`.
- Executables are built with PyInstaller through `scripts/build_{win.bat,linux.sh,mac.sh}`, only for the platform you are on. Output goes to `dist/release`. On Windows and Linux, `--onedir` builds the installer version to `dist/onedir`.
- Docs: `cd docs && uv run zensical serve`.

Useful app flags: `-debug`, `--offline` (no scraping), `--instanced` (skip the single-instance check), `-force-first-time` (onboarding wizard), `--simulate-scrape-failure SOURCE...` (test scraper error feedback).

## Comments and docstrings

They cost tokens for every agent that reads the code, so keep them to a minimum.

- No file header: a module does not start with a docstring or comment describing it.
- Docstrings are optional. When a function or class needs one because its name and signature are not enough, keep it to one short line.
- Comment only when strictly necessary, to explain a reason or a constraint the code cannot show. Never restate what the code does.

## Commits

Commit your work locally whenever it makes sense, without waiting to be asked. Never push, open a pull request or otherwise submit anything unless the user explicitly asks.

### Commit messages

Keep them short and match the recent history (`git log`):

- Subject: `type: summary`, one line, ideally under 72 characters, lowercase after the colon, no trailing period.
- Types in use: `feat`, `fix`, `refactor`, `chore`. A scope is optional (`fix(dev): ...` `fix(#123): ...`).
- Most commits are the subject line only. Add a body only when the reason for the change is not obvious, and keep it to a few plain sentences

## Architecture

`source/` is the import root: code imports `modules.x`, `threads.x`, `widgets.x`, never `source.modules.x`. Many tests do import `source.modules.x`, which loads a second copy of the module, so classes and monkeypatches from one path do not apply to the other. Keep to one style within a test.

`source/main.py` parses the CLI and dispatches to one of several front ends: the main window (`windows/main_window/window.py`, `BlenderLauncher`), the `launch` window or its windowless `--cli` variant (`modules/cli_launching.py`), or the self-updater (`windows/update_window.py`, run from a copy of the executable). A second instance hands off to the running one over a `QLocalSocket`.

### Background work

There are two separate mechanisms:

- **`TaskQueue`** (`modules/tasks.py`): a pool of `TaskWorker` QThreads that run `Task` objects (`modules/task.py`). Tasks are dataclasses with a `run()` method that report through Qt signals; most live in `threads/`. Widgets do not touch the queue: they emit their `task` signal, which `BlenderLauncher` connects to `task_queue.append`. Cancelling a running task terminates its thread.
- **`Scraper`** (`threads/scraper.py`): a dedicated QThread that runs each enabled `BuildScraper` (`threads/scraping/`) and emits a `BuildInfo` per build found. Each scraper's failure is isolated and reported by `get_branch_name()`, which must match the branch filter of a Downloads tab so the error appears there.

HTTP goes through `ConnectionManager.request`, which handles proxies, certificates and the GitHub token. It can return `None`, so callers must check.

### Build data flow

`BuildInfo` (`modules/build_info.py`) is the central type. Its `branch` value drives tab filtering, the destination folder and update rules. LTS builds have branch `lts` but are stored in the `stable` folder.

- **Library**: `DrawLibraryTask` walks the library subfolders, `ReadBuildTask` reads each build's `.blinfo` JSON (or runs the Blender executable to generate it), then a `LibraryWidget` is created. Changing `BuildInfo.file_version` makes every installed build regenerate its `.blinfo`.
- **Downloads**: the scraper's `links` signal creates a `DownloadWidget`, which chains download, extract, template install, read info and rename tasks, then hands the result to `draw_to_library`.

Each of the Library and Downloads pages is a single list. Tabs and the search bar only change the `VersionSearchQuery` (`modules/version_matcher.py`) that filters it. The same query syntax is used by `launch --version`.

### Settings

`modules/settings.py` wraps an INI-backed `QSettings` with one `get_x`/`set_x` pair per setting. A `Blender Launcher.ini` in the working directory (or beside the executable when frozen) takes priority over the user config. Tokens and proxy credentials go in the system keyring.

The test suite writes to the developer's real config file; `tests/conftest.py` backs it up and restores it. Set `SKIP_TESTS_THAT_MODIFY_CONFIG` in `tests/config.py` to avoid this.

### Localization

UI strings use `from i18n import t` and `t("namespace.key")`, backed by `source/resources/localization/<namespace>.<lang>.yml`. English is the fallback, so new keys must at least exist in the `.en.yml` file. `main.py` uses gettext `_()` for CLI strings instead. A new language also needs an entry in the `Language` enum in `utils/i18n_init.py`.

### Things that are easy to break

- **`source/resources/api/*.json` is live data.** Released launchers fetch these files from the repository's default branch through the GitHub API, so a merged change reaches users without a release. The stable builds cache is only picked up when `api_file_version` increases. A weekly workflow regenerates those cache files.
- **Bundled files**: a new runtime data file needs an `--add-data` entry in every `scripts/build_*` script, plus a lookup through `sys._MEIPASS` when frozen.
- **Two build types**: Windows and Linux releases ship a portable (PyInstaller onefile) and an installer (onedir, `is_onedir()`) build. The latter is named `Blender Launcher Installer` and only shows the wizard (`is_installer()`), which installs it as `Blender Launcher`. The self-updater finds its asset by name, so the names in the release workflows must match `release_asset_suffix` in `windows/update_window.py`. The portable build must keep its name without a suffix, because every released launcher and winget look for it; only its label on the release page says portable. A onedir update replaces only the executable and `_internal`, never the other files in the folder.
- **Version number**: it is duplicated in `main.py`, `pyproject.toml`, `version.txt`, `docs/docs/index.md` and `uv.lock`. Change it with `scripts/bump_version.py` (interactive). Release builds use `uv sync --locked` and fail on a stale lockfile. Pushing a `v*.*.*` tag triggers the release workflows.
- **Adding a fork** touches scraping, settings, tabs, update rules, extraction and config paths. Follow `docs/docs/implementing_new_fork.md`, but some of its paths are outdated: the main window is now `source/windows/main_window/window.py` and the settings tabs are in `source/windows/settings_window/`.
