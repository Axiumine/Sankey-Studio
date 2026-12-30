# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""``ensure_fast`` (scripts/githook_exec.py): stamps, force, the lock, outcomes."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Self

import pytest
from scripts import githook_exec as ex
from scripts.githook_flows import head_target
from scripts.githook_stamps import GateLock

from tests.githook_support import Rig, commit_file, make_rig

if TYPE_CHECKING:
    from pathlib import Path

FAST = ["lint", "typecheck", "caps"]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


def ensure(rig: Rig, *, force: bool = False) -> ex.Outcome:
    return ex.ensure_fast(rig.gate, head_target(rig.gate, force=force))


def test_describe_stamp_gives_the_duration_and_the_finish_time(rig: Rig) -> None:
    assert rig.gate.stamp_of(rig.tree()) is None
    rig.stamp(rig.tree())
    found = rig.gate.stamp_of(rig.tree())
    assert found is not None
    assert ex.describe_stamp(found) == "took 1.5s, finished 2026-10-15T12:00:00Z"


def test_nothing_runs_when_the_tree_has_a_stamp(rig: Rig) -> None:
    rig.stamp(rig.tree())
    assert ensure(rig) == ex.Outcome(0)
    assert rig.runner.calls == []
    assert rig.text == "gate: fast: stamp found (took 1.5s, finished 2026-10-15T12:00:00Z)\n"
    assert not rig.gate.lock_path.exists()


def test_force_runs_again_even_with_a_stamp(rig: Rig) -> None:
    rig.stamp(rig.tree())
    assert ensure(rig, force=True) == ex.Outcome(0)
    assert rig.runner.labels == FAST
    assert "stamp found" not in rig.text


def test_a_stamp_for_another_tree_does_not_count(rig: Rig) -> None:
    rig.stamp(rig.tree())
    commit_file(rig.repo.root, "other.txt")  # HEAD is another tree now
    assert ensure(rig) == ex.Outcome(0)
    assert rig.runner.labels == FAST


def test_a_second_gate_run_is_refused_and_told_who_holds_the_lock(rig: Rig) -> None:
    with GateLock(rig.gate.lock_path, "pid 99, pre-push, started 2026-10-15T11:00:00Z"):
        outcome = ensure(rig)
    assert outcome == ex.Outcome(1, ran=False)
    assert rig.runner.calls == []
    assert rig.text == (
        f"gate: another gate run holds {rig.gate.lock_path} "
        "(pid 99, pre-push, started 2026-10-15T11:00:00Z); wait for it to finish\n"
    )


def test_a_busy_lock_does_not_matter_when_nothing_has_to_run(rig: Rig) -> None:
    rig.stamp(rig.tree())
    with GateLock(rig.gate.lock_path, "pid 99, run, started x"):
        assert ensure(rig) == ex.Outcome(0)


def test_the_lock_is_held_while_the_check_runs_and_free_afterwards(rig: Rig) -> None:
    seen: list[str] = []
    rig.runner.effects["lint"] = lambda: seen.append(rig.gate.lock_path.read_text(encoding="utf-8"))
    ensure(rig)
    assert seen == [f"pid {os.getpid()}, gate, started 2026-10-15T12:30:00Z\n"]
    with GateLock(rig.gate.lock_path, "free again"):
        pass


def test_the_lock_is_free_again_after_a_failure_and_after_a_crash(rig: Rig) -> None:
    rig.runner.codes["lint"] = 1
    ensure(rig)
    with GateLock(rig.gate.lock_path, "after failure"):
        pass

    def crash() -> None:
        raise RuntimeError("runner bug")

    rig.runner.effects["lint"] = crash
    with pytest.raises(RuntimeError, match="runner bug"):
        ensure(rig)
    with GateLock(rig.gate.lock_path, "after crash"):
        pass


class StampingLock(GateLock):
    """A lock whose previous holder left a stamp just before it was released."""

    def __init__(self, rig: Rig) -> None:
        super().__init__(rig.gate.lock_path, "test")
        self.rig = rig

    def __enter__(self) -> Self:
        super().__enter__()
        self.rig.stamp(self.rig.tree())
        return self


@pytest.mark.parametrize(("force", "labels"), [(False, []), (True, FAST)], ids=["plain", "forced"])
def test_a_tree_stamped_while_waiting_for_the_lock_is_skipped_unless_forced(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, force: bool, labels: list[str]
) -> None:
    monkeypatch.setattr(ex.Gate, "lock", lambda _gate: StampingLock(rig))
    assert ensure(rig, force=force) == ex.Outcome(0)
    assert rig.runner.labels == labels
    assert ("gate: fast: stamped meanwhile, skipped" in rig.text.splitlines()) is not force


def test_an_outcome_defaults_to_a_check_that_ran() -> None:
    assert ex.Outcome(0) == (0, True)
    assert ex.Outcome(0).ran is True


def test_a_failed_check_has_run_and_returns_its_code(rig: Rig) -> None:
    rig.runner.codes["lint"] = 4
    failed = ensure(rig)
    assert failed == ex.Outcome(4)
    assert failed.ran
