# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""A fake ``infisical_sdk`` for the tests of ``scripts/qodana_token.py``.

The real SDK lives in the ``infisical`` dependency group only, and no test may reach a server.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import threading

    import pytest

from scripts import qodana_token as qt

#: A made-up token: it is not a secret and appears in no real system.
FAKE_TOKEN = "qodana-token-for-tests"
SECRET_TEXT = "text-the-sdk-would-quote"


def secret(key: str, value: str, *, hidden: bool = False) -> types.SimpleNamespace:
    """One secret as the SDK returns it (only the three fields the script reads)."""
    return types.SimpleNamespace(secretKey=key, secretValue=value, secretValueHidden=hidden)


def connection(**changes: str) -> qt.Connection:
    values = {
        "url": "https://infisical.example.lan",
        "client_id": "id-1",
        "client_secret": "client-secret-1",
        "project_id": "project-1",
        "environment": "dev",
        "secret_path": "/sankey",
    }
    return qt.Connection(**{**values, **changes})


@dataclass
class FakeSdk:
    """What the fake client answers, and what it was asked."""

    secrets: list[Any] = field(default_factory=list)
    imports: list[list[dict[str, Any]]] = field(default_factory=list)
    login_error: BaseException | None = None
    gate: threading.Event | None = None
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeSdk:
        sdk = self

        class Universal:
            def login(self, **kwargs: Any) -> None:
                sdk.calls.append(("login", kwargs))
                if sdk.login_error is not None:
                    raise sdk.login_error

        class Secrets:
            def list_secrets(self, **kwargs: Any) -> types.SimpleNamespace:
                sdk.calls.append(("list", kwargs))
                if sdk.gate is not None:
                    sdk.gate.wait()
                return types.SimpleNamespace(
                    secrets=sdk.secrets,
                    imports=[types.SimpleNamespace(secrets=raw) for raw in sdk.imports],
                )

        class Client:
            def __init__(self, host: str, cache_ttl: int | None) -> None:
                sdk.calls.append(("init", {"host": host, "cache_ttl": cache_ttl}))
                self.auth = types.SimpleNamespace(universal_auth=Universal())
                self.secrets = Secrets()

        class BaseSecret:
            @staticmethod
            def from_dict(raw: dict[str, Any]) -> types.SimpleNamespace:
                return secret(raw["secretKey"], raw["secretValue"], hidden=raw.get("hidden", False))

        module = types.ModuleType("infisical_sdk")
        module.__dict__.update(InfisicalSDKClient=Client, BaseSecret=BaseSecret)
        monkeypatch.setitem(sys.modules, "infisical_sdk", module)
        return self


def held(value: str) -> FakeSdk:
    """A folder that holds ``QODANA_TOKEN`` with ``value`` next to a secret nobody asked for."""
    return FakeSdk(secrets=[secret("OTHER", "x"), secret(qt.WANTED, value)])
