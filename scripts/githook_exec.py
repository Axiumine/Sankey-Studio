# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""Running the check: the Gate context, one CheckRun, ``ensure_fast``."""

from __future__ import annotations

import os
import shlex
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, NamedTuple, TextIO

from scripts import githook_messages as msg
from scripts.githook_git import run_commit_msg_hook
from scripts.githook_parent import invoked_by_dry_run_push
from scripts.githook_plan import FAST, Step
from scripts.githook_runner import Command, Runner, build_child_env
from scripts.githook_stamps import GateBusyError, GateLock, Stamp, StampStore, StepTiming

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from scripts.githook_git import Repo, Snapshot

DRY_RUN_ENV = "SANKEY_GATE_DRY_RUN"


def utc_now() -> datetime:
    return datetime.now(UTC)


def seconds(value: float) -> str:
    return f"{value:.1f}s"


@dataclass
class Gate:
    """Everything a run needs, with the clock, the runner and the output injectable."""

    repo: Repo
    runner: Runner
    out: TextIO
    environ: Mapping[str, str]
    clock: Callable[[], datetime] = utc_now
    tick: Callable[[], float] = time.monotonic
    home: Path = field(default_factory=Path.home)
    label: str = "gate"
    check_message: Callable[[Repo, str], tuple[int, str]] = run_commit_msg_hook
    git_dry_run: Callable[[], bool] = invoked_by_dry_run_push
    _scoped: dict[str, str] = field(default_factory=dict, init=False, repr=False)

    @property
    def store(self) -> StampStore:
        return StampStore(self.repo.common_dir / "hook-stamps")

    @property
    def log_dir(self) -> Path:
        return self.repo.common_dir / "hook-logs"

    @property
    def lock_path(self) -> Path:
        return self.repo.common_dir / "hook-gate.lock"

    @property
    def dry_run(self) -> bool:
        return self.environ.get(DRY_RUN_ENV) == "1"

    @cached_property
    def base_env(self) -> dict[str, str]:
        return build_child_env(self.environ, self.repo.local_env_vars(), self.home)

    def say(self, line: str) -> None:
        self.out.write(line + "\n")
        self.out.flush()

    def scoped(self, tree: str) -> str:
        """The key of ``tree`` without the files no check reads (asked of git once per tree)."""
        if tree not in self._scoped:
            self._scoped[tree] = self.repo.scoped_tree(tree)
        return self._scoped[tree]

    def stamp_of(self, tree: str) -> Stamp | None:
        """The ``fast`` stamp of ``tree``, keyed without the files no check reads."""
        return self.store.read(FAST.name, self.scoped(tree))

    def lock(self) -> GateLock:
        started = self.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return GateLock(self.lock_path, f"pid {os.getpid()}, {self.label}, started {started}")


class Target(NamedTuple):
    """The tree a run vouches for and how to observe the state it must not change.

    ``baseline`` is the state the caller verified when it chose ``tree``. A check starts only if
    the state it observes first is still that one, so a stamp for ``tree`` is never written for a
    check that ran on something else (HEAD moved, a file saved) between two checks of one run.
    """

    tree: str
    observe: Callable[[], Snapshot]
    stampable: bool = True
    why_not_stamped: str = ""
    force: bool = False
    baseline: Snapshot | None = None


class Outcome(NamedTuple):
    """``code`` 0 means the tree is stamped or the check passed; otherwise it failed with it.

    ``ran`` is False when the gate refused to start the check (a busy lock): nothing failed, the
    check never ran.
    """

    code: int
    ran: bool = True


class CheckRun:
    """One execution of ``fast`` on one tree; writes the stamp only after a clean pass."""

    def __init__(self, gate: Gate, target: Target) -> None:
        self.gate = gate
        self.target = target
        self.key = gate.scoped(target.tree)
        self.log_path = gate.log_dir / f"{FAST.name}.log"
        self.timings: list[StepTiming] = []

    def execute(self) -> int:
        """Run every step; return 0 after a pass (stamped when allowed), else the failing code."""
        gate = self.gate
        name = FAST.name
        before = self.target.observe()
        if self.target.baseline is not None and before != self.target.baseline:
            gate.say(msg.MOVED.format(check=name))
            return 1
        self._prepare()
        started = gate.tick()
        with self.log_path.open("wb") as log:
            gate.say(f"gate: {name}: running")
            code = self._run_steps(log)
        elapsed = gate.tick() - started
        if code != 0:
            gate.say(msg.FAILED.format(check=name, code=code, log=self.log_path))
            return code
        if self.target.observe() != before:
            gate.say(msg.CHANGED.format(check=name, log=self.log_path))
            return 1
        return self._finish(elapsed)

    def _prepare(self) -> None:
        """Make the log and stamp directories usable before the check starts (OSError if not)."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.target.stampable:
            self.gate.store.prepare(FAST.name)

    def _run_steps(self, log: BinaryIO) -> int:
        for step in FAST.steps:
            code = self._run_step(step, log)
            if code != 0:
                return code
        return 0

    def _run_step(self, step: Step, log: BinaryIO) -> int:
        env = dict(self.gate.base_env)
        if not step.uv_locked:
            del env["UV_LOCKED"]
        header = f"$ {shlex.join(step.argv)}\n"
        log.write(header.encode())
        self.gate.out.write(header)
        started = self.gate.tick()
        command = Command(step.argv, self.gate.repo.root, env)
        code = self.gate.runner.run(command, log, self.gate.out)
        self.timings.append(StepTiming(step.argv, code, self.gate.tick() - started))
        return code

    def _finish(self, elapsed: float) -> int:
        gate = self.gate
        name = FAST.name
        if not self.target.stampable:
            reason = self.target.why_not_stamped
            gate.say(f"gate: {name}: ok in {seconds(elapsed)} (not stamped: {reason})")
            return 0
        finished = gate.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        stamp = Stamp(name, self.key, self.target.tree, finished, elapsed, tuple(self.timings))
        path = gate.store.write(stamp)
        gate.say(f"gate: {name}: ok in {seconds(elapsed)} (stamp {path})")
        return 0


def describe_stamp(stamp: Stamp) -> str:
    return f"took {seconds(stamp.duration_s)}, finished {stamp.finished_utc}"


def ensure_fast(gate: Gate, target: Target) -> Outcome:
    """Run ``fast`` unless ``target`` is stamped already (``force`` runs it anyway)."""
    found = None if target.force else gate.stamp_of(target.tree)
    if found is not None:
        gate.say(f"gate: {FAST.name}: stamp found ({describe_stamp(found)})")
        return Outcome(0)
    try:
        with gate.lock():
            if not target.force and gate.stamp_of(target.tree) is not None:
                gate.say(f"gate: {FAST.name}: stamped meanwhile, skipped")
                return Outcome(0)
            return Outcome(CheckRun(gate, target).execute())
    except GateBusyError as busy:
        gate.say(msg.BUSY.format(lock=gate.lock_path, holder=busy))
        return Outcome(1, ran=False)
