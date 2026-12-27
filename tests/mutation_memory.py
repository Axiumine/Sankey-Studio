# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""A memory limit for the processes in which mutmut tests a mutant.

A mutant that turns a loop into endless allocation is stopped by nothing else: mutmut limits time,
not memory, and on 2026-12-23 one such process took 59 GB, so the kernel killed the runner and the
whole run with it. Under the limit it gets ``MemoryError``, its test fails and the mutant counts as
killed, as after a time-out.

The limit is set in the mutant's own process only, as room on top of what that process holds when
its tests start: the run that collects the statistics and the clean run keep their memory and their
threads (each thread stack counts against ``RLIMIT_DATA``).
"""

from __future__ import annotations

import resource
from pathlib import Path
from typing import Final

#: What a mutant's test run may allocate on top of what its process holds at the start.
HEADROOM: Final = 2 * 1024**3
#: Part of every mutant's name; the other values of ``MUTANT_UNDER_TEST`` (``""``, ``stats``,
#: ``fail``) name the runs of the whole suite.
MUTANT_MARK: Final = "__mutmut_"
STATUS: Final = Path("/proc/self/status")


def data_size(status: str) -> int:
    """``VmData`` of a ``/proc/<pid>/status`` text, in bytes."""
    line = next(line for line in status.splitlines() if line.startswith("VmData:"))
    return int(line.split()[1]) * 1024


def limit_mutant_memory(mutant: str) -> int | None:
    """Limit this process when it tests ``mutant``; the new limit, or ``None`` when none is set."""
    if MUTANT_MARK not in mutant or not STATUS.exists():
        return None
    limit = data_size(STATUS.read_text(encoding="ascii")) + HEADROOM
    hard = resource.getrlimit(resource.RLIMIT_DATA)[1]
    if hard != resource.RLIM_INFINITY:  # a soft limit above the hard one raises ValueError
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_DATA, (limit, hard))
    return limit
