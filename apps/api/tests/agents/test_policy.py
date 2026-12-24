from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from driftline.agents.policy import (
    Action,
    Context,
    Option,
    PolicyError,
    Role,
    check,
    escalation_due,
    load_policy,
    may_approve,
)
from driftline.ml.paths import repo_root

POLICY = load_policy((repo_root() / "config" / "policy.toml").read_text(encoding="utf-8"))
NOW = datetime(2018, 5, 21, 9, 36)
CONTEXT = Context(now=NOW, promised_end=datetime(2018, 5, 25))

MESSAGE = Action("notify_customer", message="Your order is running late. Sorry.")
TICKET = Action("open_carrier_ticket")


def voucher(amount: int | str) -> Action:
    return Action("goodwill_voucher", amount=Decimal(str(amount)))


def new_date(days_after_promise: int) -> Action:
    return Action(
        "update_promise_date", new_promise=datetime(2018, 5, 25) + timedelta(days_after_promise)
    )


def test_the_project_policy_is_the_one_approved() -> None:
    assert POLICY.currency == "BRL"
    assert POLICY.coordinator_limit == 30
    assert POLICY.manager_limit == 150
    assert POLICY.approval_timeout == timedelta(hours=4)
    assert POLICY.actions["open_carrier_ticket"].cost == 3
    assert POLICY.actions["notify_customer"].cost == 0
    assert POLICY.actions["update_promise_date"].requires == ("notify_customer",)
    voucher_rule = POLICY.actions["goodwill_voucher"]
    assert (voucher_rule.min_amount, voucher_rule.max_amount) == (Decimal(10), Decimal(40))


def test_doing_nothing_is_free_and_any_coordinator_may_approve_it() -> None:
    verdict = check(Option(()), POLICY, CONTEXT)

    assert verdict.allowed
    assert verdict.cost == Decimal(0)
    assert verdict.approver == "coordinator"


def test_a_message_a_ticket_and_a_small_voucher_stay_with_the_coordinator() -> None:
    verdict = check(Option((MESSAGE, TICKET, voucher(25))), POLICY, CONTEXT)

    assert verdict.allowed
    assert verdict.cost == Decimal(28)
    assert verdict.approver == "coordinator"
    assert may_approve("coordinator", verdict)


def test_above_the_coordinator_limit_a_manager_must_approve() -> None:
    verdict = check(Option((MESSAGE, TICKET, voucher(40))), POLICY, CONTEXT)

    assert verdict.cost == Decimal(43)
    assert verdict.approver == "manager"
    assert not may_approve("coordinator", verdict)
    assert may_approve("manager", verdict)


@pytest.mark.parametrize(
    ("actions", "problem"),
    [
        ((voucher(5),), "between 10 and 40"),
        ((voucher(41),), "between 10 and 40"),
        ((Action("goodwill_voucher"),), "needs an amount"),
        ((Action("open_carrier_ticket", amount=Decimal(9)),), "takes no amount"),
        ((Action("refund_order", amount=Decimal(9)),), "not an action this policy allows"),
        ((new_date(3),), "needs notify_customer"),
        ((MESSAGE, Action("update_promise_date")), "needs a new date"),
        ((MESSAGE, new_date(0)), "later than both now and the current one"),
        ((Action("notify_customer", message="  "),), "needs a message"),
        ((Action("notify_customer", message="x" * 1201),), "longer than 1200"),
        ((Action("open_carrier_ticket", message="hi"),), "takes no message"),
        ((Action("open_carrier_ticket", new_promise=NOW),), "takes no date"),
        ((TICKET, TICKET), "appears more than once"),
    ],
)
def test_a_malformed_option_is_refused_with_a_reason(
    actions: tuple[Action, ...], problem: str
) -> None:
    verdict = check(Option(actions), POLICY, CONTEXT)

    assert not verdict.allowed
    assert any(problem in p for p in verdict.problems), verdict.problems
    assert not may_approve("manager", verdict)


def test_a_new_date_must_also_be_in_the_future() -> None:
    late = Context(now=datetime(2018, 5, 30), promised_end=datetime(2018, 5, 25))

    verdict = check(Option((MESSAGE, new_date(3))), POLICY, late)

    assert any("later than both now" in p for p in verdict.problems)


def test_a_proposal_escalates_once_it_has_waited_the_full_timeout() -> None:
    assert not escalation_due(NOW, NOW + timedelta(hours=3, minutes=59), POLICY)
    assert escalation_due(NOW, NOW + timedelta(hours=4), POLICY)


# Any option the planner (or an edit) can produce, valid or not.
actions = st.one_of(
    st.just(MESSAGE),
    st.just(TICKET),
    st.integers(min_value=0, max_value=200).map(voucher),
    st.integers(min_value=-2, max_value=5).map(new_date),
    st.builds(Action, st.sampled_from(["refund_order", "goodwill_voucher"])),
)
options = st.lists(actions, max_size=5).map(lambda a: Option(tuple(a)))
roles: st.SearchStrategy[Role] = st.sampled_from(["coordinator", "manager"])


@given(options, roles)
def test_nobody_may_approve_more_than_their_limit(option: Option, role: Role) -> None:
    verdict = check(option, POLICY, CONTEXT)

    if may_approve(role, verdict):
        limit = POLICY.coordinator_limit if role == "coordinator" else POLICY.manager_limit
        assert verdict.cost <= limit
        assert verdict.allowed


@given(options)
def test_an_allowed_option_always_has_someone_who_may_approve_it(option: Option) -> None:
    verdict = check(option, POLICY, CONTEXT)

    assert verdict.allowed == may_approve("manager", verdict)
    assert verdict.cost >= 0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("coordinator_limit = 30", "coordinator_limit = 300"), "above the manager's"),
        (("min_amount = 10", "min_amount = 50"), "min_amount is above max_amount"),
        (("cost = 3", "cost = -3"), "must not be negative"),
        (("cost = 3", 'cost = "three"'), "must be a number"),
        (("approval_timeout_hours = 4", "approval_timeout_hours = 0"), "positive number"),
        (("[actions.open_carrier_ticket]", "[actions.refund]"), "unknown actions"),
        (('requires = ["notify_customer"]', 'requires = ["call"]'), "requires an unknown action"),
        (("[escalation]", "[escalate]"), "missing 'escalation'"),
    ],
)
def test_an_unusable_policy_file_is_refused(change: tuple[str, str], message: str) -> None:
    text = (repo_root() / "config" / "policy.toml").read_text(encoding="utf-8")
    old, new = change
    assert old in text

    with pytest.raises((PolicyError, ValueError), match=message):
        load_policy(text.replace(old, new, 1))
