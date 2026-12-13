# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The reading gate of the editor, run with node on the shipped files.

``editor/reading-gate.js`` is ``status.reading`` of the editor store: the source reader closes it
while it guesses the columns of a text source. Covered: the gate itself, the live preview
(``editor/preview.js``) and the entries loader (``editor/entries/query.js``), which both hold their
request while the gate is closed and send one request, with the draft of that moment, when it
opens. The page is checked in a real browser by ``tests/e2e/ui/test_sources_reading_gate_ui.py``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Final

import pytest

from sankey_studio.web.app import STATIC_DIR

JS: Final = STATIC_DIR / "js"
NODE: Final = shutil.which("node")
DRIVER: Final = Path(__file__).parent / "static_reading_gate.mjs"


@pytest.fixture(scope="module")
def result() -> dict[str, Any]:
    if NODE is None:
        pytest.skip("node is not installed")
    done = subprocess.run(  # noqa: S603 - fixed argv: node on the repo's own driver and files
        [NODE, str(DRIVER), str(JS)], capture_output=True, text=True, check=False, timeout=60
    )
    assert (done.returncode, done.stderr) == (0, "")
    data: dict[str, Any] = json.loads(done.stdout)
    return data


def test_the_gate_starts_open_and_closing_it_does_not_make_the_graph_dirty(
    result: dict[str, Any],
) -> None:
    gate = result["gate"]
    assert gate["initial"] == [False, False]  # status.reading, isReading
    assert gate["closed"] == [True, False, 0]  # isReading, status.dirty, listener calls


def test_the_listener_hears_every_opening_once_and_nothing_after_it_unsubscribed(
    result: dict[str, Any],
) -> None:
    gate = result["gate"]
    assert gate["opened"] == [False, 1]  # closing twice and opening once is one call
    assert gate["afterOff"] == 1


def test_the_preview_waits_behind_a_closed_gate_and_stays_pending(result: dict[str, Any]) -> None:
    held = result["preview"]["held"]
    assert held == {"sent": 0, "work": [1], "previewing": False}


def test_the_preview_sends_the_draft_of_the_moment_the_gate_opens(result: dict[str, Any]) -> None:
    released = result["preview"]["released"]
    assert released["sent"] == [["/preview", "from"]]  # one request, with the guessed column
    assert released["bundle"] == {"stats": {}}
    assert released["work"] == [1, 0]


def test_an_opening_gate_sends_no_preview_when_none_waited_or_after_dispose(
    result: dict[str, Any],
) -> None:
    preview = result["preview"]
    assert (preview["idle"], preview["disposed"]) == (1, 1)


def test_the_entries_load_at_once_while_the_gate_is_open(result: dict[str, Any]) -> None:
    assert result["loader"]["open"] == {"sent": 1, "phases": ["loading", "ready"]}


def test_the_entries_wait_behind_a_closed_gate_and_every_refresh_shares_one_promise(
    result: dict[str, Any],
) -> None:
    held = result["loader"]["held"]
    assert held == {"sent": 1, "same": True, "phases": 2}  # nothing sent, nothing shown meanwhile


def test_the_entries_send_one_request_with_the_draft_of_the_moment_the_gate_opens(
    result: dict[str, Any],
) -> None:
    released = result["loader"]["released"]
    assert released == {"sent": [["/entries", "from"]], "last": "ready"}


def test_a_disposed_loader_sends_nothing_when_the_gate_opens(result: dict[str, Any]) -> None:
    assert result["loader"]["disposed"] == 2  # the first load and the released one, no third
