from pathlib import Path
import io
import subprocess
import tempfile

import pytest

from scripts.run_tests import (
    TempDirectoryError,
    create_run_directory,
    execution_context,
    run_tests,
    select_temp_parent,
)
import scripts.run_tests as run_tests_module


def test_selects_project_test_parent_when_writable(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    calls = []

    def probe(path):
        calls.append(Path(path))
        return Path(path)

    selected = select_temp_parent(
        project_root=project,
        environ={"CODEX_SESSION_ID": "synthetic"},
        system_temp=tmp_path / "system",
        probe=probe,
    )

    assert selected == project / ".pytest-tmp"
    assert calls == [selected]


def test_normal_windows_session_prefers_user_local_temp(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    local_app_data = tmp_path / "user" / "AppData" / "Local"
    preferred = local_app_data / "Temp" / "Elowen-tests"
    calls = []

    def probe(path):
        calls.append(Path(path))
        return Path(path)

    selected = select_temp_parent(
        project_root=project,
        environ={"LOCALAPPDATA": str(local_app_data)},
        system_temp=tmp_path / "system-temp",
        probe=probe,
    )

    assert selected == preferred
    assert calls == [preferred]


def test_permission_error_falls_back_to_system_temp(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    system_temp = tmp_path / "user-temp"
    denied = project / ".pytest-tmp"
    calls = []

    def probe(path):
        path = Path(path)
        calls.append(path)
        if path == denied:
            raise PermissionError("synthetic ACL denial")
        return path

    selected = select_temp_parent(
        project_root=project,
        environ={"CODEX_SESSION_ID": "synthetic"},
        system_temp=system_temp,
        probe=probe,
    )

    assert selected == system_temp
    assert calls[:2] == [denied, system_temp]


def test_falls_back_to_context_specific_project_location(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    denied = {
        project / ".pytest-tmp",
        tmp_path / "system-temp",
    }

    def probe(path):
        path = Path(path)
        if path in denied:
            raise PermissionError("synthetic ACL denial")
        return path

    selected = select_temp_parent(
        project_root=project,
        environ={"CODEX_SESSION_ID": "synthetic"},
        system_temp=tmp_path / "system-temp",
        probe=probe,
    )

    assert selected == project / ".pytest-local-check" / "codex"


def test_explicit_temp_override_is_checked_and_permission_error_reported(tmp_path):
    override = tmp_path / "configured-temp"
    assert select_temp_parent(
        project_root=tmp_path / "project",
        environ={"ELOWEN_TEST_TMP": str(override)},
        probe=lambda path: Path(path),
    ) == override

    with pytest.raises(TempDirectoryError, match="ELOWEN_TEST_TMP"):
        select_temp_parent(
            project_root=tmp_path / "project",
            environ={"ELOWEN_TEST_TMP": str(override)},
            probe=lambda _path: (_ for _ in ()).throw(
                PermissionError("synthetic ACL denial")
            ),
        )


def test_run_uses_unique_context_path_and_isolated_data_env(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    configured_temp = tmp_path / "configured-temp"
    calls = []

    def fake_runner(command, cwd, env, check):
        calls.append((command, Path(cwd), env, check))
        return subprocess.CompletedProcess(command, 5)

    environment = {
        "ELOWEN_TEST_TMP": str(configured_temp),
        "CODEX_SESSION_ID": "synthetic-session",
    }
    result = run_tests(
        argv=["-q"],
        project_root=project,
        environ=environment,
        runner=fake_runner,
    )

    assert result == 5
    command, cwd, child_env, check = calls[0]
    assert cwd == project
    assert check is False
    run_dir = Path(child_env["ELOWEN_DATA_DIR"]).parent
    assert run_dir.parent == configured_temp
    assert run_dir.name.startswith("elowen-codex-")
    assert child_env["TEMP"] == child_env["TMP"]
    assert Path(child_env["TEMP"]).parent == run_dir
    assert child_env["PYTHONUTF8"] == "1"
    assert child_env["PYTHONIOENCODING"] == "utf-8"
    assert command[1:5] == ["-X", "utf8", "-m", "pytest"]
    assert "PYTHONUTF8" not in environment and "PYTHONIOENCODING" not in environment
    assert any(arg.startswith("--basetemp=") for arg in command)
    assert command[-1] == "-q"
    assert execution_context(environment) == "codex"


def test_run_directory_names_distinguish_windows_and_codex(tmp_path):
    windows_dir = create_run_directory(
        project_root=tmp_path,
        environ={},
        system_temp=tmp_path / "system",
    )
    codex_dir = create_run_directory(
        project_root=tmp_path,
        environ={"CODEX_THREAD_ID": "synthetic"},
        system_temp=tmp_path / "system",
    )

    assert windows_dir != codex_dir
    assert windows_dir.name.startswith("elowen-windows-")
    assert codex_dir.name.startswith("elowen-codex-")


def test_inaccessible_explicit_temp_stops_before_pytest(tmp_path, capsys):
    def forbidden_runner(*_args, **_kwargs):
        pytest.fail("pytest must not start without writable temp storage")

    result = run_tests(
        project_root=tmp_path / "project",
        environ={"ELOWEN_TEST_TMP": str(tmp_path / "denied")},
        runner=forbidden_runner,
        probe=lambda _path: (_ for _ in ()).throw(
            PermissionError("synthetic ACL denial")
        ),
    )

    assert result == 2
    assert "ELOWEN_TEST_TMP is not writable" in capsys.readouterr().err


def test_probe_writable_uses_one_exclusive_open_without_tempfile_retries(tmp_path, monkeypatch):
    attempts = []

    def denied_open(path, flags, mode=0o777):
        attempts.append((Path(path), flags, mode))
        raise PermissionError("synthetic ACL denial")

    monkeypatch.setattr(run_tests_module.os, "open", denied_open)
    monkeypatch.setattr(
        tempfile,
        "NamedTemporaryFile",
        lambda **_kwargs: pytest.fail("NamedTemporaryFile retry logic must not be used"),
    )

    with pytest.raises(PermissionError, match="synthetic ACL denial"):
        run_tests_module.probe_writable(tmp_path)

    assert len(attempts) == 1
    assert attempts[0][1] & run_tests_module.os.O_EXCL


def test_denied_candidate_is_reported_then_next_candidate_is_checked(tmp_path, capsys):
    project = tmp_path / "project"
    project.mkdir()
    system_temp = tmp_path / "user-temp"
    denied = project / ".pytest-tmp"
    calls = []

    def probe(path):
        path = Path(path)
        calls.append(path)
        if path == denied:
            raise PermissionError("synthetic ACL denial")
        return path

    selected = select_temp_parent(
        project_root=project,
        environ={"CODEX_SESSION_ID": "synthetic"},
        system_temp=system_temp,
        probe=probe,
    )

    assert selected == system_temp
    assert calls == [denied, system_temp]
    diagnostics = capsys.readouterr().out
    assert f"Checking writable test-temp candidate: {denied}" in diagnostics
    assert f"Checking writable test-temp candidate: {system_temp}" in diagnostics


def test_denied_windows_temp_environment_falls_through_to_next_user_temp(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    denied_temp = tmp_path / "denied-TEMP"
    accessible_tmp = tmp_path / "accessible-TMP"
    calls = []

    def probe(path):
        path = Path(path)
        calls.append(path)
        if path == denied_temp:
            raise PermissionError("synthetic TEMP denial")
        return path

    selected = select_temp_parent(
        project_root=project,
        environ={"TEMP": str(denied_temp), "TMP": str(accessible_tmp)},
        probe=probe,
    )

    assert selected == accessible_tmp
    assert calls == [denied_temp, accessible_tmp]


def test_no_accessible_candidate_fails_after_one_attempt_per_path(tmp_path, capsys):
    project = tmp_path / "project"
    project.mkdir()
    system_temp = tmp_path / "user-temp"
    calls = []

    def denied_probe(path):
        calls.append(Path(path))
        raise PermissionError("synthetic ACL denial")

    with pytest.raises(TempDirectoryError, match="No writable temporary directory"):
        select_temp_parent(
            project_root=project,
            environ={"CODEX_SESSION_ID": "synthetic"},
            system_temp=system_temp,
            probe=denied_probe,
        )

    assert len(calls) == 4
    assert len(set(calls)) == 4
    diagnostics = capsys.readouterr().out
    assert diagnostics.count("Checking writable test-temp candidate:") == 4


def test_diagnostic_streams_use_utf8_instead_of_legacy_cp1252(monkeypatch):
    output = io.BytesIO()
    errors = io.BytesIO()
    # Force the Windows-style starting policy so the LF regression is portable.
    stdout = io.TextIOWrapper(output, encoding="cp1252", newline="\r\n")
    stderr = io.TextIOWrapper(errors, encoding="cp1252", newline="\r\n")
    text = "Elowen — reproducción · − · ≤ · ↺ · 晴\n"
    with monkeypatch.context() as patch:
        patch.setattr(run_tests_module.sys, "stdout", stdout)
        patch.setattr(run_tests_module.sys, "stderr", stderr)
        run_tests_module._configure_utf8_output()
        assert stdout.encoding == "utf-8"
        assert stderr.encoding == "utf-8"
        stdout.write(text)
        stderr.write(text)
        stdout.flush()
        stderr.flush()
    assert output.getvalue().decode("utf-8") == text
    assert errors.getvalue().decode("utf-8") == text
    assert output.getvalue() == text.encode("utf-8")
    assert errors.getvalue() == text.encode("utf-8")
    stdout.close()
    stderr.close()


def test_utf8_configuration_accepts_capture_streams_without_reconfigure(monkeypatch):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(run_tests_module.sys, "stdout", stdout)
        patch.setattr(run_tests_module.sys, "stderr", stderr)
        run_tests_module._configure_utf8_output()
        stdout.write("− 晴")
        stderr.write("≤ ↺")
    assert stdout.getvalue() == "− 晴"
    assert stderr.getvalue() == "≤ ↺"


def test_cmd_launcher_enables_utf8_locally_without_changing_console_code_page():
    launcher = (Path(__file__).parents[1] / "scripts" / "run_tests.cmd").read_text(
        encoding="utf-8")
    assert "setlocal" in launcher
    assert 'set "PYTHONIOENCODING=utf-8"' in launcher
    assert '-X utf8 "scripts\\run_tests.py"' in launcher
    assert "chcp" not in launcher.lower()
