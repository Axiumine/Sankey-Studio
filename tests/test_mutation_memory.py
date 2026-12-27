# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The memory limit of a mutant's process (tests/mutation_memory.py)."""

from __future__ import annotations

import resource
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from tests.githook_support import REPO_ROOT
from tests.mutation_memory import HEADROOM, data_size, limit_mutant_memory

if TYPE_CHECKING:
    from pathlib import Path

MUTANT = "sankey_studio.graph.x_build__mutmut_1"


@pytest.mark.parametrize("name", ["", "stats", "fail", "list_all_tests", "mutant_generation"])
def test_a_run_of_the_whole_suite_is_not_limited(name: str) -> None:
    assert limit_mutant_memory(name) is None


def test_the_data_size_is_read_in_bytes() -> None:
    assert data_size("Name:\tpython\nVmData:\t    2048 kB\nThreads:\t1\n") == 2048 * 1024


@pytest.mark.parametrize(
    ("hard", "expected"), [(resource.RLIM_INFINITY, 1024 + HEADROOM), (4096, 4096)]
)
def test_the_limit_never_goes_above_the_hard_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, hard: int, expected: int
) -> None:
    status = tmp_path / "status"
    status.write_text("VmData:\t       1 kB\n", encoding="ascii")
    limits: list[tuple[int, int]] = []
    monkeypatch.setattr("tests.mutation_memory.STATUS", status)
    monkeypatch.setattr(resource, "getrlimit", lambda _: (hard, hard))
    monkeypatch.setattr(resource, "setrlimit", lambda _, limit: limits.append(limit))
    assert limit_mutant_memory(MUTANT) == expected
    assert limits == [(expected, hard)]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_DATA and /proc are Linux")
def test_a_mutant_that_keeps_allocating_gets_a_memory_error() -> None:
    # In a child: the limit must not stay on the process that runs the suite. The first block is
    # inside the room a mutant has, the second is beyond it.
    code = (
        "from tests.mutation_memory import HEADROOM, limit_mutant_memory\n"
        f"assert limit_mutant_memory({MUTANT!r}) is not None\n"
        "small = bytearray(HEADROOM // 4)\n"
        "print('allocated')\n"
        "big = bytearray(HEADROOM)\n"
    )
    done = subprocess.run(  # noqa: S603 - fixed argv, our own interpreter
        [sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert done.stdout.strip() == "allocated"
    assert done.returncode != 0
    assert "MemoryError" in done.stderr
