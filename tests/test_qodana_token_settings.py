# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""Where scripts/qodana_token.py finds the INFISICAL_* settings and what it makes of them."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from scripts import qodana_token as qt

NAMES = ("INFISICAL_URL", "INFISICAL_PROJECT_ID")
FULL = {name: f"value-of-{name}" for name in (*qt.CONNECTION, *qt.OPTIONAL)}
REQUIRED = {name: f"value-of-{name}" for name in qt.CONNECTION}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("INFISICAL_URL=https://a\n", {"INFISICAL_URL": "https://a"}),
        ("export INFISICAL_URL=https://a\n", {"INFISICAL_URL": "https://a"}),
        ('INFISICAL_URL="https://a" # note\n', {"INFISICAL_URL": "https://a"}),
        ("INFISICAL_URL='https://a'  # note\n", {"INFISICAL_URL": "https://a"}),
        ("INFISICAL_URL=https://a # note\n", {"INFISICAL_URL": "https://a"}),
        ("INFISICAL_URL = https://a\n", {"INFISICAL_URL": "https://a"}),
        ('INFISICAL_URL="open\n', {"INFISICAL_URL": '"open'}),
        ("INFISICAL_URL=one\nINFISICAL_URL=two\n", {"INFISICAL_URL": "two"}),
        ("INFISICAL_URL=one\nINFISICAL_URL=\n", {}),
        ("INFISICAL_URL=\n", {}),
        ("# INFISICAL_URL=https://a\n", {}),
        ("OTHER=1\nQODANA_TOKEN=x\n", {}),
        ("INFISICAL_URL\n", {}),
        ("", {}),
    ],
)
def test_dotenv_values_takes_only_the_wanted_names(
    text: str,
    expected: dict[str, str],
    tmp_path: Path,
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(text, encoding="utf-8")
    assert qt.dotenv_values(dotenv, NAMES) == expected


def test_dotenv_values_of_a_file_that_cannot_be_read_is_empty(tmp_path: Path) -> None:
    binary = tmp_path / "binary.env"
    binary.write_bytes(b"INFISICAL_URL=\xff\xfe\n")
    assert qt.dotenv_values(tmp_path / "missing.env", NAMES) == {}
    assert qt.dotenv_values(binary, NAMES) == {}
    assert qt.dotenv_values(tmp_path, NAMES) == {}


def test_main_tree_dotenv_of_the_main_tree_itself_is_none(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)  # noqa: S603, S607 - fixed argv
    (repo / ".env").write_text("INFISICAL_URL=https://a\n", encoding="utf-8")
    assert qt.main_tree_dotenv(repo) is None


def test_main_tree_dotenv_of_a_worktree_is_the_file_of_the_main_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main = tmp_path / "main"
    main.mkdir()
    (main / ".env").write_text("x=1\n", encoding="utf-8")
    answer = subprocess.CompletedProcess([], 0, stdout=f"{main / '.git'}\n")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: answer)
    assert qt.main_tree_dotenv(tmp_path / "wt") == main / ".env"
    (main / ".env").unlink()
    assert qt.main_tree_dotenv(tmp_path / "wt") is None


@pytest.mark.parametrize(("code", "stdout"), [(128, "x/.git\n"), (0, "")])
def test_main_tree_dotenv_is_none_when_git_gives_no_directory(
    code: int,
    stdout: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer = subprocess.CompletedProcess([], code, stdout=stdout)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: answer)
    assert qt.main_tree_dotenv(Path("/nowhere")) is None


@pytest.mark.parametrize("error", [OSError("no git"), subprocess.TimeoutExpired("git", 10)])
def test_main_tree_dotenv_is_none_when_git_cannot_run(
    error: Exception,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_a: object, **_k: object) -> None:
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    assert qt.main_tree_dotenv(Path("/nowhere")) is None


def test_main_tree_dotenv_is_none_without_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert qt.main_tree_dotenv(Path("/nowhere")) is None


def test_read_settings_prefers_the_environment_then_this_tree_then_the_main_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_env = tmp_path / "main.env"
    main_env.write_text(
        "INFISICAL_URL=main\nINFISICAL_ENVIRONMENT=main\nINFISICAL_PROJECT_ID=main\n"
    )
    (tmp_path / ".env").write_text("INFISICAL_URL=tree\nINFISICAL_ENVIRONMENT=tree\n")
    monkeypatch.setattr(qt, "main_tree_dotenv", lambda _root: main_env)
    environ = {"INFISICAL_URL": " shell ", "INFISICAL_CLIENT_ID": "  ", "UNRELATED": "x"}
    assert qt.read_settings(environ, tmp_path) == {
        "INFISICAL_URL": "shell",
        "INFISICAL_ENVIRONMENT": "tree",
        "INFISICAL_PROJECT_ID": "main",
    }


def test_read_settings_stops_when_the_environment_holds_all(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def never(_root: Path) -> Path:
        raise AssertionError("the main tree must not be asked")

    monkeypatch.setattr(qt, "main_tree_dotenv", never)
    assert qt.read_settings(FULL, tmp_path) == FULL


def test_read_settings_without_any_file_is_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(qt, "main_tree_dotenv", lambda _root: None)
    assert qt.read_settings({}, tmp_path) == {}


def test_connection_of_no_setting_is_none() -> None:
    assert qt.connection_of({}) is None
    assert qt.connection_of({"INFISICAL_SECRET_PATH": "/x"}) is None


@pytest.mark.parametrize("missing", qt.CONNECTION)
def test_connection_of_a_partial_set_names_what_is_missing(missing: str) -> None:
    partial = {name: "v" for name in qt.CONNECTION if name != missing}
    with pytest.raises(qt.InfisicalError, match=f"set {missing} as well"):
        qt.connection_of(partial)


def test_connection_of_a_partial_set_lists_every_missing_name_in_order() -> None:
    with pytest.raises(qt.InfisicalError) as caught:
        qt.connection_of({"INFISICAL_URL": "https://a"})
    assert str(caught.value) == (
        "Infisical is only partly configured: set INFISICAL_CLIENT_ID, INFISICAL_CLIENT_SECRET, "
        "INFISICAL_PROJECT_ID, INFISICAL_ENVIRONMENT as well (or none of them)"
    )


def test_connection_of_a_full_set_defaults_the_folder_to_the_root() -> None:
    got = qt.connection_of(REQUIRED)
    assert got == qt.Connection(
        url="value-of-INFISICAL_URL",
        client_id="value-of-INFISICAL_CLIENT_ID",
        client_secret="value-of-INFISICAL_CLIENT_SECRET",
        project_id="value-of-INFISICAL_PROJECT_ID",
        environment="value-of-INFISICAL_ENVIRONMENT",
        secret_path="/",
    )
    named = qt.connection_of({**REQUIRED, "INFISICAL_SECRET_PATH": "/sankey"})
    assert named is not None
    assert named.secret_path == "/sankey"


def test_a_connection_never_shows_the_client_secret() -> None:
    assert "client-secret-1" not in repr(qt.Connection("u", "i", "client-secret-1", "p", "e", "/"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, qt.DEFAULT_TIMEOUT),
        ("", qt.DEFAULT_TIMEOUT),
        ("soon", qt.DEFAULT_TIMEOUT),
        ("nan", qt.DEFAULT_TIMEOUT),
        ("inf", qt.DEFAULT_TIMEOUT),
        ("0", qt.DEFAULT_TIMEOUT),
        ("-5", qt.DEFAULT_TIMEOUT),
        ("600.1", qt.DEFAULT_TIMEOUT),
        ("0.1", 0.1),
        ("12.5", 12.5),
        ("600", 600.0),
    ],
)
def test_timeout_of_takes_only_a_number_in_range(value: str | None, expected: float) -> None:
    settings = {} if value is None else {"INFISICAL_TIMEOUT_SECONDS": value}
    assert qt.timeout_of(settings) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://infisical.example.lan",
        "https://10.0.0.5:8443/path",
        "http://127.0.0.1:8080",
        "http://[::1]:8080",
    ],
)
def test_require_encrypted_accepts_https_and_loopback_http(url: str) -> None:
    qt.require_encrypted(url)


@pytest.mark.parametrize(
    "url",
    ["http://infisical.example.lan", "http://10.0.0.5", "ftp://127.0.0.1", "https://", "lan", ""],
)
def test_require_encrypted_refuses_clear_text_beyond_this_machine(url: str) -> None:
    with pytest.raises(qt.InfisicalError, match=r"INFISICAL_URL must be an https:// URL"):
        qt.require_encrypted(url)
