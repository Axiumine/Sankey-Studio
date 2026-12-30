# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""Pure planner of the git-hook gate: the check the hooks run and the refs a push carries. No I/O.

The hooks run one check, ``fast`` (lint + typecheck + caps): the commit hooks on the tree about to
be committed, the pre-push hook on the tree of every pushed ref. Deletions need nothing. Everything
heavier (the suites, the scanners, mutation testing) runs in CI only.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass(frozen=True, slots=True)
class Step:
    """One command of a check.

    Every step runs with ``UV_LOCKED=1`` except ``uv_locked=False`` ones (``uv run --no-project``
    warns that the variable is useless).
    """

    argv: tuple[str, ...]
    uv_locked: bool = True


@dataclass(frozen=True, slots=True)
class Check:
    """A stamped unit: its steps run in order and the first failure fails the check."""

    name: str
    steps: tuple[Step, ...]


FAST: Final = Check(
    "fast",
    (Step(("make", "lint")), Step(("make", "typecheck")), Step(("make", "caps"), uv_locked=False)),
)


#: Files no check reads, so a change to them leaves every stamp valid: Markdown anywhere but
#: ``src/``, the images under ``docs/`` and the root ``LICENSE``. No test or script reads them (see
#: docs/quality.md, "Git hooks"); one that starts to must take its file type out of this rule.
INERT_IMAGE_SUFFIXES: Final = (".png", ".jpg", ".jpeg", ".gif", ".webp")
INERT_IMAGE_DIR: Final = "docs/"
INERT_FILE: Final = "LICENSE"
SHIPPED_DIR: Final = "src/"


def is_inert(path: str) -> bool:
    """True for a file no check reads: Markdown outside ``src/``, ``docs/`` images, ``LICENSE``."""
    lowered = path.lower()
    if lowered.startswith(SHIPPED_DIR):
        return False
    return (
        path == INERT_FILE
        or lowered.endswith(".md")
        or (lowered.startswith(INERT_IMAGE_DIR) and lowered.endswith(INERT_IMAGE_SUFFIXES))
    )


def scoped_key(entries: Iterable[str]) -> str:
    """The stamp key of a tree, from its ``git ls-tree -r -z`` entries without the inert files.

    ``<mode> <type> <sha>\t<path>`` per entry. Two trees that differ only in inert files (a new
    screenshot, an edited README) have the same key, so the stamps of the first count for the
    second; any other change, even a mode, gives another key.
    """
    kept = sorted(entry for entry in entries if entry and not is_inert(entry.partition("\t")[2]))
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()


def is_zero_sha(sha: str) -> bool:
    return bool(sha) and set(sha) == {"0"}


@dataclass(frozen=True, slots=True)
class PushedRef:
    """One stdin line of the pre-push hook."""

    local_ref: str
    local_sha: str
    remote_ref: str
    remote_sha: str

    @property
    def is_delete(self) -> bool:
        return is_zero_sha(self.local_sha)


def parse_push_lines(text: str) -> list[PushedRef]:
    """Parse ``<local ref> <local sha> <remote ref> <remote sha>`` lines; bad input raises."""
    refs = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ")
        if len(parts) != 4 or not all(parts):
            raise ValueError(f"malformed pre-push line: {line!r}")
        refs.append(PushedRef(*parts))
    return refs
