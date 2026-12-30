# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The Qodana token from Infisical, for ``scripts/qodana.sh``.

``qodana.sh`` runs this file twice, both times as ``uv run ... python scripts/qodana_token.py``:

* ``--configured`` (no SDK needed): is this machine set up for Infisical at all?
* no argument (needs the ``infisical`` dependency group): print ``QODANA_TOKEN`` to stdout, where
  the shell captures it into a variable. The token is never a command-line argument, is never
  written to a file and appears in no message of this module.

Exit status: 0 the answer is on stdout (or, with ``--configured``, Infisical is configured), 3 no
Infisical setting at all or the folder holds no ``QODANA_TOKEN`` (the shell then falls back to the
environment and ``.env``), 1 anything else. A connection that is set but cannot be used fails with
its cause and never falls back silently: a refused identity must be seen and mended, not hidden by
an old token in ``.env``.

The settings are the ``INFISICAL_*`` names the other projects of this machine use. They come from
the process environment, then the ``.env`` of this tree, then the ``.env`` of the main working tree
(a git worktree has no ``.env`` of its own). Only those names are ever taken from a ``.env``.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import os
import shutil
import ssl
import subprocess
import sys
import threading
from concurrent.futures import Future, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_NONE: Final = 3

WANTED: Final = "QODANA_TOKEN"
CONNECTION: Final = (
    "INFISICAL_URL",
    "INFISICAL_CLIENT_ID",
    "INFISICAL_CLIENT_SECRET",
    "INFISICAL_PROJECT_ID",
    "INFISICAL_ENVIRONMENT",
)
OPTIONAL: Final = ("INFISICAL_SECRET_PATH", "INFISICAL_TIMEOUT_SECONDS")
DEFAULT_TIMEOUT: Final = 30.0
MAX_TIMEOUT: Final = 600.0
QUOTES: Final = "'\""
CA_BUNDLES: Final = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
)
STATUS_CAUSES: Final = {
    401: "refused the client ID and client secret (INFISICAL_CLIENT_ID, INFISICAL_CLIENT_SECRET)",
    403: "does not let the machine identity read the project (INFISICAL_PROJECT_ID): "
    "add the identity to the project",
    404: "does not know the project, environment or folder "
    "(INFISICAL_PROJECT_ID, INFISICAL_ENVIRONMENT, INFISICAL_SECRET_PATH)",
}


class InfisicalError(RuntimeError):
    """Infisical cannot be used; the message names the cause and holds no secret."""


@dataclass(frozen=True, slots=True)
class Connection:
    """What a machine identity with Universal Auth needs to read one folder."""

    url: str
    client_id: str
    client_secret: str = field(repr=False)
    project_id: str
    environment: str
    secret_path: str


def _unquote(value: str) -> str:
    """``"x"`` and ``'x'`` -> ``x``; an unquoted value ends at a `` #`` comment."""
    if value and value[0] in QUOTES:
        closing = value.find(value[0], 1)
        if closing > 0:
            return value[1:closing]
    return value.split(" #", 1)[0].strip()


def dotenv_values(path: Path, names: Collection[str]) -> dict[str, str]:
    """The non-empty values of ``names`` in a dotenv file (the last assignment wins).

    Nothing else of the file is kept; a missing or unreadable file gives an empty dict.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return {}
    found: dict[str, str] = {}
    for raw in text.splitlines():
        name, sep, value = raw.strip().removeprefix("export ").partition("=")
        if sep and name.strip() in names:
            parsed = _unquote(value.strip())
            if parsed:
                found[name.strip()] = parsed
            else:
                found.pop(name.strip(), None)
    return found


def main_tree_dotenv(root: Path) -> Path | None:
    """The ``.env`` of the main working tree when ``root`` is another worktree, else ``None``."""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - fixed git binary, argv list, no shell
            [git, "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except OSError, subprocess.SubprocessError:
        return None
    lines = done.stdout.splitlines() if done.returncode == 0 else []
    if not lines:
        return None
    candidate = Path(lines[0]).parent / ".env"
    return candidate if candidate != root / ".env" and candidate.is_file() else None


def _dotenv_files(root: Path) -> Iterator[Path]:
    """The ``.env`` files to look in, git is asked only if the first is not enough."""
    yield root / ".env"
    main_env = main_tree_dotenv(root)
    if main_env is not None:
        yield main_env


def read_settings(environ: Mapping[str, str], root: Path) -> dict[str, str]:
    """The ``INFISICAL_*`` settings: the environment, then ``root/.env``, then the main tree's."""
    names = (*CONNECTION, *OPTIONAL)
    found = {name: environ[name].strip() for name in names if environ.get(name, "").strip()}
    for dotenv in _dotenv_files(root):
        if len(found) == len(names):
            break
        found = {**dotenv_values(dotenv, names), **found}
    return found


def connection_of(settings: Mapping[str, str]) -> Connection | None:
    """``None`` when no connection setting is set; an error when only some of them are."""
    if not any(name in settings for name in CONNECTION):
        return None
    missing = [name for name in CONNECTION if name not in settings]
    if missing:
        raise InfisicalError(
            "Infisical is only partly configured: "
            f"set {', '.join(missing)} as well (or none of them)",
        )
    return Connection(
        url=settings["INFISICAL_URL"],
        client_id=settings["INFISICAL_CLIENT_ID"],
        client_secret=settings["INFISICAL_CLIENT_SECRET"],
        project_id=settings["INFISICAL_PROJECT_ID"],
        environment=settings["INFISICAL_ENVIRONMENT"],
        secret_path=settings.get("INFISICAL_SECRET_PATH", "/"),
    )


def timeout_of(settings: Mapping[str, str]) -> float:
    """Seconds to wait for Infisical: ``INFISICAL_TIMEOUT_SECONDS`` when it is a sane number."""
    try:
        value = float(settings.get("INFISICAL_TIMEOUT_SECONDS", ""))
    except ValueError:
        return DEFAULT_TIMEOUT
    return value if 0 < value <= MAX_TIMEOUT else DEFAULT_TIMEOUT


def require_encrypted(url: str) -> None:
    """Refuse a URL that would send the client secret in clear text beyond this machine."""
    try:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname:
            return
        if parts.scheme == "http" and ipaddress.ip_address(str(parts.hostname)).is_loopback:
            return
    except ValueError:
        pass  # not a URL, or a host name where plain HTTP needs a loopback address
    raise InfisicalError(
        "Infisical is not contacted: INFISICAL_URL must be an https:// URL "
        "(http:// only for a loopback address)",
    )


def _fetch(connection: Connection) -> str | None:
    """Ask the SDK; the token, or ``None`` when the folder holds none with a value."""
    # noinspection PyUnresolvedReferences
    from infisical_sdk import BaseSecret, InfisicalSDKClient  # noqa: PLC0415 - only in the infisical group

    client = InfisicalSDKClient(host=connection.url, cache_ttl=None)
    client.auth.universal_auth.login(
        client_id=connection.client_id,
        client_secret=connection.client_secret,
    )
    listed = client.secrets.list_secrets(
        project_id=connection.project_id,
        environment_slug=connection.environment,
        secret_path=connection.secret_path,
    )
    # SDK 1.4.1 leaves the secrets of an import as plain objects of the answer
    imports = [[BaseSecret.from_dict(raw) for raw in one.secrets] for one in listed.imports]
    held: Any = None
    # the folder itself wins over its imports, a later import over an earlier one
    for group in (*imports, listed.secrets):
        for secret in group:
            if secret.secretKey == WANTED:
                held = secret
    if held is None:
        return None
    if held.secretValueHidden:
        raise InfisicalError(
            f"Infisical hides the value of {WANTED} from the machine identity: "
            "let it read secret values",
        )
    return str(held.secretValue).strip() or None


def _cause(exc: BaseException) -> str:
    """What went wrong, from the kind of the failure alone: the SDK text can quote the answer."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return STATUS_CAUSES.get(status, f"answered with status {status}")
    if type(exc).__name__ == "SSLError":
        return (
            "failed the TLS handshake (SSLError): its certificate authority is not in the "
            "bundle of this machine; set REQUESTS_CA_BUNDLE in the process environment"
        )
    if isinstance(exc, OSError):
        return f"cannot be reached ({type(exc).__name__})"
    return f"gave an answer that cannot be used ({type(exc).__name__})"


def read_token(connection: Connection, timeout_seconds: float) -> str | None:
    """The token that Infisical holds, or ``None`` when its folder has none.

    The SDK sets no timeout on its requests, so they run in a daemon thread that is left behind
    when the time is up.
    """
    require_encrypted(connection.url)
    answer: Future[str | None] = Future()

    def ask() -> None:
        try:
            answer.set_result(_fetch(connection))
        except Exception as exc:  # noqa: BLE001 - handed to the waiting thread
            answer.set_exception(exc)

    threading.Thread(target=ask, daemon=True, name="infisical").start()
    if not wait([answer], timeout=timeout_seconds).done:
        raise InfisicalError(f"Infisical did not answer within {timeout_seconds:g} seconds")
    failure = answer.exception()
    if failure is None:
        return answer.result()
    if isinstance(failure, InfisicalError):
        raise failure
    raise InfisicalError(f"Infisical {_cause(failure)}")


def system_ca_bundle() -> str:
    """The CA bundle of the machine, or an empty string when there is none."""
    cafile = ssl.get_default_verify_paths().cafile
    return next((p for p in (cafile, *CA_BUNDLES) if p and Path(p).is_file()), "")


@contextlib.contextmanager
def system_certificate_authorities() -> Iterator[None]:
    """Let the SDK (``requests``) trust the certificate authorities of the machine.

    ``requests`` reads the bundle of certifi, and an Infisical server behind a certificate of the
    owner's own authority (the usual case on a LAN) fails the handshake without
    ``REQUESTS_CA_BUNDLE``. A value that the environment already names is kept; the variable is
    gone again when the call is over. Verification stays on.
    """
    bundle = system_ca_bundle()
    if os.environ.get("REQUESTS_CA_BUNDLE") or not bundle:
        yield
        return
    os.environ["REQUESTS_CA_BUNDLE"] = bundle
    try:
        yield
    finally:
        del os.environ["REQUESTS_CA_BUNDLE"]


def run(check_only: bool, environ: Mapping[str, str], root: Path) -> int:
    """The exit status of one run (see the module docstring); stdout holds the token or nothing."""
    try:
        settings = read_settings(environ, root)
        connection = connection_of(settings)
        if connection is None:
            return EXIT_NONE
        if check_only:
            return EXIT_OK
        with system_certificate_authorities():
            token = read_token(connection, timeout_of(settings))
    except InfisicalError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    if token is None:
        print(f"Infisical holds no {WANTED} in that folder", file=sys.stderr)
        return EXIT_NONE
    print(token)
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print QODANA_TOKEN as Infisical holds it.")
    parser.add_argument(
        "--configured",
        action="store_true",
        help="only say (exit 0, or 3 for none) whether the INFISICAL_* settings are all set",
    )
    args = parser.parse_args(argv)
    return run(args.configured, os.environ, Path(__file__).resolve().parents[1])


if __name__ == "__main__":
    sys.exit(main())
