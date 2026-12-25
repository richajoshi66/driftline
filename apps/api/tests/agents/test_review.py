"""The decision check that the API and the simulated reviewers share."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import pytest

from driftline.agents.policy import Context, load_policy
from driftline.agents.review import MAX_REASON_CHARS, Attempt, Refusal, review
from driftline.ml.paths import repo_root
from tests.agents.fakes import NOTIFY, TICKET, VOUCHER_20, VOUCHER_40

POLICY = load_policy((repo_root() / "config" / "policy.toml").read_text(encoding="utf-8"))
CONTEXT = Context(datetime(2018, 5, 10, 9), datetime(2018, 5, 12, 23, 59, 59), "a" * 32)
PROPOSALS: dict[int, Sequence[Mapping[str, Any]]] = {
    0: [NOTIFY, TICKET],
    1: [NOTIFY, VOUCHER_40],
    2: [],
}


def decide(attempt: Attempt, state: str = "awaiting_approval", pending: bool = False) -> Any:
    return review(
        attempt, state=state, pending=pending, proposals=PROPOSALS, policy=POLICY, context=CONTEXT
    )


def refusal(attempt: Attempt, **kwargs: Any) -> Refusal:
    with pytest.raises(Refusal) as caught:
        decide(attempt, **kwargs)
    return caught.value


def test_an_approval_returns_the_option_s_actions_normalised() -> None:
    assert decide(Attempt("approve", "coordinator", 0)) == [NOTIFY, TICKET]


def test_a_rejection_with_a_reason_returns_no_actions() -> None:
    assert decide(Attempt("reject", "coordinator", reason="  told by phone  ")) is None


@pytest.mark.parametrize(
    ("attempt", "kwargs", "kind", "says"),
    [
        (Attempt("approve", "coordinator", 0), {"state": "resolved"}, "conflict", "not waiting"),
        (Attempt("approve", "coordinator", 0), {"pending": True}, "conflict", "not waiting"),
        (
            Attempt("approve", "coordinator", 0),
            {"state": "escalated"},
            "forbidden",
            "manager must decide",
        ),
        (Attempt("reject", "coordinator", reason=" "), {}, "invalid", "Say why"),
        (
            Attempt("reject", "coordinator", reason="x" * (MAX_REASON_CHARS + 1)),
            {},
            "invalid",
            "under",
        ),
        (Attempt("approve", "coordinator"), {}, "invalid", "Choose an option"),
        (Attempt("approve", "coordinator", 7), {}, "invalid", "no such option"),
        (Attempt("edit", "coordinator", 0), {}, "invalid", "edited actions"),
        (Attempt("approve", "coordinator", 1), {}, "forbidden", "a manager must approve"),
        (
            Attempt(
                "edit", "manager", 0, actions=[{"kind": "goodwill_voucher", "voucher_amount": 99}]
            ),
            {},
            "invalid",
            "does not allow",
        ),
    ],
)
def test_each_rule_refuses_with_its_kind(
    attempt: Attempt, kwargs: dict[str, Any], kind: str, says: str
) -> None:
    found = refusal(attempt, **kwargs)
    assert found.kind == kind
    assert says in found.message


def test_a_manager_may_approve_what_a_coordinator_may_not() -> None:
    assert decide(Attempt("approve", "manager", 1)) == [NOTIFY, VOUCHER_40]
    assert decide(Attempt("approve", "manager", 0), state="escalated") == [NOTIFY, TICKET]


def test_an_edit_is_checked_like_an_option_and_its_problems_are_listed() -> None:
    leak = {"kind": "notify_customer", "message": f"Order {'b' * 32} is late too."}
    found = refusal(Attempt("edit", "manager", 0, actions=[leak, VOUCHER_20]))
    assert found.kind == "invalid"
    assert found.details["problems"] == ["the message names another order"]
    assert str(found) == "The policy does not allow this option."


def test_an_edit_within_the_limit_returns_the_edited_actions() -> None:
    edited: list[dict[str, Any]] = [NOTIFY, VOUCHER_20]
    assert decide(Attempt("edit", "coordinator", 2, actions=edited)) == edited
