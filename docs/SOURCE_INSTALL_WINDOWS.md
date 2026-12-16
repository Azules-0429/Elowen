# Windows source installation (prepared for review)

This procedure is for a clean source checkout on Windows x64 with CPython
3.12. It does not install Python globally or require administrator rights. An
Internet connection is needed once to download pinned wheels from the
configured Python package index. After installation, Elowen processes data
locally. This guide is not a public-release authorization.

## Install and run

Open CMD in the project source directory. The installer uses an existing
project-local `.venv` if it is valid CPython 3.12 x64. Otherwise, it selects a
base interpreter in this order: optional `ELOWEN_PYTHON`, the Windows `py`
launcher (`py -3.12`), then `uv`. It creates `.venv` in the project directory
and does not embed machine-specific interpreter paths. An existing invalid
`.venv` is left untouched and reported; the installer will not replace it.

To choose an explicit interpreter in CMD, set its path for the current shell:

```cmd
set "ELOWEN_PYTHON=C:\path\to\Python312\python.exe"
scripts\install_source_windows.cmd
```

Alternatively, install Python 3.12 x64 with the `py` launcher or install `uv`
and make it available on `PATH`. The explicit interpreter must be CPython
3.12 x64. The installer downloads only wheels matching the exact pins.

Then run:

```cmd
scripts\install_source_windows.cmd
scripts\run_source_windows.cmd
```

The install script checks CPython 3.12 x64, creates or uses the project-local
`.venv`, installs `requirements-source.txt` with exact versions and wheel-only
mode, and runs `pip check`. The runtime lock includes PySide6 WebEngine,
XlsxWriter and charset-normalizer at the versions observed in the independent
Windows installation. It does not install PyInstaller. Version pins do not
include wheel hashes; review artifact provenance before relying on this as a
supply-chain lock.

The run script sets the source-mode database directory to
`%LOCALAPPDATA%\Elowen\source-data`, outside the source tree. To use another
new, user-writable directory, set `ELOWEN_SOURCE_DATA_DIR` before launching.
Never set it to an existing investigations directory or the repository's
`workspace`/`datasets` folders.

## Optional test environment

```cmd
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-source-tests.txt
scripts\run_tests.cmd
```

Run tests only in an authorized Windows environment. `scripts\run_tests.cmd`
creates an isolated synthetic test-data directory; it does not replace a
separate Windows CMD acceptance session.

## Current source-publication conditions

The project declares GPL-3.0-or-later in `LICENSE`. The full canonical GNU
texts and final notices should be reviewed in `packaging/licenses/gnu/` before
publication. This checkout is not presently a Git repository, so no complete
Git history could be inspected here. Prepare a clean source-only staging tree,
inspect tracked files and all history before creating a GitHub remote. Follow
`packaging/SOURCE_RELEASE_CHECKLIST_R5.4.5.md`; never publish the current
worktree, build folders, private data, backups or unreviewed binary assets.

PyAV 19.0.2 remains a pinned source dependency, not a bundled artifact in the
source release. Its upstream Windows wheel lacks provenance evidence in the
reviewed release listing. See `packaging/R5.4.5_PORTABLE_PROVENANCE_OPTIONS.md`
before approving any binary distribution or dependency bundle.
