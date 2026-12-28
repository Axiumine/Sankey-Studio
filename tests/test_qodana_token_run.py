# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The exit status and the output of scripts/qodana_token.py (what qodana.sh relies on)."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts import qodana_token as qt

from tests.qodana_token_support import FAKE_TOKEN, FakeSdk, held

FULL = {
    "INFISICAL_URL": "https://infisical.example.lan",
    "INFISICAL_CLIENT_ID": "id-1",
    "INFISICAL_CLIENT_SECRET": "client-secret-1",
    "INFISICAL_PROJECT_ID": "project-1",
    "INFISICAL_ENVIRONMENT": "dev",
}


@pytest.fixture(autouse=True)
def _no_main_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run never looks at the real ``.env`` files of this repository."""
    monkeypatch.setattr(qt, "main_tree_dotenv", lambda _root: None)
    monkeypatch.setattr(qt, "system_ca_bundle", lambda: "")


def test_no_setting_at_all_is_exit_3_and_silent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for check_only in (True, False):
        assert qt.run(check_only, {}, tmp_path) == qt.EXIT_NONE
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


def test_a_partial_connection_is_exit_1_with_the_missing_names(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert qt.run(True, {"INFISICAL_URL": "https://a"}, tmp_path) == qt.EXIT_FAILED
    out = capsys.readouterr()
    assert out.out == ""
    assert "set INFISICAL_CLIENT_ID" in out.err


def test_configured_only_says_so_and_never_touches_the_sdk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sdk = held(FAKE_TOKEN).install(monkeypatch)
    assert qt.run(True, FULL, tmp_path) == qt.EXIT_OK
    assert sdk.calls == []
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


def test_the_token_goes_to_stdout_and_nowhere_else(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    held(FAKE_TOKEN).install(monkeypatch)
    assert qt.run(False, FULL, tmp_path) == qt.EXIT_OK
    out = capsys.readouterr()
    assert out.out == f"{FAKE_TOKEN}\n"
    assert out.err == ""


def test_a_folder_without_the_token_is_exit_3_with_a_note(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    FakeSdk().install(monkeypatch)
    assert qt.run(False, FULL, tmp_path) == qt.EXIT_NONE
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "Infisical holds no QODANA_TOKEN in that folder\n"


def test_a_connection_that_fails_is_exit_1_with_the_cause_and_no_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    FakeSdk(login_error=ConnectionError("down")).install(monkeypatch)
    assert qt.run(False, FULL, tmp_path) == qt.EXIT_FAILED
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "Infisical cannot be reached (ConnectionError)\n"


def test_the_timeout_and_the_folder_of_the_settings_are_used(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = held(FAKE_TOKEN).install(monkeypatch)
    environ = {**FULL, "INFISICAL_SECRET_PATH": "/sankey", "INFISICAL_TIMEOUT_SECONDS": "7"}
    seen: list[float] = []
    real = qt.read_token

    def spy(connection: qt.Connection, timeout: float) -> str | None:
        seen.append(timeout)
        return real(connection, timeout)

    monkeypatch.setattr(qt, "read_token", spy)
    assert qt.run(False, environ, tmp_path) == qt.EXIT_OK
    assert seen == [7.0]
    assert sdk.calls[-1][1]["secret_path"] == "/sankey"


@pytest.mark.parametrize(("argv", "expected"), [(["--configured"], True), ([], False)])
def test_main_passes_the_flag_and_the_root_of_the_repository(
    argv: list[str],
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[bool, Path]] = []

    def fake_run(check_only: bool, _environ: object, root: Path) -> int:
        seen.append((check_only, root))
        return 42

    monkeypatch.setattr(qt, "run", fake_run)
    assert qt.main(argv) == 42
    root = Path(qt.__file__).resolve().parents[1]
    assert seen == [(expected, root)]
    assert (root / "scripts" / "qodana.sh").is_file()


def test_main_refuses_an_unknown_argument(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        qt.main(["--print-it"])
    assert caught.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
