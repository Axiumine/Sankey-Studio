# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The live preview and the entries table wait for the source reader.

A text source whose header is not ``source,target,value`` makes the reader guess the columns: it
reads a sample, asks the server for the format, and the guess then lands in the draft. A request
sent before the guess names no column, and the server refuses it (422: "column 'source' is not in
the header"). So the preview and the entries table hold their request until the reader is done.

The first test holds the answer of the format detection and moves the page clock past both
debounces: nothing may be sent meanwhile, and what is sent afterwards names the guessed columns.
A saved graph does not wait: its columns were chosen when it was saved, so it draws at once even
while the reader still waits for the format (the second test).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from tests.e2e.support.builders import csv_text, graph_draft, unique_name
from tests.e2e.support.clients import seed_graph, upload_source
from tests.e2e.support.ui_a_editor import EditGraphPage, EditorPage
from tests.e2e.support.ui_a_sources import SourcePanel

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx
    from playwright.sync_api import Request, Route

    from tests.e2e.support.server import LiveServer
    from tests.e2e.support.watch import WatchedPage

FLOWS = csv_text(
    [
        ("Salary", "Account", 3000, "Income"),
        ("Account", "Rent", 1200, "Housing"),
        ("Account", "Food", 640, "Food"),
    ],
    header=("from", "to", "amount", "kind"),
)
FLOWS_LABEL = f"flows.csv ({len(FLOWS.encode())} B)"
FLOWS_STATS = {"nodes": 4, "links": 3, "total_in": 3000, "total_out": 1840, "columns": 3}
GUESSED = {"source_column": "from", "target_column": "to", "value_column": "amount"}
DETECT = "**/api/v1/sources/detect"
DRAFT_PATHS = ("/api/v1/preview", "/api/v1/entries")
PAST_THE_DEBOUNCES = 5_000  # ms of page clock; the preview and the entries wait 300 ms


def draft_of(request: Request) -> list[dict[str, Any]]:
    """The draft a preview or an entries request carries; nothing for any other request."""
    if request.method != "POST" or urlsplit(request.url).path not in DRAFT_PATHS:
        return []
    draft = request.post_data_json
    assert isinstance(draft, dict)
    return [draft]


def hold_in(held: list[Route]) -> Callable[[Route], None]:
    """A route handler that keeps the request in ``held``: its answer waits for the test."""

    def hold(route: Route) -> None:
        held.append(route)

    return hold


def test_the_preview_and_the_entries_wait_until_the_columns_of_a_chosen_file_are_guessed(
    live_server: LiveServer, page: WatchedPage, api: httpx.Client
) -> None:
    upload_source(api, "flows.csv", FLOWS)
    editor, source = EditorPage(page, live_server), SourcePanel(page)
    page.clock.install()  # before the page loads: every timer of the page is on this clock
    editor.goto()
    held: list[Route] = []
    drafts: list[dict[str, Any]] = []
    page.route(DETECT, hold_in(held))  # the reader waits for the format until the test lets it go
    page.on("request", lambda request: drafts.extend(draft_of(request)))
    source.open_tab("text")
    with page.expect_request(DETECT):
        source.tid("source-file-select").select_option(label=FLOWS_LABEL)
    page.clock.fast_forward(PAST_THE_DEBOUNCES)
    page.evaluate("1")  # a round trip: every request sent so far has been reported
    assert drafts == []  # the reader is not done: no draft without its columns leaves the page

    held[0].continue_()
    editor.wait_preview()
    editor.expect_stats(**FLOWS_STATS)
    assert len(drafts) >= 2  # the preview and the entries, once the gate opened
    for draft in drafts:
        assert {key: draft["source"][key] for key in GUESSED} == GUESSED


def test_a_saved_graph_draws_at_once_while_the_reader_still_waits_for_the_format(
    live_server: LiveServer, page: WatchedPage, api: httpx.Client
) -> None:
    graph = seed_graph(api, unique_name("Saved"), graph_draft(source={"format": "auto"}))
    editor = EditGraphPage(page, live_server)
    held: list[Route] = []
    page.route(DETECT, hold_in(held))
    with page.expect_request(DETECT):
        editor.open(graph["id"])
    editor.wait_preview()  # drawn, although the reader has no answer yet
    assert len(held) == 1

    held[0].continue_()
    editor.wait_settled()
