# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""How scripts/qodana.sh picks QODANA_TOKEN: Infisical first, else the environment and .env.

The script runs for real in a throw-away project folder. ``uv`` and ``qodana`` are fakes on the
PATH: the fake ``uv`` answers like scripts/qodana_token.py (exit status and stdout) and the fake
``qodana`` writes what it was handed to a file. No test reaches Infisical, Docker or Qodana Cloud.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "qodana.sh"
FROM_INFISICAL = "token-from-infisical"
FROM_DOTENV = "token-from-dotenv"
FAKE_UV = """#!/usr/bin/env bash
case " $* " in
  *" --configured "*) exit "${FAKE_CONFIGURED}" ;;
esac
[ "${FAKE_FETCH}" -eq 0 ] && echo "${FAKE_TOKEN}"
exit "${FAKE_FETCH}"
"""
FAKE_QODANA = """#!/usr/bin/env bash
{
  echo "token=${QODANA_TOKEN:-}"
  echo "infisical_vars=$(env | grep -c '^INFISICAL_')"
} > "${FAKE_OUT}"
exit 0
"""


@dataclass(frozen=True)
class Scenario:
    """The exit status the fake ``uv`` gives each helper call, and what ``.env`` holds."""

    configured: int = 3
    fetch: int = 0
    dotenv: str = ""
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    code: int
    stderr: str
    handed: dict[str, str]


def _executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run_script(project: Path, scenario: Scenario) -> Outcome:
    (project / "scripts").mkdir()
    shutil.copy(SCRIPT, project / "scripts" / "qodana.sh")
    (project / "bin").mkdir()
    _executable(project / "bin" / "uv", FAKE_UV)
    _executable(project / "bin" / "qodana", FAKE_QODANA)
    if scenario.dotenv:
        (project / ".env").write_text(scenario.dotenv, encoding="utf-8")
    out = project / "handed.txt"
    env = {
        "PATH": f"{project / 'bin'}:{os.environ['PATH']}",
        "HOME": str(project),
        "FAKE_CONFIGURED": str(scenario.configured),
        "FAKE_FETCH": str(scenario.fetch),
        "FAKE_TOKEN": FROM_INFISICAL,
        "FAKE_OUT": str(out),
        "INFISICAL_CLIENT_SECRET": "set-in-the-environment",
    }
    done = subprocess.run(  # noqa: S603 - fixed argv, a copy of the script in a temp folder
        ["bash", str(project / "scripts" / "qodana.sh"), *scenario.args],  # noqa: S607 - bash from the PATH
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=60,
    )
    lines = out.read_text(encoding="utf-8").splitlines() if out.exists() else []
    handed = dict(line.split("=", 1) for line in lines)
    return Outcome(done.returncode, done.stderr, handed)


def test_the_token_of_infisical_wins_over_the_dotenv(tmp_path: Path) -> None:
    outcome = run_script(tmp_path, Scenario(configured=0, dotenv=f"QODANA_TOKEN={FROM_DOTENV}\n"))
    assert outcome.code == 0
    assert outcome.handed["token"] == FROM_INFISICAL


def test_the_infisical_settings_do_not_reach_the_qodana_cli(tmp_path: Path) -> None:
    dotenv = f"QODANA_TOKEN={FROM_DOTENV}\nINFISICAL_URL=https://a\n"
    outcome = run_script(tmp_path, Scenario(configured=0, dotenv=dotenv))
    assert outcome.handed["infisical_vars"] == "0"


@pytest.mark.parametrize("scenario", [Scenario(configured=3), Scenario(configured=0, fetch=3)])
def test_no_infisical_or_no_token_in_its_folder_keeps_the_dotenv_token(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    scenario = Scenario(scenario.configured, scenario.fetch, f"QODANA_TOKEN={FROM_DOTENV}\n")
    outcome = run_script(tmp_path, scenario)
    assert outcome.code == 0
    assert outcome.handed["token"] == FROM_DOTENV


@pytest.mark.parametrize("scenario", [Scenario(configured=1), Scenario(configured=0, fetch=1)])
def test_a_connection_that_fails_stops_the_run_and_the_old_token_is_not_used(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    scenario = Scenario(scenario.configured, scenario.fetch, f"QODANA_TOKEN={FROM_DOTENV}\n")
    outcome = run_script(tmp_path, scenario)
    assert outcome.code == 2
    assert "could not be read from Infisical" in outcome.stderr
    assert outcome.handed == {}


def test_no_token_anywhere_says_where_to_put_it(tmp_path: Path) -> None:
    outcome = run_script(tmp_path, Scenario(configured=3))
    assert outcome.code == 2
    assert "put it in Infisical (INFISICAL_* settings) or in .env" in outcome.stderr
    assert outcome.handed == {}


def test_check_reads_the_token_but_starts_nothing(tmp_path: Path) -> None:
    outcome = run_script(tmp_path, Scenario(configured=0, args=("--check",)))
    assert outcome.code == 0
    assert outcome.handed == {}


def test_check_fails_when_the_token_cannot_be_read(tmp_path: Path) -> None:
    outcome = run_script(tmp_path, Scenario(configured=0, fetch=1, args=("--check",)))
    assert outcome.code == 2
