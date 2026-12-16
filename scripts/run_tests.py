"""Run pytest with a unique, verified, per-session temporary workspace."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import uuid
from typing import Callable, Mapping, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CODEX_ENV_MARKERS = (
    "CODEX_SESSION_ID",
    "CODEX_THREAD_ID",
    "CODEX_CI",
)


class TempDirectoryError(RuntimeError):
    """Raised when no writable test directory can be allocated."""


def _configure_utf8_output() -> None:
    """Keep diagnostics lossless in UTF-8 with platform-independent LF endings."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", newline="\n")


def execution_context(environ: Mapping[str, str]) -> str:
    """Label Codex and interactive runs separately in directory names."""
    if any(environ.get(key) for key in CODEX_ENV_MARKERS):
        return "codex"
    return "windows"


def probe_writable(directory: Path) -> Path:
    """Create the directory and prove write access with one exclusive open."""
    directory = Path(directory).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    probe_file = directory / f".elowen-write-check-{uuid.uuid4().hex}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    flags |= getattr(os, "O_BINARY", 0)
    descriptor = os.open(probe_file, flags, 0o600)
    os.close(descriptor)
    probe_file.unlink()
    return directory


def select_temp_parent(
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    system_temp: Path | None = None,
    probe: Callable[[Path], Path] = probe_writable,
) -> Path:
    """Choose a writable parent, falling back without changing any ACLs.

    ELOWEN_TEST_TMP is an explicit override. Otherwise prefer the project test
    area, then the user's system temp, then an ignored project-local fallback.
    """
    environ = os.environ if environ is None else environ
    project_root = Path(project_root).resolve()

    override = environ.get("ELOWEN_TEST_TMP", "").strip()
    if override:
        print(f"Checking explicit ELOWEN_TEST_TMP candidate: {override}", flush=True)
        try:
            return probe(Path(override))
        except OSError as error:
            raise TempDirectoryError(
                f"ELOWEN_TEST_TMP is not writable: {override}: {error}"
            ) from error

    project_temp = project_root / ".pytest-tmp"
    context_temp = project_root / ".pytest-local-check" / execution_context(environ)
    if system_temp is not None:
        user_temp_candidates = [Path(system_temp)]
    else:
        # Do not call tempfile.gettempdir(): its discovery probes can themselves
        # retry writes in an inaccessible TEMP/TMP directory before our fallback
        # logic gets control. Read candidate paths and probe each exactly once.
        user_temp_candidates = [Path(environ[key]) for key in ("TEMP", "TMP", "TMPDIR")
                                if environ.get(key, "").strip()]
        if os.name == "nt" and environ.get("USERPROFILE", "").strip():
            user_temp_candidates.append(Path(environ["USERPROFILE"]) / "AppData" / "Local" / "Temp")
        elif os.name != "nt":
            user_temp_candidates.append(Path("/tmp"))
    if execution_context(environ) == "windows":
        # Windows interactive sessions should use the user's Temp location first;
        # Codex commonly has a writable project root while Windows ACLs differ.
        local_app_data = environ.get("LOCALAPPDATA", "").strip()
        candidates = []
        if local_app_data:
            candidates.append(Path(local_app_data) / "Temp" / "Elowen-tests")
        candidates.extend([*user_temp_candidates, project_temp, context_temp, project_root])
    else:
        candidates = [project_temp, *user_temp_candidates, context_temp, project_root]
    seen = set()
    failures = []
    for candidate in candidates:
        candidate = Path(candidate).expanduser().resolve()
        if candidate in seen:
            continue
        seen.add(candidate)
        print(f"Checking writable test-temp candidate: {candidate}", flush=True)
        try:
            return probe(candidate)
        except OSError as error:
            failures.append(f"{candidate}: {error}")

    raise TempDirectoryError(
        "No writable temporary directory is available. Tried: "
        + " | ".join(failures)
    )


def create_run_directory(
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    system_temp: Path | None = None,
    probe: Callable[[Path], Path] = probe_writable,
) -> Path:
    """Allocate one unique run directory and verify the created directory."""
    environ = os.environ if environ is None else environ
    context = execution_context(environ)
    parent = select_temp_parent(
        project_root=project_root,
        environ=environ,
        system_temp=system_temp,
        probe=probe,
    )
    try:
        run_directory = parent / f"elowen-{context}-{uuid.uuid4().hex}"
        # mkdir is exclusive and single-attempt. A UUID collision or ACL race
        # fails immediately instead of entering tempfile's collision loop.
        run_directory.mkdir()
        run_directory = run_directory.resolve()
        probe(run_directory)
        return run_directory
    except OSError as error:
        raise TempDirectoryError(
            f"Could not create a unique test directory under {parent}: {error}"
        ) from error


def run_tests(
    argv: Sequence[str] | None = None,
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    system_temp: Path | None = None,
    probe: Callable[[Path], Path] = probe_writable,
) -> int:
    """Prepare isolated temp/data paths and return pytest's exit code."""
    project_root = Path(project_root).resolve()
    parent_environment = os.environ if environ is None else environ
    child_environment = dict(parent_environment)
    child_environment["PYTHONUTF8"] = "1"
    child_environment["PYTHONIOENCODING"] = "utf-8"
    try:
        run_directory = create_run_directory(
            project_root=project_root,
            environ=parent_environment,
            system_temp=system_temp,
            probe=probe,
        )
        system_directory = run_directory / "system"
        pytest_directory = run_directory / "pytest"
        isolated_data = run_directory / "data"
        for directory in (system_directory, pytest_directory, isolated_data):
            probe(directory)

        child_environment["TEMP"] = str(system_directory)
        child_environment["TMP"] = str(system_directory)
        child_environment["ELOWEN_DATA_DIR"] = str(isolated_data)

        print(
            f"Verified writable test directory ({execution_context(parent_environment)}): "
            f"{run_directory}",
            flush=True,
        )
        print(f"Isolated ELOWEN_DATA_DIR: {isolated_data}", flush=True)

        command = [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            f"--basetemp={pytest_directory}",
        ]
        command.extend(argv or ())
        completed = runner(
            command,
            cwd=project_root,
            env=child_environment,
            check=False,
        )
        print(f"Pytest exit code: {completed.returncode}", flush=True)
        return int(completed.returncode)
    except TempDirectoryError as error:
        print(f"ERROR: {error}", file=sys.stderr, flush=True)
        return 2
    except OSError as error:
        print(f"ERROR: Test temporary storage setup failed: {error}", file=sys.stderr, flush=True)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_output()
    return run_tests(argv=argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
