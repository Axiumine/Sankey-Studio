# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""The pure planner of the git-hook gate (scripts/githook_plan.py): the check, the refs."""

from __future__ import annotations

import pytest
from scripts import githook_plan as plan

from tests.githook_support import ZERO, Case, case_id

SHA_A = "a" * 40
SHA_B = "b" * 40


# --------------------------------------------------------------------------- the check


def test_the_only_check_is_fast_with_exactly_these_make_targets_in_order() -> None:
    assert plan.FAST.name == "fast"
    assert [step.argv for step in plan.FAST.steps] == [
        ("make", "lint"),
        ("make", "typecheck"),
        ("make", "caps"),
    ]


def test_caps_is_the_only_step_without_a_locked_uv() -> None:
    assert [step.argv for step in plan.FAST.steps if not step.uv_locked] == [("make", "caps")]
    assert plan.Step(("make", "lint")).uv_locked is True


# --------------------------------------------------------------------------- shas and lines


ZERO_SHAS = [
    Case("", False),
    Case("0", True),
    Case(ZERO, True),
    Case("0" * 64, True),
    Case("0" * 39 + "1", False),
    Case("1" + "0" * 39, False),
    Case(SHA_A, False),
    Case(" ", False),
]


@pytest.mark.parametrize("case", ZERO_SHAS, ids=case_id)
def test_is_zero_sha_needs_a_non_empty_string_of_zeros(case: Case[str, bool]) -> None:
    assert plan.is_zero_sha(case.given) is case.expected


def test_a_pushed_ref_is_a_delete_when_the_local_sha_is_zero() -> None:
    assert plan.PushedRef("(delete)", ZERO, "refs/heads/x", SHA_A).is_delete
    assert not plan.PushedRef("refs/heads/x", SHA_A, "refs/heads/x", ZERO).is_delete


def line(local: str = "refs/heads/f", sha: str = SHA_A, remote: str = "refs/heads/f") -> str:
    return f"{local} {sha} {remote} {ZERO}"


def test_parse_push_lines_reads_four_fields_per_line() -> None:
    refs = plan.parse_push_lines(f"{line()}\nrefs/tags/v1 {SHA_B} refs/tags/v1 {SHA_A}\n")
    assert refs == [
        plan.PushedRef("refs/heads/f", SHA_A, "refs/heads/f", ZERO),
        plan.PushedRef("refs/tags/v1", SHA_B, "refs/tags/v1", SHA_A),
    ]


@pytest.mark.parametrize("text", ["", "\n", "\n\n", "   \n\t\n", "  "])
def test_parse_push_lines_skips_blank_lines(text: str) -> None:
    assert plan.parse_push_lines(text) == []


def test_parse_push_lines_skips_blank_lines_between_refs() -> None:
    assert len(plan.parse_push_lines(f"\n{line()}\n\n{line()}\n   \n")) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "refs/heads/f " + SHA_A,
        f"refs/heads/f {SHA_A} refs/heads/f",
        f"refs/heads/f {SHA_A} refs/heads/f {ZERO} extra",
        f"refs/heads/f  {SHA_A} refs/heads/f {ZERO}",
        f"{line()} ",
        "just words",
    ],
    ids=["two", "three", "five", "double-space", "trailing-space", "words"],
)
def test_parse_push_lines_refuses_a_line_that_is_not_four_fields(bad: str) -> None:
    with pytest.raises(ValueError, match="malformed pre-push line: ") as caught:
        plan.parse_push_lines(f"{line()}\n{bad}\n")
    assert repr(bad) in str(caught.value)
