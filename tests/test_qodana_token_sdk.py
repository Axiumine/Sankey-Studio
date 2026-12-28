# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""How scripts/qodana_token.py asks the SDK, and how it words what goes wrong."""

from __future__ import annotations

import os
import ssl
import threading
import types
from typing import TYPE_CHECKING, Any

import pytest
from scripts import qodana_token as qt

from tests.qodana_token_support import SECRET_TEXT, FakeSdk, connection, held, secret

if TYPE_CHECKING:
    from pathlib import Path

TIMEOUT = 5.0


class SSLError(Exception):
    """Named like the exception of ``requests`` for a failed TLS handshake."""


class StatusError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(SECRET_TEXT)
        self.status_code = status_code


def test_the_token_of_the_folder_is_returned_and_the_sdk_is_asked_for_that_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = held("  tok-1  ").install(monkeypatch)
    assert qt.read_token(connection(), TIMEOUT) == "tok-1"
    assert sdk.calls == [
        ("init", {"host": "https://infisical.example.lan", "cache_ttl": None}),
        ("login", {"client_id": "id-1", "client_secret": "client-secret-1"}),
        ("list", {"project_id": "project-1", "environment_slug": "dev", "secret_path": "/sankey"}),
    ]


def test_a_folder_without_the_secret_gives_none(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSdk(secrets=[secret("OTHER", "x")]).install(monkeypatch)
    assert qt.read_token(connection(), TIMEOUT) is None


@pytest.mark.parametrize("value", ["", "   ", "\n"])
def test_a_blank_value_is_no_token(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    held(value).install(monkeypatch)
    assert qt.read_token(connection(), TIMEOUT) is None


def test_the_folder_wins_over_its_imports_and_a_later_import_over_an_earlier_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = [{"secretKey": qt.WANTED, "secretValue": "first"}]
    later = [
        {"secretKey": qt.WANTED, "secretValue": "later"},
        {"secretKey": "X", "secretValue": "y"},
    ]
    FakeSdk(imports=[first, later]).install(monkeypatch)
    assert qt.read_token(connection(), TIMEOUT) == "later"
    FakeSdk(secrets=[secret(qt.WANTED, "own")], imports=[first, later]).install(monkeypatch)
    assert qt.read_token(connection(), TIMEOUT) == "own"


def test_a_value_the_identity_may_not_read_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSdk(secrets=[secret(qt.WANTED, "***", hidden=True)]).install(monkeypatch)
    with pytest.raises(qt.InfisicalError, match="hides the value of QODANA_TOKEN") as caught:
        qt.read_token(connection(), TIMEOUT)
    assert "***" not in str(caught.value)


def test_a_url_in_clear_text_is_refused_before_the_sdk_is_touched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = held("tok").install(monkeypatch)
    with pytest.raises(qt.InfisicalError, match="must be an https:// URL"):
        qt.read_token(connection(url="http://infisical.example.lan"), TIMEOUT)
    assert sdk.calls == []


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (StatusError(401), "refused the client ID and client secret"),
        (StatusError(403), "does not let the machine identity read the project"),
        (StatusError(404), "does not know the project, environment or folder"),
        (StatusError(500), "answered with status 500"),
        (SSLError(SECRET_TEXT), "failed the TLS handshake (SSLError)"),
        (ConnectionError(SECRET_TEXT), "cannot be reached (ConnectionError)"),
        (ValueError(SECRET_TEXT), "gave an answer that cannot be used (ValueError)"),
    ],
)
def test_a_failure_is_worded_from_its_kind_and_never_quotes_the_sdk(
    error: Exception,
    cause: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    FakeSdk(login_error=error).install(monkeypatch)
    with pytest.raises(qt.InfisicalError) as caught:
        qt.read_token(connection(), TIMEOUT)
    assert str(caught.value).startswith(f"Infisical {cause}")
    assert SECRET_TEXT not in str(caught.value)


def test_an_error_of_the_script_itself_passes_through_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    FakeSdk(login_error=qt.InfisicalError("own words")).install(monkeypatch)
    with pytest.raises(qt.InfisicalError) as caught:
        qt.read_token(connection(), TIMEOUT)
    assert str(caught.value) == "own words"


def test_a_server_that_does_not_answer_is_given_up_after_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = threading.Event()
    FakeSdk(gate=gate).install(monkeypatch)
    try:
        with pytest.raises(qt.InfisicalError, match=r"did not answer within 0\.05 seconds"):
            qt.read_token(connection(), 0.05)
    finally:
        gate.set()


def test_system_ca_bundle_is_the_default_file_else_the_first_known_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default, known = tmp_path / "default.pem", tmp_path / "known.pem"
    paths = types.SimpleNamespace(cafile=str(default))
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    monkeypatch.setattr(qt, "CA_BUNDLES", (str(tmp_path / "gone.pem"), str(known)))
    assert qt.system_ca_bundle() == ""
    known.write_text("x")
    assert qt.system_ca_bundle() == str(known)
    default.write_text("x")
    assert qt.system_ca_bundle() == str(default)


def test_system_ca_bundle_copes_with_no_default_file(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = types.SimpleNamespace(cafile=None)
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    monkeypatch.setattr(qt, "CA_BUNDLES", ())
    assert qt.system_ca_bundle() == ""


def test_the_bundle_of_the_machine_is_named_only_while_infisical_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.setattr(qt, "system_ca_bundle", lambda: "/the/bundle.pem")
    with qt.system_certificate_authorities():
        assert os.environ["REQUESTS_CA_BUNDLE"] == "/the/bundle.pem"
    assert "REQUESTS_CA_BUNDLE" not in os.environ


def test_the_bundle_variable_is_gone_again_after_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.setattr(qt, "system_ca_bundle", lambda: "/the/bundle.pem")
    with pytest.raises(RuntimeError, match="boom"), qt.system_certificate_authorities():
        raise RuntimeError("boom")
    assert "REQUESTS_CA_BUNDLE" not in os.environ


@pytest.mark.parametrize(("named", "bundle"), [("/mine.pem", "/the/bundle.pem"), ("", "")])
def test_a_named_bundle_is_kept_and_no_bundle_sets_nothing(
    named: str,
    bundle: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    if named:
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", named)
    monkeypatch.setattr(qt, "system_ca_bundle", lambda: bundle)
    seen: dict[str, Any] = {}
    with qt.system_certificate_authorities():
        seen["inside"] = os.environ.get("REQUESTS_CA_BUNDLE", "")
    assert seen["inside"] == named
    assert os.environ.get("REQUESTS_CA_BUNDLE", "") == named
