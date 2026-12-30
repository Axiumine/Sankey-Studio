# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The pre-push flow (scripts/githook_push.py): refs -> checks, stamps, refusals, resume, lock."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from scripts import githook_push as push
from scripts.githook_git import GitError
from scripts.githook_runner import GateInterruptedError
from scripts.githook_stamps import GateLock

from tests.githook_support import (
    ZERO,
    Rig,
    commit_file,
    make_rig,
    push_line,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from scripts.githook_exec import Gate

FAST = ["lint", "typecheck", "caps"]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


def ahead(rig: Rig, message: str = "feat: feature work") -> str:
    """Branch ``feature`` one commit ahead of ``main``; HEAD ends on it. Returns its sha."""
    rig.git("checkout", "-q", "-b", "feature")
    return commit_file(rig.root, "f.txt", "feature\n", message)


def sha_of(rig: Rig, rev: str = "HEAD") -> str:
    return rig.git("rev-parse", rev)


def go(rig: Rig, text: str, remote: str = "origin") -> int:
    return push.pre_push(rig.gate, remote, text)


def lines_of(rig: Rig) -> list[str]:
    return rig.text.splitlines()


def track_origin(rig: Rig, rev: str = "main") -> None:
    rig.git("config", "remote.origin.url", "https://example.invalid/r.git")
    rig.git("update-ref", "refs/remotes/origin/main", sha_of(rig, rev))


# --------------------------------------------------------------------------- nothing to check


@pytest.mark.parametrize(
    "text", ["", "\n", "  \n\n", f"(delete) {ZERO} refs/heads/old {'a' * 40}\n"]
)
def test_an_empty_push_or_a_delete_needs_no_check(rig: Rig, text: str) -> None:
    assert go(rig, text) == 0
    assert rig.text == "gate: nothing to check, no ref is created or updated\n"
    assert rig.runner.calls == []


def test_a_delete_next_to_a_real_ref_is_skipped(rig: Rig) -> None:
    feature = ahead(rig)
    text = f"(delete) {ZERO} refs/heads/old {'a' * 40}\n" + push_line(
        "refs/heads/feature", feature, "refs/heads/feature"
    )
    assert go(rig, text) == 0
    assert rig.runner.labels == FAST


# --------------------------------------------------------------------------- ref -> checks


def prepare(rig: Rig, kind: str) -> str:
    """Make the repository ready for ``kind`` of push and return the stdin text."""
    if kind == "main":
        sha = sha_of(rig)
        return push_line("refs/heads/main", sha, "refs/heads/main")
    sha = ahead(rig)
    if kind == "branch":
        return push_line("refs/heads/feature", sha, "refs/heads/feature")
    if kind == "other name":
        return push_line("refs/heads/feature", sha, "refs/heads/review/42")
    if kind == "feature:main":
        return push_line("refs/heads/feature", sha, "refs/heads/main")
    if kind == "tag":
        rig.git("tag", "v1")
        return push_line("refs/tags/v1", sha, "refs/tags/v1")
    rig.git("tag", "-a", "v2", "-m", "release two")
    return push_line("refs/tags/v2", sha_of(rig, "refs/tags/v2"), "refs/tags/v2")


REF_KINDS = ["branch", "other name", "main", "feature:main", "tag", "annotated"]


@pytest.mark.parametrize("kind", REF_KINDS)
def test_every_pushed_ref_runs_fast_only_and_stamps_the_pushed_tree(rig: Rig, kind: str) -> None:
    text = prepare(rig, kind)
    assert go(rig, text) == 0
    assert rig.runner.labels == FAST
    assert rig.stamped(rig.tree())


def test_an_annotated_tag_is_checked_through_the_tree_of_its_commit(rig: Rig) -> None:
    text = prepare(rig, "annotated")
    tag_object = sha_of(rig, "refs/tags/v2")
    assert tag_object != sha_of(rig, "feature")
    assert go(rig, text) == 0
    assert rig.stamped(rig.tree("feature"))


def test_a_commit_with_the_same_tree_as_head_is_checked_by_that_tree(rig: Rig) -> None:
    pushed = sha_of(rig)
    rig.git("commit", "-q", "--allow-empty", "-m", "chore: amend without changes")
    assert sha_of(rig) != pushed
    assert go(rig, push_line("refs/heads/main", pushed, "refs/heads/main")) == 0
    assert rig.stamped(rig.tree())


# --------------------------------------------------------------------------- stamps and resume


def test_nothing_runs_when_the_pushed_tree_has_a_stamp(rig: Rig) -> None:
    text = prepare(rig, "branch")
    rig.stamp(rig.tree())
    assert go(rig, text) == 0
    assert rig.runner.calls == []
    assert lines_of(rig) == [
        f"gate: fast: stamp found (took 1.5s, finished 2026-10-15T12:00:00Z) for {rig.tree()[:12]}",
        "gate: every required check has a stamp for the pushed tree(s)",
    ]


def test_stamps_of_a_dirty_or_wrong_tree_are_enough_when_nothing_has_to_run(rig: Rig) -> None:
    text = prepare(rig, "branch")
    rig.stamp(rig.tree())
    rig.git("checkout", "-q", "main")
    (rig.root / "u.txt").write_text("dirty\n", encoding="utf-8")
    assert go(rig, text) == 0
    assert rig.runner.calls == []


@pytest.mark.parametrize("failing", FAST)
def test_a_failing_step_refuses_the_push_and_the_next_never_starts(rig: Rig, failing: str) -> None:
    text = prepare(rig, "branch")
    rig.runner.codes[failing] = 3
    assert go(rig, text) == 1
    assert rig.runner.labels == FAST[: FAST.index(failing) + 1]
    assert not rig.stamped(rig.tree())
    assert lines_of(rig)[-2:] == [
        f"gate: FAILED fast (exit 3); log: {rig.gate.log_dir / 'fast.log'}",
        "gate: push refused: fast failed (exit 3); checks that passed keep their stamps",
    ]


def test_a_second_push_runs_a_failed_check_again(rig: Rig) -> None:
    text = prepare(rig, "branch")
    rig.runner.codes["lint"] = 3
    go(rig, text)
    rig.runner.calls.clear()
    rig.runner.codes.clear()
    assert go(rig, text) == 0
    assert rig.runner.labels == FAST
    assert rig.stamped(rig.tree())


def test_a_tree_that_changes_during_the_check_voids_the_stamp_and_refuses(rig: Rig) -> None:
    text = prepare(rig, "branch")
    rig.runner.effects["lint"] = lambda: (rig.root / "stray.txt").write_text(
        "x\n", encoding="utf-8"
    )
    assert go(rig, text) == 1
    assert not rig.stamped(rig.tree())
    assert "the working tree changed while it ran, no stamp written" in rig.text
    assert lines_of(rig)[-1].startswith("gate: push refused: fast failed (exit 1)")


def test_an_interrupt_unwinds_the_push_and_frees_the_lock(rig: Rig) -> None:
    text = prepare(rig, "branch")

    def interrupt() -> None:
        raise GateInterruptedError(15)

    rig.runner.effects["lint"] = interrupt
    with pytest.raises(GateInterruptedError):
        go(rig, text)
    assert not rig.stamped(rig.tree())
    with GateLock(rig.gate.lock_path, "free"):
        pass


def test_a_tree_stamped_by_someone_else_meanwhile_is_skipped(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = prepare(rig, "branch")
    tree = rig.tree()
    real = push.worktree_refusal

    def stamp_after_the_checkout_test(gate: Gate, jobs: Sequence[push.Planned]) -> str | None:
        rig.stamp(tree)
        return real(gate, jobs)

    monkeypatch.setattr(push, "worktree_refusal", stamp_after_the_checkout_test)
    assert go(rig, text) == 0
    assert rig.runner.calls == []
    assert "gate: fast: stamped meanwhile, skipped" in lines_of(rig)


# --------------------------------------------------------------------------- refusals


def test_head_must_be_the_pushed_commit_and_the_message_says_how_to_fix_it(rig: Rig) -> None:
    feature = ahead(rig)
    rig.git("checkout", "-q", "main")
    assert go(rig, push_line("refs/heads/feature", feature, "refs/heads/feature")) == 1
    assert rig.runner.calls == []
    assert lines_of(rig) == [
        "gate: refusing to run checks: HEAD is not the commit being pushed",
        (
            f"gate:   refs/heads/feature ({feature[:12]}) needs fast; "
            f"its tree is {rig.tree('feature')[:12]} but the tree of HEAD is {rig.tree()[:12]}"
        ),
        "gate: check it out (git checkout feature) and push again",
    ]


def test_a_dirty_tree_is_refused_with_the_status_lines(rig: Rig) -> None:
    text = prepare(rig, "branch")
    (rig.root / "u.txt").write_text("untracked\n", encoding="utf-8")
    (rig.root / "f.txt").write_text("edited\n", encoding="utf-8")
    assert go(rig, text) == 1
    assert rig.runner.calls == []
    assert lines_of(rig) == [
        (
            "gate: refusing to run checks: the working tree is not clean "
            "(git status --porcelain --untracked-files=all):"
        ),
        "gate:    M f.txt",
        "gate:   ?? u.txt",
        "gate: commit your changes or stash them (git stash -u) and push again",
    ]


@pytest.mark.parametrize(("files", "shown"), [(19, 19), (20, 20), (21, 20), (60, 20)])
def test_at_most_twenty_status_lines_are_listed(rig: Rig, files: int, shown: int) -> None:
    text = prepare(rig, "branch")
    for index in range(files):
        (rig.root / f"u{index:02d}.txt").write_text("x\n", encoding="utf-8")
    assert go(rig, text) == 1
    listed = [line for line in lines_of(rig) if line.startswith("gate:   ?? ")]
    assert len(listed) == shown


def test_a_push_while_another_gate_runs_is_refused_with_the_holder(rig: Rig) -> None:
    text = prepare(rig, "branch")
    with GateLock(rig.gate.lock_path, "pid 42, run, started 2026-10-15T09:00:00Z"):
        assert go(rig, text) == 1
    assert rig.runner.calls == []
    assert lines_of(rig) == [
        (
            f"gate: another gate run holds {rig.gate.lock_path} "
            "(pid 42, run, started 2026-10-15T09:00:00Z); wait for it to finish"
        )
    ]


def test_two_refs_with_different_trees_cannot_both_be_checked_from_one_checkout(rig: Rig) -> None:
    main_sha = sha_of(rig)
    feature = ahead(rig)
    text = push_line("refs/heads/feature", feature, "refs/heads/feature") + push_line(
        "refs/heads/main", main_sha, "refs/heads/main"
    )
    assert go(rig, text) == 1
    assert rig.runner.calls == []
    assert lines_of(rig)[1].startswith(f"gate:   refs/heads/main ({main_sha[:12]}) needs ")
    assert lines_of(rig)[2] == "gate: check it out (git checkout main) and push again"


def test_a_stamped_second_tree_does_not_get_in_the_way(rig: Rig) -> None:
    main_sha = sha_of(rig)
    feature = ahead(rig)
    rig.stamp(rig.tree("main"))
    text = push_line("refs/heads/feature", feature, "refs/heads/feature") + push_line(
        "refs/heads/main", main_sha, "refs/heads/main"
    )
    assert go(rig, text) == 0
    assert rig.runner.labels == FAST


def test_a_malformed_line_and_an_unknown_commit_raise_for_the_caller_to_report(rig: Rig) -> None:
    with pytest.raises(ValueError, match="malformed pre-push line"):
        go(rig, "refs/heads/x only-two-fields\n")
    unknown = push_line("refs/heads/x", "1" * 40, "refs/heads/x")
    with pytest.raises(GitError, match="failed"):
        go(rig, unknown)


# --------------------------------------------------------------------------- dry run


def test_a_dry_run_prints_the_plan_and_fails_when_work_is_pending(rig: Rig) -> None:
    track_origin(rig)
    text = prepare(rig, "branch")
    rig.gate.environ = {"SANKEY_GATE_DRY_RUN": "1"}
    assert go(rig, text) == 1
    tree12 = rig.tree()[:12]
    assert lines_of(rig) == [
        "plan: commit messages of 1 new commit(s) are checked",
        f"plan: pre-push refs/heads/feature -> refs/heads/feature tree={tree12}",
        "plan:   fast RUN",
        "gate: dry run: 1 check(s) would run, nothing was run",
    ]
    assert rig.runner.calls == []
    assert rig.judge.seen == ["feat: feature work"]
    assert not rig.gate.store.base.exists()


def test_a_dry_run_passes_when_the_tree_is_stamped(rig: Rig) -> None:
    text = prepare(rig, "branch")
    rig.stamp(rig.tree())
    rig.gate.environ = {"SANKEY_GATE_DRY_RUN": "1"}
    assert go(rig, text) == 0
    assert "plan:   fast STAMPED (took 1.5s, finished 2026-10-15T12:00:00Z)" in lines_of(rig)


def test_the_dry_run_argument_overrides_the_environment(rig: Rig) -> None:
    text = prepare(rig, "branch")
    assert push.pre_push(rig.gate, "origin", text, dry_run=True) == 1
    assert rig.runner.calls == []
    rig.gate.environ = {"SANKEY_GATE_DRY_RUN": "1"}
    assert push.pre_push(rig.gate, "origin", text, dry_run=False) == 0
    assert rig.runner.labels == FAST


def test_a_dry_run_with_nothing_to_push_says_so_and_passes(rig: Rig) -> None:
    rig.gate.environ = {"SANKEY_GATE_DRY_RUN": "1"}
    assert go(rig, "") == 0
    assert rig.text == "gate: nothing to check, no ref is created or updated\n"


def test_the_removed_full_switch_changes_nothing(rig: Rig) -> None:
    text = prepare(rig, "feature:main")
    rig.gate.environ = {"SANKEY_GATE_" + "FULL": "1"}
    assert go(rig, text) == 0
    assert rig.runner.labels == FAST
