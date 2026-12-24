# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The memory limit of a mutant's process (tests/mutation_memory.py)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests.githook_support import REPO_ROOT
from tests.mutation_memory import data_size, limit_mutant_memory

MUTANT = "sankey_studio.graph.x_build__mutmut_1"


@pytest.mark.parametrize("name", ["", "stats", "fail", "list_all_tests", "mutant_generation"])
def test_a_run_of_the_whole_suite_is_not_limited(name: str) -> None:
    assert limit_mutant_memory(name) is None


def test_the_data_size_is_read_in_bytes() -> None:
    assert data_size("Name:\tpython\nVmData:\t    2048 kB\nThreads:\t1\n") == 2048 * 1024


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
