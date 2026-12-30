# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The pre-push flow: messages of new commits, a stamp per pushed tree, inline runs of the rest.

Every pushed ref that is not a deletion needs ``fast``. It is looked up by the tree of the pushed
commit (an annotated tag is peeled). A tree without its stamp is checked here, but only when the
working tree is exactly the pushed commit: HEAD's tree equals the pushed tree and
``git status --porcelain --untracked-files=all`` is empty. Otherwise the hook refuses before it
runs anything and says what to do. Each run starts only if that is still the state (``Target``
baseline), and a run that passed must have left its stamp.

A dry run applies ``.githooks/commit-msg`` to the new commits too (it is read-only), so it exits 0
only when the real hook would.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from scripts import githook_messages as msg
from scripts.githook_exec import CheckRun, Gate, Target, describe_stamp
from scripts.githook_flows import dry_run_exit
from scripts.githook_git import Snapshot
from scripts.githook_plan import FAST, PushedRef, parse_push_lines
from scripts.githook_stamps import GateBusyError

if TYPE_CHECKING:
    from collections.abc import Sequence

SHORT = 12
LISTED_STATUS_LINES = 20


@dataclass(frozen=True, slots=True)
class Planned:
    """A pushed ref with the tree of the commit it points to."""

    ref: PushedRef
    tree: str


def plan_trees(gate: Gate, text: str) -> list[Planned]:
    """Parse the hook's stdin and attach each non-delete ref's tree."""
    refs = [ref for ref in parse_push_lines(text) if not ref.is_delete]
    return [Planned(ref, gate.repo.commit_tree(ref.local_sha)) for ref in refs]


def collect_jobs(gate: Gate, planned: Sequence[Planned]) -> list[Planned]:
    """The refs to check: no stamp for their tree, one per stamp key."""
    jobs: dict[str, Planned] = {}
    for item in planned:
        if gate.stamp_of(item.tree) is None:
            jobs.setdefault(gate.scoped(item.tree), item)
    return list(jobs.values())


def say_stamps(gate: Gate, planned: Sequence[Planned]) -> None:
    """One line per pushed tree that is stamped already."""
    for tree in dict.fromkeys(item.tree for item in planned):
        stamp = gate.stamp_of(tree)
        if stamp is not None:
            found = describe_stamp(stamp)
            gate.say(f"gate: {FAST.name}: stamp found ({found}) for {tree[:SHORT]}")


def new_commits(gate: Gate, planned: Sequence[Planned], remote: str) -> list[str]:
    """Commits of the pushed refs that are not on the remote yet, each once."""
    seen: dict[str, None] = {}
    for item in planned:
        ref = item.ref
        for sha in gate.repo.new_commits(ref.local_sha, remote, ref.remote_sha):
            seen.setdefault(sha)
    return list(seen)


def check_messages(gate: Gate, shas: Sequence[str]) -> int:
    """Apply ``.githooks/commit-msg`` to each new commit; 1 when any message is refused."""
    bad = 0
    for sha in shas:
        code, output = gate.check_message(gate.repo, gate.repo.message(sha))
        if code != 0:
            bad = 1
            indented = "\n".join(f"gate:   {line}" for line in output.splitlines())
            gate.say(msg.MESSAGE_BAD.format(sha=sha[:SHORT], output=indented))
    return bad


def checkout_hint(item: Planned) -> str:
    ref = item.ref
    if ref.local_ref.startswith("refs/heads/"):
        return f"git checkout {ref.local_ref.removeprefix('refs/heads/')}"
    if ref.local_ref.startswith("refs/"):
        return f"git checkout {ref.local_ref}"
    return f"git checkout {ref.local_sha[:SHORT]}"


def worktree_refusal(gate: Gate, jobs: Sequence[Planned]) -> str | None:
    """Why ``fast`` cannot run here: HEAD is not the pushed commit, or the tree is not clean."""
    head = gate.repo.head_tree()
    for item in jobs:
        if item.tree != head:
            return msg.NOT_CHECKED_OUT.format(
                ref=item.ref.local_ref,
                sha=item.ref.local_sha[:SHORT],
                check=FAST.name,
                tree=item.tree[:SHORT],
                head=head[:SHORT],
                checkout=checkout_hint(item),
            )
    status = gate.repo.status()
    if status:
        shown = [f"gate:   {line}" for line in status[:LISTED_STATUS_LINES]]
        return msg.DIRTY_TREE.format(lines="\n".join(shown))
    return None


def pushed_target(gate: Gate, item: Planned) -> Target:
    """The pushed tree on a clean working tree; a run starts only if that is still the state."""
    repo = gate.repo
    return Target(
        item.tree,
        lambda: Snapshot(repo.head_tree(), repo.status()),
        baseline=Snapshot(item.tree, ()),
    )


def run_job(gate: Gate, item: Planned) -> int:
    """``fast`` on the pushed tree: its exit code, or 1 when it passed without a stamp."""
    run = CheckRun(gate, pushed_target(gate, item))
    code = run.execute()
    if code == 0 and gate.store.read(FAST.name, run.key) is None:
        gate.say(msg.NOT_STAMPED.format(check=FAST.name, tree=item.tree[:SHORT]))
        return 1
    return code


def run_jobs(gate: Gate, jobs: Sequence[Planned]) -> int:
    """Run the jobs under the gate lock, stopping at the first failure."""
    try:
        with gate.lock():
            for item in jobs:
                if gate.stamp_of(item.tree) is not None:
                    gate.say(f"gate: {FAST.name}: stamped meanwhile, skipped")
                    continue
                code = run_job(gate, item)
                if code != 0:
                    gate.say(msg.PUSH_REFUSED.format(check=FAST.name, code=code))
                    return 1
    except GateBusyError as busy:
        gate.say(msg.BUSY.format(lock=gate.lock_path, holder=busy))
        return 1
    return 0


def print_push_plan(gate: Gate, planned: Sequence[Planned]) -> None:
    for item in planned:
        ref = item.ref
        gate.say(f"plan: pre-push {ref.local_ref} -> {ref.remote_ref} tree={item.tree[:SHORT]}")
        stamp = gate.stamp_of(item.tree)
        state = "RUN" if stamp is None else f"STAMPED ({describe_stamp(stamp)})"
        gate.say(f"plan:   {FAST.name} {state}")


def is_dry_run(gate: Gate, override: bool | None) -> bool:
    """Dry run: ``override`` if given, else SANKEY_GATE_DRY_RUN=1 or a ``git push --dry-run``."""
    if override is not None:
        return override
    if gate.dry_run:
        return True
    if gate.git_dry_run():
        gate.say(msg.PUSH_DRY_RUN)
        return True
    return False


def pre_push(gate: Gate, remote: str, text: str, *, dry_run: bool | None = None) -> int:
    """The pre-push hook. ``dry_run`` overrides SANKEY_GATE_DRY_RUN (used by ``plan pre-push``)."""
    planned = plan_trees(gate, text)
    if not planned:
        gate.say("gate: nothing to check, no ref is created or updated")
        return 0
    dry = is_dry_run(gate, dry_run)
    commits = new_commits(gate, planned, remote)
    if dry:
        gate.say(f"plan: commit messages of {len(commits)} new commit(s) are checked")
    refused = check_messages(gate, commits)
    if refused and not dry:
        return 1
    jobs = collect_jobs(gate, planned)
    if dry:
        print_push_plan(gate, planned)
        return dry_run_exit(gate, len(jobs)) or refused
    say_stamps(gate, planned)
    return push_jobs(gate, jobs)


def push_jobs(gate: Gate, jobs: Sequence[Planned]) -> int:
    if not jobs:
        gate.say("gate: every required check has a stamp for the pushed tree(s)")
        return 0
    refusal = worktree_refusal(gate, jobs)
    if refusal is not None:
        gate.say(refusal)
        return 1
    return run_jobs(gate, jobs)
